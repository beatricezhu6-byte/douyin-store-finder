# -*- coding: utf-8 -*-
"""
批量核对：五台山路候选店
先豆包联网搜索定位真实门店，再查抖音信号。
输出：核对结果_五台山路_新版.csv
"""
import csv
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "真实店铺_五台山路.csv")
OUT = os.path.join(ROOT, "核对结果_五台山路_新版.csv")

ROADS = ("五台山路", "香江路", "太行山路", "钱塘江路", "长江路", "江山南路", "牡丹江路", "香江瑞城")


def street_of(addr):
    for r in ROADS:
        if r in (addr or ""):
            return r
    m = re.search(r"([\u4e00-\u9fa5]{2,8}(?:路|街|道)\d+号)", addr or "")
    return m.group(1) if m else ""


def main():
    rows = []
    with open(SRC, encoding="utf-8-sig") as f:
        shops = list(csv.DictReader(f))
    for i, s in enumerate(shops, 1):
        name = (s.get("店名") or "").strip()
        addr = (s.get("地址") or "").strip()
        if not name:
            continue
        st = street_of(addr)
        print("[%d/%d] %s / %s" % (i, len(shops), name, st), flush=True)
        try:
            d = server.check_store(name, st, "青岛")
        except Exception as e:
            d = {"rank": "未核", "reason": str(e)[:80], "store": {}, "accounts": []}
        store = d.get("store") or {}
        accts = d.get("accounts") or []
        sig = d.get("signal") or {}
        rows.append({
            "店名": name,
            "原地址": addr,
            "定位地址": store.get("address", ""),
            "电话": store.get("phone", ""),
            "来源": store.get("source", ""),
            "分级": d.get("rank", ""),
            "依据": d.get("reason", ""),
            "抖音": "有" if d.get("dy_signal") else "",
            "团购": "有" if d.get("group_signal") else "",
            "美团点评": "有" if d.get("mt_signal") else "",
            "抖音证据": " / ".join(e.get("title", "")[:60] for e in sig.get("evidence", []) if e.get("dy")),
            "证据链接": " / ".join(e.get("url", "") for e in sig.get("evidence", []) if e.get("url")),
        })
    keys = list(rows[0].keys()) if rows else []
    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print("saved", OUT, len(rows), flush=True)


if __name__ == "__main__":
    main()
