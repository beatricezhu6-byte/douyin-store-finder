# -*- coding: utf-8 -*-
"""
360 公开搜索 · 抖音信号识别
不登录、不绕反爬、只取搜索引擎公开结果标题和链接。
用途：判断这家店在抖音上有没有账号/团购痕迹。
"""
import html
import re
import time
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36")
SEARCH = "https://www.so.com/s?q="


def _strip(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def search(q, count=10):
    url = SEARCH + urllib.parse.quote(" ".join(str(q or "").split()))
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        with urllib.request.urlopen(req, timeout=20) as r:
            page = r.read().decode("utf-8", "ignore")
        # 360 限流页：必须抛错让上层标记「未核」，不能当空结果误判「不去」
        if "访问异常出错" in page or "验证码" in page or "滑动验证" in page:
            raise RuntimeError("BLOCKED")
    except RuntimeError:
        raise
    except Exception:
        return []
    out = []
    for block in re.findall(
        r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>\s*<h3[^>]*>(.*?)</h3>", page, re.S
    ):
        href, title = block[0], _strip(block[1])
        if title and href.startswith("http"):
            out.append({"title": title[:160], "url": href[:600]})
    if not out:
        for m in re.findall(r"<h3[^>]*>(.*?)</h3>", page, re.S):
            t = _strip(m)
            if t:
                out.append({"title": t[:160], "url": ""})
    return out[:count]


def _core(name):
    n = str(name or "")
    n = re.split(r"[（(·|]", n)[0]
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", n.lower())


def analyze(name, street="", city="青岛", gap=0.4):
    """返回这家店的抖音/团购信号和证据"""
    core = _core(name)
    if not core:
        return {"dy": False, "group": False, "mt": False, "evidence": [], "query": ""}

    queries = []
    for q in (
        " ".join(x for x in (name, street, "抖音") if x),
        " ".join(x for x in (core, "抖音团购") if x),
    ):
        if q and q not in queries:
            queries.append(q)

    evidence = []
    dy = group = mt = False
    blocked = False
    ok_queries = 0
    local_words = ("黄岛", "青岛", "西海岸", "五台山", "香江", "太行山", "钱塘江",
                   "江山南", "保税", "正合汇", "维客", "金沙滩", "长江路", "云街",
                   "三美", "宝丰", "橡胶", "太行山一支")
    local_words = [w for w in local_words if w not in core]
    branch = ""
    m = re.search(r"[（(]([^）)]*)[）)]", str(name or ""))
    if m:
        branch = _core(m.group(1))[:6]

    for q in queries:
        if gap:
            time.sleep(gap)
        try:
            rows = search(q)
        except RuntimeError as e:
            if str(e) == "BLOCKED":
                blocked = True
            continue
        except Exception:
            continue
        ok_queries += 1
        for r in rows:
            t = r["title"]
            key = _core(t)
            if not key:
                continue
            # 店名核心词必须命中标题，防同名误匹配
            if core not in key and len(core) >= 4 and core[:4] not in key:
                continue
            url = r.get("url", "")
            is_dy = "抖音" in t or "douyin.com" in url
            is_group = bool(re.search(r"抖音团购|团购推荐|团购套餐|上团购|团购优惠", t))
            is_mt = bool(re.search(r"大众点评|美团", t))
            # 本地性判定：标题里要有本地词，或搜索词带的街道/分店名命中
            exact_local = any(w in key for w in local_words)
            if branch and len(branch) >= 2 and branch in key:
                exact_local = True
            if street and _core(street) in key:
                exact_local = True
            # 明显外地城市，直接排除
            foreign = re.search(
                r"莒县|沈阳|临沂|合肥|淄博|潍坊|济南|烟台|威海|日照|济宁|德州|滨州|枣庄|泰安|聊城|菏泽|东营|上海|北京|广州|深圳|成都|重庆|杭州|南京|武汉|西安|天津|苏州|长沙|郑州",
                t,
            )
            if foreign and not any(w in t for w in ("黄岛", "西海岸", "五台山")):
                continue
            if is_dy and not exact_local and "douyin.com" not in url:
                # 外地同名店且不是抖音链接，留作疑似证据
                evidence.append({
                    "title": t, "url": r["url"],
                    "dy": False, "group": False, "mt": False, "suspect": True,
                })
                continue
            if is_dy:
                dy = True
            if is_group:
                group = True
            if is_mt:
                mt = True
            if is_dy or is_mt:
                evidence.append({
                    "title": t,
                    "url": r["url"],
                    "dy": is_dy,
                    "group": is_group,
                    "mt": is_mt,
                })
        if dy and group:
            break
    # 去重
    seen, uniq = set(), []
    for e in evidence:
        k = e["title"][:60]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(e)
    # 所有查询都被限流、且没查到任何信号 → 标记未核，别当「没有」
    all_blocked = bool(blocked and ok_queries == 0 and not (dy or group or mt))
    return {
        "dy": dy,
        "group": group,
        "mt": mt,
        "blocked": all_blocked,
        "suspect": any(e.get("suspect") for e in uniq),
        "evidence": uniq[:6],
        "query": " / ".join(queries),
    }
