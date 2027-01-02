#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""JRS33 体育直播源构建器（最终版）

流程：
  1. 拉取 jrs33 首页的实时比赛列表（index.js）
  2. 对每场比赛，从 line1 比赛页（play.sportsteam368.com）与 line3 比赛页
     （play.sportsteam7777.com）解析直播入口
  3. 按指定优先级输出 4 个入口：
       中文高清Q  ->  中文高清M  ->  直播③(line3)  ->  直播①(line1)
     入口流地址由 XXTEA 解密（或 sm 页 iframe 解出）得到
  4. 没有 中文高清Q/中文高清M 的比赛，退回该场的主播解说入口（最多2路）
  5. 写入「体育直播」分组；每场用 4 条线路合并为同一个频道（mytv 同名合并）

用法：
  python3 build_sports.py            # 生成 sports.m3u
  python3 build_sports.py --probe    # 生成并逐条测活（会更慢）
"""
import re, json, base64, time, sys, urllib.request, urllib.parse, ssl, gzip
import concurrent.futures as cf

BASE = "https://www.jrs33.com"
INDEX_JS = "https://im-imgs-bucket.oss-accelerate.aliyuncs.com/index.js?year=20261207"
HOSTS = {
    "line1": "http://play.sportsteam368.com",
    "line2": "http://play.jgdhds.com",
    "line3": "http://play.sportsteam7777.com",
}
UA = ("Mozilla/5.0 (Linux; Android 6.0.1; MiBOX4) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/120.0.0.0 Mobile Safari/537.36")
GROUP = "体育直播"
#HEADER_GROUP = "体育直播"
KEY = "ABCDEFGHIJKLMNOPQRSTUVWX"
DELTA = 0x9E3779B9
WORKERS = 12
OUTPUT = "sports.m3u"

# ---------------- XXTEA ----------------
def _to_longs(data):
    n = (len(data) + 3) // 4
    v = [0] * n
    for i, b in enumerate(data):
        v[i >> 2] |= b << ((i & 3) * 8)
    return v

def _from_longs(v):
    out = bytearray()
    for x in v:
        out += (x & 0xFFFFFFFF).to_bytes(4, "little")
    return bytes(out)

def xxtea_decrypt(data, key):
    v = _to_longs(data); k = _to_longs(key.encode("latin1"))
    if len(k) < 4:
        k += [0] * (4 - len(k))
    n = len(v) - 1
    if n < 1:
        return b""
    y = v[0]; q = 6 + 52 // (n + 1); total = (q * DELTA) & 0xFFFFFFFF
    while total:
        e = (total >> 2) & 3
        for p in range(n, 0, -1):
            z = v[p - 1]
            t = ((z >> 5 ^ y << 2) + (y >> 3 ^ z << 4)) ^ ((total ^ y) + (k[(p & 3) ^ e] ^ z))
            v[p] = (v[p] - t) & 0xFFFFFFFF
            y = v[p]
        z = v[n]
        t = ((z >> 5 ^ y << 2) + (y >> 3 ^ z << 4)) ^ ((total ^ y) + (k[e] ^ z))
        v[0] = (v[0] - t) & 0xFFFFFFFF
        y = v[0]; total = (total - DELTA) & 0xFFFFFFFF
    return _from_longs(v)

def decrypt_token(enc):
    raw = xxtea_decrypt(base64.b64decode(enc), KEY)
    txt = raw.split(b"\x00")[0].decode("utf-8", "ignore") if b"\x00" in raw else raw.decode("utf-8", "ignore")
    j = json.loads(txt)
    return j.get("url"), j.get("ts")

# ---------------- HTTP ----------------
_SSL = ssl.create_default_context()
try:
    _SSL.check_hostname = False
    _SSL.verify_mode = ssl.CERT_NONE
except Exception:
    pass

def http_get(url, timeout=8, referer=None, binary=False):
    h = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        h["Referer"] = referer
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as r:
        data = r.read()
        if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
            data = gzip.decompress(data)
        return data if binary else data.decode("utf-8", "replace")

# ---------------- 首页比赛列表 ----------------
def parse_index(js_text):
    parts = js_text.split("document.write('<ul class=\"item play")
    out = []
    for p in parts[1:]:
        block = p.split("document.write('</ul>')")[0] + "document.write('</ul>')"
        lits = re.findall(r"document\.write\('(.*?)'\);", block, re.S)
        html = '<ul class="item play' + "".join(lits)
        # 属性在 document.write 的第一个字符串里（split 后紧跟 text 的部分）
        head_attr = p.split("')")[0]
        html_attr = head_attr
        m = {}
        lm = re.search(r'data-lid="([^"]+)"', html_attr); m["lid"] = lm.group(1) if lm else ""
        sm = re.search(r'data-start="([^"]+)"', html_attr); m["start"] = sm.group(1) if sm else ""
        ev = re.search(r'<li class="lab_events"[^>]*><span class="name">([^<]*)</span>', html)
        m["league"] = ev.group(1).strip() if ev else ""
        tm = re.search(r'<li class="lab_time">([^<]*)</li>', html); m["time"] = tm.group(1).strip() if tm else ""
        st = re.search(r'<div class="sub_status">.*?</div>', html)
        m["status"] = st.group(0) if st else ""
        hm = re.search(r'<li class="lab_team_home"><strong class="name">([^<]*)</strong>', html)
        m["home"] = hm.group(1).strip() if hm else ""
        aw = re.search(r'<li class="lab_team_away"><strong class="name">([^<]*)</strong>', html)
        m["away"] = aw.group(1).strip() if aw else ""
        chans = []
        for x in re.finditer(r'getPlayUrl\("(line\d)", "(\d+)"\)[^>]*>(?:<em[^>]*></em>)?<strong>([^<]+)</strong>', html):
            chans.append({"line": x.group(1), "gid": x.group(2), "label": x.group(3).strip()})
        m["channels"] = chans
        if chans or m["lid"]:
            out.append(m)
    return out

# ---------------- 比赛页入口 ----------------
def entries_from(line, gid):
    host = HOSTS[line]
    h = http_get(f"{host}/play/steam{gid}.html", referer=BASE + "/")
    ents = []
    for x in re.finditer(r'<a[^>]*data-play="([^"]*)"[^>]*>.*?<strong>([^<]+)</strong>', h):
        ents.append({"play": x.group(1), "label": x.group(2).strip()})
    return ents

def _resolve_play(line, play):
    host = HOSTS[line]
    if not play.startswith("/play/"):
        return None
    if play.startswith("/play/sm.html"):
        num = re.search(r"id=(\d+)", play)
        if not num:
            return None
        h = http_get(f"{host}/play/{num.group(1)}.html", referer=host + "/")
        m = re.search(r'src="(//demo\.songzenet\.com/msss\.html\?id=[^"]+)"', h)
        if not m:
            return None
        q = urllib.parse.parse_qs(urllib.parse.urlparse("https:" + m.group(1)).query)
        inner = urllib.parse.unquote(q.get("id", [""])[0])
        if inner.startswith("//"):
            inner = "https:" + inner
        return inner
    h = http_get(host + play, referer=host + "/")
    m = re.search(r'encodedStr\s*=\s*"([^"]+)"', h)
    if not m:
        return None
    return decrypt_token(m.group(1))[0]

def find_q_m(ents):
    q = m = None
    for e in ents:
        lab = e["label"].replace(" ", "")
        if "中文高清" in lab and ("Q" in lab or "q" in lab) and q is None:
            q = e
        elif "中文高清" in lab and ("M" in lab or "m" in lab) and m is None:
            m = e
    return q, m

def resolve_one(match):
    gid = match["gid"]
    out = []
    try:
        e1 = entries_from("line1", gid)
    except Exception:
        e1 = []
    try:
        e3 = entries_from("line3", gid)
    except Exception:
        e3 = []
    q1, m1 = find_q_m(e1)
    q3, m3 = find_q_m(e3)
    if q1:
        out.append(("中文高清Q", "line1", q1["play"]))
    if m1:
        out.append(("中文高清M", "line1", m1["play"]))
    if q3:
        out.append(("直播③", "line3", q3["play"]))
    elif m3:
        out.append(("直播③", "line3", m3["play"]))
    if q1:
        out.append(("直播①", "line1", q1["play"]))
    elif m1:
        out.append(("直播①", "line1", m1["play"]))
    # 无 Q/M 的比赛：若「高清直播」（pao）能解出流则优先；否则退回主播解说（sm）
    if not (q1 or m1):
        hd = []
        for e in e1:
            lab = e["label"].replace(" ", "")
            if "高清" in lab and "中文高清" not in lab and e["play"].startswith("/play/"):
                try:
                    u = _resolve_play("line1", e["play"])
                    if u:
                        hd.append((u, e))
                except Exception:
                    pass
        if hd:
            for u, e in hd[:2]:
                out.append(("高清直播", "line1", e["play"]))
        else:
            for e in [e for e in e1 if e["play"].startswith("/play/sm.html")][:2]:
                out.append(("主播解说", "line1", e["play"]))
    res, seen = [], set()
    for name, line, play in out:
        try:
            u = _resolve_play(line, play)
            if u and u not in seen:
                seen.add(u)
                res.append((name, u))
        except Exception:
            pass
    return match["title"], match["time"], res

# ---------------- 输出 ----------------
NAME_ORDER = {"中文高清Q": 0, "中文高清M": 1, "直播③": 2, "直播①": 3, "主播解说": 4}

def probe(urls):
    """并发探测 m3u8，返回 url 集合中 200 且以 #EXTM3U 开头的"""
    def one(u):
        try:
            b = http_get(u, timeout=8, binary=True)
            return u if b.startswith(b"#EXTM3U") else None
        except Exception:
            return None
    ok = set()
    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        for r in ex.map(one, urls):
            if r:
                ok.add(r)
    return ok

