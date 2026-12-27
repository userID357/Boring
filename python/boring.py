#!/usr/bin/env python3
# python/boring.py
import re, json, gzip, hashlib, urllib.request, ssl, socket, os, urllib.error, urllib.parse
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


def LW(p):
    """白名单专用：保留原始行（含 # 注释行），不 strip 掉 # 行"""
    f = RULES / p
    if not f.exists():
        return []
    return [x.rstrip("\n") for x in f.read_text(encoding="utf-8").splitlines()]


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
    with urllib.request.urlopen(req, timeout=15, context=SSL_CTX) as r:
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

EPG_DEAD = set(L("epg_dead_alias.txt"))   # 脏归一名黑名单，先挡

# ---------- 白名单树形：# 下一行=组名，组名下面到下一个 # = 该组频道 ----------
WHITE = {}          # 标准名 -> 组名
GRP_ORDER = []      # 组出现顺序
CH_ORDER = {}       # 组 -> [标准名,...] 按白名单顺序

_raw_wl = LW("channel_name_whitelist.txt")
_i = 0
_cur = None
while _i < len(_raw_wl):
    line = _raw_wl[_i].strip()
    if not line:
        _i += 1
        continue
    if line.startswith("#"):
        # 找 # 之后第一行非空非# 作为组名
        _j = _i + 1
        grp = None
        while _j < len(_raw_wl):
            nxt = _raw_wl[_j].strip()
            if not nxt:
                _j += 1
                continue
            if nxt.startswith("#"):
                break
            grp = nxt
            break
        if grp:
            _cur = grp
            if _cur not in GRP_ORDER:
                GRP_ORDER.append(_cur)
                CH_ORDER[_cur] = []
            _i = _j + 1   # 跳过组名行，从组名下一行开始收频道
            continue
        else:
            _i += 1
            continue
    # 普通频道行
    std = clean_alias_map.get(clean(line), line)
    std = re.sub(r"\s+", " ", std).strip()
    if std and _cur:
        if std not in WHITE:
            WHITE[std] = _cur
            CH_ORDER[_cur].append(std)
    _i += 1

# ---------- 源 ----------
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
    alias_name = alias_name.strip()
    url = url.strip()
    if not url.lower().startswith(('http://', 'https://')):
        print("DEBUG bad source line (skipped):", ln)
        continue
    src_list.append({"alias": alias_name or url, "url": url})

print("DEBUG src_list", len(src_list))


# ---------- 归一：dead 挡脏 → alias.json 兜底（无 epg_auto） ----------
def norm_name(s, url=""):
    s = str(s).strip()
    t = clean(s)
    u = (url or "").lower()
    u_base = u.rstrip('/')

    if t.startswith("CCTV16") and (
        "4K" in t
        or "164k" in u
        or re.search(r'cctv16.*4k', u)
        or u_base.endswith('4k')
        or u_base.endswith('4k.m3u8')
    ):
        return "CCTV16-4K"

    if re.fullmatch(r'CCTV(4|8)', t) and (
        'cctv4k' in u or 'cctv8k' in u
        or u_base.endswith('4k') or u_base.endswith('4k.m3u8')
        or u_base.endswith('8k') or u_base.endswith('8k.m3u8')
    ):
        return "CCTV4K" if ('4k' in u or 'cctv4k' in u) else "CCTV8K"

    if t in EPG_DEAD:
        return s                      # 脏归一名原样放行，不污染
    if t in clean_alias_map:
        return clean_alias_map[t]
    return s

