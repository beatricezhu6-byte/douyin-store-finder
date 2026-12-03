# -*- coding: utf-8 -*-
"""
豆包联网搜索 · 门店定位
移植自 GEO-auto-check-extras/doubao_search.py（用户自有源码）
只做公开网页搜索，拿到真实门店地址/电话/来源，Key 只在服务端。
"""
import json
import os
import re
import sqlite3
import urllib.parse
import urllib.request
from datetime import datetime

SEARCH_URL = "https://open.feedcoopapi.com/search_api/web_search"
BASE = os.path.dirname(os.path.abspath(__file__))
USAGE_DB = os.path.join(BASE, "doubao_usage.sqlite3")
MONTHLY_LIMIT = 480

_CATEGORY_WORDS = ("藤椒", "骨汤", "老式", "麻辣烫", "麻辣拌", "冒菜")


class QuotaExceeded(RuntimeError):
    pass


def _reserve_call():
    month = datetime.now().strftime("%Y-%m")
    conn = sqlite3.connect(USAGE_DB, timeout=10)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS doubao_search_usage ("
            "usage_month TEXT PRIMARY KEY, used_calls INTEGER NOT NULL DEFAULT 0, "
            "updated_at TEXT NOT NULL)"
        )
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT used_calls FROM doubao_search_usage WHERE usage_month=?", (month,)
        ).fetchone()
        used = int(row[0]) if row else 0
        if used >= MONTHLY_LIMIT:
            raise QuotaExceeded("本月免费搜索额度已用完")
        conn.execute(
            "INSERT INTO doubao_search_usage(usage_month,used_calls,updated_at) VALUES(?,1,?) "
            "ON CONFLICT(usage_month) DO UPDATE SET used_calls=used_calls+1, updated_at=excluded.updated_at",
            (month, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        conn.commit()
    finally:
        conn.close()


def _name_key(v):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(v or "").lower())


def name_matches(candidate_name, requested_name):
    ck = _name_key(candidate_name)
    rk = _name_key(requested_name)
    if not ck or not rk:
        return False
    rc, cc = rk, ck
    for w in _CATEGORY_WORDS:
        rc = rc.replace(w, "")
        cc = cc.replace(w, "")
    if not rc:
        return ck == rk
    if rk in ck:
        return True
    if rc == rk or len(rc) < 2:
        return False
    return rc == cc or rc in cc


def brand_core(name):
    """取品牌主名：去分店括号、去·后副标题、去分类词"""
    s = " ".join(str(name or "").split()).strip()
    core = re.split(r"[（(]", s)[0]
    core = re.split(r"[·•]", core)[0]
    core = re.sub(r"(店|分店|店铺)$", "", core)
    for w in _CATEGORY_WORDS:
        core = core.replace(w, "")
    core = core.strip(" -_·（）()")
    return core if len(_name_key(core)) >= 2 else s


def web_search(query, key, count=6, timeout=8):
    key = str(key or "").strip()
    if not key:
        raise RuntimeError("NO_KEY")
    query = " ".join(str(query or "").split()).strip()
    if not query:
        return []
    _reserve_call()
    payload = {
        "Query": query[:500],
        "SearchType": "web",
        "Count": max(1, min(int(count), 10)),
        "Filter": {"NeedContent": True, "NeedUrl": True},
        "QueryControl": {"QueryRewrite": False},
    }
    req = urllib.request.Request(
        SEARCH_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    raw = ((data or {}).get("Result") or {}).get("WebResults") or []
    out = []
    for it in raw[:10]:
        if not isinstance(it, dict):
            continue
        url = str(it.get("Url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        out.append({
            "title": str(it.get("Title") or "")[:200],
            "url": url[:1000],
            "snippet": str(it.get("Summary") or it.get("Snippet") or it.get("Content") or "")[:1200],
        })
    return out


def clean_address(a):
    a = str(a or "").strip()
    a = re.sub(r"^.*?(?:所在城市|行政区划)[：:][^\n]{0,60}?详细地址[：:]\s*", "", a)
    a = re.sub(r"^.*?(?:详细地址|经营地址|门店地址|所在地址|地址)\s*[：:]\s*", "", a)
    a = re.sub(r"^(?:址|在哪儿\)?|位置|地址)\s*[：:]\s*", "", a)
    return a.strip(" ，,。；;")


def extract_candidates(results, brand_name, street="", city=""):
    """从搜索结果里抽出门店：店名 + 地址 + 电话 + 来源链接"""
    brand_key = re.sub(r"\s+", "", str(brand_name or "")).lower()
    out, seen_url, seen_addr = [], set(), set()
    for item in results or []:
        if not isinstance(item, dict):
            continue
        title = " ".join(str(item.get("title") or "").split())
        snippet = " ".join(str(item.get("snippet") or "").split())
        url = str(item.get("url") or "").strip()
        combined = re.sub(r"\s+", "", title + snippet).lower()
        if brand_key and not name_matches(combined, brand_name):
            continue
        if not re.match(r"^https?://[^\s]+$", url, re.I):
            continue
        if re.search(r"(?:品牌介绍|品牌故事|招商加盟|加盟介绍|企业介绍)", title):
            continue
        m = re.search(
            r"(?:详细地址|地址(?:为)?)\s*[：:]\s*(.{6,120}?)(?=\s*(?:联系电话|电话|类型|地理坐标|公交指南|您可以|$))",
            snippet,
        )
        address = m.group(1).strip(" ，,。；;") if m else ""
        if not address:
            # 电话邦这类摘要：直接找「经营地址：...」
            m = re.search(r"(?:经营地址|门店地址|所在地址)\s*[：:]\s*(.{6,120})", snippet)
            address = m.group(1).strip(" ，,。；;") if m else ""
        if not address and "五台山路" in snippet:
            m = re.search(r"([^\s，,。；;]{0,40}(?:路|街|道)\d+号[^\s，,。；;]{0,30})", snippet)
            address = m.group(1) if m else ""
        if not address:
            continue
        address = re.split(
            r"[。；;\n]|\s+(?:具体位置|查看地图|地图导航|导航|路线|点评|评论|人均|口味|环境|服务|营业时间)\s*[:：]?",
            address, maxsplit=1,
        )[0].strip(" ，,。；;")
        address = clean_address(address)
        if len(address) < 6:
            continue
        # 地址必须在本地城市/区域，外地同名店直接排除
        area_ok = (city and city in address) or ("黄岛" in address)
        if not area_ok:
            continue
        nm = re.match(r"^(.{2,80}?)\s+(?:详细地址|地址(?:为)?)\s*[：:]", snippet)
        store = (nm.group(1) if nm else title).strip()
        store = re.split(r"(?:\s*[|｜]\s*|地址|电话|[_—]|\s+-\s+)", store, maxsplit=1)[0].strip()
        store = re.sub(r"^[\[【]\s*", "", store)
        store = re.sub(r"[\]】]\s*(?:详情|详细)?\s*$", "", store)
        store = re.sub(r"(?:详情|详细)\s*$", "", store).strip()
        store = re.sub(r"\s*[-_—]?\s*(?:高德地图|百度地图|美团|大众点评|Amap)\s*$", "", store, flags=re.I).strip()
        store = re.sub(r"\([^)]*(?:市|区|县)[^)]*\)$", "", store).strip()
        if not name_matches(store, brand_name):
            continue
        pm = re.search(
            r"(?:联系电话|电话)\s*[：:]\s*((?:\+?86[- ]?)?(?:1\d{10}|0\d{2,3}[- ]?\d{7,8})(?:[-转]\d{1,6})?)",
            snippet,
        )
        phone = pm.group(1).strip() if pm else ""
        if not phone:
            pm = re.search(r"(1\d{10}|0\d{2,3}[- ]?\d{7,8})", snippet)
            phone = pm.group(1) if pm else ""
        akey = re.sub(r"[\s，,。]", "", address).lower()
        if url in seen_url or akey in seen_addr:
            continue
        seen_url.add(url)
        seen_addr.add(akey)
        rk = _name_key(brand_name)
        sk = _name_key(store)
        final = store if rk and rk in sk else str(brand_name)[:80]
        out.append({
            "name": final[:80], "address": address[:180], "phone": phone[:30],
            "source": url[:500], "title": title[:200],
        })
        if len(out) >= 4:
            break
    return out


def locate(name, street="", city="青岛", key="", max_queries=2):
    """输入店名/街道，返回真实门店候选（地址、电话、来源）"""
    core = brand_core(name)
    suffix = "门店 地址 电话 地图"
    qs = []
    for parts in (
        (name, street, city, suffix),
        (core, city, street, suffix),
        (core, street, suffix),
    ):
        q = " ".join(str(x or "").strip() for x in parts if str(x or "").strip())
        if q and q not in qs:
            qs.append(q)
    merged, seen = [], set()
    for q in qs[:max_queries]:
        try:
            results = web_search(q, key)
        except Exception:
            continue
        for c in extract_candidates(results, brand_core(name), street, city):
            k = re.sub(r"\s", "", c["address"])
            if k in seen:
                continue
            seen.add(k)
            merged.append(c)
        if len(merged) >= 3:
            break
    return merged
