# -*- coding: utf-8 -*-
"""Malink 音频管道：Opus 解封装(Ogg) -> ffmpeg(libopus 解码 + RNNoise AI 降噪 + AGC) -> PCM48k
弱网设计：
- 20ms Opus 帧 + 序号：服务端抖动缓冲(60ms)重排/等包，超时跳过缺帧(libopus 做丢包隐藏)
- 客户端按 RTT/发送积压自适应码率 16~64kbps，积压时丢最旧帧保实时(序号缺口触发隐藏)
- RNNoise(arnndn) 神经网络降噪 + 80Hz 高通 + 压缩器 AGC + 限幅，弱网低码率下仍清晰
"""
import subprocess, threading, queue, time, struct, pathlib
import numpy as np

import sys
BASE = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).resolve().parent))
RATE = 48000
FRAME_SAMPLES = 960          # 20ms @48k
JITTER_WAIT = 0.06           # 抖动缓冲：缺帧最多等 60ms
CHUNK = 480                  # 与声卡 callback 对齐


def _ffmpeg_exe():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _hidden_win_kwargs():
    """Windows 下给 ffmpeg 子进程加 CREATE_NO_WINDOW，避免弹出黑色控制台/Windows Terminal 窗口。"""
    if not sys.platform.startswith("win"):
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0   # SW_HIDE
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
            "startupinfo": si}


