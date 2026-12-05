import re
import os
import json
import subprocess
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

BASE = os.path.dirname(os.path.abspath(__file__))
TZ = timezone(timedelta(hours=8))
STAMP = datetime.now(TZ).strftime("%Y%m%d%H%M")

JIEKOU_HOME = "https://iptv.cqshushu.com/jiekou.php"
STATE_PATH = os.path.join(BASE, "source_state.json")

ORDER = ["超高清", "央视", "央视数字", "卫视", "河南", "音乐", "影视", "综艺"]
NETS = ["移动", "电信", "联通"]
OUT = {
    "移动": os.path.join(BASE, "iptv_mobile.txt"),
    "电信": os.path.join(BASE, "iptv_telecom.txt"),
    "联通": os.path.join(BASE, "iptv_unicom.txt"),
}

ERRORS = []

UA = {
    "User-Agent": "Mozilla/5.0 "
                  "(Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 Chrome/122 Safari/537.36"
}


def log_err(msg):
    ERRORS.append(str(msg))
    print("[BUILD-ERR]", msg)


# ---------------- 配置读取 ----------------

def load_sources():
    path = os.path.join(BASE, "sources.txt")
    out = []
    if not os.path.exists(path):
        log_err("sources.txt 不存在")
        return out

    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = re.split(r"\s+", line, 1)
            url = parts[0].strip()
            tag = parts[1].strip() if len(parts) > 1 else re.sub(r"^https?://", "", url).split("/")[0]
            out.append((url, tag))
    return out


SOURCES = load_sources()
POOL = [u for u, _ in SOURCES]
TAGMAP = {u: t for u, t in SOURCES}


def tag_of(u):
    return TAGMAP.get(u) or re.sub(r"^https?://", "", u).split("/")[0]


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            log_err(f"source_state.json 读取失败，重置为空：{e}")
    return {}


def save_state(state):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


# ---------------- jiekou.php 动态源 ----------------

def get_jiekou_source():
    try:
        r = requests.get(JIEKOU_HOME, timeout=10, headers=UA)
        if r.status_code != 200:
            log_err(f"STEP1 jiekou.php 首页打不开，status={r.status_code}")
            return None
        html = r.text
    except Exception as e:
        log_err(f"STEP1 jiekou.php 首页请求异常：{e}")
        return None

    m = re.search(r'生成接口地址[^>]*href=["\']([^"\']+)["\']', html) or \
        re.search(r'onclick=["\'][^"\']*location\.href=["\']([^"\']+)["\']', html)

    if not m:
        log_err("STEP2 没在 jiekou.php 页面里找到『生成接口地址』链接")
        return None

    gen_url = requests.compat.urljoin(JIEKOU_HOME, m.group(1))

    try:
        g = requests.get(gen_url, timeout=10, headers={**UA, "Referer": JIEKOU_HOME})
        if g.status_code != 200:
            log_err(f"STEP2 生成接口请求失败，status={g.status_code}")
            return None
        body = g.text
    except Exception as e:
        log_err(f"STEP2 生成接口异常：{e}")
        return None

    m2 = re.search(r'电视直播（TXT格式）[^https]*?(https?://[^\s"\'<>]+)', body)
    if not m2:
        m2 = re.search(r'TXT格式[^https]*?(https?://[^\s"\'<>]+\.txt)', body)

    if not m2:
        log_err("STEP3 生成页里没找到『电视直播（TXT格式）』链接")
        return None

    return m2.group(1)


DYN = get_jiekou_source()
RUNTIME_POOL = ([DYN] if DYN else []) + POOL
if DYN:
    TAGMAP.setdefault(DYN, "jiekou动态")


# ---------------- 过滤规则 ----------------

DROP_GROUP_KW = [
    "体育", "购物",
    "港澳", "香港", "澳门", "台湾",
    "台视", "中视", "华视", "民视", "三立", "纬来", "非凡",
    "外语", "BBC", "CNN", "NHK", "FOX", "Discovery", "AXN",
    "Crave", "KBS", "SBS", "MBC", "TVB", "翡翠", "明珠"
]

