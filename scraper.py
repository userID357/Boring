import os
import re
import sys
import time
import random
import pathlib
import traceback
import requests
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qs, urlparse, urlencode, urlunparse
from playwright.sync_api import sync_playwright

print("SCRAPER START", flush=True)

BASE = "https://iptv.cqshushu.com"
LIVE = pathlib.Path("live")
OUT = LIVE / "latest.txt"
HIT_CITIES_FILE = LIVE / "hit_cities.txt"
LIVE.mkdir(parents=True, exist_ok=True)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")

OK_WORDS = ("存活", "新上线")
BLOCK_ROW = ("咪咕", "电信", "移动", "暂时失效")
WANT_ROW = "联通"
BLOCK_T = {"migu"}
MAX_PAGES_PER_CITY = 2
GAP_A, GAP_B = 6.0, 12.0
TARGET_HIT_COUNT = 10
RUN_BUDGET_SEC = 2100
_START = time.time()

IHOT_WORDS = ("ihot", "爱科幻", "爱江湖", "爱院线", "爱喜剧", "爱浪漫", "爱怀旧",
              "爱谍战", "爱悬疑", "爱经典", "爱都市", "爱娱乐", "爱青春", "爱家庭",
              "爱动漫", "爱玩具", "爱电竞", "爱赛车", "爱体育", "爱世界", "爱旅行",
              "爱解密", "爱军武", "爱幼教", "爱猎奇", "爱历史", "爱科学", "爱时尚",
              "爱探索", "爱美食", "爱奇谈")
BESTV_WORDS = ("bestv", "百视通")
NEWTV_WORDS = ("newtv",)

CITY_PROV = {
    "北京": "", "上海": "", "天津": "", "重庆": "",
    "石家庄": "河北", "唐山": "河北", "秦皇岛": "河北", "邯郸": "河北", "保定": "河北", "廊坊": "河北",
    "太原": "山西", "大同": "山西", "临汾": "山西", "运城": "山西",
    "呼和浩特": "内蒙古", "包头": "内蒙古", "鄂尔多斯": "内蒙古", "赤峰": "内蒙古",
    "沈阳": "辽宁", "大连": "辽宁", "鞍山": "辽宁", "锦州": "辽宁",
    "长春": "吉林", "吉林": "吉林", "四平": "吉林",
    "哈尔滨": "黑龙江", "齐齐哈尔": "黑龙江", "大庆": "黑龙江", "牡丹江": "黑龙江",
    "南京": "江苏", "苏州": "江苏", "无锡": "江苏", "徐州": "江苏", "常州": "江苏", "南通": "江苏",
    "杭州": "浙江", "宁波": "浙江", "温州": "浙江", "嘉兴": "浙江", "金华": "浙江",
    "合肥": "安徽", "芜湖": "安徽", "蚌埠": "安徽", "阜阳": "安徽",
    "福州": "福建", "厦门": "福建", "泉州": "福建", "漳州": "福建",
    "南昌": "江西", "赣州": "江西", "九江": "江西", "上饶": "江西",
    "济南": "山东", "青岛": "山东", "烟台": "山东", "潍坊": "山东", "临沂": "山东",
    "郑州": "河南", "洛阳": "河南", "开封": "河南", "新乡": "河南", "南阳": "河南", "周口": "河南", "商丘": "河南",
    "武汉": "湖北", "宜昌": "湖北", "襄阳": "湖北", "荆州": "湖北",
    "长沙": "湖南", "株洲": "湖南", "湘潭": "湖南", "衡阳": "湖南", "常德": "湖南",
    "广州": "广东", "深圳": "广东", "珠海": "广东", "佛山": "广东", "东莞": "广东", "中山": "广东", "惠州": "广东",
    "南宁": "广西", "柳州": "广西", "桂林": "广西", "北海": "广西",
    "海口": "海南", "三亚": "海南", "儋州": "海南",
    "成都": "四川", "绵阳": "四川", "德阳": "四川", "南充": "四川", "宜宾": "四川",
    "贵阳": "贵州", "遵义": "贵州", "六盘水": "贵州",
    "昆明": "云南", "曲靖": "云南", "大理": "云南", "丽江": "云南",
    "拉萨": "西藏", "日喀则": "西藏", "林芝": "西藏",
    "西安": "陕西", "宝鸡": "陕西", "咸阳": "陕西", "渭南": "陕西",
    "兰州": "甘肃", "天水": "甘肃", "白银": "甘肃",
    "西宁": "青海", "海东": "青海", "格尔木": "青海",
    "银川": "宁夏", "吴忠": "宁夏", "石嘴山": "宁夏",
    "乌鲁木齐": "新疆", "克拉玛依": "新疆", "喀什": "新疆", "伊犁": "新疆",
    "香港": "", "澳门": "", "台北": "", "高雄": "", "台中": ""
}
CITIES = list(CITY_PROV.keys())

PRIORITY_HITS = []
HIT_CITIES = []


def log(*a):
    print(*a, flush=True)


