#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build cctv.m3u with TWO groups: 央视 (CCTV channels) and 河北 (Hebei official channels).

Output: cctv.m3u at repository root. Independent from hebei.m3u (that file is NOT modified).

央视 group: CCTV-1..17 (+CCTV-5+), up to 3 lines per channel. The first line of CCTV-1 and
CCTV-13 is the free CNTV (央视网) live stream. Other lines come from maintained public lists
reachable from GitHub Actions runners.

河北 group: the 7 official Hebei channels from tv.pull.hebtv.com, signed offline with a
~3 year valid timestamp (same scheme as hebei.m3u, no API call needed).
"""
import hashlib
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

SOURCES = [
    ("qing", "https://cdn.jsdelivr.net/gh/Qingyxiong/live-sources@main/cctv.m3u"),
    ("zbds", "https://live.zbds.top/tv/iptv4.m3u"),
    ("guovin", "https://gh-proxy.com/https://raw.githubusercontent.com/Guovin/iptv-api/gd/output/ipv4/result.m3u"),
    ("zhi35", "https://live.zhi35.com/iptv.m3u"),
]

OFFICIAL = {
    "CCTV-1": "http://ldncctvwbcdali.v.myalicdn.com/ldncctvwbcd/cdrmldcctv1_1/index.m3u8",
    "CCTV-13": "http://ldncctvwbcdali.v.myalicdn.com/ldncctvwbcd/cdrmldcctv13_1/index.m3u8",
}

LABEL = {"qing": "每小时测活", "zbds": "6小时扫描", "guovin": "每日更新", "zhi35": "每日更新2"}

# ---- 河北官方 7 台（与 hebei.m3u 同一签名方案，纯本地计算，不联网调接口） ----
LIVE_KEY = "g35ckd0e3wkl"
HEAD = "https://tv.pull.hebtv.com"
HEBEI_CHANNELS = [
    ("河北卫视", "/jishi/weishipindao.m3u8"),
    ("河北经济生活", "/jishi/jingjishenghuo.m3u8"),
    ("河北都市", "/jishi/dushipindao.m3u8"),
    ("河北文旅体育", "/zhibo/yingshijupindao.m3u8"),
    ("河北少儿科教", "/jishi/shaoerkejiao.m3u8"),
    ("河北三农（原农民频道）", "/jishi/nongminpindao.m3u8"),
    ("河北三佳购物", "/zhibo/sanjiagouwu.m3u8"),
]
HEBEI_LIFETIME = 86400 * 1095  # ~3 年


def get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def parse(t):
    lines = t.splitlines()
    out = []
    i = 0
    while i < len(lines):
        if lines[i].startswith("#EXTINF"):
            nm = lines[i].split(",", 1)[-1].strip()
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].strip().startswith("http"):
                out.append((nm, lines[j].strip()))
            i = j + 1
        else:
            i += 1
    return out


def canon(n):
    n = re.sub(r"\s*咪咕\s*", "", n)
    m = re.match(r"^\s*CCTV[- ]?(\d+)(\+)?", n, re.I)
    if not m:
        return None
    num = int(m.group(1))
    plus = "+" if (m.group(2) or "+" in n) else ""
    return f"CCTV-{num}{plus}"


def channel_key(ch):
    m = re.match(r"CCTV-(\d+)(\+)?", ch)
    return (int(m.group(1)), 1 if m.group(2) else 0)


def build_cctv_group():
    """返回 [(显示名, 分组, 地址), ...] —— 央视组"""
    ch = defaultdict(list)
    for name, url in SOURCES:
        try:
            txt = get(url)
        except Exception as e:
            print("source fail", name, repr(e)[:120])
            continue
        n = 0
        for nm, u in parse(txt):
            c = canon(nm)
            if not c:
                continue
            if u in [x[1] for x in ch[c]]:
                continue
            ch[c].append((name, u))
            n += 1
        print("source", name, "cctv entries:", n)

    if not ch:
        print("no cctv channels")
        sys.exit(1)

    rows = []
    for c in sorted(ch, key=channel_key):
        lines = ch[c][:3]
        if c in OFFICIAL:
            lines = [("央视网", OFFICIAL[c])] + [x for x in lines if x[1] != OFFICIAL[c]][:2]
        for src, u in lines:
            rows.append((f"{c} [{LABEL.get(src, src)}]", "央视", u))
    return rows


def build_hebei_group():
    """返回 [(显示名, 分组, 地址), ...] —— 河北组（官方 7 台，长期签名）"""
    t = int(time.time()) + HEBEI_LIFETIME
    rows = []
    for disp, uri in HEBEI_CHANNELS:
        k = hashlib.md5((uri + LIVE_KEY + str(t)).encode()).hexdigest()
        rows.append((disp, "河北", f"{HEAD}{uri}?t={t}&k={k}"))
    return rows


def main():
    cctv_rows = build_cctv_group()
    hebei_rows = build_hebei_group()

    out = ["#EXTM3U"]
    for name, group, url in cctv_rows + hebei_rows:
        out.append(f'#EXTINF:-1 group-title="{group}",{name}')
        out.append(url)

    with open("cctv.m3u", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    print("wrote cctv.m3u: 央视", len(cctv_rows), "条, 河北", len(hebei_rows), "条")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(1)
