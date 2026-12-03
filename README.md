
# IPTV Builder

单产物版：只生成 `iptv_main.txt`。

## 仓库文件

- `build.py`：构建脚本，通常不用改
- `sources_main.txt`：主源池，一行一个 URL
- `sources_backup.txt`：备用源池清单，一行一个 URL；主池本轮无 4K 时内部兜底，不单独出文件
- `tags.txt`：源标签映射，`URL<Tab>标签`
- `iptv_main.txt`：唯一产物，DIYP/TVBox 风格 txt 直播源
- `source_state.json`：运行状态，建议提交

## 改源方法

只改：

- 加/删主源：`sources_main.txt`
- 加/删备源：`sources_backup.txt`
- 改显示名：`tags.txt`

不要改 `build.py`。

## 运行

```bash
pip install requests
python build.py
```

输出：`iptv_main.txt`
