import re, pathlib, requests
from playwright.sync_api import sync_playwright

BASE = "https://iptv.cqshushu.com"
OUT = pathlib.Path("live/latest.txt")
OUT.parent.mkdir(exist_ok=True)

OK_STATUS = ("存活", "新上线")

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(timeout=60000)
    page.goto(BASE, wait_until="networkidle")

    # 1. 搜索超高清
    # 实际选择器以页面为准，常见是 input[placeholder*="搜索"] 或 #kw
    search = page.locator("input").first
    search.fill("超高清")
    search.press("Enter")
    page.wait_for_timeout(3000)

    # 2. 找首个状态含 存活/新上线 的行，点进去
    rows = page.locator("table tbody tr")
    target = None
    for i in range(rows.count()):
        row = rows.nth(i)
        txt = row.inner_text()
        if any(s in txt for s in OK_STATUS):
            target = row
            break
    if not target:
        raise SystemExit("今日无存活/新上线超高清IP")

    ip_cell = target.locator("td").first
    ip = ip_cell.inner_text().strip()
    print("picked ip:", ip)
    ip_cell.click()
    page.wait_for_timeout(4000)

    # 3. 详情页找「查看频道列表」按钮
    btn = page.get_by_text("查看频道列表", exact=False).first
    btn.click()
    page.wait_for_timeout(3000)

    # 4. 频道列表页找 TXT 下载链接（可能是 a[download] 或 onclick 里带 txt）
    # 优先抓真实 href
    a = page.locator("a", has_text=re.compile("TXT下载|TXT")).first
    href = a.get_attribute("href")
    if href and href.startswith("/"):
        href = BASE + href
    if href and href.startswith("http"):
        r = requests.get(href, timeout=30)
        r.encoding = "utf-8"
        OUT.write_text(r.text, encoding="utf-8")
    else:
        # 兜底：直接把当前页可见的 txt 接口文本存下来
        OUT.write_text(page.inner_text("body"), encoding="utf-8")

    browser.close()

print("saved", OUT, OUT.stat().st_size)
