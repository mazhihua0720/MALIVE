# -*- coding: utf-8 -*-
"""诊断：分析测试录音与源语音的对齐和相似度"""
import wave
import numpy as np

BASE = r"C:\Users\Administrator\Doubao\chats\2026-12-23\new-chat-1\mic-link"


def load(path, target=16000):
    w = wave.open(path, 'rb')
    sr, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
    d = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float64)
    w.close()
    if ch > 1:
        d = d.reshape(-1, ch).mean(axis=1)
    if sr != target:
        if sr % target == 0:
            d = d.reshape(-1, sr // target).mean(axis=1)   # 均值降采样，抗混叠
        else:
            x = np.arange(len(d))
            xi = np.linspace(0, len(d) - 1, int(len(d) * target / sr))
            d = np.interp(xi, x, d)
    return d


rms = lambda x: float(np.sqrt(np.mean(np.asarray(x) ** 2))) if len(x) else 0.0
src = load(BASE + r"\test_voice.wav")
rec = load(BASE + r"\test_recorded.wav")
print("源时长 %.2fs  录音时长 %.2fs" % (len(src) / 16000, len(rec) / 16000))
print("源整体RMS=%.0f  录音整体RMS=%.0f" % (rms(src), rms(rec)))
print("源每0.5s能量:", [round(rms(src[i:i + 8000])) for i in range(0, len(src), 8000)])
print("录音每0.5s能量:", [round(rms(rec[i:i + 8000])) for i in range(0, len(rec), 8000)])

win = 16000
step = 1600
cands = [(rms(src[i:i + win]), i) for i in range(0, len(src) - win, step)]
cands.sort(reverse=True)
base = cands[0][1]
tpl = src[base:base + win]
print("选用源中最响的1秒(起点%.2fs)做对齐模板" % (base / 16000))
corr = np.correlate(rec, tpl, mode='valid')
off = int(np.argmax(np.abs(corr)))
seg = rec[off:off + win]
c = float(np.dot(seg, tpl) / (np.linalg.norm(seg) * np.linalg.norm(tpl) + 1e-9))
print("最佳对齐: 录音%.2fs处  归一化相关=%.3f" % (off / 16000, c))

shift = off - base
if shift >= 0:
    L = min(len(src), len(rec) - shift)
    a, b = src[:L], rec[shift:shift + L]
    c_full = float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))
    print("整体平移%d样本(%.2fs)后全段相关=%.3f" % (shift, shift / 16000, c_full))