import re
import pathlib
import traceback
import requests
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright

BASE = "http://iptv.cqshushu.com"
OUT = pathlib.Path("live/latest.txt")
OUT.parent.mkdir(exist_ok=True)

SEARCH_KW = "CCTV4K"
OK_WORDS = ("存活", "新上线")
BLOCK_T = {"migu"}
BLOCK_ROW = ("咪咕", "电信", "移动", "暂时失效")
WANT_ROW = "联通"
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


def row_ok(flat):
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
    fallback = None
    for i in range(rows.count()):
        flat = rows.nth(i).inner_text().replace(" ", "").replace("\n", "")
        if "IP" in flat and "状态" in flat:
            continue
        if not row_ok(flat):
            continue
        ip = re.search(r"(\d{1,3}\.){3}\d{1,3}", flat).group(0)
        if fallback is None:
            fallback = (i, ip)
        if "咪咕" not in flat and "migu" not flat.lower():
            return (i, ip), fallback
    return None, fallback


def next_page(page):
    for txt in ["下一页", "下页", "›", ">"]:
        b = page.get_by_text(txt, exact=True).first
        if b.count() and b.is_enabled():
            before = page.locator("tr").count()
            b.click()
            page.wait_for_timeout(1800)
            if page.locator("tr").count() != before:
                return True
    more = page.get_by_text(re.compile("加载更多|更多"), exact=False).first
    if more.count() and more.is_enabled():
        more.click()
        page.wait_for_timeout(1800)
        return True
    old = page.evaluate("() => document.querySelectorAll('tr').length")
    for _ in range(3):
        page.evaluate("() => window.scrollBy(0, document.body.scrollHeight)")
        page.wait_for_timeout(700)
    return page.evaluate("() => document.querySelectorAll('tr').length") > old


def grab_txt_url(page, ctx):
    """点 TXT接口 后，四路兜底拿当天 s= 链接"""
    cap = {"url": None}

    def on_req(req):
        u = req.url
        if ("index.php" in u and "format=txt" in u
                and "s=" in u and "t=" in u and not is_blocked_url(u)):
            cap["url"] = u

    page.on("request", on_req)   # 路1：XHR/fetch

    btn = page.get_by_text(re.compile(r"TXT接口"), exact=False).first
    if btn.count() == 0:
        btn = page.locator("a", has_text=re.compile(r"TXT")).first
    if btn.count() == 0:
        return None
    btn.click()
    page.wait_for_timeout(2500)

    if cap["url"]:
        return cap["url"]

    # 路2：剪贴板（站点主要走这条）
    try:
        clip = page.evaluate("() => navigator.clipboard.readText()")
        if clip and "format=txt" in clip and "s=" in clip and not is_blocked_url(clip.strip()):
            return clip.strip()
    except Exception:
        pass

    # 路3：新开 tab
    for pg in ctx.pages:
        if "format=txt" in pg.url and "s=" in pg.url and not is_blocked_url(pg.url):
            return pg.url

    # 路4：a[href*=format=txt]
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
        lowall = (name + " " + url).lower()
        if any(w in lowall for w in ("migu", "咪咕", "电信", "移动")):
            continue
        up = name.upper()
        is_uhd = ("超高清" in name) or ("4K" in up) or ("UHD" in up)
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
        out += [f"{n},{u}" for n, u in bk[g]]
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def main():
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
            best, any_ok = scan_rows(page)
            if best:
                tgt, ip = best
                print(f"page {pn}: hit 联通非咪咕 {SEARCH_KW}")
                break
            if any_ok and fb is None:
                fb = any_ok
            print(f"page {pn}: no 联通非咪咕, next")
            if not next_page(page):
                break
        if tgt is None and fb:
            tgt, ip = fb
            print("warn: 用联通兜底行")
        if tgt is None:
            raise SystemExit(f"翻{MAX_PAGES}页无存活/新上线 联通 {SEARCH_KW}")

        print("picked ip:", ip)
        page.locator("tr").nth(tgt).locator("td").first.click()
        page.wait_for_timeout(4000)
        page.get_by_text("查看频道列表", exact=False).first.click()
        page.wait_for_timeout(3500)

        txt_url = grab_txt_url(page, ctx)
        browser.close()

    if not txt_url:
        raise SystemExit("四路兜底都没拿到 TXT接口 URL")
    print("today api:", txt_url[:110])

    r = requests.get(txt_url, headers={"User-Agent": UA, "Referer": BASE + "/"}, timeout=30)
    r.encoding = r.apparent_encoding or "utf-8"
    if len(r.text.strip()) < 20:
        raise SystemExit("TXT 正文为空")
    g = regroup(r.text)
    if not g.strip():
        raise SystemExit("分组后为空")
    OUT.write_text(g, encoding="utf-8")
    print("saved", OUT, now_stamp())


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        if not OUT.exists() or OUT.stat().st_size == 0:
            OUT.write_text("#EXTM3U\n# auto fallback\n", encoding="utf-8")
