import re, time, hashlib, pathlib, requests
from urllib.parse import urljoin

BASE = "https://iptv.cqshushu.com"
OUT = pathlib.Path("live/latest.txt")
OUT.parent.mkdir(exist_ok=True)
S = requests.Session()
S.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": BASE + "/",
    "X-Requested-With": "XMLHttpRequest",
})
OK_STATUS = ("存活", "新上线")

# ---------- 1. 候选列表接口（按顺序试，谁通谁用）----------
LIST_ENDPOINTS = [
    "/api/list.php?kw={kw}&page=1",
    "/iptv_list.php?action=search&q={kw}",
    "/api.php?act=search&kw={kw}",
    "/index.php?m=search&kw={kw}&ajax=1",
]

def fetch_list(kw="超高清"):
    for ep in LIST_ENDPOINTS:
        url = BASE + ep.format(kw=kw)
        try:
            r = S.get(url, timeout=15)
            if r.status_code == 200 and ("存活" in r.text or "新上线" in r.text or "ip" in r.text.lower()):
                return r.text, url
        except Exception:
            pass
    # 兜底：拉首页 HTML 正则抠表格行
    r = S.get(BASE + "/", timeout=15)
    html = r.text
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S)
    for row in rows:
        if any(s in row for s in OK_STATUS):
            return row, "html-fallback"
    return None, None

# ---------- 2. 从列表文本里挑首个 存活/新上线 的 IP ----------
def pick_first_alive(list_text):
    # JSON 接口：尝试抽 ip 字段
    ips = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", list_text)
    # 按出现顺序，配合状态词粗筛
    # 若是 HTML 行：一行里同时有 ip 和 状态词才算
    chunks = re.split(r"</tr>|<br>|\\n", list_text)
    for c in chunks:
        if any(s in c for s in OK_STATUS):
            m = re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", c)
            if m:
                return m.group(0)
    return ips[0] if ips else None

# ---------- 3. 频道 TXT 接口候选 ----------
CHANNEL_ENDPOINTS = [
    "/iptv_channel.php?ip={ip}&type=txt",
    "/api/channel.php?ip={ip}&fmt=txt",
    "/iptv_channel.php?ip={ip}&download=txt",
    "/get_channel.php?ip={ip}&type=txt",
]

def fetch_channel_txt(ip):
    for ep in CHANNEL_ENDPOINTS:
        url = BASE + ep.format(ip=ip)
        try:
            r = S.get(url, timeout=20)
            if r.status_code == 200 and len(r.text.strip()) > 20 and ("," in r.text or "#" in r.text or "http" in r.text):
                r.encoding = r.apparent_encoding or "utf-8"
                return r.text
        except Exception:
            pass
    # 兜底：详情页 HTML 里抠 <pre>/<textarea> 或 TXT接口 文本
    d = S.get(BASE + f"/iptv_detail.php?ip={ip}", timeout=15).text
    m = re.search(r"<pre[^>]*>(.*?)</pre>", d, re.S) or re.search(r"<textarea[^>]*>(.*?)</textarea>", d, re.S)
    if m:
        return re.sub(r"<[^>]+>", "", m.group(1))
    return None

# ---------- main ----------
lt, src = fetch_list("超高清")
if not lt:
    raise SystemExit("列表没拿到，去 F12 补 LIST_ENDPOINTS")
ip = pick_first_alive(lt)
if not ip:
    raise SystemExit("无存活/新上线超高清IP")
print("picked:", ip, "via", src)

txt = fetch_channel_txt(ip)
if not txt:
    raise SystemExit("频道TXT没拿到，去 F12 补 CHANNEL_ENDPOINTS")
OUT.write_text(txt, encoding="utf-8")
print("saved", OUT, len(txt))
