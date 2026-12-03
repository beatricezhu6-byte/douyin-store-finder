# 抖音找店工具

[![Python](https://img.shields.io/badge/Python-3.8%2B-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen)](https://github.com/beatricezhu6-byte/douyin-store-finder/pulls)

A street-level lead-scoring tool for Douyin Pay field sales. Enter a street, get a ranked list of nearby merchants — directly in your phone browser, no login or install required.

抖音支付地推的线索分级工具。输入一条街道，自动挖出这一片的门店，按「值不值得进店跑」分级，手机浏览器直接用。

[Quick Start](#quick-start) · [Features](#features) · [How it works](#how-it-works) · [Configuration](#configuration)

## Features

- **按街挖店** — 多业态关键词（餐饮 / 美业 / 零售 / 生活服务）扫目标街道，连锁店和个体小店都抓
- **抖音信号判断** — 头条 + 百度双源并发搜店名，识别抖音账号 / 团购 / 美团信号，限流时标「未核」而不误判
- **线索分级** — 重点跑 / 可以跑 / 不建议 / 未核，进店前就知道该不该跑
- **地址补全** — 没门牌号的店专项重搜；补不到就标「仅街道·需现场确认」，不编造
- **团队协作** — 「已去」标记云端共享，所有人互相可见；分类筛选、CSV 导出

## Quick Start

```bash
cp backend/config.example.json backend/config.json
# 编辑 config.json，填入 doubao_search_key
cd backend && python server.py
# 打开 http://localhost:3000
```

Copy `config.example.json` to `config.json`, fill in your API key, then start the server. The page runs at `http://localhost:3000`.

> `config.json` holds your keys and is gitignored — never commit it.

## How it works

1. **Mine** — Query the web search API with industry keywords across the target street; extract and dedupe real merchant names, addresses and phone numbers.
2. **Enrich** — Re-query stores with incomplete addresses to find exact street numbers; mark unresolved ones for on-site confirmation.
3. **Score** — Search each store name across two sources in parallel for Douyin account / group-buy / Meituan signals; mark `unverified` when both sources are rate-limited.
4. **Rank** — Douyin account or group buy → `high priority`; Meituan only → `worth a try`; none → `skip`.

抖音信号来自公开搜索结果，不是抖音官方接口，只做进店前的参考判断。

## Layout

```
backend/
  server.py           HTTP server & routes
  index.html          mobile front-end
  area_scan.py        mining / address & phone enrichment / categorization
  doubao_locate.py    web search wrapper
  signal_pool.py      dual-source signal aggregator
  *_signal.py         individual search sources
  config.example.json config template
```

## Configuration

| Key | Purpose | Required |
| --- | --- | --- |
| `doubao_search_key` | store mining, address & phone enrichment | yes |
| `city` | default city | no |
| others | legacy, unused by the main flow | no |

The `YOUR_PUBLISHABLE_KEY` placeholder in `index.html` is only needed for cross-device sync of "visited" marks.

## License

[MIT](LICENSE)
