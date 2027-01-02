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
import re, json, base64, time, sys, urllib.request, urllib.parse, ssl, gzip, datetime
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


# ---- 纯 Python AES-128-ECB 解密（GitHub Actions 没有 cryptography 时兜底） ----
_SBOX = [
0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16]

_RCON = [0x01,0x02,0x04,0x08,0x10,0x20,0x40,0x80,0x1B,0x36]

def _xtime(a):
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else (a << 1)

def _mul(a, b):
    r = 0
    while b:
        if b & 1: r ^= a
        a = _xtime(a); b >>= 1
    return r

def _expand_key(key):
    w = [list(key[i:i+4]) for i in range(0, len(key), 4)]
    for i in range(4, 44):
        t = w[i-1][:]
        if i % 4 == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[x] for x in t]
            t[0] ^= _RCON[i//4 - 1]
        w.append([w[i-4][j] ^ t[j] for j in range(4)])
    return [sum(w[4*r:4*r+4], []) for r in range(11)]

def _aes_ecb_decrypt_b64(b64str, key=b"abcdabcdabcdabcd"):
    ct = base64.b64decode(b64str)
    rk = _expand_key(key)
    out = bytearray()
    for off in range(0, len(ct), 16):
        blk = list(ct[off:off+16])
        blk = [blk[i] ^ rk[10][i] for i in range(16)]
        for r in range(9, -1, -1):
            # inverse shift rows
            blk = [blk[i] for i in (0,13,10,7,4,1,14,11,8,5,2,15,12,9,6,3)]
            blk = [_SBOX.index(b) for b in blk]
            blk = [blk[i] ^ rk[r][i] for i in range(16)]
            if r > 0:
                nb = blk[:]
                for c in range(4):
                    a0,a1,a2,a3 = nb[4*c:4*c+4]
                    blk[4*c+0] = _mul(a0,14)^_mul(a1,11)^_mul(a2,13)^_mul(a3,9)
                    blk[4*c+1] = _mul(a0,9)^_mul(a1,14)^_mul(a2,11)^_mul(a3,13)
                    blk[4*c+2] = _mul(a0,13)^_mul(a1,9)^_mul(a2,14)^_mul(a3,11)
                    blk[4*c+3] = _mul(a0,11)^_mul(a1,13)^_mul(a2,9)^_mul(a3,14)
        out += bytes(blk)
    return bytes(out)

def _aes_ecb_decrypt(b64str):
    out = _aes_ecb_decrypt_b64(b64str, STATUS_KEY)
    # PKCS7 去填充
    pad = out[-1] if out else 0
    if 1 <= pad <= 16 and out[-pad:] == bytes([pad]) * pad:
        out = out[:-pad]
    return out

# ---------------- 实时状态（jrs33 event 接口） ----------------
EVENT_URL = "https://im-imgs-bucket.oss-accelerate.aliyuncs.com/tmp/event?type=zqlq"
STATUS_KEY = b"abcdabcdabcdabcd"

def fetch_live_status():
    """返回 (finished_ids, status_by_event_id, status_text_map)。

    jrs33 首页 index.js 只有静态赛程（没有完场/进行中标记），真正的状态在
    `tmp/event?type=zqlq` 的 AES-ECB 加密 JSONP 响应里：
      finished: [event_id...]       已完场（整场结束）
      list.values: [id, sportid, ..., status, ...]
        status 0 = 未开始, 3 = 第?节进行中 ..., 26 = 完
    """
    try:
        raw = http_get(EVENT_URL, referer=BASE + "/")
    except Exception:
        return None
    m = re.match(r"[^(]*\((.*)\)\s*;?\s*$", raw.strip(), re.S)
    if not m:
        return None
    try:
        arr = json.loads(m.group(1))
        data = base64.b64decode(arr[0])
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        dec = Cipher(algorithms.AES(STATUS_KEY), modes.ECB()).decryptor()
        out = dec.update(data) + dec.finalize()
        out = out[:-out[-1]]
        info = json.loads(out.decode("utf-8", "replace"))
    except Exception:
        # 降级：没有 cryptography 时用纯 Python AES 实现
        try:
            info = json.loads(_aes_ecb_decrypt(arr[0]).decode("utf-8", "replace"))
        except Exception:
            return None
    finished = set(info.get("finished") or [])
    rows = (info.get("list") or {}).get("values") or []
    fields = (info.get("list") or {}).get("fields") or []
    idx = {name: i for i, name in enumerate(fields)}
    status = {}
    for r in rows:
        try:
            eid = r[idx["id"]]
            status[eid] = lambda k: r[idx[k]]
        except Exception:
            # store raw row so caller can read by field index
            pass
    return finished, rows, idx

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

    # 实时状态：jrs33 的 event 接口给出 finished 列表与每场 status
    live = fetch_live_status()
    finished = set()
    status_by_id = {}
    idx = {}
    if live:
        fin, rows, idx = live
        finished = fin
        for r in rows:
            try:
                status_by_id[r[idx["id"]]] = r[idx["status"]]
            except Exception:
                pass

    def event_id_of(m):
        """data-lid="1,2,3931929" 第三段为 event id"""
        parts = (m.get("lid") or "").split(",")
        try:
            return int(parts[2])
        except Exception:
            return None

    def is_live(m):
        """用 jrs33 实时状态判断：不在 finished 且 status 表示比赛进行中。"""
        eid = event_id_of(m)
        if eid is None:
            return False
        if eid in finished:
            return False
        st = status_by_id.get(eid)
        # status: 0=未开始, 26=完, 3/7/..=进行中（各节/中场等）
        return st not in (None, 0, 26, 27, 28, 29, 30, 31)
    def is_upcoming(m):
        """未开始的比赛：状态为 0（未开始）或还没开赛且不在 finished。"""
        eid = event_id_of(m)
        if eid is None or eid in finished:
            return False
        st = status_by_id.get(eid)
        if st is None:
            # 状态接口没有这场：用开赛时间粗略判断
            ts = m.get("start") or ""
            try:
                dt = datetime.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
                return dt > datetime.datetime.now()
            except Exception:
                return False
        return st == 0
    uniq, seen = [], set()
    for m in matches:
        if not m["channels"]:
            continue
        kind = "live" if is_live(m) else ("upcoming" if is_upcoming(m) else None)
        if not kind:
            continue
        gid = m["channels"][0]["gid"]
        title = f'{m["league"]} {m["home"]}vs{m["away"]}'.strip()
        if title in seen:
            continue
        seen.add(title)
        uniq.append({"gid": gid, "title": title, "time": m["time"], "lid": m.get("lid", ""), "kind": kind})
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
    live_n = up_n = 0
    for (title, tm, got), meta in zip(results, uniq):
        got.sort(key=lambda x: NAME_ORDER.get(x[0], 99))
        if alive is not None:
            got = [(n, u) for n, u in got if u in alive]
        if not got:
            continue
        # 同一场比赛只保留一个频道名（MyTV 同名不同线路会合并为同一频道，左右键切源）
        prefix = f"{title} {tm}".strip()
        if meta.get("kind") == "upcoming":
            prefix = "预告 " + prefix
            up_n += 1
        else:
            live_n += 1
        for i, (name, u) in enumerate(got):
            lines.append(f'#EXTINF:-1 group-title="{GROUP}",{prefix}')
            lines.append(u)
            count += 1
    if not lines:
        return None, "no playable streams"
    head = f"#EXTM3U x-tvg-url=\"\" name=\"{GROUP}\" updated=\"{time.strftime('%Y-%m-%d %H:%M')}\"\n"
    out = head + "\n".join(lines) + "\n"
    ok_matches = sum(1 for _, _, g in results if g)
    msg = f"{ok_matches}/{len(uniq)} matches ({live_n} live, {up_n} upcoming), {count} lines, {round(time.time()-t0,1)}s"
    if live is None:
        msg += " (status unavailable)"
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
