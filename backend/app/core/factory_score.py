# -*- coding: utf-8 -*-
"""1688 工厂配合度七维评分（页面信号初评，待厂家确认）与痛点微改良建议。

数据来源：1688 搜索/详情返回的真实字段（报价、MOQ、标题、卖点、详情摘要、公司名等）。
规则：不编造页面没有的数据；没有信号的一维给基础分并标注「页面未见，待厂家确认」。
"""
from __future__ import annotations

import re
import statistics
from typing import Any, Dict, List, Optional

DIMENSIONS = [
    ("price", "价格竞争力"),
    ("moq", "起订门槛"),
    ("custom", "定制/贴牌配合度"),
    ("sample", "打样拿样支持"),
    ("delivery", "交期与现货稳定"),
    ("crossborder", "跨境/贴标经验"),
    ("quality", "资质与品控信号"),
]

_CUSTOM_RE = re.compile(r"(定制|贴牌|来图|来样|logo|oem|odm|开模|改款|改色|丝印|刺绣|镭雕|印字|定制包装|支持定制|private label)", re.I)
_SAMPLE_RE = re.compile(r"(打样|样品|拿样|寄样|sample|首单|小单|一件代发|拿样)", re.I)
_DELIVERY_RE = re.compile(r"(48小时|当日发|当天发|次日发|现货|闪电发|极速发|常发|快递|准时|发货|交期|in stock|ready to ship)", re.I)
_FAST_DELIVERY_RE = re.compile(r"(48小时|当日发|当天发|次日发|闪电发|极速发|现货|in stock)", re.I)
_CROSS_RE = re.compile(r"(跨境|亚马逊|amazon|贴标|fba|一件代发|外贸|出口|速卖通|ebay|temu|独立站|tiktok|shopee|lazada|cross[-\s]?border)", re.I)
_QUALITY_RE = re.compile(r"(实力商家|超级工厂|源头工厂|深度验厂|牛头标|诚信通|iso\d*|ce认证|fda|lfgb|rohs|质检|认证|验厂|专利|自有品牌|品牌授权|工厂直供|生产厂家|源头厂家)", re.I)
_PRICE_KEYS = ("price_cny", "price", "price_hint", "price_display", "min_price", "offer_price", "price_min", "unit_price", "wholesale_price")
_MOQ_KEYS = ("moq", "begin_amount", "min_order", "start_amount", "offerBeginAmount", "minimum_order", "purchase_quantity")
_TITLE_KEYS = ("title", "subject", "name", "product_name", "offer_title")
_URL_KEYS = ("url", "link", "offer_url", "detail_url", "product_url")
_ID_KEYS = ("offer_id", "offerId", "product_id", "goods_id", "id")
_SUPPLIER_KEYS = ("supplier", "company", "company_name", "shop_name", "seller", "shop", "factory")
_SALES_KEYS = ("sales_30d", "sales_of_30d", "sold_30d", "sale_num", "sales", "monthly_sales", "sold")


