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
LIVE.mkdir(exist_ok=True)

PROVINCES = [
    "北京", "天津", "上海", "重庆",
    "河北", "山西", "辽宁", "吉林", "黑龙江", "江苏", "浙江", "安徽",
    "福建", "江西", "山东", "河南", "湖北", "湖南", "广东", "海南",
    "四川", "贵州", "云南", "陕西", "甘肃", "青海", "台湾",
    "内蒙古", "广西", "西藏", "宁夏", "新疆",
    "香港", "澳门",
]
OK_WORDS = ("存活", "新上线")
BLOCK_ROW = ("咪咕", "电信", "移动", "暂时失效")
WANT_ROW = "联通"
BLOCK_T = {"migu"}
MAX_PAGES_PER_PROV = 2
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


def human_gap(a=GAP_A, b=GAP_B):
    time.sleep(random.uniform(a, b))   # 抖动间隔，固定 sleep 也是机器指纹 <ai-citation index="4"></ai-citation>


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


def scan_rows(page, pn=1, tag=""):
    rows = page.locator("tr")
    n = rows.count()
    if n == 0:
        print(f"[{tag}] page {pn}: 0 rows")
        return None, None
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


def next_page(page, pn, tag=""):
    for sel in ["a.pagination-btn:has-text('下一页')",
                "a:has-text('下一页')", "button:has-text('下一页')",
                "a.pagination-btn:has-text('›')", "a[rel='next']"]:
        b = page.locator(sel).first
        if b.count() and b.is_visible():
            before = page.locator("tr").count()
            b.click()
            human_gap()
            if hit_ratelimit(page):
                print(f"[{tag}] 限流退避15s")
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
            print(f"[{tag}] 限流退避15s")
            time.sleep(15)
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
        return "page=" in nxt
    except Exception as e:
        print(f"[{tag}] next_page fail: {e}")
        return False


def ensure_home(page, ctx):
    """保证回到有 input 的首页；按钮→goto→关页重开，三次失败返回 None <ai-citation index="6"></ai-citation>"""
    for txt in ["返回列表", "返回", "回列表", "返回首页"]:
        b = page.get_by_text(txt, exact=False).first
        if b.count() and b.is_visible():
            try:
                b.click()
                page.wait_for_selector("input", state="visible", timeout=20000)
                return page
            except Exception:
                pass
    for attempt in range(3):
        try:
            page.goto(BASE + "/", wait_until="domcontentloaded", timeout=45000)
            page.wait_for_selector("input", state="visible", timeout=20000)
            return page
        except Exception as e:
            print(f"ensure_home goto 第{attempt+1}次失败: {e}")
            time.sleep(8)
    try:
        page.close()
    except Exception:
        pass
    np = ctx.new_page()
    for attempt in range(3):
        try:
            np.goto(BASE + "/", wait_until="domcontentloaded", timeout=45000)
            np.wait_for_selector("input", state="visible", timeout=20000)
            return np
        except Exception as e:
            print(f"新 page goto 第{attempt+1}次失败: {e}")
            time.sleep(8)
    return None


def grab_txt_url(page, ctx):
    cap = {"url": None}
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
    for line in text.splitlines():
        n = line.split(",")[0].upper().replace(" ", "").replace("-", "").replace("_", "")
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
    seen = set()
    for line in raw.splitlines():
        line = line.strip()
        if not line or "#genre#" in line or "://" not in line:
            continue
        p = line.split(",", 1)
        if len(p) < 2:
            continue
        name, url = p[0].strip(), p[1].strip()
        if url in seen:
            continue
        seen.add(url)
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
            continue
        out.append(f"{g},#genre#")
        for n, u in bk[g]:
            out.append(f"{n},{u}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def scrape_one_province(page, ctx, prov):
    kw = f"{prov}联通"
    print(f"\n===== 省份 {prov} 搜索词={kw} =====")
    try:
        page.wait_for_selector("input", state="visible", timeout=20000)
        inp = page.locator("input").first
        inp.fill("", timeout=20000)
        inp.fill(kw, timeout=20000)
        inp.press("Enter")
        page.wait_for_function(
            "() => document.querySelectorAll('tr').length>1 && !document.body.innerText.includes('加载中')",
            timeout=30000)
        page.wait_for_timeout(1000)
    except Exception as e:
        print(f"[{prov}] 搜索失败: {e}")
        return ""

    tgt = None
    ip = None
    fb = None
    for pn in range(1, MAX_PAGES_PER_PROV + 1):
        best, any_ok = scan_rows(page, pn, prov)
        if best:
            tgt, ip = best
            print(f"[{prov}] page{pn} hit 联通非咪咕")
            break
        if any_ok and fb is None:
            fb = any_ok
        print(f"[{prov}] page{pn} 无合适，next")
        if pn == MAX_PAGES_PER_PROV:
            break
        if not next_page(page, pn, prov):
            break
    if tgt is None and fb:
        tgt, ip = fb
        print(f"[{prov}] 用联通兜底行")
    if tgt is None:
        print(f"[{prov}] 无存活联通节点，跳过")
        return ""

    print(f"[{prov}] picked ip={ip}")
    try:
        page.locator("tr").nth(tgt).locator("td").first.click()
        page.wait_for_timeout(3500)
        page.get_by_text("查看频道列表", exact=False).first.click()
        page.wait_for_timeout(3000)
    except Exception as e:
        print(f"[{prov}] 进详情失败: {e}")
        return ""

    txt_url = grab_txt_url(page, ctx)
    if not txt_url:
        print(f"[{prov}] 没拿到 TXT接口")
        return ""
    try:
        r = requests.get(txt_url, headers={"User-Agent": UA, "Referer": BASE + "/"}, timeout=30)
        if r.encoding is None or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding or "utf-8"
        body = r.text.strip()
        print(f"[{prov}] 拉到 {len(body)} 字节")
        return body if len(body) >= 20 else ""
    except Exception as e:
        print(f"[{prov}] 请求 TXT 失败: {e}")
        return ""


def main():
    merged_lines = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(
            user_agent=UA,
            permissions=["clipboard-read", "clipboard-write"],
        )
        page = ctx.new_page()
        page = ensure_home(page, ctx)
        if page is None:
            raise SystemExit("首次首页都打不开，放弃")

        for idx, prov in enumerate(PROVINCES):
            page = ensure_home(page, ctx)
            if page is None:
                print("无法恢复首页，提前收工，用已拿到省份合并")
                break

            body = scrape_one_province(page, ctx, prov)
            if body:
                merged_lines.append(body)

            if idx < len(PROVINCES) - 1:
                human_gap()
                page = ensure_home(page, ctx)
                if page is None:
                    print("返回首页彻底失败，提前收工")
                    break
        browser.close()

    if not merged_lines:
        raise SystemExit("所有省份都没拉到任何 TXT，保留旧 latest.txt")

    all_text = "\n".join(merged_lines)
    if not has_cctv4k(all_text):
        raise SystemExit("合并全文无 CCTV4K/CCTV超高清，按规则不采用，保留旧 latest.txt")

    g = regroup(all_text)
    if not g.strip():
        raise SystemExit("分组后为空，保留旧 latest.txt")
    OUT.write_text(g, encoding="utf-8")
    print("saved", OUT, "provinces_hit=", len(merged_lines), now_stamp())


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        print("SYSTEMEXIT:", e)
        raise
    except Exception:
        traceback.print_exc()
        raise
