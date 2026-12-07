#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import re, os, json, time, unicodedata, requests
from pathlib import Path
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).parent
STATE = ROOT / "state.json"
OUT = ROOT / "output" / "Boring.txt"
SRC_FILE = ROOT / "sources.txt"

GH_TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or None
LOCAL_TZ = timezone(timedelta(hours=8))
GH_API = "https://api.github.com"

GROUP_ORDER = ["超高清","央视","央视数字","卫视","河南","广播",
               "IPTV","iHOT","BesTV","华数","NewTV"]
WEISHI_ORDER = ["北京","上海","天津","重庆","河北","山西","辽宁","吉林","黑龙江",
    "江苏","浙江","安徽","福建","江西","山东","河南","湖北","湖南","广东","海南",
    "四川","贵州","云南","陕西","甘肃","青海","内蒙古","广西","西藏","宁夏","新疆",
    "香港","澳门","台湾"]
DROP_KW = ["购物","电视购物","港澳","香港","澳门","台湾","台视","中视","华视"]

# ---------- 基础 ----------
def load_pool():
    pool=[]
    for line in SRC_FILE.read_text(encoding="utf-8").splitlines():
        line=line.strip()
        if not line or line.startswith("#"): continue
        parts=re.split(r"\s+", line, 1)
        if len(parts)<2: continue
        pool.append({"tag":parts[0],"url":parts[1]})
    return pool

def load_state():
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}

def norm_name(raw):
    s=unicodedata.normalize("NFKC", raw)
    s=re.sub(r"\s+","",s)
    s=re.sub(r"[（）()\[\]{}【】《》<>|\\/·\-—_.~!！,，:：;；'\"`]","",s)
    s=re.sub(r"(SD|480[Pp]?|720[Pp]?|1080[Pp]?|4[Kk]|8[Kk]|高清|标清|超清)","",s)
    s=s.upper()
    alias={"CCTV1综合":"CCTV1","CCTV2财经":"CCTV2","CCTV3综艺":"CCTV3",
      "CCTV4中文国际":"CCTV4","CCTV5体育":"CCTV5","CCTV5+体育赛事":"CCTV5P",
      "CCTV6电影":"CCTV6","CCTV7国防军事":"CCTV7","CCTV8电视剧":"CCTV8",
      "CCTV9纪录":"CCTV9","CCTV10科教":"CCTV10","CCTV11戏曲":"CCTV11",
      "CCTV12社会与法":"CCTV12","CCTV13新闻":"CCTV13","CCTV14少儿":"CCTV14",
      "CCTV15音乐":"CCTV15","CCTV16奥林匹克":"CCTV16","CCTV17农业农村":"CCTV17",
      "IHOT":"IHOT","爱奇艺":"IHOT","百视通":"BESTV","华数":"HUASHU",
      "NEW TV":"NEWTV","新电视":"NEWTV"}
    return alias.get(s,s)

def detect_q(name,url):
    b=(name+" "+url).upper()
    if "4K" in b or "8K" in b: return "4K"
    if "1080" in b: return "1080"
    if any(x in b for x in ["720","SD","标清"]): return "720"
    return "1080"

def is_drop(raw):
    return any(k in raw for k in DROP_KW)

def parse_body(text):
    out=[]; lines=text.splitlines(); i=0
    while i<len(lines):
        line=lines[i].strip()
        if line.startswith("#EXTINF:"):
            name=line.split(",",1)[-1].strip() if "," in line else ""
            j=i+1
            while j<len(lines) and not lines[j].strip(): j+=1
            if j<len(lines):
                u=lines[j].strip()
                if u.startswith(("http","rtsp","rtmp")): out.append((name,u))
            i=j+1; continue
        if line and not line.startswith("#"):
            m=re.search(r"(https?://\S+|rtsp://\S+|rtmp://\S+)",line)
            if m:
                name=re.sub(r"(https?://\S+|rtsp://\S+|rtmp://\S+)","",line).strip(" ,，-—")
                out.append((name,m.group(1)))
        i+=1
    return out

def fetch_src(url,timeout=15):
    try:
        r=requests.get(url,timeout=timeout,headers={"User-Agent":"Mozilla/5.0"})
        if r.status_code!=200: return None,"离线"
        ents=parse_body(r.text)
        return ents,"在线"
    except Exception:
        return None,"离线"

def diff_changed(old,new):
    if old is None: return True
    return len(old)!=len(new) or set(old)!=set(new)

# ---------- GitHub 上游时间 ----------
def gh_repo_from_raw(url):
    m=re.match(r"https://github\.com/([^/]+)/([^/]+)/raw/",url)
    return (m.group(1),m.group(2)) if m else None

def upstream_push_time(url,token=None,timeout=8):
    rp=gh_repo_from_raw(url)
    if not rp: return None
    owner,repo=rp
    headers={"Accept":"application/vnd.github+json","User-Agent":"boring-iptv"}
    if token: headers["Authorization"]=f"Bearer {token}"
    try:
        r=requests.get(f"{GH_API}/repos/{owner}/{repo}/actions/runs",
            params={"status":"completed","per_page":1},headers=headers,timeout=timeout)
        if r.status_code!=200: return None
        runs=r.json().get("workflow_runs") or []
        if not runs: return None
        ts=runs[0].get("updated_at") or runs[0].get("run_started_at")
        if not ts: return None
        dt=datetime.fromisoformat(ts.replace("Z","+00:00")).astimezone(LOCAL_TZ)
        return dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return None

