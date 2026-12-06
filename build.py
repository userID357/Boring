# -*- coding: utf-8 -*-
import os, re, json, subprocess, sys
from datetime import datetime
from email.utils import parsedate_to_datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

# ================= 配置区 =================
REPO = "Boring"
STAMP = datetime.now().strftime("%y-%m-%d %H:%M")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
ERRORS = []

SOURCES_FILE = "sources.txt"
STATE_FILE   = "sources_state.json"

NETS = ["移动", "联通", "电信"]
ORDER = ["超高清", "央视", "央视数字", "河南", "卫视", "影视", "综艺", "音乐"]
OUT = {
    "移动": "output/Boring_mo.txt",
    "联通": "output/Boring_uni.txt",
    "电信": "output/Boring_tele.txt",
}

SRC_TAG = {}   # url -> sources.txt 第二列 tag

def log_err(e): ERRORS.append(str(e))
def tag_of(u):
    m = re.match(r"https?://([^/]+)", u or "")
    return m.group(1) if m else (u or "?")[:40]
def bad_group(g): return bool(re.search(r"(广告|推广|测试|废弃|失效)", g or "", re.I))

def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_state(s):
    os.makedirs(os.path.dirname(STATE_FILE) or ".", exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)

def load_sources(path=SOURCES_FILE):
    pool, force = [], set()
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"): continue
                parts = line.split()
                url = parts[0]
                if "://" not in url: continue
                pool.append(url)
                SRC_TAG[url] = parts[1] if len(parts) > 1 else tag_of(url)
                if len(parts) > 1 and "force" in parts[1:]: force.add(url)
    except FileNotFoundError:
        log_err(f"源池文件缺失: {path}")
    return pool, force

RUNTIME_POOL, FORCE_POOL = load_sources()

# ================= 指纹检查 =================
def source_fingerprint(u):
    try:
        h = requests.head(u, timeout=8, allow_redirects=True, headers=UA).headers
        lm = h.get("Last-Modified")
        if lm: return parsedate_to_datetime(lm).strftime("%y-%m-%d %H:%M:%S")
    except Exception: pass
    m = re.match(r"https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/", u) or \
        re.match(r"https://github\.com/([^/]+)/([^/]+)/raw/", u)
    if m:
        try:
            api = f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}/commits?per_page=1"
            j = requests.get(api, timeout=8, headers=UA).json()
            if j and j[0].get("commit", {}).get("committer", {}).get("date"):
                return parsedate_to_datetime(j[0]["commit"]["committer"]["date"]).strftime("%y-%m-%d %H:%M:%S")
        except Exception: pass
    return None

def check_changed():
    state = load_state()
    need = False
    for u in RUNTIME_POOL:
        if u in FORCE_POOL:
            need = True; continue
        fp = source_fingerprint(u)
        if fp is None: continue
        old = state.get(u, {}).get("last_fp")
        if old != fp:
            state.setdefault(u, {})["last_fp"] = fp
            need = True
    if not state.get("__booted__"):
        state["__booted__"] = True; need = True
    if need: save_state(state)
    print("CHANGED=1" if need else "CHANGED=0")
    return need

# ================= 正则 =================
LOW_QUALITY = re.compile(
    r"(720p|720i|1080i|576p|540p|480p|360p|288p|标清|SD|低清|普清)", re.I
)
ALLOWED_EN = re.compile(r"(CCTV|BesTV|NewTV|iHOT|CHC|4K|8K|UHD|HD|FHD)", re.I)
HAS_EN = re.compile(r"[A-Za-z]")
TW_BLACK = re.compile(
    r"(东森|靖天|纬来|民视|中天|八大|三立|TVBS|CTi|GTV|华视|台视|中视|非凡|年代|壹电视)", re.I
)
DROP_NAME_PAT = re.compile(r"电影_|解说_|「电影」")
BAD_URL_PAT = re.compile(r"(huya|douyu|douyin)", re.I)
MOVIE_WORD = re.compile(r"(电影|影院|院线|大片|CHC)", re.I)
LIVE_MOVIE_CHANNEL = re.compile(r"(CHC|电影|影院|院线)", re.I)

