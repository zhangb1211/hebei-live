#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动合并 all.m3u = cctv.m3u + sports.m3u

用于 GitHub Actions：在 sports 刷新之后运行，把「央视/卫视/河北/河北地方台」
四个分组与最新「体育直播」合并成 all.m3u，保证 2 分钟级的体育源始终有效。
"""
import sys, time

CCTV = "cctv.m3u"
SPORTS = "sports.m3u"
OUT = "all.m3u"
GROUPS_KEEP = ("央视频道", "地方卫视", "河北频道", "河北地方台", "体育直播")

def read_lines(path):
    with open(path, encoding="utf-8") as f:
        return [l.rstrip("\r\n") for l in f if l.strip()]

def main():
    cctv = read_lines(CCTV)
    sports = read_lines(SPORTS)
    body = []
    for l in cctv + sports:
        if l.startswith("#EXTM3U"):
            continue
        body.append(l)
    head = f'#EXTM3U x-tvg-url="" name="河北+央视+体育" updated="{time.strftime("%Y-%m-%d %H:%M")}"'
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(head + "\n" + "\n".join(body) + "\n")
    n = sum(1 for l in body if l.startswith("#EXTINF"))
    print(f"all.m3u built: {n} entries")

if __name__ == "__main__":
    main()
