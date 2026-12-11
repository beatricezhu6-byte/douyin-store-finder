# -*- coding: utf-8 -*-
"""腾讯位置服务 WebService（零成本个人 Key）

用途：按「街道 + 业态」找真实门店（地图 POI），解决豆包把"五台山路"理解成
山西五台山、按业态找不准的问题。

申请：https://lbs.qq.com/ → 控制台 → 应用管理 → 创建应用 → 添加 Key →
勾选 WebServiceAPI（地点搜索/地理编码/逆地址解析）→ 个人实名认证。
注意：个人开发者「地点搜索」只有 200 次/日（地理编码 6000 次/日），要更高配额需升级企业开发者或购买。
把 Key 填到 backend/config.json 的 tencent_key 即可，无需改代码。

接口文档：
  地点搜索 https://apis.map.qq.com/ws/place/v1/search
  地理编码 https://apis.map.qq.com/ws/geocoder/v1/
"""
import json
import os
import time
import urllib.parse
import urllib.request

BASE = "https://apis.map.qq.com/ws"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"


class POIError(Exception):
    pass


CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_street_cache.json")
CACHE_TTL = 24 * 3600
CENTER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_street_center.json")
CENTER_TTL = 30 * 24 * 3600
GEO_KEY = None  # 可选：单独用于地理编码的 Key（place 额度在另一把 Key 上时用）


