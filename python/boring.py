#!/usr/bin/env python3
# python/boring.py
import re, json, gzip, hashlib, urllib.request, ssl, socket, os
from pathlib import Path
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)
RULES = ROOT / "rules"
SOURCES = ROOT / "sources"
STATE_D = ROOT / "state"
STATE_D.mkdir(exist_ok=True)
STATE = STATE_D / "boring_state.json"

_orig = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [x for x in _orig(*a, **k) if x[0] == socket.AF_INET]
socket.setdefaulttimeout(15)
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE


def bj():
    return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y%m%d-%H:%M")


stamp = bj()


def L(p):
    f = RULES / p
    if not f.exists():
        return []
    return [x.strip() for x in f.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.startswith("#")]


def LS(p):
    f = SOURCES / p
    if not f.exists():
        return []
    return [x.strip() for x in f.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.startswith("#")]


def clean(s):
    return re.sub(r'[\s\-_]', '', s or '').upper()


def fetch(url, timeout=15):
    if not str(url).lower().startswith(('http://', 'https://')):
        raise ValueError(f"bad url: {url!r}")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    })
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
        data = r.read()
    if data[:2] == b'\x1f\x8b':
        try:
            data = gzip.decompress(data)
        except Exception:
            pass
    return data


# ---------- 规则加载 ----------
alias_path = RULES / "alias.json"
alias = json.loads(alias_path.read_text(encoding="utf-8")) if alias_path.exists() else {}
clean_alias_map = {}
for std, arr in alias.items():
    clean_alias_map.setdefault(clean(std), std)
    for a in (arr if isinstance(arr, list) else [arr]):
        clean_alias_map.setdefault(clean(a), std)

EPG_DEAD = set(L("epg_dead_alias.txt"))

WHITE = {}
for ln in L("channel_name_whitelist.txt"):
    if "\t" in ln:
        ch, grp = ln.split("\t", 1)
    elif "," in ln:
        ch, grp = ln.split(",", 1)
    else:
        continue
    WHITE[ch.strip()] = grp.strip()

epg_auto = {}
for ln in L("epg_auto_alias.txt"):
    if "\t" in ln:
        src, dst = ln.split("\t", 1)
        epg_auto[src.strip()] = dst.strip()

state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}

src_list = []
for ln in LS("sources.txt"):
    ln = ln.strip()
    if not ln:
        continue
    if "\t" in ln:
        alias_name, url = ln.split("\t", 1)
    elif "," in ln:
        alias_name, url = ln.split(",", 1)
    else:
        parts = re.split(r'\s+', ln, 1)
        if len(parts) == 2 and parts[1].lower().startswith(('http://', 'https://')):
            alias_name, url = parts[0], parts[1]
        else:
            alias_name, url = ln, ln
    url = url.strip()
    if not url.lower().startswith(('http://', 'https://')):
        print("DEBUG bad source line (skipped):", ln)
        continue
    src_list.append({"alias": alias_name.strip(), "url": url})


# ---------- 归一：16/16-4K + 4K/8K URL 强判 ----------
def norm_name(s, url=""):
    s = str(s).strip()
    t = clean(s)
    u = (url or "").lower()
    u_base = u.rstrip('/')

    # CCTV16 系：tag 带 4K 或 URL 带 164k / cctv16..4k / 结尾 4k
    if t.startswith("CCTV16") and (
        "4K" in t
        or "164k" in u
        or re.search(r'cctv16.*4k', u)
        or u_base.endswith('4k')
        or u_base.endswith('4k.m3u8')
    ):
        return "CCTV16-4K"

    # CCTV4K / CCTV8K：tag 裸 CCTV4/CCTV8 但 URL 带 4k/8k
    if re.fullmatch(r'CCTV(4|8)', t) and (
        'cctv4k' in u or 'cctv8k' in u
        or u_base.endswith('4k') or u_base.endswith('4k.m3u8')
        or u_base.endswith('8k') or u_base.endswith('8k.m3u8')
    ):
        return "CCTV4K" if ('4k' in u or 'cctv4k' in u) else "CCTV8K"

    if t in EPG_DEAD:
        return s
    if t in epg_auto:
        return epg_auto[t]
    if t in clean_alias_map:
        return clean_alias_map[t]
    return s


