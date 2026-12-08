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

# 头条会按 UA/IP 切换策略：桌面/手机 UA 都可能拿到无 "title" 的 JS 空壳页。
# 实测爬虫 UA 最稳；多个 UA 轮换，一个拿不到标题就换下一个。
UAS = (
    "Mozilla/5.0 (compatible; Baiduspider/2.0; +http://www.baidu.com/search/spider.html)",
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
)
UA = UAS[0]  # 兼容旧代码引用
SEARCH = "https://so.toutiao.com/search?keyword="

BLOCK_MARK = ("访问异常", "验证码", "滑动验证", "安全验证")


def _parse_titles(page):
    titles = []
    for m in re.finditer(r'"title"\s*:\s*"([^"]{4,300})"', page):
        t = m.group(1)
        # 标题里是 \u003cem\u003e 这种标签转义；只反转义 \uXXXX，别动中文
        t = re.sub(r"\\u([0-9a-fA-F]{4})", lambda x: chr(int(x.group(1), 16)), t)
        t = html.unescape(t)
        t = re.sub(r"<[^>]+>", "", t)
        t = re.sub(r"^用户\d+\s*[:：]\s*", "", t)  # 去掉作者前缀
        t = t.strip()
        if t:
            titles.append(t)
    return titles


def _shell_page(page):
    """头条空壳页：1.4MB JS 壳，没有 docid / result-content，也没有标题"""
    if '"title"' in page or "\\\"title\\\"" in page:
        return False
    if "docid" in page or "result-content" in page:
        return False
    return True


def search(q):
    url = SEARCH + urllib.parse.quote(" ".join(str(q or "").split()))
    blocked = False
    # 每个 UA 最多试 2 次：头条会间歇性返回空壳页，同 UA 重试往往就好了
    for ua in UAS:
        for attempt in (0, 1):
            try:
                req = urllib.request.Request(url, headers={
                    "User-Agent": ua,
                    "Accept-Language": "zh-CN,zh;q=0.9",
                })
                with urllib.request.urlopen(req, timeout=15) as r:
                    page = r.read().decode("utf-8", "ignore")
            except Exception:
                break
            if any(x in page for x in BLOCK_MARK):
                blocked = True
                break
            titles = _parse_titles(page)
            if titles:
                return titles
            # 0 标题：空壳页才重试；真没匹配结果（有 docid）就换 UA
            if not _shell_page(page):
                break
            if attempt == 0:
                continue
    if blocked:
        raise RuntimeError("BLOCKED")
    return []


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
            # 设备/原料推销蹭品牌话题（如水饺炉商家挂 #喜家德虾仁水饺），不算店铺信号
            if re.search(r"水饺炉|商用炉|煮炉|设备|机器|源头厂|厂家直销|批发|代理加盟", t):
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
        # 按去前缀、去标点的标题去重，挡住"用户1515…: 原视频标题"这种重复
        k = re.sub(r"[^\w\u4e00-\u9fff]", "", re.sub(r"^用户\d+\s*[:：]", "", e["title"]))[:60]
        if not k or k in seen:
            continue
        seen.add(k)
        uniq.append(e)

    all_blocked = bool(blocked and ok_queries == 0 and not (dy or group or mt))
    # 查成功了但一条标题都没拿到 = 页面结构变了/静默失效，标记降级，别当"没信号"
    degraded = bool(ok_queries and total_titles == 0 and not all_blocked)
    return {
        "dy": dy,
        "group": group,
        "mt": mt,
        "blocked": all_blocked,
        "degraded": degraded,
        "evidence": uniq[:6],
        "query": " / ".join(queries),
        "titles": total_titles,
    }
