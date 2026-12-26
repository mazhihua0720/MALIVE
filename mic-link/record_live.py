# -*- coding: utf-8 -*-
"""后台录制 120 秒虚拟声卡音频，捕捉手机实时说话"""
import sounddevice as sd
import numpy as np
import wave

hosts = sd.query_hostapis()
dev = next(i for i, d in enumerate(sd.query_devices())
           if d['max_input_channels'] > 0 and 'CABLE Output' in d['name']
           and 'WASAPI' in hosts[d['hostapi']]['name'])
print('开始录音120秒...')
audio = sd.rec(int(120 * 48000), samplerate=48000, channels=1, dtype='int16', device=dev)
sd.wait()
a = audio[:, 0]
w = wave.open(r'C:\Users\Administrator\Doubao\chats\2026-12-23\new-chat-1\mic-link\live_test.wav', 'wb')
w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000)
w.writeframes(a.tobytes()); w.close()
rms = lambda x: float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))
e = [round(rms(a[i:i + 96000])) for i in range(0, len(a), 96000)]
print('每2秒能量:', e)
print('有声段数量:', sum(1 for v in e if v > 200))
print('录音完成')