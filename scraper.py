import re
import pathlib
import traceback
import requests
from playwright.sync_api import sync_playwright

BASE = "https://iptv.cqshushu.com"
OUT = pathlib.Path("live/latest.txt")
OUT.parent.mkdir(exist_ok=True)
OK_STATUS = ("存活", "新上线")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def grab_today_txt_url(page, ctx):
    """点频道列表页的 TXT接口，返回当天 index.php?s=...&t=...&format=txt"""
    captured = {"url": None}

    def on_req(req):
        u = req.url
        if ("index.php" in u
                and "format=txt" in u
                and "s=" in u
                and "t=" in u):
            captured["url"] = u

    page.on("request", on_req)

    # 点「TXT接口」（兼容 复制TXT接口 / a 标签）
    btn = page.get_by_text(re.compile(r"TXT接口"), exact=False).first
    if btn.count() == 0:
        btn = page.locator("a", has_text=re.compile(r"TXT")).first
    if btn.count() == 0:
        return None
    btn.click()
    page.wait_for_timeout(3500)

    if captured["url"]:
        return captured["url"]

    # 兜底1：剪贴板
    try:
        clip = page.evaluate("() => navigator.clipboard.readText()")
        if "format=txt" in clip and "s=" in clip:
            return clip.strip()
    except Exception:
        pass

    # 兜底2：a[href*=format=txt]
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
        page = ctx.new_page()          # 注意：不传 timeout
        page.goto(BASE + "/", timeout=60000, wait_until="domcontentloaded")

        # 搜超高清
        page.wait_for_selector("input", timeout=60000)
        inp = page.locator("input").first
        inp.fill("超高清", timeout=60000)
        inp.press("Enter")
        page.wait_for_timeout(3000)

        # 首个 存活/新上线 行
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
        ip = ip_m.group(0) if ip_m else "unknown"
        print("picked ip:", ip)

        target.locator("td").first.click()
        page.wait_for_timeout(4000)

        page.get_by_text("查看频道列表", exact=False).first.click()
        page.wait_for_timeout(3500)

        txt_url = grab_today_txt_url(page, ctx)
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
    body = r.text.strip()
    if len(body) < 20:
        raise SystemExit("TXT 正文为空，疑似 s 已失效")

    OUT.write_text(r.text, encoding="utf-8")
    print("saved", OUT, len(r.text))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        # 失败也保底：没文件就写占位，raw 链接不 404
        if not OUT.exists() or OUT.stat().st_size == 0:
            OUT.write_text("#EXTM3U\n# auto fallback, see actions log\n", encoding="utf-8")