def build_output(do_probe=False):
    try:
        js = http_get(INDEX_JS, referer=BASE + "/")
    except Exception as e:
        return None, f"index fetch failed: {e}"
    matches = parse_index(js)
    import datetime
    now = datetime.datetime.now()
    def is_live(m):
        """只保留正在直播的比赛：以开赛时间为准（开赛后 3 小时内算正在直播）"""
        ts = m.get("start") or ""
        if not ts:
            return False
        try:
            dt = datetime.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
        except Exception:
            return False
        delta = (now - dt).total_seconds()
        return 0 <= delta <= 3 * 3600
    uniq, seen = [], set()
    for m in matches:
        if not m["channels"]:
            continue
        if not is_live(m):
            continue
        gid = m["channels"][0]["gid"]
        title = f'{m["league"]} {m["home"]}vs{m["away"]}'.strip()
        if title in seen:
            continue
        seen.add(title)
        uniq.append({"gid": gid, "title": title, "time": m["time"]})
    t0 = time.time()
    results = []
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for r in ex.map(resolve_one, uniq):
            results.append(r)
    alive = None
    if do_probe:
        allu = [u for _, _, g in results for _, u in g]
        alive = probe(allu)
    lines, count = [], 0
    for title, tm, got in results:
        got.sort(key=lambda x: NAME_ORDER.get(x[0], 99))
        if alive is not None:
            got = [(n, u) for n, u in got if u in alive]
        if not got:
            continue
        # 同一场比赛只保留一个频道名（MyTV 同名不同线路会合并为同一频道，左右键切源）
        prefix = f"{title} {tm}".strip()
        for i, (name, u) in enumerate(got):
            lines.append(f'#EXTINF:-1 group-title="{GROUP}",{prefix}')
            lines.append(u)
            count += 1
    if not lines:
        return None, "no playable streams"
    head = f"#EXTM3U x-tvg-url=\"\" name=\"{GROUP}\" updated=\"{time.strftime('%Y-%m-%d %H:%M')}\"\n"
    out = head + "\n".join(lines) + "\n"
    ok_matches = sum(1 for _, _, g in results if g)
    msg = f"{ok_matches}/{len(uniq)} matches, {count} lines, {round(time.time()-t0,1)}s"
    if alive is not None:
        msg += f", probe alive {len(alive)}"
    return out, msg

if __name__ == "__main__":
    do_probe = "--probe" in sys.argv
    out, msg = build_output(do_probe)
    print(msg, file=sys.stderr)
    if out:
        with open(OUTPUT, "w", encoding="utf-8") as f:
            f.write(out)
        print(f"written {OUTPUT} ({len(out)} bytes)", file=sys.stderr)