DROP_URL_KW = [
    "migu", "huya", "douyu", "yy", "douyin",
    "720p", "540p", "360p"
]

LOW_RES_NAME = re.compile(r"(SD|\b720[Pp]?\b|\b480[Pp]?\b|\b360[Pp]?\b)", re.I)

VOD_KW = re.compile(
    r"(剧集|连续剧|电视剧|全集|单片|点播|回放|往期|完整版|大片|影院|院线|"
    r"经典电影|高清电影|电影解说|解说|《[^》]+》|第\s*\d+\s*[集部]|\d+集全|大结局)",
    re.I
)

LIVE_MOVIE_CHANNEL = re.compile(
    r"(电影频道|影视频道|电影台|CHC[-\s]?电影|华数[-\s]?电影|CCTV[-\s]?6|"
    r"电影\s*[-—]\s*央视|^\S{1,6}(省|市)?电影频道$)",
    re.I
)

MOVIE_WORD = re.compile(r"(电影|影视|剧|影院|院线)", re.I)


def bad_group(g):
    return any(k in g for k in DROP_GROUP_KW)


def bad_url(u):
    u = u.lower()
    if any(k in u for k in DROP_URL_KW):
        return True
    if re.match(r"^https?://\[", u):
        return True
    if re.search(r"\.(mp4|m4a|mkv|webm)(\?|#|$)", u):
        return True
    if any(k in u for k in ["loop", "replay", "轮播"]):
        return True
    return False


def bad_name(n):
    s = n.strip()
    if "解说" in s:
        return True
    if LOW_RES_NAME.search(s) and not re.search(r"4K|8K|UHD", s, re.I):
        return True

    if VOD_KW.search(s):
        if LIVE_MOVIE_CHANNEL.search(s) and not re.search(
            r"(点播|回放|往期|全集|单片|第\s*\d+\s*[集部]|完整版|大片|影院|院线)",
            s, re.I
        ):
            return False
        return True

    if MOVIE_WORD.search(s) and not LIVE_MOVIE_CHANNEL.search(s):
        if re.search(r"\d+\s*集|第\s*\d+\s*[集部]|[上下]集|全\d+集", s):
            return True

    return False


# ---------------- 别名归一 ----------------

ALIAS = [
    (r"^(cctv|中央|央视)\s*[-]?\s*1\b.*", "CCTV-1", re.I),
    (r"^(cctv|中央|央视)\s*[-]?\s*(\d{1,2})\b.*", None, re.I),
    (r"^湖南.*卫?视.*", "湖南卫视", 0),
    (r"^hunan.*tv.*", "湖南卫视", re.I),
    (r"^浙江.*卫?视.*", "浙江卫视", 0),
    (r"^江苏.*卫?视.*", "江苏卫视", 0),
    (r"^东方.*卫?视.*", "东方卫视", 0),
    (r"^北京.*卫?视.*", "北京卫视", 0),
    (r"^河南.*卫?视.*", "河南卫视", 0),
    (r"^hntv.*", "河南卫视", re.I),
]


def norm(n):
    s = n.strip()
    for pat, rep, flags in ALIAS:
        if re.match(pat, s, flags):
            if rep is None:
                m = re.match(pat, s, flags)
                return f"CCTV-{int(m.group(2))}"
            return re.sub(pat, rep, s, flags=flags)
    return s


# ---------------- 分类 ----------------

CCTV_DIGITAL = re.compile(
    r"(风云剧场|风云足球|风云音乐|第一剧场|怀旧剧场|世界地理|女性时尚|"
    r"高尔夫[·•]?网球|兵器科技|央视台球|早期教育|央视文化精品|央视戏曲|"
    r"央视世界地理|央视第一剧场|央视怀旧剧场)",
    re.I
)

