# -*- coding: utf-8 -*-
"""6 国 × 多平台选品灵感雷达目录、消耗分级、巨头/财经降噪与多语种词槽规范化。"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Tuple

SUPPORTED_SITES: Tuple[str, ...] = ("US", "UK", "DE", "JP", "CA", "AU")

# 站点本币 -> USD 参考折算率（1 单位外币 ≈ 多少 USD，仅在单品实测价需折算时使用）
FX_TO_USD_HINT: Dict[str, float] = {
    "USD": 1.0,
    "GBP": 1.27,
    "EUR": 1.08,
    "JPY": 0.0066,
    "CAD": 0.72,
    "AUD": 0.65,
}

MONOPOLY_BRAND_RE = re.compile(
    r"(?:\b(?:"
    r"gift\s*cards?|e-?gift\s*card|gutschein|geschenkkarte|"
    r"ipad|iphone|airpods|airtag|macbook|apple\s*watch|apple|kindle|echo\s*dot|fire\s*tv|fire\s*stick|"
    r"ps5|playstation|xbox|nintendo|switch\s*oled|pokemon|pokémon|lego|roblox|fortnite|"
    r"netflix|prime\s*video|audible|disney|hulu|spotify|"
    r"stanley|owala|crocs|nike|adidas|jordan|lululemon|ugg|coach|gucci|louis\s*vuitton|"
    r"roku|meta\s*quest|beats|bose|sony|samsung|dyson|jbl|yeti|gopro|anker|"
    r"starbucks|walmart|target|costco|minecraft|barbie|harry potter|grinch|marvel|spider[- ]?man|"
    r"legami|medicube|carhartt|chapstick|squishmallows|needoh|yankee candle|scotch tape|lindt|fuggler"
    r")\b|ギフトカード|アマゾンギフト|アップルウォッチ|ニンテンドー|スイッチ本体|ポケモンカード)",
    re.I,
)

NON_PRODUCT_NOISE_RE = re.compile(
    r"(?:\b(?:"
    r"stock|stocks|shares|earnings|quarterly|revenue|layoffs|tariff|tariffs|antitrust|lawsuit|"
    r"the man with the bag|xxx|porn|dildo|vibrator|movie|movies|streaming|trailer|torrent|bestselling books|"
    r"ipo|funding|acquisition|billion|million\s+users|ceo|policy|ban|strike|warehouse\s+workers|"
    r"prime\s+day\s+dates|black\s+friday\s+dates|promo\s+code|coupon\s+code|"
    r"sponsored|press\s+release|sec\s+filing|wallstreetbets|rddt"
    r")\b|"
    r"包裹|邮政|零售商|销售总额|网络攻击|滞留仓库|严查|电影|电视剧|ドラマ|映画|オナホ|"
    r"ポケモン|ワンピースカード|ガンプラ|仮面ライダー|トミカ|ドラえもん|スパイダーマン|"
    r"财报|营收|股价|裁员|关税|封号|新规|政策调整|涨价通知|融资|上市|官方公告|物流延误|暴雷|维权|诉讼|招商政策|平台规则)",
    re.I,
)

SEASONAL_HINT_RE = re.compile(
    r"(?:\b(?:christmas|xmas|halloween|valentine|easter|mother'?s\s*day|father'?s\s*day|"
    r"advent\s*calendar|thanksgiving|st\s*patrick|hanukkah|graduation|back\s*to\s*school|"
    r"weihnachten|ostern|karneval|oktoberfest|adventskalender)\b|"
    r"圣诞|万圣|情人节|复活节|母亲节|父亲节|感恩节|倒数日历|毕业季|返校|クリスマス|ハロウィン|バレンタイン|敬老の日|新生活|お正月)",
    re.I,
)

PAIN_HINT_RE = re.compile(
    r"(?:\b(?:anti[-\s]?slip|leak[-\s]?proof|no[-\s]?spill|ergonomic|noise\s*cancelling|"
    r"heavy\s*duty|splash\s*guard|anti[-\s]?fog|odor\s*control|pain\s*relief)\b|"
    r"防漏|防滑|防溅|免打孔|静音|防臭|改良|痛点|水垢|防夹)",
    re.I,
)

EN_GLOSS: Dict[str, str] = {
    "massager": "按摩器", "socks": "袜子", "tape": "胶带", "pajamas": "睡衣", "sweater": "毛衣",
    "jumper": "套头衫", "warmer": "保暖器", "tablecloth": "桌布", "hat": "帽子", "frame": "相框",
    "organiser": "收纳器", "chair": "椅子", "headphones": "耳机", "vacuum": "吸尘器",
    "sofa": "沙发", "armchair": "扶手椅", "sideboard": "餐边柜", "ottoman": "脚凳",
    "wardrobe": "衣柜", "bookcase": "书柜", "mattress": "床垫", "recliner": "躺椅",
    "cabinet": "储物柜", "stool": "凳子", "planter": "花盆", "grill": "烤架", "tent": "帐篷",
    "umbrella": "雨伞", "vase": "花瓶", "pen": "笔", "card": "贺卡", "mask": "面罩",
    "christmas": "圣诞", "holiday": "节日", "halloween": "万圣节", "winter": "冬季", "summer": "夏季",
    "heated": "加热", "cooling": "冰感降温", "blanket": "毛毯", "mat": "功能垫", "rug": "地毯",
    "storage": "收纳", "organizer": "收纳器", "kitchen": "厨房", "bathroom": "浴室", "sink": "水槽",
    "splash": "防溅", "guard": "挡板/防护", "drying": "沥水速干", "diatomite": "硅藻土",
    "garden": "庭院园艺", "wreath": "门挂花环", "ornament": "装饰挂件", "calendar": "倒数日历",
    "candle": "香薰蜡烛", "lamp": "台灯", "light": "灯具", "coffee": "咖啡", "mug": "马克杯",
    "tumbler": "随行保温杯", "bottle": "水壶", "pet": "宠物", "dog": "狗狗用品", "cat": "猫咪用品",
    "car": "车载", "travel": "旅行", "makeup": "美妆", "pillow": "枕头", "slippers": "拖鞋",
    "gloves": "手套", "heater": "取暖器", "humidifier": "加湿器", "cleaner": "清洁器",
    "shelf": "置物架", "rack": "收纳架", "gift": "礼品", "toy": "玩具", "plush": "毛绒",
    "silicone": "硅胶", "brush": "清洁刷", "holder": "支架/收纳座", "hook": "挂钩",
    "cover": "保护套/防尘罩", "bag": "收纳袋", "box": "收纳盒", "set": "套装", "kit": "工具包",
    "pad": "防护垫", "tray": "托盘", "stand": "桌面支架", "mount": "固定架", "filter": "滤芯",
    "clip": "固定夹", "decor": "家居装饰", "outdoor": "户外", "camping": "露营", "fitness": "健身",
    "baby": "母婴", "desk": "桌面", "office": "办公", "fan": "风扇", "mirror": "镜子",
    "towel": "毛巾", "scraper": "刮板/除冰铲", "feeder": "喂食器", "bowl": "餐碗",
    "collar": "项圈", "leash": "牵引绳", "harness": "胸背带", "curtain": "窗帘",
    "basket": "收纳篮", "backpack": "双肩包", "jewelry": "饰品", "bracelet": "手链",
    "necklace": "项链", "roller": "滚轮/粘毛器", "diffuser": "香薰机", "lantern": "露营灯",
}

DE_GLOSS: Dict[str, Tuple[str, str]] = {
    "wärmflasche": ("热水袋", "hot water bottle"),
    "spielzeug": ("玩具", "toy"),
    "weihnachtskarten": ("圣诞贺卡", "christmas cards"),
    "mütze": ("针织帽", "beanie"),
    "socken": ("袜子", "socks"),
    "handschuhe": ("手套", "gloves"),
    "decke": ("毯子", "blanket"),
    "kissen": ("抱枕", "pillow"),
    "kerze": ("蜡烛", "candle"),
    "stifte": ("笔", "pens"),
    "kettlebell": ("壶铃", "kettlebell"),
    "spülbecken": ("水槽", "sink"),
    "spritzschutz": ("防溅挡板", "splash guard"),
    "silikon": ("硅胶", "silicone"),
    "abtropfmatte": ("沥水垫", "drying mat"),
    "aufbewahrung": ("收纳", "storage organizer"),
    "küche": ("厨房", "kitchen"),
    "badezimmer": ("浴室", "bathroom"),
    "garten": ("花园庭院", "garden"),
    "halterung": ("固定支架", "mount holder"),
    "halter": ("支架", "holder"),
    "matte": ("功能垫", "mat"),
    "regal": ("置物架", "shelf rack"),
    "hund": ("狗狗用品", "dog"),
    "katze": ("猫咪用品", "cat"),
    "auto": ("车载", "car"),
    "weihnachten": ("圣诞", "christmas"),
    "adventskalender": ("降临倒数日历", "advent calendar"),
    "geschenk": ("礼品", "gift"),
    "lampe": ("灯具", "lamp"),
    "tasche": ("收纳包", "bag"),
}

JP_GLOSS: List[Tuple[str, str, str]] = [
    ("マットレス", "床垫", "mattress"),
    ("ハンガーラック", "落地衣架", "garment rack"),
    ("収納ボックス", "收纳盒", "storage box"),
    ("おりたたみ傘", "折叠伞", "folding umbrella"),
    ("折りたたみ傘", "折叠伞", "folding umbrella"),
    ("ボックス", "盒", "box"),
    ("除湿機", "除湿机", "dehumidifier"),
    ("カレンダー", "日历", "calendar"),
    ("コスプレ", "扮演服", "costume"),
    ("ライト", "灯具", "light"),
    ("毛布", "毛毯", "blanket"),
    ("手袋", "手套", "gloves"),
    ("バッグ", "包袋", "bag"),
    ("タオル", "毛巾", "towel"),
    ("ポーチ", "收纳袋", "pouch"),
    ("珪藻土", "硅藻土", "diatomite"),
    ("水切りマット", "沥水垫", "dish drying mat"),
    ("水切り", "沥水", "draining"),
    ("キッチン", "厨房", "kitchen"),
    ("収納", "收纳", "storage organizer"),
    ("ラック", "置物架", "storage rack"),
    ("マット", "功能垫", "mat"),
    ("ホルダー", "支架/收纳座", "holder"),
    ("シリコン", "硅胶", "silicone"),
    ("ペット", "宠物", "pet"),
    ("猫", "猫咪", "cat"),
    ("犬", "狗狗", "dog"),
    ("車載", "车载", "car"),
    ("防災", "防灾应急", "emergency preparedness"),
    ("防寒", "防寒保暖", "winter thermal"),
    ("加湿器", "加湿器", "humidifier"),
    ("キャンプ", "露营户外", "camping"),
    ("ギフト", "礼品", "gift"),
    ("クリスマス", "圣诞", "christmas"),
    ("新生活", "新生活季", "new home essentials"),
    ("浴室", "浴室", "bathroom"),
    ("掃除", "清洁", "cleaning"),
]

_JP_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _platform(pid: str, name: str, group: str, default_checked: bool, query_tpl: str, desc: str) -> Dict[str, Any]:
    return {
        "id": pid,
        "name": name,
        "group": group,  # core | local | social
        "default_checked": default_checked,
        "query_tpl": query_tpl,
        "desc": desc,
    }


def _build_site_platforms(country_en: str, aba_label: str, local_platforms: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        _platform("amazon_aba", aba_label, "core", True, f"Amazon {country_en} best sellers trending product", "查看公开榜单中的商品搜索词"),
        _platform("tiktok_shop", "TikTok Shop 趋势报道", "core", True, f"TikTok Shop {country_en} viral trending products", "短视频带货爆单单品与趋势信号"),
        _platform("temu", "Temu 商品报道", "core", True, f"Temu {country_en} best selling trending products", "高性价比跑量款与半托管动向"),
        _platform("amz123_flash", "AMZ123 跨境爆品快讯", "core", True, "AMZ123 亚马逊 选品 爆品", "跨境行业每日实测爆品快讯拆解"),
        _platform("ebay", f"eBay ({country_en}) 热销趋势", "core", False, f"eBay {country_en} trending top selling products", "刚需配件、维修替换件与垂类高溢价品"),
        _platform("etsy", "Etsy 手工/定制/礼品风向", "core", False, f"Etsy {country_en} trending handmade personalized gifts", "高溢价设计感、节日礼品与微定制创意"),
        *local_platforms,
        _platform("crowdfunding", "Kickstarter / Indiegogo 众筹新品", "social", False, "Kickstarter OR Indiegogo funded gadget trending product", "海外早期极客创新与结构微创新风向"),
        _platform("reddit", "Reddit 真实买家痛点与好物", "social", False, "BuyItForLife AmazonFinds product", "Arctic Shift 公开存档高赞痛点与好物推荐"),
        _platform("pinterest", "Pinterest 审美与季节灵感", "social", False, "Pinterest trending home decor kitchen organizer gift ideas", "家居装饰、节日美学与视觉款式风向"),
        _platform("ins_fb", "Instagram / Facebook 社媒爆款", "social", False, "Instagram Facebook viral DTC ecommerce gadget product", "独立站热投单品与社交裂变爆款"),
    ]


MARKETPLACE_CATALOG: Dict[str, Dict[str, Any]] = {
    "US": {
        "code": "US",
        "label": "美国站 (US)",
        "country_en": "US",
        "currency": "USD",
        "symbol": "$",
        "amazon_domain": "amazon.com",
        "amz123_aba_url": "https://www.amz123.com/usatopkeywords",
        "gnews": {"hl": "en-US", "gl": "US", "ceid": "US:en"},
        "default_price_band": "$18–$45",
        "platforms": _build_site_platforms(
            "US",
            "Amazon US ABA 热搜飙升词 (Top 200)",
            [
                _platform("walmart_us", "Walmart 美国站热销趋势", "local", False, "Walmart US best selling trending home kitchen products", "北美商超同步刚需与家庭日用风向"),
                _platform("target_us", "Target 美国热卖与季节限定", "local", False, "Target US best selling trending home kitchen storage products", "大众零售季节陈列与家居爆品风向"),
                _platform("costco_us", "Costco 仓储会员爆款", "local", False, "Costco US trending home kitchen storage organization products", "大包装家庭刚需与高性价比件套"),
                _platform("bestbuy_us", "Best Buy 家电数码趋势", "local", False, "Best Buy US trending smart home gadgets accessories", "小家电、智能家居与配件趋势"),
                _platform("home_depot_us", "Home Depot 家装五金热卖", "local", False, "Home Depot US trending storage organizer garage tools", "家装收纳、车库工具与庭院用品"),
                _platform("lowes_us", "Lowe's 庭院与家居改造", "local", False, "Lowes US trending home decor garden storage products", "美国家庭庭院改造与户外季节品"),
                _platform("wayfair_us", "Wayfair 家具家居趋势", "local", False, "Wayfair US trending furniture storage organizer home decor", "大件家居、收纳与空间美化趋势"),
                _platform("chewy_us", "Chewy 宠物用品热销", "local", False, "Chewy US trending pet supplies dog cat products", "北美宠物食品容器、玩具与出行用品"),
                _platform("macys_us", "Macy's 家居与礼赠趋势", "local", False, "Macys US trending home kitchen gift housewarming products", "百货礼赠季与家居升级消费"),
                _platform("sephora_us", "Sephora / Ulta 美妆个护风向", "local", False, "Sephora Ulta US trending beauty skincare tools organizers", "美妆个护工具与收纳礼盒风向"),
            ],
        ),
    },
    "UK": {
        "code": "UK",
        "label": "英国站 (UK)",
        "country_en": "UK",
        "currency": "GBP",
        "symbol": "£",
        "amazon_domain": "amazon.co.uk",
        "amz123_aba_url": "https://www.amz123.com/uktopkeywords",
        "gnews": {"hl": "en-GB", "gl": "GB", "ceid": "GB:en"},
        "default_price_band": "£16–£38",
        "platforms": _build_site_platforms(
            "UK",
            "Amazon UK ABA 热搜飙升词 (Top 200)",
            [
                _platform("uk_local", "Argos / OnBuy / John Lewis 本土热卖", "local", True, "Argos OR OnBuy OR John Lewis UK bestselling trending products", "英国本土零售热销与季节性家居礼品偏好"),
                _platform("wayfair_uk", "Wayfair UK 家居趋势", "local", True, '"Wayfair" UK (furniture OR storage OR sofa OR rug OR garden)', "英国家具、家居收纳和庭院用品的公开报道，非站内销量榜"),
                _platform("argos_uk", "Argos 英国目录零售热卖", "local", False, "Argos UK trending home storage kitchen garden products", "英国家庭日用、小空间收纳与季节品"),
                _platform("onbuy_uk", "OnBuy 英国在线热卖", "local", False, "OnBuy UK trending home kitchen gadget products", "英国新兴平台热卖与性价比款"),
                _platform("john_lewis_uk", "John Lewis 百货家居趋势", "local", False, "John Lewis UK trending home storage kitchen bedding products", "英式中高端家居与礼赠偏好"),
                _platform("tesco_uk", "Tesco 商超季节热卖", "local", False, "Tesco UK trending kitchen storage garden home products", "英国家庭刚需与节庆档期风向"),
                _platform("currys_uk", "Currys 家电数码趋势", "local", False, "Currys UK trending smart home small appliance gadgets", "英国家电、小电器与配件趋势"),
                _platform("bq_uk", "B&Q 家装园艺热卖", "local", False, "B and Q UK trending garden storage diy home products", "英国园艺、收纳与家装工具"),
                _platform("next_uk", "Next 家居与礼赠趋势", "local", False, "Next UK trending home decor storage gift products", "英国家居软装与节日礼赠"),
                _platform("boots_uk", "Boots 个护美妆风向", "local", False, "Boots UK trending beauty skincare gifts products", "英式个护、美妆工具与礼盒"),
                _platform("dunelm_uk", "Dunelm 家居布艺热卖", "local", False, "Dunelm UK trending bedding curtains storage home products", "英国家纺、布艺与收纳用品"),
            ],
        ),
    },
    "DE": {
        "code": "DE",
        "label": "德国/欧洲站 (DE)",
        "country_en": "Germany",
        "currency": "EUR",
        "symbol": "€",
        "amazon_domain": "amazon.de",
        "amz123_aba_url": "https://www.amz123.com/detopkeywords",
        "gnews": {"hl": "de", "gl": "DE", "ceid": "DE:de"},
        "default_price_band": "€18–€45",
        "platforms": _build_site_platforms(
            "Germany",
            "Amazon DE ABA 热搜飙升词 (Top 200)",
            [
                _platform("de_local", "OTTO / Kaufland / Idealo 本土热卖", "local", True, "OTTO OR Kaufland Bestseller Haushalt Garten Trends", "德国本土家电、庭院园艺与耐用消费品风向"),
                _platform("otto_de", "OTTO 德国家居热卖", "local", False, "OTTO Bestseller Haushalt Küche Aufbewahrung Garten", "德国家居、厨房收纳与庭院用品"),
                _platform("kaufland_de", "Kaufland 商超季节趋势", "local", False, "Kaufland Bestseller Haushalt Garten Technik Trends", "德国大众商超刚需与季节品"),
                _platform("idealo_de", "Idealo 比价热销趋势", "local", False, "Idealo Bestseller Haushalt Küche Garten Produkte", "德国价格敏感型热销与比价风向"),
                _platform("mediamarkt_de", "MediaMarkt 家电数码", "local", False, "MediaMarkt Bestseller Haushaltsgeräte Technik Zubehör", "德国家电、小电器与科技配件"),
                _platform("lidl_de", "Lidl 德国家居季节热卖", "local", False, "Lidl Deutschland Aktion Haushalt Garten Organizer", "德国家庭实用品与季节促销"),
                _platform("rossmann_de", "Rossmann 个护家清风向", "local", False, "Rossmann Bestseller Haushalt Pflege Organizer", "德国个护、家清与收纳需求"),
                _platform("tchibo_de", "Tchibo 生活家居趋势", "local", False, "Tchibo Kaffee Haushalt Küche Geschenk Trends", "德式咖啡家居与礼赠生活品"),
                _platform("hornbach_de", "Hornbach 园艺家装热卖", "local", False, "Hornbach Garten Haushalt Aufbewahrung Werkzeug", "德国庭院园艺、家装与工具"),
                _platform("westwing_de", "Westwing 家居美学趋势", "local", False, "Westwing Home Decor Aufbewahrung Küche Trends", "德国中高端家居装饰与收纳美学"),
                _platform("alibaba_de", "德国跨境平台热卖报道", "local", False, "Deutschland Amazon Temu Bestseller Haushalt Küche Trends", "德国跨境电商爆品与消费趋势"),
                _platform("dm_de", "dm 德国日用个护趋势", "local", False, "dm Deutschland Haushalt Pflege Aufbewahrung Trends", "德国日用个护与家庭清洁用品"),
            ],
        ),
    },
    "JP": {
        "code": "JP",
        "label": "日本站 (JP)",
        "country_en": "Japan",
        "currency": "JPY",
        "symbol": "¥",
        "amazon_domain": "amazon.co.jp",
        "amz123_aba_url": "https://www.amz123.com/jptopkeywords",
        "gnews": {"hl": "ja", "gl": "JP", "ceid": "JP:ja"},
        "default_price_band": "¥2,400–¥5,800",
        "platforms": _build_site_platforms(
            "Japan",
            "Amazon JP ABA 热搜飙升词 (Top 200)",
            [
                _platform("jp_rakuten_yahoo", "楽天市場 / Yahoo!ショッピング 热卖", "local", True, "楽天市場 Yahooショッピング 売れ筋 便利グッズ 収納", "日本精致收纳、防灾应急、省空间小家电风向"),
                _platform("jp_makuake", "Makuake / CAMPFIRE 日本众筹新品", "local", True, "Makuake OR CAMPFIRE 人気 プロダクト ガジェット", "日系高溢价生活微创新与极客众筹爆款"),
                _platform("jp_rakuten", "楽天市場 日用品热卖", "local", False, "楽天市場 ランキング 収納 キッチン 便利グッズ", "日本乐天榜单与家庭日用品"),
                _platform("jp_yahoo", "Yahoo!ショッピング 热卖", "local", False, "Yahooショッピング 売れ筋 収納 キッチン 家電", "日本雅虎商城热销与季节品"),
                _platform("jp_nitori", "ニトリ 家居收纳趋势", "local", False, "ニトリ 新商品 収納 インテリア 便利グッズ", "日式极简收纳与空间利用"),
                _platform("jp_zozotown", "ZOZOTOWN 时尚外设趋势", "local", False, "ZOZOTOWN トレンド ファッション 小物 バッグ", "日本服饰配件与时尚小物风向"),
                _platform("jp_loft", "ロフト 生活杂货季节新品", "local", False, "ロフト 新商品 雑貨 収納 文房具 ギフト", "日式文具、杂货与季节礼赠"),
                _platform("jp_tokyu_hands", "東急ハンズ 生活创意热卖", "local", False, "東急ハンズ 人気 雑貨 便利グッズ 収納", "日本生活创意与功能改良品"),
                _platform("jp_bellemaison", "ベルメゾン 通販热卖", "local", False, "ベルメゾン 人気 収納 インテリア 便利グッズ", "日本邮购渠道家庭收纳与服饰"),
                _platform("jp_don_quijote", "ドン・キホーテ 热点新品", "local", False, "ドンキホーテ 新商品 便利グッズ 日用品 収納", "日本话题新品与高性价比日用品"),
                _platform("jp_iris", "アイリスオーヤマ 生活家电", "local", False, "アイリスオーヤマ 新商品 収納 家電 便利グッズ", "日本实用收纳与生活小家电"),
            ],
        ),
    },
    "CA": {
        "code": "CA",
        "label": "加拿大站 (CA)",
        "country_en": "Canada",
        "currency": "CAD",
        "symbol": "C$",
        "amazon_domain": "amazon.ca",
        "amz123_aba_url": "https://www.amz123.com/catopkeywords",
        "gnews": {"hl": "en-CA", "gl": "CA", "ceid": "CA:en"},
        "default_price_band": "C$22–C$55",
        "platforms": _build_site_platforms(
            "Canada",
            "Amazon CA ABA 热搜飙升词 (Top 200)",
            [
                _platform("ca_local", "Canadian Tire / Walmart CA 本土热卖", "local", True, "Canadian Tire OR Walmart Canada trending home outdoor winter products", "严冬防寒除雪、车载应急与露营庭院刚需"),
                _platform("canadian_tire_ca", "Canadian Tire 户外与汽车热卖", "local", False, "Canadian Tire Canada trending auto winter outdoor products", "加拿大冬季车载、除雪与户外用品"),
                _platform("walmart_ca", "Walmart Canada 家庭热卖", "local", False, "Walmart Canada trending home kitchen storage winter products", "加拿大日常家庭刚需与季节品"),
                _platform("bestbuy_ca", "Best Buy Canada 数码家电", "local", False, "Best Buy Canada trending smart home gadgets accessories", "加拿大数码家电与智能家居配件"),
                _platform("home_depot_ca", "Home Depot Canada 家装园艺", "local", False, "Home Depot Canada trending garden storage tools products", "加拿大家装、园艺与收纳"),
                _platform("winners_ca", "Winners / Marshalls 家居折扣", "local", False, "Winners Marshalls Canada trending home decor kitchen gifts", "加拿大折扣百货家居与礼赠"),
                _platform("indigo_ca", "Indigo 书店礼品与文创", "local", False, "Indigo Canada trending gifts stationery home products", "加拿大文创、书籍周边与礼品"),
                _platform("sportchek_ca", "Sport Chek 运动户外", "local", False, "Sport Chek Canada trending outdoor camping fitness gear", "加拿大露营徒步与冬季运动"),
                _platform("wayfair_ca", "Wayfair Canada 家居趋势", "local", False, "Wayfair Canada trending furniture storage home decor", "加拿大家具、收纳与软装"),
                _platform("staples_ca", "Staples Canada 办公学习", "local", False, "Staples Canada trending office school desk organizer products", "加拿大办公、返校与桌面收纳"),
                _platform("sephora_ca", "Sephora Canada 美妆个护", "local", False, "Sephora Canada trending beauty skincare tools products", "加拿大美妆个护工具与礼盒"),
            ],
        ),
    },
    "AU": {
        "code": "AU",
        "label": "澳洲站 (AU)",
        "country_en": "Australia",
        "currency": "AUD",
        "symbol": "A$",
        "amazon_domain": "amazon.com.au",
        "amz123_aba_url": "",
        "gnews": {"hl": "en-AU", "gl": "AU", "ceid": "AU:en"},
        "default_price_band": "A$25–A$65",
        "platforms": _build_site_platforms(
            "Australia",
            "Amazon AU 热销类目趋势",
            [
                _platform("au_local", "Kogan / Bunnings / Kmart 澳洲零售", "local", True, "Bunnings OR Kmart OR Kogan Australia storage OR organiser OR garden OR camping", "南半球反季节户外、烧烤露营、园艺五金机会"),
                _platform("kogan_au", "Kogan 澳洲电商热卖", "local", False, "Kogan Australia trending home kitchen storage gadgets", "澳洲电商性价比款与生活小物"),
                _platform("bunnings_au", "Bunnings 园艺五金热卖", "local", False, "Bunnings Australia trending garden storage outdoor tools", "澳洲庭院园艺、烧烤与户外用品"),
                _platform("kmart_au", "Kmart 澳洲家居热卖", "local", False, "Kmart Australia trending home storage kitchen organiser products", "澳洲平价家居收纳与季节品"),
                _platform("target_au", "Target Australia 家居趋势", "local", False, "Target Australia trending home storage kitchen decor products", "澳洲大众家居与季节装饰"),
                _platform("bigw_au", "Big W 家庭百货热卖", "local", False, "Big W Australia trending home kitchen outdoor products", "澳洲家庭百货与夏日户外用品"),
                _platform("myer_au", "Myer 百货礼赠趋势", "local", False, "Myer Australia trending home gifts kitchen products", "澳洲百货礼赠与家居升级"),
                _platform("harveynorman_au", "Harvey Norman 家电家具", "local", False, "Harvey Norman Australia trending small appliances home products", "澳洲家电、家具与家居升级"),
                _platform("thegoodguys_au", "The Good Guys 小家电趋势", "local", False, "The Good Guys Australia trending kitchen appliances gadgets", "澳洲厨房小家电与生活科技"),
                _platform("catch_au", "Catch 澳洲线上折扣热卖", "local", False, "Catch Australia trending home kitchen storage products", "澳洲线上折扣爆款与家居好物"),
                _platform("temple_webster_au", "Temple & Webster 家居美学", "local", False, "Temple and Webster Australia trending home decor furniture products", "澳洲家居装饰与家具美学"),
            ],
        ),
    },
}


def normalize_site(site: str) -> str:
    s = (site or "US").strip().upper()
    return s if s in MARKETPLACE_CATALOG else "US"


def get_site_catalog(site: str) -> Dict[str, Any]:
    code = normalize_site(site)
    return dict(MARKETPLACE_CATALOG[code])


def calc_cost_tier(platform_count: int, include_mcp: bool = False) -> Dict[str, Any]:
    effective = max(0, int(platform_count)) + (2 if include_mcp else 0)
    if effective <= 3:
        return {"tier": "light", "label": "轻量极速", "estimated_seconds": "3–6 秒"}
    if effective <= 6:
        return {"tier": "balanced", "label": "均衡标准", "estimated_seconds": "6–12 秒"}
    return {"tier": "deep", "label": "全渠道深扫", "estimated_seconds": "12–20 秒"}


def is_clean_product_signal(text: str, site: str = "US") -> bool:
    s = re.sub(r"\s+", " ", (text or "")).strip()
    if len(s) < 2:
        return False
    if MONOPOLY_BRAND_RE.search(s):
        return False
    if NON_PRODUCT_NOISE_RE.search(s):
        return False
    # 至少含有字母（含德语等拉丁扩展字符）、日文假名或中日汉字之一
    if not re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ\u3040-\u30ff\u4e00-\u9fff]", s):
        return False
    return True


# 综合热搜和新闻也含大量影视、事件与泛人群词。仅在能提取商品名时才送入候选池。
_CONTEXT_TERMS = set("""
christmas holiday halloween winter summer heated cooling storage kitchen bathroom splash drying
diatomite garden coffee pet dog cat car travel makeup gift silicone set kit outdoor camping fitness baby office
""".split())
PRODUCT_WORDS = set(EN_GLOSS) - _CONTEXT_TERMS
_DE_PRODUCTS = set(DE_GLOSS) - {"geschenk", "weihnachten", "garten", "küche", "badezimmer", "hund", "katze", "auto", "silikon"}
_JP_PRODUCTS = {word for word, _, _ in JP_GLOSS} - {
    "キッチン", "シリコン", "ペット", "猫", "犬", "車載", "防災", "防寒", "キャンプ",
    "ギフト", "クリスマス", "新生活", "浴室", "掃除", "珪藻土",
}
CN_PRODUCT = re.compile(
    r"[一-鿿A-Za-z]{1,12}(?:收纳包|收纳盒|置物架|支架|挂钩|玩具|水壶|风扇|背包|手套|毛巾|"
    r"枕头|抱枕|贴纸|套装|耳机|加湿器|清洁器|充电器|灯|垫|刷|杯|毯|罩|袋|夹|鞋|袜|帽|伞)"
)


def english_gloss_key(word: str) -> str:
    key = word.lower()
    if key == "shelves":
        return "shelf"
    if key in EN_GLOSS:
        return key
    if key.endswith("es") and key[:-2] in EN_GLOSS:
        return key[:-2]
    return key[:-1] if key.endswith("s") else key


def has_product_noun(text: str, site: str) -> bool:
    if any(english_gloss_key(tok) in PRODUCT_WORDS for tok in re.findall(r"[a-zA-Z]+", text)):
        return True
    if site == "DE":
        return any(word in text.lower() for word in _DE_PRODUCTS)
    if site == "JP":
        # 色名「ブラック」中也有「ラック」，不代表出现了置物架。
        return any(word in text.replace("ブラック", "") for word in _JP_PRODUCTS)
    return bool(CN_PRODUCT.search(text))


def recommend_pack_id(text: str, platform_id: str = "") -> str:
    if platform_id == "reddit":
        return "voc-reddit-lead"
    if SEASONAL_HINT_RE.search(text or ""):
        return "seasonal-window"
    if PAIN_HINT_RE.search(text or ""):
        return "pb04-pain-point"
    return "starsky-s1-quick"


def _gloss_en_term(term: str) -> str:
    tokens = [t.lower() for t in re.findall(r"[A-Za-z]+", term or "")]
    hits: List[str] = []
    for tok in tokens:
        zh = EN_GLOSS.get(english_gloss_key(tok))
        if zh and zh not in hits:
            hits.append(zh)
    return "".join(hits[:3]) if hits else ""


def _gloss_de_term(term: str) -> Tuple[str, str]:
    low = (term or "").lower()
    zh_parts: List[str] = []
    en_parts: List[str] = []
    for de_word, (zh, en) in DE_GLOSS.items():
        if de_word in low:
            if zh not in zh_parts:
                zh_parts.append(zh)
            if en not in en_parts:
                en_parts.append(en)
    if not zh_parts:
        zh_en = _gloss_en_term(term)
        if zh_en:
            zh_parts.append(zh_en)
    return ("".join(zh_parts[:3]), " ".join(en_parts[:4]))


def _gloss_jp_term(term: str) -> Tuple[str, str]:
    zh_parts: List[str] = []
    en_parts: List[str] = []
    remaining = term.replace("ブラック", "")
    for jp_tok, zh, en in JP_GLOSS:
        if jp_tok in remaining:
            remaining = remaining.replace(jp_tok, "")
            if zh not in zh_parts:
                zh_parts.append(zh)
            if en not in en_parts:
                en_parts.append(en)
    return ("".join(zh_parts[:3]), " ".join(en_parts[:4]))


def normalize_signal_keywords(
    raw_term: str,
    site: str = "US",
    title_zh_hint: str = "",
    platform_id: str = "",
) -> Dict[str, str]:
    """将原始榜单热词或标题拆解为三语词槽：
    - keyword_market：查目标站亚马逊趋势与竞争的本土买家用词（JP保留日语、DE保留德语、其余英语）
    - keyword_en：查英文 Reddit / 通用美国专利的英语辅助词
    - keyword_zh：查 1688 货源的简洁中文商品词
    - title_zh：前端展示用中英/中日对照标题
    """
    code = normalize_site(site)
    term = re.sub(r"\s+", " ", (raw_term or "")).strip()[:80]
    hint_zh = re.sub(r"\s+", " ", (title_zh_hint or "")).strip()[:60]
    pack_id = recommend_pack_id(f"{term} {hint_zh}", platform_id=platform_id)

    if platform_id == "amz123_flash" and hint_zh:
        return {"keyword_market": "", "keyword_en": "", "keyword_zh": hint_zh,
                "title_zh": hint_zh, "recommended_pack_id": pack_id}

    if code == "JP":
        zh_gloss, en_gloss = _gloss_jp_term(term)
        kw_market = term
        kw_zh = hint_zh or zh_gloss or (term if _CJK_RE.search(term) and not _JP_KANA_RE.search(term) else "")
        kw_en = en_gloss or (term if re.fullmatch(r"[A-Za-z0-9\s\-&']+", term) else "")
        title_zh = hint_zh or (f"{zh_gloss} ({term})" if zh_gloss else term)
        return {
            "keyword_market": kw_market,
            "keyword_en": kw_en,
            "keyword_zh": kw_zh,
            "title_zh": title_zh,
            "recommended_pack_id": pack_id,
        }

    if code == "DE":
        zh_gloss, en_gloss = _gloss_de_term(term)
        kw_market = term
        kw_en = en_gloss or (term if _gloss_en_term(term) else "")
        kw_zh = hint_zh or zh_gloss
        title_zh = hint_zh or (f"{zh_gloss} ({term})" if zh_gloss else term)
        return {
            "keyword_market": kw_market,
            "keyword_en": kw_en,
            "keyword_zh": kw_zh,
            "title_zh": title_zh,
            "recommended_pack_id": pack_id,
        }

    # US / UK / CA / AU（英语站点）
    has_cjk = bool(_CJK_RE.search(term))
    if has_cjk and not re.search(r"[A-Za-z]{3,}", term):
        # 中文快讯词（如 AMZ123 爆品快讯）
        return {
            "keyword_market": "",
            "keyword_en": "",
            "keyword_zh": hint_zh or term[:24],
            "title_zh": hint_zh or term,
            "recommended_pack_id": pack_id,
        }

    zh_gloss = _gloss_en_term(term)
    title_zh = hint_zh or (f"{zh_gloss} ({term})" if zh_gloss else term)
    return {
        "keyword_market": term,
        "keyword_en": term,
        "keyword_zh": hint_zh or zh_gloss,
        "title_zh": title_zh,
        "recommended_pack_id": pack_id,
    }


def make_signal_id(site: str, platform_id: str, term: str) -> str:
    raw = f"{site}|{platform_id}|{term}".encode("utf-8")
    return "sig_" + hashlib.sha256(raw).hexdigest()[:10]


_INTENT_SIGNAL_RE = re.compile(
    r"\b(looking for|where to buy|alternative|replace|pain|leak|broken|best\s+\w+\s+for|recommend|fix)\b|"
    r"求推荐|平替|痛点|防漏|改良|替换件|配件",
    re.I,
)


def classify_radar_signal_tag(text: str, platform_id: str = "", track: str = "free_skill") -> Dict[str, Any]:
    """轻量可复用传播/意图初判标签：仅作雷达卡片视觉提示，不替代证伪核验。"""
    if platform_id == "reddit" or _INTENT_SIGNAL_RE.search(text or ""):
        return {"kind": "buyer_intent", "label": "买家意图线索"}
    if platform_id == "amazon_aba" or track == "mcp":
        return {"kind": "market_signal", "label": "平台需求/实测线索"}
    return {"kind": "media_propagation", "label": "素材传播（仅线索）"}