def _center_cache_read():
    try:
        with open(CENTER_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _center_cache_write(d):
    try:
        with open(CENTER_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def _cache_read():
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _cache_write(d):
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


# 每日额度记账：个人开发者「地点搜索」200 次/日，其余接口 6000 次/日
USAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_tencent_usage.json")
LIMITS = {"place": 1800, "sugg": 6000, "geo": 6000}


def _today():
    return time.strftime("%Y-%m-%d")


def _usage():
    try:
        with open(USAGE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if d.get("date") == _today():
            return d
    except Exception:
        pass
    return {"date": _today(), "place": 0, "sugg": 0, "geo": 0}


def usage_today(kind="place"):
    return int(_usage().get(kind) or 0)


def bump(kind="place", n=1):
    d = _usage()
    d[kind] = int(d.get(kind) or 0) + n
    try:
        with open(USAGE_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass



def reset_usage(kind="place"):
    d = _usage()
    d[kind] = 0
    try:
        with open(USAGE_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def probe(key, kind="place"):
    """探一下这个 Key 的某个接口今天还能不能用（1 次调用）。"""
    try:
        if kind == "place":
            _get("/place/v1/search", {"keyword": "便利店", "boundary": "nearby(35.985,120.17,500)",
                                      "page_size": 1, "page_index": 1}, key, kind="place")
        else:
            _get("/geocoder/v1/", {"address": "青岛市黄岛区五台山路", "region": "青岛"}, key, kind="geo")
        return True
    except Exception:
        return False


def remaining(kind="place"):
    return max(0, LIMITS.get(kind, 0) - usage_today(kind))


def _get(path, params, key, timeout=15, kind="place"):
    p = dict(params)
    p["key"] = key
    url = BASE + path + "?" + urllib.parse.urlencode(p)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8")
    try:
        d = json.loads(raw)
    except ValueError:
        raise POIError("返回不是 JSON：" + raw[:120])
    if d.get("status") != 0:
        msg = "%s %s" % (d.get("status"), d.get("message", ""))
        if "每日调用量" in msg or "达到上限" in msg:
            d2 = _usage()
            d2[kind] = LIMITS.get(kind, 0)
            try:
                with open(USAGE_FILE, "w", encoding="utf-8") as f:
                    json.dump(d2, f, ensure_ascii=False)
            except Exception:
                pass
        raise POIError(msg)
    bump(kind, 1)
    return d


def geocode(address, city="青岛", key=""):
    """地址 → (lat, lng, 匹配到的标准地址)"""
    d = _get("/geocoder/v1/", {"address": address, "region": city}, GEO_KEY or key, kind="geo")
    res = d.get("result") or {}
    loc = res.get("location") or {}
    if not loc:
        raise POIError("地理编码没有结果：" + address)
    return float(loc["lat"]), float(loc["lng"]), (res.get("title") or address)


def nearby(keyword, lat, lng, key, radius=1500, pages=2):
    """以 (lat,lng) 为中心搜 keyword，按距离排序"""
    out = []
    seen_keys = set()
    for page in range(1, pages + 1):
        params = {
            "boundary": "nearby(%s,%s,%d)" % (lat, lng, radius),
            "page_size": 20,
            "page_index": page,
            "orderby": "_distance",
        }
        if keyword:  # 空关键词时不能传 keyword 参数，否则腾讯报 348
            params["keyword"] = keyword
        d = _get("/place/v1/search/", params, key)
        data = d.get("data") or []
        if not data:
            break
        page_keys = {(it.get("title"), it.get("address")) for it in data}
        if page_keys and page_keys <= seen_keys:
            break
        seen_keys |= page_keys
        for it in data:
            loc = it.get("location") or {}
            out.append({
                "name": (it.get("title") or "").strip(),
                "address": (it.get("address") or "").strip(),
                "phone": (it.get("tel") or "").strip(),
                "cat": (it.get("category") or "").strip(),
                "lat": loc.get("lat"),
                "lng": loc.get("lng"),
                "dist": it.get("_distance"),
            })
        if len(data) < 20:
            break
    return out


# ---------------- 门店/非门店判断 ----------------
# 先黑名单（宁可错杀），再白名单（只留推广可能用得上的店）
CAT_BLACK = (
    "招聘", "求职", "人力资源", "房产", "小区", "住宅", "商务楼", "写字楼", "楼宇",
    "机关", "政府", "团体", "协会", "学校", "幼儿园", "小学", "中学", "大学",
    "教育", "培训", "医院", "诊所", "卫生", "疾控", "血站",
    "公交", "地铁", "停车场", "充电", "加油", "加气", "换电",
    "快递", "驿站", "邮局", "速递", "物流", "仓储",
    "公寓", "宿舍", "墓地", "陵园", "公园", "景区", "景点",
    "银行", "保险", "证券", "基金", "信用社", "ATM",
    "电信", "移动", "联通", "营业厅", "市政", "公厕", "体育", "球馆", "游泳", "福利", "养老", "殡葬", "墓",
)
NAME_BLACK = (
    "换电", "充电", "快递柜", "驿站", "招聘", "公寓", "中介", "停车场",
    "公交站", "加气站", "加油站", "充电站", "公厕", "银行", "营业厅",
    "学院", "大学", "学校", "中学", "小学", "幼儿园", "体育馆", "体育场", "游泳馆", "球场",
)
CAT_WHITE = (
    "美食", "餐饮", "小吃", "烧烤", "火锅", "面馆", "快餐", "咖啡", "茶饮",
    "甜品", "蛋糕", "酒吧",
    "购物", "超市", "便利店", "商场", "服装", "鞋", "箱包", "母婴", "药店",
    "药房", "烟酒", "茶叶", "眼镜", "手机", "数码", "电脑", "五金", "建材",
    "家居", "家装", "花店", "书店", "文具", "宠物", "珠宝", "化妆品", "美妆",
    "生活服务", "美容", "美发", "美甲", "美睫", "按摩", "足疗", "养生",
    "洗衣", "干洗", "摄影", "冲印", "打印", "维修", "开锁", "家政",
    "汽车", "洗车", "养护",
    "休闲娱乐", "网吧", "网咖", "棋牌", "健身", "台球", "KTV", "电影", "运动",
    "酒店", "宾馆", "民宿",
)



def _on_street(addr, street):
    """地址是否属于这条街：全称命中，或去掉“路/街/道”后的地名命中（≥3 字）。"""
    a = addr or ""
    if not street:
        return False
    if street in a:
        return True
    base = street
    for suf in ("大街", "街道", "路", "街", "道"):
        if base.endswith(suf):
            base = base[: -len(suf)]
            break
    return len(base) >= 3 and base in a


def is_shop(cat, name=""):
    """是不是一个值得地推的门店（不是小区/机关/充电站/快递柜/公寓…）"""
    c = cat or ""
    n = name or ""
    if any(b in n for b in NAME_BLACK):
        return False
    # 名字本身就是小店的，即使类目是「邮局速递」也算（兔喜驿站、菜鸟驿站、快递超市…）
    if any(w in n for w in ("驿站", "超市", "便利店", "百货", "副食", "烟酒", "水果店", "打印", "图文")):
        return True
    if not c:
        # 关键词搜出来的 POI 有时没有 category，用名字兜底：
        # 明显不是门店的词排掉，其余当门店（宁可多给，也别漏）。
        if any(w in n for w in ("小区", "公寓", "学校", "学院", "医院", "银行", "政府", "委员会",
                                "公交站", "地铁站", "停车场", "充电站", "快递柜", "公厕", "公园")):
            return False
        return True
    if any(b in c for b in CAT_BLACK):
        return False
    return any(w in c for w in CAT_WHITE)


def _brand(name):
    """品牌名：去掉括号分店后缀，取前缀，用于同店去重"""
    n = (name or "").strip()
    for ch in ("(", "（", "·", "-", "—"):
        i = n.find(ch)
        if i > 0:
            n = n[:i]
    return n.strip()


def _dedupe(rows):
    seen = {}
    out = []
    for r in rows:
        addr = (r.get("address") or "").strip()
        # 用门牌段（地址尾部）+ 品牌做键：地址前 40 字往往是「省市区街道」，
        # 同一条街上几十家店会撞在一起，被误判成同一家。
        key = (addr[-30:], _brand(r.get("name") or "")[:8])
        if key in seen:
            # 同地址同品牌：保留字段更全的那条
            old = seen[key]
            if len(r.get("name") or "") > len(old.get("name") or ""):
                out[out.index(old)] = r
                seen[key] = r
            continue
        seen[key] = r
        out.append(r)
    return out


def street_gate(street, city="青岛", key="", district=""):
    """街道校验：这条街在地图库里到底存不存在。
    腾讯地理编码对胡写的街道会退回「城市」级别（level 1、title=城市名），
    据此拦住「不存在的街道xyz」这类输入，避免后面白跑搜索。
    街道中心坐标缓存 30 天，减少地理编码次数。"""
    if not key:
        raise POIError("NO_TENCENT_KEY")
    ck = "%s|%s|%s" % (city, district, street)
    cc = _center_cache_read()
    hit = cc.get(ck)
    if hit and time.time() - float(hit.get("ts") or 0) < CENTER_TTL:
        return dict(hit.get("gate") or {}, cached=True)
    full = street if (district and district in street) else (city + district + street)
    g = _street_by_sugg(street, city, key)
    if g:
        cc[ck] = {"ts": time.time(), "gate": g}
        _center_cache_write(cc)
        return g
    try:
        d = _get("/geocoder/v1/", {"address": full, "region": city}, GEO_KEY or key, kind="geo")
    except POIError as e:
        gate = {"ok": False, "reason": "定位这条街失败：" + str(e)[:40], "title": street, "level": 0}
        return gate
    res = d.get("result") or {}
    loc = res.get("location") or {}
    title = (res.get("title") or "").strip()
    level = int(res.get("level") or 0)
    rel = int(res.get("reliability") or 0)
    if not loc:
        gate = {"ok": False, "reason": "地图库没有这个地点", "title": title, "level": level}
    elif level <= 2 or title in (city, ""):
        gate = {"ok": False, "reason": "地图库只能定位到城市，找不到这条街", "title": title, "level": level}
    elif "市" not in title and len(street) >= 3 and street not in title and level <= 4:
        gate = {"ok": False, "reason": "定位结果和输入的街道对不上", "title": title, "level": level}
    else:
        gate = {"ok": True, "lat": float(loc["lat"]), "lng": float(loc["lng"]),
                "title": title, "level": level, "reliability": rel}
    cc[ck] = {"ts": time.time(), "gate": gate}
    _center_cache_write(cc)
    return gate



def _street_by_sugg(street, city, key):
    """地理编码用不了时，用关键词提示（sugg）反查这条路的位置。"""
    try:
        d = _get("/place/v1/suggestion", {"keyword": street, "region": city, "page_size": 10},
                 key, kind="sugg")
    except Exception:
        return None
    for r in (d.get("data") or []):
        title = (r.get("title") or "").strip()
        loc = r.get("location") or {}
        if not loc:
            continue
        if street and street in title:
            try:
                return {"ok": True, "lat": float(loc["lat"]), "lng": float(loc["lng"]),
                        "title": title, "level": 7, "reliability": 7, "via": "sugg"}
            except Exception:
                continue
    return None


def _haversine(lat1, lng1, lat2, lng2):
    import math
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _norm_sugg(r, lat, lng):
    loc = r.get("location") or {}
    try:
        d = int(_haversine(lat, lng, float(loc.get("lat")), float(loc.get("lng"))))
    except Exception:
        d = None
    return {"name": (r.get("title") or "").strip(),
            "address": r.get("address") or "",
            "phone": "",
            "cat": r.get("category") or "",
            "dist": d,
            "source": "腾讯地图·关键词"}


def search_by_suggestion(street, city="青岛", key="", max_pages=5, district="",
                         radius=1200, with_meta=False):
    """免配额兜底：用「关键词输入提示」按街道名枚举 POI（6000 次/日，不占地点搜索的 200）。

    返回结构与 search_all 对齐：name/address/phone/cat/dist/tier/source。
    """
    if not key:
        raise POIError("NO_TENCENT_KEY")
    gate = street_gate(street, city, key, district=district)
    if not gate["ok"]:
        raise POIError("STREET_NOT_FOUND:" + gate.get("reason", ""))
    lat, lng = gate["lat"], gate["lng"]
    rows = []
    for pi in range(1, max_pages + 1):
        d = _get("/place/v1/suggestion/",
                 {"keyword": street, "region": city, "region_fix": 0,
                  "page_size": 20, "page_index": pi},
                 key, kind="sugg")
        data = d.get("data") or []
        for r in data:
            rows.append(_norm_sugg(r, lat, lng))
        if len(data) < 20:
            break
    keep = []
    for r in rows:
        addr = r.get("address") or ""
        dist = r.get("dist")
        on = _on_street(addr, street)
        if not on:
            continue
        if not is_shop(r.get("cat"), r.get("name")):
            continue
        r["tier"] = "street"
        keep.append(r)
    keep = _dedupe(keep)
    keep.sort(key=lambda x: (0 if x.get("tier") == "street" else 1, x.get("dist") or 9999))
    meta = {"total": len(keep),
            "street": sum(1 for r in keep if r.get("tier") == "street"),
            "near": sum(1 for r in keep if r.get("tier") == "near"),
            "source": "sugg"}
    return (keep, meta) if with_meta else keep


def _exhausted_read():
    d = _usage()
    return d.get("exhausted") or {}


def mark_exhausted(key):
    """把某个 Key 记为今天已用尽（下次直接跳过，换下一把）。"""
    try:
        d = _usage()
        ex = d.get("exhausted") or {}
        ex[(key or "")[-6:]] = _today()
        d["exhausted"] = ex
        with open(USAGE_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def key_usable(key):
    if not key:
        return False
    ex = _exhausted_read()
    return ex.get((key or "")[-6:]) != _today()


def pick_keys(*keys):
    out = []
    for k in keys:
        k = (k or "").strip()
        if k and k not in out:
            out.append(k)
    return [k for k in out if key_usable(k)] or out


def place(keyword, city="青岛", key="", page_size=10, page_index=1):
    """按名称搜 POI（免费额度，同 place/search 接口），用于「查单店」。"""
    d = _get("/place/v1/search/", {
        "keyword": keyword,
        "boundary": "region(%s,0)" % city,
        "page_size": page_size,
        "page_index": page_index,
    }, key)
    out = []
    for it in (d.get("data") or []):
        loc = it.get("location") or {}
        out.append({
            "name": (it.get("title") or "").strip(),
            "address": (it.get("address") or "").strip(),
            "phone": (it.get("tel") or "").strip(),
            "cat": (it.get("category") or "").strip(),
            "lat": loc.get("lat"),
            "lng": loc.get("lng"),
        })
    return out


def search_all(street, city="青岛", key="", radius=1500, pages=10, with_meta=False, district="", keys=None):
    """街道全量：以街道中心点无关键词拉周边 POI，过滤非门店。
    同街判断 = 地址含街道名 或 距离中心 ≤600m。
    keys 可传多把 Key：某把撞日限自动换下一把；全部用尽抛 ALL_KEYS_EXHAUSTED。
    返回 (rows, meta)；meta = {total, street, near}."""
    try_keys = [k for k in (keys or []) if k] or ([key] if key else [])
    if not try_keys:
        raise POIError("NO_TENCENT_KEY")
    ck = "mp2|%s|%s|%s|%s|%s" % (city, district, street, radius, pages)
    cache = _cache_read()
    hit = cache.get(ck)
    if hit and (time.time() - hit.get("at", 0) < CACHE_TTL):
        meta = dict(hit.get("meta") or {})
        meta["cached"] = True
        rows = hit.get("rows") or []
        return (rows, meta) if with_meta else rows
    gate = None
    for k in try_keys:
        if not key_usable(k):
            continue
        try:
            gate = street_gate(street, city, k, district)
            break
        except POIError as e:
            if "每日调用量" in str(e):
                mark_exhausted(k)
                continue
            raise
    if gate is None:
        raise POIError("ALL_KEYS_EXHAUSTED")
    if not gate["ok"]:
        raise POIError("STREET_NOT_FOUND:" + gate.get("reason", ""))
    lat, lng = gate["lat"], gate["lng"]
    raw, used = None, None
    for k in try_keys:
        if not key_usable(k):
            continue
        try:
            # 两路合并：① 街道中心周边（按距离） ② 关键词「街道名」（按相关度）
            # 腾讯单次查询最多回 200 条，单路会漏，两路并集覆盖更全。
            raw = nearby("", lat, lng, k, radius=radius, pages=pages)
            kw_rows = []
            for page in range(1, pages + 1):
                d = _get("/place/v1/search/", {
                    "keyword": street,
                    "boundary": "region(%s,0)" % city,
                    "page_size": 20,
                    "page_index": page,
                }, k)
                data = d.get("data") or []
                if not data:
                    break
                new = 0
                have = {(r.get("name"), r.get("address")) for r in raw + kw_rows}
                for it in data:
                    nm = (it.get("title") or "").strip()
                    ad = (it.get("address") or "").strip()
                    if (nm, ad) in have:
                        continue
                    loc = it.get("location") or {}
                    kw_rows.append({"name": nm, "address": ad, "phone": (it.get("tel") or "").strip(),
                                    "cat": (it.get("category") or "").strip(),
                                    "lat": loc.get("lat"), "lng": loc.get("lng")})
                    new += 1
                if not new:
                    break
            # 沿街多点补扫：用「已在街」的 POI 坐标找街道两端，各再扫一次
            extra = []
            pts = []
            for r0 in (raw + kw_rows):
                if not _on_street(r0.get("address") or "", street):
                    continue
                try:
                    float(r0.get("lat")); float(r0.get("lng"))
                except Exception:
                    continue
                pts.append(r0)
            if len(pts) >= 8 and key_usable(k):
                try:
                    lats = [float(x["lat"]) for x in pts]
                    lngs = [float(x["lng"]) for x in pts]
                    use_lat = (max(lats) - min(lats)) >= (max(lngs) - min(lngs))
                    base = sorted(pts, key=lambda x: float(x["lat"] if use_lat else x["lng"]))
                    for q in (0.25, 0.75):
                        c = base[int(len(base) * q)]
                        if not key_usable(k):
                            break
                        try:
                            extra += nearby("", float(c["lat"]), float(c["lng"]), k,
                                            radius=radius, pages=pages)
                        except POIError as e3:
                            if "每日调用量" in str(e3):
                                mark_exhausted(k)
                            break
                except Exception:
                    extra = []
            raw = raw + kw_rows + extra
            used = k
            break
        except POIError as e:
            if "每日调用量" in str(e):
                mark_exhausted(k)
                continue
            raise
    if raw is None:
        raise POIError("ALL_KEYS_EXHAUSTED")
    keep = []
    for r in raw:
        addr = r.get("address") or ""
        dist = r.get("dist")
        try:
            dist_i = int(dist)
        except Exception:
            dist_i = 9999
        on_street = _on_street(addr, street) or (not addr and _on_street(r.get("name") or "", street))
        if not on_street:
            continue
        # 同区校验：青岛不止一条「香江路/五台山路」，地址写了别的区就丢掉
        if district and district not in addr and ("区" in addr or "市" in addr):
            continue
        if not is_shop(r.get("cat"), r.get("name")):
            continue
        r["tier"] = "street"
        keep.append(r)
    keep = _dedupe(keep)
    keep.sort(key=lambda x: (0 if x.get("tier") == "street" else 1,
                             x.get("dist") if isinstance(x.get("dist"), (int, float)) else 9999))
    for r in keep:
        r["source"] = "腾讯地图"
    meta = {"total": len(keep),
            "street": sum(1 for r in keep if r.get("tier") == "street"),
            "near": sum(1 for r in keep if r.get("tier") == "near")}
    cache[ck] = {"at": time.time(), "rows": keep, "meta": meta}
    _cache_write(cache)
    return (keep, meta) if with_meta else keep


def search_street(street, keyword, city="青岛", key="", radius=1500, pages=2, district="", keys=None):
    """街道 + 业态 → 真实门店列表（同街＝地址含街道名 或 距离 ≤600m）
    keys 可传多把：某把撞日限自动换下一把。"""
    try_keys = [k for k in (keys or []) if k] or ([key] if key else [])
    if not try_keys:
        raise POIError("NO_TENCENT_KEY")
    g = None
    for k in try_keys:
        if not key_usable(k):
            continue
        try:
            g = street_gate(street, city, k, district)
            break
        except POIError as e:
            if "每日调用量" in str(e):
                mark_exhausted(k)
                continue
            raise
    if g is None:
        raise POIError("ALL_KEYS_EXHAUSTED")
    if not g.get("ok"):
        raise POIError("STREET_NOT_FOUND:" + str(g.get("reason") or "地图库找不到这条街"))
    lat, lng = float(g["lat"]), float(g["lng"])
    rows = None
    for k in try_keys:
        if not key_usable(k):
            continue
        try:
            rows = nearby(keyword, lat, lng, k, radius=radius, pages=pages)
            break
        except POIError as e:
            if "每日调用量" in str(e):
                mark_exhausted(k)
                continue
            raise
    if rows is None:
        raise POIError("ALL_KEYS_EXHAUSTED")
    keep = []
    for r in rows:
        addr = r.get("address") or ""
        dist = r.get("dist")
        try:
            dist_i = int(dist)
        except Exception:
            dist_i = 9999
        if not ((street and street in addr) or dist_i <= 600):
            continue
        if not is_shop(r.get("cat"), r.get("name")):
            continue
        r["tier"] = "street" if (street in addr or dist_i <= 300) else "near"
        keep.append(r)
    keep = _dedupe(keep)
    for r in keep:
        r["source"] = "腾讯地图"
    return keep


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print("用法: py -3.11 poi_tencent.py <街道> <业态> [city]")
        sys.exit(1)
    k = ""
    try:
        with open("config.json", encoding="utf-8") as f:
            k = (json.load(f).get("tencent_key") or "").strip()
    except Exception:
        pass
    if not k:
        print("config.json 里还没有 tencent_key")
        sys.exit(2)
    st, kw = sys.argv[1], sys.argv[2]
    c = sys.argv[3] if len(sys.argv) > 3 else "青岛"
    for r in search_street(st, kw, c, k):
        print(r["name"], "|", r["address"], "|", r["phone"], "|", r["dist"])
