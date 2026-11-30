import re
import pathlib
import random
import time
import traceback
import requests
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qs, urlparse, urlencode, urlunparse
from playwright.sync_api import sync_playwright

BASE = "https://iptv.cqshushu.com"
LIVE = pathlib.Path("live")
OUT = LIVE / "latest.txt"
IP_FILE = LIVE / "last_ip.txt"
LIVE.mkdir(exist_ok=True)

SEARCH_KW = "联通"
OK_WORDS = ("存活", "新上线")
BLOCK_ROW = ("咪咕", "电信", "移动", "暂时失效")
WANT_ROW = "联通"
BLOCK_T = {"migu"}
MAX_PAGES = 2
GAP_A, GAP_B = 6.0, 12.0

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")

IHOT_WORDS = ("ihot", "爱科幻", "爱江湖", "爱院线", "爱喜剧", "爱浪漫", "爱怀旧",
              "爱谍战", "爱悬疑", "爱经典", "爱都市", "爱娱乐", "爱青春", "爱家庭",
              "爱动漫", "爱玩具", "爱电竞", "爱赛车", "爱体育", "爱世界", "爱旅行",
              "爱解密", "爱军武", "爱幼教", "爱猎奇", "爱历史", "爱科学", "爱时尚",
              "爱探索", "爱美食", "爱奇谈")
BESTV_WORDS = ("bestv", "百视通")
NEWTV_WORDS = ("newtv",)


def now_stamp():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def human_gap():
    time.sleep(random.uniform(GAP_A, GAP_B))


def read_last_ip():
    return IP_FILE.read_text(encoding="utf-8").strip() if IP_FILE.exists() else ""


def write_last_ip(ip):
    IP_FILE.write_text(ip, encoding="utf-8")


def is_blocked_url(u):
    try:
        q = parse_qs(urlparse(u).query)
        return (q.get("t") or [""])[0].lower() in BLOCK_T
    except Exception:
        return False


def build_page_url(cur, n):
    p = urlparse(cur)
    q = parse_qs(p.query)
    q["page"] = [str(n)]
    return urlunparse(p._replace(query=urlencode({k: v[0] for k, v in q.items()})))


def row_hit(flat):
    if not any(w in flat for w in OK_WORDS):
        return False
    if any(b in flat for b in BLOCK_ROW):
        return False
    if WANT_ROW not in flat:
        return False
    return bool(re.search(r"(\d{1,3}\.){3}\d{1,3}", flat))


def scan_rows(page, pn=1):
    rows = page.locator("tr")
    n = rows.count()
    if n == 0:
        print(f"page {pn}: 0 rows")
        return None, None
    print(f"--- page {pn} 前5行 ---")
    for i in range(min(5, n)):
        raw = rows.nth(i).inner_text().replace(" ", "").replace("\n", "")[:80]
        print(f"  row{i}: {raw}")
    print("--- end ---")
    best = None
    fb = None
    for i in range(n):
        flat = rows.nth(i).inner_text().replace(" ", "").replace("\n", "")
        if "IP" in flat and "状态" in flat:
            continue
        if not row_hit(flat):
            continue
        ip = re.search(r"(\d{1,3}\.){3}\d{1,3}", flat).group(0)
        if fb is None:
            fb = (i, ip)
        low = flat.lower()
        if "咪咕" not in flat and "migu" not in low:
            return (i, ip), fb
    return None, fb


def hit_ratelimit(page):
    try:
        t = page.inner_text("body")
        return ("过于频繁" in t) or ("请稍后重试" in t)
    except Exception:
        return False


