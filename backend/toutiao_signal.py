# -*- coding: utf-8 -*-
"""
头条搜索 · 抖音信号识别（360 限流后的免费替代）
头条与抖音同属字节跳动，搜索结果里能拿到商家自己在抖音/头条系发的内容。
标题里的 #拍抖音 / #抖音美食推荐官 / #团购 等标签 = 该店有抖音运营的强信号。
不登录、不花钱、只取公开搜索结果。
"""
import html
import re
import time
import urllib.parse
import urllib.request

# 桌面 UA：云端机房 IP 用手机 UA 会拿到空壳页，桌面 UA 才有结果（实测）
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
SEARCH = "https://so.toutiao.com/search?keyword="

BLOCK_MARK = ("访问异常", "验证码", "滑动验证", "安全验证")


def search(q):
    url = SEARCH + urllib.parse.quote(" ".join(str(q or "").split()))
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=20) as r:
        page = r.read().decode("utf-8", "ignore")
    if any(x in page for x in BLOCK_MARK):
        raise RuntimeError("BLOCKED")
    titles = []
    for m in re.finditer(r'"title"\s*:\s*"([^"]{4,300})"', page):
        t = html.unescape(m.group(1))
        t = re.sub(r"<[^>]+>", "", t)
        if t:
            titles.append(t)
    return titles


def _core(name):
    n = str(name or "")
    n = re.split(r"[（(·|/]", n)[0]
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", n.lower())


def analyze(name, street="", city="青岛", gap=0.6):
    """返回这家店的抖音/团购信号和证据（头条系公开内容）"""
    core = _core(name)
    brand = core[:6] if len(core) >= 6 else core
    if len(brand) < 3:
        return {"dy": False, "group": False, "mt": False,
                "evidence": [], "blocked": False, "query": ""}

    queries = []
    base = " ".join(x for x in (brand, street) if x).strip()
    for q in (
        base + " 抖音",
        brand + " 抖音团购",
    ):
        if q and q not in queries:
            queries.append(q)

    evidence = []
    dy = group = mt = False
    blocked = False
    ok_queries = 0
    total_titles = 0
    for q in queries:
        if gap:
            time.sleep(gap)
        try:
            titles = search(q)
        except RuntimeError as e:
            if str(e) == "BLOCKED":
                blocked = True
            continue
        except Exception:
            continue
        ok_queries += 1
        total_titles += len(titles)
        for t in titles:
            flat = re.sub(r"\s", "", t)
            # 匹配：完整品牌词；或前4字+抖音强标签（覆盖"季师傅灶台鱼铁锅炖"→标题"季师傅灶台鱼"）
            strong_tag = bool(re.search(r"#抖音|拍抖音|抖音美食|抖音团购|抖音直播|douyin", flat))
            short = brand[:4]
            name_ok = (brand in flat) or (len(short) >= 4 and short in flat and strong_tag)
            if not name_ok:
                continue
            # 新闻/投诉/曝光类不算店铺自己的抖音信号
            if re.search(r"投诉|曝光|漏洞|欺诈|维权|黑猫|新闻|通报|处罚", t):
                continue
            # 头条搜索结果本身就是头条系内容池，含品牌词的商家内容即算抖音运营痕迹
            is_dy = True
            is_group = bool(re.search(r"团购|套餐|优惠券|团购券", t))
            is_mt = bool(re.search(r"美团|大众点评", t))
            if re.search(r"招聘|转让|出租|工商|注册|法定代表人|信用信息|企业信息", t):
                continue
            if is_dy:
                dy = True
            if is_group:
                group = True
            if is_mt:
                mt = True
            evidence.append({
                "title": t[:160],
                "url": "https://so.toutiao.com/search?keyword=" + urllib.parse.quote(q),
                "dy": is_dy, "group": is_group, "mt": is_mt,
                "source": "头条搜索",
            })

    seen, uniq = set(), []
    for e in evidence:
        k = e["title"][:50]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(e)

    all_blocked = bool(blocked and ok_queries == 0 and not (dy or group or mt))
    return {
        "dy": dy,
        "group": group,
        "mt": mt,
        "blocked": all_blocked,
        "evidence": uniq[:6],
        "query": " / ".join(queries),
        "titles": total_titles,
    }
