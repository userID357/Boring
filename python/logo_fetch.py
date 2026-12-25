import re
import io
import json
import colorsys
import requests
from pathlib import Path
from urllib.parse import quote
from PIL import Image
from collections import deque

ROOT = Path(__file__).resolve().parent.parent
RULES = ROOT / "rules"
SOURCES = ROOT / "sources"
OUTPUT = ROOT / "output"
STATE = ROOT / "state"
OUTPUT_LOGO = OUTPUT / "logo"
STATE_FILE = STATE / "logo_state.json"

OUTPUT_LOGO.mkdir(parents=True, exist_ok=True)
STATE.mkdir(parents=True, exist_ok=True)

RED_MIN_SAT = 0.50
RED_MIN_VAL = 0.40
RED_HUE_MAX = 15.0
RED_MAIN_RATIO = 0.25
RED_TOTAL_RATIO = 0.20
SEMI_TRANS_VECTOR_MAX = 0.15


def clean_name(x):
    return re.sub(r"\s+", " ", str(x).replace("\t", " ")).strip()


def load_text(p):
    if not p.exists():
        return []
    out = []
    for l in p.read_text(encoding="utf-8").splitlines():
        l = l.strip()
        if not l or l.startswith("#"):
            continue
        l = l.split("\t")[0].strip()
        l = clean_name(l)
        if l:
            out.append(l)
    return out


def norm(s):
    s = clean_name(s).lower()
    s = re.sub(r"[\s_\-]+", "", s)
    s = re.sub(
        r"(hd|sd|高清|综合|新闻|财经|体育|电影|纪录|科教|少儿|军事|音乐|戏曲|综艺|中文国际|英语)",
        "",
        s,
    )
    return s


def has_4k(x):
    return "4k" in x or "8k" in x or "超高清" in x


def match_ok(src_norm, want_norm):
    if has_4k(src_norm) or has_4k(want_norm):
        return src_norm == want_norm
    return src_norm == want_norm or want_norm in src_norm or src_norm in want_norm

def load_alias():
    data = json.loads((RULES / "alias.json").read_text(encoding="utf-8"))
    alias_to_std = {}
    for std, aliases in data.items():
        s = clean_name(std)
        alias_to_std[s] = s                      # 键自己也算一个候选名
        arr = aliases if isinstance(aliases, list) else [aliases]
        for a in arr:
            k = clean_name(a)
            if k in alias_to_std and alias_to_std[k] != s:
                print(f"[ALIAS-CONFLICT] {k} 挂 {alias_to_std[k]} 和 {s}，忽略后者")
                continue
            alias_to_std[k] = s
    return alias_to_std

def load_templates():
    tpls = []
    for line in load_text(SOURCES / "logo_sources.txt"):
        if "{name}" in line:
            tpls.append(line.strip())
    return tpls

def load_groups():
    """白名单：# 注释行之后第一行非空非# = 组名；组名下面到下一个# = 该组频道"""
    chan_group = {}
    cur = None
    p = RULES / "channel_name_whitelist.txt"
    if not p.exists():
        return chan_group
    lines = [x.rstrip("\n") for x in p.read_text(encoding="utf-8").splitlines()]
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        if line.startswith("#"):
            j = i + 1
            grp = None
            while j < len(lines):
                nxt = lines[j].strip()
                if not nxt:
                    j += 1
                    continue
                if nxt.startswith("#"):
                    break
                grp = clean_name(nxt)
                break
            if grp:
                cur = grp
                i = j + 1
                continue
            i += 1
            continue
        ch = clean_name(line)
        if ch and cur:
            chan_group.setdefault(ch, cur)
        i += 1
    return chan_group

def load_boring_channels():
    p = OUTPUT / "Boring.txt"
    if not p.exists():
        return None
    s = set()
    for l in p.read_text(encoding="utf-8").splitlines():
        l = l.strip()
        if not l or l.startswith("#"):
            continue
        name = clean_name(l.split(",")[0])
        if name:
            s.add(name)
    return s


def is_cctv(name):
    return bool(re.match(r"cctv", name, re.I))


def cctv_num(name):
    m = re.search(r"cctv[\-\s]*(\d+)", name, re.I)
    return int(m.group(1)) if m else None


def _is_red_hsv(r, g, b):
    hh, ss, vv = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    deg = hh * 360.0
    return (deg <= RED_HUE_MAX or deg >= 360.0 - RED_HUE_MAX) and ss >= RED_MIN_SAT and vv >= RED_MIN_VAL