HENAN_DIGITAL = re.compile(r"(梨园|武术世界|文物宝库|河南数字|HNTV数字|大象数字)", re.I)


def is_4k_name(n):
    return bool(re.search(r"4K|UHD", n, re.I)) and "超清" not in n


def is_8k_name(n):
    return bool(re.search(r"8K|UHD-?8K", n, re.I))


def net_of(n, g):
    s = n + " " + g
    if "移动" in s:
        return "移动"
    if "电信" in s:
        return "电信"
    if "联通" in s or "UNICOM" in s.upper():
        return "联通"
    return None


def route(n, g):
    if bad_group(g) or bad_name(n):
        return None

    nn = norm(n)

    if is_8k_name(nn) or is_4k_name(nn):
        return "超高清"

    if re.search(r"CCTV-?(1[0-7]|[1-9])\b", nn, re.I) and not re.search(
        r"数字|风云|剧场|世界地理|女性时尚|高尔夫|兵器|台球|早期教育", nn, re.I
    ):
        return "央视"

    if re.search(r"CCTV", nn, re.I) or CCTV_DIGITAL.search(nn):
        return "央视数字"

    if "河南" in nn or HENAN_DIGITAL.search(nn) or re.search(r"HNTV", nn, re.I):
        return "河南"

    if "卫视" in nn:
        return "卫视"

    if re.search(r"音乐|Music|FM|风云音乐", nn, re.I):
        return "音乐"

    if re.search(r"电影|影视|剧场|CHC|华数|第一剧场|怀旧剧场|都市剧场|欢笑剧场", nn, re.I):
        return "影视"

    if re.search(r"综艺|Variety|娱乐|游戏风云|动漫秀场", nn, re.I):
        return "综艺"

    return None


# ---------------- 排序 ----------------

def cctv_num(n):
    m = re.search(r"CCTV-?(\d{1,2})\b", n, re.I)
    return int(m.group(1)) if m else 99


def uhd_key(item):
    n = item[0]
    if re.search(r"CCTV.*4K", n, re.I):
        return 0
    if re.search(r"CCTV.*8K", n, re.I):
        return 1
    if re.search(r"CCTV.*16.*4K", n, re.I):
        return 2
    if "卫视" in n and "4K" in n:
        return 3
    if re.search(r"(北京|上海|广州|深圳|成都|杭州|南京|武汉|西安).*4K", n):
        return 4
    return 5


def henan_key(item):
    n = item[0]
    if "卫视" in n or re.search(r"HNTV.*卫视", n, re.I):
        return 0
    if re.search(r"(河南|HNTV).*(频道|综合|都市|民生|公共|法治|教育|农村|新闻)", n, re.I):
        return 1
    if HENAN_DIGITAL.search(n):
        return 2
    return 3


def movie_key(item):
    n = item[0]
    for i, k in enumerate(["CHC", "IPTV", "华数"]):
        if k.lower() in n.lower():
            return i
    if re.search(r"(河南|湖南|浙江|江苏|山东|四川|广东|北京|上海|湖北|河北|陕西|辽宁|福建|安徽|江西|重庆|天津)省?", n):
        return 3
    if re.search(r"(市|深圳|广州|成都|杭州|南京|武汉|西安|青岛|大连|宁波)", n):
        return 4
    return 5


def variety_key(item):
    n = item[0]
    for i, k in enumerate(["IPTV", "百视通"]):
        if k.lower() in n.lower():
            return i
    if re.search(r"(河南|湖南|浙江|江苏|山东|四川|广东|北京|上海)省?", n):
        return 2
    if re.search(r"(市|深圳|广州|成都|杭州|南京)", n):
        return 3
    return 4


def music_key(item):
    n = item[0]
    if "iptv" in n.lower():
        return 0
    if re.search(r"(河南|湖南|浙江|江苏|山东|四川|广东|北京|上海)省?", n):
        return 1
    if re.search(r"(市|深圳|广州|成都|杭州)", n):
        return 2
    return 3


