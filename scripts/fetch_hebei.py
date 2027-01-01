#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build hebei.m3u (7 Hebei TV channels) using long-valid signatures.

No API call is needed: the stream paths and liveKey are stable constants, and the
CDN accepts a future timestamp t (validated up to ~3.5 years ahead). We sign with
t = now + 3 years so the file stays valid without daily refreshing.
"""
import hashlib, time, sys

LIVE_KEY = "g35ckd0e3wkl"
HEAD = "https://tv.pull.hebtv.com"
CHANNELS = [
    ("河北卫视", "/jishi/weishipindao.m3u8"),
    ("河北经济生活", "/jishi/jingjishenghuo.m3u8"),
    ("河北都市", "/jishi/dushipindao.m3u8"),
    ("河北文旅体育", "/zhibo/yingshijupindao.m3u8"),
    ("河北少儿科教", "/jishi/shaoerkejiao.m3u8"),
    ("河北三农（原农民频道）", "/jishi/nongminpindao.m3u8"),
    ("河北三佳购物", "/zhibo/sanjiagouwu.m3u8"),
]
# 3 years ahead (CDN accepts up to ~1288 days seen in tests; 3 years = ~1095 days)
LIFETIME = 86400 * 1095

def main():
    t = int(time.time()) + LIFETIME
    out = ["#EXTM3U"]
    for disp, uri in CHANNELS:
        k = hashlib.md5((uri + LIVE_KEY + str(t)).encode()).hexdigest()
        url = f"{HEAD}{uri}?t={t}&k={k}"
        out.append(f'#EXTINF:-1 group-title="河北",{disp}')
        out.append(url)
        print("OK", disp, url[:95])
    with open("hebei.m3u", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    print("wrote hebei.m3u, channels:", len(CHANNELS), "t=", t)

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("::error title=hebei-fetch::" + repr(e)[:400])
        raise