def is_red_enough(img_bytes):
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
        im.thumbnail((120, 120))
        px = im.load()
        w, h = im.size
        mask = [[False]*w for _ in range(h)]
        red_px = opaque = 0
        for y in range(h):
            for x in range(w):
                r, g, b, a = px[x, y]
                if a < 32:
                    continue
                opaque += 1
                if r >= 70 and r > g * 1.3 and r > b * 1.3:
                    mask[y][x] = True
                    red_px += 1
        if opaque == 0 or red_px == 0:
            return False, 0.0
        visited = [[False]*w for _ in range(h)]
        best = 0
        for y in range(h):
            for x in range(w):
                if not mask[y][x] or visited[y][x]:
                    continue
                q = deque([(x, y)])
                visited[y][x] = True
                cnt = 0
                while q:
                    cx, cy = q.popleft()
                    cnt += 1
                    for dx, dy in ((1,0),(-1,0),(0,1),(0,-1)):
                        nx, ny = cx+dx, cy+dy
                        if 0 <= nx < w and 0 <= ny < h and mask[ny][nx] and not visited[ny][nx]:
                            visited[ny][nx] = True
                            q.append((nx, ny))
                best = max(best, cnt)
        ratio_all = red_px / opaque
        blob_ratio = best / opaque
        if blob_ratio >= 0.008 and ratio_all >= 0.006:
            return True, blob_ratio
        if (best / (w*h)) >= 0.02 and ratio_all >= 0.015:   # 小图兜底
            return True, blob_ratio
        return False, blob_ratio
    except Exception:
        return False, 0.0

def need_force_red(std_name, group_name, red_digital_set):
    if not group_name:
        return False
    if "超高清" in group_name and is_cctv(std_name):
        n = cctv_num(std_name)
        if n and 1 <= n <= 17:
            return True
    if "数字" in group_name and std_name in red_digital_set:
        return True
    return False

def fetch_pick_quiet(cand_urls, prefer_red, session, debug=False):
    best_red = None
    for u in cand_urls:
        try:
            r = session.get(u, timeout=15)
            r.raise_for_status()
            data = r.content
            ok, ratio = is_red_enough(data)
            if debug:
                print(f"[DBG]   {u[-52:]} ok={ok} ratio={ratio:.4f}")
            if not prefer_red:
                return u, data, False, ratio
            if ok:
                if best_red is None or ratio > best_red[3]:
                    best_red = (u, data, True, ratio)
        except Exception as e:
            if debug:
                print(f"[DBG]   ERR {u[-52:]} {repr(e)[:60]}")
            continue
    if prefer_red:
        return best_red if best_red else (None, None, False, 0.0)
    return (None, None, False, 0.0)

def main():
    alias_to_std = load_alias()
    templates = load_templates()
    whitelist = load_text(RULES / "channel_name_whitelist.txt")
    red_digital = set(load_text(RULES / "logo_redwrite_digital.txt"))
    chan_group = load_groups()

    valid_std = {alias_to_std.get(w, w) for w in whitelist}

    std_group = {}
    for raw, g in chan_group.items():
        s = alias_to_std.get(raw, raw)
        if s in valid_std and s not in std_group:
            std_group[s] = g

    boring_set = load_boring_channels()
    if boring_set is None:
        targets = sorted(valid_std)
    else:
        targets = sorted({alias_to_std.get(x, x) for x in boring_set} & valid_std)

    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    fetched = dict(state.get("fetched", {}))
    session = requests.Session()

    for std in targets:
        std_clean = clean_name(std)
        want = norm(std_clean)

                # 1) 收集所有可能名字：std 本身 + alias.json 里所有映射到 std 的别名
        names_to_try = [std_clean]
        for a, s in alias_to_std.items():
            if s == std:
                names_to_try.append(clean_name(a))

        # 2) 去重但保留原始写法（clean_name 只压空格/tab，不吞横杠）
        seen_n = set()
        names_to_try = [x for x in names_to_try if x and not (x in seen_n or seen_n.add(x))]

        # 3) 全量笛卡尔积：每个模板 × 每个名字，不再用 match_ok 预筛
        cand_urls = []
        seen_u = set()
        for tpl in templates:
            for nm in names_to_try:
                u = tpl.replace("{name}", quote(nm, safe=""))
                if u not in seen_u:
                    seen_u.add(u)
                    cand_urls.append(u)

        prefer_red = need_force_red(std, std_group.get(std, ""), red_digital)
        out_path = OUTPUT_LOGO / f"{std}.png"
        
        old = fetched.get(std)
        old_url = old.get("url") if isinstance(old, dict) else old
        old_red = old.get("red") if isinstance(old, dict) else None

        if (not prefer_red) and out_path.exists() and old_url in cand_urls and old_red is False:
            continue   # 只有“以前也非强制 + 文件在 + 旧URL还在候选”才 SKIP

        if not cand_urls:
            if prefer_red:
                print(f"[MISS-RED] {std}")
            continue

        if prefer_red:
            print(f"[DBG] >>> {std} prefer_red={prefer_red} cands={len(cand_urls)}")
        url, data, red_ok, ratio = fetch_pick_quiet(cand_urls, prefer_red, session, debug=prefer_red)

        if data:
            if prefer_red:
                ok2, _ = is_red_enough(data)
                if not ok2:
                    print(f"[MISS-RED] {std}")
                    continue
            out_path.write_bytes(data)
            fetched[std] = {"url": url, "red": bool(prefer_red)}
        else:
            if prefer_red:
                print(f"[MISS-RED] {std}")

    state["fetched"] = fetched
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