SORTKEY = {
    "超高清": uhd_key,
    "央视": lambda item: cctv_num(item[0]),
    "河南": henan_key,
    "影视": movie_key,
    "综艺": variety_key,
    "音乐": music_key,
}


# ---------------- 探活与更新时间 ----------------

def upstream_update(u):
    try:
        h = requests.head(u, timeout=8, allow_redirects=True, headers=UA).headers
        lm = h.get("Last-Modified")
        if lm:
            return parsedate_to_datetime(lm).strftime("%y-%m-%d %H:%M")
    except Exception:
        pass

    m = re.match(r"https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/", u) or \
        re.match(r"https://github\.com/([^/]+)/([^/]+)/raw/", u)
    if m:
        try:
            api = f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}/commits?per_page=1"
            j = requests.get(api, timeout=8, headers=UA).json()
            if j and j[0].get("commit", {}).get("committer", {}).get("date"):
                return parsedate_to_datetime(j[0]["commit"]["committer"]["date"]).strftime("%y-%m-%d %H:%M")
        except Exception:
            pass

    return "未知"


def stream_alive(url, timeout=5):
    try:
        r = requests.head(url, timeout=timeout, allow_redirects=True, headers={**UA, "User-Agent": "VLC/3.0"})
        ct = r.headers.get("Content-Type", "")
        if r.status_code in (200, 206) and "text/html" not in ct:
            return True
        if r.status_code in (403, 404, 405, 500, 502, 503):
            with requests.get(url, stream=True, timeout=timeout, headers={"User-Agent": "VLC/3.0"}) as g:
                if g.status_code in (200, 206) and "text/html" not in g.headers.get("Content-Type", ""):
                    try:
                        next(g.iter_content(1))
                        return True
                    except StopIteration:
                        return False
        return False
    except Exception:
        return False


def real_4k(url, timeout=6):
    try:
        r = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "json",
                "-rw_timeout", "5000000",
                url
            ],
            capture_output=True,
            text=True,
            timeout=timeout
        )
        data = json.loads(r.stdout or "{}")
        streams = data.get("streams") or []
        if not streams:
            return False
        w = int(streams[0].get("width", 0))
        h = int(streams[0].get("height", 0))
        return w >= 3840 and h >= 2160
    except Exception:
        return False


def probe_urls(items):
    result = {}
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = {ex.submit(stream_alive, u): u for _, u in items}
        for fut in as_completed(futs):
            result[futs[fut]] = fut.result()
    return result


# ---------------- 抓取与构建 ----------------

def fetch(u):
    try:
        r = requests.get(u, timeout=15, headers=UA)
        r.encoding = "utf-8"
        if r.status_code != 200 or not r.text.strip():
            return None, r.status_code
        return r.text, r.status_code
    except Exception as e:
        log_err(f"源列表拉取失败 {tag_of(u)} {u} -> {e}")
        return None, 0


def parse_any(text):
    out = []
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            cur = line
            continue
        if line.startswith("#"):
            continue
        if "," in line and "://" not in line:
            continue
        if "," in line and "://" in line:
            n, u = line.split(",", 1)
            out.append((n.strip(), "", u.strip()))
            continue
        if cur and "://" in line:
            n = cur.split(",", 1)[-1].strip()
            m = re.search(r'group-title="([^"]+)"', cur)
            out.append((n, m.group(1) if m else "", line))
            cur = None
    return out


