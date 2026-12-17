#!/usr/bin/env python3
import re, json, gzip, hashlib, urllib.request, urllib.error, urllib.parse, os, ssl, socket
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path

GH_TOKEN = os.environ.get("GITHUB_TOKEN", "")
print("DEBUG GH_TOKEN", "set" if GH_TOKEN else "EMPTY")

# 强制 IPv4，避免 Actions 走 IPv6 导致自建站连接拒
_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [
    x for x in _orig_getaddrinfo(*a, **k) if x[0] == socket.AF_INET
]
# 自建站自签/证书链不全时不炸
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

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

def _headers(url):
    sp = urllib.parse.urlsplit(url)
    return {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": f"{sp.scheme}://{sp.netloc}/",
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "identity",
    }

def fetch(url, timeout=10):
    req = urllib.request.Request(url, headers=_headers(url))
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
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

EPG_DEAD = set(x.strip() for x in L("epg_dead_alias.txt"))

clean_alias_map = {}
for std, aliases in alias.items():
    ck_std = clean(std)
    clean_alias_map.setdefault(ck_std, std)      # 标准名自身也能命中
    for a in aliases:
        clean_alias_map.setdefault(clean(a), std)  # 别名 → 标准名

# ---------- EPG 自动层（仅用于归一查表，不输出 epg 文件） ----------
epg_auto = {}
epg_suspect = []
for ux in L("epg_sources.txt"):
    if not ux.lower().startswith("http"):
        continue
    try:
        raw = fetch(ux, 10)
        if raw[:3] == b'\xef\xbb\xbf':
            raw = raw[3:]
        root = ET.fromstring(raw.decode("utf-8", "ignore"))
    except Exception:
        continue
    for ch in root.findall("channel"):
        cid = (ch.get("id") or "").strip()
        if not cid:
            continue
        # 纯数字 id 不塞中文名映射（候选导出，不硬拦）
        names = [(dn.text or "").strip() for dn in ch.findall("display-name")]
        names = [n for n in names if n and n not in EPG_DEAD]
        if re.fullmatch(r'\d+', cid):
            for n in names:
                if not re.fullmatch(r'\d+', n):
                    epg_suspect.append(("数字id", n, cid))
            continue
        # 同一 cid 多中文名 → 候选冲突
        cn = [n for n in names if re.search(r'[\u4e00-\u9fa5]', n)]
        if len(cn) > 1:
            epg_suspect.append(("多中文名", cid, cn))
        epg_auto.setdefault(cid, cid)
        for nm in names:
            if nm in EPG_DEAD:
                continue
            epg_auto.setdefault(nm, cid)

# 导出脏候选到文件，方便你下次往 epg_dead_alias.txt 里抄
_sus_lines = ["# EPG 可疑映射（脚本生成，人工确认后抄进 rules/epg_dead_alias.txt）",
              f"# 生成时间 {bj()}", ""]
for row in epg_suspect:
    _sus_lines.append(" | ".join(map(str, row)))
(OUT / "epg_suspect.txt").write_text("\n".join(_sus_lines), encoding="utf-8")
print("DEBUG epg_suspect", len(epg_suspect), "-> output/epg_suspect.txt")
print("DEBUG epg_dead_loaded", len(EPG_DEAD), sorted(EPG_DEAD)[:10])

epg_clean = {}
for k, v in epg_auto.items():
    epg_clean.setdefault(clean(k), v)

def _first(x):
    return x[0] if isinstance(x, list) and x else x

def norm_name(s):
    s = _first(s)
    s = str(s).strip()
    ck = clean(s)
    if s in epg_auto:
        return _first(epg_auto[s])
    if ck in epg_clean:
        return _first(epg_clean[ck])
    if s in alias:                    # 源 tag 正好是标准名
        return s
    if ck in clean_alias_map:         # 源 tag 是别名 → 反查标准名
        return clean_alias_map[ck]
    return s

white = {}
for line in L("channel_name_whitelist.txt"):
    if "\t" not in line:
        continue
    c, g = line.split("\t", 1)
    k = norm_name(c.strip())
    white[str(k)] = _first(g.strip())

def link_bad(u):
    u = u.lower()
    if re.search(r'(720|640|480|360)[p_i]*\b', u):
        return True
    if '[' in u and ']' in u and re.search(r'\[[0-9a-f:.]+\]', u):
        return True
    if re.search(r'://[0-9a-f]*:[0-9a-f]*:[0-9a-f:]', u):
        return True
    return False

# ---------- 状态 ----------
state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}

def is_gh(u):
    u = u.lower()
    return "raw.githubusercontent" in u or ("github" in u and "api.github" not in u)

def gh_file_push_time(url):
    url = url.strip().split('?')[0].split('#')[0]
    m = re.match(
        r'https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/(?:refs/heads/([^/]+)/)?(.+)',
        url, re.I
    )
    if not m:
        print("DEBUG gh_no_match", url[:80]); return ""
    owner, repo, branch, path = m.group(1), m.group(2), m.group(3), m.group(4)
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/vnd.github+json"}
    if GH_TOKEN:
        headers["Authorization"] = f"Bearer {GH_TOKEN}"
    def _ask(api):
        try:
            req = urllib.request.Request(api, headers=headers)
            with urllib.request.urlopen(req, timeout=8, context=SSL_CTX) as r:
                raw = r.read().decode("utf-8","ignore")
                print("DEBUG gh_raw", api[:90], "->", raw[:120])
                d = json.loads(r.read().decode("utf-8", "ignore"))
            if isinstance(d, list) and d:
                return d[0]["commit"]["committer"]["date"][:31]
        except Exception as e:
            print("DEBUG gh_api_fail", owner, repo, path[:40], repr(e))
        return ""
    api = f"https://api.github.com/repos/{owner}/{repo}/commits?path={urllib.parse.quote(path)}&per_page=1"
    if branch:
        api += f"&sha={urllib.parse.quote(branch)}"
    t = _ask(api)
    if t:
        return t
    # 兜底：raw 第3段当分支重试
    parts = url.split('/')
    if len(parts) >= 6:
        maybe = parts[5]
        if maybe and maybe != 'refs':
            api2 = (f"https://api.github.com/repos/{owner}/{repo}/commits"
                    f"?path={urllib.parse.quote(path)}&sha={urllib.parse.quote(maybe)}&per_page=1")
            t = _ask(api2)
    return t

