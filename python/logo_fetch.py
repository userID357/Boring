import re
import io
import json
import requests
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
RULES = ROOT / "rules"
SOURCES = ROOT / "sources"
OUTPUT = ROOT / "output"
STATE = ROOT / "state"
OUTPUT_LOGO = OUTPUT / "logo"
STATE_FILE = STATE / "logo_state.json"

OUTPUT_LOGO.mkdir(parents=True, exist_ok=True)
STATE.mkdir(parents=True, exist_ok=True)

RED_RATIO_THRESHOLD = 0.06
RED_DOMINANCE_MIN = 1.8


def load_text(p):
    if not p.exists():
        return []
    return [
        l.strip()
        for l in p.read_text(encoding="utf-8").splitlines()
        if l.strip() and not l.strip().startswith("#")
    ]


def load_alias():
    data = json.loads((RULES / "alias.json").read_text(encoding="utf-8"))
    alias_to_std = {}
    for std, aliases in data.items():
        alias_to_std[std] = std
        for a in aliases:
            alias_to_std[a] = std
    return alias_to_std


def parse_logo_sources():
    items = []
    for line in load_text(SOURCES / "logo_sources.txt"):
        m = re.search(r"/([^/]+)\.png", line)
        if m:
            items.append((m.group(1), line))
    return items


def load_groups():
    chan_group = {}
    current = None
    for line in load_text(RULES / "group_order.txt"):
        if line.endswith("组"):
            current = line
            continue
        if current:
            chan_group[line] = current
    return chan_group


def is_cctv(name):
    return bool(re.match(r"cctv", name, re.I))


def cctv_num(name):
    m = re.search(r"cctv[\-\s]*(\d+)", name, re.I)
    return int(m.group(1)) if m else None


def is_red_by_pixels(img_bytes):
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
        im.thumbnail((64, 64))
        px = im.load()
        w, h = im.size
        opaque = red = 0
        for y in range(h):
            for x in range(w):
                r, g, b, a = px[x, y]
                if a < 32:
                    continue
                opaque += 1
                if r > 90 and r > g * RED_DOMINANCE_MIN and r > b * RED_DOMINANCE_MIN:
                    red += 1
        if opaque == 0:
            return False, 0.0
        ratio = red / opaque
        return ratio >= RED_RATIO_THRESHOLD, ratio
    except Exception:
        return False, 0.0


def candidates_for(name, sources, alias_to_std):
    exact = [u for n, u in sources if n == name]
    if exact:
        return exact
    for al, std in alias_to_std.items():
        if std == name:
            e = [u for n, u in sources if n == al]
            if e:
                return e
    base = re.sub(
        r"[_\-\s]?(HD|超高清|高清|4K|8K|综合|新闻|财经|体育|电影|纪录|科教|少儿|军事|音乐|戏曲|综艺|中文国际|英语|CGTN)\b",
        "",
        name,
        flags=re.I,
    )
    fuzzy = [u for n, u in sources if base and (base in n or n in base)]
    return fuzzy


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


def fetch_pick(std_name, urls, prefer_red, session):
    best = None
    first = None
    for u in urls:
        try:
            r = session.get(u, timeout=15)
            r.raise_for_status()
            data = r.content
            ok, ratio = is_red_by_pixels(data)
            if first is None:
                first = (u, data, ok, ratio)
            if not prefer_red:
                return u, data, ok, ratio
            if ok and (best is None or ratio > best[3]):
                best = (u, data, ok, ratio)
        except Exception as e:
            print(f"[WARN] {std_name} {u} {e}")
    if prefer_red and best:
        return best
    if first:
        return first
    return None, None, False, 0.0


def main():
    alias_to_std = load_alias()
    logo_sources = parse_logo_sources()
    whitelist = load_text(RULES / "channel_name_whitelist.txt")
    red_digital = set(load_text(RULES / "logo_redwrite_digital.txt"))
    chan_group = load_groups()

    valid_std = {alias_to_std.get(w, w) for w in whitelist}

    std_group = {}
    for raw, g in chan_group.items():
        s = alias_to_std.get(raw, raw)
        if s in valid_std and s not in std_group:
            std_group[s] = g

    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    fetched = {}
    session = requests.Session()

    for std in sorted(valid_std):
        urls = candidates_for(std, logo_sources, alias_to_std)
        prefer_red = need_force_red(std, std_group.get(std, ""), red_digital)
        url, data, red_ok, ratio = fetch_pick(std, urls, prefer_red, session)
        if data:
            (OUTPUT_LOGO / f"{std}.png").write_bytes(data)
            fetched[std] = url
            tag = ""
            if prefer_red:
                tag = "[RED-OK]" if red_ok else "[RED-MISS]"
            print(f"[OK] {std} ratio={ratio:.3f} {tag} {url}")
        else:
            print(f"[MISS] {std}")

    state["fetched"] = fetched
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"logo_fetch done: {len(fetched)}/{len(valid_std)}")


if __name__ == "__main__":
    main()
