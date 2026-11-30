import sys
print("SCRAPER START", flush=True)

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

# 城市 -> 省前缀（直辖市空）
CITY_PROV = {
    "北京": "", "天津": "", "上海": "", "重庆": "",
    "石家庄": "河北", "唐山": "河北", "秦皇岛": "河北", "邯郸": "河北", "邢台": "河北", "保定": "河北", "张家口": "河北", "承德": "河北", "沧州": "河北", "廊坊": "河北", "衡水": "河北",
    "太原": "山西", "大同": "山西", "阳泉": "山西", "长治": "山西", "晋城": "山西", "朔州": "山西", "晋中": "山西", "运城": "山西", "忻州": "山西", "临汾": "山西", "吕梁": "山西",
    "呼和浩特": "内蒙古", "包头": "内蒙古", "鄂尔多斯": "内蒙古", "赤峰": "内蒙古", "通辽": "内蒙古", "呼伦贝尔": "内蒙古",
    "沈阳": "辽宁", "大连": "辽宁", "鞍山": "辽宁", "抚顺": "辽宁", "本溪": "辽宁", "丹东": "辽宁", "锦州": "辽宁", "营口": "辽宁",
    "长春": "吉林", "吉林": "吉林", "四平": "吉林", "通化": "吉林", "延边": "吉林",
    "哈尔滨": "黑龙江", "齐齐哈尔": "黑龙江", "大庆": "黑龙江", "牡丹江": "黑龙江", "佳木斯": "黑龙江",
    "南京": "江苏", "无锡": "江苏", "徐州": "江苏", "常州": "江苏", "苏州": "江苏", "南通": "江苏", "连云港": "江苏", "淮安": "江苏", "盐城": "江苏", "扬州": "江苏", "镇江": "江苏", "泰州": "江苏", "宿迁": "江苏",
    "杭州": "浙江", "宁波": "浙江", "温州": "浙江", "嘉兴": "浙江", "湖州": "浙江", "绍兴": "浙江", "金华": "浙江", "衢州": "浙江", "舟山": "浙江", "台州": "浙江", "丽水": "浙江",
    "合肥": "安徽", "芜湖": "安徽", "蚌埠": "安徽", "淮南": "安徽", "马鞍山": "安徽", "安庆": "安徽", "阜阳": "安徽", "六安": "安徽",
    "福州": "福建", "厦门": "福建", "莆田": "福建", "三明": "福建", "泉州": "福建", "漳州": "福建", "南平": "福建", "龙岩": "福建", "宁德": "福建",
    "南昌": "江西", "景德镇": "江西", "萍乡": "江西", "九江": "江西", "新余": "江西", "鹰潭": "江西", "赣州": "江西", "吉安": "江西", "宜春": "江西", "抚州": "江西", "上饶": "江西",
    "济南": "山东", "青岛": "山东", "淄博": "山东", "枣庄": "山东", "东营": "山东", "烟台": "山东", "潍坊": "山东", "济宁": "山东", "泰安": "山东", "威海": "山东", "日照": "山东", "临沂": "山东", "德州": "山东", "聊城": "山东", "滨州": "山东", "菏泽": "山东",
    "郑州": "河南", "开封": "河南", "洛阳": "河南", "平顶山": "河南", "安阳": "河南", "鹤壁": "河南", "新乡": "河南", "焦作": "河南", "濮阳": "河南", "许昌": "河南", "漯河": "河南", "三门峡": "河南", "南阳": "河南", "商丘": "河南", "信阳": "河南", "周口": "河南", "驻马店": "河南", "济源": "河南",
    "武汉": "湖北", "黄石": "湖北", "十堰": "湖北", "宜昌": "湖北", "襄阳": "湖北", "鄂州": "湖北", "荆门": "湖北", "孝感": "湖北", "荆州": "湖北", "黄冈": "湖北", "咸宁": "湖北", "随州": "湖北", "恩施": "湖北",
    "长沙": "湖南", "株洲": "湖南", "湘潭": "湖南", "衡阳": "湖南", "邵阳": "湖南", "岳阳": "湖南", "常德": "湖南", "张家界": "湖南", "益阳": "湖南", "郴州": "湖南", "永州": "湖南", "怀化": "湖南", "娄底": "湖南", "湘西": "湖南",
    "广州": "广东", "深圳": "广东", "珠海": "广东", "汕头": "广东", "佛山": "广东", "江门": "广东", "湛江": "广东", "茂名": "广东", "肇庆": "广东", "惠州": "广东", "梅州": "广东", "汕尾": "广东", "河源": "广东", "阳江": "广东", "清远": "广东", "东莞": "广东", "中山": "广东", "潮州": "广东", "揭阳": "广东", "云浮": "广东",
    "南宁": "广西", "柳州": "广西", "桂林": "广西", "梧州": "广西", "北海": "广西", "钦州": "广西", "贵港": "广西", "玉林": "广西", "百色": "广西", "贺州": "广西", "河池": "广西", "来宾": "广西", "崇左": "广西",
    "海口": "海南", "三亚": "海南", "儋州": "海南",
    "成都": "四川", "自贡": "四川", "攀枝花": "四川", "泸州": "四川", "德阳": "四川", "绵阳": "四川", "广元": "四川", "遂宁": "四川", "内江": "四川", "乐山": "四川", "南充": "四川", "眉山": "四川", "宜宾": "四川", "广安": "四川", "达州": "四川", "雅安": "四川", "巴中": "四川", "资阳": "四川",
    "贵阳": "贵州", "六盘水": "贵州", "遵义": "贵州", "安顺": "贵州", "毕节": "贵州", "铜仁": "贵州",
    "昆明": "云南", "曲靖": "云南", "玉溪": "云南", "保山": "云南", "昭通": "云南", "丽江": "云南", "普洱": "云南", "临沧": "云南", "楚雄": "云南", "红河": "云南", "文山": "云南", "大理": "云南",
    "拉萨": "西藏", "日喀则": "西藏", "林芝": "西藏",
    "西安": "陕西", "铜川": "陕西", "宝鸡": "陕西", "咸阳": "陕西", "渭南": "陕西", "延安": "陕西", "汉中": "陕西", "榆林": "陕西", "安康": "陕西", "商洛": "陕西",
    "兰州": "甘肃", "嘉峪关": "甘肃", "金昌": "甘肃", "白银": "甘肃", "天水": "甘肃", "武威": "甘肃", "张掖": "甘肃", "平凉": "甘肃", "酒泉": "甘肃", "庆阳": "甘肃", "定西": "甘肃", "陇南": "甘肃",
    "西宁": "青海", "海东": "青海", "海西": "青海",
    "银川": "宁夏", "石嘴山": "宁夏", "吴忠": "宁夏", "固原": "宁夏", "中卫": "宁夏",
    "乌鲁木齐": "新疆", "克拉玛依": "新疆", "吐鲁番": "新疆", "哈密": "新疆", "昌吉": "新疆", "伊犁": "新疆", "喀什": "新疆", "和田": "新疆",
    "香港": "", "澳门": "",
}
CITIES = list(CITY_PROV.keys())