def now_stamp():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def budget_left():
    return RUN_BUDGET_SEC - (time.time() - _START)


def check_budget():
    if budget_left() <= 0:
        raise SystemExit("全局预算耗尽，用已合并数据收工")


def human_gap():
    time.sleep(random.uniform(GAP_A, GAP_B))


def city_query(city):
    prov = CITY_PROV.get(city, "")
    return f"{prov}{city}联通" if prov else f"{city}联通"


def read_last_hit_cities():
    if HIT_CITIES_FILE.exists():
        return [c for c in HIT_CITIES_FILE.read_text(encoding="utf-8").split(",") if c]
    return []


def write_hit_cities(cities):
    HIT_CITIES_FILE.write_text(",".join(cities), encoding="utf-8")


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
            try:
                b.click(timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(1200)
            if hit_ratelimit(page):
                log(f"[{tag}] 限流，跳城")
                return False
            if page.locator("tr").count() != before:
                return True
    nxt = build_page_url(page.url, pn + 1)
    try:
        page.goto(nxt, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(1000)
        if hit_ratelimit(page):
            log(f"[{tag}] 限流，跳城")
            return False
        return "page=" in nxt
    except Exception as e:
        log(f"[{tag}] next_page fail: {e}")
        return False


def ensure_home(page, ctx):
    for txt in ["返回列表", "返回", "回列表", "返回首页"]:
        b = page.get_by_text(txt, exact=False).first
        if b.count() and b.is_visible():
            try:
                b.click(timeout=8000)
                page.wait_for_selector("input", state="visible", timeout=10000)
                return page
            except Exception:
                pass
    for attempt in range(3):
        try:
            page.goto(BASE + "/", wait_until="domcontentloaded", timeout=20000)
            page.wait_for_selector("input", state="visible", timeout=10000)
            return page
        except Exception as e:
            log(f"ensure_home goto 第{attempt+1}次失败: {e}")
            time.sleep(6)
    try:
        page.close()
    except Exception:
        pass
    np = ctx.new_page()
    for attempt in range(3):
        try:
            np.goto(BASE + "/", wait_until="domcontentloaded", timeout=20000)
            np.wait_for_selector("input", state="visible", timeout=10000)
            return np
        except Exception as e:
            log(f"新 page goto 第{attempt+1}次失败: {e}")
            time.sleep(6)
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
    try:
        btn.click(timeout=8000)
    except Exception:
        return None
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


def is_priority_channel(name):
    """只收 CCTV-4K / CCTV4K / CCTV 超高清 / CCTV UHD；裸 CCTV4 不算"""
    n = name.upper().replace(" ", "").replace("-", "").replace("_", "")
    if "CCTV" not in n:
        return False
    if "4K" in n or "UHD" in n or "超高清" in name:
        return True
    return False


def collect_priority(text):
    global PRIORITY_HITS
    if len(PRIORITY_HITS) >= TARGET_HIT_COUNT:
        return
    for line in text.splitlines():
        line = line.strip()
        if "://" not in line:
            continue
        p = line.split(",", 1)
        if len(p) < 2:
            continue
        name, url = p[0].strip(), p[1].strip()
        low = (name + " " + url).lower()
        if any(w in low for w in ("migu", "咪咕", "电信", "移动")):
            continue
        if is_priority_channel(name) and url not in [u for _, u in PRIORITY_HITS]:
            PRIORITY_HITS.append((name, url))
            if len(PRIORITY_HITS) >= TARGET_HIT_COUNT:
                break


def name_quality_ok(name):
    """丢 央视网 / 独立HD / 独立SD；无标记台名保留"""
    up = name.upper()
    if "央视网" in name:
        return False
    if re.search(r"(?<![A-Z0-9])HD(?![A-Z0-9])", up):
        return False
    if re.search(r"(?<![A-Z0-9])SD(?![A-Z0-9])", up):
        return False
    return True


def has_cctv4k(text):
    for line in text.splitlines():
        name = line.split(",")[0]
        if is_priority_channel(name):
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
        if not name_quality_ok(name):
            continue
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
        elif ("超高清" in name) or ("4K" in up) or ("UHD" in up):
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

    for name, url in reversed(PRIORITY_HITS):
        up = name.upper()
        g = "超高清" if (("超高清" in name) or ("4K" in up) or ("UHD" in up)) else "央视"
        if (name, url) not in bk[g]:
            bk[g].insert(0, (name, url))

    out = []
    for g in keys:
        if not bk.get(g):
            continue
        out.append(f"{g},#genre#")
        for n, u in bk[g]:
            out.append(f"{n},{u}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def scrape_one_city(page, ctx, city):
    kw = city_query(city)
    log(f"\n===== 城市 {city} 搜索词={kw} =====")
    try:
        page.wait_for_selector("input", state="visible", timeout=10000)
        inp = page.locator("input").first
        inp.fill("", timeout=10000)
        inp.fill(kw, timeout=10000)
        inp.press("Enter")
        page.wait_for_function(
            "() => document.querySelectorAll('tr').length>1 && !document.body.innerText.includes('加载中')",
            timeout=15000)
        page.wait_for_timeout(800)
    except Exception as e:
        log(f"[{city}] 搜索失败: {e}")
        return []
    if hit_ratelimit(page):
        log(f"[{city}] 限流页，跳城")
        return []

    tgt = None
    ip = None
    fb = None
    for pn in range(1, MAX_PAGES_PER_CITY + 1):
        best, any_ok = scan_rows(page, pn, city)
        if best:
            tgt, ip = best
            break
        if any_ok and fb is None:
            fb = any_ok
        if pn == MAX_PAGES_PER_CITY:
            break
        if not next_page(page, pn, city):
            break
    if tgt is None and fb:
        tgt, ip = fb
    if tgt is None:
        log(f"[{city}] 无存活联通节点")
        return []
    log(f"[{city}] picked ip={ip}")

    try:
        page.locator("tr").nth(tgt).locator("td").first.click(timeout=8000)
        page.wait_for_timeout(3000)
        page.get_by_text("查看频道列表", exact=False).first.click(timeout=8000)
        page.wait_for_timeout(2500)
    except Exception as e:
        log(f"[{city}] 进详情失败: {e}")
        return []
    if hit_ratelimit(page):
        log(f"[{city}] 详情页限流，跳城")
        return []

    txt_url = grab_txt_url(page, ctx)
    if not txt_url:
        log(f"[{city}] 没拿到 TXT接口")
        return []
    try:
        r = requests.get(txt_url, headers={"User-Agent": UA, "Referer": BASE + "/"}, timeout=20)
        if r.encoding is None or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding or "utf-8"
        body = r.text.strip()
        if len(body) < 20:
            return []
        before = len(PRIORITY_HITS)
        collect_priority(body)
        log(f"[{city}] 拉到 {len(body)} 字节, prio={len(PRIORITY_HITS)} (+{len(PRIORITY_HITS)-before})")
        return [body]
    except Exception as e:
        log(f"[{city}] 请求失败: {e}")
        return []


def main():
    global PRIORITY_HITS, HIT_CITIES
    PRIORITY_HITS = []
    HIT_CITIES = []
    log("MAIN ENTER")
    merged = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(
            user_agent=UA,
            permissions=["clipboard-read", "clipboard-write"],
        )
        page = ctx.new_page()
        page = ensure_home(page, ctx)
        if page is None:
            raise SystemExit("首页打不开")

        total = len(CITIES)
        for idx, city in enumerate(CITIES, 1):
            check_budget()
            if len(PRIORITY_HITS) >= TARGET_HIT_COUNT:
                log(f"凑够 {TARGET_HIT_COUNT} 条，提前收工于 {city}")
                break
            log(f"[{idx}/{total}] 城市={city} 剩余={budget_left():.0f}s prio={len(PRIORITY_HITS)}")
            page = ensure_home(page, ctx)
            if page is None:
                log("首页恢复失败，提前收工")
                break
            before = len(PRIORITY_HITS)
            bodies = scrape_one_city(page, ctx, city)
            if len(PRIORITY_HITS) > before:
                HIT_CITIES.append(city)
            merged.extend(bodies)
            if idx < total:
                human_gap()
                page = ensure_home(page, ctx)
                if page is None:
                    log("返回首页失败，收工")
                    break
        browser.close()

    if not merged:
        raise SystemExit("所有城市都没拉到 TXT，保留旧 latest.txt")

    all_text = "\n".join(merged)
    if not has_cctv4k(all_text) and not PRIORITY_HITS:
        raise SystemExit("合并全文无 CCTV4K/超高清，保留旧 latest.txt")

    g = regroup(all_text)
    if not g.strip():
        raise SystemExit("分组后为空，保留旧 latest.txt")

    last_cities = read_last_hit_cities()
    if len(PRIORITY_HITS) >= TARGET_HIT_COUNT and HIT_CITIES == last_cities:
        log(f"SKIP: 命中城市集合与上次相同 {HIT_CITIES}，不覆盖 latest.txt")
        return

    if OUT.exists():
        old = OUT.read_text(encoding="utf-8")
        if old.strip() == g.strip():
            log("no change (内容未变)，跳过写")
            if len(PRIORITY_HITS) >= TARGET_HIT_COUNT:
                write_hit_cities(HIT_CITIES)
            return

    OUT.write_text(g, encoding="utf-8")
    if len(PRIORITY_HITS) >= TARGET_HIT_COUNT:
        write_hit_cities(HIT_CITIES)
    log("WROTE", OUT.resolve(), OUT.stat().st_size, "bytes", flush=True)
    log("cities_hit=", len(merged), "priority=", len(PRIORITY_HITS),
        "hit_cities=", HIT_CITIES, now_stamp(), flush=True)


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        log("SYSTEMEXIT:", e)
        raise
    except Exception:
        traceback.print_exc()
        raise
    finally:
        os._exit(0)