def src_status(url):
    try:
        req = urllib.request.Request(url, headers=_headers(url))
        with urllib.request.urlopen(req, timeout=6, context=SSL_CTX) as r:
            if r.status != 200:
                return "离线", state.get(url, {}).get("up_t", "")
            try:
                body = r.read()
            except Exception:
                body = b""   # 读失败不影响“能开=在线”
    except Exception:
        return "离线", state.get(url, {}).get("up_t", "")

    prev = state.get(url, {})
    old_hash = prev.get("hash", "")
    old_up   = prev.get("up_t", "")
    
    if is_gh(url):
        fresh = gh_file_push_time(url)          # 必须真查 API
        if fresh:
            up_t = fresh
            state[url] = {"t": bj(), "hash": "", "up_t": up_t}
            return "在线", up_t
        # 首次查不到 = 异常，不写空进 state 冒充成功
        print("DEBUG gh_first_empty", url[:80], "old_up=", old_up or "-")
        up_t = old_up                            # 老值有就留，没有就空（但日志已报警）
        state[url] = {"t": bj(), "hash": "", "up_t": up_t}
        return "在线", up_t

    h = hashlib.md5(body).hexdigest() if body else old_hash
    if not old_hash:
        up_t = bj()
    elif h and h != old_hash:
        up_t = bj()
    else:
        up_t = old_up
    state[url] = {"t": bj(), "hash": h, "up_t": up_t}
    return "在线", up_t

# ---------- 订阅清单（空格/TAB/全角空格都认） ----------
src_list = []
for line in (ROOT / "sources.txt").read_text(encoding="utf-8").splitlines():
    if not line.strip() or line.startswith("#"):
        continue
    parts = re.split(r'[\t\u3000]+|\s+', line.strip(), maxsplit=1)
    if len(parts) < 2:
        continue
    alias_name = parts[0].strip()
    url = parts[1].strip()
    if not url.lower().startswith(("http", "rtmp")):
        continue
    src_list.append({"alias": alias_name, "url": url})

print("DEBUG src_file_exists", (ROOT / "sources.txt").exists())
print("DEBUG src_list", len(src_list), [s["alias"] for s in src_list[:5]])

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
    r0 = raw_channels[0]
    print("DEBUG sample", r0["src"], repr(r0["tag"]), repr(r0["url"][:60]), "->", repr(norm_name(r0["tag"])))

# ---------- 过滤归一分组（白名单唯一收件；完整URL去重） ----------
items = []
seen_url = set()
drop_link = 0
drop_white = 0
drop_dup = 0
for r in raw_channels:
    ch = norm_name(r["tag"])
    ch = str(_first(ch))
    if link_bad(r["url"]):
        drop_link += 1
        continue
    if r["url"] in seen_url:
        drop_dup += 1
        continue
    seen_url.add(r["url"])
    grp = white.get(ch)
    if not grp:
        drop_white += 1
        continue
    items.append({"src": r["src"], "tag": r["tag"], "ch": ch, "url": r["url"], "grp": _first(grp)})

print("DEBUG kept", len(items), "drop_link", drop_link,
      "drop_white", drop_white, "drop_dup", drop_dup)
if raw_channels and not items:
    print("DEBUG !! raw有但kept=0：看 o.txt 第3列归一名 vs 白名单键，或 link_bad 误杀")

stamp = bj()

# ---------- o.txt ----------
o = [f"# 原始合并 o.txt  {stamp}  源={len(src_list)} 频道行={len(raw_channels)}"]
for r in raw_channels:
    o.append(f"{r['src']}\t{r['tag']}\t{norm_name(r['tag'])}\t{r['url']}")
(OUT / "o.txt").write_text("\n".join(o), encoding="utf-8")

# ---------- Boring.txt ----------
go   = L("group_order.txt")
uh   = L("uhdt_order.txt")
sat  = L("satellite_order.txt")
hn   = L("henan_order.txt")
cctv = L("cctv_order.txt")

def sort_key(it):
    g = go.index(it["grp"]) if it["grp"] in go else 99
    c = it["ch"]
    if   it["grp"] == "超高清": s = uh.index(c)   if c in uh   else 99
    elif it["grp"] == "卫视":   s = sat.index(c)  if c in sat  else 99
    elif it["grp"] == "河南":   s = hn.index(c)   if c in hn   else 99
    elif it["grp"] == "央视":   s = cctv.index(c) if c in cctv else 99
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

# 状态区：单组、无空行、组头=跑批时间+空格（防与频道组头重名）、行内无前缀字
b.append(f"{stamp} ,#genre#")
for s in src_list:
    st, up_t = src_status(s["url"])
    b.append(f"{s['alias']} {st} {up_t or '-'},dummy://status")
(OUT / "Boring.txt").write_text("\n".join(b), encoding="utf-8")

STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
print("built", stamp, "src", len(src_list), "raw", len(raw_channels),
      "kept", len(items), "epg_auto", len(epg_auto))
