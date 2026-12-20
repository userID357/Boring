#!/usr/bin/env python3
# python/logo_fetch.py
import re, json, gzip, hashlib, urllib.request, ssl, socket, os, unicodedata
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output" / "logo"
OUT.mkdir(parents=True, exist_ok=True)
STATE_D = ROOT / "state"
STATE_D.mkdir(exist_ok=True)
STATE = STATE_D / "logo_state.json"
RULES = ROOT / "rules"
SOURCES = ROOT / "sources"

_orig = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [x for x in _orig(*a, **k) if x[0] == socket.AF_INET]
socket.setdefaulttimeout(15)
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE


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


def fetch(url, timeout=15):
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


# ---------- alias / 归一 ----------
alias_path = RULES / "alias.json"
alias = json.loads(alias_path.read_text(encoding="utf-8")) if alias_path.exists() else {}
clean_alias_map = {}
for std, arr in alias.items():
    clean_alias_map.setdefault(clean(std), std)
    for a in (arr if isinstance(arr, list) else [arr]):
        clean_alias_map.setdefault(clean(a), std)

EPG_DEAD = set(L("epg_dead_alias.txt"))
ARC_DIGITAL = set(L("logo_redwhite_digital.txt"))
print("LOGO redwhite-digital", len(ARC_DIGITAL), sorted(ARC_DIGITAL)[:5])


def norm_name(s):
    s = str(s).strip()
    ck = clean(s)
    if ck in EPG_DEAD:
        return s
    if ck in clean_alias_map:
        return clean_alias_map[ck]
    return s


TPL = [x for x in LS("logo_sources.txt") if "{name}" in x]
print("LOGO templates", len(TPL), TPL)


# ---------- 图像判定 ----------
def is_mostly_transparent(data):
    try:
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(data)).convert("RGBA")
        w, h = im.size
        px = im.getdata()
        return sum(1 for p in px if p[3] < 40) / (w * h) > 0.6
    except Exception:
        return False


def is_redwhite(data):
    try:
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(data)).convert("RGBA")
        im.thumbnail((64, 64))
        px = list(im.getdata())
        opaque = red = white = colored = 0
        for r, g, b, a in px:
            if a < 40:
                continue
            opaque += 1
            mx, mn = max(r, g, b), min(r, g, b)
            if mx > 230 and mn > 230:
                white += 1
            elif r > 120 and r > g + 25 and r > b + 25:
                red += 1
            if mx - mn > 25:
                colored += 1
        if opaque == 0:
            return False
        if white / opaque > 0.92 and colored / opaque < 0.05:
            return False
        return (red / opaque) > 0.02 and (white / opaque) > 0.08
    except Exception:
        return True


def need_redwhite(std, grp):
    s = str(std).strip()
    if grp == "央视":
        return True
    if grp == "超高清" and s.upper().startswith("CCTV"):
        return True
    if grp == "数字" and s in ARC_DIGITAL:
        return True
    return False


# ---------- 文件名清洗 + 候选生成 ----------
def _defull(s):
    return unicodedata.normalize('NFKC', str(s or '')).strip()


def _basekey(s):
    s = _defull(s)
    s = re.sub(r'[（(].*?[)）]', '', s)
    s = re.sub(r'[\s\-_+．.]', '', s)
    return s.upper()


_REPAIR = [
    ('PLUS', '+'), ('加', '+'), ('体育', 'Sports'), ('SPORTS', 'Sports'),
    ('奥林匹克', 'Olympic'), ('OLYMPIC', 'Olympic'),
    ('电影', 'Movie'), ('MOVIE', 'Movie'),
    ('少儿', 'Kids'), ('KIDS', 'Kids'),
    ('纪录', 'Documentary'), ('DOCUMENTARY', 'Documentary'),
    ('新闻', 'News'), ('NEWS', 'News'),
    ('财经', 'Finance'), ('FINANCE', 'Finance'),
]


