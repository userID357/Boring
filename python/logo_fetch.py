#!/usr/bin/env python3
import re, json, gzip, hashlib, urllib.request, ssl, socket, os
from pathlib import Path
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).resolve().parent.parent
OUT      = ROOT / "output" / "logo"; OUT.mkdir(parents=True, exist_ok=True)
STATE_D = ROOT / "state";            STATE_D.mkdir(exist_ok=True)
STATE   = STATE_D / "logo_state.json"
RULES   = ROOT / "rules"
SOURCES = ROOT / "sources"

_orig = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [x for x in _orig(*a, **k) if x[0] == socket.AF_INET]
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

def bj():
    return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y%m%d-%H:%M")

def L(p):
    f = RULES / p if not str(p).startswith("/") else Path(p)
    if not f.exists(): return []
    return [x.strip() for x in f.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.startswith("#")]

def LS(p):  # sources 目录
    f = SOURCES / p
    if not f.exists(): return []
    return [x.strip() for x in f.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.startswith("#")]

def clean(s):
    return re.sub(r'[\s\-_]', '', s or '').upper()

def fetch(url, timeout=15):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
        "Accept": "*/*", "Accept-Encoding": "identity", "Connection": "close",
    })
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
        data = r.read()
    if data[:2] == b'\x1f\x8b':
        try: data = gzip.decompress(data)
        except Exception: pass
    return data

# ---- 归一（复用 rules/alias.json + epg_dead_alias.txt，不重拉 epg）----
alias = json.loads((RULES / "alias.json").read_text(encoding="utf-8")) if (RULES / "alias.json").exists() else {}
clean_alias_map = {}
for std, arr in alias.items():
    clean_alias_map.setdefault(clean(std), std)
    for a in (arr if isinstance(arr, list) else [arr]):
        clean_alias_map.setdefault(clean(a), std)
EPG_DEAD = set(L("epg_dead_alias.txt"))

def norm_name(s):
    s = str(s).strip()
    ck = clean(s)
    if ck in EPG_DEAD: return s
    if ck in clean_alias_map: return clean_alias_map[ck]
    return s

# ---- 图库模板：sources/logo_sources.txt，一行一个带 {name} ----
TPL = [x for x in LS("logo_sources.txt") if "{name}" in x]
print("LOGO templates", len(TPL), TPL)

def name_candidates(std):
    s = str(std); up = s.upper(); cands = [s]
    if up.startswith("CCTV"):
        m = re.match(r'(CCTV\d+)', up)
        if m and s != m.group(1): cands.insert(0, m.group(1))
        cands.append(s.replace('-', ''))
    else:
        cands.append(s.replace(' ', ''))
        cands.append(clean(s))
    seen=set(); out=[]
    for c in cands:
        if c and c not in seen: seen.add(c); out.append(c)
    return out

def is_mostly_transparent(data):
    try:
        from PIL import Image; import io
        im = Image.open(io.BytesIO(data)).convert("RGBA")
        w,h = im.size; px = im.getdata()
        return sum(1 for p in px if p[3] < 40) / (w*h) > 0.6
    except Exception:
        return False

# ---- 抽订阅里所有归一名 ----
names = set()
for line in LS("sources.txt"):
    parts = re.split(r'[\t\u3000]+|\s+', line, maxsplit=1)
    if len(parts) < 2: continue
    try: txt = fetch(parts[1].strip(), 15).decode("utf-8", "ignore")
    except Exception as e: print("LOGO src fail", parts[0], repr(e)); continue
    pending = None
    for ln in txt.splitlines():
        ln = ln.strip()
        if ln.startswith("#EXTINF"):
            seg = ln.split(",", 1); pending = seg[1].strip() if len(seg)>1 else None; continue
        if ln.startswith("#") or not ln: continue
        tag = pending or ""; pending = None
        if not tag:
            if "," in ln and not ln.startswith(("http","rtmp")): tag = ln.split(",",1)[0].strip()
            elif "\t" in ln: tag = ln.split("\t",1)[0].strip()
        if tag: names.add(norm_name(tag))

state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
got = 0
for std in sorted(names):
    dst = OUT / f"{std}.png"
    if dst.exists(): got += 1; continue
    ok = False
    for cand in name_candidates(std):
        for tpl in TPL:
            url = tpl.format(name=cand)
            try:
                data = fetch(url, 12)
                if data[:4] != b'\x89PNG': continue
                if is_mostly_transparent(data):
                    print("LOGO skip transparent", std, "<-", url[:70]); continue
                h = hashlib.md5(data).hexdigest()
                dup = None
                for f in os.listdir(OUT):
                    fp = OUT/f
                    if f.endswith('.png') and fp.stat().st_size==len(data) \
                       and hashlib.md5(fp.read_bytes()).hexdigest()==h:
                        dup = f; break
                if dup: print("LOGO dup", std, "==", dup); ok=True; break
                dst.write_bytes(data)
                state[std] = {"src": url, "t": bj(), "md5": h}
                print("LOGO ok", std, "<-", url[:70]); ok=True; got+=1; break
            except Exception: continue
        if ok: break
    if not ok: print("LOGO miss", std)

STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
print("LOGO done", got, "/", len(names), "-> output/logo/")
