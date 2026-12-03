# -*- coding: utf-8 -*-
"""
抖音信号池：头条 + 百度 双源聚合
两路并行查，任一命中算数，证据合并；全都限流才标 blocked（显示未核，不造假）。
头条命中率最高（抖音同源）；百度补头条漏掉的店。互为备份，一个限流另一个照常。
"""
import time
from concurrent.futures import ThreadPoolExecutor

try:
    import toutiao_signal as ts
except Exception:
    ts = None
try:
    import baidu_signal2 as bd
except Exception:
    bd = None


def analyze(name, street="", city="青岛", gap=0, parallel=True):
    sources = []
    if ts:
        sources.append(("头条", ts.analyze))
    if bd:
        sources.append(("百度", bd.analyze))

    if not sources:
        return {"dy": False, "group": False, "mt": False,
                "evidence": [], "blocked": False, "query": "", "titles": 0,
                "sources": []}

    def run(item):
        tag, fn = item
        try:
            r = fn(name, street, city, gap=gap)
            r["_tag"] = tag
            return r
        except Exception:
            return {"dy": False, "group": False, "mt": False,
                    "evidence": [], "blocked": False, "titles": 0,
                    "query": "", "_tag": tag, "_err": True}

    # 单店查询并发；扫描时外层已 6 路并发，这里顺序查避免线程爆炸
    if parallel:
        with ThreadPoolExecutor(max_workers=len(sources)) as ex:
            results = list(ex.map(run, sources))
    else:
        results = [run(item) for item in sources]

    dy = group = mt = all_blocked = False
    evidence = []
    queries, used, titles = [], [], 0
    for r in results:
        dy = dy or bool(r.get("dy"))
        group = group or bool(r.get("group"))
        mt = mt or bool(r.get("mt"))
        titles += int(r.get("titles") or 0)
        if r.get("query"):
            queries.append(r.get("query"))
        for e in r.get("evidence", [])[:4]:
            e = dict(e)
            e["source"] = r.get("_tag", e.get("source", ""))
            evidence.append(e)
        if r.get("_err"):
            continue
        if not r.get("blocked"):
            used.append(r.get("_tag"))

    # 所有源都被限流且都没信号，才算未核
    good = [r for r in results if not r.get("_err")]
    all_blocked = bool(good) and all(bool(r.get("blocked")) for r in good)

    seen, uniq = set(), []
    for e in evidence:
        k = e.get("title", "")[:50]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(e)

    return {
        "dy": dy,
        "group": group,
        "mt": mt,
        "blocked": all_blocked and not (dy or group or mt),
        "evidence": uniq[:8],
        "query": " / ".join(queries)[:400],
        "titles": titles,
        "sources": used,
    }
