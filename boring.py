#!/usr/bin/env python3
import re, json, gzip, hashlib, urllib.request, urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"; OUT.mkdir(exist_ok=True)
STATE = ROOT / "link_state.json"

def bj(fmt="%Y%m%d-%H:%M"):
    return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime(fmt)

def L(p):
    f = ROOT / "rules" / p
    if not f.exists():
        return []
    return [x.strip() for x in f.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.startswith("#")]

def fetch(url, timeout=10):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0",
        "Accept-Encoding": "identity",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise urllib.error.HTTPError(url, r.status, "bad", r.headers, None)
        data = r.read()
    if data[:2] == b'\x1f\x8b':
        try:
            data = gzip.decompress(data)
        except Exception:
            pass
    return data

def clean(s):
    return re.sub(r'[\s\-_]', '', s).upper()

# ---------- 手写规则 ----------
alias = json.loads((ROOT / "alias.json").read_text(encoding="utf-8")) if (ROOT / "alias.json").exists() else {}
norm = []
for x in L("normalize.txt"):
    if "=>" not in x:
        continue
    a, b = x.split("=>", 1)
    norm.append((a.strip(), b.strip()))

clean_alias_map = {}
for k, v in alias.items():
    clean_alias_map.setdefault(clean(k), v)

# ---------- EPG 自动层（先查） ----------
epg_auto = {}
for ux in L("epg_sources.txt"):
    if not ux.lower().startswith("http"):
        continue
    try:
        raw = fetch(ux, 10)
        if raw[:3] == b'\xef\xbb\xbf':
            raw = raw[3:]
        root = ET.fromstring(raw.decode("utf-8", "ignore"))
        for ch in root.findall("channel"):
            cid = (ch.get("id") or "").strip()
            if not cid:
                continue
            epg_auto[cid] = cid
            for dn in ch.findall("display-name"):
                nm = (dn.text or "").strip()
                if nm:
                    epg_auto[nm] = cid
    except Exception:
        pass

epg_clean = {}
for k, v in epg_auto.items():
    epg_clean.setdefault(clean(k), v)

def norm_name(s):
    s = s.strip()
    ck = clean(s)
    if s in epg_auto:
        return epg_auto[s]
    if ck in epg_clean:
        return epg_clean[ck]
    for a, b in norm:
        if a in s:
            s = s.replace(a, b)
    ck2 = clean(s)
    if s in epg_auto:
        return epg_auto[s]
    if ck2 in epg_clean:
        return epg_clean[ck2]
    if s in alias:
        return alias[s]
    if ck2 in clean_alias_map:
        return clean_alias_map[ck2]
    return s

name_blk = set(L("channel_name_blacklist.txt"))
link_blk = [x.lower() for x in L("link_blacklist.txt")]
white = {}
for line in L("channel_name_whitelist.txt"):
    if "\t" not in line:
        continue
    c, g = line.split("\t", 1)
    white[norm_name(c)] = g.strip()

def link_bad(u):
    u = u.lower()
    if any(b in u for b in link_blk):
        return True
    if re.search(r'(720|640|480|360)[p_i]*\b', u):
        return True
    if '[' in u and ']' in u and re.search(r'\[[0-9a-f:.]+\]', u):
        return True
    if re.search(r'://[0-9a-f]*:[0-9a-f]*:[0-9a-f:]', u):
        return True
    return False

# ---------- 状态（只管 sources 订阅） ----------
state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}

def src_status(url):
    try:
        h = hashlib.md5(fetch(url, 6)).hexdigest()
    except Exception:
        return "离线"
    prev = state.get(url)
    state[url] = {"hash": h, "t": bj()}
    return "未知" if prev is None else "在线"

# ---------- 订阅清单（根 sources.txt） ----------
src_list = []
for line in (ROOT / "sources.txt").read_text(encoding="utf-8").splitlines():
    if not line.strip() or line.startswith("#"):
        continue
    # 兼容：真TAB / 多个空格 / 全角空格 分隔，取“第一段”和“最后一段(http开头)”
    parts = re.split(r'[\t\u3000]+|\s{1,}', line.strip(), maxsplit=1)
    if len(parts) < 2:
        continue
    alias = parts[0].strip()
    url = parts[1].strip()
    if not url.lower().startswith(("http", "rtmp")):
        continue
    src_list.append({"alias": alias, "url": url})


