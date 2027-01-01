#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch Hebei TV official live channels (jishi / hebrts API) and build hebei.m3u.
Writes diagnostics with GitHub Actions ::error annotation on failure.
"""
import json, hashlib, time, urllib.request, urllib.error, sys, traceback

API = "https://api.cmc.hebrts.cn/cmsback/api/com/article/getArticleList?catalogId=32557&siteId=1"
API_FALLBACK = "https://console.cmc.hebtv.com/scms/api/com/article/getArticleList?catalogId=32557&siteId=1"
UA = "Mozilla/5.0 (Linux; Android 8.1.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/81.0.4044.138 Mobile Safari/537.36"
HEADERS = {"User-Agent": UA, "Referer": "https://www.hebtv.com/", "Accept": "application/json, text/plain, */*"}

def fetch(url, method="GET", timeout=20):
    data = b"" if method == "POST" else None
    req = urllib.request.Request(url, data=data, method=method, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")

def fetch_api():
    errors = []
    for url in (API, API_FALLBACK):
        for method in ("POST", "GET"):
            try:
                txt = fetch(url, method)
                if "returnData" in txt:
                    return txt, f"{method} {url}"
            except Exception as e:
                errors.append(f"{method} {url[:60]}: {type(e).__name__}: {e}")
    raise RuntimeError("API unreachable: " + " || ".join(errors[:4]))

def fetch_channels():
    txt, how = fetch_api()
    print("API OK via", how)
    d = json.loads(txt)
    news = d["returnData"]["news"]
    res = []
    for n in news:
        name = (n.get("name") or n.get("title") or "").strip()
        lv = (n.get("liveVideo") or [{}])[0]
        fm = (lv.get("formats") or [{}])[0]
        mv = (n.get("appCustomParams") or {}).get("movie") or {}
        ls = fm.get("liveStream"); lu = mv.get("liveUri"); lk = mv.get("liveKey")
        if not (ls and lu and lk):
            continue
        res.append((name, ls, lu, lk))
    return res

def get_playlist(ls, lu, lk, t):
    k = hashlib.md5((lu + lk + str(t)).encode()).hexdigest()
    url = f"{ls}?t={t}&k={k}"
    body = fetch(url)
    if "#EXTM3U" not in body:
        return None
    return url, body

def main():
    chans = fetch_channels()
    if not chans:
        print("no channels fetched"); sys.exit(1)
    t = int(time.time()) + 1800
    order = ["河北卫视", "经济生活", "河北都市", "文旅体育", "少儿科教", "三农频道", "三佳购物"]
    disp = {"河北卫视": "河北卫视", "经济生活": "河北经济生活", "河北都市": "河北都市",
            "文旅体育": "河北文旅体育", "少儿科教": "河北少儿科教",
            "三农频道": "河北三农（原农民频道）", "三佳购物": "河北三佳购物"}
    out = ["#EXTM3U"]
    for cname in order:
        hit = next((c for c in chans if c[0] == cname), None)
        if not hit:
            print("missing channel:", cname); continue
        r = get_playlist(hit[1], hit[2], hit[3], t)
        if not r:
            print("FAIL", cname); continue
        purl, _ = r
        out.append(f'#EXTINF:-1 group-title="河北",{disp.get(cname, cname)}')
        out.append(purl)
        print("OK", cname, purl[:100])
    if len(out) <= 1:
        print("nothing generated"); sys.exit(1)
    with open("hebei.m3u", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    print("wrote hebei.m3u, channels:", (len(out) - 1) // 2)

if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        tb = traceback.format_exc()
        print(tb)
        print("::error title=hebei-fetch::" + tb.replace(chr(10), " | ")[:900], flush=True)
        sys.exit(1)
