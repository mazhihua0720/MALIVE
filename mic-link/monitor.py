# -*- coding: utf-8 -*-
"""实时监听：CABLE Output（手机声音）-> 电脑默认音箱。
输入/输出分开开流，避免双工设备组合报错。默认120秒，可传参数。"""
import sys
import time as _time
import queue
import numpy as np
import sounddevice as sd

secs = int(sys.argv[1]) if len(sys.argv) > 1 else 120
hosts = sd.query_hostapis()
wasapi = next(i for i, h in enumerate(hosts) if 'WASAPI' in h['name'])
devs = sd.query_devices()

in_dev = next(i for i, d in enumerate(devs)
              if d['max_input_channels'] > 0 and 'CABLE Output' in d['name']
              and d['hostapi'] == wasapi)
# 输出走系统默认音箱（默认播放设备），由系统自动重采样，避免格式不匹配
print(f'输入: {devs[in_dev]["name"]}')
print(f'输出: 系统默认音箱 {sd.query_devices(sd.default.device[1])["name"]}')

q = queue.Queue(maxsize=50)
acc = {'n': 0, 'sum': 0.0, 't0': _time.time()}

def in_cb(indata, frames, time, status):
    x = indata[:, 0].astype('float64')
    acc['n'] += x.size
    acc['sum'] += float((x * x).sum())
    now = _time.time()
    if now - acc['t0'] >= 2:
        rms = (acc['sum'] / acc['n']) ** 0.5 if acc['n'] else 0.0
        print(f'[{_time.strftime("%H:%M:%S")}] 输入能量 RMS={rms:.0f}', flush=True)
        acc['n'] = 0
        acc['sum'] = 0.0
        acc['t0'] = now
    try:
        q.put_nowait(indata.copy())
    except queue.Full:
        pass

def out_cb(outdata, frames, time, status):
    try:
        data = q.get_nowait()
    except queue.Empty:
        data = np.zeros((frames, 1), dtype='int16')
    outdata[:, 0] = data[:, 0]
    outdata[:, 1] = data[:, 0]

ins = sd.InputStream(device=in_dev, samplerate=48000, channels=1,
                     dtype='int16', blocksize=480, callback=in_cb)
outs = sd.OutputStream(device=None, samplerate=48000, channels=2,
                       dtype='int16', blocksize=480, callback=out_cb)
print(f'监听中：手机说话 -> 电脑音箱（{secs}秒）...')
with ins, outs:
    sd.sleep(secs * 1000)
print('监听结束')