print("DEBUG src_file_exists", (ROOT / "sources.txt").exists())
print("DEBUG src_list", len(src_list), [s["alias"] for s in src_list[:5]])
if not src_list:
    print("DEBUG !! sources.txt 空或分隔符不是真TAB，检查根目录下 sources.txt")

# ---------- 拉订阅合并频道 ----------
raw_channels = []
for s in src_list:
    try:
        text = fetch(s["url"]).decode("utf-8", "ignore")
        print("DEBUG fetch OK", s["alias"], "len=", len(text), "head=", repr(text[:60]))
    except Exception as e:
        print("DEBUG fetch FAIL", s["alias"], repr(e))
        continue

    pending = None
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        if ln.startswith("#EXTINF"):
            seg = ln.split(",", 1)
            pending = seg[1].strip() if len(seg) > 1 else None
            continue
        if ln.startswith("#"):
            continue
        url = ln
        tag = pending or ""
        pending = None
        if not tag:
            if "," in url and not url.startswith(("http", "rtmp")):
                tag, url = [x.strip() for x in url.split(",", 1)]
            elif "\t" in url:
                tag, url = [x.strip() for x in url.split("\t", 1)]
            elif " " in url and not url.startswith("http"):
                tag, url = url.split(" ", 1)
                tag, url = tag.strip(), url.strip()
        if url.startswith("http") or url.startswith("rtmp"):
            raw_channels.append({"src": s["alias"], "tag": tag, "url": url})

print("DEBUG raw", len(raw_channels))
if raw_channels:
    r = raw_channels[0]
    print("DEBUG sample", r["src"], repr(r["tag"]), repr(r["url"][:60]), "->", repr(norm_name(r["tag"])))
else:
    print("DEBUG !! raw=0：订阅拉到了但没切出 http/rtmp 行，检查 m3u/txt 格式")
# ---------- 过滤归一分组 ----------
items = []
for r in raw_channels:
    ch = norm_name(r["tag"])
    if any(b in ch for b in name_blk):
        continue
    if link_bad(r["url"]):
        continue

    for k in white.keys():
        if not isinstance(k, str):
            print(f"DEBUG bad key: {k} type={type(k)}")

    # 防御 white 键异常，确保 ch 是字符串
    try:
        grp = white.get(str(ch))
    except TypeError:
        grp = None
# 如果 white 本身有列表键，上面仍可能崩，需清理 white


stamp = bj()

print("DEBUG kept", len(items), "white_hit", len([i for i in items]), "name_blk_size", len(name_blk))
if raw_channels and not items:
    print("DEBUG !! raw有但kept=0：全被 黑名单/链接黑名单/白名单未命中 干掉，看 o.txt 第3列归一名")

# ---------- o.txt（带归一名列，方便排查） ----------
o = [f"# 原始合并 o.txt  {stamp}  源={len(src_list)} 频道行={len(raw_channels)}"]
for r in raw_channels:
    o.append(f"{r['src']}\t{r['tag']}\t{norm_name(r['tag'])}\t{r['url']}")
(OUT / "o.txt").write_text("\n".join(o), encoding="utf-8")

# ---------- Boring.txt 重排+状态区 ----------
go  = L("group_order.txt")
uh  = L("uhdt_order.txt")
sat = L("satellite_order.txt")
hn  = L("henan_order.txt")

def sort_key(it):
    g = go.index(it["grp"]) if it["grp"] in go else 99
    c = it["ch"]
    if   it["grp"] == "超高清": s = uh.index(c)  if c in uh  else 99
    elif it["grp"] == "卫视":   s = sat.index(c) if c in sat else 99
    elif it["grp"] == "河南":   s = hn.index(c)  if c in hn  else 99
    else: s = 0
    return (g, s, c)

items.sort(key=sort_key)

b = [f"# Boring 重新分组  {stamp}"]
cur = None
for it in items:
    if it["grp"] != cur:
        b.append(f"{it['grp']},#genre#")
        cur = it["grp"]
    b.append(f"{it['ch']},{it['url']}")

b.append("")
b.append(f"{stamp},#genre#")
for s in src_list:
    b.append(f"{s['alias']}|{bj()}|{src_status(s['url'])}|")
(OUT / "Boring.txt").write_text("\n".join(b), encoding="utf-8")

STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
print("built", stamp, "src", len(src_list), "raw", len(raw_channels),
      "kept", len(items), "epg_auto", len(epg_auto))
