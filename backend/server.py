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
    import amap_poi as amap
except Exception:
    amap = None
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
try:
    import cats as catrules
except Exception:
    catrules = None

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


DOUBAO_DAY = os.path.join(BASE, "_doubao_daily.json")


def _doubao_state(cfg):
    on = bool(cfg.get("doubao_search_enabled", False))
    try:
        cap = int(cfg.get("doubao_daily_limit", 20) or 0)
    except Exception:
        cap = 20
    today = time.strftime("%Y-%m-%d")
    try:
        d = json.loads(open(DOUBAO_DAY, encoding="utf-8").read())
    except Exception:
        d = {}
    if d.get("date") != today:
        d = {"date": today, "n": 0}
    left = (max(0, cap - int(d.get("n", 0))) if cap else 999999)
    return on, left, d


def _doubao_use(d=None):
    _, _, d = _doubao_state(load_cfg())
    d["n"] = int(d.get("n", 0)) + 1
    try:
        with open(DOUBAO_DAY, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def _doubao_block(cfg):
    on, left, _ = _doubao_state(cfg)
    if not on:
        return "付费搜索（豆包）已关闭，本次不调用"
    if left <= 0:
        return "今日付费搜索已到上限 %s 次，本次不调用" % cfg.get("doubao_daily_limit")
    return ""


def check_store(name, street="", city="青岛"):
    cfg = load_cfg()
    cands = []
    locate_err = ""
    # 免费定位：腾讯 POI 按名称搜 → 360 兜底（都不花豆包额度）
    try:
        if poi_tencent:
            for _k in _tencent_keys(cfg):
                if not poi_tencent.key_usable(_k):
                    continue
                try:
                    cands = poi_tencent.place(name, city, _k)
                    if cands:
                        break
                except Exception:
                    continue
        if not cands and poi_free:
            cands = poi_free.search_name(name, city)
    except Exception as _e:
        locate_err = str(_e)[:100]
    if not cands:
        locate_err = locate_err or "免费地图源没搜到这家店"
    if street and cands:
        _hit = [c for c in cands if street in (c.get("address") or "")]
        if _hit:
            cands = _hit
        else:
            locate_err = locate_err or ("地图库里没找到地址含「%s」的同名店，下面是按店名搜到的结果，请核对" % street)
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


CHAIN_WORDS = ("连锁", "加盟", "直营", "分店", "旗舰店", "总店", "分公司", "中国体育彩票", "福利彩票")
CHAIN_BRANDS = (
    "麦德龙", "大润发", "家乐福", "沃尔玛", "利群", "维客", "家家悦", "7-ELEVEn", "罗森", "全家",
    "便利蜂", "美宜佳", "可好", "友客", "京东", "苏宁", "国美", "小米之家", "张亮麻辣烫", "杨国福",
    "肯德基", "麦当劳", "德克士", "华莱士", "必胜客", "星巴克", "瑞幸", "蜜雪冰城", "茶百道",
    "古茗", "沪上阿姨", "书亦", "益禾堂", "正新鸡排", "绝味", "周黑鸭", "阿水大杯茶",
    "1点点", "霸王茶姬", "喜茶", "奈雪的茶", "茶颜悦色", "CoCo都可", "紫燕百味鸡", "老乡鸡",
    "同方药业", "漱玉平民", "春天之星", "医保城", "海王星辰", "老百姓大药房", "益丰",
    "中国移动", "中国联通", "中国电信", "国家电网", "中国石化", "中国石油", "中石化", "中石油",
    "菜鸟", "顺丰", "中国邮政", "EMS", "韵达", "中通", "圆通", "申通", "极兔", "德邦",
    "安踏", "李宁", "耐克", "阿迪达斯", "海澜之家", "优衣库", "名创优品", "屈臣氏",
    "万和春", "船歌", "青岛啤酒", "华东葡萄酒", "利群便利",
)


def _brand_key(name):
    """取品牌主干：去掉括号分店、· 后面的品类、末尾的「店/公司」"""
    n = (name or "").strip()
    n = re.sub(r"[（(][^）)]*[）)]", "", n)
    n = re.split(r"[·•]", n)[0]
    n = re.split(r"[-—–]", n)[0]
    n = n.strip()
    for suf in ("有限公司", "有限责任公司", "分公司", "公司"):
        if n.endswith(suf):
            n = n[: -len(suf)]
    return n


import pathlib as _pl
MANUAL_CHAIN_FILE = _pl.Path(BASE) / "_chain_manual.json"


def _manual_chains():
    try:
        d = json.loads(MANUAL_CHAIN_FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return {"brands": d.get("brands") or [], "names": d.get("names") or []}
    except Exception:
        pass
    return {"brands": [], "names": []}


def _save_manual_chains(d):
    MANUAL_CHAIN_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _mark_chains(rows):
    """给每行打 chain 标记：名称含连锁词 / 命中品牌清单 / 同批出现 >=2 家同名"""
    from collections import Counter
    cnt = Counter(_brand_key(r.get("name")) for r in rows)
    for r in rows:
        nm = r.get("name") or ""
        bk = _brand_key(nm)
        reason = ""
        hit = next((w for w in CHAIN_WORDS if w in nm), "")
        man = _manual_chains()
        if nm in man["names"] or (bk and bk in man["brands"]):
            r["chain"] = True
            r["chain_reason"] = "手动标记"
            continue
        is_hotel = bool(re.search(r"酒店|宾馆|旅馆|饭店|公寓", (r.get("cat") or "") + nm))
        if hit:
            reason = "名称含「%s」" % hit
        elif any(b and (bk.startswith(b) or nm.startswith(b)) for b in CHAIN_BRANDS):
            reason = "连锁品牌"
        elif (not is_hotel) and bk and cnt.get(bk, 0) >= 2:
            reason = "同批 %d 家同名" % cnt[bk]
        r["chain"] = bool(reason)
        r["chain_reason"] = reason


def _addr_hit(area, address):
    """地址里是否含街道/路名关键词；容忍地图地址丢后缀（荷花山路→荷花山）"""
    a = (area or "").strip()
    ad = address or ""
    if not a or not ad:
        return True
    if a in ad:
        return True
    for suf in ("街道", "大道", "路", "街", "巷"):
        if a.endswith(suf) and len(a) > len(suf) and a[:-len(suf)] in ad:
            return True
    return False


def _signal_one(s, area, city, strict=False):
    sig = {"dy": False, "group": False, "mt": False, "evidence": [], "degraded": True}
    if sp:
        try:
            sig = sp.analyze(s["name"], area, city, gap=0, parallel=False, strict=strict)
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
        "addr_offstreet": not _addr_hit(area, s.get("address")),
        "phone": s.get("phone", ""),
        "source": s.get("source", ""),
        "cat": s.get("cat", ""),
        "rank": rank,
        "dy": dy, "group": group, "mt": mt,
        "degraded": bool(sig.get("degraded")),
        "evidence": sig.get("evidence", [])[:3],
        "lng": s.get("lng"), "lat": s.get("lat"),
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


PROGRESS = {}



def _amap_supplement(shops, area, city, type_kw, key, phones=10):
    """高德补门店 + 补电话，失败不影响主流程。"""
    if not amap or not key:
        return shops
    try:
        center = None
        try:
            center = amap.geocode("青岛市" + area, city, key)
        except Exception:
            center = None
        if not center:
            lngs = [float(x["lng"]) for x in shops if x.get("lng")]
            lats = [float(x["lat"]) for x in shops if x.get("lat")]
            if lngs and lats:
                center = {"lng": sum(lngs) / len(lngs), "lat": sum(lats) / len(lats)}
        if not center:
            return shops
        kw = (type_kw or "").strip()
        types = "" if kw else "050000|060000|070000|090000|100000|120000"
        rows = amap.search_around(center["lng"], center["lat"], kw, key, radius=1200, pages=2, types=types)
        have = {(x.get("name") or "", x.get("address") or "") for x in shops}
        brand = {(x.get("name") or "")[:6] for x in shops}
        added = 0
        for r in rows:
            nm, ad = r.get("name") or "", r.get("address") or ""
            if not nm or (nm, ad) in have or nm[:6] in brand:
                continue
            if area and area not in ad:
                if not (r.get("lat") and r.get("lng")):
                    continue
                dx = (float(r["lng"]) - center["lng"]) * 95000
                dy = (float(r["lat"]) - center["lat"]) * 111000
                if (dx * dx + dy * dy) ** 0.5 > 700:
                    continue
                r["tier"] = "near"
            shops.append(r)
            have.add((nm, ad))
            brand.add(nm[:6])
            added += 1
        if phones:
            need = [x for x in shops if not x.get("phone")][:phones]
            for x in need:
                try:
                    for c in amap.search_text(x.get("name") or "", city, key, pages=1):
                        if (c.get("name") or "")[:6] == (x.get("name") or "")[:6] and c.get("phone"):
                            x["phone"] = c["phone"]
                            break
                except Exception:
                    break
        if added:
            global LAST_NOTE
            LAST_NOTE = (LAST_NOTE + "；另用高德补了 %d 家" % added) if LAST_NOTE else ""
    except Exception:
        pass
    return shops

def _signals(shops, area, city, strict=False):
    """并发查抖音信号（6 路），结果按 (店名, 街道, 城市, 范围) 缓存 24 小时"""
    cache = _sigc_load()
    now = time.time()
    out = [None] * len(shops)
    todo = []
    for i, s in enumerate(shops):
        k = "%s|%s|%s|%s" % (s["name"], area, city, "s" if strict else "a")
        hit = cache.get(k)
        if hit and now - float(hit.get("ts") or 0) < SIG_CACHE_TTL:
            out[i] = hit.get("r")
        else:
            todo.append((i, s))
    if todo:
        from concurrent.futures import ThreadPoolExecutor
        import threading as _th
        _lock = _th.Lock()
        PROGRESS["cur"] = {"area": area, "done": len(shops) - len(todo), "total": len(shops), "at": time.time()}

        def _work(p):
            r = _signal_one(p[1], area, city, strict=strict)
            with _lock:
                pr = PROGRESS.get("cur") or {}
                pr["done"] = int(pr.get("done", 0)) + 1
                pr["at"] = time.time()
                PROGRESS["cur"] = pr
            return r

        with ThreadPoolExecutor(max_workers=min(16, max(6, len(todo)))) as ex:
            res = list(ex.map(_work, todo))
        for (i, s), r in zip(todo, res):
            out[i] = r
            cache["%s|%s|%s|%s" % (s["name"], area, city, "s" if strict else "a")] = {"ts": time.time(), "r": r}
        _sigc_save(cache)
    # 缓存里的旧结果也按新规则重算，避免误标残留 24 小时
    for i, r in enumerate(out):
        if r is not None:
            r["addr_offstreet"] = not _addr_hit(area, r.get("address"))
            if r.get("lng") is None and shops[i].get("lng") is not None:
                r["lng"] = shops[i].get("lng"); r["lat"] = shops[i].get("lat")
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


def _tencent_keys(cfg):
    out = []
    for k in ((cfg.get("tencent_key") or ""), (cfg.get("tencent_key_backup") or "")):
        k = (k or "").strip()
        if k and k not in out:
            out.append(k)
    return out


def _sync_poi_keys(cfg):
    """place 用主 Key、geo 用备用 Key（备用 Key 只分了地理编码额度的情况）。"""
    if poi_tencent:
        bk = (cfg.get("tencent_key_backup") or "").strip()
        poi_tencent.GEO_KEY = bk or None


def poi_lookup(area, keyword, city):
    """街道 + 业态 → 地图 POI。返回 (rows, source, ok, cached)

    ok=True 表示地图库这条路走通了（0 家也算走通，说明确实没收录/没有）；
    ok=False 表示抓取失败，调用方可退回豆包。
    """
    cfg = load_cfg()
    _sync_poi_keys(cfg)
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
    try:
        left = poi_tencent.remaining() if poi_tencent else 999
    except Exception:
        left = 999
    if poi_tencent and key and left >= 3:
        try:
            for kw in poi_variants(keyword):
                rows += poi_tencent.search_street(area, kw, city, key, radius=radius,
                                                  district=(cfg.get("district") or ""),
                                                  keys=_tencent_keys(cfg))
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
LAST_TOTAL = 0
LAST_SCAN = {"area": "", "rows": []}
SCAN_STORE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_scan_store.json")
SCAN_TTL = 7 * 24 * 3600


def _scan_store_load():
    try:
        with open(SCAN_STORE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _scan_store_save(d):
    try:
        now = time.time()
        for k in list(d.keys()):
            if now - float(d[k].get("at") or 0) > SCAN_TTL:
                d.pop(k, None)
        with open(SCAN_STORE_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


SCANS = _scan_store_load()
if SCANS:
    _last = max(SCANS.items(), key=lambda kv: float(kv[1].get("at") or 0))
    LAST_SCAN = {"area": _last[0], "rows": _last[1].get("rows") or [],
                 "city": _last[1].get("city") or "青岛"}

_DISTRICTS = ("市南", "市北", "李沧", "崂山", "城阳", "即墨", "胶州", "平度", "莱西", "黄岛")


def _fallback_filter(rows, area):
    """豆包回退结果的可信度过滤：只留地址/店名落在该街道、且不是输入原文的。
    地图源给不出结果时，豆包很容易把输入串抄进地址、或把别的区的店拉进来，
    宁可少几条，也不能把假地址当真地址发给推广员。"""
    out = []
    for r in rows:
        addr = (r.get("address") or "").strip()
        name = (r.get("name") or "").strip()
        if not addr and not name:
            continue
        if area and addr and addr == area:
            continue
        if area and area not in addr and area not in name:
            continue
        others = [d + "区" for d in _DISTRICTS
                  if (d + "区") in addr and (d + "区") not in (area or "")]
        if others:
            continue
        out.append(r)
    return out


def scan_area(area, city="青岛", keyword="", strict=False):
    """按街道/商圈挖店；keyword 非空时先走地图 POI（准），没 key/失败再走豆包"""
    global LAST_NOTE, LAST_TOTAL
    LAST_NOTE = ""
    LAST_TOTAL = 0
    if not asc:
        return []
    cfg = load_cfg()
    _sync_poi_keys(cfg)
    # 指定业态时：地图 POI 才是权威数据源，豆包只会按网页关键词瞎猜
    if keyword and area:
        prows, src, ok, cached = poi_lookup(area, keyword, city)
        if prows:
            shops = [{"name": r["name"], "address": r["address"], "phone": r["phone"], "lng": r.get("lng"), "lat": r.get("lat"),
                      "cat": r["cat"], "source": r["source"]} for r in prows[:20]]
            out = _signals(shops, area, city, strict=strict)
            for r, s in zip(out, shops):
                r["address"] = r.get("address") or s["address"]
                r["phone"] = r.get("phone") or s["phone"]
                r["cat"] = r.get("cat") or s["cat"]
                r["tier"] = s.get("tier", "street")
            tail = "（24 小时内缓存）" if cached else ("（免费源，覆盖不全）" if src == "360地图" else "")
            LAST_NOTE = "地图库（%s）里这条街的「%s」找到 %d 家%s，已逐家核抖音" % (src, keyword, len(shops), tail)
            LAST_TOTAL = len(prows)
            _mark_chains(out)
            return out
        if ok:
            LAST_NOTE = ("360 地图里没搜到这条街的「%s」（0 家）：可能确实没有，也可能没收录，"
                         "免费源覆盖不全，建议现场扫一眼确认" % keyword)
            return []
        LAST_NOTE = ""  # 地图库抓取失败，退回豆包，不把内部报错露给用户
    # 不填业态：地图库按街道拉全量（含无抖音的店）；只有地图源异常才退回豆包
    tmap_key = (cfg.get("tencent_key") or "").strip()
    fallback_note = ""
    if not keyword and area and poi_tencent and tmap_key:
        try:
            all_radius = int(cfg.get("poi_radius") or 1200)
        except Exception:
            all_radius = 1200
        try:
            try:
                all_pages = int(cfg.get("poi_pages") or 6)
            except Exception:
                all_pages = 6
            left = poi_tencent.remaining()
            need = all_pages + 1
            if left < need:
                # 本地计数可能被更早的 121 一次性打满；先探一次真实额度，能用就重置
                pk = (cfg.get("tencent_key") or "").strip()
                if pk and poi_tencent.probe(pk, "place"):
                    poi_tencent.reset_usage("place")
                    left = poi_tencent.remaining()
            if left < need:
                per = poi_tencent.LIMITS.get("place", 200)
                LAST_NOTE = ("今日地图额度只剩 %d 次（这个 Key 每天 %d 次），拉一条完整街道约需 %d 次，"
                             "明天再挖即可；今天可以先在输入框填一个业态（如「药店」）单独查一类，"
                             "或者用免费源（360）查，那个不占额度。" % (left, per, need))
                LAST_TOTAL = 0
                return []
            prows, meta = poi_tencent.search_all(area, city, tmap_key, radius=all_radius,
                                                 pages=all_pages, with_meta=True,
                                                 district=(cfg.get("district") or ""),
                                                 keys=_tencent_keys(cfg))
        except Exception as e:
            msg = str(e)
            if msg.startswith("STREET_NOT_FOUND"):
                reason = msg.split(":", 1)[1].strip() if ":" in msg else "地图库找不到这条街"
                LAST_NOTE = ("地图库找不到「%s」（%s）。检查一下街道写法，或直接填商圈名（如：香江路商圈）"
                             % (area, reason))
                LAST_TOTAL = 0
                return []
            if msg.startswith("ALL_KEYS_EXHAUSTED"):
                # 1) 先试免费源 360：用一组泛关键词轮询，尽量多召回
                free_rows, seen_names = [], set()
                if poi_free:
                    for kw in ("店", "超市", "餐饮", "药", "五金", "理发", "水果", "美甲", "快递", "服装"):
                        try:
                            part, _m = poi_free.search_street(area, kw, city, radius=all_radius, with_meta=True)
                        except Exception:
                            part = []
                        for r in part:
                            nm = r.get("name")
                            if not nm or nm in seen_names:
                                continue
                            seen_names.add(nm)
                            free_rows.append(r)
                        if len(free_rows) >= 15:
                            break
                import re as _re
                free_rows = [r for r in free_rows
                             if (not poi_tencent or poi_tencent.is_shop(r.get("cat"), r.get("name")))
                             and not _re.search(r"公交|地铁|停车场|充电|加油站|驿站|站$|候车", r.get("name") or "")]
                if len(free_rows) >= 3:
                    shops = [{"name": r["name"], "address": r["address"], "phone": r.get("phone", ""), "lng": r.get("lng"), "lat": r.get("lat"),
                              "cat": r["cat"], "source": r.get("source") or "360地图",
                              "tier": r.get("tier", "street")} for r in free_rows[:20]]
                    out = _signals(shops, area, city, strict=strict)
                    for r, s0 in zip(out, shops):
                        r["address"] = r.get("address") or s0["address"]
                        r["phone"] = r.get("phone") or s0.get("phone", "")
                        r["cat"] = r.get("cat") or s0["cat"]
                    LAST_NOTE = ("今日地图额度已用完（明天 0 点恢复），已切到免费源 360："
                                 "「%s」找到 %d 家，覆盖不全，明天建议再补一遍" % (area, len(shops)))
                    LAST_TOTAL = len(shops)
                    return out
                # 2) 免费源也不够 → 允许走豆包兜底（花额度，但保证今天能用）
                fallback_note = "今日地图额度已用完（明天 0 点恢复），已改用搜索兜底（会消耗额度）"
                LAST_NOTE = fallback_note
            prows, meta = [], {}
            if "每日调用量" in msg or "达到上限" in msg or "quota" in msg.lower():
                fallback_note = "地图 Key 今日调用量已用完（明天恢复），已回退搜索（会消耗额度）"
            else:
                fallback_note = "地图源暂时不可用（%s），已回退搜索（会消耗额度）" % msg[:40]
            LAST_NOTE = fallback_note
        try:
            _ak = (cfg.get("amap_key") or "").strip()
            if _ak and prows:
                prows = _amap_supplement(prows, area, city, keyword, _ak)
        except Exception:
            pass
        if prows:
            global LAST_SCAN
            LAST_SCAN = {"area": area, "city": city, "rows": prows}
            try:
                SCANS[area] = {"at": time.time(), "city": city, "total": len(prows), "rows": prows}
                _scan_store_save(SCANS)
            except Exception:
                pass
            shops = [{"name": r["name"], "address": r["address"], "phone": r["phone"], "lng": r.get("lng"), "lat": r.get("lat"),
                      "cat": r["cat"], "source": r["source"], "tier": r.get("tier", "street")}
                     for r in prows[:50]]
            out = _signals(shops, area, city, strict=strict)
            for r, s in zip(out, shops):
                r["address"] = r.get("address") or s.get("address", "")
                r["phone"] = r.get("phone") or s.get("phone", "")
                r["cat"] = r.get("cat") or s.get("cat", "")
                r["tier"] = s.get("tier", "street")
            total = int(meta.get("total") or len(prows))
            near = int(meta.get("near") or 0)
            more = "" if len(shops) >= total else "，显示前 %d 家" % len(shops)
            near_s = "（其中 %d 家在邻近路段）" % near if near else ""
            cached_s = "（24 小时内缓存）" if meta.get("cached") else ""
            LAST_NOTE = ("地图库（腾讯地图）在「%s」周边收录 %d 家门店%s%s%s，已逐家核抖音"
                         % (area, total, more, near_s, cached_s))
            LAST_TOTAL = total
            return out
        if not fallback_note:
            LAST_NOTE = ("地图库（腾讯地图）在「%s」周边没收录到门店：可能这条街确实没有，"
                         "也可能地图收录不全，建议换个街道或直接填商圈名" % area)
            LAST_TOTAL = 0
            return []
    # 豆包已停用：地图源无结果时只用免费源，不再回退付费搜索
    LAST_NOTE = fallback_note or ("地图源没拿到结果；付费搜索已停用，这条街暂时只能用免费源"
                                  "（先填业态查，或明天再试）")
    LAST_TOTAL = 0
    return []
    LAST_TOTAL = len(shops)
    # 免费补电话：只用腾讯 POI 名称搜索（免费额度），只补「重点跑/可以跑」且没电话的店
    if poi_tencent:
        _budget = 25
        _keys = _tencent_keys(cfg)
        for s0 in shops:
            if _budget <= 0:
                break
            if s0.get("phone"):
                continue
            if not _keys:
                break
            _filled = ""
            for _k in _keys:
                if not poi_tencent.key_usable(_k):
                    continue
                try:
                    _budget -= 1
                    for c0 in poi_tencent.place(s0.get("name") or "", city, _k, page_size=5):
                        _nm_ok = (c0.get("name") or "").replace(" ", "")[:6] == (s0.get("name") or "").replace(" ", "")[:6]
                        _ad_ok = (not area) or (area in (c0.get("address") or ""))
                        if _nm_ok and _ad_ok and c0.get("phone"):
                            _filled = c0["phone"]
                            break
                except Exception:
                    break
                if _filled:
                    break
            if _filled:
                s0["phone"] = _filled
    # 头条不是 360，不会因并发被限流；6 路并发把 49 家从几分钟压到几十秒
    rows = _signals(shops, area, city, strict=strict)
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
        global LAST_SCAN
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

        if u.path == "/api/nearby":
            # 扫周边：以经纬度为中心拿附近店铺，Key 只留服务端。给独立地图页 map.html 用。
            p = urllib.parse.parse_qs(u.query)
            try:
                lat = float((p.get("lat") or [""])[0])
                lng = float((p.get("lng") or [""])[0])
            except Exception:
                self._send(400, {"ok": False, "error": "坐标无效"})
                return
            radius = int((p.get("radius") or ["1500"])[0] or 1500)
            kw = (p.get("kw") or [""])[0].strip()
            cfg = load_cfg()
            keys = _tencent_keys(cfg)
            if not poi_tencent or not keys:
                self._send(200, {"ok": False, "error": "NO_MAP_KEY"})
                return
            try:
                if kw:
                    rows = poi_tencent.nearby(kw, lat, lng, keys[0], radius=radius, pages=3)
                else:
                    # 空关键词一次只能拿40条且多是景点/小区/诊所，店铺漏太多。
                    # 改成按业态分类扫，去重后按距离排序，把周边门店捞全。
                    seen = set()
                    rows = []
                    for _k in ("美食", "小吃", "超市", "便利店", "药店", "水果", "早餐",
                               "奶茶", "咖啡", "理发", "服装", "酒店", "烧烤", "洗衣",
                               "女装", "鞋包", "美妆", "珠宝", "数码", "母婴", "宠物",
                               "茶叶", "烟酒", "五金", "花店", "洗车"):
                        for _r in poi_tencent.nearby(_k, lat, lng, keys[0], radius=radius, pages=3):
                            _key = (_r.get("name"), _r.get("address"))
                            if _key in seen:
                                continue
                            seen.add(_key)
                            rows.append(_r)
                    rows.sort(key=lambda r: float(r.get("dist") or 9e9))
                if poi_tencent and poi_tencent.is_shop:
                    import re as _re
                    _MALL = _re.compile(r"购物中心|广场|商厦|百货|购物城|F\d|\d+层|专柜")
                    rows = [r for r in rows if poi_tencent.is_shop(r.get("cat", ""), r.get("name", ""))
                            or _MALL.search(r.get("address", "") or "")]
                self._send(200, {"ok": True, "rows": rows[:200]})
            except Exception as e:
                self._send(200, {"ok": False, "error": ("扫周边失败:" + str(e))[:120]})
            return

        if u.path == "/api/scans":
            qs = urllib.parse.parse_qs(u.query)
            kw = (qs.get("kw") or [""])[0].strip()
            strict = (qs.get("strict") or ["0"])[0] in ("1", "true", "yes")
            if kw:
                it = SCANS.get(kw)
                if not it:
                    self._send(200, {"ok": False, "error": "没有这条街的记录"})
                    return
                rows_all = it.get("rows") or []
                shops = [{"name": r["name"], "address": r["address"], "phone": r.get("phone", ""), "lng": r.get("lng"), "lat": r.get("lat"),
                          "cat": r["cat"], "source": r.get("source", ""), "tier": r.get("tier", "street")}
                         for r in rows_all[:50]]
                out = _signals(shops, kw, it.get("city") or "青岛", strict=strict)
                for r, s0 in zip(out, shops):
                    r["address"] = r.get("address") or s0["address"]
                    r["phone"] = r.get("phone") or s0.get("phone", "")
                    r["cat"] = r.get("cat") or s0["cat"]
                    r["tier"] = s0.get("tier", "street")
                _mark_chains(out)
                self._send(200, {"ok": True, "rows": out, "total": len(rows_all),
                                 "at": it.get("at")})
                return
            items = [{"kw": k, "total": int(v.get("total") or len(v.get("rows") or [])),
                      "at": v.get("at")} for k, v in SCANS.items()]
            items.sort(key=lambda x: x.get("at") or 0, reverse=True)
            self._send(200, {"ok": True, "items": items[:30]})
            return
        if u.path == "/api/area/more":
            qs = urllib.parse.parse_qs(u.query)
            kw = (qs.get("kw") or [""])[0].strip()
            strict = (qs.get("strict") or ["0"])[0] in ("1", "true", "yes")
            try:
                off = int((qs.get("offset") or ["0"])[0])
            except Exception:
                off = 0
            try:
                lim = min(30, max(1, int((qs.get("limit") or ["20"])[0])))
            except Exception:
                lim = 20
            if kw and LAST_SCAN.get("area") != kw and kw in SCANS:
                LAST_SCAN = {"area": kw, "rows": SCANS[kw].get("rows") or [],
                             "city": SCANS[kw].get("city") or "青岛"}
            if not kw or LAST_SCAN.get("area") != kw or not LAST_SCAN.get("rows"):
                self._send(200, {"ok": False, "error": "没有可续加载的结果，请重新挖店"})
                return
            rows_all = LAST_SCAN["rows"]
            _cat = (qs.get("cat") or ["all"])[0].strip()
            _only = (qs.get("only") or ["0"])[0] in ("1", "true", "yes")
            _nochain = (qs.get("nochain") or ["0"])[0] in ("1", "true", "yes")
            if catrules and (_cat not in ("", "all") or _only or _nochain):
                try:
                    _tmp = [dict(r) for r in rows_all]
                    _mark_chains(_tmp)
                except Exception:
                    _tmp = rows_all
                rows_all = [r for r in _tmp
                            if (not catrules or catrules.match(r.get("cat"), _cat))
                            and (not _only or (r.get("tier") != "near" and not r.get("addr_offstreet")))
                            and (not _nochain or not r.get("chain"))]
            part = rows_all[off:off + lim]
            shops = [{"name": r["name"], "address": r["address"], "phone": r.get("phone", ""), "lng": r.get("lng"), "lat": r.get("lat"),
                      "cat": r["cat"], "source": r.get("source", ""), "tier": r.get("tier", "street")}
                     for r in part]
            out = _signals(shops, LAST_SCAN.get("area") or kw, LAST_SCAN.get("city") or "青岛", strict=strict)
            for r, s0 in zip(out, shops):
                r["address"] = r.get("address") or s0["address"]
                r["phone"] = r.get("phone") or s0.get("phone", "")
                r["cat"] = r.get("cat") or s0["cat"]
                r["tier"] = s0.get("tier", "street")
            _mark_chains(out)
            self._send(200, {"ok": True, "rows": out, "total": len(rows_all), "offset": off})
            return
        if u.path == "/api/area/progress":
            pr = PROGRESS.get("cur") or {}
            self._send(200, {"ok": True, "area": pr.get("area") or "",
                             "done": pr.get("done") or 0, "total": pr.get("total") or 0,
                             "at": pr.get("at") or 0})
            return
        if u.path == "/api/area/view":
            qs = urllib.parse.parse_qs(u.query)
            kw = (qs.get("kw") or [""])[0].strip()
            cat = (qs.get("cat") or ["all"])[0].strip()
            only = (qs.get("only") or ["0"])[0] in ("1", "true", "yes")
            nochain = (qs.get("nochain") or ["0"])[0] in ("1", "true", "yes")
            nomall = (qs.get("nomall") or ["0"])[0] in ("1", "true", "yes")
            if kw and LAST_SCAN.get("area") != kw and kw in SCANS:
                LAST_SCAN = {"area": kw, "rows": SCANS[kw].get("rows") or [],
                             "city": SCANS[kw].get("city") or "青岛"}
            if not kw or LAST_SCAN.get("area") != kw or not LAST_SCAN.get("rows"):
                self._send(200, {"ok": False, "error": "这条街还没挖过，先挖一次"})
                return
            rows = [dict(r) for r in LAST_SCAN["rows"]]
            try:
                _mark_chains(rows)
            except Exception:
                pass
            if catrules and cat not in ("", "all"):
                rows = [r for r in rows if catrules.match(r.get("cat"), cat)]
            if only:
                rows = [r for r in rows if r.get("tier") != "near" and not r.get("addr_offstreet")]
            if nochain:
                rows = [r for r in rows if not r.get("chain")]
            if nomall:
                _MALL = re.compile(r"(购物中心|广场|商厦|百货|购物城|F\d|\d+层|专柜)")
                rows = [r for r in rows if not _MALL.search(r.get("address") or "")]
            self._send(200, {"ok": True, "rows": rows, "total": len(rows), "cat": cat})
            return
        if u.path == "/api/area":
            p = urllib.parse.parse_qs(u.query)
            area = (p.get("kw") or [""])[0].strip()
            keyword = (p.get("type") or [""])[0].strip()
            strict = (p.get("strict") or ["0"])[0] in ("1", "true", "yes")
            cfg = load_cfg()
            city = (p.get("city") or [cfg.get("city", "青岛")])[0].strip()
            if not area and not keyword:
                self._send(400, {"error": "缺街道或关键词"})
                return
            before = 0
            try:
                before = int((dl.quota() or {}).get("used") or 0) if dl else 0
            except Exception:
                before = 0
            try:
                rows = scan_area(area, city, keyword, strict=strict)
                _mark_chains(rows)
                after = before
                try:
                    after = int((dl.quota() or {}).get("used") or before) if dl else before
                except Exception:
                    after = before
                self._send(200, {"ok": True, "area": area, "keyword": keyword,
                                 "rows": rows, "note": LAST_NOTE, "total": LAST_TOTAL,
                                 "cost": max(0, after - before)})
            except Exception as e:
                self._send(200, {"ok": False, "error": ("调用失败:" + str(e))[:120]})
            return

        if u.path == "/api/keycheck":
            out = {"ok": True}
            try:
                cfg = load_cfg()
                k = (cfg.get("tencent_key") or "").strip()
                out["key_present"] = bool(k)
                out["key_tail"] = ("..." + k[-4:]) if k else ""
                if k and poi_tencent:
                    try:
                        g = poi_tencent._get("/geocoder/v1/", {"address": "青岛市黄岛区五台山路", "region": "青岛"}, k)
                        out["geocode"] = {"status": g.get("status"), "title": (g.get("result") or {}).get("title")}
                    except Exception as e:
                        out["geocode"] = {"error": str(e)[:80]}
                    try:
                        pl = poi_tencent._get("/place/v1/search", {"keyword": "便利店", "boundary": "nearby(35.985219,120.170106,500)", "page_size": 1, "page_index": 1}, k)
                        out["place"] = {"status": pl.get("status"), "count": pl.get("count")}
                    except Exception as e:
                        out["place"] = {"error": str(e)[:80]}
            except Exception as e:
                out = {"ok": False, "error": str(e)[:80]}
            self._send(200, out)
            return

        if u.path == "/api/chain/manual":
            try:
                p = urllib.parse.parse_qs(u.query)
                d = _manual_chains()
                act = ((p.get("act") or [""])[0] or "").strip()
                name = ((p.get("name") or [""])[0] or "").strip()
                brand = ((p.get("brand") or [""])[0] or "").strip()
                if act == "clear":
                    d = {"brands": [], "names": []}
                elif act == "remove":
                    if name:
                        d["names"] = [x for x in d["names"] if x != name]
                    if brand:
                        d["brands"] = [x for x in d["brands"] if x != brand]
                elif act == "add":
                    if brand and brand not in d["brands"]:
                        d["brands"].append(brand)
                    if name and name not in d["names"]:
                        d["names"].append(name)
                    d["brands"] = d["brands"][-200:]
                    d["names"] = d["names"][-500:]
                _save_manual_chains(d)
                self._send(200, {"ok": True, "brands": d["brands"], "names": d["names"]})
            except Exception as e:
                self._send(200, {"ok": False, "error": str(e)[:80]})
            return

        if u.path == "/api/signal":
            # 单店信号：给地图详情卡用。只跑信号池（头条+百度），不查 DataXAPI/豆包，复用 24h 信号缓存。
            p = urllib.parse.parse_qs(u.query)
            name = (p.get("name") or [""])[0].strip()
            street = (p.get("street") or [""])[0].strip()
            cfg = load_cfg()
            city = (p.get("city") or [cfg.get("city", "青岛")])[0].strip()
            strict = (p.get("strict") or [""])[0].strip() in ("1", "true", "yes")
            if not name:
                self._send(400, {"ok": False, "error": "缺店名"})
                return
            try:
                cache = _sigc_load()
                now = time.time()
                ck = "%s|%s|%s|%s" % (name, street, city, "s" if strict else "a")
                hit = cache.get(ck)
                if hit and now - float(hit.get("ts") or 0) < SIG_CACHE_TTL:
                    r = hit.get("r") or {}
                else:
                    r = _signal_one({"name": name, "address": "", "phone": "", "cat": ""}, street, city, strict=strict)
                    cache[ck] = {"ts": time.time(), "r": r}
                    _sigc_save(cache)
                self._send(200, {"ok": True, "name": name,
                                 "dy": bool(r.get("dy")), "group": bool(r.get("group")),
                                 "mt": bool(r.get("mt")), "rank": r.get("rank", ""),
                                 "degraded": bool(r.get("degraded")),
                                 "evidence": r.get("evidence", [])[:3]})
            except Exception as e:
                self._send(200, {"ok": False, "error": ("查信号失败:" + str(e))[:120]})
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
                cfg = load_cfg()
                if (cfg.get("amap_key") or "").strip():
                    loc = geocode(addr, city)
                    lng, lat = loc.split(",")[0], loc.split(",")[1]
                else:
                    # 没配高德 Key 时用腾讯兜底（map.html 手动地址定位要用）
                    tkeys = _tencent_keys(cfg)
                    if not poi_tencent or not tkeys:
                        self._send(200, {"ok": False, "error": "NO_MAP_KEY"})
                        return
                    # 主 Key 的地理编码额度可能用完，逐个试备用 Key
                    # 纯路名容易被匹配到外地城市，带上 city 前缀再解析
                    geo_addr = addr if (city and city in addr) else (city + "市" + addr if city else addr)
                    last_err = None
                    for _k in tkeys:
                        try:
                            lat, lng, _ = poi_tencent.geocode(geo_addr, city, _k)
                            lat, lng = str(lat), str(lng)
                            last_err = None
                            break
                        except Exception as _e:
                            last_err = _e
                    if last_err is not None:
                        raise RuntimeError(str(last_err))
                self._send(200, {"ok": True, "lng": lng, "lat": lat})
            except RuntimeError as e:
                self._send(200, {"ok": False, "error": str(e)})
            except Exception as e:
                self._send(200, {"ok": False, "error": ("编码失败:" + str(e))[:120]})
            return

        if u.path == "/cloud-sdk.js":
            try:
                with open(os.path.join(BASE, "cloud-sdk.js"), "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                self._send(404, {"error": "no sdk"})
            return

        if u.path in ("/", "/index.html", "/map.html"):
            name = "map.html" if u.path == "/map.html" else "index.html"
            try:
                with open(os.path.join(BASE, name), "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                # 页面永远拉最新版：禁止浏览器缓存 HTML，否则改版后手机一直显示旧页面
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                self._send(404, {"error": "no page"})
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
