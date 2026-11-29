import re
import pathlib
import traceback
import requests
from datetime import datetime, timezone, timedelta
from playwright.sync_api import sync_playwright

BASE = "https://iptv.cqshushu.com"
OUT = pathlib.Path("live/latest.txt")
OUT.parent.mkdir(exist_ok=True)
OK_STATUS = ("存活", "新上线")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def now_stamp():
    tz = timezone(timedelta(hours=8))
    return datetime.now(tz).strftime("%Y-%m-%d %H:%M")


def regroup_txt(raw: str) -> str:
    other_group = now_stamp()
    buckets = {
        "超高清": [],
        "央视": [],
        "卫视": [],
        "河南": [],
        other_group: [],
    }

    for line in raw.splitlines():
        line = line.strip()
        if not line or "#genre#" in line:
            continue
        if "://" not in line:
            continue
        parts = line.split(",", 1)
        if len(parts) < 2:
            continue
        name, url = parts[0].strip(), parts[1].strip()
        low = name.upper()

        # 真·超高清：只认 超高清 / 4K / UHD；「超清」=1080P 不算
        is_uhd = ("超高清" in name) or ("4K" in low) or ("UHD" in low)

        if is_uhd:
            g = "超高清"
        elif ("CCTV" in low) or ("央视" in name):
            g = "央视"
        elif "卫视" in name:
            g = "卫视"
        elif "河南" in name:
            g = "河南"
        else:
            g = other_group
        buckets[g].append((name, url))

    order = ["超高清", "央视", "卫视", "河南", other_group]
    out = []
    for g in order:
        items = buckets.get(g, [])
        if not items:
            continue
        out.append(f"{g},#genre#")
        for n, u in items:
            out.append(f"{n},{u}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def grab_today_txt_url(page):
    captured = {"url": None}

    def on_req(req):
        u = req.url
        if ("index.php" in u
                and "format=txt" in u
                and "s=" in u
                and "t=" in u):
            captured["url"] = u

    page.on("request", on_req)

    btn = page.get_by_text(re.compile(r"TXT接口"), exact=False).first
    if btn.count() == 0:
        btn = page.locator("a", has_text=re.compile(r"TXT")).first
    if btn.count() == 0:
        return None
    btn.click()
    page.wait_for_timeout(3500)

    if captured["url"]:
        return captured["url"]

    try:
        clip = page.evaluate("() => navigator.clipboard.readText()")
        if "format=txt" in clip and "s=" in clip:
            return clip.strip()
    except Exception:
        pass

    a = page.locator("a[href*='format=txt']").first
    if a.count():
        h = a.get_attribute("href") or ""
        if h.startswith("http"):
            return h
        return BASE + "/" + h.lstrip("/")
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
        inp.fill("超高清", timeout=60000)
        inp.press("Enter")
        page.wait_for_timeout(3000)

        rows = page.locator("tr")
        target = None
        for i in range(rows.count()):
            txt = rows.nth(i).inner_text()
            if any(k in txt for k in OK_STATUS):
                target = rows.nth(i)
                break
        if target is None:
            raise SystemExit("今日无存活/新上线超高清IP")

        ip_m = re.search(r"(\d{1,3}\.){3}\d{1,3}", target.inner_text())
        print("picked ip:", ip_m.group(0) if ip_m else "unknown")

        target.locator("td").first.click()
        page.wait_for_timeout(4000)
        page.get_by_text("查看频道列表", exact=False).first.click()
        page.wait_for_timeout(3500)

        txt_url = grab_today_txt_url(page)
        browser.close()

    if not txt_url:
        raise SystemExit("没拦到当天 TXT接口 URL（s= token）")
    print("today api:", txt_url[:110])

    r = requests.get(
        txt_url,
        headers={"User-Agent": UA, "Referer": BASE + "/"},
        timeout=30,
    )
    r.encoding = r.apparent_encoding or "utf-8"
    if len(r.text.strip()) < 20:
        raise SystemExit("TXT 正文为空，疑似 s 已失效")

    grouped = regroup_txt(r.text)
    OUT.write_text(grouped, encoding="utf-8")
    print("saved", OUT, "groups=超高清/央视/卫视/河南/", now_stamp())


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        if not OUT.exists() or OUT.stat().st_size == 0:
            OUT.write_text("#EXTM3U\n# auto fallback, see actions log\n", encoding="utf-8")
