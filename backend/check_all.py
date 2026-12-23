# -*- coding: utf-8 -*-
"""批量核对：从点评候选 CSV 逐家带街道查抖音账号，出分级结果。"""
import csv
import json
import re
import time
import urllib.parse
import urllib.request
import os

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
CSV = os.path.join(ROOT, "真实店铺_五台山路.csv")
OUT = os.path.join(ROOT, "核对结果_五台山路.csv")
CFG = os.path.join(BASE, "config.json")


def load_key():
    with open(CFG, encoding="utf-8") as f:
        return json.load(f).get("dataxapi_key", "")


def core(name):
    s = re.split(r"[（(]", name or "")[0]
    return re.sub(r"(店|分店)$", "", s).strip()


def street_of(addr):
    m = re.search(r"([^\u4e00-\u9fa5]*?路\d+号|[^\u4e00-\u9fa5]*?街\d+号)", addr or "")
    if m:
        return m.group(1)
    m = re.search(r"(五台山路|香江路|太行山路|钱塘江路|长江路|香江瑞城)", addr or "")
    return m.group(1) if m else ""


def search(q, key):
    url = "https://api.dataxapi.com/v1/douyin/users/search?" + urllib.parse.urlencode({"query": q})
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})
    for _ in range(3):
        try:
            d = json.loads(urllib.request.urlopen(req, timeout=35).read().decode())
            return (d.get("data") or {}).get("items", []) or []
        except Exception:
            time.sleep(2)
    return []


def detail(sec, key):
    url = "https://api.dataxapi.com/v1/douyin/users/get?" + urllib.parse.urlencode({"sec_uid": sec, "view": "full"})
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})
    try:
        d = json.loads(urllib.request.urlopen(req, timeout=35).read().decode())
        return (((d.get("data") or {}).get("item") or {}).get("ext")) or {}
    except Exception:
        return {}


def match_level(shop, acct):
    """精确=账号名同时含品牌核心和街道/分店；疑似=只含其一"""
    a = core(shop)
    b = acct or ""
    has_brand = a[:3] in b or b[:3] in a
    has_street = ("五台山路" in b) or ("黄岛" in b) or ("山" in b and "店" in b)
    if has_brand and has_street:
        return "精确"
    if has_brand:
        return "疑似"
    return ""


def main():
    key = load_key()
    if not key:
        print("NO_KEY")
        return
    rows = list(csv.DictReader(open(CSV, encoding="utf-8-sig")))
    out = []
    for i, r in enumerate(rows):
        name = r["店名"]
        st = street_of(r["地址"])
        q = (core(name) + " " + st).strip()
        items = search(q, key)
        best = None
        for it in items[:6]:
            lv = match_level(name, it.get("name", ""))
            if lv and (best is None or (lv == "精确" and best[0] != "精确")):
                ext = detail(it.get("id", ""), key)
                best = (lv, it, ext)
        if best:
            lv, it, ext = best
            shop = bool(ext.get("has_shop"))
            biz = bool(ext.get("is_business"))
            if shop:
                grade = "重点跑"
            elif biz or lv == "精确":
                grade = "重点跑"
            else:
                grade = "可以跑"
            out.append({
                "店名": name, "地址": r["地址"], "评分": r.get("评分", ""),
                "人均": r.get("人均", ""), "抖音账号": it.get("name", ""),
                "匹配": lv, "粉丝": (it.get("metrics") or {}).get("followers", ""),
                "橱窗": "有" if shop else "", "企业号": "有" if biz else "",
                "分级": grade, "链接": it.get("url", ""),
            })
            print("[%d/%d] %s -> %s (%s) %s" % (i + 1, len(rows), name[:12], it.get("name", "")[:20], lv, grade))
        else:
            out.append({
                "店名": name, "地址": r["地址"], "评分": r.get("评分", ""),
                "人均": r.get("人均", ""), "抖音账号": "", "匹配": "没找到",
                "粉丝": "", "橱窗": "", "企业号": "", "分级": "待人工核", "链接": "",
            })
            print("[%d/%d] %s -> 没找到" % (i + 1, len(rows), name[:12]))
        time.sleep(1)

    if out:
        keys = list(out[0].keys())
        with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(out)
        print("DONE ->", OUT, len(out), "家")


if __name__ == "__main__":
    main()