def run_pool(pool, state):
    common = {k: [] for k in ORDER}
    nets = {k: [] for k in NETS}
    seen = set()
    upd = {}

    for u in pool:
        upd[u] = upstream_update(u)
        txt, code = fetch(u)

        if code != 200 or not txt:
            state[u] = {"alive": False, "has_4k": False, "last_build": STAMP}
            continue

        local_common = {k: [] for k in ORDER if k != "超高清"}
        local_nets = {k: [] for k in NETS}
        uhd_candidates = []

        for n, g, url in parse_any(txt):
            if bad_url(url) or url in seen:
                continue
            if bad_group(g) or bad_name(n):
                continue

            nt = net_of(n, g)
            if nt:
                seen.add(url)
                local_nets[nt].append((norm(n), url))
                continue

            grp = route(n, g)
            if not grp:
                continue

            seen.add(url)
            if grp == "超高清":
                uhd_candidates.append((norm(n), url, n))
            else:
                local_common[grp].append((norm(n), url))

        alive_map = probe_urls([(n, u) for n, u, _ in uhd_candidates] +
                               [(n, u) for arr in local_common.values() for n, u in arr] +
                               [(n, u) for arr in local_nets.values() for n, u in arr])

        local_common = {
            k: [(n, u) for n, u in arr if alive_map.get(u, False)]
            for k, arr in local_common.items()
        }
        local_nets = {
            k: [(n, u) for n, u in arr if alive_map.get(u, False)]
            for k, arr in local_nets.items()
        }

        final_uhd = []
        for nn, url, orig in uhd_candidates:
            if not alive_map.get(url, False):
                continue
            if is_8k_name(orig) or is_8k_name(nn):
                final_uhd.append((nn, url))
            elif real_4k(url):
                final_uhd.append((nn, url))

        common["超高清"].extend(final_uhd)
        for k in local_common:
            common[k].extend(local_common[k])
        for k in local_nets:
            nets[k].extend(local_nets[k])

        state[u] = {
            "alive": True,
            "has_4k": len(final_uhd) > 0,
            "last_build": STAMP
        }

    return common, nets, upd


def display_rank(u, state):
    s = state.get(u, {})
    if not s.get("alive"):
        return 2
    return 0 if s.get("has_4k") else 1


def mark_of(u, state):
    s = state.get(u, {})
    if not s.get("alive"):
        return "离线"
    return "4K在线" if s.get("has_4k") else "1080在线"


def write_one(path, common, nets, net, ordered_pool, upd, state, jiekou_ok):
    gname = STAMP if jiekou_ok else f"{STAMP} jiekou.php打不开"

    lines = []
    for g in ORDER:
        arr = common.get(g, [])
        if g in SORTKEY:
            arr = sorted(arr, key=SORTKEY[g])
        if not arr:
            continue
        lines.append(f"{g},#genre#")
        lines.extend([f"{n},{u}" for n, u in arr])
        lines.append("")

    if nets.get(net):
        lines.append(f"{net},#genre#")
        lines.extend([f"{n},{u}" for n, u in nets[net]])
        lines.append("")

    lines.append(f"{gname},#genre#")
    for u in ordered_pool:
        lines.append(f"{tag_of(u)},{upd.get(u,'未知')},{mark_of(u, state)}")

    if ERRORS:
        lines.append("# BUILD_ERRORS,#genre#")
        for i, e in enumerate(ERRORS, 1):
            lines.append(f"err{i},{e}")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    state = load_state()

    # 上一轮状态决定本轮跑序：上轮 4K在线 优先，1080在线 次之，离线最后
    pre_sorted = sorted(RUNTIME_POOL, key=lambda u: display_rank(u, state))

    common, nets, upd = run_pool(pre_sorted, state)

    # 本轮结果决定时间组展示顺序
    ordered = sorted(RUNTIME_POOL, key=lambda u: display_rank(u, state))

    save_state(state)

    jiekou_ok = DYN is not None

    for net in NETS:
        write_one(OUT[net], common, nets, net, ordered, upd, state, jiekou_ok)

    print("done ->", ", ".join([os.path.basename(p) for p in OUT.values()]))
    if ERRORS:
        print("ERRORS:")
        for e in ERRORS:
            print(" -", e)


if __name__ == "__main__":
    main()
