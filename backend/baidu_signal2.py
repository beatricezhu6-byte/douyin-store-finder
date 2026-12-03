# -*- coding: utf-8 -*-
"""
百度搜索 · 抖音信号识别（信号池第二路）
头条漏掉的店，百度常能补上（实测季师傅灶台鱼：头条0，百度命中抖音团购套餐）。
桌面 UA + 严格店名匹配 + 噪声过滤，不登录不花钱。
"""
import html
import re
import time
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
SEARCH = "https://www.baidu.com/s?wd="
BLOCK_MARK = ("访问异常", "验证码", "安全验证")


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
    for m in re.findall(r"<h3[^>]*>(.*?)</h3>", page, re.S):
        t = html.unescape(re.sub(r"<[^>]+>", "", m)).strip()
        t = re.sub(r"\s+", " ", t)
        if t:
            titles.append(t)
    return titles


def _core(name):
    n = str(name or "")
    n = re.split(r"[（(·|/]", n)[0]
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", n.lower())


def analyze(name, street="", city="青岛", gap=0.5):
    core = _core(name)
    brand = core[:6] if len(core) >= 6 else core
    if len(brand) < 4:
        return {"dy": False, "group": False, "mt": False,
                "evidence": [], "blocked": False, "query": "", "titles": 0}

    queries = []
    base = " ".join(x for x in (brand, street) if x).strip()
    for q in (base + " 抖音", brand + " 抖音团购"):
        if q and q not in queries:
            queries.append(q)

    evidence = []
    dy = group = mt = False
    blocked = False
    ok = 0
    total = 0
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
        ok += 1
        total += len(titles)
        for t in titles:
            flat = re.sub(r"\s", "", t)
            # 完整品牌词；或前4字+抖音强标签（覆盖品牌名截断的店）
            strong_tag = bool(re.search(r"#抖音|拍抖音|抖音美食|抖音团购|抖音直播|douyin", flat))
            short = brand[:4]
            name_ok = (brand in flat) or (len(short) >= 4 and short in flat and strong_tag)
            if not name_ok:
                continue
            if re.search(r"投诉|曝光|漏洞|欺诈|维权|黑猫|新闻|通报|处罚", t):
                continue
            is_dy = bool(re.search(r"抖音|douyin", t))
            is_group = bool(re.search(r"团购|套餐|优惠券|团购券", t))
            is_mt = bool(re.search(r"美团|大众点评", t))
            if not (is_dy or is_group or is_mt):
                continue
            if is_dy:
                dy = True
            if is_group:
                group = True
            if is_mt:
                mt = True
            evidence.append({
                "title": t[:160],
                "url": "https://www.baidu.com/s?wd=" + urllib.parse.quote(q),
                "dy": is_dy, "group": is_group, "mt": is_mt,
                "source": "百度搜索",
            })

    seen, uniq = set(), []
    for e in evidence:
        k = e["title"][:50]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(e)
    all_blocked = bool(blocked and ok == 0 and not (dy or group or mt))
    return {
        "dy": dy, "group": group, "mt": mt,
        "blocked": all_blocked,
        "evidence": uniq[:6],
        "query": " / ".join(queries),
        "titles": total,
    }
