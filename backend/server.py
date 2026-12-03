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
    sig = {"dy": False, "group": False, "mt": False, "evidence": [], "query": ""}
    if sp:
        try:
            sig = sp.analyze(name, street, city)
            if sig.get("blocked"):
                raise RuntimeError("BLOCKED")
        except Exception:
            sig = {"dy": False, "group": False, "mt": False, "evidence": [], "query": ""}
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
    sig = {"dy": False, "group": False, "mt": False, "evidence": []}
    if sp:
        try:
            sig = sp.analyze(s["name"], area, city, gap=0, parallel=False)
            if sig.get("blocked"):
                raise RuntimeError("BLOCKED")
        except Exception:
            sig = {"dy": False, "group": False, "mt": False, "evidence": []}
            if bs:
                try:
                    sig = bs.analyze(s["name"], area, city, gap=0)
                except Exception:
                    pass
    dy = sig.get("dy")
    group = sig.get("group")
    mt = sig.get("mt")
    if sig.get("blocked"):
        rank = "未核"
    else:
        rank = "重点跑" if dy else ("可以跑" if mt else "不建议")
    return {
        "name": s["name"],
        "address": s["address"],
        "addr_rough": bool(s.get("addr_rough", False)),
        "phone": s.get("phone", ""),
        "source": s.get("source", ""),
        "cat": s.get("cat", ""),
        "rank": rank,
        "dy": dy, "group": group, "mt": mt,
        "evidence": sig.get("evidence", [])[:3],
    }


def scan_area(area, city="青岛"):
    """按街道/商圈挖店，并发查抖音信号"""
    if not asc:
        return []
    cfg = load_cfg()
    try:
        shops = asc.scan(area, city, cfg.get("doubao_search_key", ""))
    except Exception:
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
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(lambda s: _signal_one(s, area, city), shops))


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
        self.send_header("Access-Control-Allow-Origin", "*")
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
            cfg = load_cfg()
            city = (p.get("city") or [cfg.get("city", "青岛")])[0].strip()
            if not area:
                self._send(400, {"error": "缺街道/商圈"})
                return
            try:
                rows = scan_area(area, city)
                self._send(200, {"ok": True, "area": area, "rows": rows})
            except Exception as e:
                self._send(200, {"ok": False, "error": ("调用失败:" + str(e))[:120]})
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
            key = (cfg.get("amap_key") or "").strip()
            if not key:
                self._send(200, {"ok": False, "error": "NO_AMAP_KEY"})
                return
            try:
                url = ("https://restapi.amap.com/v3/geocode/regeo?key=" + urllib.parse.quote(key) +
                       "&location=" + str(lng) + "," + str(lat) + "&output=json&extensions=base")
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=8) as r:
                    data = json.loads(r.read().decode("utf-8"))
                if str(data.get("status")) != "1":
                    self._send(200, {"ok": False, "error": "定位解析失败:" + str(data.get("info", ""))})
                    return
                ac = (data.get("regeocode") or {}).get("addressComponent") or {}
                def _t(v):
                    if isinstance(v, list):
                        v = v[0] if v else ""
                    return v if isinstance(v, str) else ""
                township, street = _t(ac.get("township")), _t(ac.get("street"))
                # 挖店关键词优先用具体路名（street），没有再用街道（township）
                area = street or township
                self._send(200, {
                    "ok": True,
                    "area": area,
                    "formatted": (data.get("regeocode") or {}).get("formatted_address", ""),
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
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    print("server on", PORT, flush=True)
    srv.serve_forever()