OK_WORDS = ("存活", "新上线")
BLOCK_ROW = ("咪咕", "电信", "移动", "暂时失效")
WANT_ROW = "联通"
BLOCK_T = {"migu"}
MAX_PAGES_PER_CITY = 2
GAP_A, GAP_B = 6.0, 12.0
TARGET_HIT_COUNT = 10

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")

IHOT_WORDS = ("ihot", "爱科幻", "爱江湖", "爱院线", "爱喜剧", "爱浪漫", "爱怀旧",
              "爱谍战", "爱悬疑", "爱经典", "爱都市", "爱娱乐", "爱青春", "爱家庭",
              "爱动漫", "爱玩具", "爱电竞", "爱赛车", "爱体育", "爱世界", "爱旅行",
              "爱解密", "爱军武", "爱幼教", "爱猎奇", "爱历史", "爱科学", "爱时尚",
              "爱探索", "爱美食", "爱奇谈")
BESTV_WORDS = ("bestv", "百视通")
NEWTV_WORDS = ("newtv",)

PRIORITY_HITS = []


def log(*a):
    print(*a, flush=True)


def now_stamp():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def human_gap(a=GAP_A, b=GAP_B):
    time.sleep(random.uniform(a, b))


def city_query(city):
    prov = CITY_PROV.get(city, "")
    return f"{prov}{city}联通" if prov else f"{city}联通"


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
            b.click()
            human_gap()
            if hit_ratelimit(page):
                log(f"[{tag}] 限流退避15s")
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
            log(f"[{tag}] 限流退避15s")
            time.sleep(15)
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
        return "page=" in nxt
    except Exception as e:
        log(f"[{tag}] next_page fail: {e}")
        return False


def ensure_home(page, ctx):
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
            log(f"ensure_home goto 第{attempt+1}次失败: {e}")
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
            log(f"新 page goto 第{attempt+1}次失败: {e}")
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


def name_quality_ok(name):
    """丢央视网 / 独立HD / 独立SD；无标记台名保留（组播默认1080P）"""
    up = name.upper()
    if "央视网" in name:
        return False
    if re.search(r"(?<![A-Z0-9])HD(?![A-Z0-9])", up):
        return False
    if re.search(r"(?<![A-Z0-9])SD(?![A-Z0-9])", up):
        return False
    return True


