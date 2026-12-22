name: Build Pipeline

on:
  push:
    paths:
      - 'sources/sources.txt'
      - 'sources/epg_sources.txt'      
      - 'sources/logo_sources.txt'
      - 'rules/channel_name_whitelist.txt'
      - 'rules/logo_redwrite_digital.txt'
      - '.github/workflows/build.yml'
  schedule:
    # 每 4 小时整点跑一次：Boring + EPG（上游每天变，靠定时拉最新）
    - cron: '0 */4 * * *'
  workflow_dispatch:

concurrency:
  group: build-${{ github.ref }}
  cancel-in-progress: true

jobs:
  boring:
    # push 改了 sources/rules 或 定时 或 手动 → 跑
    if: |
      github.event_name == 'schedule' ||
      github.event_name == 'workflow_dispatch' ||
      contains(github.event.head_commit.modified, 'sources/sources.txt') ||
      contains(github.event.head_commit.modified, 'rules/alias.json') ||
      contains(github.event.head_commit.modified, 'rules/group_order.txt') ||
      contains(github.event.head_commit.modified, 'python/boring.py')
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.10'
      - run: pip install requests
      - run: python python/boring.py
      - name: Commit Boring.txt
        run: |
          git config user.name "github-actions"
          git config user.email "github-actions@github.com"
          git add output/Boring.txt
          git diff --staged --quiet || git commit -m "chore(boring): scheduled rebuild Boring.txt [skip ci]"
          git push

  epg:
    if: |
      github.event_name == 'schedule' ||
      github.event_name == 'workflow_dispatch' ||
      contains(github.event.head_commit.modified, 'sources/epg_sources.txt') ||
      contains(github.event.head_commit.modified, 'python/epg_patch.py')
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.10'
      - run: pip install requests
      - run: python python/epg_patch.py
      - name: Commit epg outputs
        run: |
          git config user.name "github-actions"
          git config user.email "github-actions@github.com"
          git add output/epg.xml output/epg.xml.gz
          git diff --staged --quiet || git commit -m "chore(epg): scheduled rebuild epg.xml(.gz) [skip ci]"
          git push

  logo:
    # 定时不跑 logo；只认 push 路径变更 或 手动
    if: |
      github.event_name == 'workflow_dispatch' ||
      contains(github.event.head_commit.modified, 'sources/logo_sources.txt') ||
      contains(github.event.head_commit.modified, 'rules/channel_name_whitelist.txt') ||
      contains(github.event.head_commit.modified, 'rules/logo_redwrite_digital.txt') ||
      contains(github.event.head_commit.modified, 'rules/alias.json') ||
      contains(github.event.head_commit.modified, 'rules/group_order.txt') ||
      contains(github.event.head_commit.modified, 'python/logo_fetch.py')
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.10'
      - run: pip install requests Pillow
      - run: python python/logo_fetch.py
      - name: Commit logo outputs
        run: |
          git config user.name "github-actions"
          git config user.email "github-actions@github.com"
          git add output/logo state/logo_state.json
          git diff --staged --quiet || git commit -m "chore(logo): refetch logos [skip ci]"
          git push