def any_upstream_changed(pool,state):
    must=False
    for item in pool:
        rp=gh_repo_from_raw(item["url"])
        if not rp:
            continue  # 自建源不参与门控
        up=upstream_push_time(item["url"],token=GH_TOKEN)
        if up is None:
            must=True
            continue
        item["_upstream_at"]=up
        if state.get(item["url"],{}).get("upstream_at")!=up:
            must=True
    return must

# ---------- 分类/排序 ----------
def classify(ch):
    raw=ch["raw_name"]; n=norm_name(raw); u=ch["url"].lower()
    if is_drop(raw): return None
    if any(n.startswith(x) or x in n for x in ["CCTV4K","CCTV8K","CCTV16"]) or "4K" in raw.upper() or "4k" in u:
        return "超高清"
    if re.search(r"(卫视|北京|上海|广东|浙江|江苏|湖南|山东)4K",raw): return "超高清"
    if re.search(r"(市|哈尔滨|成都|广州|深圳)4K",raw): return "超高清"
    m=re.match(r"CCTV(\d{1,2})",n)
    if m and 1<=int(m.group(1))<=17 and "4K" not in raw.upper(): return "央视"
    if "中数" in ch.get("src_tag","") and "汽摩" not in raw: return "央视数字"
    for w in WEISHI_ORDER:
        if w in raw and "卫视" in raw: return "卫视"
    if "河南" in raw: return "河南"
    if "广播" in raw or "/radio" in u or "fm" in u: return "广播"
    t=ch.get("src_tag","").upper()
    if "IPTV" in t or "iptv" in u: return "IPTV"
    if "IHOT" in t or "ihot" in u or "爱奇艺" in t: return "iHOT"
    if "BESTV" in t or "bestv" in u or "百视通" in t: return "BesTV"
    if "华数" in t or "wasu" in u or "huashu" in u: return "华数"
    if "NEWTV" in t or "newtv" in u or "新电视" in t: return "NewTV"
    return None

def sort_key(g,ch):
    n=norm_name(ch["raw_name"])
    if g=="央视":
        m=re.match(r"CCTV(\d+)",n); return int(m.group(1)) if m else 99
    if g=="超高清":
        pri=["CCTV4K","CCTV8K","CCTV16","4K","卫视4K","市4K"]
        for i,x in enumerate(pri):
            if x in n or x in ch["raw_name"].upper(): return i
        return 99
    if g=="卫视":
        for i,w in enumerate(WEISHI_ORDER):
            if w in ch["raw_name"]: return i
        return 99
    if g=="河南":
        for i,k in enumerate(["电视台","付费","DTMB","新媒体","境外"]):
            if k in ch["raw_name"] or k.upper() in ch["raw_name"].upper(): return i
        return 99
    return 0

# ---------- 主流程 ----------
def main():
    pool=load_pool()
    st=load_state()

    if not any_upstream_changed(pool,st):
        print("no github-upstream change, skip full build")
        return

    now=time.strftime("%Y-%m-%d %H:%M")
    new_st={}; src_status=[]; channels=[]

    for item in pool:
        url=item["url"]; old=st.get(url,{})
        ents,online=fetch_src(url)
        if online=="离线":
            new_st[url]={
                "links":old.get("links"),
                "changed_at":old.get("changed_at",now),
                "upstream_at":item.get("_upstream_at",old.get("upstream_at")),
            }
            src_status.append((item["tag"],old.get("changed_at",now),"-","离线"))
            continue
        links=[u for _,u in ents]
        changed=diff_changed(old.get("links"),links)
        cat=now if changed else old.get("changed_at",now)
        new_st[url]={
            "links":links,
            "changed_at":cat,
            "upstream_at":item.get("_upstream_at",old.get("upstream_at")),
        }
        sq=detect_q(" ".join(links),"")
        shown=item.get("_upstream_at") or cat
        src_status.append((item["tag"],shown,sq,"在线"))
        for name,u in ents:
            if detect_q(name,u) in ("720","SD"): continue
            channels.append({"raw_name":name,"url":u,"src_tag":item["tag"]})

    STATE.write_text(json.dumps(new_st,ensure_ascii=False),encoding="utf-8")

    buckets={g:[] for g in GROUP_ORDER}
    for ch in channels:
        g=classify(ch)
        if g: buckets[g].append(ch)

    OUT.parent.mkdir(parents=True,exist_ok=True)
    with OUT.open("w",encoding="utf-8") as f:
        first=True
        for g in GROUP_ORDER:
            arr=sorted(buckets[g],key=lambda x:sort_key(g,x))
            if not arr: continue
            if not first: f.write("\n")
            f.write(f"{g},#genre#\n")
            for ch in arr:
                f.write(f"{norm_name(ch['raw_name'])},{ch['url']}\n")
            first=False
        if not first: f.write("\n")
        f.write(f"{now},#genre#\n")
        for tag,shown,sq,online in src_status:
            f.write(f"{tag}|{shown}|{sq}|{online},\n")
    print(f"written {OUT} at {now}")

if __name__=="__main__":
    main()