ALIAS = [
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
    s = (n or "").strip()
    for pat, rep, flags in ALIAS:
        m = re.match(pat, s, flags)
        if m:
            if rep is None: return f"CCTV-{int(m.group(2))}"
            return re.sub(pat, rep, s, flags=flags)
    return s

CCTV_DIGITAL = re.compile(
    r"(风云剧场|风云足球|风云音乐|第一剧场|怀旧剧场|世界地理|女性时尚|高尔夫[·•]?网球|兵器科技|央视台球|早期教育|央视文化精品|央视戏曲)", re.I
)
HENAN_DIGITAL = re.compile(r"(梨园|武术世界|文物宝库|河南数字|HNTV数字|大象数字)", re.I)

def is_4k_name(n): return bool(re.search(r"4K|UHD", n or "", re.I)) and "超清" not in (n or "")
def is_8k_name(n): return bool(re.search(r"8K|UHD-?8K", n or "", re.I))

# ================= 过滤 =================
def bad_name(s):
    s = s or ""
    if LOW_QUALITY.search(s): return True
    if DROP_NAME_PAT.search(s): return True
    if HAS_EN.search(s):
        if HAS_EN.search(ALLOWED_EN.sub("", s)): return True
    if TW_BLACK.search(s): return True
    if LIVE_MOVIE_CHANNEL.search(s) and not re.search(
        r"(点播|回放|往期|全集|单片|第\s*\d+\s*[集部]|完整版|大片|影院|院线)", s, re.I):
        return False
    if MOVIE_WORD.search(s) and not LIVE_MOVIE_CHANNEL.search(s):
        if re.search(r"\d+\s*集|第\s*\d+\s*[集部]|[上下]集|全\d+集", s): return True
    return False

def bad_url_extra(u):
    u = u or ""
    if BAD_URL_PAT.search(u): return True
    if LOW_QUALITY.search(u): return True
    if u.lower().endswith(".mp4"): return True
    return False

def net_of(n, g, u=""):
    s = ((n or "") + " " + (g or "") + " " + (u or "")).lower()
    if "migu" in s: return "移动"
    if "移动" in s or "china mobile" in s or "cmcc" in s: return "移动"
    if "电信" in s or "china telecom" in s or "telecom" in s: return "电信"
    if "联通" in s or "unicom" in s or "china unicom" in s: return "联通"
    return None

def route(n, g):
    if bad_group(g) or bad_name(n): return None
    nn = norm(n)
    if is_8k_name(nn) or is_4k_name(nn): return "超高清"
    if re.search(r"CCTV-?(1[0-7]|[1-9])\b", nn, re.I) and not re.search(
        r"风云|剧场|世界地理|女性时尚|高尔夫|兵器|台球|早期教育|戏曲|文化精品", n or "", re.I):
        return "央视"
    if CCTV_DIGITAL.search(nn): return "央视数字"
    if "河南" in nn or HENAN_DIGITAL.search(nn) or re.search(r"HNTV", nn, re.I): return "河南"
    if "卫视" in nn: return "卫视"
    if re.search(r"音乐|Music|FM|风云音乐", nn, re.I): return "音乐"
    if re.search(r"电影|影视|剧场|CHC|华数|第一剧场|怀旧剧场|都市剧场|欢笑剧场", nn, re.I): return "影视"
    if re.search(r"综艺|Variety|娱乐|游戏风云|动漫秀场", nn, re.I): return "综艺"
    return None

# ================= 排序 =================
def cctv_num(n):
    m = re.search(r"CCTV-?(\d{1,2})\b", n or "", re.I)
    return int(m.group(1)) if m else 99

def uhd_key(item):
    n = item[0]
    if re.search(r"CCTV.*4K", n, re.I): return 0
    if re.search(r"CCTV.*8K", n, re.I): return 1
    if re.search(r"CCTV.*16.*4K", n, re.I): return 2
    if "卫视" in n and "4K" in n: return 3
    if re.search(r"(北京|上海|广州|深圳|成都|杭州|南京|武汉|西安).*4K", n): return 4
    return 5

def henan_key(item):
    n = item[0]
    if "卫视" in n or re.search(r"HNTV.*卫视", n, re.I): return 0
    if re.search(r"(河南|HNTV).*(频道|综合|都市|民生|公共|法治|教育|农村|新闻)", n, re.I): return 1
    if HENAN_DIGITAL.search(n): return 2
    return 3

def movie_key(item):
    n = item[0]
    for i, k in enumerate(["CHC", "IPTV", "华数"]):
        if k.lower() in n.lower(): return i
    if re.search(r"(河南|湖南|浙江|江苏|山东|四川|广东|北京|上海|湖北|河北|陕西|辽宁|福建|安徽|江西|重庆|天津)省?", n): return 3
    if re.search(r"(市|深圳|广州|成都|杭州|南京|武汉|西安|青岛|大连|宁波)", n): return 4
    return 5

def variety_key(item):
    n = item[0]
    for i, k in enumerate(["IPTV", "百视通"]):
        if k.lower() in n.lower(): return i
    if re.search(r"(河南|湖南|浙江|江苏|山东|四川|广东|北京|上海)省?", n): return 2
    if re.search(r"(市|深圳|广州|成都|杭州|南京)", n): return 3
    return 4

def music_key(item):
    n = item[0]
    if "iptv" in n.lower(): return 0
    if re.search(r"(河南|湖南|浙江|江苏|山东|四川|广东|北京|上海)省?", n): return 1
    if re.search(r"(市|深圳|广州|成都|杭州)", n): return 2
    return 3

SORTKEY = {
    "超高清": uhd_key,
    "央视": lambda item: cctv_num(item[0]),
    "河南": henan_key,
    "影视": movie_key,
    "综艺": variety_key,
    "音乐": music_key,
}

# ================= 探活 =================
def upstream_update(u):
    try:
        h = requests.head(u, timeout=8, allow_redirects=True, headers=UA).headers
        lm = h.get("Last-Modified")
        if lm: return parsedate_to_datetime(lm).strftime("%y-%m-%d %H:%M")
    except Exception: pass
    m = re.match(r"https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/", u) or \
        re.match(r"https://github\.com/([^/]+)/([^/]+)/raw/", u)
    if m:
        try:
            api = f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}/commits?per_page=1"
            j = requests.get(api, timeout=8, headers=UA).json()
            if j and j[0].get("commit", {}).get("committer", {}).get("date"):
                return parsedate_to_datetime(j[0]["commit"]["committer"]["date"]).strftime("%y-%m-%d %H:%M")
        except Exception: pass
    return "未知"