def _f(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v else None
    s = str(v).strip().replace(",", "").replace("¥", "").replace("￥", "").strip()
    m = re.search(r"\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group())
    except ValueError:
        return None


def _first(d: Dict[str, Any], keys: tuple) -> Any:
    for k in keys:
        if d.get(k) not in (None, "", [], {}):
            return d[k]
    return None


def _walk_dicts(obj: Any, depth: int = 0) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if depth > 6:
        return out
    if isinstance(obj, dict):
        out.append(obj)
        for v in obj.values():
            out.extend(_walk_dicts(v, depth + 1))
    elif isinstance(obj, list):
        for v in obj[:200]:
            out.extend(_walk_dicts(v, depth + 1))
    return out


def _row_text(row: Dict[str, Any]) -> str:
    parts = []
    for k in ("title", "subject", "name", "product_name", "card_text", "tags", "tag", "tags_text",
              "description", "selling_point", "summary", "company", "supplier", "shop_name", "location"):
        v = row.get(k)
        if isinstance(v, list):
            parts.extend(str(x) for x in v if x)
        elif isinstance(v, str) and v.strip():
            parts.append(v.strip())
    return " ".join(parts)[:1200]


def extract_offers(payload: Any) -> List[Dict[str, Any]]:
    """从 1688 search / offer 返回中抽取去重后的供应商报价列表（兼容 Sorftime 与本地 1688_scraper）。"""
    if isinstance(payload, str):
        try:
            import json
            payload = json.loads(payload)
        except Exception:
            return []
    rows: List[Dict[str, Any]] = []
    seen = set()
    for d in _walk_dicts(payload):
        title = _first(d, _TITLE_KEYS)
        price = _f(_first(d, _PRICE_KEYS))
        moq = _f(_first(d, _MOQ_KEYS))
        oid = str(_first(d, _ID_KEYS) or "").strip()
        url = str(_first(d, _URL_KEYS) or "").strip()
        if not title or (price is None and moq is None and not oid and not url):
            continue
        # 过滤掉明显不是 offer 的上下文对象（如只有 company 的 root 节点）
        if price is None and moq is None and not url and not oid:
            continue
        key = oid or url or f"{title}|{price}|{moq}"
        if key in seen:
            continue
        seen.add(key)
        text = _row_text(d)
        supplier = _first(d, _SUPPLIER_KEYS)
        sales = _f(_first(d, _SALES_KEYS))
        title_s = str(title).strip()
        if not title_s:
            continue
        rows.append({
            "offer_id": oid or None,
            "url": url or None,
            "title": title_s[:180],
            "price_cny": price,
            "moq": moq,
            "supplier": str(supplier).strip()[:80] if isinstance(supplier, str) and supplier.strip() else None,
            "sales_30d": sales,
            "location": str(d.get("location") or "").strip()[:60] or None,
            "company": str(d.get("company") or d.get("company_name") or "").strip()[:80] or None,
            "text": text,
            "image": str(_first(d, ("image", "photo", "img", "pic", "main_image")) or "").strip() or None,
        })
    # 过滤掉只有价格但没有标题/供应商的空壳
    return [r for r in rows if r["title"]]


def _score_from_signals(score: int, evidence: str, missing: bool = True) -> Dict[str, Any]:
    return {"score": max(1, min(5, int(score))), "evidence": evidence, "needs_confirmation": missing}


def score_offer(offer: Dict[str, Any], median_price: Optional[float] = None,
                target_batch: int = 300) -> Dict[str, Any]:
    """对单个 1688 offer 做七维 1–5 分初评（页面信号，待厂家确认）。"""
    dims: Dict[str, Dict[str, Any]] = {}
    price = offer.get("price_cny")
    if price and median_price and median_price > 0:
        ratio = price / median_price
        if ratio <= 0.80:
            s, ev = 5, f"报价 ¥{price:g} 为短名单中位价 ¥{median_price:g} 的 {ratio:.2f}×，价格优势明显"
        elif ratio <= 0.95:
            s, ev = 4, f"报价 ¥{price:g} 低于中位价 ¥{median_price:g}（{ratio:.2f}×）"
        elif ratio <= 1.10:
            s, ev = 3, f"报价 ¥{price:g} 接近中位价 ¥{median_price:g}（{ratio:.2f}×）"
        elif ratio <= 1.30:
            s, ev = 2, f"报价 ¥{price:g} 高于中位价 ¥{median_price:g}（{ratio:.2f}×）"
        else:
            s, ev = 1, f"报价 ¥{price:g} 明显高于中位价 ¥{median_price:g}（{ratio:.2f}×）"
        dims["price"] = _score_from_signals(s, ev, False)
    elif price:
        dims["price"] = _score_from_signals(3, f"有报价 ¥{price:g}，但缺少同批可比价", True)
    else:
        dims["price"] = _score_from_signals(2, "页面未显示明确报价，待确认", True)

    moq = offer.get("moq")
    if moq is not None and moq > 0:
        if moq <= 50:
            s, ev = 5, f"起订 {moq:g} 件，试单门槛低"
        elif moq <= 100:
            s, ev = 4, f"起订 {moq:g} 件，小单友好"
        elif moq <= target_batch:
            s, ev = 3, f"起订 {moq:g} 件，与首批 {target_batch} 件预算匹配"
        elif moq <= target_batch * 3:
            s, ev = 2, f"起订 {moq:g} 件，高于首批建议 {target_batch} 件，可谈小单"
        else:
            s, ev = 1, f"起订 {moq:g} 件，明显高于首批 {target_batch} 件，压货风险高"
        dims["moq"] = _score_from_signals(s, ev, False)
    else:
        dims["moq"] = _score_from_signals(2, "页面未显示起订量，待向工厂确认", True)

    text = str(offer.get("text") or offer.get("title") or "")
    custom_hits = sorted(set(m.group(0) for m in _CUSTOM_RE.finditer(text)))
    if custom_hits:
        s = 5 if len(custom_hits) >= 2 else 4
        dims["custom"] = _score_from_signals(s, f"页面出现定制信号：{'、'.join(custom_hits[:4])}", True)
    else:
        dims["custom"] = _score_from_signals(2, "页面未见 OEM/ODM/贴牌/改款字样，需直接问工厂是否支持微改良", True)

    sample_hits = sorted(set(m.group(0) for m in _SAMPLE_RE.finditer(text)))
    if sample_hits:
        s = 5 if len(sample_hits) >= 2 else 4
        dims["sample"] = _score_from_signals(s, f"页面出现打样/拿样信号：{'、'.join(sample_hits[:4])}", True)
    else:
        dims["sample"] = _score_from_signals(2, "页面未提及打样/拿样政策，需向工厂确认样品费与周期", True)

    delivery_hits = sorted(set(m.group(0) for m in _DELIVERY_RE.finditer(text)))
    fast_hit = bool(_FAST_DELIVERY_RE.search(text))
    sales = offer.get("sales_30d")
    if fast_hit:
        s = 5 if (delivery_hits and len(delivery_hits) >= 2) else 4
        ev = f"页面出现快速发货/现货信号：{'、'.join(delivery_hits[:3])}"
    elif delivery_hits:
        s, ev = 3, f"页面出现发货描述：{'、'.join(delivery_hits[:3])}"
    elif sales is not None and sales >= 500:
        s, ev = 4, f"页面显示近 30 天成交 {sales:g}，履约经验较充足"
    else:
        s, ev = 2, "页面未见明确交期/现货信号，需确认旺季排产与发货周期"
    if sales is not None and sales > 0:
        ev += f"；页面销量 {sales:g}"
    dims["delivery"] = _score_from_signals(s, ev, not bool(delivery_hits or (sales and sales >= 500)))

    cross_hits = sorted(set(m.group(0) for m in _CROSS_RE.finditer(text)))
    if cross_hits:
        s = 5 if len(cross_hits) >= 2 else 4
        dims["crossborder"] = _score_from_signals(s, f"页面出现跨境/贴标信号：{'、'.join(cross_hits[:5])}", True)
    else:
        dims["crossborder"] = _score_from_signals(2, "页面未见跨境/贴标/亚马逊供货经验，需确认能否贴 FNSKU 与箱唛", True)

    quality_hits = sorted(set(m.group(0) for m in _QUALITY_RE.finditer(text)))
    if quality_hits:
        s = 5 if len(quality_hits) >= 2 else 4
        dims["quality"] = _score_from_signals(s, f"页面出现资质/工厂信号：{'、'.join(quality_hits[:5])}", True)
    else:
        dims["quality"] = _score_from_signals(2, "页面未见验厂/认证/实力商家等信号，需索取资质与检测报告", True)

    overall = round(sum(d["score"] for d in dims.values()) / len(dims), 2)
    grade = "优先洽谈" if overall >= 4.2 else "可备选/需确认" if overall >= 3.4 else "谨慎/压价试样"
    checklist = build_confirmation_checklist(
        supplier_name=str(offer.get("supplier") or offer.get("company") or offer.get("title") or "该工厂")[:40],
        dims=dims,
    )
    return {
        "overall": overall,
        "grade": grade,
        # P0-3-6（XP-49）缺证护栏：页面信号初评阶段缺少 5 项硬证，严禁产出正式综合总分
        "scores_complete": False,
        "composite_score": None,
        "confirmation_checklist": checklist,
        "dimensions": [{"key": k, "name": name, **dims[k]} for k, name in DIMENSIONS],
        "needs_confirmation": sum(1 for d in dims.values() if d.get("needs_confirmation")),
        "source_note": "页面信号初评，待厂家确认；未经营业执照/目标SKU含税阶梯报价/寄样质检/交期/权属核实前，不计正式综合分",
    }


def build_confirmation_checklist(
    *,
    supplier_name: str = "该工厂",
    dims: Optional[Dict[str, Dict[str, Any]]] = None,
    proofs: Optional[Dict[str, bool]] = None,
) -> List[str]:
    """生成标准化厂家确认清单（XP-49：营业执照、目标 SKU 含税阶梯报价、寄样质检、交期、图片/专利权属）。"""
    p = proofs if isinstance(proofs, dict) else {}
    required = [
        ("business_license", f"向「{supplier_name}」索取营业执照与源头工厂资质（区分贸易商/代工厂）"),
        ("target_sku_tax_quote", f"向「{supplier_name}」索取目标 SKU 含税阶梯报价（100/300/500/1000 件分档，禁用页面串价）"),
        ("sample_qc", f"向「{supplier_name}」确认寄样费用、打样周期并安排收样质检"),
        ("lead_time_confirmed", f"向「{supplier_name}」书面确认旺季/常季大货交期与产能排期"),
        ("ip_image_ownership", f"向「{supplier_name}」确认公/私模权属、是否已申请专利及页面图片是否允许授权使用"),
    ]
    items = [msg for key, msg in required if not p.get(key)]
    if isinstance(dims, dict):
        if dims.get("custom", {}).get("needs_confirmation"):
            items.append(f"确认「{supplier_name}」是否支持微改款/丝印/定制彩盒及对应 MOQ")
        if dims.get("crossborder", {}).get("needs_confirmation"):
            items.append(f"确认「{supplier_name}」能否贴 FNSKU 与亚马逊外箱箱唛")
    return list(dict.fromkeys(items))


def score_shortlist(payload: Any, query: str = "", *, limit: int = 5,
                    target_batch: int = 300) -> Dict[str, Any]:
    offers = extract_offers(payload)
    prices = [o["price_cny"] for o in offers if o.get("price_cny")]
    median_price = round(statistics.median(prices), 2) if prices else None
    scored: List[Dict[str, Any]] = []
    for o in offers:
        sc = score_offer(o, median_price=median_price, target_batch=target_batch)
        scored.append({
            "rank": 0,
            "offer_id": o.get("offer_id"), "url": o.get("url"), "title": o.get("title"),
            "price_cny": o.get("price_cny"), "moq": o.get("moq"), "supplier": o.get("supplier"),
            "company": o.get("company"), "sales_30d": o.get("sales_30d"), "location": o.get("location"),
            "image": o.get("image"),
            **sc,
        })
    scored.sort(key=lambda x: (-x["overall"], x["price_cny"] if x.get("price_cny") else 1e9))
    shortlist = scored[:max(1, int(limit or 5))]
    for i, item in enumerate(shortlist, 1):
        item["rank"] = i
    return {
        "ok": bool(offers),
        "query": query,
        "count": len(offers),
        "median_price_cny": median_price,
        "target_batch": target_batch,
        "scores_complete": False,
        "shortlist": shortlist,
        "confirmation_checklist": (
            shortlist[0].get("confirmation_checklist") if shortlist else []
        ),
        "note": ("按页面可见信号做七维初评（1–5 分），未补齐 5 项硬证前 composite_score=None；不等于审厂结论"
                 if offers else "未从返回中识别出可评分的 1688 报价"),
    }


_APPAREL_RE = re.compile(
    r"(jumper|sweater|knit|knitwear|pullover|hoodie|shirt|t-shirt|apparel|clothing|garment|"
    r"dress|pants|jeans|coat|jacket|socks|pajamas|beanie|scarf|gloves|"
    r"套头衫|毛衣|针织衫|针织|卫衣|服装|衣服|衬衫|外套|连衣裙|裤子|袜子|睡衣|围巾|帽子|服饰)",
    re.I,
)
_KITCHEN_LIQUID_RE = re.compile(
    r"(bottle|cup|tumbler|mug|flask|jar|bento|lunch\s*box|container|kettle|dispenser|"
    r"水杯|杯子|饭盒|便当|保鲜盒|水壶|饮水|液|油壶|密封)",
    re.I,
)
_MOUNT_HOME_RE = re.compile(
    r"(shelf|rack|holder|caddy|hook|mount|organizer|tray|curtain|rod|stand|"
    r"挂架|置物架|收纳架|挂钩|理线槽|门帘|支架|挂篮|门底)",
    re.I,
)

_IMPROVE_MAP = [
    (r"(漏|leak|spill|洒)", "增加硅胶密封圈/防漏卡扣或一体成型结构，先打样做密封测试", {"general", "kitchen_liquid"}),
    (r"(滑|slip|slid)", "底部增加硅胶防滑垫或防滑纹理，确认湿水/油面摩擦系数", {"general", "kitchen_liquid", "home_mount"}),
    (r"(起球|缩水|偏小|偏大|尺码|线头|掉色|扎人|itch|itchy|shrink|pill|sizing|stitch|seam|fabric)",
     "向工厂明确克重与成分配比、做防起球/预缩水工艺并按目标站尺码表实测样衣（含缝线与洗水标检验）", {"apparel"}),
    (r"(易坏|易断|破|裂|break|flimsy|crack)", "加厚关键受力部位或改用玻纤/金属骨架，做跌落与承重测试", {"general", "kitchen_liquid", "home_mount"}),
    (r"(尺寸|size|too small|too large|fit)", "核对目标站主流尺寸规格并增加清晰尺码/规格对照说明，拿样实测公差", {"general", "apparel", "kitchen_liquid", "home_mount"}),
    (r"(难洗|难清洁|clean|wash|stain)", "优化易清洁工艺与洗涤说明，确保不藏污纳垢且经受常规清洗不变形", {"general", "kitchen_liquid", "home_mount"}),
    (r"(噪|noise|loud|quiet|静音)", "优化电机减震/加隔音棉或改静音结构，实测分贝值", {"general"}),
    (r"(味|odor|smell|smelly)", "确认环保无异味原料与通风散味工序，索取材质安全报告", {"general", "apparel", "kitchen_liquid", "home_mount"}),
    (r"(安装|装|install|mount)", "优化安装结构与附带说明书/配件，降低消费者安装门槛", {"general", "home_mount"}),
    (r"(电池|续航|charge|battery)", "升级电池容量或 USB-C 快充，标注实测续航与充电时间", {"general"}),
    (r"(收纳|storage|space|organize)", "增加可折叠/可叠放/多隔层设计，标注尺寸与承重", {"general", "home_mount"}),
]


def detect_category_bucket(category_hint: str = "") -> str:
    s = str(category_hint or "").strip()
    if not s:
        return "general"
    if _APPAREL_RE.search(s):
        return "apparel"
    if _KITCHEN_LIQUID_RE.search(s):
        return "kitchen_liquid"
    if _MOUNT_HOME_RE.search(s):
        return "home_mount"
    return "general"


def improvement_suggestions(pain_points: Optional[List[str]] = None, offers: Optional[List[Dict[str, Any]]] = None,
                             limit: int = 4, category_hint: str = "") -> List[str]:
    """把实测 VOC 痛点转成可向工厂询价/打样的微改良建议；无痛点样本时明确标「待补证」，绝不跨品类套用无关示例。"""
    bucket = detect_category_bucket(category_hint)
    out: List[str] = []
    for raw in (pain_points or []):
        p = str(raw).strip()
        if not p:
            continue
        action = None
        for pat, tip, allowed in _IMPROVE_MAP:
            if bucket not in allowed and bucket != "general":
                continue
            if re.search(pat, p, re.I):
                action = tip
                break
        if not action:
            if bucket == "apparel":
                action = "将该服装痛点写进打样单，向工厂核对面料克重/成分、尺码公差、缝线工艺与水洗测试，拿样衣试穿复核"
            else:
                action = "把该实测痛点写进打样需求书，要求工厂给出针对性改款方案与打样周期，拿样对比现款"
        out.append(f"针对「{p[:60]}」：{action}")
        if len(out) >= limit:
            break
    if not out:
        if bucket == "apparel":
            out.append("待补证（暂无足够评论痛点样本，建议先补采亚马逊 1–3 星差评再定改款；服装类可优先核对尺码偏码、面料缩水/起球、缝线做工与洗水标）")
        else:
            out.append("待补证（暂无足够评论痛点样本，建议先补采亚马逊 1–3 星差评或按本品类核心使用场景核对痛点，再向 2–3 家工厂提打样改良）")
    if offers:
        with_custom = sum(1 for o in offers if _CUSTOM_RE.search(str(o.get("text") or "")))
        if with_custom:
            out.append(f"短名单中有 {with_custom} 家页面出现定制/贴牌信号，优先向它们发改良需求书，谈 200–300 件小单试产")
        else:
            out.append("短名单页面均未见明确定制字样，询价时直接问是否支持改款/贴标/定制包装及对应 MOQ 与打样费")
    return out[:limit + 1]