# ---------- 状态 ----------
def src_status(url, body, alias=None):
    low   = url.split("#")[0].split("?")[0].lower()
    clean = url.split("#")[0].split("?")[0]
    is_gh = ("raw.githubusercontent" in low) or ("github.com" in low and "/blob/" in low)

    prev     = state.get(url, {})
    prev_md5 = prev.get("md5")
    prev_up  = prev.get("up_t") or ""

    # 1) 能不能打开 = online/offline（唯一判据）
    if body is not None:
        ok_open, cur_body = True, body
    else:
        try:
            rq = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(rq, timeout=10, context=SSL_CTX) as r:
                cur_body = r.read()
            ok_open = True
        except Exception as e:
            print("DEBUG open fail", alias, repr(e)[:120])
            ok_open, cur_body = False, ""

    # 离线：up_t 直接空，不保旧
    if not ok_open:
        state[url] = {"md5": prev_md5, "up_t": ""}
        return ("离线", "")

    st = "在线"

    # 2) GitHub 分支：内联取该路径最近 commit 北京时间，不比 md5
    if is_gh:
        m = re.match(r'https?://raw\.githubusercontent\.com/([^/]+)/([^/]+)/(?:refs/heads/)?([^/]+)/(.+)', clean) \
            or re.match(r'https?://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)', clean)
        up_t = prev_up
        if m:
            owner, repo, branch, path = m.groups()
            branch = branch.replace("refs/heads/", "", 1)
            path   = path.lstrip("/")
            tok = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
            h = {"User-Agent": "Mozilla/5.0", "Accept": "application/vnd.github+json"}
            if tok:
                h["Authorization"] = "Bearer " + tok
            try:
                api = f"https://api.github.com/repos/{owner}/{repo}/commits?sha={urllib.parse.quote(branch)}&path={urllib.parse.quote(path)}&per_page=1"
                req = urllib.request.Request(api, headers=h)
                with urllib.request.urlopen(req, timeout=10, context=SSL_CTX) as r:
                    j = json.loads(r.read().decode("utf-8", "ignore"))
                if isinstance(j, list) and j:
                    c = j[0].get("commit", {})
                    d = c.get("committer") or c.get("author")
                    if d and d.get("date"):
                        up_t = (datetime.fromisoformat(d["date"].replace("Z", "+00:00"))
                                + timedelta(hours=8)).strftime("%Y%m%d-%H:%M")
                else:
                    print("DEBUG gh empty", alias)
            except Exception as e:
                print("DEBUG gh api", alias, repr(e)[:120])
        else:
            print("DEBUG gh regex fail", alias)
        state[url] = {"md5": prev_md5, "up_t": up_t}
        return (st, up_t)

    # 3) 自建分支：md5 内联，变则当前北京，没变保旧，首次空
    if cur_body:
        _raw = cur_body.encode("utf-8", "ignore") if isinstance(cur_body, str) else cur_body
        cur_md5 = hashlib.md5(_raw).hexdigest()
    else:
        cur_md5 = None
    now_bj  = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y%m%d-%H:%M")
    if prev_md5 is None:
        up_t = ""
    elif cur_md5 == prev_md5:
        up_t = prev_up
    else:
        up_t = now_bj
    state[url] = {"md5": cur_md5, "up_t": up_t}
    return (st, up_t)
    
# ---------- 拉订阅 ----------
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
    ch = norm_name(tag, url)
    grp = WHITE.get(ch)
    if not grp:
        continue
    if url in seen:
        continue
    seen.add(url)
    items.append({"ch": ch, "url": url, "grp": grp})


# ---------- 排序：组序/组内序 全查白名单表 ----------
_grp_idx = {g: i for i, g in enumerate(GRP_ORDER)}
_ch_idx = {g: {c: i for i, c in enumerate(lst)} for g, lst in CH_ORDER.items()}

def sort_key(it):
    return (_grp_idx.get(it["grp"], 99),
            _ch_idx.get(it["grp"], {}).get(it["ch"], 99),
            it["ch"])

items.sort(key=sort_key)


# ---------- 输出 Boring.txt ----------
b = [f"# Boring 重新分组  {stamp}"]
cur = None
for it in items:
    if it["grp"] != cur:
        b.append(f"{it['grp']},#genre#")
        cur = it["grp"]
    b.append(f"{it['ch']},{it['url']}")

b.append(f"{stamp},#genre#")
for s in src_list:
    _body = src_body.get(s["url"])
    _ret = src_status(s["url"], _body, s["alias"])
    if _ret is None or len(_ret) != 2:
        st, up_t = ("no_return", 0)
        print(f"WARN None return: {s['alias']} body_none={_body is None}")
    else:
        st, up_t = _ret
    b.append(f"{s['alias']} {up_t or '-'} {st},dummy://status")

(OUT / "Boring.txt").write_text("\n".join(b), encoding="utf-8")
STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
print("built", stamp, "src", len(src_list), "raw", len(raw_channels),
      "kept", len(items), "groups", GRP_ORDER)