def relax_timeout(name):
    if is_8k_name(name) or is_4k_name(name): return 20
    return 8

def stream_alive(url, timeout=8):
    try:
        r = requests.head(url, timeout=timeout, allow_redirects=True,
                           headers={"User-Agent": "VLC/3.0"})
        ct = r.headers.get("Content-Type", "")
        if r.status_code in (200, 206) and "text/html" not in ct: return True
        with requests.get(url, stream=True, timeout=timeout,
                           headers={"User-Agent": "VLC/3.0"}) as g:
            if g.status_code in (200, 206) and "text/html" not in g.headers.get("Content-Type", ""):
                try:
                    next(g.iter_content(1)); return True
                except StopIteration: return False
            return False
    except Exception: return False

def real_4k(url, timeout=10):
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "json",
             "-rw_timeout", "10000000", url],
            capture_output=True, text=True, timeout=timeout)
        data = json.loads(r.stdout or "{}")
        streams = data.get("streams") or []
        if not streams: return False
        return int(streams[0].get("width", 0)) >= 3840 and int(streams[0].get("height", 0)) >= 2160
    except Exception: return False

def probe_urls(items):
    res = {}
    if not items: return res
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = {ex.submit(stream_alive, u, relax_timeout(n)): u for n, u in items}
        for f in as_completed(futs):
            res[futs[f]] = f.result()
    return res

# ================= 抓取 =================
def fetch(u):
    try:
        r = requests.get(u, timeout=15, headers=UA)
        r.encoding = r.apparent_encoding or "utf-8"
        if r.status_code != 200 or not r.text.strip(): return None, r.status_code
        return r.text, r.status_code
    except Exception as e:
        log_err(f"源列表拉取失败 {SRC_TAG.get(u, tag_of(u))} {u} -> {e}")
        return None, 0

def parse_any(text):
    out, cur = [], None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line: continue
        if line.startswith("#EXTINF"): cur = line; continue
        if line.startswith("#"): continue
        if "," in line and "://" not in line: continue
        if "," in line and "://" in line:
            n, u = line.split(",", 1); out.append((n.strip(), "", u.strip())); continue
        if cur and "://" in line:
            n = cur.split(",", 1)[-1].strip()
            m = re.search(r'group-title="([^"]+)"', cur)
            out.append((n, m.group(1) if m else "", line)); cur = None
    return out

