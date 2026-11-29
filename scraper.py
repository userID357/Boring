import re
import pathlib
import traceback
import requests
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qs, urlparse, urlencode, urlunparse
from playwright.sync_api import sync_playwright

BASE = "http://iptv.cqshushu.com"
OUT = pathlib.Path("live/latest.txt")
OUT.parent.mkdir(exist_ok=True)

SEARCH_KW = "CCTV4K"          # 只用于首页搜索框：频道名反查 IP
OK_WORDS = ("存活", "新上线")
BLOCK_ROW = ("咪咕", "电信", "移动", "暂时失效")
WANT_ROW = "联通"
BLOCK_T = {"migu"}
MAX_PAGES = 10

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def now_stamp():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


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
    # flat = 行 inner_text 去空格；不拿 CCTV4K 比行文本，只挑节点
    if not any(w in flat for w in OK_WORDS):
        return False
    if any(b in flat for b in BLOCK_ROW):
        return False
    if WANT_ROW not in flat:
        return False
    return bool(re.search(r"(\d{1,3}\.){3}\d{1,3}", flat))


def scan_rows(page):
    rows = page.locator("tr")
    best = None
    fb = None
    for i in range(rows.count()):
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


def _cur_page(page):
    a = page.locator("a.pagination-btn.active").first
    if a.count():
        t = a.inner_text().strip()
        if t.isdigit():
            return int(t)
    q = parse_qs(urlparse(page.url).query)
    return int((q.get("page") or ["1"])[0])


def next_page(page):
    for sel in ["a.pagination-btn:has-text('下一页')",
                "a:has-text('下一页')", "button:has-text('下一页')",
                "a.pagination-btn:has-text('›')", "a[rel='next']"]:
        b = page.locator(sel).first
        if b.count() and b.is_visible():
            before = page.locator("tr").count()
            b.click()
            page.wait_for_timeout(1500)
            if page.locator("tr").count() != before:
                return True
    nxt = build_page_url(page.url, _cur_page(page) + 1)
    page.goto(nxt, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(1200)
    return page.locator("tr").count() > 1


def grab_txt_url(page, ctx):
    cap = {"url": None}

    # 主路：进详情页先劫持 copyToClipboard，截参数，不碰系统剪贴板 <ai-citation index="9"></ai-citation>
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

    page.on("request", on_req)   # 路1 XHR

    btn = page.locator("[onclick*='copyToClipboard']", has_tex