# ---------------- Ogg 封装（Opus） ----------------
def _crc_table():
    tab = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            r = ((r << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if r & 0x80000000 else (r << 1) & 0xFFFFFFFF
        tab.append(r)
    return tab


_CRC = _crc_table()


def _ogg_crc(data):
    crc = 0
    for b in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC[((crc >> 24) & 0xFF) ^ b]
    return crc


def _lacing(n):
    out = bytearray()
    while n >= 255:
        out.append(255)
        n -= 255
    out.append(n)
    return bytes(out)


def _page(serial, seqno, granule, flags, payload):
    lace = _lacing(len(payload))
    hdr = bytearray(b"OggS")
    hdr.append(0)                      # version
    hdr.append(flags)                  # header type
    hdr += struct.pack("<q", granule)  # granule position
    hdr += struct.pack("<I", serial)
    hdr += struct.pack("<I", seqno)
    hdr += struct.pack("<I", 0)        # crc 占位
    hdr.append(len(lace))
    hdr += lace
    page = bytes(hdr) + payload
    crc = _ogg_crc(page)
    return page[:22] + struct.pack("<I", crc) + page[26:]


def opus_head_pages(serial):
    head = b"OpusHead" + struct.pack("<BBHIhB", 1, 1, 384, RATE, 0, 0)
    tags = b"OpusTags" + struct.pack("<I", 7) + b"Malink" + struct.pack("<I", 0)
    return (_page(serial, 0, 0, 0x02, head), _page(serial, 1, 0, 0x00, tags))


class OpusPipeline:
    """一条会话一个 ffmpeg 子进程；feed(seq, opus_pkt) 进，PCM 块进 audio_q"""

    def __init__(self, audio_q, drop_oldest=True):
        self.audio_q = audio_q
        self.drop_oldest = drop_oldest
        self.serial = int(time.time() * 1000) & 0x7FFFFFFF
        self.in_q = queue.Queue()
        self.proc = None
        self.alive = True
        self.gaps = 0
        self.frames = 0
        self.drops = 0
        self.press_t = None
        self.pcm_t = None
        self._writer = threading.Thread(target=self._write_loop, daemon=True)
        self._reader = threading.Thread(target=self._read_loop, daemon=True)

    def start(self):
        model = BASE / "rnnoise.rnnn"
        # 降噪增强链：RNNoise 神经网络降噪 → 低频滚降(去手噪/空调轰鸣) → 腹部衰减(去闷)
        # → 清晰度/空气感提升 → 压缩器稳音量 → 限幅防削波
        af = "highpass=f=90"
        if model.exists():
            # 相对路径：避免 Windows 盘符冒号破坏 filtergraph 解析（cwd=BASE）
            af = "arnndn=m=rnnoise.rnnn,%s" % af
        af += (",equalizer=f=250:t=q:w=1:g=-1.2"
               ",equalizer=f=3200:t=q:w=1.2:g=2.6"
               ",equalizer=f=8500:t=q:w=1:g=1.2"
               ",acompressor=threshold=-20dB:ratio=3.5:attack=4:release=140:makeup=8dB"
               ",alimiter=limit=0.92:attack=3:release=40:level=false")
        if getattr(self, "af_override", None):
            af = self.af_override
        cmd = [_ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
               "-probesize", "32", "-analyzeduration", "0",
               "-fflags", "+nobuffer+flush_packets",
               "-f", "ogg", "-i", "pipe:0",
               "-af", af, "-f", "s16le", "-ar", str(RATE), "-ac", "1", "pipe:1"]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, bufsize=0,
                                     cwd=str(BASE), **_hidden_win_kwargs())
        self.silence = self._make_silence()
        self._writer.start()
        self._reader.start()

    def _make_silence(self):
        """生成一个 20ms Opus 静音帧，用于按压瞬间预灌管道消除冷缓冲延迟"""
        try:
            r = subprocess.run(
                [_ffmpeg_exe(), "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "0.1",
                 "-c:a", "libopus", "-b:a", "24000", "-frame_duration", "20",
                 "-f", "ogg", "pipe:1"], capture_output=True, cwd=str(BASE),
                **_hidden_win_kwargs())
            data = r.stdout
            i = 0
            while i + 27 <= len(data):
                if data[i:i+4] != b"OggS":
                    break
                nseg = data[i+26]
                lace = data[i+27:i+27+nseg]
                off = i + 27 + nseg
                cur = b""
                for L in lace:
                    cur += data[off:off+L]
                    off += L
                    if L < 255:
                        if not cur.startswith((b"OpusHead", b"OpusTags")):
                            return cur
                        cur = b""
                i = off
        except Exception:
            pass
        return None

    def preroll(self, n=30):
        """按压瞬间突发注入 n 个静音帧：ffmpeg 全速处理突发输入，
        填满解码/滤镜内部缓冲，真实语音随后以帧级延迟通过"""
        if self.silence:
            self.in_q.put(("PREROLL", n))

    # ---- 写入侧：抖动缓冲 + 按序封装 ----
    def _w(self, data):
        """裸管道 write 可能短写：循环写全，保证 Ogg 页完整"""
        v = memoryview(data)
        while len(v):
            n = self.proc.stdin.write(v)
            if not n:
                raise OSError("ffmpeg stdin closed")
            v = v[n:]
        self.proc.stdin.flush()

    def feed(self, seq, pkt):
        self.in_q.put((seq, pkt))

    def stop(self):
        self.alive = False
        self.in_q.put(None)

    def _write_loop(self):
        p = self.proc
        try:
            for pg in opus_head_pages(self.serial):
                self._w(pg)
        except Exception:
            return
        seqno = 2
        granule = 0
        next_seq = None
        pending = {}
        gap_since = None
        while self.alive:
            try:
                item = self.in_q.get(timeout=0.02)
            except queue.Empty:
                item = "tick"
            if item is None:
                break
            now = time.monotonic()
            if isinstance(item, tuple) and item[0] == "PREROLL":
                for _ in range(item[1]):
                    granule += FRAME_SAMPLES
                    try:
                        self._w(_page(self.serial, seqno, granule, 0, self.silence))
                    except Exception:
                        return
                    seqno += 1
                continue
            if item != "tick":
                seq, pkt = item
                if next_seq is None:
                    next_seq = seq
                if seq < next_seq:
                    continue                      # 迟到帧丢弃
                if seq == next_seq:
                    pending[seq] = pkt
                else:
                    pending[seq] = pkt
                    if gap_since is None:
                        gap_since = now
            #  flush 连续段
            while next_seq in pending:
                pkt = pending.pop(next_seq)
                granule += FRAME_SAMPLES
                try:
                    self._w(_page(self.serial, seqno, granule, 0, pkt))
                except Exception:
                    return
                seqno += 1
                next_seq += 1
                self.frames += 1
                gap_since = None
            # 缺帧超时：跳过缺口（libopus 依 granule 缺口做丢包隐藏）
            if gap_since is not None and now - gap_since > JITTER_WAIT and pending:
                lo = min(pending)
                self.gaps += lo - next_seq
                next_seq = lo
                gap_since = now
        try:
            p.stdin.close()
        except Exception:
            pass

    # ---- 读取侧：PCM 进声卡队列 ----
    def _read_loop(self):
        p = self.proc
        buf = b""
        while self.alive:
            try:
                data = p.stdout.read(CHUNK * 2)
            except Exception:
                break
            if not data:
                break
            buf += data
            while len(buf) >= CHUNK * 2:
                chunk = np.frombuffer(buf[:CHUNK * 2], dtype=np.int16)
                buf = buf[CHUNK * 2:]
                if self.press_t is not None and self.pcm_t is None and np.max(np.abs(chunk)) > 200:
                    self.pcm_t = time.monotonic()
                try:
                    self.audio_q.put_nowait(chunk)
                except queue.Full:
                    self.drops += 1
                    if self.drop_oldest:
                        try:
                            self.audio_q.get_nowait()
                        except queue.Empty:
                            pass
                        try:
                            self.audio_q.put_nowait(chunk)
                        except queue.Full:
                            pass
        try:
            p.kill()
        except Exception:
            pass