def run_pool(pool, state):
    common = {k: [] for k in ORDER}
    nets = {k: [] for k in NETS}
    seen, upd = set(), {}
    for u in pool:
        upd[u] = upstream_update(u)
        txt, code = fetch(u)
        if code != 200 or not txt:
            state[u] = {"alive": False, "has_4k": False, "last_build": STAMP}; continue
        local_common = {k: [] for k in ORDER if k != "超高清"}
        local_nets = {k: [] for k in NETS}
        uhd_cand = []
        for n, g, url in parse_any(txt):
            if bad_url_extra(url): continue
            if url in seen: continue
            if bad_group(g) or bad_name(n): continue
            nt = net_of(n, g, url)
            if nt:
                seen.add(url); local_nets[nt].append((norm(n), url)); continue
            grp = route(n, g)
            if not grp: continue
            seen.add(url)
            if grp == "超高清": uhd_cand.append((norm(n), url, n))
            else: local_common[grp].append((norm(n), url))
        allurls = [(n, u) for n, u, _ in uhd_cand] + \
                  [(n, u) for arr in local_common.values() for n, u in arr] + \
                  [(n, u) for arr in local_nets.values() for n, u in arr]
        amap = probe_urls(allurls)
        local_common = {k: [(n, u) for n, u in arr if amap.get(u)] for k, arr in local_common.items()}
        local_nets = {k: [(n, u) for n, u in arr if amap.get(u)] for k, arr in local_nets.items()}
        final_uhd = []
        for nn, url, orig in uhd_cand:
            if not amap.get(url): continue
            if is_8k_name(orig) or is_8k_name(nn): final_uhd.append((nn, url))
            elif is_4k_name(orig) or is_4k_name(nn): final_uhd.append((nn, url))
        common["超高清"].extend(final_uhd)
        for k in local_common: common[k].extend(local_common[k])
        for k in local_nets: nets[k].extend(local_nets[k])
        state[u] = {"alive": True, "has_4k": len(final_uhd) > 0, "last_build": STAMP}
    return common, nets, upd

# ================= 输出 =================
def rank(u, state):
    s = state.get(u, {})
    if not s.get("alive"): return 2
    return 0 if s.get("has_4k") else 1

def mark(u, state):
    s = state.get(u, {})
    if not s.get("alive"): return "离线"
    return "4K在线" if s.get("has_4k") else "1080在线"

def prune_state(state, pool):
    keep = set(pool)
    meta = {"__booted__"}
    for u in list(state.keys()):
        if u in meta: continue
        if u not in keep: del state[u]

def write_one(path, common, nets, net, ordered, upd, state):
    L = []
    for g in ORDER:
        arr = common.get(g, [])
        if g in SORTKEY: arr = sorted(arr, key=SORTKEY[g])
        if not arr: continue
        L.append(f"{g},#genre#"); L += [f"{n},{u}" for n, u in arr]; L.append("")
    if nets.get(net):
        L.append(f"{net},#genre#"); L += [f"{n},{u}" for n, u in nets[net]]; L.append("")
    L.append(f"{STAMP},#genre#")
    for u in ordered:
        s = state.get(u, {})
        t = upd.get(u) or s.get("last_ok") or "未知"
        # 第一列=源池 tag（jsnzkpg/iptvz/...），第二列=更新时间，第三列=状态，第四列链接留空
        L.append(f"{SRC_TAG.get(u, tag_of(u))},{t},{mark(u, state)},")
    if ERRORS:
        L.append("# BUILD_ERRORS,#genre#")
        L += [f"err{i+1},{e}" for i, e in enumerate(ERRORS)]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    open(path, "w", encoding="utf-8").write("\n".join(L) + "\n")

def main():
    if "--check" in sys.argv:
        check_changed(); return
    state = load_state()
    pool = list(RUNTIME_POOL)
    prune_state(state, pool)
    pre = sorted(pool, key=lambda u: rank(u, state))
    common, nets, upd = run_pool(pre, state)
    for u, t in upd.items():
        if t and t != "未知": state.setdefault(u, {})["last_ok"] = t
    ordered = sorted(pool, key=lambda u: rank(u, state))
    state["__booted__"] = True
    save_state(state)
    for net in NETS:
        write_one(OUT[net], common, nets, net, ordered, upd, state)
    print(f"[{REPO}] done ->", ", ".join(os.path.basename(OUT[n]) for n in NETS))
    if ERRORS:
        print("ERRORS:")
        for e in ERRORS: print(" -", e)

if __name__ == "__main__":
    main()
