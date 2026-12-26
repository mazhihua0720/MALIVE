# -*- coding: utf-8 -*-
"""Opus 全链路自测：ffmpeg 编码 test_voice.wav -> Ogg 解包 -> 按 20ms 节奏发帧
同时录 CABLE Output -> 与原始语音做相关性比对（验证解码+RNNoise+声卡）"""
import asyncio, json, ssl, struct, subprocess, sys, pathlib, wave, time
import numpy as np
import sounddevice as sd
import imageio_ffmpeg

BASE = pathlib.Path(__file__).parent
FF = imageio_ffmpeg.get_ffmpeg_exe()
RATE = 48000


def ogg_packets(data):
    """解 Ogg 页，取出 Opus 音频包（跳过 OpusHead/OpusTags）"""
    pkts, i = [], 0
    while i + 27 <= len(data):
        if data[i:i+4] != b"OggS":
            break
        nseg = data[i+26]
        lace = data[i+27:i+27+nseg]
        body = i + 27 + nseg
        off = body
        cur = b""
        for L in lace:
            cur += data[off:off+L]
            off += L
            if L < 255:
                if not cur.startswith((b"OpusHead", b"OpusTags")):
                    pkts.append(cur)
                cur = b""
        i = off
    return pkts


def encode_opus():
    src = BASE / "test_voice.wav"
    out = subprocess.run(
        [FF, "-hide_banner", "-loglevel", "error", "-i", str(src),
         "-ar", "48000", "-ac", "1", "-c:a", "libopus", "-b:a", "32000",
         "-frame_duration", "20", "-f", "ogg", "pipe:1"],
        capture_output=True)
    if out.returncode != 0:
        print("ffmpeg 编码失败:", out.stderr.decode(errors="ignore")[:500])
        sys.exit(1)
    return ogg_packets(out.stdout)


def record(seconds):
    dev = None
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and "CABLE Output" in d["name"]:
            dev = i
            break
    rec = sd.rec(int(seconds * RATE), samplerate=RATE, channels=1,
                 dtype="int16", device=dev)
    return rec


async def main():
    pkts = encode_opus()
    print("Opus 帧数:", len(pkts), "平均字节:", round(np.mean([len(p) for p in pkts]), 1))
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    import websockets
    dur = len(pkts) * 0.02 + 4.0
    t_rec = time.monotonic()
    rec = record(dur)
    async with websockets.connect("wss://127.0.0.1:8443/", ssl=ctx, max_size=2**20) as ws:
        await ws.send(json.dumps({"type": "hello", "codec": "opus", "rate": 48000}))
        loop = asyncio.get_running_loop()
        # 第一次按压：冷启动热备管道
        await ws.send(json.dumps({"type": "ptt_start"}))
        t0 = loop.time()
        for n in range(10):
            await ws.send(struct.pack("<I", n) + pkts[n])
            await asyncio.sleep(max(0, t0 + (n + 1) * 0.02 - loop.time()))
        await ws.send(json.dumps({"type": "ptt_stop"}))
        await asyncio.sleep(0.3)
        # 第二次按压：热备路径，测按下到出声延迟
        t_press = time.monotonic()
        await ws.send(json.dumps({"type": "ptt_start"}))
        await asyncio.sleep(0.05)
        t0 = loop.time()
        for n, p in enumerate(pkts):
            await ws.send(struct.pack("<I", 10 + n) + p)
            await asyncio.sleep(max(0, t0 + (n + 1) * 0.02 - loop.time()))
        await asyncio.sleep(0.3)
        await ws.send(json.dumps({"type": "ptt_stop"}))
    sd.wait()
    audio = rec[:, 0]
    with wave.open(str(BASE / "test_recorded.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(audio.tobytes())
    rms = np.sqrt(np.mean(audio.astype(np.float64)**2))
    print("录回 RMS:", round(rms, 1))
    # 与原始语音比对：FFT 互相关容忍 ±2s 链路延迟
    with wave.open(str(BASE / "test_voice.wav"), "rb") as w:
        ref = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float64)
        r0 = w.getframerate()
    ref48 = np.interp(np.linspace(0, len(ref)-1, int(len(ref)*48000/r0)),
                      np.arange(len(ref)), ref)
    a = audio.astype(np.float64)
    n = 1 << (len(a) + len(ref48)).bit_length()
    c = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(ref48, n)), n)
    c = np.concatenate([c[-len(ref48):], c[:len(a)]])
    lags = np.arange(-len(ref48), len(a))
    i = int(np.argmax(np.abs(c)))
    lag = int(lags[i])
    if lag >= 0:
        x = a[lag:lag+len(ref48)]; y = ref48[:len(x)]
    else:
        x = a[:len(ref48)+lag]; y = ref48[-lag:-lag+len(x)]
    x = x - x.mean(); y = y - y.mean()
    best = float(np.dot(x, y) / (np.linalg.norm(x)*np.linalg.norm(y) + 1e-9))
    print("相关性:", round(best, 3), "延迟样本:", lag, "=>", "通过" if best > 0.8 else "不通过")
    print("按下到出声约:", round(lag / 48000 - (t_press - t_rec), 2), "秒（热备路径）")


if __name__ == "__main__":
    asyncio.run(main())