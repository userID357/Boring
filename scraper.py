import re
import pathlib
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

SEARCH_KW = "CCTV4K"
OK_WORDS = ("存活", "新上线")
BLOCK_ROW = ("咪咕", "电信", "移动", "暂时失效")
WANT_ROW = "联通"
BLOCK_T = {"migu"}
MAX_PAGES = 10

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def now_stamp():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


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
    # 调试：过滤前先打本页前5行原始文本
    print(f"--- page {pn} 前5行原始文本 ---")
    for i in range(min(5, n)):
        raw = rows.nth(i).inner_text().replace(" ", "").replace("\n", "")[:80]
        print(f"  row{i}: {raw}")
    print(f"--- end page {pn} ---")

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


def _cur_page(page):
    a = page.locator("a.pagination-btn.active").first
    if a.count():
        t = a.inner_text().strip()
        if t.isdigit():
            return int(t)
    q = parse_qs(urlparse(page.url).query)
    return int((q.get("page") or ["1"])[0])


def next_page(page, pn):
    # 先试按钮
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
    # 按钮不行硬跳 URL page+1（保留 q= 等参数）
    nxt = build_page_url(page.url, pn + 1)
    try:
        page.goto(nxt, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1200)
        return "page=" in nxt
    except Exception as e:
        print(f"next_page goto fail: {e}")
        return False


def grab_txt_url(page, ctx):
    cap = {"url": None}
    # 主路：劫持 copyToClipboard 截参（headless 系统剪贴板不可靠 <ai-citation index="1"></ai-citation>）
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


def regroup(raw):
    other = now_stamp()
    bk = {"超高清": [], "央视": [], "卫视": [], "河南": [], other: []}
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
        is_uhd = ("超高清" in name) or ("4K" in up) or ("UHD" in up)  # 超清不进
        if is_uhd:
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
    for g in ["超高清", "央视", "卫视", "河南", other]:
        if not bk.get(g):
            continue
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

        # 1+2 搜 CCTV4K（频道名反查 IP，唯一用到 SEARCH_KW 处）
        page.wait_for_selector("input", timeout=60000)
        inp = page.locator("input").first
        inp.fill("", timeout=60000)
        inp.fill(SEARCH_KW, timeout=60000)
        inp.press("Enter")
        page.wait_for_function(
            "() => document.querySelectorAll('tr').length>1 && !document.body.innerText.includes('加载中')",
            timeout=30000)
        page.wait_for_timeout(1200)

        # 3 翻页找首个 联通/非咪咕/存活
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
            if not next_page(page, pn):
                print(f"next_page failed at page {pn}, stop")
                break
        if tgt is None and fb:
            tgt, ip = fb
            print("warn: 用联通兜底行")
        if tgt is None:
            raise SystemExit(f"翻{MAX_PAGES}页无存活/新上线 联通节点 (搜索={SEARCH_KW})")

        print("picked ip:", ip, "| last ip:", last_ip or "(none)")
        # 8 同 IP 跳过复制 TXT
        if ip == last_ip:
            print(f"SKIP: 本次 IP 与上次相同({ip})，不复制 TXT接口，不覆盖 latest.txt")
            browser.close()
            return

        # 4 进详情 5 查看频道列表 6 复制 TXT接口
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
        raise SystemExit("TXT 正文为空，保留旧 latest.txt 不覆盖")
    g = regroup(text)
    if not g.strip():
        raise SystemExit("分组后为空，保留旧 latest.txt 不覆盖")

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
