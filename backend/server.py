# -*- coding: utf-8 -*-
"""
抖音找店 · 后台服务
前台只发店名/街道，后台查抖音门店，返回结果。Key 存服务端，前台不接触。

数据源可切换，config.json 里 source:
  "jzl"    极致了数据（注册送免费额度，有门店/团购接口，文档登录后可见）
  "douyin" 抖音开放平台官方 POI 接口（免费，要企业资质）

切换只需改 config.json 的 source 和对应 Key，前台不用动。
"""
import os
import json
import re
import time
import urllib.request
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import doubao_locate as dl
except Exception:
    dl = None

try:
    import baidu_signal as bs
except Exception:
    bs = None

try:
    import toutiao_signal as ts
except Exception:
    ts = None

try:
    import signal_pool as sp
except Exception:
    sp = None

try:
    import area_scan as asc
except Exception:
    asc = None

# 地图 POI：腾讯（填了 key 就优先）+ 360（零 Key 兜底）
try:
    import poi_tencent
except Exception:
    poi_tencent = None
try:
    import poi_free
except Exception:
    poi_free = None

BASE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("PORT", "3000"))
CFG = os.path.join(BASE, "config.json")

# 抖音官方
TOKEN_URL = "https://open.douyin.com/oauth/client_token/"
POI_URL = "https://open.douyin.com/poi/search/keyword/"
# 极致了（占位，拿到文档后填真实地址）
JZL_API = ""  # 例：https://api.jzl.com/xxx
# DataXAPI（国内，按店名查抖音账号 + 账号信号）
DX_BASE = "https://api.dataxapi.com/v1/douyin"

_token = {"v": "", "exp": 0}
_geo_cache = {}  # 地址 → "lng,lat"，服务进程内缓存，省高德调用


def geocode(addr, city=""):
    """地址 → 高德坐标 "lng,lat"。没配 Key 返回 NO_KEY；失败抛异常。"""
    cfg = load_cfg()
    key = (cfg.get("amap_key") or "").strip()
    if not key:
        raise RuntimeError("NO_AMAP_KEY")
    a = " ".join(str(addr or "").split()).strip()
    if not a:
        raise RuntimeError("EMPTY_ADDR")
    ck = city + "|" + a
    if ck in _geo_cache:
        return _geo_cache[ck]
    q = urllib.parse.urlencode({"key": key, "address": a, "city": city})
    url = "https://restapi.amap.com/v3/geocode/geo?" + q
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=8) as r:
        d = json.loads(r.read().decode("utf-8"))
    gs = ((d.get("geocodes") or []) or [])
    loc = (gs[0].get("location") or "").strip() if gs and isinstance(gs[0], dict) else ""
    if not loc or "," not in loc:
        raise RuntimeError("GEO_EMPTY")
    _geo_cache[ck] = loc
    return loc