def next_page(page, pn):
    for sel in ["a.pagination-btn:has-text('下一页')",
                "a:has-text('下一页')", "button:has-text('下一页')",
                "a.pagination-btn:has-text('›')", "a[rel='next']"]:
        b = page.locator(sel).first
        if b.count() and b.is_visible():
            before = page.locator("tr").count()
            b.click()
            human_gap()
            if hit_ratelimit(page):
                print("限流，退避 15s")
                time.sleep(15)
                page.reload(wait_until="domcontentloaded")
                page.wait_for_timeout(2000)
            if page.locator("tr").count() != before:
                return True
    nxt = build_page_url(page.url, pn + 1)
    try:
        page.goto(nxt, wait_until="domcontentloaded", timeout=30000)
        human_gap()
        if hit_ratelimit(page):
            print("限流，退避 15s")
            time.sleep(15)
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
        return "page=" in nxt
    except Exception as e:
        print(f"next_page fail: {e}")
        return False


def grab_txt_url(page, ctx):
    cap = {"url": None}
    # 主路：劫持 copyToClipboard 截参（headless 系统剪贴板不可靠 <ai-citation index="9"></ai-citation>）
    try:
        page.evaluate("""
        () => {
            if (!window.__captured) window.__captured = null;
            const orig = window.copyToClipboard;
            window.copyToClipboard = function(u){
                window.__captured = u;
                try { if (typeof orig === 'function') orig.apply(this, arguments); } catch(e){}
                try { if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(String(u)); } catch(e){}
            };
        }
        """)
    except Exception:
        pass

    def on_req(req):
        u = req.url
        if ("index.php" in u and "format=txt" in u
                and "s=" in u and "t=" in u and not is_blocked_url(u)):
            cap["url"] = u

    page.on("request", on_req)
    btn = page.locator("[onclick*='copyToClipboard']", has_text=re.compile(r"TXT")).first
    if btn.count() == 0:
        btn = page.get_by_text(re.compile(r"TXT接口"), exact=False).first
    if btn.count() == 0:
        btn = page.locator("a", has_text=re.compile(r"TXT")).first
    if btn.count() == 0:
        return None
    btn.click()
    page.wait_for_timeout(2500)
    if cap["url"]:
        return cap["url"]
    try:
        hij = page.evaluate("() => window.__captured")
        print("hijacked =", hij)
        if hij and "format=txt" in hij and "s=" in hij and not is_blocked_url(hij.strip()):
            return hij.strip()
    except Exception:
        pass
    try:
        clip = page.evaluate("() => navigator.clipboard.readText()")
        if clip and "format=txt" in clip and "s=" in clip and not is_blocked_url(clip.strip()):
            return clip.strip()
    except Exception:
        pass
    for pg in ctx.pages:
        if "format=txt" in pg.url and "s=" in pg.url and not is_blocked_url(pg.url):
            return pg.url
    a = page.locator("a[href*='format=txt']").first
    if a.count():
        h = a.get_attribute("href") or ""
        h = h if h.startswith("http") else BASE + "/" + h.lstrip("/")
        if not is_blocked_url(h):
            return h
    return None


def has_cctv4k(text):
    """正文必须有 CCTV4K 类频道才继续；兼容 CCTV4K / CCTV-4K / CCTV 4K /
       CCTV超高清 / CCTV 超高清 / CCTV-超高清 / CCTV16 4K / UHD"""
    for line in text.splitlines():
        n = line.split(",")[0].upper()
        n = n.replace(" ", "").replace("-", "").replace("_", "")
        if "CCTV" in n and ("4K" in n or "UHD" in n or "超高清" in n):
            return True
        raw_up = line.upper().replace(" ", "")
        if "CCTV超高清" in raw_up or ("CCTV" in raw_up and "超高清" in raw_up):
            return True
    return False


