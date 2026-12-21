#!/usr/bin/env python3
# python/logo_fetch.py
import re, json, hashlib, urllib.request, ssl, socket, os, sys, unicodedata
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output" / "logo"
OUT.mkdir(parents=True, exist_ok=True)
STATE_D = ROOT / "state"
STATE_D.mkdir(exist_ok=True)
STATE = STATE_D / "logo_state.json"
FP    = STATE_D / "logo_fp.json"
RULES = ROOT / "rules"
SOURCES = ROOT / "sources"

_orig = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [x for x in _orig(*a, **k) if x[0] == socket.AF_INET]
socket.setdefaulttimeout(15)
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

FORCE = "--force" in sys.argv

def bj():
    return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y%m%d-%H:%M")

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

def fetch(url, timeout=8):
    if not str(url).lower().startswith(('http://', 'https://')):
        raise ValueError(f"bad url {url!r}")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
        "Accept": "image/png,*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    })
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
        data = r.read()
    return data

# ---------- 规则 ----------
alias_path = RULES / "alias.json"
alias = json.loads(alias_path.read_text(encoding="utf-8")) if alias_path.exists() else {}
clean_alias_map = {}
for std, arr in alias.items():
    clean_alias_map.setdefault(clean(std), std)
    for a in (arr if isinstance(arr, list) else [arr]):
        clean_alias_map.setdefault(clean(a), std)

EPG_DEAD = set(L("epg_dead_alias.txt"))
ARC_DIGITAL = set(L("logo_redwhite_digital.txt"))
SUX_DIG = {}
for ln in L("suxuang_digital_alias.txt"):
    if "\t" in ln:
        a,b = ln.split("\t",1); SUX_DIG[a.strip()] = b.strip()

TPL = [x for x in LS("logo_sources.txt") if "{name}" in x]
print("LOGO templates", len(TPL), TPL)
print("LOGO redwhite-digital", len(ARC_DIGITAL))
print("LOGO suxuang-digital-alias", len(SUX_DIG))

# ---------- 图像判定 ----------
def is_mostly_transparent(data):
    try:
        from PIL import Image; import io
        im = Image.open(io.BytesIO(data)).convert("RGBA")
        w,h = im.size
        return sum(1 for p in im.getdata() if p[3] < 40) / (w*h) > 0.6
    except Exception:
        return False

def is_redwhite(data):
    """
    央视红白标判定：白/透明为底，红色为点缀（哪怕只有字母 C 一块红），
    不允许出现大面积蓝/绿/黄/黑等第三色。
    """
    try:
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(data)).convert("RGBA")
        im.thumbnail((96, 96))
        px = list(im.getdata())
        red = white = dark = color3 = opaque = 0
        for r, g, b, a in px:
            if a < 100:          # 透明底不算
                continue
            opaque += 1
            mx, mn = max(r, g, b), min(r, g, b)
            if r > 130 and r > g + 50 and r > b + 50:
                red += 1
            elif r > 220 and g > 220 and b > 220:
                white += 1
            elif mx < 70:                      # 近黑
                dark += 1
            elif mx - mn > 40:                 # 蓝/绿/黄等彩色
                color3 += 1
            # 其余（浅灰抗锯齿）不计入 color3
        if opaque < 30:
            return False
        rt, wt = red/opaque, white/opaque
        third = (dark + color3) / opaque
        # 红：有就行（>=1%）；白：底或字都行（>=15%）；第三色大面积毙
        return rt >= 0.01 and wt >= 0.15 and third <= 0.20
    except Exception:
        return False

def need_redwhite(std, grp):
    s = str(std).strip()
    if grp == "央视": return True
    if grp == "超高清" and s.upper().startswith("CCTV"): return True
    if grp == "数字" and s in ARC_DIGITAL: return True
    return False

# ---------- 名字工具 ----------
def _defull(s):
    return unicodedata.normalize('NFKC', str(s or '')).strip()

def _basekey(s):
    s = _defull(s)
    s = re.sub(r'[（(].*?[)）]', '', s)
    s = re.sub(r'[\s\-_+．.]', '', s)
    return s.upper()

_REPAIR = [('PLUS','+'),('加','+'),('体育','Sports'),('SPORTS','Sports'),
           ('奥林匹克','Olympic'),('OLYMPIC','Olympic'),('电影','Movie'),('MOVIE','Movie'),
           ('少儿','Kids'),('KIDS','Kids'),('纪录','Documentary'),('DOCUMENTARY','Documentary'),
           ('新闻','News'),('NEWS','News'),('财经','Finance'),('FINANCE','Finance')]

