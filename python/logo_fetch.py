import re
import io
import json
import requests
from pathlib import Path
from urllib.parse import quote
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

# 严判红标：比例门槛抬高，红色通道必须明显占优，避免银灰/白字边缘浅红误过
RED_RATIO_THRESHOLD = 0.18
RED_DOMINANCE_MIN = 2.5
RED_MIN_CHANNEL = 150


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
        alias_to_std[s] = s
        for a in aliases:
            alias_to_std[clean_name(a)] = s
    return alias_to_std


def load_templates():
    tpls = []
    for line in load_text(SOURCES / "logo_sources.txt"):
        if "{name}" in line:
            tpls.append(line.strip())
    return tpls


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

def is_red_enough(img_bytes):
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
        im.thumbnail((96, 96))
        px = im.load()
        w, h = im.size
        opaque = red = 0
        red_dom_sum = 0.0
        semi_trans = 0
        
        for y in range(h):
            for x in range(w):
                r, g, b, a = px[x, y]
                if a < 32:
                    continue
                opaque += 1
                # 统计抗锯齿/半透明（矢量图此值低，位图/截图高）
                if 32 <= a < 240:
                    semi_trans += 1
                # 强红：R高，且显著压过G/B（银灰 r≈g≈b 会被过滤）
                if r >= 150 and r > g * 2.2 and r > b * 2.2:
                    red += 1
                    red_dom_sum += r / max(g, b, 1)
        
        if opaque == 0:
            return False, 0.0
        
        ratio = red / opaque
        avg_dom = red_dom_sum / red if red else 0
        is_vector = (semi_trans / opaque) < 0.15  # 矢量平滑度判定
        
        # 条件A：强红占比够（图2世界地理命中此条）
        # 条件B：矢量图+红纯度高+占比略低（防细红边矢量漏网）
        if ratio >= 0.15 and avg_dom >= 2.2:
            return True, ratio
        elif is_vector and ratio >= 0.10 and avg_dom >= 2.5:
            return True, ratio
        return False, ratio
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

def fetch_pick_quiet(cand_urls, prefer_red, session):
    best_red = None
    first_any = None
    for u in cand_urls:
        try:
            r = session.get(u, timeout=15)
            r.raise_for_status()
            data = r.content
            ok, ratio = is_red_enough(data)
            if not prefer_red:
                # 非强制：第一张能下的就收
                return u, data, ok, ratio
            # 强制红标：只收 ok 的，挑 ratio 最大；不 ok 一律丢
            if ok:
                if best_red is None or ratio > best_red[3]:
                    best_red = (u, data, True, ratio)
            elif first_any is None:
                first_any = (u, data, False, ratio)  # 仅留作调试，不返回
        except Exception:
            continue
    if prefer_red:
        return best_red if best_red else (None, None, False, 0.0)
    return first_any if first_any else (None, None, False, 0.0)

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

    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    fetched = dict(state.get("fetched", {}))
    session = requests.Session()

    print(f"templates={len(templates)} whitelist={len(valid_std)} alias={len(alias_to_std)}")

    hit = skip = miss = 0
    for std in sorted(valid_std):
        std_clean = clean_name(std)
        want = norm(std_clean)

        names_to_try = [std_clean]
        for a, s in alias_to_std.items():
            if s == std:
                names_to_try.append(clean_name(a))
        seen_n = set()
        names_to_try = [x for x in names_to_try if not (x in seen_n or seen_n.add(x))]

        cand_urls = []
        for tpl in templates:
            for nm in names_to_try:
                if match_ok(norm(nm), want):
                    cand_urls.append(tpl.replace("{name}", quote(nm, safe="")))
        seen = set()
        cand_urls = [u for u in cand_urls if not (u in seen or seen.add(u))]

        prefer_red = need_force_red(std, std_group.get(std, ""), red_digital)
        out_path = OUTPUT_LOGO / f"{std}.png"
        old_url = fetched.get(std)

        # 缺失补图：文件在 + 旧URL还在候选 + 非强制红 → SKIP
        if out_path.exists() and old_url in cand_urls and not prefer_red:
            skip += 1            
            continue

        # 强制红标且本地已有旧图：先清掉，避免白图残留冒充
        if prefer_red and not ok and out_path.exists():
            out_path.unlink(missing_ok=True) # 删旧白图
        if prefer_red and not ok:
            print(f"[MISS] {std}  (强制红标：无真红矢量/位图，已丢弃)")

        if not cand_urls:
            miss += 1
            print(f"[MISS] {std}")
            continue

        url, data, red_ok, ratio = fetch_pick_quiet(cand_urls, prefer_red, session)
        if data:
            out_path.write_bytes(data)
            fetched[std] = url
            tag = ""
            if prefer_red:
                tag = "[RED-OK]" if red_ok else "[RED-MISS]"           
            hit += 1
        else:
            miss += 1
            if prefer_red:
                print(f"[MISS] {std}  (强制红标：{len(cand_urls)}个候选无真红图，白图已丢弃")
            else:
                print(f"[MISS] {std}")

    state["fetched"] = fetched
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\ndone hit={hit} skip={skip} miss={miss} total={len(valid_std)}")


if __name__ == "__main__":
    main()