def load_cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def http_json(url, body=None, headers=None, method=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    h = {"Content-Type": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


# ---------- 抖音官方 ----------
def dy_token(cfg):
    if _token["v"] and time.time() < _token["exp"]:
        return _token["v"]
    d = http_json(TOKEN_URL, {
        "client_key": cfg.get("client_key", ""),
        "client_secret": cfg.get("client_secret", ""),
        "grant_type": "client_credential",
    })
    tk = (d.get("data") or {}).get("access_token")
    if not tk:
        raise RuntimeError((d.get("description") or "token失败")[:80])
    _token["v"] = tk
    _token["exp"] = time.time() + int(d.get("expires_in", 7200)) - 300
    return tk


def search_douyin(kw, city):
    cfg = load_cfg()
    if not cfg.get("client_key") or not cfg.get("client_secret"):
        raise RuntimeError("NO_KEY")
    tk = dy_token(cfg)
    q = urllib.parse.urlencode({"keyword": kw, "city": city, "cursor": 0, "count": 20})
    d = http_json(POI_URL + "?" + q, headers={"access-token": tk})
    pois = (d.get("data") or {}).get("pois", [])
    return [{"name": p.get("poi_name", ""), "addr": p.get("address", ""),
             "district": p.get("district", ""), "poi_id": p.get("poi_id", "")} for p in pois]


# ---------- DataXAPI ----------
def dx_get(path, params, cfg):
    import urllib.parse as up
    key = cfg.get("dataxapi_key", "")
    if not key:
        raise RuntimeError("NO_KEY")
    url = DX_BASE + path + "?" + up.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def core_name(name):
    """去掉分店后缀，取品牌主名，用于宽松匹配"""
    import re
    s = re.split(r"[（(]", name or "")[0]
    s = re.sub(r"(店|分店|店铺)$", "", s)
    return s.strip()


def match_score(shop, acct):
    """店名 vs 抖音账号名 匹配打分，>=阈值才算同一个店"""
    import re
    a = re.sub(r"\s+", "", core_name(shop))
    b = re.sub(r"\s+", "", acct)
    if not a or not b:
        return 0
    if a == b:
        return 100
    if a in b or b in a:
        return 80
    # 逐字重合率
    common = sum(1 for ch in a if ch in b)
    return int(common / max(len(a), len(b)) * 100)


def search_dataxapi(kw, city):
    cfg = load_cfg()
    # 1) 按关键词搜抖音账号
    d = dx_get("/users/search", {"query": kw}, cfg)
    items = (d.get("data") or {}).get("items", []) or []
    if not items:
        return []
    rows = []
    for it in items[:8]:
        name = it.get("name", "")
        sec = it.get("id", "")
        score = match_score(kw, name)
        if score < 60:
            continue
        # 2) 拉账号详情，看有没有商品橱窗/企业号（团购/投流信号）
        shop_flag = False
        biz_flag = False
        try:
            det = dx_get("/users/get", {"sec_uid": sec, "view": "full"}, cfg)
            ext = (((det.get("data") or {}).get("item") or {}).get("ext")) or {}
            shop_flag = bool(ext.get("has_shop"))
            biz_flag = bool(ext.get("is_business"))
        except Exception:
            pass
        rows.append({
            "name": name,
            "url": it.get("url", ""),
            "followers": (it.get("metrics") or {}).get("followers", 0),
            "shop": shop_flag,
            "biz": biz_flag,
            "score": score,
        })
    return rows


# ---------- 组合：先定位门店，再查抖音信号 ----------
def pick_best(cands, street="", name=""):
    """优先取分店名/街道命中的那家，避免同名店串店"""
    if not cands:
        return {}
    m = re.search(r"[（(]([^）)]*)[）)]", name or "")
    branch = re.sub(r"(店|分店)$", "", m.group(1)) if m else ""
    kw = branch[:4] if branch else ""
    if kw:
        for c in cands:
            if kw in (c.get("title", "") + c.get("name", "") + c.get("address", "")):
                return c
    if street:
        for c in cands:
            if street in (c.get("address") or ""):
                return c
    return cands[0]


def check_store(name, street="", city="青岛"):
    cfg = load_cfg()
    cands = []
    locate_err = ""
    if dl:
        try:
            cands = dl.locate(name, street, city, cfg.get("doubao_search_key", ""))
        except Exception as e:
            locate_err = str(e)[:100]
    best = pick_best(cands, street, name)

    accts = []
    dx_err = ""
    try:
        q = ((best.get("name") or name) + " " + street).strip()
        accts = search_dataxapi(q, city)
    except Exception as e:
        dx_err = str(e)[:100]

    ranked = []
    for a in accts:
        nm = a.get("name", "")
        bonus = 0
        if street and street in nm:
            bonus += 25
        if city and city in nm:
            bonus += 10
        a["match"] = min(100, int(a.get("score", 0)) + bonus)
        if a["match"] >= 70:
            ranked.append(a)

    # 抖音信号池：头条 + 百度双源互补，全挂才退回 360
    sig = {"dy": False, "group": False, "mt": False, "evidence": [], "query": "", "degraded": True}
    if sp:
        try:
            sig = sp.analyze(name, street, city)
            if sig.get("blocked"):
                raise RuntimeError("BLOCKED")
        except Exception:
            sig = {"dy": False, "group": False, "mt": False, "evidence": [], "query": "", "degraded": True}
            if bs:
                try:
                    sig = bs.analyze(name, street, city)
                except Exception:
                    pass

    dy = bool(ranked) or sig.get("dy")
    group = sig.get("group") or any(a.get("shop") or a.get("biz") for a in ranked)
    mt = sig.get("mt") or bool(re.search(
        r"美团|大众点评|点评|优惠券",
        " ".join((c.get("title", "") + c.get("address", "")) for c in cands),
    ))

    if dy:
        tags = []
        if group:
            tags.append("团购")
        if ranked and any(a.get("shop") or a.get("biz") for a in ranked):
            tags.append("橱窗/企业号")
        rank = "重点跑"
        reason = "有抖音账号" + ("（" + "、".join(tags) + "）" if tags else "") + " · 公开搜索命中"
    elif mt:
        rank, reason = "可以跑", "有美团/点评团购，没查到抖音账号"
    elif sig.get("degraded"):
        rank, reason = "未核", "信号源暂时取不到数据，稍后重试"
    elif not best and not sig.get("evidence"):
        rank, reason = "未核", "没定位到真实门店，换个街道再试"
    else:
        rank, reason = "不建议", "抖音和团购都没查到"

    return {
        "ok": True,
        "name": name, "street": street, "city": city,
        "store": best, "candidates": cands,
        "accounts": ranked,
        "signal": sig,
        "rank": rank, "reason": reason,
        "dy_signal": dy, "group_signal": group, "mt_signal": mt,
        "locate_err": locate_err, "dx_err": dx_err,
    }


def _signal_one(s, area, city):
    sig = {"dy": False, "group": False, "mt": False, "evidence": [], "degraded": True}
    if sp:
        try:
            sig = sp.analyze(s["name"], area, city, gap=0, parallel=False)
            if sig.get("blocked"):
                raise RuntimeError("BLOCKED")
        except Exception:
            sig = {"dy": False, "group": False, "mt": False, "evidence": [], "degraded": True}
            if bs:
                try:
                    sig = bs.analyze(s["name"], area, city, gap=0)
                except Exception:
                    pass
    dy = sig.get("dy")
    group = sig.get("group")
    mt = sig.get("mt")
    if sig.get("blocked") or sig.get("degraded"):
        rank = "未核"
    else:
        rank = "重点跑" if dy else ("可以跑" if mt else "不建议")
    return {
        "name": s["name"],
        "address": s["address"],
        "addr_rough": bool(s.get("addr_rough", False)),
        "addr_offstreet": bool(area and s.get("address") and area not in s["address"]),
        "phone": s.get("phone", ""),
        "source": s.get("source", ""),
        "cat": s.get("cat", ""),
        "rank": rank,
        "dy": dy, "group": group, "mt": mt,
        "degraded": bool(sig.get("degraded")),
        "evidence": sig.get("evidence", [])[:3],
    }


SIG_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_signal_cache.json")
SIG_CACHE_TTL = 24 * 3600


def _sigc_load():
    try:
        with open(SIG_CACHE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _sigc_save(cache):
    try:
        with open(SIG_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    except Exception:
        pass


def _signals(shops, area, city):
    """并发查抖音信号（6 路），结果按 (店名, 街道, 城市) 缓存 24 小时"""
    cache = _sigc_load()
    now = time.time()
    out = [None] * len(shops)
    todo = []
    for i, s in enumerate(shops):
        k = "%s|%s|%s" % (s["name"], area, city)
        hit = cache.get(k)
        if hit and now - float(hit.get("ts") or 0) < SIG_CACHE_TTL:
            out[i] = hit.get("r")
        else:
            todo.append((i, s))
    if todo:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=6) as ex:
            res = list(ex.map(lambda p: _signal_one(p[1], area, city), todo))
        for (i, s), r in zip(todo, res):
            out[i] = r
            cache["%s|%s|%s" % (s["name"], area, city)] = {"ts": time.time(), "r": r}
        _sigc_save(cache)
    return out


POI_SYNONYMS = {
    "五金店": ["五金店", "五金", "五金建材", "建材", "水暖"],
    "服装店": ["服装店", "服装", "女装", "男装", "童装"],
    "便利店": ["便利店", "超市", "小卖部", "生鲜超市"],
    "超市": ["超市", "便利店", "生鲜超市", "菜市场"],
    "美甲店": ["美甲", "美甲店", "美睫", "美甲美睫"],
    "理发店": ["理发", "美发", "造型", "剪发"],
    "水果店": ["水果", "水果店", "生鲜", "果品"],
    "药店": ["药店", "药房", "药业", "大药房", "药"],
    "母婴店": ["母婴", "母婴店", "孕婴", "奶粉"],
    "餐饮": ["餐厅", "饭店", "小吃", "火锅", "烧烤"],
    "饭店": ["饭店", "餐厅", "餐馆", "家常菜", "小炒"],
    "早餐": ["早餐", "包子", "早点", "油条", "粥"],
    "面馆": ["面馆", "拉面", "牛肉面", "刀削面", "米线"],
    "烧烤": ["烧烤", "烤肉", "串", "烤串"],
    "火锅": ["火锅", "涮肉", "麻辣烫", "串串"],
    "快递": ["快递", "驿站", "菜鸟驿站", "快递点"],
    "洗衣": ["洗衣", "干洗", "洗护", "洗衣店"],
    "宠物": ["宠物", "宠物店", "宠物医院", "宠物用品"],
    "汽修": ["汽修", "汽车维修", "轮胎", "汽车美容"],
    "手机": ["手机", "手机店", "通讯", "手机维修"],
    "眼镜": ["眼镜", "眼镜店", "配镜"],
    "烟酒": ["烟酒", "名烟名酒", "烟酒超市", "烟酒店"],
    "建材": ["建材", "五金", "瓷砖", "门窗", "卫浴"],
}
POI_ALIAS = {"五金": "五金店", "服装": "服装店", "美甲": "美甲店", "理发": "理发店",
             "水果": "水果店", "药房": "药店", "便利店超市": "便利店"}


# 细分业态 → 关键词（地图 category 与店名兜底共用，顺序=优先级，细的在前）
CAT_KEYWORDS = [
    ("火锅", ("火锅", "涮肉", "麻辣烫", "串串")),
    ("烧烤", ("烧烤", "烤肉", "烤串", "炸串")),
    ("小吃快餐", ("小吃", "快餐", "面馆", "水饺", "包子", "煎饼", "米线", "粥", "炸", "卤", "酱", "熏", "豆腐")),
    ("海鲜", ("海鲜", "鱼", "虾", "蟹")),
    ("冷饮甜品", ("冷饮", "冰淇淋", "奶茶", "甜品")),
    ("面包甜点", ("面包", "甜点", "蛋糕", "烘焙")),
    ("咖啡茶饮", ("咖啡", "茶馆", "茶饮")),
    ("中餐", ("中餐", "鲁菜", "家常菜", "炒菜", "饭店", "餐厅", "餐馆", "菜馆", "酒楼", "特色中餐", "清真")),
    ("其他餐饮", ("美食", "餐饮", "食品", "食堂", "饮食")),
    ("美甲", ("美甲", "美睫")),
    ("美容SPA", ("美容SPA", "SPA", "美体", "美容院")),
    ("美发", ("美发", "理发", "剪发", "造型", "发廊")),
    ("按摩足疗", ("按摩", "足疗", "推拿", "洗浴")),
    ("汽车维修", ("汽车维修", "汽修", "轮胎")),
    ("汽车养护", ("汽车养护", "洗车", "汽车美容", "汽车配件")),
    ("家政维修", ("家政", "家电维修", "开锁", "搬家", "保洁", "月嫂", "水电维修")),
    ("摄影", ("摄影", "冲印", "照相")),
    ("宠物", ("宠物",)),
    ("快递物流", ("快递", "物流", "速递", "邮局", "驿站")),
    ("其他生活服务", ("生活服务", "干洗", "洗衣")),
    ("超市", ("超市",)),
    ("便利店", ("便利店", "便利")),
    ("烟酒专卖", ("烟酒",)),
    ("服装鞋包", ("服装", "服饰", "鞋", "箱包")),
    ("母婴儿童", ("母婴", "孕婴", "儿童")),
    ("数码家电", ("数码", "家电", "手机", "通讯")),
    ("眼镜店", ("眼镜", "配镜")),
    ("文具", ("文具", "文化用品")),
    ("农贸市场", ("农贸市场", "菜市场", "生鲜", "水果")),
    ("五金建材", ("五金", "建材", "家具", "瓷砖", "门窗", "卫浴")),
    ("其他零售", ("购物", "商店", "商行", "百货")),
    ("药店", ("药店", "药房", "药业", "大药房")),
    ("诊所医院", ("医院", "诊所", "专科", "门诊", "医疗保健")),
]


def _match_cat(text):
    for cat, kws in CAT_KEYWORDS:
        if any(k in text for k in kws):
            return cat
    return ""


def norm_cat(category):
    """地图 category（如 美食:火锅）→ 细分业态；认不出返回空串由店名兜底"""
    return _match_cat((category or "").strip())


def guess_cat_by_name(n):
    """地图分类认不出时，按店名兜底细分（与前端 guessCat 同规则）"""
    return _match_cat(n or "") or "其他服务"


def poi_variants(keyword):
    """一个业态词 → 几个同义词，提高地图库召回（360 的召回很窄）"""
    k = (keyword or "").strip()
    if not k:
        return []
    k = POI_ALIAS.get(k, k)
    out = []
    for v in [k] + POI_SYNONYMS.get(k, []):
        if v and v not in out:
            out.append(v)
    if k.endswith("店") and len(k) > 2 and k[:-1] not in out:
        out.append(k[:-1])
    return out[:5]


POI_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_poi_cache.json")
POI_CACHE_TTL = 24 * 3600


def _cache_load():
    try:
        with open(POI_CACHE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _cache_save(cache):
    try:
        with open(POI_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    except Exception:
        pass


def poi_lookup(area, keyword, city):
    """街道 + 业态 → 地图 POI。返回 (rows, source, ok, cached)

    ok=True 表示地图库这条路走通了（0 家也算走通，说明确实没收录/没有）；
    ok=False 表示抓取失败，调用方可退回豆包。
    """
    cfg = load_cfg()
    key = (cfg.get("tencent_key") or "").strip()
    try:
        radius = int(cfg.get("poi_radius") or 1200)
    except Exception:
        radius = 1200
    ckey = "%s|%s|%s" % (city, area, keyword)
    cache = _cache_load()
    hit = cache.get(ckey)
    if hit and time.time() - float(hit.get("ts") or 0) < POI_CACHE_TTL:
        return hit.get("rows") or [], hit.get("src") or "", True, True

    src, rows = "", []
    if poi_tencent and key:
        try:
            for kw in poi_variants(keyword):
                rows += poi_tencent.search_street(area, kw, city, key, radius=radius)
            src = "腾讯地图"
        except Exception:
            rows = []
    if not rows and poi_free:
        try:
            ok = False
            for kw in poi_variants(keyword):
                try:
                    part, meta = poi_free.search_street(area, kw, city, radius=radius, with_meta=True)
                    ok = ok or bool(meta.get("ok"))
                except Exception:
                    part = []
                rows += part
            if not ok:
                return [], "", False, False
            src = "360地图"
        except Exception:
            return [], "", False, False
    if not src:
        return [], "", False, False

    seen, uniq = set(), []
    for r in rows:
        if r["name"] in seen:
            continue
        seen.add(r["name"])
        uniq.append(r)
    uniq.sort(key=lambda r: (r.get("dist") is None, r.get("dist") or 0))
    # 地图原始 category 归一化成页面 4 类，认不出再用店名兜底
    for r in uniq:
        r["cat"] = norm_cat(r.get("cat")) or guess_cat_by_name(r.get("name", ""))
    cache[ckey] = {"ts": time.time(), "src": src, "rows": uniq[:20]}
    _cache_save(cache)
    return uniq[:20], src, True, False


LAST_NOTE = ""


def scan_area(area, city="青岛", keyword=""):
    """按街道/商圈挖店；keyword 非空时先走地图 POI（准），没 key/失败再走豆包"""
    global LAST_NOTE
    LAST_NOTE = ""
    if not asc:
        return []
    cfg = load_cfg()
    # 指定业态时：地图 POI 才是权威数据源，豆包只会按网页关键词瞎猜
    if keyword and area:
        prows, src, ok, cached = poi_lookup(area, keyword, city)
        if prows:
            shops = [{"name": r["name"], "address": r["address"], "phone": r["phone"],
                      "cat": r["cat"], "source": r["source"]} for r in prows[:20]]
            out = _signals(shops, area, city)
            for r, s in zip(out, shops):
                r["address"] = r.get("address") or s["address"]
                r["phone"] = r.get("phone") or s["phone"]
                r["cat"] = r.get("cat") or s["cat"]
            tail = "（24 小时内缓存）" if cached else ("（免费源，覆盖不全）" if src == "360地图" else "")
            LAST_NOTE = "地图库（%s）里这条街的「%s」找到 %d 家%s，已逐家核抖音" % (src, keyword, len(shops), tail)
            return out
        if ok:
            LAST_NOTE = ("360 地图里没搜到这条街的「%s」（0 家）：可能确实没有，也可能没收录，"
                         "免费源覆盖不全，建议现场扫一眼确认" % keyword)
            return []
        LAST_NOTE = ""  # 地图库抓取失败，退回豆包，不把内部报错露给用户
    # 不填业态：地图库按街道拉全量（含无抖音的店），失败再退回豆包
    tmap_key = (cfg.get("tencent_key") or "").strip()
    if not keyword and area and poi_tencent and tmap_key:
        try:
            try:
                all_radius = int(cfg.get("poi_radius") or 1200)
            except Exception:
                all_radius = 1200
            prows = poi_tencent.search_all(area, city, tmap_key, radius=all_radius, pages=10)
            if prows:
                shops = [{"name": r["name"], "address": r["address"], "phone": r["phone"],
                          "cat": r["cat"], "source": r["source"]} for r in prows[:30]]
                out = _signals(shops, area, city)
                for r, s in zip(out, shops):
                    r["address"] = r.get("address") or s["address"]
                    r["phone"] = r.get("phone") or s["phone"]
                    r["cat"] = r.get("cat") or s["cat"]
                LAST_NOTE = "地图库（腾讯地图）里这条街收录的 %d 家门店，已逐家核抖音；没收录的店需现场扫" % len(shops)
                return out
        except Exception:
            LAST_NOTE = ""  # 退回豆包
    try:
        # with_phone=False：地址/电话后置到算完信号后只对值得跑的店补，省额度
        shops = asc.scan(area, city, cfg.get("doubao_search_key", ""), with_phone=False, keyword=keyword)
    except Exception as e:
        if dl and isinstance(e, dl.QuotaExceeded):
            return [{"name": "搜索额度已用完", "address": str(e) + "，请稍后再试或换 Key。",
                     "phone": "", "source": "", "rank": "未核", "addr_rough": False,
                     "dy": False, "group": False, "mt": False, "evidence": [], "degraded": True}]
        shops = []
    if not shops:
        # 数据源限流时给明确提示，不返回空白
        return [{
            "name": "数据源暂时限流，没挖到店",
            "address": "等几分钟再点「挖店」。多试几个街道名效果更好。",
            "phone": "", "source": "", "rank": "未核",
            "dy": False, "group": False, "mt": False, "evidence": [],
        }]
    # 头条不是 360，不会因并发被限流；6 路并发把 49 家从几分钟压到几十秒
    rows = _signals(shops, area, city)
    # 省额度：补地址/电话后置，只对值得跑的店补（重点跑+可以跑），其余标"仅街道"
    key = cfg.get("doubao_search_key", "")
    worth = [s for s, r in zip(shops, rows) if r.get("rank") in ("重点跑", "可以跑")]
    if worth:
        try:
            asc.fill_addresses(worth, area, city, key)
            asc.fill_phones(worth, area, city, key)
            for s, r in zip(shops, rows):
                if r.get("rank") in ("重点跑", "可以跑"):
                    r["address"] = s.get("address", r["address"])
                    r["addr_rough"] = bool(s.get("addr_rough", False))
                    r["phone"] = s.get("phone", r.get("phone", ""))
        except Exception:
            pass
    return rows


# ---------- 极致了 ----------
def search_jzl(kw, city):
    cfg = load_cfg()
    key = cfg.get("jzl_key", "")
    url = cfg.get("jzl_api") or JZL_API
    if not key:
        raise RuntimeError("NO_KEY")
    if not url:
        raise RuntimeError("JZL_NO_API")
    # 极致了鉴权：key 放 JSON body（已用 get_remain_money 验证）
    body = {"key": key, "verifycode": "", "keyword": kw, "city": city}
    d = http_json(url, body)
    rows = d.get("data") or d.get("rows") or []
    return [{"name": r.get("name") or r.get("poi_name") or r.get("title", ""),
             "addr": r.get("address") or r.get("addr", ""),
             "district": r.get("district", ""),
             "poi_id": r.get("poi_id", "")} for r in rows]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj, ctype="application/json; charset=utf-8"):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        # 只允许自己的托管域名同源访问，不再 CORS * 全放开
        origin = self.headers.get("Origin", "")
        if origin and (".app.workbuddy.host" in origin
                       or origin.startswith("http://127.0.0.1:3000")
                       or origin.startswith("http://localhost:3000")):
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/poi":
            p = urllib.parse.parse_qs(u.query)
            kw = (p.get("kw") or [""])[0].strip()
            cfg = load_cfg()
            city = (p.get("city") or [cfg.get("city", "青岛")])[0].strip()
            if not kw:
                self._send(400, {"error": "缺关键词"})
                return
            try:
                source = cfg.get("source", "jzl")
                if source == "dataxapi":
                    rows = search_dataxapi(kw, city)
                elif source == "jzl":
                    rows = search_jzl(kw, city)
                else:
                    rows = search_douyin(kw, city)
                self._send(200, {"ok": True, "kw": kw, "city": city, "source": source, "rows": rows})
            except RuntimeError as e:
                msg = str(e)
                if msg == "NO_KEY":
                    self._send(200, {"ok": False, "error": "后台还没配 Key，前台先用人工核对"})
                elif msg == "JZL_NO_API":
                    self._send(200, {"ok": False, "error": "极致了接口地址还没填（拿到文档后填 config.json 的 jzl_api）"})
                else:
                    self._send(200, {"ok": False, "error": msg})
            except Exception as e:
                self._send(200, {"ok": False, "error": ("调用失败:" + str(e))[:120]})
            return

        if u.path == "/api/area":
            p = urllib.parse.parse_qs(u.query)
            area = (p.get("kw") or [""])[0].strip()
            keyword = (p.get("type") or [""])[0].strip()
            cfg = load_cfg()
            city = (p.get("city") or [cfg.get("city", "青岛")])[0].strip()
            if not area and not keyword:
                self._send(400, {"error": "缺街道或关键词"})
                return
            try:
                rows = scan_area(area, city, keyword)
                self._send(200, {"ok": True, "area": area, "keyword": keyword,
                                 "rows": rows, "note": LAST_NOTE})
            except Exception as e:
                self._send(200, {"ok": False, "error": ("调用失败:" + str(e))[:120]})
            return

        if u.path == "/api/quota":
            try:
                q = dl.quota() if dl else {"used": 0, "limit": getattr(dl, "MONTHLY_LIMIT", 3000), "month": ""}
                self._send(200, {"ok": True, **q})
            except Exception:
                self._send(200, {"ok": False, "error": "额度读取失败"})
            return

        if u.path == "/api/locate":
            p = urllib.parse.parse_qs(u.query)
            try:
                lng = float((p.get("lng") or [""])[0])
                lat = float((p.get("lat") or [""])[0])
            except Exception:
                self._send(400, {"ok": False, "error": "坐标无效"})
                return
            cfg = load_cfg()
            amap = (cfg.get("amap_key") or "").strip()
            tkey = (cfg.get("tencent_key") or "").strip()
            if not amap and not tkey:
                self._send(200, {"ok": False, "error": "NO_MAP_KEY"})
                return
            try:
                def _t(v):
                    if isinstance(v, list):
                        v = v[0] if v else ""
                    return v if isinstance(v, str) else ""
                if amap:
                    url = ("https://restapi.amap.com/v3/geocode/regeo?key=" + urllib.parse.quote(amap) +
                           "&location=" + str(lng) + "," + str(lat) + "&output=json&extensions=base")
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=8) as r:
                        data = json.loads(r.read().decode("utf-8"))
                    if str(data.get("status")) != "1":
                        self._send(200, {"ok": False, "error": "定位解析失败:" + str(data.get("info", ""))})
                        return
                    ac = (data.get("regeocode") or {}).get("addressComponent") or {}
                    township, street = _t(ac.get("township")), _t(ac.get("street"))
                    formatted = (data.get("regeocode") or {}).get("formatted_address", "")
                else:
                    # 腾讯逆地理：location 是 lat,lng（与高德相反）
                    url = ("https://apis.map.qq.com/ws/geocoder/v1/?key=" + urllib.parse.quote(tkey) +
                           "&location=" + str(lat) + "," + str(lng))
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=8) as r:
                        data = json.loads(r.read().decode("utf-8"))
                    if str(data.get("status")) != "0":
                        self._send(200, {"ok": False, "error": "定位解析失败:" + str(data.get("message", ""))})
                        return
                    res = data.get("result") or {}
                    ac = res.get("address_component") or {}
                    township, street = _t(ac.get("town")), _t(ac.get("street"))
                    formatted = res.get("address", "")
                # 挖店关键词优先用具体路名（street），没有再用街道（township）
                area = street or township
                self._send(200, {
                    "ok": True,
                    "area": area,
                    "formatted": formatted,
                    "township": township,
                    "street": street,
                })
            except Exception as e:
                self._send(200, {"ok": False, "error": ("定位失败:" + str(e))[:120]})
            return

        if u.path == "/api/check":
            p = urllib.parse.parse_qs(u.query)
            kw = (p.get("kw") or [""])[0].strip()
            street = (p.get("street") or [""])[0].strip()
            cfg = load_cfg()
            city = (p.get("city") or [cfg.get("city", "青岛")])[0].strip()
            if not kw:
                self._send(400, {"error": "缺关键词"})
                return
            try:
                self._send(200, check_store(kw, street, city))
            except Exception as e:
                self._send(200, {"ok": False, "error": ("调用失败:" + str(e))[:120]})
            return

        if u.path == "/api/geocode":
            p = urllib.parse.parse_qs(u.query)
            addr = (p.get("addr") or [""])[0].strip()
            city = (p.get("city") or ["青岛"])[0].strip()
            if not addr:
                self._send(200, {"ok": False, "error": "缺地址"})
                return
            try:
                loc = geocode(addr, city)
                lng, lat = loc.split(",")[0], loc.split(",")[1]
                self._send(200, {"ok": True, "lng": lng, "lat": lat})
            except RuntimeError as e:
                self._send(200, {"ok": False, "error": str(e)})
            except Exception as e:
                self._send(200, {"ok": False, "error": ("编码失败:" + str(e))[:120]})
            return

        if u.path in ("/", "/index.html"):
            try:
                with open(os.path.join(BASE, "index.html"), "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                self._send(404, {"error": "no index"})
            return

        self._send(404, {"error": "not found"})


if __name__ == "__main__":
    # 默认只监听本机：同 Wi-Fi 的机器不能直接调接口烧额度。
    # 手机要在局域网直连时用：set HOST=0.0.0.0 && py -3.11 server.py
    HOST = os.environ.get("HOST", "127.0.0.1")
    srv = ThreadingHTTPServer((HOST, PORT), H)
    print("server on http://%s:%d" % (HOST, PORT), flush=True)
    if HOST in ("0.0.0.0", "::"):
        import socket
        try:
            tip = socket.gethostbyname(socket.gethostname())
            print("  LAN: http://%s:%d" % (tip, PORT), flush=True)
        except Exception:
            pass
    srv.serve_forever()
