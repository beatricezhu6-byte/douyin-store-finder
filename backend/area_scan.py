# -*- coding: utf-8 -*-
"""
按街道/商圈挖店：豆包联网搜索多组关键词，抽出真实门店（含个体小店）。
只取公开搜索结果，不登录、不绕过限制。
"""
import re

import doubao_locate as dl

# 明显不是门店的噪声
SKIP = re.compile(
    r"如何乘坐|公交|地铁|路线|攻略|榜单|排行榜|哪家|好吃|附近美食|"
    r"品牌介绍|加盟|怎么样|企业信用|名录|大全|配套|周边|指南|"
    r"Trip|携程|去哪儿|大众点评|美团|百科|招聘|BOSS|启信宝|看准|"
    r"我想|请问|知乎|贴吧|新闻|报道|怎么样|电话地址|图片详情|"
    r"是否有经营风险|经营风险|Mapas|Bing|购物电话|有限公司|"
    r"招聘信息|好不好|多少钱|电话号码查询"
)

# 企业信息/招聘站标题里的个体店名
CORP_TITLE = re.compile(
    r"^(?:「)?([\u4e00-\u9fa5A-Za-z0-9·（）()]{4,40}?(?:店|馆|铺|部|坊|屋|厅|园|城|社|行|厂))"
    r"(?:招聘)?(?:】|\」|\s*-\s*(?:天眼查|启信宝|企查查|BOSS|看准))",
)


# 店铺分类（按截图的四类）
CAT_RULES = (
    ("餐饮", r"小吃|餐馆|饭店|餐厅|美食|面馆|水饺|包子|快餐|熟食|麻辣烫|烧烤|"
             r"奶茶|咖啡|蛋糕|甜品|烘焙|火锅|烤鱼|烤肉|炸鸡|汉堡|披萨|米线|馄饨|"
             r"羊汤|豆腐|菜馆|酒楼|食堂|饮食|食品|烤骨头|烧烤|串|炸|卤|酱|熏|"
             r"铁锅炖|炖|煎饼|海鲜|炒菜|家常菜|饺子|包子铺|粥|米线|冒菜|"
             r"snack|food"),
    ("美业/生活服务", r"理发|美发|造型|美甲|美睫|美容|美体|发廊|发型|干洗|洗衣|洗车|"
                  r"药店|药房|诊所|眼镜|按摩|足疗|洗浴|摄影|照相|维修|家政|快递"),
    ("零售/生鲜", r"便利|超市|水果|服装|鞋店|母婴|文具|五金|烟酒|商店|商行|"
                r"杂货|生鲜|蔬菜|肉店|水产|茶叶|花店|宠物|手机通讯|便利店"),
)


def classify(name):
    """按店名给店铺归类，返回四类之一"""
    n = str(name or "")
    for cat, pat in CAT_RULES:
        if re.search(pat, n):
            return cat
    return "其他服务"


def _clean_name(s):
    s = str(s or "").strip()
    s = re.sub(r"^[【\[「]|[\]】」]$", "", s)
    s = re.split(r"\s+(?:详细地址|地址|电话|图片详情|电子地图)", s)[0]
    s = re.split(r"\]\s*(?:详细地址|地址|电话|图片详情|电子地图)", s)[0]
    s = re.split(r"】\s*(?:图片详情|电话|地址)", s)[0]
    s = re.sub(r"\)\s*\(?(?:青岛市|山东省).*$", ")", s).strip()
    s = re.sub(r"\s*[（(][^)）]*(?:Huangdao|Qingdao|青岛市|山东省|黄岛区|详细|图片).*$", "", s).strip()
    s = re.sub(r"\]\s*位置示意图.*$", "]", s).strip()
    s = re.sub(r"】.*$", "", s).strip()
    s = re.sub(r"\s*(?:电话|位置示意图|地址)\s*$", "", s).strip()
    s = re.sub(r"\s*[-|｜].*$", "", s).strip()
    s = re.sub(r"^(?:【|\[|「)", "", s).strip()
    s = re.sub(r"[\]】]$", "", s).strip()
    return s[:60]


def _addr_from(snippet, title):
    for pat in (
        r"(?:详细地址|地址(?:为)?|经营地址|所在地址)\s*[：:]\s*(.{6,100}?)(?=\s*(?:联系电话|电话|类型|地理坐标|公交指南|您可以|$))",
        r"地址位于\s*(.{6,100}?)(?=\s*(?:联系电话|电话|靠近|，$|$))",
        r"所在地址\s*[：:]\s*(.{6,100})",
        r"经营地址\s*[：:]\s*(.{6,100})",
    ):
        m = re.search(pat, snippet)
        if m:
            return m.group(1).strip(" ，,。；;")[:150]
    m = re.search(r"([^\s，,。；;]{2,20}(?:路|街|道|巷)\d+号?[^\s，,。；;]{0,20})", snippet)
    return m.group(1) if m else ""


# 品类关键词：覆盖餐饮、饮品、便利、生活服务
CATEGORY_QUERIES = (
    # 餐饮（精简到 4 组）
    "小吃店 餐馆 饭店 地址 电话",
    "面馆 水饺 麻辣烫 烧烤 地址 电话",
    "奶茶 咖啡 蛋糕 甜品店 地址",
    "熟食 快餐 个体餐饮 门店 地址",
    # 生活服务 / 美业（重点补）
    "理发店 美发 造型 地址 电话",
    "美甲店 美睫 美容院 地址 电话",
    "洗衣店 干洗 洗车店 地址 电话",
    "药店 诊所 眼镜店 地址 电话",
    # 零售 / 生鲜
    "便利店 超市 水果店 地址 电话",
    "服装店 鞋店 母婴店 地址 电话",
    "文具店 五金店 烟酒店 地址 电话",
    # 其他服务
    "宠物店 花店 手机维修 地址 电话",
)