# ---------- 状态：在线判定 + 更新时间（恢复原逻辑） ----------
def src_status(url, body, alias=None):
    low = (url or "").lower()
    prev = state.get(url) or state.get(alias) or {}
    prev_t = prev.get("t")
    prev_md5 = prev.get("md5")

    # 在线判定：body 非 None 且 strip 非空即在线（m3u/txt/其他通用）
    ok_now = False
    txt = ""
    cur_md5 = None
    if body is not None:
        try:
            txt = body.decode("utf-8", "ignore") if isinstance(body, bytes) else str(body)
        except Exception:
            txt = str(body)
        if txt.strip():
            ok_now = True
        cur_md5 = hashlib.md5(body if isinstance(body, bytes) else txt.encode("utf-8")).hexdigest()
    up_t = None

    # raw 类：查该文件最后 commit 时间（北京时间）
    if "raw.githubusercontent" in low:
        if "raw.githubusercontent" in low:
        try:
            # 兼容两种写法：
            #   .../OWNER/REPO/refs/heads/BRANCH/PATH
            #   .../OWNER/REPO/BRANCH/PATH        ← 你现在这种
            m = re.match(
                r'https?://raw\.githubusercontent\.com/([^/]+)/([^/]+)/(?:refs/heads/)?([^/]+)/(.+)',
                url
            )
            if m:
                owner, repo, branch, path = m.groups()
                api = f"https://api.github.com/repos/{owner}/{repo}/commits"
                params = f"?sha={branch}&path={path}&per_page=1"
                req = urllib.request.Request(api + params, headers={
                    "User-Agent": "Mozilla/5.0",
                    "Accept": "application/vnd.github+json",
                })
                if os.environ.get("GH_TOKEN"):
                    req.add_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
                with urllib.request.urlopen(req, timeout=8, context=SSL_CTX) as r:
                    j = json.loads(r.read().decode("utf-8", "ignore"))
                if isinstance(j, list) and j:
                    dt = j[0]["commit"]["committer"]["date"]
                    d = datetime.fromisoformat(dt.replace("Z", "+00:00"))
                    bjt = d.astimezone(timezone(timedelta(hours=8)))
                    up_t = bjt.strftime("%Y%m%d-%H:%M")
            else:
                print("DEBUG raw url not matched", url[:80])
        except Exception as e:
            print("DEBUG commits fail", url[:60], repr(e)[:120])
            up_t = prev_t

    # 自建类（含未来其他格式）：首次空，再次比 md5
    if not prev_md5:
        up_t = None                      # 首次：空
    else:
        if cur_md5 and cur_md5 != prev_md5:
            up_t = stamp                 # 内容变了 → 本次跑批时间
        else:
            up_t = prev_t                # 没变 → 沿用
    st = "在线" if ok_now else "离线"
    state[url] = {"t": up_t, "md5": cur_md5, "st": st}
    return st, up_t

# ---------- 拉订阅（m3u + txt 双兼容）----------
raw_channels = []
src_body = {}
for s in src_list:
    try:
        body = fetch(s["url"], 12)
        src_body[s["url"]] = body
        txt = body.decode("utf-8", "ignore") if isinstance(body, bytes) else str(body)

        for line in txt.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("#EXT") or line.startswith("#"):
                continue
            if "," in line:
                tag, url = line.split(",", 1)
                tag, url = tag.strip(), url.strip()
            else:
                # txt 纯 URL 行：末段当临时 tag，后面 norm_name+白名单筛
                url = line
                tag = line.rstrip('/').split('/')[-1]
            if url.lower().startswith(('http://', 'https://')):
                raw_channels.append((tag, url, s["alias"]))
    except Exception as e:
        src_body[s["url"]] = None
        print("DEBUG fetch FAIL", s["alias"], repr(e)[:80])

print("DEBUG raw_channels", len(raw_channels))

# ---------- 过滤 + 分组 ----------
items = []
seen = set()
for tag, url, src_alias in raw_channels:
    ch = norm_name(tag, url)          # ★ url 传进去做 4K 强判
    grp = WHITE.get(ch)
    if not grp:
        continue
    if url in seen:
        continue
    seen.add(url)
    items.append({"ch": ch, "url": url, "grp": grp})


# ---------- 输出 Boring.txt ----------
b = [f"# Boring 重新分组  {stamp}"]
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

cur = None
for it in items:
    if it["grp"] != cur:
        b.append(f"{it['grp']},#genre#")
        cur = it["grp"]
    b.append(f"{it['ch']},{it['url']}")

# 状态区：单组、组头=跑批时间+空格、行内 别名 时间 在线--,dummy://status
b.append(f"{stamp}--,#genre#")
for s in src_list:
    st, up_t = src_status(s["url"], src_body.get(s["url"]), s["alias"])
    b.append(f"{s['alias']} {up_t or '-'} {st}--,dummy://status")

(OUT / "Boring.txt").write_text("\n".join(b), encoding="utf-8")
STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
print("built", stamp, "src", len(src_list), "raw", len(raw_channels),
      "kept", len(items), "epg_auto", len(epg_auto))
