import re, os, json, requests
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
JIEKOU = "https://iptv.cqshushu.com/jiekou.php"
STAMP = datetime.now().strftime("%Y%m%d%H%M")
STATE_PATH = os.path.join(BASE, "source_state.json")

ORDER = ["超高清","央视","央视数字","卫视","河南","音乐","影视","综艺"]
NETS = ["移动","电信","联通"]
OUT = {
    "移动": os.path.join(BASE, "iptv_mobile.txt"),
    "电信": os.path.join(BASE, "iptv_telecom.txt"),
    "联通": os.path.join(BASE, "iptv_unicom.txt"),
}

def load_lines(fn):
    p = os.path.join(BASE, fn)
    if not os.path.exists(p): return []
    return [l.strip() for l in open(p, encoding="utf-8") if l.strip() and not l.startswith("#")]

def load_tags():
    p = os.path.join(BASE, "tags.txt"); m = {}
    if os.path.exists(p):
        for l in open(p, encoding="utf-8"):
            if "\t" in l:
                u,t = l.rstrip("\n").split("\t",1); m[u.strip()] = t.strip()
    return m

MAIN   = load_lines("sources_main.txt")
BACKUP = load_lines("sources_backup.txt")
TAGS   = load_tags()
def tag_of(u): return TAGS.get(u) or re.sub(r"^https?://","",u).split("/")[0]

def fetch(u):
    try:
        r = requests.get(u, timeout=15); r.encoding="utf-8"
        lm = r.headers.get("Last-Modified")
        upd = parsedate_to_datetime(lm).strftime("%y-%m-%d %H:%M") if lm else datetime.now().strftime("%y-%m-%d %H:%M")
        return r.text, upd, r.status_code
    except Exception:
        return None, None, 0

def head_fresh(u):
    try:
        lm = requests.head(u, timeout=8, allow_redirects=True).headers.get("Last-Modified")
        if not lm: return False
        dt = parsedate_to_datetime(lm)
        return datetime.now().replace(tzinfo=dt.tzinfo) - dt <= timedelta(hours=24)
    except Exception:
        return False

def parse_any(text):
    out=[]; cur=None
    for raw in text.splitlines():
        line=raw.strip()
        if not line: continue
        if line.startswith("#EXTINF"): cur=line; continue
        if line.startswith("#"): continue
        if "," in line and "://" not in line: continue
        if "," in line and "://" in line:
            n,u=line.split(",",1); out.append((n.strip(),"",u.strip())); continue
        if cur and "://" in line:
            n=cur.split(",",1)[-1].strip()
            m=re.search(r'group-title="([^"]+)"',cur)
            out.append((n, m.group(1) if m else "", line)); cur=None
    return out

def bad_url(u):
    u = u.lower()
    if "migu" in u: return True
    if re.match(r"^https?://\[", u): return True              # 纯 IPv6
    if re.search(r"720[pP]\b", u): return True                # 720 及以下
    if any(k in u for k in ["loop", "replay", "轮播"]): return True
    # 点播/录播文件直接丢（含 ?query 和 #fragment）
    if re.search(r"\.(mp4|m4a|mkv|webm)(\?|#|$)", u): return True
    return False

def drop_group(g):
    return any(k in g for k in ["体育","购物"])

def is_4k(n): return bool(re.search(r"4K|8K|UHD",n,re.I)) and "超清" not in n

def net_of(n,g):
    s = n + " " + g
    if "移动" in s: return "移动"
    if "电信" in s: return "电信"
    if "联通" in s or "UNICOM" in s.upper(): return "联通"
    return None

def route(n,g):
    if drop_group(g): return None
    if is_4k(n): return "超高清"
    if re.search(r"CCTV-(1[0-7]|[1-9])\b",n) and not re.search(r"风云|剧场|数字",n): return "央视"
    if "CCTV" in n or "风云" in n or "剧场" in n: return "央视数字"
    if "河南" in n or "HNTV" in n.upper(): return "河南"
    if "卫视" in n: return "卫视"
    if re.search(r"音乐|Music|FM",n,re.I): return "音乐"
    if re.search(r"电影|影视|剧场|Movie",n,re.I): return "影视"
    if re.search(r"综艺|Variety|娱乐",n,re.I): return "综艺"
    return None

def uhd_key(n):
    if re.search(r"CCTV",n,re.I): return 0
    if "卫视" in n: return 1
    return 2

def run_pool(pool, state):
    common={k:[] for k in ORDER}; nets={k:[] for k in NETS}; seen=set(); upd={}
    for u in pool:
        txt,updstr,code=fetch(u); upd[u]=updstr or "未知"
        if code!=200 or not txt:
            state[u]={"alive":False,"has_4k":False,"fresh":False}; continue
        has4=False
        for n,g,url in parse_any(txt):
            if bad_url(url) or url in seen: continue
            if drop_group(g): continue
            nt = net_of(n,g)
            if nt:
                seen.add(url); nets[nt].append((n,url)); continue
            grp = route(n,g)
            if not grp: continue
            seen.add(url); common[grp].append((n,url))
            if grp=="超高清": has4=True
        state[u]={"alive":True,"has_4k":has4,"fresh":head_fresh(u)}
    return common, nets, upd

def write_one(path, common, net_list, net_name, pool, upd, jk):
    gname = STAMP if jk else f"{STAMP} jiekou.php打不开"
    L=[]
    for g in ORDER:
        arr=common[g]
        if g=="超高清": arr=sorted(arr,key=lambda x:uhd_key(x[0]))
        if not arr: continue
        L.append(f"{g},#genre#")
        L += [f"{n},{u}" for n,u in arr]
        L.append("")
    if net_list:
        L.append(f"{net_name},#genre#")
        L += [f"{n},{u}" for n,u in net_list]
        L.append("")
    L.append(f"{gname},#genre#")
    for u in pool:
        L.append(f"{tag_of(u)},{upd.get(u,'未知')}")
    open(path,"w",encoding="utf-8").write("\n".join(L)+"\n")

def main():
    try: state=json.load(open(STATE_PATH,encoding="utf-8"))
    except: state={}

    primary=[u for u in MAIN if state.get(u,{}).get("alive") and state.get(u,{}).get("has_4k") and state.get(u,{}).get("fresh")] or MAIN[:]
    common, nets, upd = run_pool(primary, state)

    if not common["超高清"]:
        rest=[u for u in BACKUP if u not in primary]
        if rest:
            c2,n2,u2 = run_pool(rest, state)
            for k in ORDER: common[k]+=c2[k]
            for k in NETS:  nets[k]+=n2[k]
            upd.update(u2)
            primary = primary + rest

    json.dump(state,open(STATE_PATH,"w",encoding="utf-8"),ensure_ascii=False,indent=1)

    try: requests.get(JIEKOU,timeout=8); jk=True
    except: jk=False

    for net in NETS:
        write_one(OUT[net], common, nets[net], net, primary, upd, jk)
    print("done -> iptv_mobile.txt / iptv_telecom.txt / iptv_unicom.txt")

if __name__=="__main__":
    main()
