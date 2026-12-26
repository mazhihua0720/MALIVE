# -*- coding: utf-8 -*-
"""全链路自动测试：模拟手机发送真实语音 -> 服务端 -> CABLE Input -> CABLE Output 录回比对"""
import asyncio, json, ssl, wave
import numpy as np
import sounddevice as sd
from websockets.asyncio.client import connect

BASE = r"C:\Users\Administrator\Doubao\chats\2026-12-23\new-chat-1\mic-link"
RATE = 48000


def find_dev(sub, want_in):
    hosts = sd.query_hostapis()
    cands = []
    for i, d in enumerate(sd.query_devices()):
        ch = d['max_input_channels'] if want_in else d['max_output_channels']
        if ch > 0 and sub in d['name']:
            cands.append((i, hosts[d['hostapi']]['name']))
    for i, api in cands:
        if 'WASAPI' in api:
            return i
    return cands[0][0] if cands else None


def load_wav16k(path):
    w = wave.open(path, 'rb')
    sr, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
    data = np.frombuffer(w.readframes(n), dtype=np.int16)
    w.close()
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1).astype(np.int16)
    if sr != 16000:
        x = np.arange(len(data), dtype=np.float64)
        xi = np.linspace(0, len(data) - 1, int(len(data) * 16000 / sr))
        data = np.interp(xi, x, data.astype(np.float64)).astype(np.int16)
    return data


rec = []


def cb(indata, frames, t, st):
    rec.append(indata[:, 0].copy())


async def main():
    src = load_wav16k(BASE + r"\test_voice.wav")
    print("测试语音时长: %.2f 秒" % (len(src) / 16000))
    dev = find_dev('CABLE Output', True)
    print("录音设备:", sd.query_devices()[dev]['name'])
    stream = sd.InputStream(samplerate=RATE, channels=1, dtype='int16',
                            device=dev, blocksize=480, callback=cb)
    stream.start()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    async with connect('wss://192.168.16.100:8443', ssl=ctx) as ws:
        await asyncio.sleep(0.6)                      # 按下前：应静音
        await ws.send(json.dumps({'type': 'ptt_start'}))
        chunk = 1360                                   # 85ms 一包，按绝对时钟调度防漂移
        t0 = asyncio.get_event_loop().time()
        for k, i in enumerate(range(0, len(src), chunk)):
            await ws.send(src[i:i + chunk].tobytes())
            target = t0 + (k + 1) * chunk / 16000
            await asyncio.sleep(max(0, target - asyncio.get_event_loop().time()))
        await asyncio.sleep(0.3)
        await ws.send(json.dumps({'type': 'ptt_stop'}))
        await asyncio.sleep(0.6)                      # 松开后：应立即静音
    stream.stop()
    stream.close()
    audio = np.concatenate(rec)
    w = wave.open(BASE + r"\test_recorded.wav", 'wb')
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
    w.writeframes(audio.tobytes()); w.close()

    a16 = np.interp(np.linspace(0, len(audio) - 1, len(audio) // 3),
                    np.arange(len(audio)), audio.astype(np.float64))
    rms = lambda x: float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))
    head, tail = rms(a16[:8000]), rms(a16[-8000:])
    mid = a16[8000:-8000]
    print("按下前RMS=%.1f  说话段RMS=%.1f  松开后RMS=%.1f" % (head, rms(mid), tail))

    corr = np.correlate(mid[:48000].astype(np.float64),
                        src[:16000].astype(np.float64), mode='valid')
    off = int(np.argmax(np.abs(corr)))
    seg = mid[off:off + len(src)].astype(np.float64)
    L = min(len(seg), len(src))
    s = src[:L].astype(np.float64)
    c = float(np.dot(seg[:L], s) / (np.linalg.norm(seg[:L]) * np.linalg.norm(s) + 1e-9))
    print("链路延迟≈%.2f秒  与源语音相关性=%.3f" % (off / 16000, c))
    ok = rms(mid) > 300 and head < 100 and tail < 100 and c > 0.7
    print("全链路测试:", "通过 ✓" if ok else "未达标，需检查")


asyncio.run(main())