def is_priority_channel(name):
    """只认 CCTV-4K / CCTV4K / CCTV 超高清 / CCTV UHD；CCTV4 裸名永不收"""
    n = name.upper().replace(" ", "").replace("-", "").replace("_", "")
    if "CCTV" not in n:
        return False
    if "4K" in n or "UHD" in n or "超高清" in name:
        return True
    return False


def has_cctv4k(text):
    for line in text.splitlines():
        name = line.split(",")[0]
        if is_priority_channel(name):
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
        if not name_quality_ok(name):
            continue
        if is_priority_channel(name) and url not in [u for _, u in PRIORITY_HITS]:
            PRIORITY_HITS.append((name, url))
            if len(PRIORITY_HITS) >= TARGET_HIT_COUNT:
                break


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
        if not name_quality_ok(name):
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
        log(f"[{city}] 搜索失败: {e}")
        return ""

    tgt = None
    ip = None
    fb = None
    for pn in range(1, MAX_PAGES_PER_CITY + 1):
        best, any_ok = scan_rows(page, pn, city)
        if best:
            tgt, ip = best
            log(f"[{city}] page{pn} hit 联通非咪咕")
            break
        if any_ok and fb is None:
            fb = any_ok
        log(f"[{city}] page{pn} 无合适，next")
        if pn == MAX_PAGES_PER_CITY:
            break
        if not next_page(page, pn, city):
            break
    if tgt is None and fb:
        tgt, ip = fb
        log(f"[{city}] 用联通兜底行")
    if tgt is None:
        log(f"[{city}] 无存活联通节点，跳过")
        return ""

    log(f"[{city}] picked ip={ip}")
    try:
        page.locator("tr").nth(tgt).locator("td").first.click()
        page.wait_for_timeout(3500)
        page.get_by_text("查看频道列表", exact=False).first.click()
        page.wait_for_timeout(3000)
    except Exception as e:
        log(f"[{city}] 进详情失败: {e}")
        return ""

    txt_url = grab_txt_url(page, ctx)
    if not txt_url:
        log(f"[{city}] 没拿到 TXT接口")
        return ""
    try:
        r = requests.get(txt_url, headers={"User-Agent": UA, "Referer": BASE + "/"}, timeout=30)
        if r.encoding is None or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding or "utf-8"
        body = r.text.strip()
        if len(body) >= 20:
            collect_priority(body)
            log(f"[{city}] 拉到 {len(body)} 字节, 优先命中={len(PRIORITY_HITS)}")
            return body
    except Exception as e:
        log(f"[{city}] 请求 TXT 失败: {e}")
    return ""


def main():
    global PRIORITY_HITS
    PRIORITY_HITS = []
    log("MAIN ENTER")
    merged = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=UA, permissions=["clipboard-read", "clipboard-write"])
        page = ctx.new_page()
        page = ensure_home(page, ctx)
        if page is None:
            raise SystemExit("首页打不开")

        for idx, city in enumerate(CITIES):
            if len(PRIORITY_HITS) >= TARGET_HIT_COUNT:
                print(f"已凑够 {TARGET_HIT_COUNT} 条，提前收工于 {city}")
                break
            page = ensure_home(page, ctx)
            if page is None:
                print("首页恢复失败，提前收工")
                break
            bodies = scrape_one_city(page, ctx, city)
            merged.extend(bodies)
            if idx < len(CITIES) - 1:
                human_gap()
                page = ensure_home(page, ctx)
                if page is None:
                    print("返回首页失败，收工")
                    break
        browser.close()          # 缩进 8 格，还在 with 里面 <ai-citation index="1"></ai-citation>

    # ↓↓↓ 以下全部顶格，退出 with sync_playwright() 之后 ↓↓↓
    if not merged:
        raise SystemExit("所有城市都没拉到 TXT，保留旧 latest.txt")

    all_text = "\n".join(merged)
    if not has_cctv4k(all_text) and not PRIORITY_HITS:
        raise SystemExit("合并全文无 CCTV4K/CCTV超高清，保留旧 latest.txt")

    g = regroup(all_text)
    if not g.strip():
        raise SystemExit("分组后为空，保留旧 latest.txt")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(g, encoding="utf-8")   # 写模式会整体覆盖 
    print("WROTE", OUT.resolve(), OUT.stat().st_size, "bytes", flush=True)
    print("cities_hit=", len(merged), "priority=", len(PRIORITY_HITS), now_stamp(), flush=True)
if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        print("SYSTEMEXIT:", e)
        raise
    except Exception:
        traceback.print_exc()
        raise