def name_candidates(std):
    s = _defull(std)
    # 16-4K 短路：只认带4K文件名，绝不回退 CCTV16
    if _basekey(std) == "CCTV164K":
        return ["CCTV16-4K", "CCTV164K", "-CCTV16-4K", "cctv16-4k", "cctv164k"]
    # 数字组 suxuang 缩写注入
    cands = [s, s.replace('＋','+'), s.replace('+',' '), s.replace(' ',''), s.replace(' ','+'),
             s.replace('-',''), s.replace('-','+'), s.replace('_',''),
             '-'+s, '-'+s.replace('+',' '), '-'+s.replace(' ','')]
    cands += [std, "CCTV"+std, "-CCTV"+std, "CCTV-"+std]
    # alias 反向别名注入
    bk = _basekey(std)
    for k,v in clean_alias_map.items():
        if v == std or _basekey(v) == bk:
            cands.append(k)
    base = re.sub(r'[（(].*?[)）]', '', s).strip()
    if base != s:
        cands += [base, '-'+base]
    for suf in ('高清','标清','超高清','UHD','4K','8K'):
        if base.upper().endswith(suf.upper()):
            cands.append(base[:-len(suf)].strip()); cands.append('-'+base[:-len(suf)].strip())
    extra=[]
    for c in list(cands):
        cc=c
        for a,b in _REPAIR: cc=re.sub(a,b,cc,flags=re.I)
        if cc!=c: extra += [cc, '-'+cc]
    cands += extra
    cands += [c.lower() for c in list(cands)]
    cands += [c.capitalize() for c in list(cands)]
    seen=set(); out=[]
    for c in cands:
        c=c.strip()
        if not c: continue
        k=_basekey(c)
        if k in seen: continue
        seen.add(k); out.append(c)
    return out

# ---------- 读 Boring ----------
names={}; cur=None
_bor = OUT.parent / "Boring.txt"
if _bor.exists():
    for ln in _bor.read_text(encoding="utf-8").splitlines():
        ln=ln.strip()
        if not ln or ln.startswith("#"): continue
        if ln.endswith("#genre#"):
            cur=ln.split(",",1)[0].strip(); continue
        if ",dummy://status" in ln: continue
        if "," not in ln: continue
        ch=ln.split(",",1)[0].strip()
        if ch: names[ch]=cur
else:
    print("LOGO WARN Boring.txt missing; run boring.py first")
print("LOGO target channels", len(names))

# ---------- 指纹：源变/强制 → 全量；频道变 → 增量增减 ----------
src_fp  = hashlib.md5("".join(TPL).encode()).hexdigest()
chan_fp = hashlib.md5("".join(sorted(names.keys())).encode()).hexdigest()
old_fp  = json.loads(FP.read_text(encoding="utf-8")) if FP.exists() else {}
full = FORCE or old_fp.get("sources") != src_fp
if full:
    print("LOGO full rebuild (sources changed or --force)")
    for f in list(os.listdir(OUT)):
        if f.endswith('.png'): (OUT/f).unlink()
    state = {}
else:
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    alive = set(names.keys())
    for f in list(os.listdir(OUT)):
        if f.endswith('.png') and f[:-4] not in alive:
            (OUT/f).unlink(); state.pop(f[:-4], None)
            print("LOGO drop removed channel", f)

got=0
for std in sorted(names):
    dst = OUT / f"{std}.png"
    if dst.exists() and not full:
        prev = state.get(std, {})
        prev_src = prev.get("src","")
        if any(prev_src.startswith(tpl.split("{name}")[0]) for tpl in TPL):
            got += 1; continue
        # 旧图来自废源 → 重抓
        dst.unlink()
    ok=False; grp=names.get(std,"")
    for cand in name_candidates(std):
        for tpl in TPL:
            url = tpl.format(name=quote(cand, safe='+_.-~'))
            try:
                data = fetch(url, 8)
                if data[:4] != b'\x89PNG':
                    print("LOGO 404", std, "grp=", grp, "cand=", cand, "<-", url[:85]); continue
                if is_mostly_transparent(data):
                    print("LOGO skip transparent", std, "grp=", grp, "cand=", cand, "<-", url[:70]); continue
                # 强制红白组：所有源一视同仁，不豁免任何库
                if need_redwhite(std, grp) and not is_redwhite(data):
                    print("LOGO skip non-redwhite", std, "grp=", grp, "cand=", cand, "<-", url[:70]); continue
                h = hashlib.md5(data).hexdigest()
                bk = _basekey(std)
                dup=None
                for f in os.listdir(OUT):
                    if f.endswith('.png') and _basekey(f[:-4])==bk: dup=f; break
                if dup:
                    print("LOGO dup", std, "==", dup); ok=True; break
                dst.write_bytes(data)
                state[std] = {"src":url, "t":bj(), "md5":h}
                print("LOGO ok", std, "grp=", grp, "<-", url[:70]); ok=True; got+=1; break
            except Exception as e:
                print("LOGO err", std, "grp=", grp, "cand=", cand, url[:60], repr(e)[:60]); continue
        if ok: break
    if not ok: print("LOGO miss", std, "grp=", grp)

STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
FP.write_text(json.dumps({"sources":src_fp, "channels":chan_fp, "force":FORCE, "t":bj()}, ensure_ascii=False, indent=2), encoding="utf-8")
print("LOGO done", got, "/", len(names), "-> output/logo/  full=", full)