def regroup(raw):
    other = now_stamp()
    keys = ["超高清", "央视", "卫视", "河南", "iHot/爱系列", "BesTV/百视通", "NewTV", other]
    bk = {k: [] for k in keys}
    for line in raw.splitlines():
        line = line.strip()
        if not line or "#genre#" in line or "://" not in line:
            continue
        p = line.split(",", 1)
        if len(p) < 2:
            continue
        name, url = p[0].strip(), p[1].strip()
        low = (name + " " + url).lower()
        if any(w in low for w in ("migu", "咪咕", "电信", "移动")):
            continue
        up = name.upper()
        if any(w in low for w in IHOT_WORDS) or "IHOT" in up:
            g = "iHot/爱系列"
        elif any(w in low for w in BESTV_WORDS):
            g = "BesTV/百视通"
        elif any(w in low for w in NEWTV_WORDS):
            g = "NewTV"
        elif ("超高清" in name) or ("4K" in up) or ("UHD" in up):  # 超清不进
            g = "超高清"
        elif "CCTV" in up or "央视" in name:
            g = "央视"
        elif "卫视" in name:
            g = "卫视"
        elif "河南" in name:
            g = "河南"
        else:
            g = other
        bk[g].append((name, url))
    out = []
    for g in keys:
        if not bk.get(g):
            continue          # 空组不输出
        out.append(f"{g},#genre#")
        for n, u in bk[g]:
            out.append(f"{n},{u}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def main():
    last_ip = read_last_ip()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(
            user_agent=UA,
            permissions=["clipboard-read", "clipboard-write"],
        )
        page = ctx.new_page()
        page.goto(BASE + "/", timeout=60000, wait_until="domcontentloaded")

        page.wait_for_selector("input", timeout=60000)
        inp = page.locator("input").first
        inp.fill("", timeout=60000)
        inp.fill(SEARCH_KW, timeout=60000)
        inp.press("Enter")
        page.wait_for_function(
            "() => document.querySelectorAll('tr').length>1 && !document.body.innerText.includes('加载中')",
            timeout=30000)
        page.wait_for_timeout(1200)

        tgt = None
        ip = None
        fb = None
        for pn in range(1, MAX_PAGES + 1):
            best, any_ok = scan_rows(page, pn)
            if best:
                tgt, ip = best
                print(f"page {pn}: hit 联通非咪咕 (搜索={SEARCH_KW})")
                break
            if any_ok and fb is None:
                fb = any_ok
            print(f"page {pn}: no 联通非咪咕, next")
            if pn == MAX_PAGES:
                break
            if not next_page(page, pn):
                print(f"next_page failed at {pn}")
                break
        if tgt is None and fb:
            tgt, ip = fb
            print("warn: 用联通兜底行")
        if tgt is None:
            raise SystemExit(f"翻{MAX_PAGES}页无存活/新上线 联通节点 (搜索={SEARCH_KW})")

        print("picked ip:", ip, "| last ip:", last_ip or "(none)")
        if ip == last_ip:
            print(f"SKIP: 同 IP({ip})，不复制 TXT，不覆盖 latest.txt")
            browser.close()
            return

        page.locator("tr").nth(tgt).locator("td").first.click()
        page.wait_for_timeout(4000)
        page.get_by_text("查看频道列表", exact=False).first.click()
        page.wait_for_timeout(3500)
        txt_url = grab_txt_url(page, ctx)
        browser.close()

    if not txt_url:
        raise SystemExit("五路兜底都没拿到 TXT接口 URL")
    print("today api:", txt_url[:110])

    r = requests.get(txt_url, headers={"User-Agent": UA, "Referer": BASE + "/"}, timeout=30)
    if r.encoding is None or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding or "utf-8"
    text = r.text.strip()
    if len(text) < 20:
        raise SystemExit("TXT 正文为空，保留旧 latest.txt")

    if not has_cctv4k(text):
        raise SystemExit("频道列表无 CCTV4K/超高清，按规则不采用此 IP，保留旧 latest.txt")

    g = regroup(text)
    if not g.strip():
        raise SystemExit("分组后为空，保留旧 latest.txt")

    OUT.write_text(g, encoding="utf-8")
    write_last_ip(ip)
    print("saved", OUT, "last_ip=", ip, now_stamp())


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        print("SYSTEMEXIT:", e)
        raise
    except Exception:
        traceback.print_exc()
        raise
