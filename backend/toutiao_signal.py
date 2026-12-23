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



# ---- 标题判定：区分“店自己的内容”和“蹭品牌话题的第三方” ----
SALE_RE = re.compile(r"炉|设备|机器|厂家|批发|供应|加盟|培训|招商|二手|转让|招聘|收购|代理|经销|装修|设计|广告|原料|配方|技术服务|源头|厂家直销")
STORE_RE = re.compile(r"店|开业|营业|探店|打卡|老板|新店|团购|套餐|优惠|好吃|推荐|排队|外卖|堂食|分店|总店|旗舰|门口|试营业|回头客|老板娘")
OPER_RE = re.compile(r"抖音|douyin|团购|套餐|探店|打卡|开业|营业|试营业|好吃|推荐|排队|外卖|堂食|优惠|回头客|老板|老板娘|分店|新店|旗舰|会员")
BAD_RE = re.compile(r"投诉|曝光|漏洞|欺诈|维权|黑猫|新闻|通报|处罚|招聘|转让|出租|工商|注册|法定代表人|信用信息|企业信息")
OTHER_CITY = ("北京", "上海", "深圳", "广州", "杭州", "南京", "天津", "成都", "重庆", "武汉", "西安",
              "苏州", "济南", "烟台", "潍坊", "威海", "临沂", "郑州", "长沙", "沈阳", "大连", "望京",
              "朝阳", "海淀", "浦东", "莘庄", "虹桥", "合肥", "福州", "厦门", "昆明", "南宁", "东莞")
LOCAL_HINT = ("青岛", "黄岛", "西海岸", "开发区", "胶南")
DIR_RE = re.compile(r"官网|电话_地址|电话地址|营业时间|价格_|_价格|百科|黄页|114|顺企网|天眼查|企查查|爱企查|地图|导航|专利|招标|个人主页|主页|懂车帝|携程|去哪儿|飞猪|预订|酒店预订|地址查询|附近门店|电话|位置地址|图片|相册|照片|房型|点评")
NEWS_RE = re.compile(r"男子|女子|记者|警方|回应|报道|网友|曝光|争议|纠纷|通报|处罚|查处|拘留|事故|搜狐|网易|新浪|凤凰网|澎湃|百家号|攻略|骗局|哄抢|代办|通行证|辟谣|起诉|判决|判决书|法院")


def _strip_tags(s):
    return re.sub(r"#\S+", "", s)


def judge_title(title, name, strict=False):
    """返回 'bare'（品牌词在正文/非话题里，强证据）/ 'tag'（只在话题里，弱证据）/ None"""
    core = _core(name)
    if len(core) < 3:
        return None
    brand = core[:6] if len(core) >= 6 else core
    short = core[:4]
    flat = re.sub(r"\s", "", str(title or ""))
    if not flat or BAD_RE.search(flat) or NEWS_RE.search(flat):
        return None
    if DIR_RE.search(flat) and not re.search(r"团购|套餐", flat):
        return None
    # 别的分店（标题括号里的分店名与目标店不一致）不算本店信号
    tb = re.findall(r"[（(]([^）)]{2,20})[）)]", flat)
    sb = re.findall(r"[（(]([^）)]{2,20})[）)]", str(name or ""))
    if tb and sb:
        hit = False
        for a in tb:
            for b in sb:
                if a == b or (len(a) >= 3 and len(b) >= 3 and (a in b or b in a)):
                    hit = True
                elif len(a) >= 4 and len(b) >= 4 and a[:4] == b[:4]:
                    hit = True
                elif len(a) >= 3 and a.rstrip("店") and len(a.rstrip("店")) >= 2 and a.rstrip("店") in b:
                    hit = True
        if not hit:
            return None
    # 标题里明确提到别的城市、且没提本地 → 不是这家店的信号
    if any(c in flat for c in OTHER_CITY) and not any(h in flat for h in LOCAL_HINT):
        return None
    bare = re.sub(r"\s", "", _strip_tags(flat))
    strong = bool(re.search(r"抖音|douyin", flat))
    store_word = bool(STORE_RE.search(flat))
    in_bare = brand in bare
    in_any = brand in flat
    sale = bool(SALE_RE.search(bare))
    # strict：只看本店，要求正文里出现目标分店（或完整店名），只挂话题不算
    if strict:
        sb_strict = [b for b in sb if len(b.strip()) >= 2]
        if sb_strict and any(b in bare for b in sb_strict):
            return "bare"
        if not sb_strict and in_bare:
            return "bare"
        return None
    # 1) 品牌词出现在正文里（不是只挂在 #话题 上）→ 判定为强证据
    if in_bare:
        # 但“卖设备/卖配方”的商家正文里也会带品牌，需要店类词兜底
        if sale and not store_word:
            return None
        # 正文里只有品牌、既没有店类词也没有抖音痕迹 → 多半是资讯/官网/名录
        if not OPER_RE.search(flat):
            return None
        return "bare"
    # 2) 只出现在话题标签里：必须同时有抖音标签 + 店类词，且不含卖货词
    if in_any and strong and store_word and not sale:
        return "tag"
    # 3) 品牌前 4 字 + 强抖音标签 + 店类词（覆盖“季师傅灶台鱼铁锅炖”这种短名）
    if len(short) >= 4 and short in bare and strong and store_word and not sale:
        return "tag"
    return None


def analyze(name, street="", city="青岛", gap=0.6, strict=False):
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
            kind = judge_title(t, name, strict=strict)
            if not kind:
                continue
            is_group = bool(re.search(r"团购|套餐|优惠券|团购券", t))
            is_mt = bool(re.search(r"美团|大众点评", t))
            dy = True
            if is_group:
                group = True
            if is_mt:
                mt = True
            evidence.append({
                "title": t[:160],
                "url": "https://so.toutiao.com/search?keyword=" + urllib.parse.quote(q),
                "dy": True, "group": is_group, "mt": is_mt,
                "kind": kind,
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


