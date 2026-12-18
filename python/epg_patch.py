#!/usr/bin/env python3
import re, gzip, ssl, socket, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output"; OUT.mkdir(exist_ok=True)
RULES = ROOT / "rules"
SOURCES = ROOT / "sources"
SRC = SOURCES / "epg_sources.txt"
BORING = OUT / "Boring.txt"

_orig = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: [x for x in _orig(*a, **k) if x[0] == socket.AF_INET]
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

# 4K -> 标清源 id（按你 EPG 源实际 id 校对；对不上就 skip）
COPY_MAP = {
    "BeijingTV4K": "BeijingTV",
    "ShanghaiTV4K": "ShanghaiTV",
    "GuangdongTV4K": "GuangdongTV",
    "ZhejiangTV4K": "ZhejiangTV",
    "JiangsuTV4K": "JiangsuTV",
    "ShandongTV4K": "ShandongTV",
    "HenanTV4K": "HenanTV",
    "CCTV4K": "CCTV1",
    "CCTV8K": "CCTV1",
    "CCTV16-4K": "CCTV16",
}
NAME_MAP = {
    "BeijingTV4K": "北京卫视4K", "ShanghaiTV4K": "上海卫视4K",
    "GuangdongTV4K": "广东卫视4K", "ZhejiangTV4K": "浙江卫视4K",
    "JiangsuTV4K": "江苏卫视4K", "ShandongTV4K": "山东卫视4K",
    "HenanTV4K": "河南卫视4K", "CCTV4K": "CCTV4K",
    "CCTV8K": "CCTV8K", "CCTV16-4K": "CCTV16-4K",
}

def bj():
    return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")

def clean(s):
    return re.sub(r'[\s\-_]', '', s or '').upper()

def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip, identity"})
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
        data = r.read()
    if data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
    return data

def load_boring_names():
    names = set()
    if not BORING.exists():
        return names
    for ln in BORING.read_text(encoding="utf-8", errors="ignore").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#") or ln.endswith(",#genre#"):
            continue
        if "," in ln:
            names.add(ln.split(",", 1)[0].strip())
    return names

def load_sources():
    if not SRC.exists():
        return []
    return [x.strip() for x in SRC.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.startswith("#") and x.lower().startswith("http")]

def main():
    keep_names = load_boring_names()
    keep_clean = {clean(x) for x in keep_names}
    # COPY_MAP 自动瘦：只保留 Boring 真输出的 4K
    copy_map = {k: v for k, v in COPY_MAP.items() if k in keep_names}
    keep_ids_extra = set(copy_map.keys()) | set(copy_map.values())

    root = ET.Element("tv")
    channels = {}
    programmes = {}

    for u in load_sources():
        try:
            raw = fetch(u)
            if raw[:3] == b'\xef\xbb\xbf':
                raw = raw[3:]
            sub = ET.fromstring(raw.decode("utf-8", "ignore"))
        except Exception as e:
            print("EPG skip", u, repr(e)); continue

        for ch in sub.findall("channel"):
            cid = (ch.get("id") or "").strip()
            if not cid or cid in channels:
                continue
            hit = cid in keep_ids_extra or any(clean(dn.text) in keep_clean for dn in ch.findall("display-name"))
            if hit:
                channels[cid] = ch

        for p in sub.findall("programme"):
            cid = (p.get("channel") or "").strip()
            if not cid or cid not in channels:
                continue
            key = (cid, p.get("start") or "", p.get("stop") or "")
            if key not in programmes:
                programmes[key] = p

    # 补 4K channel + 复制 programme
    for new_id, src_id in copy_map.items():
        if src_id not in channels:
            print("EPG 4K skip, source missing:", src_id, "->", new_id); continue
        if new_id not in channels:
            ch = ET.SubElement(root, "channel"); ch.set("id", new_id)
            dn = ET.SubElement(ch, "display-name"); dn.text = NAME_MAP.get(new_id, new_id)
            channels[new_id] = ch
        for (cid, start, stop), p in list(programmes.items()):
            if cid != src_id:
                continue
            key = (new_id, start, stop)
            if key in programmes:
                continue
            np = ET.SubElement(root, "programme")
            for k, v in p.attrib.items(): np.set(k, v)
            np.set("channel", new_id)
            for c in p: np.append(c)
            programmes[key] = np

    for ch in channels.values(): root.append(ch)
    for p in programmes.values(): root.append(p)

    ET.indent(root, space="  ")
    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    (OUT / "epg.xml").write_bytes(xml_bytes)
    with gzip.open(OUT / "epg.xml.gz", "wb", compresslevel=9) as f:
        f.write(xml_bytes)
    print("EPG built", bj(), "channel", len(channels), "programme", len(programmes),
          "xml", len(xml_bytes), "gz", (OUT / "epg.xml.gz").stat().st_size)

if __name__ == "__main__":
    main()
