import re
import pathlib
import traceback
import requests
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright

BASE = "https://iptv.cqshushu.com"
OUT = pathlib.Path("live/latest.txt")
OUT.parent.mkdir(exist_ok=True)

SEARCH_KW = "8K"
OK_WORDS = ("存活", "新上线")
BLOCK_T = {"migu"}
BLOCK_WORD = ("migu", "咪咕")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def now_stamp():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def is_blocked_url(u: str) -> bool:
    try:
        q = parse_qs(urlparse(u).query)
        t = (q.get("t") or [""])[0].lower()
        return t in BLOCK_T
    except Exception:
        return False


def is_blocked_line(name: str, url: str) -> bool:
    low = (name + " " + url).lower()
    return any(w in low for w in BLOCK_WORD)


def regroup_txt(raw: str) -> str:
    other = now_stamp()
    buckets = {"超高清": [], "央视": [], "卫视": [], "河南": [], other: []}
    for line in raw.splitlines():
        line = line.strip()
        if not line or "#genre#" in line or "://" not in line:
            continue
        parts = line.split(",", 1)
        if len(parts) < 2:
            continue
        name, url = parts[0].strip(), parts[1].strip()
        if is_blocked_line(name, url):
            continue
        up = name.upper()
        is_uhd = ("超高清" in name) or ("4K" in up) or ("UHD" in up)
        if is_uhd:
            g = "超高清"
        elif ("CCTV" in up) or ("央视" in name):
            g = "央视"
        elif "卫视" in name:
            g = "卫视"
        elif "河南" in name:
            g = "河南"
        else:
            g = other
        buckets[g].append((name, url))
    out = []
    for g in ["超高清", "央视", "卫视", "河南", other]:
        items = buckets.get(g, [])
        if not items:
            continue
        out.append(f"{g},#genre#")
        for n, u in items:
            out.append(f"{n},{u}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def grab_txt_url(page):
    cap = {"url": None}

    def on_req(req):
        u = req.url
        if ("index.php" in u and "format=txt" in u
                and "s=" in u and "t=" in u and not is_blocked_url(u)):
            cap["url"] = u

    page.on("request", on_req)

    btn = page.get_by_text(re.compile(r"TXT接口"), exact=False).first
    if btn.count() == 0:
        btn = page.locator("a", has_text=re.compile(r"TXT")).first
    if btn.count() == 0:
        return None
    btn.click()
    page.wait_for_timeout(3500)

    if cap["url"]:
        return cap["url"]

    try:
        clip = page.evaluate("() => navigator.clipboard.readText()")
        if "format=txt" in clip and "s=" in clip and not is_blocked_url(clip):
            return clip.strip()
    except Exception:
        pass

    a = page.locator("a[href*='format=txt']").first
    if a.count():
        h = a.get_attribute("href") or ""
        h = h if h.startswith("http") else BASE + "/" + h.lstrip("/")
        if not is_blocked_url(h):
            return h
    return None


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
            "() => document.querySelectorAll('tr').length > 1 && "
            "!document.body.innerText.includes('加载中')",
            timeout=30000,
        )
        page.wait_for_timeout(1500)

        rows = page.locator("tr")
        target = None
        fallback = None
        picked_ip = None
        for i in range(rows.count()):
            raw = rows.nth(i).inner_text()
            flat = raw.replace(" ", "").replace("\n", "")
            if not any(w in flat for w in OK_WORDS):
                continue
            if "IP" in flat and "状态" in flat and "。" not in flat:
                continue
            m = re.search(r"(\d{1,3}\.){3}\d{1,3}", flat)
            if not m:
                continue
            if fallback is None:
                fallback = (rows.nth(i), m.group(0))
            low = flat.lower()
            if "咪咕" not in flat and "migu" not in low:
                target = rows.nth(i)
                picked_ip = m.group(0)
                break
        if target is None and fallback is not None:
            target, picked_ip = fallback
            print("warn: 只找到咪咕行，先用它兜底")
        if target is None:
            raise SystemExit(f"今日无存活/新上线 {SEARCH_KW} IP")

        print("picked ip:", picked_ip)
        target.locator("td").first.click()
        page.wait_for_timeout(4000)
        page.get_by_text("查看频道列表", exact=False).first.click()
        page.wait_for_timeout(3500)

        txt_url = grab_txt_url(page)
        browser.close()

    if not txt_url:
        raise SystemExit("没拦到非咪咕 TXT接口 URL")
    print("today api:", txt_url[:110])

    r = requests.get(
        txt_url,
        headers={"User-Agent": UA, "Referer": BASE + "/"},
        timeout=30,
    )
    r.encoding = r.apparent_encoding or "utf-8"
    if len(r.text.strip()) < 20:
        raise SystemExit("TXT 正文为空")

    grouped = regroup_txt(r.text)
    if not grouped.strip():
        raise SystemExit("分组后为空（全被咪咕过滤？）")
    OUT.write_text(grouped, encoding="utf-8")
    print("saved", OUT, "stamp=", now_stamp())


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        if not OUT.exists() or OUT.stat().st_size == 0:
            OUT.write_text("#EXTM3U\n# auto fallback\n", encoding="utf-8")
