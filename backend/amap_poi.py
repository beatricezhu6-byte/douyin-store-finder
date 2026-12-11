# -*- coding: utf-8 -*-
"""高德 POI（Web 服务 API）——免费额度内做第二数据源。

用法：
    import amap_poi
    rows = amap_poi.search_around(lng, lat, "五金店", key, radius=1200, pages=2)
    rows = amap_poi.search_text("五台山路 五金店", "青岛", key, pages=2)
    loc  = amap_poi.geocode("青岛市黄岛区五台山路", "青岛", key)
返回的 dict 字段与 poi_tencent 对齐：name/address/phone/cat/lat/lng/source/tier
"""
import json
import time
import urllib.parse
import urllib.request

BASE = "https://restapi.amap.com"
DAILY_LIMIT = 4500          # 个人开发者 Web 服务约 5000/日，留余量
_usage_file = None


def _usage_path():
    global _usage_file
    if _usage_file is None:
        import os
        _usage_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_amap_usage.json")
    return _usage_file


def _today():
    return time.strftime("%Y-%m-%d")


def _load():
    try:
        with open(_usage_path(), encoding="utf-8") as f:
            d = json.load(f)
        if d.get("date") != _today():
            return {"date": _today(), "used": 0}
        return d
    except Exception:
        return {"date": _today(), "used": 0}


def _save(d):
    try:
        with open(_usage_path(), "w", encoding="utf-8") as f:
            json.dump(d, f)
    except Exception:
        pass


def used():
    return _load()["used"]


def remaining():
    return max(0, DAILY_LIMIT - used())


def _consume(n=1):
    d = _load()
    d["used"] = int(d.get("used", 0)) + n
    _save(d)


def _get(path, params, key, timeout=12):
    p = dict(params)
    p["key"] = key
    p["output"] = "json"
    url = BASE + path + "?" + urllib.parse.urlencode(p)
    with urllib.request.urlopen(url, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8", "ignore"))
    _consume(1)
    if str(data.get("status")) != "1":
        info = data.get("info") or ""
        err = RuntimeError("amap:%s" % info)
        err.amap_info = info
        raise err
    return data


def _row(poi):
    loc = (poi.get("location") or "").split(",")
    lng = lat = None
    if len(loc) == 2:
        try:
            lng, lat = float(loc[0]), float(loc[1])
        except Exception:
            lng = lat = None
    addr = poi.get("address")
    if isinstance(addr, list):
        addr = "".join([x for x in addr if isinstance(x, str)])
    name = poi.get("name") or ""
    cat = poi.get("type") or ""
    tel = poi.get("tel")
    if isinstance(tel, list):
        tel = ";".join([x for x in tel if isinstance(x, str)])
    return {
        "name": name.strip(),
        "address": (addr or "").strip(),
        "phone": (tel or "").strip(),
        "cat": (cat or "").strip(),
        "lat": lat,
        "lng": lng,
        "source": "高德",
        "tier": "street",
    }


def search_around(lng, lat, keywords, key, radius=1200, pages=2, types=""):
    out = []
    for page in range(1, pages + 1):
        try:
            d = _get("/v3/place/around", {
                "location": "%.6f,%.6f" % (lng, lat),
                "keywords": keywords or "",
                "types": types or "",
                "radius": radius,
                "offset": 25,
                "page": page,
                "extensions": "all",
                "sortrule": "distance",
            }, key)
        except Exception:
            break
        pois = d.get("pois") or []
        if not pois:
            break
        out += [_row(p) for p in pois]
    return out


def search_text(keyword, city, key, pages=2, citylimit=True):
    out = []
    for page in range(1, pages + 1):
        try:
            d = _get("/v3/place/text", {
                "keywords": keyword,
                "city": city,
                "citylimit": "true" if citylimit else "false",
                "offset": 25,
                "page": page,
                "extensions": "all",
            }, key)
        except Exception:
            break
        pois = d.get("pois") or []
        if not pois:
            break
        out += [_row(p) for p in pois]
    return out


def geocode(address, city, key):
    d = _get("/v3/geocode/geo", {"address": address, "city": city}, key)
    geos = d.get("geocodes") or []
    if not geos:
        return None
    loc = (geos[0].get("location") or "").split(",")
    if len(loc) != 2:
        return None
    try:
        return {"lng": float(loc[0]), "lat": float(loc[1]),
                "level": geos[0].get("level") or "", "title": geos[0].get("formatted_address") or ""}
    except Exception:
        return None
