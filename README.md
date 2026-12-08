# 抖音找店工具

[![Python](https://img.shields.io/badge/Python-3.8%2B-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

抖音支付地推的线索分级工具。输入一条街道，自动挖出这一片的门店，按「值不值得进店跑」分级，手机浏览器直接用。

## 功能

- **按街挖店** — 多业态关键词扫目标街道，连锁店和个体小店都抓
- **抖音信号判断** — 多源并发搜店名，识别抖音账号 / 团购 / 美团信号，限流时标「未核」而不误判
- **线索分级** — 重点跑 / 可以跑 / 不建议 / 未核，进店前就知道该不该跑
- **地址补全** — 没门牌号的店专项重搜；补不到就标「仅街道·需现场确认」，不编造
- **团队协作** — 标记云端共享，所有人互相可见；分类筛选、CSV 导出

## 目录

```
backend/
  server.py         HTTP 服务与接口
  index.html        手机前端
  area_scan.py      挖店、地址补全、分类
  doubao_locate.py  搜索封装
  signal_pool.py    信号聚合
  *_signal.py       各信号源
```

## License

[MIT](LICENSE)