def name_candidates(std):
    s = _defull(std)
    if _basekey(std) == "CCTV164K":
        return ["CCTV16-4K", "CCTV164K", "-CCTV16-4K", "cctv16-4k", "cctv164k"]
    cands = [
        s,
        s.replace('＋', '+'),
        s.replace('+', ' '),
        s.replace(' ', ''),
        s.replace(' ', '+'),
        s.replace('-', ''),
        s.replace('-', '+'),
        s.replace('_', ''),
        '-' + s,
        '-' + s.replace('+', ' '),
        '-' + s.replace(' ', ''),
    ]
    base = re.sub(r'[（(].*?[)）]', '', s).strip()
    if base != s:
        cands.append(base)
        cands.append('-' + base)
    for suf in ('高清', '标清', '超高清', 'UHD', '4K', '8K'):
        if base.upper().endswith(suf.upper()):
            cands.append(base[:-len(suf)].strip())
            cands.append('-' + base[:-len(suf)].strip())
    extra = []
    for c in list(cands):
        cc = c
        for a, b in _REPAIR:
            cc = re.sub(a, b, cc, flags=re.I)
        if cc != c:
            extra.append(cc)
            extra.append('-' + cc)
    cands += extra
    cands += [c.lower() for c in list(cands)]
    cands += [c.capitalize() for c in list(cands)]
    seen = set()
    out = []
    for c in cands:
        c = c.strip()
        if not c:
            continue
        k = _basekey(c)
        if k in seen:
            continue
        seen.add(k)
        out.append(c)
    return out


# ---------- 读 Boring.txt 取频道+组 ----------
names = {}
_bor = OUT.parent / "Boring.txt"
cur_grp = None
if _bor.exists():
    for ln in _bor.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        if ln.endswith("#genre#"):
            cur_grp = ln.split(",", 1)[0].strip()
            continue
        if ",dummy://status" in ln:
            continue
        if "," not in ln:
            continue
        ch = ln.split(",", 1)[0].strip()
        if ch:
            names[ch] = cur_grp
else:
    print("LOGO WARN Boring.txt 不存在，先跑 boring.py")
print("LOGO target channels", len(names))

state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
got = 0

for std in sorted(names):
    dst = OUT / f"{std}.png"
    if dst.exists():
        got += 1
        continue
    ok = False
    grp = names.get(std, "")
    for cand in name_candidates(std):
        for tpl in TPL:
            url = tpl.format(name=quote(cand, safe='+_.-~'))
            try:
                data = fetch(url, 8)
                if data[:4] != b'\x89PNG':
                    print("LOGO 404", std, "grp=", grp, "cand=", cand, "<-", url[:85])
                    continue
                if is_mostly_transparent(data):
                    print("LOGO skip transparent", std, "grp=", grp, "cand=", cand, "<-", url[:70])
                    continue
                if need_redwhite(std, grp) and not is_redwhite(data):
                    print("LOGO skip non-redwhite", std, "grp=", grp, "cand=", cand, "<-", url[:70])
                    continue
                h = hashlib.md5(data).hexdigest()
                bk = _basekey(std)
                dup = None
                for f in os.listdir(OUT):
                    if f.endswith('.png') and _basekey(f[:-4]) == bk:
                        dup = f
                        break
                if dup:
                    print("LOGO dup", std, "==", dup)
                    ok = True
                    break
                dst.write_bytes(data)
                state[std] = {"src": url, "t": bj(), "md5": h}
                print("LOGO ok", std, "grp=", grp, "<-", url[:70])
                ok = True
                got += 1
                break
            except Exception as e:
                print("LOGO err", std, "grp=", grp, "cand=", cand, url[:60], repr(e)[:60])
                continue
        if ok:
            break
    if not ok:
        print("LOGO miss", std, "grp=", grp)

STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
print("LOGO done", got, "/", len(names), "-> output/logo/")
