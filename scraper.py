import re
import sys
import traceback
import requests
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = "http://iptv.cqshushu.com"
SEARCH_KW = "4K"          # 搜 4K（资源多且稳定）
MAX_PAGES = 10            # 最多翻 10 页
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/120.0.0.0 Safari/537.36")

OUT = Path("live/latest.txt")
OK_WORDS = ("新上线", "存活")
BLOCK_WORDS = ("咪咕", "电信", "移动", "暂时失效")  # 严格排除非联通及失效

def is_blocked_url(href):
    if not href: return True
    low = href.lower()
    return "migu" in low or "telecom" in low or "mobile" in low

def now_stamp():
    from datetime import datetime
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M")

def regroup_txt(txt):
    """分组逻辑：超清/高清不进超高清组，仅保留联通可用源"""
    out = ["#EXTM3U"]
    cur_group = None
    for line in txt.splitlines():
        line = line.strip()
        if not line: continue
        if line.startswith("#EXTINF"):
            # 提取标题判断清晰度
            low = line.lower()
            if "超高清" in line or "4k" in low or "uhd" in low:
                cur_group = "超高清"
            elif "高清" in line or "hd" in low:
                cur_group = "高清"
            else:
                cur_group = "标清"
            # 排除非联通（二次保险）
            if "电信" in line or "移动" in line or "咪咕" in line:
                cur_group = None
                continue
            out.append(f"#EXTGRP:{cur_group}")
            out.append(line)
        elif line.startswith("http") or re.match(r"^\d+\.\d+\.\d+\.\d+", line):
            if cur_group is None: continue
            out.append(line)
        else:
            out.append(line)
    return "\n".join(out)

def scan_current_rows(page):
    """扫描当前页：返回 (非咪咕+联通+存活行idx, ip)，以及兜底(任意联通存活)"""
    rows = page.locator("tr")
    non_migu_unicom = None
    fallback_unicom = None
    for i in range(rows.count()):
        try:
            txt = rows.nth(i).inner_text().replace(" ", "").replace("\n", "")
        except:
            continue
        if "IP" in txt and "状态" in txt: continue  # 表头
        # 状态必须存活/新上线
        if not any(w in txt for w in OK_WORDS): continue
        # 严格排除
        if any(b in txt for b in BLOCK_WORDS): continue
        # 必须含联通
        if "联通" not in txt: continue
        m = re.search(r"(\d{1,3}\.){3}\d{1,3}", txt)
        if not m: continue
        ip = m.group(0)
        # 记录非咪咕联通（已排除）
        if non_migu_unicom is None:
            non_migu_unicom = (i, ip)
        # 兜底：任意联通存活（防止全被咪咕排除）
        if fallback_unicom is None:
            fallback_unicom = (i, ip)
    return non_migu_unicom, fallback_unicom

def goto_next_page(page):
    """翻页：尝试点击下一页/›/加载更多，或滚动到底"""
    try:
        btn = page.get_by_text("下一页", exact=False)
        if btn.count():
            btn.first.click()
            page.wait_for_timeout(2000)
            return True
        btn = page.get_by_text("›", exact=False)
        if btn.count():
            btn.first.click()
            page.wait_for_timeout(2000)
            return True
        # 滚动加载
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(2000)
        return True
    except:
        return False

def grab_txt_url(page):
    """拦截 TXT 接口 URL（排除咪咕/电信/移动）"""
    try:
        clip = page.evaluate("navigator.clipboard.readText()")
        if clip and "s=" in clip and not is_blocked_url(clip):
            return clip.strip()
    except: pass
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
        ctx = browser.new_context(user_agent=UA, permissions=["clipboard-read", "clipboard-write"])
        page = ctx.new_page()
        page.goto(BASE + "/", timeout=60000, wait_until="domcontentloaded")

        # 搜索 4K
        page.wait_for_selector("input", timeout=60000)
        inp = page.locator("input").first
        inp.fill("", timeout=60000)
        inp.fill(SEARCH_KW, timeout=60000)
        inp.press("Enter")
        page.wait_for_function(
            "() => document.querySelectorAll('tr').length > 1 && !document.body.innerText.includes('加载中')",
            timeout=30000
        )
        page.wait_for_timeout(1200)

        target_idx = None
        picked_ip = None
        fallback_pair = None

        for page_no in range(1, MAX_PAGES + 1):
            non_migu_unicom, any_unicom = scan_current_rows(page)
            if non_migu_unicom:
                target_idx, picked_ip = non_migu_unicom
                print(f"page {page_no}: hit 联通(非咪咕) 存活")
                break
            if any_unicom and fallback_pair is None:
                fallback_pair = any_unicom
            print(f"page {page_no}: 无合适联通源，翻页...")
            if not goto_next_page(page):
                break

        if target_idx is None and fallback_pair is not None:
            target_idx, picked_ip = fallback_pair
            print("warn: 全程只找到联通咪咕/兜底，先用它")
        if target_idx is None:
            raise SystemExit(f"翻完 {MAX_PAGES} 页仍无存活/新上线 联通 {SEARCH_KW} IP")

        print("picked ip:", picked_ip)
        page.locator("tr").nth(target_idx).locator("td").first.click()
        page.wait_for_timeout(4000)
        page.get_by_text("查看频道列表", exact=False).first.click()
        page.wait_for_timeout(3500)

        txt_url = grab_txt_url(page)
        browser.close()

    if not txt_url:
        raise SystemExit("没拦到联通 TXT接口 URL")
    print("today api:", txt_url[:110])

    r = requests.get(txt_url, headers={"User-Agent": UA, "Referer": BASE + "/"}, timeout=30)
    r.encoding = r.apparent_encoding or "utf-8"
    if len(r.text.strip()) < 20:
        raise SystemExit("TXT 正文为空")

    grouped = regroup_txt(r.text)
    if not grouped.strip():
        raise SystemExit("分组后为空（全被过滤？）")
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