def _has_house_no(addr):
    """地址里有没有门牌号（xx号 / xx-xx / 结尾数字）"""
    a = str(addr or "")
    return bool(re.search(r"\d+\s*号", a) or re.search(r"\d+\s*[-－—]\s*\d+\s*$", a) or re.search(r"\d{3,5}\s*$", a))


def fill_addresses(shops, area, city="青岛", key="", workers=4):
    """对只有街道、没门牌号的店，专项搜「店名+街道+详细地址」补准。
       补不到标 addr_rough=True，前端提示「仅街道·需现场确认」，不编造。"""
    from concurrent.futures import ThreadPoolExecutor
    import doubao_locate as _dl
    targets = [s for s in shops if not _has_house_no(s.get("address", ""))]
    if not targets:
        return shops

    def one(s):
        s["addr_rough"] = True
        try:
            q = s["name"] + " " + city + " " + area + " 详细地址 门牌号"
            rows = _dl.web_search(q, key, 6)
        except Exception:
            return
        for r in rows:
            txt = r.get("title", "") + " " + r.get("snippet", "")
            if area not in txt and "黄岛" not in txt:
                continue
            a = _addr_from(txt, r.get("title", ""))
            if not a or len(a) < 10 or not _has_house_no(a):
                continue
            # 必须是本街道，排除外地/隔壁路同名店
            if area not in a:
                continue
            a = re.sub(r"^.*?(?:在哪儿|在哪里|位于|办公地址|经营场所|公司办公地址)[^：:]*[：:）)]?\s*", "", a)
            a = re.sub(r"^(?:山东省|青岛市|黄岛区|西海岸新区)+", "", a).strip(" ，,。；;:：）)")
            if len(a) < 8 or not _has_house_no(a):
                continue
            s["address"] = a
            s["addr_rough"] = False
            return

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, targets))
    return shops


def fill_phones(shops, area, city="青岛", key=""):
    """对没电话的店，专项搜「店名 电话」，只认摘要里带本地地址/店名的号码"""
    import doubao_locate as _dl
    phone_re = re.compile(r"(?:联系电话|电话|手机)\s*[：:]?\s*(1\d{10}|0\d{2,3}[- ]?\d{7,8})")
    bare_re = re.compile(r"(?<!\d)(1[3-9]\d{9}|0\d{2,3}[- ]?\d{7,8})(?!\d)")
    for s in shops:
        if s.get("phone"):
            continue
        try:
            rows = _dl.web_search(s["name"] + " " + city + " 电话", key, 5)
        except Exception:
            continue
        for r in rows:
            txt = r.get("title", "") + " " + r.get("snippet", "")
            # 必须和本地沾边，排除外地同名店
            if city not in txt and "黄岛" not in txt and area not in txt:
                continue
            m = phone_re.search(txt) or bare_re.search(txt)
            if not m:
                continue
            ph = m.group(1).strip()
            # 排除天眼查等平台的虚拟号（021开头）
            if ph.startswith("021"):
                continue
            s["phone"] = ph
            break
    return shops


def scan(area, city="青岛", key="", max_queries=12, with_phone=True):
    """输入街道/商圈，返回该片区的门店候选 [{name,address,phone,source}]"""
    area = str(area or "").strip()
    if not area:
        return []
    region = city + (area if city in area else "黄岛" + area)
    found, seen = [], set()
    for cat in CATEGORY_QUERIES[:max_queries]:
        q = region + " " + cat
        try:
            rows = dl.web_search(q, key, 10)
        except Exception:
            continue
        for r in rows:
            title = r.get("title", "")
            snippet = r.get("snippet", "")
            name = ""
            # 地图站：标题带「详细地址/地址/电话」格式
            m = re.match(r"^\[?([^\]]{2,50}?)\]?\s+(?:详细地址|地址|联系电话|电子地图)", title)
            if m:
                name = _clean_name(m.group(1))
            else:
                m2 = CORP_TITLE.match(title)
                if m2:
                    name = _clean_name(m2.group(1))
                else:
                    name = _clean_name(title)
            if not name or len(name) < 3:
                continue
            if SKIP.search(name) or re.search(r"^(如何|附近|哪家|推荐|青岛|黄岛区大型)", name):
                continue
            addr = _addr_from(snippet, title)
            # 企业信息站没地址就用街道兜底
            if not addr and re.search(r"(天眼查|企查查|启信宝|BOSS)", title):
                addr = region
            if len(addr) < 6:
                continue
            nk = re.sub(r"\s", "", name)
            if nk in seen:
                continue
            seen.add(nk)
            pm = re.search(
                r"(?:联系电话|电话)\s*[：:]\s*(?:\+?86[- ]?)?(1\d{10}|0\d{2,3}[- ]?\d{7,8})",
                snippet,
            )
            found.append({
                "name": name,
                "address": addr,
                "phone": pm.group(1) if pm else "",
                "source": r.get("url", ""),
                "cat": classify(name),
            })
    found = found[:60]
    # 地址只有街道没门牌号的，专项重搜补准
    try:
        fill_addresses(found, area, city, key)
    except Exception:
        pass
    if with_phone:
        try:
            fill_phones(found, area, city, key)
        except Exception:
            pass
    return found
