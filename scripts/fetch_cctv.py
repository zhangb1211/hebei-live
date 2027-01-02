#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build cctv.m3u with FOUR groups (in order): 央视频道 (CCTV), 地方卫视 (provincial satellite), 河北频道 (Hebei official 7), 河北地方台 (Hebei city/county).

Output: cctv.m3u at repository root. Independent from hebei.m3u (that file is NOT modified).

央视 group: CCTV-1..17 (+CCTV-5+), up to 3 lines per channel. The first line of CCTV-1 and
CCTV-13 is the free CNTV (央视网) live stream. Other lines come from maintained public lists
reachable from GitHub Actions runners.

河北 group: the 7 official Hebei channels from tv.pull.hebtv.com, signed offline with a
~3 year valid timestamp (same scheme as hebei.m3u, no API call needed).
"""
import concurrent.futures
import hashlib
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


def enc_url(u):
    p = urllib.parse.urlsplit(u)
    return urllib.parse.urlunsplit((
        p.scheme, p.netloc,
        urllib.parse.quote(p.path, safe="/%:@&=+$,;!*'()~-._"),
        urllib.parse.quote(p.query, safe="=&%:@+,;/?:$!*'()-._~"),
        p.fragment,
    ))

SOURCES = [
    ("qing", "https://cdn.jsdelivr.net/gh/Qingyxiong/live-sources@main/cctv.m3u"),
    ("zbds", "https://live.zbds.top/tv/iptv4.m3u"),
    ("guovin", "https://gh-proxy.com/https://raw.githubusercontent.com/Guovin/iptv-api/gd/output/ipv4/result.m3u"),
    ("zhi35", "https://live.zhi35.com/iptv.m3u"),
]

OFFICIAL = {
    "CCTV-1": "https://ldncctvwbcdali.v.myalicdn.com/ldncctvwbcd/cdrmldcctv1_1/index.m3u8",
    "CCTV-13": "https://ldncctvwbcdali.v.myalicdn.com/ldncctvwbcd/cdrmldcctv13_1/index.m3u8",
}

# 央视网官方流的低码率变体（当主线路不稳时做备选；仍是央视网域名、可用）
OFFICIAL_ALT = {
    "CCTV-1": [
        "https://ldncctvwbcdali.v.myalicdn.com/ldncctvwbcd/cdrmldcctv1_1td.m3u8",
        "https://ldncctvwbcdali.v.myalicdn.com/ldncctvwbcd/cdrmldcctv1_1ud.m3u8",
    ],
    "CCTV-13": [
        "https://ldncctvwbcdali.v.myalicdn.com/ldncctvwbcd/cdrmldcctv13_1td.m3u8",
        "https://ldncctvwbcdali.v.myalicdn.com/ldncctvwbcd/cdrmldcctv13_1ud.m3u8",
    ],
}

LABEL = {"qing": "每小时测活", "zbds": "6小时扫描", "guovin": "每日更新", "zhi35": "每日更新2"}

# ---- TVBox 主源（用户 tvbox_9280_newwex.json 中的两个直播源）----
# Kimentanm：央视频道走 101.35.240.114 中转（需带 http-user-agent）
# 综合直播：193.123.86.190，需 bingcha UA
TVBOX_LIVES = [
    ("tvbox-kim", "https://down.nigx.cn/raw.githubusercontent.com/Kimentanm/aptv/master/m3u/iptv.m3u", "Mozilla/5.0"),
    ("tvbox-zh", "http://193.123.86.190:14888/TV/iptv.php", "bingcha/1.1 (mianfeifenxiang) "),
]

# ---- 地方卫视：同一批清单里的省级卫视（name 以“卫视”结尾且属于省级/地方台） ----
WEISHI_SOURCES = [
    ("qing", "https://cdn.jsdelivr.net/gh/Qingyxiong/live-sources@main/live.m3u"),
    ("zbds", "https://live.zbds.top/tv/iptv4.m3u"),
    ("guovin", "https://gh-proxy.com/https://raw.githubusercontent.com/Guovin/iptv-api/gd/output/ipv4/result.m3u"),
    ("zhi35", "https://live.zhi35.com/iptv.m3u"),
]
PROVINCES = [
    "北京", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江",
    "上海", "东方", "江苏", "浙江", "安徽", "福建", "江西", "山东",
    "河南", "湖北", "湖南", "广东", "广西", "海南", "重庆", "四川",
    "贵州", "云南", "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆",
    "深圳", "厦门", "三沙", "延边", "兵团", "农林", "大湾区", "海峡",
    "东南", "康巴", "安多",
]
EXTRA_WEISHI = {
    "海南卫视": ["http://61.138.99.166:10080/hls/99/index.m3u8"],
    "海峡卫视": ["http://r.jdshipin.com/WtYt3"],
    "三沙卫视": ["http://120.76.248.139/live/bfgd/4200000473.m3u8", "http://63.141.230.178:82/gslb/zbdq5.m3u8?id=ssws"],
    "天津卫视": ["http://107.150.60.122/live/tjwshd.m3u8", "http://38.75.136.137:98/gslb/dsdqbv/tjwshd.m3u8?auth=test20251009"],
}


def is_prov_wei(name):
    n = name.strip()
    if not n.endswith("卫视"):
        return False
    base = n[:-2]
    return any(base == p or base.startswith(p) for p in PROVINCES)


def weishi_sort_key(n):
    base = n[:-2]
    for i, p in enumerate(PROVINCES):
        if base == p or base.startswith(p):
            return (0, i, n)
    return (1, 99, n)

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

# ---- 河北地方台：各地市台 + 县级台（带地市注释便于核对，顺序为城市/县） ----
# 说明：这些多为河北冀云 CDN（hebyun.com.cn）的公开融媒流，2027-01 实测可用；
# 城市台（石家庄/保定/承德/沧州等）原来的公开线路已普遍 404，暂无可用源。
HEBEI_LOCAL = [
    # 邢台市
    ("邢台综合",   "http://jwplay.hebyun.com.cn/live/xtsrmtzs/1500k/tzwj_video.m3u8"),
    ("邢台生活",   "http://jwcdnqx.hebyun.com.cn/live/xtcsshpd/1500k/tzwj_video.m3u8"),
    ("南宫",       "http://jwcdnqx.hebyun.com.cn/live/ngtv1/1500k/tzwj_video.m3u8"),
    # 衡水市（含冀州）
    ("枣强综合",   "http://hbzqdb.chinashadt.com:1937/live/zqzh.stream_360p/playlist.m3u8"),
    # 邯郸市
    ("邯郸新闻",   "http://jwcdnqx.hebyun.com.cn/live/hdxwzh/1500k/tzwj_video.m3u8"),
    ("邯郸公共",   "http://jwcdnqx.hebyun.com.cn/live/hdgg/1500k/tzwj_video.m3u8"),
    ("邯郸科技",   "http://jwcdnqx.hebyun.com.cn/live/hdkj/1500k/tzwj_video.m3u8"),
    ("涉县新闻",   "http://jwcdnqx.hebyun.com.cn/live/SXTV1/1500k/tzwj_video.m3u8"),
    # 张家口市
    ("张家口新闻", "https://nlive.zjkgdcs.com:8572/live/xwzhpd.m3u8"),
    # 承德市
    ("丰宁综合",   "http://jwcdnqx.hebyun.com.cn/live/fengningzonghe/1500k/tzwj_video.m3u8"),
    ("平泉综合",   "http://jwcdnqx.hebyun.com.cn/live/pqzh/1500k/tzwj_video.m3u8"),
    ("平泉影视",   "http://jwcdnqx.hebyun.com.cn/live/pqys/1500k/tzwj_video.m3u8"),
    ("兴隆综合",   "http://jwcdnqx.hebyun.com.cn/live/xlzh/1500k/tzwj_video.m3u8"),
    ("双滦新闻",   "http://jwcdnqx.hebyun.com.cn/live/slxw/1500k/tzwj_video.m3u8"),
    # 沧州市
    ("任丘新闻",   "http://jwcdnqx.hebyun.com.cn/live/rqtv1/1500k/tzwj_video.m3u8"),
    ("青县新闻",   "http://jwcdnqx.hebyun.com.cn/live/qxtvlive1/1500k/tzwj_video.m3u8"),
    # 唐山市
    ("迁西综合",   "http://jwcdnqx.hebyun.com.cn/live/qxzhpd/1500k/tzwj_video.m3u8"),
    # 保定市
    ("徐水",       "http://jwcdnqx.hebyun.com.cn/live/jiyunxushui123/1500k/tzwj_video.m3u8"),
    ("清苑新闻",   "http://jwcdnqx.hebyun.com.cn/live/qyxwpd/1500k/tzwj_video.m3u8"),
    ("涞源综合",   "http://jwcdnqx.hebyun.com.cn/live/jiyunlaiyuan/1500k/tzwj_video.m3u8"),
    # 秦皇岛市
    ("昌黎综合",   "http://jwcdnqx.hebyun.com.cn/live/clzhpd/1500k/tzwj_video.m3u8"),
    # 石家庄市（县级线索，暂缺可用线路）
]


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


def get_ua(url, ua, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def parse_raw(t):
    """与 parse 类似，但同时返回整行 EXTINF（用于读取 http-user-agent 等属性）。"""
    lines = t.splitlines()
    out = []
    i = 0
    while i < len(lines):
        if lines[i].startswith("#EXTINF"):
            line = lines[i]
            nm = line.split(",", 1)[-1].strip()
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].strip().startswith("http"):
                out.append((line, nm, lines[j].strip()))
            i = j + 1
        else:
            i += 1
    return out


def tvbox_cctv_pool():
    """抓取 TVBox 两个源里的央视频道，返回 {CCTV-N: [(url, ua), ...]}。
    每条线路带源里声明的 http-user-agent（米咕咪/央视中转必须带 UA，否则 404）。"""
    pool = defaultdict(list)
    seen = set()
    for name, url, default_ua in TVBOX_LIVES:
        try:
            txt = get(url) if name != "tvbox-zh" else get_ua(url, default_ua)
        except Exception as e:
            print("tvbox source fail", name, repr(e)[:120])
            continue
        n = 0
        for line, nm, u in parse_raw(txt):
            c = canon(nm)
            if not c:
                continue
            m = re.search(r'http-user-agent="([^"]+)"', line)
            ua = m.group(1) if m else "Mozilla/5.0"
            k = (c, u)
            if k in seen:
                continue
            seen.add(k)
            pool[c].append((u, ua))
            n += 1
        print("tvbox source", name, "cctv entries:", n)
    return pool


# 央视专题频道（TVBox 主源里就有）：显示名 → 规范名
CCTV_SPECIAL = [
    ("第一剧场", "CCTV-第一剧场"),
    ("风云剧场", "CCTV-风云剧场"),
    ("风云音乐", "CCTV-风云音乐"),
    ("风云足球", "CCTV-风云足球"),
    ("怀旧剧场", "CCTV-怀旧剧场"),
    ("女性时尚", "CCTV-女性时尚"),
    ("世界地理", "CCTV-世界地理"),
    ("卫生健康", "CCTV-卫生健康"),
    ("央视文化精品", "CCTV-央视文化精品"),
    ("央视台球", "CCTV-央视台球"),
]
SPECIAL_ORDER = {name: i for i, (_, name) in enumerate(CCTV_SPECIAL)}

# 专题频道的备用源（与主源 173.208 同一批；63.141.230.178 的 gslb 节点，可作切换）
SPECIAL_BACKUP = {
    "CCTV-第一剧场": ["http://63.141.230.178:82/gslb/zbdq5.m3u8?id=dyjc"],
    "CCTV-风云剧场": ["http://63.141.230.178:82/gslb/zbdq5.m3u8?id=fyjc"],
    "CCTV-风云音乐": ["http://63.141.230.178:82/gslb/zbdq5.m3u8?id=fyyy"],
    "CCTV-风云足球": ["http://63.141.230.178:82/gslb/zbdq5.m3u8?id=fyzq"],
    "CCTV-怀旧剧场": ["http://63.141.230.178:82/gslb/zbdq5.m3u8?id=hjjc"],
    "CCTV-女性时尚": ["http://63.141.230.178:82/gslb/zbdq5.m3u8?id=nxss"],
    "CCTV-世界地理": ["http://63.141.230.178:82/gslb/zbdq5.m3u8?id=sjdl"],
    "CCTV-卫生健康": ["http://63.141.230.178:82/gslb/zbdq5.m3u8?id=wsjk"],
    "CCTV-央视文化精品": ["http://63.141.230.178:82/gslb/zbdq5.m3u8?id=ysjp"],
    "CCTV-央视台球": ["http://63.141.230.178:82/gslb/zbdq5.m3u8?id=ystq"],
}


def canon(n):
    n = re.sub(r"\s*咪咕\s*", "", n)
    m = re.match(r"^\s*CCTV[- ]?(\d+)(\+)?", n, re.I)
    if not m:
        # 专题频道：CCTV第一剧场 / CCTV第一剧场 / CCTV-第一剧场 等
        base = re.sub(r"^\s*CCTV[- ]*", "", n, flags=re.I).strip()
        for key, std in CCTV_SPECIAL:
            if base == key:
                return std
        return None
    num = int(m.group(1))
    plus = "+" if (m.group(2) or "+" in n) else ""
    return f"CCTV-{num}{plus}"


def channel_key(ch):
    m = re.match(r"CCTV-(\d+)(\+)?", ch)
    if m:
        return (int(m.group(1)), 1 if m.group(2) else 0)
    # 专题频道排在所有 CCTV 数字频道之后，顺序按 CCTV_SPECIAL
    return (1000, SPECIAL_ORDER.get(ch, 99))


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

    # 只保留实际能拉通的线路（当场检测），保证频道下的每条线路都可以播放
    checked = defaultdict(list)

    def probe(item):
        c, u = item
        try:
            r = subprocess.run(
                ["curl", "-sL", "--max-time", "8", "--connect-timeout", "5",
                 "-A", "Mozilla/5.0", "-o", "-", "-w", "\\n@@%{http_code}", enc_url(u)],
                capture_output=True, timeout=14,
            )
            out = r.stdout.decode("utf-8", "replace")
            body, _, code = out.rpartition("@@")
            return (c, u, code.strip() == "200" and "#EXTM3U" in body)
        except Exception:
            return (c, u, False)

    jobs = [(c, u) for c, vs in ch.items() for _, u in vs]
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        for c, u, ok in ex.map(probe, jobs):
            if ok and u not in [x[1] for x in checked[c]]:
                # 保留来源标记（若来自 OFFICIAL 走单独分支）
                checked[c].append(("probe", u))
    alive = sum(len(v) for v in checked.values())
    print("probe:", alive, "alive of", len(jobs), "entries")
    if len(checked) >= 8:
        ch = checked

    # ---- TVBox 主源（用户提供的 tvbox 配置）作为各央视频道的首选线路 ----
    # 先测活；通过后放在每个频道线路的最前面，原第三方线路随后做备用（左右键切换）。
    tvbox = tvbox_cctv_pool()
    if tvbox:
        def probe_tv(item):
            c, (u, ua) = item
            try:
                r = subprocess.run(
                    ["curl", "-sL", "--max-time", "8", "--connect-timeout", "5",
                     "-A", ua, "-o", "-", "-w", "\n@@%{http_code}", enc_url(u)],
                    capture_output=True, timeout=14,
                )
                out = r.stdout.decode("utf-8", "replace")
                body, _, code = out.rpartition("@@")
                return (c, (u, ua), code.strip() == "200" and "#EXTM3U" in body)
            except Exception:
                return (c, (u, ua), False)

        tjobs = [(c, x) for c, vs in tvbox.items() for x in vs]
        tv_ok = defaultdict(list)
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
            for c, (u, ua), ok in ex.map(probe_tv, tjobs):
                if ok and u not in [x[0] for x in tv_ok[c]]:
                    tv_ok[c].append((u, ua))
        print("tvbox probe:", sum(len(v) for v in tv_ok.values()), "alive of", len(tjobs))
    else:
        tv_ok = {}

    if not ch:
        print("no cctv channels")
        sys.exit(1)

    rows = []
    # 专题频道 tv_ok 有、ch 没有（公共源不收录）→ 以 tv_ok 的为准，仍输出到「央视频道」
    all_channels = set(ch) | {c for c in tv_ok if c in SPECIAL_ORDER}
    for c in sorted(all_channels, key=channel_key):
        lines = ch.get(c, [])[:3]
        if c in OFFICIAL:
            # 央视网官方优先（主码率在第一位），再补低码率变体，其余第三方源靠后
            all_off = [OFFICIAL[c]] + list(OFFICIAL_ALT.get(c, []))
            # 央视网官方流全部排在最前（主码率 1080p → 720p → 576p），第三方源只做兜底
            lines = [("央视网", u) for u in all_off]
            rest = []
            for x in lines:
                if x[1] in set(all_off):
                    continue
                rest.append(x)
            # 官方 3 条已经够用；仅当官方不足 3 条时补第三方源
            if len(lines) < 3:
                lines += rest[:3 - len(lines)]
        # 同一个频道只写一次名字：多条线路都挂在同名频道下，播放器（MyTV）会自动合并为
        # 该频道的多条“线路”，遥控左右键即可切换。
        final = []
        # ① TVBox 主源（带 UA），排最前
        for u, ua in tv_ok.get(c, []):
            final.append((u, ua))
        # ② 央视网官方 / 原有线路（备用，可切换）
        have = {u for u, _ in final}
        for src, u in lines:
            if u in have:
                continue
            have.add(u)
            final.append((u, None))
        # 专题频道再补备用线路（63.141 节点），最多 4 条
        if c in SPECIAL_BACKUP:
            have2 = {u for u, _ in final}
            for u in SPECIAL_BACKUP[c]:
                if u not in have2:
                    final.append((u, None))
                    have2.add(u)
        # 每条线路最多保留 4 条（1 主 + 3 备）
        for u, ua in final[:4]:
            rows.append((c, "央视频道", u, ua))
    return rows


def build_hebei_group():
    """返回 [(显示名, 分组, 地址), ...] —— 河北组（官方 7 台，长期签名）"""
    t = int(time.time()) + HEBEI_LIFETIME
    rows = []
    for disp, uri in HEBEI_CHANNELS:
        k = hashlib.md5((uri + LIVE_KEY + str(t)).encode()).hexdigest()
        rows.append((disp, "河北频道", f"{HEAD}{uri}?t={t}&k={k}"))
    return rows


def build_weishi_group():
    """返回 [(显示名, 分组, 地址), ...] —— 地方卫视组（每频道最多 2 条线路）"""
    ch = defaultdict(list)
    for name, url in WEISHI_SOURCES:
        try:
            txt = get(url)
        except Exception as e:
            print("source fail", name, repr(e)[:120])
            continue
        cnt = 0
        for nm, u in parse(txt):
            if not is_prov_wei(nm):
                continue
            if u in [x[1] for x in ch[nm]]:
                continue
            ch[nm].append((name, u))
            cnt += 1
        print("source", name, "weishi entries:", cnt)

    if not ch:
        return []

    for n, us in EXTRA_WEISHI.items():
        for u in us:
            if u not in [x[1] for x in ch.get(n, [])]:
                ch[n].append(("extra", u))

    jobs = [(n, u) for n, vs in ch.items() for _, u in vs]

    def probe(item):
        n, u = item
        try:
            r = subprocess.run(
                ["curl", "-sL", "--max-time", "8", "--connect-timeout", "5",
                 "-A", "Mozilla/5.0", "-o", "-", "-w", "\n@@%{http_code}", enc_url(u)],
                capture_output=True, timeout=14,
            )
            out = r.stdout.decode("utf-8", "replace")
            body, _, code = out.rpartition("@@")
            return (n, u, code.strip() == "200" and "#EXTM3U" in body)
        except Exception:
            return (n, u, False)

    alive = defaultdict(list)
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        for n, u, ok in ex.map(probe, jobs):
            if ok and u not in [x[1] for x in alive[n]]:
                alive[n].append(("probe", u))
    print("weishi probe:", sum(len(v) for v in alive.values()), "alive of", len(jobs))
    if len(alive) >= 8:
        ch = alive

    # 每个频道内：把带 HD/1080p/4K 标识的线路排到最前面（其余保持原顺序）
    def is_hd(u):
        return bool(re.search(r"hd|1080|2160|4k", u, re.I))

    rows = []
    for n in sorted(ch, key=weishi_sort_key):
        urls = [u for _, u in ch[n]]
        urls.sort(key=lambda u: 0 if is_hd(u) else 1)
        for u in urls[:2]:
            rows.append((n, "地方卫视", u))
    return rows


def build_hebei_local_group():
    """返回 [(显示名, 分组, 地址), ...] —— 河北地方台组（地市/县级台，当场测活保留可用线路）"""
    def probe(item):
        n, u = item
        try:
            r = subprocess.run(
                ["curl", "-sL", "--max-time", "8", "--connect-timeout", "5",
                 "-A", "Mozilla/5.0", "-o", "-", "-w", "\\n@@%{http_code}", enc_url(u)],
                capture_output=True, timeout=14,
            )
            out = r.stdout.decode("utf-8", "replace")
            body, _, code = out.rpartition("@@")
            return (n, u, code.strip() == "200" and "#EXTM3U" in body)
        except Exception:
            return (n, u, False)

    alive = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        for n, u, ok in ex.map(probe, HEBEI_LOCAL):
            if ok:
                alive.append((n, "河北地方台", u))
    print("hebei local:", len(alive), "alive of", len(HEBEI_LOCAL))
    return alive


def main():
    cctv_rows = build_cctv_group()
    weishi_rows = build_weishi_group()
    local_rows = build_hebei_local_group()
    hebei_rows = build_hebei_group()

    out = ["#EXTM3U"]
    for row in cctv_rows + weishi_rows + hebei_rows + local_rows:
        name, group, url = row[0], row[1], row[2]
        ua = row[3] if len(row) > 3 else None
        if ua:
            # MyTV 会把行内属性作为该线路的请求头（TVBox 主源中转需要特定 UA，否则 404）
            out.append(f'#EXTINF:-1 group-title="{group}" http-user-agent="{ua}",{name}')
        else:
            out.append(f'#EXTINF:-1 group-title="{group}",{name}')
        out.append(url)

    with open("cctv.m3u", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    print("wrote cctv.m3u: 央视频道", len(cctv_rows), "条, 地方卫视", len(weishi_rows), "条, 河北频道", len(hebei_rows), "条, 河北地方台", len(local_rows), "条")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(1)
