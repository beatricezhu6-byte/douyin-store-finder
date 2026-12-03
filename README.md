# 抖音找店工具

> 给抖音支付地推用的线索分级工具：输入街道，自动挖出这一片的门店，逐家判断值不值得进店跑。手机浏览器直接用，无需登录或安装。

输入一条街道或商圈，后台自动挖店（含个体小店），并从公开搜索结果里判断每家店的抖音账号 / 团购 / 美团信号，输出分级：

| 分级 | 含义 |
| --- | --- |
| 重点跑 | 有抖音账号或抖音团购 |
| 可以跑 | 只有美团 / 点评 |
| 不建议 | 三类信号都没有 |
| 未核 | 数据源限流，不下结论 |

另支持「已去」标记（云端共享）、分类筛选、地址修正、CSV 导出。

## Quick Start

```bash
cp backend/config.example.json backend/config.json
# 编辑 config.json，填入 doubao_search_key
cd backend && python server.py
# 打开 http://localhost:3000
```

Key 只在服务端 `config.json`，已加入 `.gitignore`。该文件不会被提交。

## How it works

1. **挖店**：用豆包联网搜索，按多组业态关键词（餐饮 / 美业 / 零售 / 生活服务）扫目标街道，从结果里抽取真实门店名称、地址、电话并去重。
2. **地址补全**：没有门牌号的店，专项重搜精确门牌；补不到的标注「仅街道·需现场确认」，不编造。
3. **信号判断**：头条 + 百度双源并发搜店名，命中抖音 / 团购 / 美团关键词即记为对应信号；两源都被限流时标「未核」。
4. **分级**：抖音账号或团购 → 重点跑；仅美团 → 可以跑；都没有 → 不建议。

抖音信号来自公开搜索结果，不是抖音官方接口，只做进店前的参考判断。

## Layout

```
backend/
  server.py           HTTP 服务与路由
  index.html          手机端页面
  area_scan.py        挖店 / 地址电话补全 / 分类
  doubao_locate.py    豆包联网搜索封装
  signal_pool.py      头条 + 百度信号池
  *_signal.py         各搜索源
  config.example.json 配置模板
```

## Configuration

| 字段 | 用途 | 必需 |
| --- | --- | --- |
| `doubao_search_key` | 挖店、地址 / 电话补全 | 是 |
| `city` | 默认城市 | 否 |
| 其余 Key | 早期方案保留，主流程不依赖 | 否 |

前端 `index.html` 里的 `YOUR_PUBLISHABLE_KEY` 只在需要跨设备同步「已去标记」时填写。
