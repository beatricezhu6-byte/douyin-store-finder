# -*- coding: utf-8 -*-
"""零 Key 兜底：360 地图手机版「街道 + 业态」周边搜

不需要注册、不需要实名、不花钱。结果按离街道中心的距离排序（一条 10 家），
缺点：没有电话、只有 10 条、数据比腾讯/高德旧。

页面里是 React SSR，数据在 window.__STATE__ 的 searchList.data.poi。
360 的召回很宽（搜“五金店”会塞进超市、公交站），所以这里做两道过滤：
  1) 地址必须含街道名（避免搜到别的街）
  2) 业态词必须出现在店名或分类里（避免塞无关 POI）
配合 poi_tencent.py 用：有腾讯 Key 用腾讯，没有就用这个。
"""
import json
import time
import urllib.parse
import urllib.request

MUA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
       "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")


class POIError(Exception):
    pass


def _get(url, timeout=15, retries=2):
    """带重试的抓取：360 偶尔 502/空壳，重试一次基本能好"""
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": MUA,
                                                       "Accept-Language": "zh-CN,zh;q=0.9",
                                                       "Referer": "https://m.map.360.cn/"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001
            last = e
            if i + 1 < retries:
                time.sleep(0.6)
    raise POIError("360 请求失败：%s" % (str(last)[:80],))


def _state(html):
    i = html.find("window.__STATE__")
    if i < 0:
        raise POIError("页面结构变了（没有 __STATE__）")
    j = html.find("{", i)
    obj, _end = json.JSONDecoder().raw_decode(html[j:])
    return obj


def _norm(s):
    return (s or "").replace(" ", "").strip()


def _match(keyword, name, cat):
    k = _norm(keyword)
    if not k:
        return False
    hay = _norm(name) + _norm(cat)
    if k in hay:
        return True
    # 长词拆成 2 字片段再匹配一次，例如“五金建材”命中“五金”
    if len(k) > 2:
        for n in (2, 3):
            for i in range(len(k) - n + 1):
                if k[i:i + n] in _norm(name):
                    return True
    return False


def search_street(street, keyword, city="青岛", radius=1500, with_meta=False):
    """街道 + 业态 → POI 列表（只保留地址含该街道、且距离在 radius 内的）

    with_meta=True 时返回 (rows, meta)，meta.ok=False 表示这次抓取本身失败。
    """
    url = ("https://m.map.360.cn/m/search?keyword=" + urllib.parse.quote(street + " " + keyword)
           + "&c=" + urllib.parse.quote(city))
    obj = _state(_get(url))
    pois = ((obj.get("searchList") or {}).get("data") or {}).get("poi") or []
    out, seen = [], set()
    for it in pois:
        name = (it.get("name") or "").strip()
        addr = (it.get("address") or "").strip()
        cat = (it.get("cat_new_name") or "").strip()
        dist = it.get("distance_around_center")
        if not name or name in seen:
            continue
        if street not in addr:
            continue
        try:
            if dist is not None and float(dist) > radius:
                continue
        except Exception:
            pass
        if not _match(keyword, name, cat):
            continue
        seen.add(name)
        # 360 返回的 x/y 就是经纬度（GCJ-02），之前一直扔掉导致这些店没坐标、地图只能关键词搜
        try:
            lng = round(float(it.get("x")), 6) if it.get("x") is not None else None
            lat = round(float(it.get("y")), 6) if it.get("y") is not None else None
        except Exception:
            lng = lat = None
        out.append({
            "name": name,
            "address": addr,
            "phone": (it.get("tel") or "").strip(),
            "cat": cat,
            "lat": lat,
            "lng": lng,
            "dist": dist,
            "source": "360地图",
        })
    out.sort(key=lambda r: (r["dist"] is None, r["dist"] or 0))
    meta = {"raw": len(pois), "matched": len(out), "ok": True, "source": "360地图"}
    return (out, meta) if with_meta else out


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print("用法: py -3.11 poi_free.py <街道> <业态> [city]")
        sys.exit(1)
    rows, meta = search_street(sys.argv[1], sys.argv[2],
                               sys.argv[3] if len(sys.argv) > 3 else "青岛", with_meta=True)
    print("原始 %s 条 / 街上命中 %s 条" % (meta["raw"], meta["matched"]))
    for r in rows:
        print(r["name"], "|", r["address"], "|", r["dist"], "m")


def search_name(keyword, city="青岛"):
    """360 手机版按名称搜（免费兜底，无 key）。"""
    rows, _meta = search_street(keyword, keyword, city, radius=1200, with_meta=True)
    return rows
