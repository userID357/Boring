# IPTV Builder（三网分产物版）

按移动 / 电信 / 联通拆成三个 txt 直播源，每个文件都包含**完整常规频道组**，再附加自己那张网的专属频道。

## 产物

- `iptv_mobile.txt`  —— 常规组 + 移动
- `iptv_telecom.txt` —— 常规组 + 电信
- `iptv_unicom.txt`  —— 常规组 + 联通

**没有总表文件**，三个平级，订阅哪个拉哪个。

## 每个 txt 的结构

```
超高清,#genre#
CCTV-4K 超高清,http://...
湖南卫视4K,http://...
...

央视,#genre#
CCTV-1 综合,http://...
...

央视数字,#genre#
CCTV-风云足球,http://...
...

卫视,#genre#
北京卫视,http://...
...

河南,#genre#
河南卫视,http://...
...

音乐,#genre#
CCTV-15 音乐,http://...
...

影视,#genre#
CCTV-6 电影,http://...
...

综艺,#genre#
CCTV-3 综艺,http://...
...

移动,#genre#            ← 仅 iptv_mobile.txt 有
中国移动-XXX,http://...
...

202612031830,#genre#    ← jiekou.php 打不开时为 202612031830 jiekou.php打不开
主源-445569,26-12-03 17:42
GH-q101767,26-12-03 16:10
...
```

超高清组内排序：**CCTV → 卫视 → 其他**。

## 过滤规则

丢弃：
- 组名含 `体育` / `购物`
- URL 含 `migu`
- 纯 IPv6（`http://[` / `https://[`）
- 标称 `720p` 及以下
- 轮播（`loop` / `replay` / `轮播`）
- 点播文件：`.mp4` / `.m4a` / `.mkv` / `.webm`（含 `?query` `#frag`）

移动 / 电信 / 联通**不再丢弃**，按频道名或组名关键词分流到对应产物，不进常规组、不串文件。

去重：**按频道 URL 完全相等**去重，先出现的源优先。

## 主备调度

- `sources_main.txt` 里 24h 内有更新且本轮贡献 ≥1 条 4K 的源 → 主池
- 主池本轮零 4K → 脚本**内部**读 `sources_backup.txt` 兜底合并，**不生成 backup 产物**
- 任一源恢复“有4K + 24h内更新”→ 自动回主池

## 仓库文件

```
build.py              构建脚本，不改
sources_main.txt      主源池，一行一个 URL
sources_backup.txt    备用源池清单，一行一个 URL（仅内存兜底用）
tags.txt              URL<Tab>标签
iptv_mobile.txt       产物
iptv_telecom.txt      产物
iptv_unicom.txt       产物
source_state.json     运行状态，提交（主备判定依赖）
.gitignore
.github/workflows/build.yml
```

## 改源方法

只改这三个文本文件，别碰 `build.py`：

- 加/删主源 → `sources_main.txt`
- 加/删备源 → `sources_backup.txt`
- 改显示名 → `tags.txt`（URL 和标签之间用 **Tab**）

## 本地运行

```bash
pip install requests
python build.py
# 输出 iptv_mobile.txt / iptv_telecom.txt / iptv_unicom.txt
```

## 自动构建

GitHub Actions 每 6 小时跑一次 `build.py`，自动 commit 三个产物 + `source_state.json`。
