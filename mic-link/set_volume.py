# -*- coding: utf-8 -*-
"""把 VB-Cable 相关设备的音量拉到 100% 并取消静音"""
from pycaw.pycaw import AudioUtilities

results = []
for d in AudioUtilities.GetAllDevices():
    name = d.FriendlyName or ''
    if 'CABLE' in name:
        try:
            v = d.EndpointVolume
            v.SetMasterVolumeLevelScalar(1.0, None)
            v.SetMute(0, None)
            results.append((name, round(v.GetMasterVolumeLevelScalar(), 2),
                            'mute=%s' % v.GetMute()))
        except Exception as e:
            results.append((name, 'ERR', str(e)))
for r in results:
    print(r)