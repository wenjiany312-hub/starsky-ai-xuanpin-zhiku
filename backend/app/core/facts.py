"""
事实归一化层：把各数据源的原始返回翻译成规则引擎唯一认的 facts 字典。

三条硬规矩
1. 只做算术与结构转换，不做“拍脑袋估值”；任何假设都单独列进 assumptions，
   让报告读的人一眼看到哪个数是估的。
2. 每个事实都记下证据编号（evidence_refs），报告里的数字能一路回溯到原始返回。
3. 算不出来就留空（None），规则会判成 NO_DATA；绝不填默认值冒充真实数据。
"""
import datetime
import html
import json
import re
from statistics import median
from typing import Any, Dict, Iterable, List, Optional, Tuple

# 缺失事实的显式清单：引擎据此告诉用户“还差什么数据”
FACT_KEYS = (
    "keyword", "keyword_zh", "search_volume_weekly", "search_volume_trend_pct",
    "top3_click_share", "visible_asin_count", "median_reviews", "young_listing_share",
    "avg_price_usd", "price_iqr_ratio", "natural_share", "supply_offers",
    "supply_moq_min", "supply_price_cny_min", "gross_margin_pct", "ceiling_headroom",
    "ip_findings_count", "weeks_to_peak", "seasonality", "has_voc", "voc_count",
    "sale_price_usd", "purchase_cost_usd", "freight_usd", "fba_fee_usd",
    "referral_fee_usd", "net_profit_usd", "cost_ceiling_usd", "review_band_difficulty_pct",
    "landed_cost_ratio", "fba_fee_ratio", "size_tier", "cny_usd_rate",
    # v4 第 2 期：多国本币/VAT 精细成本与保本 CPC
    "sale_price_local", "currency", "vat_rate_pct", "vat_amount_usd", "net_sale_local",
    "net_profit_after_ad_usd", "net_margin_after_ad_pct", "breakeven_acos_pct",
    "breakeven_cpc_local", "breakeven_cpc_usd", "target_cpc_local", "cost_model",
    "economics_estimated", "economics_status", "economics_note", "contribution_scope",
    "is_estimated_fba", "is_estimated_shipping", "is_estimated_logistics",
    "three_scenario_economics", "pre_ad_ceiling_cny", "after_ad_ceiling_cny", "first_batch_budget",
    "customer_demand_insight", "demand_growth_diagnosis",
    "new_180d_listing_share", "new_180d_sales_share", "new_90d_listing_share", "new_90d_sales_share", "amazon_retail_share",
    "factory_score", "compliance_checklist",
    # 以图识货：模型看图得到的产品描述与关键词，以及 1688 以图搜同款 / 外观专利以图检索的命中
    "image_product_zh", "image_product_en", "image_keyword", "image_keyword_zh",
    "image_confidence", "image_category", "image_features", "image_risk_flags",
    "image_url", "image_supply_offers", "image_supply_price_cny_min",
    "image_supply_samples", "image_ip_findings_count", "image_ip_samples",
)


# ---------------- 基础工具 ----------------

def _f(value: Any) -> Optional[float]:
    """把 "$1,299.00"、"38.5%"、"1.2万" 这类串转成数字；转不了返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        s = value.strip().replace(",", "").replace("$", "").replace("¥", "").replace("￥", "").rstrip("+").strip()
        mult = 1.0
        if s.endswith("万"):
            s, mult = s[:-1], 10000.0
        elif s[-1:] in ("k", "K"):
            s, mult = s[:-1], 1000.0
        elif s.endswith("%"):
            s, mult = s[:-1], 1.0
        try:
            return float(s) * mult
        except ValueError:
            return None
    return None


def _ratio(value: Any) -> Optional[float]:
    """占比统一成 0~1；源里混用 42 与 0.42 两种写法，这里按量级归一。"""
    v = _f(value)
    if v is None:
        return None
    if v > 1.5:
        v = v / 100.0
    return round(v, 4)


def _median(values: Iterable[Any]) -> Optional[float]:
    nums = [x for x in (_f(v) for v in values) if x is not None]
    return round(median(nums), 2) if nums else None


def _quantile(nums: List[float], q: float) -> Optional[float]:
    if not nums:
        return None
    s = sorted(nums)
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def deep_get(data: Any, *paths: str, default: Any = None) -> Any:
    """防御式取数：依次尝试 "a.b.c" / "a.0.b" 路径。"""
    for path in paths:
        node, ok = data, True
        for seg in path.split("."):
            if isinstance(node, dict) and seg in node:
                node = node[seg]
            elif isinstance(node, list) and seg.lstrip("-").isdigit():
                idx = int(seg)
                if -len(node) <= idx < len(node):
                    node = node[idx]
                else:
                    ok = False
                    break
            else:
                ok = False
                break
        if ok and node not in (None, "", [], {}):
            return node
    return default


def _dicts(obj: Any, depth: int = 0) -> List[Dict[str, Any]]:
    """递归收集所有 dict（限深），用于兼容各数据源不统一的返回结构。"""
    out: List[Dict[str, Any]] = []
    if depth > 5:
        return out
    if isinstance(obj, dict):
        out.append(obj)
        for v in obj.values():
            out.extend(_dicts(v, depth + 1))
    elif isinstance(obj, list):
        for v in obj[:200]:
            out.extend(_dicts(v, depth + 1))
    return out


def _lists(obj: Any, depth: int = 0) -> List[List[Any]]:
    out: List[List[Any]] = []
    if depth > 5:
        return out
    if isinstance(obj, list):
        out.append(obj)
        for v in obj[:50]:
            out.extend(_lists(v, depth + 1))
    elif isinstance(obj, dict):
        for v in obj.values():
            out.extend(_lists(v, depth + 1))
    return out


_ASIN_IN = re.compile(r"\b(B0[A-Z0-9]{8})\b")


def clean_asin(value: Any) -> Optional[str]:
    """SIF 会把 ASIN 包成 [B0xx](https://...) 的 Markdown 链接，这里取回纯 ASIN。"""
    if not value:
        return None
    m = _ASIN_IN.search(str(value))
    return m.group(1) if m else str(value)[:20]


def _first_num(mapping: Dict[str, Any], keys: Tuple[str, ...]) -> Optional[float]:
    for k in keys:
        if k in mapping:
            v = _f(mapping[k])
            if v is not None:
                return v
    return None


# ---------------- 市场：SIF ----------------

def _trend_from_series(vals: List[Optional[float]]) -> Dict[str, Any]:
    """周序列 → 趋势%。够一年用同比（最近 4 周 vs 去年同期 4 周），不足一年用环比并写明会失真。"""
    out: Dict[str, Any] = {}
    if len(vals) < 8:
        return out
    recent = [x for x in vals[-4:] if x is not None]
    if len(vals) >= 56:
        prior = [x for x in vals[-56:-52] if x is not None]
        basis = "近 4 周 vs 去年同期 4 周（同比）"
    else:
        prior = [x for x in vals[-8:-4] if x is not None]
        basis = "近 4 周 vs 前 4 周（环比，历史不足一年，季节品会失真）"
    if recent and prior and sum(prior):
        r, p = sum(recent) / len(recent), sum(prior) / len(prior)
        out["search_volume_trend_pct"] = round((r - p) / p * 100, 1)
        out["trend_basis"] = basis
    return out


def parse_sif_trend(payload: Any) -> Dict[str, Any]:
    """market_get_keyword_root_trend → 周搜索量 + 趋势%。"""
    out: Dict[str, Any] = {}
    latest = (payload or {}).get("latest") if isinstance(payload, dict) else None
    if isinstance(latest, dict):
        out["search_volume_weekly"] = _first_num(
            latest, ("keyword_search_volume", "search_volume", "weeklySearchVolume"))
        out["keyword_rank"] = _first_num(latest, ("keyword_rank", "rank"))
        out["demand_structure"] = deep_get(latest, "exact_keyword_demand_pct", default=None)
        out["longtail_share"] = _ratio(deep_get(latest, "longtail_demand_pct", default=None))
    volumes = None
    if isinstance(payload, dict):
        volumes = payload.get("keyword_search_volumes") or payload.get("search_volumes")
    if isinstance(volumes, list):
        out.update(_trend_from_series([_f(v) for v in volumes]))
    return out


def parse_xydc_trend(payload: Any) -> Dict[str, Any]:
    """
    西柚 get_keyword_aba_trends → 周搜索量 + 趋势%。
    真实结构：data.entities[].trends[] = {reportFromDate, weeklySearchVolume, searchFrequencyRank}
    备源取到数也要能填进事实表，否则「回落成功」只是把覆盖率换个地方造出来。
    """
    out: Dict[str, Any] = {}
    ents = deep_get(payload, "data.entities", "entities", default=None)
    rows: List[Dict[str, Any]] = []
    if isinstance(ents, list):
        for e in ents:
            if isinstance(e, dict) and isinstance(e.get("trends"), list) and e["trends"]:
                rows = [t for t in e["trends"] if isinstance(t, dict)]
                break
    if not rows:
        return out
    vols = [_f(t.get("weeklySearchVolume")) for t in rows]
    vols = [v for v in vols if v is not None]
    if vols:
        out["search_volume_weekly"] = vols[-1]
    ranks = [_f(t.get("searchFrequencyRank")) for t in rows]
    ranks = [r for r in ranks if r is not None]
    if ranks:
        out["keyword_rank"] = ranks[-1]
    out.update(_trend_from_series([_f(t.get("weeklySearchVolume")) for t in rows]))
    return out


def parse_sif_competition(payload: Any, young_days: int = 365, low_review_max: int = 30,
                          ref_reviews_min: int = 100, ref_reviews_max: int = 200) -> Dict[str, Any]:
    """market_get_keyword_competition → 集中度 / 链接数 / 评论门槛 / 新品占比 / 价格带 / 自然流量占比。"""
    out: Dict[str, Any] = {}
    if not isinstance(payload, dict):
        return out
    ms = payload.get("market_structure") or {}
    out["top3_click_share"] = _ratio(deep_get(ms, "top3_click_share", "top3ClickShare", default=None))
    out["concentration_level"] = deep_get(ms, "concentration_level", default=None)
    out["competition_mode"] = deep_get(ms, "competition_mode", default=None)
    out["visible_asin_count"] = _f(deep_get(
        ms, "visible_asin_count", "asin_count", default=None)) or _f(deep_get(
        payload, "supply_profile.latest_total_asin_num", default=None))
    comps = payload.get("top_competitors") or []
    comps = [c for c in comps if isinstance(c, dict)]
    if comps:
        prices = [_f(c.get("price")) for c in comps]
        prices = [p for p in prices if p and p > 0]
        out["avg_price_usd"] = _median(prices)
        if len(prices) >= 4:
            mid = median(prices)
            if mid:
                out["price_iqr_ratio"] = round(
                    (_quantile(prices, 0.75) - _quantile(prices, 0.25)) / mid, 3)
        reviews = [_f(c.get("review_count")) for c in comps]
        out["median_reviews"] = _median(reviews)
        ages = [_f(deep_get(c, "listed_age_days", "listing_age_days", default=None)) for c in comps]
        ages = [a for a in ages if a is not None]
        if ages:
            out["young_listing_share"] = round(sum(1 for a in ages if a <= young_days) / len(ages), 3)
        # 星空评论区间法：A=低评论相似品平均月销，B=前 5 平均月销（SIF 头部按流量份额排序）
        top5 = [_f(c.get("monthly_orders")) for c in comps[:5]]
        top5 = [x for x in top5 if x is not None]
        low = [_f(c.get("monthly_orders")) for c in comps
               if (_f(c.get("review_count")) is not None and _f(c.get("review_count")) <= low_review_max)]
        low = [x for x in low if x is not None]
        if top5 and low and sum(top5) > 0:
            out["review_band_difficulty_pct"] = round(
                (sum(low) / len(low)) / (sum(top5) / len(top5)) * 100, 1)
            out["low_review_sellers"] = len(low)
        # 自然流量占比 = 自然点击份额 ÷ (自然 + SP + 品牌 + 视频)，同分母不重复加总
        organic = sum(v for v in (_f(c.get("organic_share")) for c in comps) if v)
        ad = sum(v for v in (_f(c.get("sp_share")) for c in comps) if v)
        ad += sum(v for v in (_f(c.get("brand_share")) for c in comps) if v)
        ad += sum(v for v in (_f(c.get("video_share")) for c in comps) if v)
        if organic + ad > 0:
            out["natural_share"] = round(organic / (organic + ad), 3)
        # 六道门的体量门与未饱和：站内头部月销取样本最大值（代理指标，非断崖法口径）；
        # 参照档按方法取 100–200 评论区间的中位月销，样本不足就不出这个数。
        orders = [o for o in (_f(c.get("monthly_orders")) for c in comps) if o and o > 0]
        if orders:
            out["head_monthly_sales"] = max(orders)
        ref = [o for o, r in ((_f(c.get("monthly_orders")), _f(c.get("review_count"))) for c in comps)
               if o and o > 0 and r is not None and ref_reviews_min <= r <= ref_reviews_max]
        if ref and low:
            out["unsaturation_ratio"] = round((sum(low) / len(low)) / median(ref), 3)
            out["unsaturation_ref_n"] = len(ref)
        out["top_competitors_sample"] = [
            {"asin": clean_asin(c.get("asin")), "price": _f(c.get("price")), "rating": _f(c.get("rating")),
             "reviews": _f(c.get("review_count")), "monthly_orders": _f(c.get("monthly_orders")),
             "organic_share": _f(c.get("organic_share")), "sp_share": _f(c.get("sp_share")),
             "listed_age_days": _f(deep_get(c, "listed_age_days", "listing_age_days", default=None))}
            for c in comps[:10]
        ]
    return out


def parse_sif_demand(payload: Any, keyword: str = "") -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    profiles = (payload or {}).get("profiles") if isinstance(payload, dict) else None
    if isinstance(profiles, list) and profiles:
        hit = next((p for p in profiles if isinstance(p, dict)
                    and str(p.get("keyword", "")).lower() == keyword.lower()), profiles[0])
        out["weeks_to_peak"] = _f(deep_get(hit, "weeks_to_peak", default=None))
        out["peak_month"] = deep_get(hit, "peak_month", default=None)
        season = deep_get(hit, "seasonality", default=None)
        if isinstance(season, dict):
            out["seasonality"] = deep_get(season, "pattern", "seasonal_pattern", "label", default=None)
        elif season:
            out["seasonality"] = str(season)[:60]
        yoy = _f(deep_get(hit, "trend.yoy_change", default=None))
        if yoy is not None:
            out["search_volume_trend_pct"] = round(yoy * 100 if abs(yoy) <= 20 else yoy, 1)
            out["trend_basis"] = "SIF 需求画像同比（±2 周均值）"
        out["season_position"] = deep_get(hit, "current.season_position", default=None)
        out["annual_growth_pct"] = (lambda v: round(v * 100, 1) if v is not None else None)(
            _f(deep_get(hit, "trend.annual_decay_rate", default=None)))
        out["demand_diagnosis"] = deep_get(hit, "diagnosis", default=None)
        out["demand_interpretation"] = deep_get(hit, "interpretation", default=None)
    return out


# ---------------- 市场：西柚（SIF 不可用时的备源） ----------------

def parse_xydc_keyword_info(payload: Any, keyword: str = "") -> Dict[str, Any]:
    """
    西柚 get_keyword_info → 周搜索量 / ABA 排名 / Top3 点击集中度 / 点击转化率。
    真实结构：data.list[] = {searchTerm, abaReport:{weeklySearchVolume, searchFrequencyRank, topAsins[]},
                            clickConversionRate}
    注意词名在 searchTerm，不在 keyword；数值在 abaReport 里，不在顶层。
    """
    out: Dict[str, Any] = {}
    rows = deep_get(payload, "data.list", "keywords", "list", "data", default=None)
    if not isinstance(rows, list):
        return out
    rows = [r for r in rows if isinstance(r, dict)]
    if not rows:
        return out
    kw = (keyword or "").strip().lower()
    hit = next((r for r in rows
                if str(r.get("searchTerm") or r.get("keyword") or "").strip().lower() == kw), rows[0])
    aba = deep_get(hit, "abaReport", default=None)
    aba = aba if isinstance(aba, dict) else {}
    vol = _first_num(aba, ("weeklySearchVolume", "searchVolume"))
    if vol is None:
        vol = _first_num(hit, ("weeklySearchVolume", "searchVolume", "weekly_search_volume"))
    if vol is not None:
        out["search_volume_weekly"] = vol
    rank = _f(deep_get(aba, "searchFrequencyRank", default=None)) or \
        _f(deep_get(hit, "searchFrequencyRank", "rank", default=None))
    if rank is not None:
        out["keyword_rank"] = rank
    # Top3 点击集中度 = ABA 前三 ASIN 的点击份额之和（与 SIF 的 top3_click_share 同口径）
    top = deep_get(aba, "topAsins", "top3", default=None)
    if isinstance(top, list) and len([x for x in top if isinstance(x, dict)]) >= 3:
        shares = [_ratio(x.get("clickShare")) for x in top[:3] if isinstance(x, dict)]
        shares = [s for s in shares if s is not None]
        if len(shares) == 3:
            out["top3_click_share"] = round(sum(shares), 4)
    rate = _ratio(deep_get(hit, "clickConversionRate", "adjustedClickConversionRate", default=None))
    if rate is not None:
        out["click_conversion_rate"] = rate
    return out


def parse_xydc_competition(payload: Any) -> Dict[str, Any]:
    """
    西柚 get_keyword_asin_analysis → 集中度 / 链接数 / 评论门槛 / 价格带 / 自然流量占比。
    真实结构：data.list[] = {asin, asinInfo:{price, ratings, stars, title},
                            trafficSummary:{traffic:{organic,total}, trafficRatio:{total}}}
    """
    out: Dict[str, Any] = {}
    rows = deep_get(payload, "data.list", "asins", "list", default=None)
    if not isinstance(rows, list):
        return out
    rows = [r for r in rows if isinstance(r, dict)]
    if not rows:
        return out

    shares = [_ratio(deep_get(r, "trafficSummary.trafficRatio.total", "trafficRatio", default=None))
              for r in rows]
    shares = [s for s in shares if s is not None]
    if len(shares) >= 3:
        out["top3_click_share"] = round(sum(sorted(shares, reverse=True)[:3]), 4)
    total = _f(deep_get(payload, "data.total", "total", default=None))
    out["visible_asin_count"] = total or float(len(rows))

    prices = [_f(deep_get(r, "asinInfo.price", "price", default=None)) for r in rows]
    prices = [p for p in prices if p and p > 0]
    if prices:
        out["avg_price_usd"] = _median(prices)
        if len(prices) >= 4:
            mid = median(prices)
            if mid:
                out["price_iqr_ratio"] = round(
                    (_quantile(prices, 0.75) - _quantile(prices, 0.25)) / mid, 3)
    reviews = [_f(deep_get(r, "asinInfo.ratings", "ratings", default=None)) for r in rows]
    if any(r is not None for r in reviews):
        out["median_reviews"] = _median(reviews)
    # 自然流量占比：各竞品的自然 ÷ 总流量得分，取平均（同分母，不重复加总）
    naturals = []
    for r in rows:
        organic = _f(deep_get(r, "trafficSummary.traffic.organic", default=None))
        whole = _f(deep_get(r, "trafficSummary.traffic.total", default=None))
        if organic is not None and whole:
            naturals.append(organic / whole)
    if naturals:
        out["natural_share"] = round(sum(naturals) / len(naturals), 3)
    out["top_competitors_sample"] = [
        {"asin": clean_asin(r.get("asin")),
         "price": _f(deep_get(r, "asinInfo.price", "price", default=None)),
         "rating": _f(deep_get(r, "asinInfo.stars", "stars", default=None)),
         "reviews": _f(deep_get(r, "asinInfo.ratings", "ratings", default=None)),
         "organic_share": _ratio(deep_get(r, "trafficSummary.trafficRatio.organic", default=None)),
         "sp_share": _ratio(deep_get(r, "trafficSummary.trafficRatio.advertising", default=None))}
        for r in rows[:10]
    ]
    return out


# ---------------- ASIN 档案：SIF / 西柚 两种形状归一 ----------------

_UNIT_OZ = {"oz": 1.0, "ounce": 1.0, "ounces": 1.0, "g": 1 / 28.3495, "gram": 1 / 28.3495,
            "grams": 1 / 28.3495, "kg": 35.274, "lb": 16.0, "lbs": 16.0, "pound": 16.0, "pounds": 16.0}
_UNIT_IN = {"in": 1.0, "inch": 1.0, "inches": 1.0, '"': 1.0, "cm": 1 / 2.54, "mm": 1 / 25.4}


def _weight_oz(text: Any) -> Optional[float]:
    """"862 g" / "1.9 pounds" / 862 → 盎司。认不出单位就返回 None，不猜。"""
    if isinstance(text, (int, float)):
        return float(text)
    m = re.search(r"([\d.]+)\s*([a-zA-Z\"″]*)", str(text or ""))
    if not m:
        return None
    unit = (m.group(2) or "oz").lower()
    factor = _UNIT_OZ.get(unit)
    return round(float(m.group(1)) * factor, 2) if factor else None


def _dims_in(text: Any) -> Dict[str, float]:
    """"62.9 x 12.7 x 12.7 cm" → {length_in, width_in, height_in}（英寸）。"""
    s = str(text or "").replace("×", "x").replace("*", "x")
    # 单位取结尾那一个：按位置取会把中间的 "x" 当单位（"62.9 x …" 的第一段单位是 x）
    unit_m = re.search(r"(cm|mm|inches|inch|in|\"|″)\s*$", s, re.I)
    factor = _UNIT_IN.get((unit_m.group(1) if unit_m else "in").lower())
    if not factor:
        return {}
    nums = re.findall(r"\d+(?:\.\d+)?", s)
    if len(nums) < 3:
        return {}
    vals = [round(float(n) * factor, 2) for n in nums[:3]]
    # 最长边当 length，保证 FBA 尺寸分档用的是真实长宽高而不是录入顺序
    vals.sort(reverse=True)
    return {"length_in": vals[0], "width_in": vals[1], "height_in": vals[2]}


def parse_asin_profile(payload: Any) -> Dict[str, Any]:
    """
    ASIN 档案统一成一套字段，供成本模型与报告直接消费。

    SIF：list[0] = {price, star_rating, rating_num, package_dims_in, package_weight_oz, bsr_list[]}
    西柚：data.entities[0] = {price, stars, ratings, size:{package:"62.9 x 12.7 x 12.7 cm"},
                            weight:{package:"862 g"}, fbaFee:"11.97", referralFeeRatio:"0.15",
                            classificationRanks:[{displayName, rank}]}

    西柚直接给了亚马逊实际 FBA 费，比按 $4.5 粗估或另调费率表都准——有就用它，
    没有才回落到别的来源，并在报告里写明是哪个口径。
    """
    out: Dict[str, Any] = {}
    row = deep_get(payload, "list.0", "data.list.0", "data.entities.0", default=None)
    if not isinstance(row, dict):
        return out
    # 趋势行也长在 data.entities 底下：一个档案字段都没有时说明这不是 ASIN 档案，别硬凑
    if not any(k in row for k in ("price", "size", "weight", "fbaFee", "package_weight_oz",
                                  "package_dims_in", "dims_in", "asinInfo")):
        return out
    out["asin"] = clean_asin(row.get("asin"))
    price = _f(row.get("price"))
    if price:
        out["price_usd"] = price
    stars = _f(row.get("star_rating") if row.get("star_rating") is not None else row.get("stars"))
    if stars is not None:
        out["star_rating"] = stars
    reviews = _f(row.get("rating_num") if row.get("rating_num") is not None else row.get("ratings"))
    if reviews is not None:
        out["review_count"] = int(reviews)
    w = row.get("package_weight_oz")
    weight = _f(w) if w is not None else _weight_oz(deep_get(row, "weight.package", "weight.product", default=None))
    if weight:
        out["weight_oz"] = weight
    dims = row.get("package_dims_in") or row.get("dims_in")
    if not isinstance(dims, dict):
        dims = _dims_in(deep_get(row, "size.package", "size.product", default=None))
    if isinstance(dims, dict) and all(_f(dims.get(k)) for k in ("length_in", "width_in", "height_in")):
        out["dims_in"] = {k: _f(dims.get(k)) for k in ("length_in", "width_in", "height_in")}
    fee = _f(row.get("fbaFee") if row.get("fbaFee") is not None else row.get("fba_fee_usd"))
    if fee:
        out["fba_fee_usd"] = fee
    ref = _ratio(row.get("referralFeeRatio") if row.get("referralFeeRatio") is not None
                 else row.get("referral_fee_ratio"))
    if ref:
        out["referral_pct"] = ref
    cat = deep_get(row, "bsr_list.0.category_name", default=None) \
        or deep_get(row, "classificationRanks.0.displayName", default=None) \
        or deep_get(row, "amzCategoryTree.browseName.original", default=None)
    if cat:
        out["category"] = cat
    return out


# ---------------- 供应链：1688 ----------------

_PRICE_KEYS = ("price", "price_min", "price_range_min", "unit_price", "min_price",
               "lowest_price", "priceInfo", "price_range", "price_hint")
# 本地 1688_scraper 的 offer 只有 price_hint（搜索卡片上抓到的价格串）；判定“像报价记录”时认它
_PRICE_STRICT = ("price", "price_min", "price_range_min", "unit_price", "price_hint")
_OFFER_TEXT_KEYS = ("title", "card_text", "name", "subject", "product_title", "offer_title")
_MOQ_KEYS = ("min_order_quantity", "moq", "minOrderQuantity", "start_quantity",
             "min_order", "minQuantity", "begin_amount", "startQuantity")
_SUPPLIER_KEYS = ("company_name", "supplier", "seller_name", "shop_name", "companyName", "store_name")
_TITLE_KEYS = ("title", "name", "subject", "product_title", "offer_title")


def _query_grams(query: str) -> List[str]:
    """把商品词切成能跟 1688 标题比对的片段：中文走 2 字滑窗，英文/数字按词。

    1688 的标题是卖家自己拼的长串，拿整句去比永远对不上；按 2 字片段看「像不像同一个东西」，
    才挡得住「搜不到就回落到别的类目」那种搜索页。
    """
    q = re.sub(r"[^\w一-鿿]+", " ", query or "").strip().lower()
    grams: List[str] = []
    for part in q.split():
        for run in re.findall(r"[一-鿿]+", part):
            if len(run) == 1:
                grams.append(run)
            else:
                grams.extend(run[i:i + 2] for i in range(len(run) - 1))
        grams.extend(re.findall(r"[a-z0-9]{3,}", part))
    return list(dict.fromkeys(grams))


def _offer_relevance(rec: Dict[str, Any], grams: List[str]) -> float:
    """这条 offer 跟搜索词的重合度（0~1）。没有可用搜索词时一律算相关。"""
    if not grams:
        return 1.0
    text = " ".join(str(rec.get(k) or "") for k in _OFFER_TEXT_KEYS).lower()
    if not text.strip():
        return 0.0
    return sum(1 for g in grams if g in text) / len(grams)


def _fetched(src: Dict[str, Any]) -> bool:
    """这一路查成功了（哪怕回的是空）。失败的来源没有 payload 或带着 error，不能当「0 条」记。"""
    return bool(src.get("eid")) and not src.get("error") and "payload" in src


def _offer_price(rec: dict) -> Optional[float]:
    """本地搜索卡整数和小数有时跨 DOM 节点，例如 ¥ 3 .28，price_hint 仅保留了 3。"""
    price = _first_num(rec, _PRICE_KEYS)
    if price is not None and rec.get("price_hint") and not rec.get("price"):
        match = re.search(r"[¥￥]\s*(\d+)\s*\.\s*(\d{1,2})(?!\d)", str(rec.get("card_text") or ""))
        if match and int(match[1]) == price:
            price = float(f"{match[1]}.{match[2]}")
    return price if price and price > 0 else None


def _offer_matches(rec: dict, grams: List[str], product: str) -> bool:
    if _offer_relevance(rec, grams) < 0.34:
        return False
    # 采购词可以比产品概念短，仍须保留明确的材质限制。只排除有明显冲突的报价。
    title = str(rec.get("title") or rec.get("name") or "")
    metal = r"金属|不锈钢|碳钢|铁艺|铝合金"
    if re.search(metal, product) and "塑料" in title and not re.search(metal, title):
        return False
    return True


def parse_1688(payload: Any, query: str = "", product: str = "") -> Dict[str, Any]:
    """
    兼容 sorftime ali1688_similar_product 与本地 1688_scraper search_offers 两套字段。
    只统计能确认是“报价记录”的条目：含价格或 MOQ，避免把说明文字当供应商。

    给了 query 还要过一道相关性：1688 搜不到东西时会照常返回一张「别的产品」的搜索页，
    页面 10 条 offer 每条都带价格（实测搜宠物棉签回来的是减压阀，价格还全是 ¥107）。
    不看相关性就采信，报告会把这个价写成该产品的采购价——比承认没数据糟得多。
    """
    grams = _query_grams(query)
    out: Dict[str, Any] = {}
    records: List[Dict[str, Any]] = []
    raw = 0
    for group in _lists(payload):
        priced = [x for x in group if isinstance(x, dict)
                  and _first_num(x, _PRICE_KEYS) is not None
                  and _first_num(x, _PRICE_STRICT) is not None]
        if not priced:
            continue
        raw = max(raw, len(priced))
        hits = [x for x in priced if _offer_matches(x, grams, product or query)]
        if len(hits) >= 2 and len(hits) >= len(records):
            records = hits
    if not records:
        # 有返回但一条都对不上：这是「搜到的不是这个产品」，不是「1688 没连上」
        if raw:
            out["supply_raw_count"] = raw
        return out
    prices, moqs, suppliers, titles = [], [], set(), []
    for rec in records:
        p = _offer_price(rec)
        if p is not None and p > 0:
            prices.append(p)
        m = _first_num(rec, _MOQ_KEYS)
        if m is not None and m > 0:  # 0 = 源里没填，不是“零起订”
            moqs.append(m)
        sup = next((v for k, v in rec.items() if k in _SUPPLIER_KEYS and isinstance(v, str) and v.strip()), None)
        if sup:
            suppliers.add(sup.strip())
        t = next((v for k, v in rec.items() if k in _TITLE_KEYS and isinstance(v, str) and v.strip()), None)
        if t:
            titles.append(t.strip()[:80])
    out["supply_offers"] = len(records)
    out["supply_supplier_count"] = len(suppliers) or None
    out["supply_price_cny_min"] = round(min(prices), 2) if prices else None
    out["supply_price_cny_median"] = _median(prices)
    out["supply_moq_min"] = min(moqs) if moqs else None
    out["supply_moq_median"] = _median(moqs)
    out["supply_samples"] = titles[:5]
    return out


def supply_offer_cards(payload: Any, query: str = "", limit: int = 6, product: str = "") -> List[Dict[str, Any]]:
    """给报告配图用：挑出与搜索词相关、带主图的 1688 报价，按相关度取前 limit 条。"""
    grams = _query_grams(query)
    best: List[Dict[str, Any]] = []
    for group in _lists(payload):
        priced = [x for x in group if isinstance(x, dict) and _first_num(x, _PRICE_KEYS) is not None]
        hits = [x for x in priced if _offer_matches(x, grams, product or query)]
        if len(hits) > len(best):
            best = hits
    best = sorted(best, key=lambda r: (not (_first_num(r, _PRICE_KEYS) or 0) > 0, -_offer_relevance(r, grams)))[:limit]  # 有标价的排前面
    cards: List[Dict[str, Any]] = []
    for r in best:
        moq = _first_num(r, _MOQ_KEYS)
        if moq is None:
            tiers = r.get("wholesale_price_range")
            if isinstance(tiers, list) and tiers and isinstance(tiers[0], dict):
                m = re.search(r"\d+", str(tiers[0].get("purchase_quantity") or ""))
                moq = float(m.group()) if m else None
        cards.append({
            "image": str(r.get("photo") or r.get("image") or r.get("img") or r.get("pic") or "").strip(),
            "title": next((str(r[k]).strip() for k in _TITLE_KEYS if r.get(k)), ""),
            "price_cny": _offer_price(r),
            "moq": moq,
            "supplier": next((str(r[k]).strip() for k in _SUPPLIER_KEYS if r.get(k)), ""),
            "sales_30d": _first_num(r, ("sales_of_30d", "sales_30d", "sold_30d")),
            "url": str(r.get("url") or r.get("link") or "").strip(),
        })
    return cards


def ref_product_card(payload: Any) -> Dict[str, Any]:
    """给报告配图用：参照竞品（ASIN 画像）的主图与要点。取不到就返回空。"""
    rec = None
    for group in _lists(payload):
        for x in group:
            if isinstance(x, dict) and (x.get("img") or x.get("image") or x.get("main_image")):
                rec = x
                break
        if rec:
            break
    if not rec:
        return {}
    asin = str(rec.get("asin") or "")
    m = re.search(r"[A-Z0-9]{10}", asin)
    return {
        "asin": m.group() if m else "",
        "image": str(rec.get("img") or rec.get("image") or rec.get("main_image") or "").strip(),
        "title": str(rec.get("title") or "").strip(),
        "brand": str(rec.get("brand") or "").strip(),
        "price": _f(rec.get("price")),
        "rating": _f(rec.get("star_rating") or rec.get("rating")),
        "reviews": _f(rec.get("rating_num") or rec.get("reviews")),
        "monthly_sales": _f(rec.get("bought_in_past_month") or rec.get("monthly_sales")),
        "listed": str(rec.get("first_available_day") or "").strip(),
        "variations": _f(rec.get("variation_num")),
    }


def parse_patents(payload: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if payload is None:
        return out
    rows = None
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = next((payload[k] for k in ("patents", "list", "items", "data", "records")
                     if isinstance(payload.get(k), list)), None)
    if isinstance(rows, list):  # 空列表 = 检索过、0 命中，是有效结果
        out["ip_findings_count"] = len([r for r in rows if isinstance(r, dict)])
        out["ip_samples"] = [
            {"no": deep_get(r, "publication_no", "publicationNo", default=None),
             "title": deep_get(r, "title", "name", default=None)}
            for r in rows[:5] if isinstance(r, dict)
        ]
    elif isinstance(payload, dict):
        total = _f(deep_get(payload, "total", "count", default=None))
        if total is not None:
            out["ip_findings_count"] = total
    return out


def _voc_line(d: Dict[str, Any]) -> Optional[str]:
    """把一条讨论压成一行可引用的话：有标题用标题，没有就用摘要 + 类型/情绪/提及物。"""
    title = next((d[k].strip() for k in ("title", "question", "post_title")
                  if isinstance(d.get(k), str) and d[k].strip()), None)
    if title:
        return title[:140]
    summary = d.get("summary") or d.get("content")
    if not isinstance(summary, str) or not summary.strip():
        return None
    tags = [str(d[k]) for k in ("post_type", "main_sentiment", "main_post_sentiment")
            if isinstance(d.get(k), str) and d[k].strip()]
    product = d.get("product")
    if isinstance(product, str) and product.strip():
        tags.append(f"提及 {product.strip()}")
    head = f"[{'／'.join(tags)}] " if tags else ""
    text = head + summary.strip()
    if len(text) <= 420:
        return text
    # 截在句子边界上：半句话既不好读，翻译出来也是半句
    cut = text[:420]
    for sep in ("。", ". ", "! ", "? "):
        pos = cut.rfind(sep)
        if pos >= 320:
            return cut[:pos + len(sep)].rstrip()
    return cut.rstrip() + "…"


# Reddit/Quora 返回的是英文枚举，报告读者是中文客户——落进报告前先换成人话
VOC_TAG_ZH = {
    "experience_share": "经验分享", "experience sharing": "经验分享",
    "purchase_advice": "购买建议", "purchase_consultation": "购买咨询",
    "complaint": "吐槽", "help_request": "求助", "question": "提问", "inquiry": "咨询",
    "problem": "问题", "discussion": "讨论", "innovation": "创新点子", "other": "其他",
    "review": "评价", "recommendation": "推荐", "comparison": "对比", "showcase": "晒单",
    "positive": "正面", "negative": "负面", "neutral": "中性",
}


_TRUNC_END = "。.!?？!…\"'”’)）」』—"
_DANGLING = {"and", "or", "with", "the", "a", "an", "to", "of", "for", "in", "on",
             "but", "despite", "while", "that", "as", "by", "at", "from", "is", "are"}


def tidy_excerpt(text: str) -> str:
    """承认「这段是摘录」：源站常在 150 字符处硬切，末尾留半个词（and de / trainin）。

    报告里出现「以及 de」只会让读者觉得系统坏了。所以去掉被切断的残词，
    并以省略号收尾——译文也照实收在省略号上，不假装是完整句子。
    """
    t = (text or "").strip()
    if len(t) < 120 or t[-1] in _TRUNC_END:
        return t
    cut = t
    # 先摘掉被切断的残词，再摘掉吊在句尾的虚词（否则中文译成「以及…」）
    head, sep, tail = cut.rpartition(" ")
    if sep:
        cut = head
    while True:
        head, sep, word = cut.rpartition(" ")
        if sep and word.strip(",;:").lower() in _DANGLING:
            cut = head
            continue
        break
    return (cut or t).strip(" ,;:") + "…"


def voc_parts(line: str) -> Tuple[str, str]:
    """把 `[类型／情绪／提及 X] 正文` 拆成（中文标签, 正文）；没有标签时标签为空。"""
    m = re.match(r"^\[([^\]]{1,160})\]\s*(.*)$", line or "", re.S)
    if not m:
        return "", tidy_excerpt((line or "").strip())
    tags: List[str] = []
    for raw in re.split(r"[／/]", m.group(1)):
        t = raw.strip()
        if not t:
            continue
        if t.startswith("提及"):
            tags.append(t)
        else:
            tags.append(VOC_TAG_ZH.get(t.lower().replace("-", "_").replace(" ", "_"), t))
    return "／".join(tags), tidy_excerpt((m.group(2) or "").strip())


def voc_line_zh(line: str, body_zh: Optional[str]) -> str:
    """中文在前：`[经验分享／正面／提及 猫抓板] 译文`；译文缺失时保留英文原文。"""
    tags, body = voc_parts(line)
    text = (body_zh or "").strip() or body
    return f"[{tags}] {text}" if tags else text


_VOC_STOP = {"a", "an", "the", "for", "with", "and", "or", "of", "to", "in", "on", "my", "your", "up", "set",
             "gift", "gifts", "best", "new", "pack", "pcs", "kit"}


def _voc_core_tokens(keyword: str) -> List[str]:
    toks = [t for t in re.findall(r"[a-z0-9]+", (keyword or "").lower()) if t not in _VOC_STOP and len(t) > 1]
    # 简单去复数，让 leash/leashes、bear/bears 互相认得
    return [t[:-1] if len(t) > 3 and t.endswith("s") else t for t in dict.fromkeys(toks)]


def voc_relevant(line: str, keyword: str) -> bool:
    """这条讨论是不是在说这个产品。

    Reddit 是按词搜的，"rose bear gift" 会搜出猎熊、熊游泳，"light up dog leash" 会搜出婴儿牵引绳。
    没有产品词时不过滤（调用方没给词就别乱砍）；核心词 ≤2 个要全中，更多时中 60% 以上。
    """
    core = _voc_core_tokens(keyword)
    if not core:
        return True
    text = (line or "").lower()
    # wall mount / holder 是通用安装方式，不能只靠这些词把相框挂架认成水管挂架。
    subject = [t for t in core if t not in {"wall", "mount", "mounted", "holder", "rack", "stand", "bracket", "hook"}]
    if subject and not any(re.search(r"(?<![a-z0-9])" + re.escape(t), text) for t in subject):
        return False
    hit = sum(1 for t in core if re.search(r"(?<![a-z0-9])" + re.escape(t), text))
    need = len(core) if len(core) <= 2 else -(-len(core) * 6 // 10)
    return hit >= need


def parse_voc(payload: Any, keyword: str = "") -> Dict[str, Any]:
    """Reddit/Quora 讨论：只取标题/摘要样本，供差异化判断与报告引用。

    Sorftime 的帖子没有 title，只有 summary，早先按 title 取导致 40 条真实讨论
    一条都没进事实，差异化维度因此白白判成“无 VOC”。这里按 summary 兜底。
    给了 keyword 就剔除与产品无关的帖子，剔除条数记在 voc_total / voc_dropped。
    """
    out: Dict[str, Any] = {}
    if isinstance(payload, str):
        return out
    # 返回体顶层的 doc 是字段说明本身，它的 "summary" 也是一句英文说明——别当用户原话抄进报告
    if isinstance(payload, dict):
        payload = {k: v for k, v in payload.items()
                   if str(k).lower() not in ("doc", "docs", "schema", "field_descriptions", "description_map")} or payload
    samples: List[str] = []
    seen = set()
    total = 0
    for d in _dicts(payload):
        line = _voc_line(d)
        if not line or line in seen:
            continue
        seen.add(line)
        total += 1
        if keyword and not voc_relevant(line, keyword):
            continue
        if len(samples) < 8:
            samples.append(line)
    out["voc_total"] = total
    out["voc_dropped"] = total - len(samples) if keyword else 0
    if samples:
        out["has_voc"] = True
        out["voc_samples"] = samples
    return out


# ---------------- 经济模型 ----------------

def economics(sale_price: Optional[float], purchase_cost_cny: Optional[float], *,
              cny_usd: float = 7.15, freight_usd: Optional[float] = None,
              fba_fee_usd: Optional[float] = None, referral_pct: float = 0.15,
              target_margin_pct: float = 35.0,
              freight_multiple: float = 0.35) -> Dict[str, Any]:
    """
    落地成本 → 毛利 → 成本上限余量。所有估算都写进 assumptions。
    返回 {"facts": {...}, "assumptions": [...]}；缺输入时对应事实为 None。
    """
    facts: Dict[str, Any] = {}
    assumptions: List[str] = []
    if not sale_price or sale_price <= 0:
        return {"facts": facts, "assumptions": ["缺少售价，无法计算毛利"]}
    price = float(sale_price)
    referral = round(price * referral_pct, 2)
    fee = fba_fee_usd if fba_fee_usd is not None else 4.5
    if fba_fee_usd is None:
        assumptions.append("FBA 配送费按 $4.50 粗估（未拿到尺寸重量；大件/抛货会明显偏低），实际以亚马逊费用表为准")
    cost = None
    if purchase_cost_cny and purchase_cost_cny > 0:
        cost = round(purchase_cost_cny / cny_usd, 2)
        assumptions.append(f"1688 采购价 {purchase_cost_cny} CNY 按 1 USD={cny_usd} CNY 折算")
    freight = freight_usd
    if freight is None and cost is not None:
        freight = round(cost * freight_multiple, 2)
        assumptions.append(f"头程按采购价的 {int(freight_multiple * 100)}% 估算（未拿到实重/体积）")
    facts.update({"sale_price_usd": round(price, 2), "referral_fee_usd": referral,
                  "fba_fee_usd": fee, "purchase_cost_usd": cost, "cny_usd_rate": cny_usd})
    # 记下哪些成本是估的：估出来的毛利可以参与打分，但不能拿来一票否决（见 scoring._hard_blockers）
    estimated = []
    if fba_fee_usd is None:
        estimated.append("FBA 配送费")
    if freight_usd is None and cost is not None:
        estimated.append("头程运费")
    if estimated:
        facts["economics_estimated"] = estimated
    if fba_fee_usd is not None:  # 粗估的 FBA 不参与“双 20%”判定
        facts["fba_fee_ratio"] = round(fee / price, 3)
    if freight is not None:
        facts["freight_usd"] = round(freight, 2)
    if cost is not None and freight is not None:
        profit = round(price - referral - fee - cost - freight, 2)
        facts["net_profit_usd"] = profit
        facts["landed_cost_ratio"] = round((cost + freight) / price, 3)
        facts["gross_margin_pct"] = round(profit / price * 100, 1)
        margin_rate = target_margin_pct / 100.0
        ceiling = price - referral - fee - freight - price * margin_rate
        facts["cost_ceiling_usd"] = round(ceiling, 2)
        if cost > 0:
            facts["ceiling_headroom"] = round(ceiling / cost, 3)
    return {"facts": facts, "assumptions": assumptions}


# ---------------- 六道门同特征竞品筛查（关键词商品样本 → 六道门上游数字） ----------------
# 人工通常在卖家精灵上做商品/赛道筛选；这里把同一动作自动化：
# 按关键词拉一批头部商品（卖家精灵优先，Sorftime / 西柚回落），
# 从「月销量 + 评论数」两列把六道门上游要的数字算出来。

def _age_days_ms(ts: Any) -> Optional[float]:
    v = _f(ts)
    if v is None or v <= 0:
        return None
    import time as _time
    return round(((_time.time() - v / 1000.0) / 86400.0), 1)


def _age_days_str(s: Any) -> Optional[float]:
    """yyyy-MM-dd / yyyy-MM-dd HH:mm:ss → 上架至今天数。"""
    if not isinstance(s, str) or len(s) < 10:
        return None
    import datetime as _dt
    try:
        d = _dt.datetime.strptime(s[:10], "%Y-%m-%d")
    except ValueError:
        return None
    return round((_dt.datetime.now() - d).total_seconds() / 86400.0, 1)


def _rows_sellersprite(payload: Any) -> List[Dict[str, Any]]:
    items = deep_get(payload, "data.items", "items", default=None) if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    rows = []
    for it in items:
        if not isinstance(it, dict):
            continue
        sales = _f(it.get("units"))
        if sales is None:
            sales = _f(it.get("amzUnit"))   # 没有父体月销时退到子体月销
        seller_type = str(it.get("fulfillment") or it.get("sellerType") or "").strip().upper()
        seller_name = html.unescape(str(it.get("sellerName") or it.get("seller") or "")).strip()[:60]
        is_amz = seller_type == "AMZ" or seller_name.lower() in {"amazon", "amazon.com", "amazon retail"}
        rows.append({
            "asin": clean_asin(it.get("asin")),
            "title": html.unescape(str(it.get("title") or ""))[:120],
            "price": _f(it.get("price")),
            "rating": _f(it.get("rating")),
            "reviews": _f(it.get("ratings")),
            "monthly_orders": sales,
            "listed_age_days": _age_days_ms(it.get("availableDate")),
            "brand": html.unescape(str(it.get("brand") or ""))[:60],
            "seller_type": seller_type,
            "seller_name": seller_name,
            "is_amazon_retail": is_amz,
            "node_id_path": str(it.get("nodeIdPath") or "").strip(),
        })
    return rows


def _rows_sorftime(payload: Any) -> List[Dict[str, Any]]:
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    rows = []
    for it in items:
        if not isinstance(it, dict):
            continue
        sales = _f(it.get("monthly_sales_volume"))
        rows.append({
            "asin": clean_asin(it.get("asin")),
            "title": str(it.get("title") or "")[:120],
            "price": _f(it.get("price")),
            "rating": _f(it.get("ratings")),
            "reviews": _f(it.get("rating_count")),
            # sorftime 用 -1 表示「该期无数据」，转成缺值
            "monthly_orders": sales if (sales is not None and sales > 0) else None,
            "listed_age_days": _age_days_str(it.get("online_date")),
            "brand": str(it.get("brand") or "")[:60],
        })
    return rows


def _rows_xydc(payload: Any) -> List[Dict[str, Any]]:
    data = payload.get("data") if isinstance(payload, dict) else None
    items = data.get("list") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    rows = []
    for it in items:
        if not isinstance(it, dict):
            continue
        info = it.get("asinInfo") if isinstance(it.get("asinInfo"), dict) else {}
        sales = None
        for period in ((it.get("asinsTrends") or {}).get("periods") or []):
            if isinstance(period, dict) and str(period.get("period") or "") == "last30days":
                sales = _f(deep_get(period, "sales.value", default=None))
        rows.append({
            "asin": clean_asin(it.get("asin") or info.get("asin")),
            "title": str(info.get("title") or it.get("title") or "")[:120],
            "price": _f(info.get("price")),
            "rating": _f(info.get("stars")),
            "reviews": _f(info.get("ratings")),
            "monthly_orders": sales,
            "listed_age_days": None,
            "brand": str(info.get("brand") or "")[:60],
        })
    return rows


_SCREEN_ROW_PARSERS = {"sellersprite": _rows_sellersprite, "sorftime": _rows_sorftime, "xydc": _rows_xydc}


def screen_rows(payload: Any, connector: str) -> List[Dict[str, Any]]:
    """把某个数据源的商品列表返回统一成 {asin,title,price,rating,reviews,monthly_orders,listed_age_days,brand}。"""
    parse = _SCREEN_ROW_PARSERS.get(str(connector or ""))
    rows = parse(payload) if parse else []
    return [r for r in rows if r.get("asin") or r.get("monthly_orders") is not None]


def peer_metrics(rows: List[Dict[str, Any]], low_review_max: int = 30,
                 ref_reviews_min: int = 100, ref_reviews_max: int = 200,
                 young_days: int = 365) -> Dict[str, Any]:
    """从商品样本算六道门上游数字。样本是「关键词下的头部商品」，不是人工挑的同特征集——
    调用方必须把这个口径写进报告（peer_auto），置信度封顶「中」。"""
    out: Dict[str, Any] = {}
    rows = [r for r in rows if _f(r.get("monthly_orders")) is not None]
    if not rows:
        return out
    orders = sorted((_f(r["monthly_orders"]) for r in rows if _f(r["monthly_orders"]) > 0), reverse=True)
    out["peer_sample_n"] = len(rows)
    out["peer_count"] = len(orders)
    if orders:
        out["peer_avg_monthly"] = round(sum(orders) / len(orders))
        out["head_monthly_sales"] = orders[0]
        # 断崖法（方法论 §5.1）：从上往下找第一个 ≥1.3 倍的断点，断点以上是头部档（代理口径）
        top5 = orders[:5]
        out["top5_avg_monthly"] = round(sum(top5) / len(top5))
        for i in range(len(orders) - 1):
            if orders[i + 1] > 0 and orders[i] / orders[i + 1] >= 1.3:
                out["peer_cliff"] = {"ratio": round(orders[i] / orders[i + 1], 2),
                                     "head_tier": i + 1, "head_tier_min": orders[i],
                                     "after_tier": orders[i + 1]}
                break
    low = [_f(r["monthly_orders"]) for r in rows
           if _f(r.get("reviews")) is not None and _f(r.get("reviews")) <= low_review_max
           and _f(r["monthly_orders"]) is not None]
    low = [x for x in low if x > 0]
    if low:
        out["low_review_avg"] = round(sum(low) / len(low))
        out["low_review_sellers"] = len(low)
    ref = [_f(r["monthly_orders"]) for r in rows
           if _f(r.get("reviews")) is not None and ref_reviews_min <= _f(r.get("reviews")) <= ref_reviews_max
           and _f(r["monthly_orders"]) is not None]
    ref = [x for x in ref if x > 0]
    if ref:
        out["ref_reviews_median"] = round(median(ref))
        out["unsaturation_ref_n"] = len(ref)
    if out.get("low_review_avg") and out.get("top5_avg_monthly"):
        out["review_band_difficulty_pct"] = round(out["low_review_avg"] / out["top5_avg_monthly"] * 100, 1)
    if out.get("low_review_avg") and out.get("ref_reviews_median"):
        out["unsaturation_ratio"] = round(out["low_review_avg"] / out["ref_reviews_median"], 3)
    prices = [p for p in (_f(r.get("price")) for r in rows) if p and p > 0]
    if prices:
        out["avg_price_usd"] = _median(prices)
    reviews = [_f(r.get("reviews")) for r in rows]
    reviews = [r for r in reviews if r is not None]
    if reviews:
        out["median_reviews"] = _median(reviews)
    ages = [a for a in (r.get("listed_age_days") for r in rows) if a is not None]
    if ages:
        out["young_listing_share"] = round(sum(1 for a in ages if a <= young_days) / len(ages), 3)
    # XP-31：零新增调用补算 90/180 天新品数量占比、新品销量占比、独立品牌与自营占比
    total_sales = sum(orders) if orders else 0.0
    age_rows = [r for r in rows if _f(r.get("listed_age_days")) is not None]
    out["new_release_has_age_data"] = bool(age_rows)
    if age_rows:
        n_age = len(age_rows)
        age_total_sales = sum(_f(r.get("monthly_orders")) or 0.0 for r in age_rows)
        for win_days, prefix in ((90, "new_90d"), (180, "new_180d")):
            sub = [r for r in age_rows if (_f(r.get("listed_age_days")) or 99999) <= win_days]
            sub_sales = sum(_f(r.get("monthly_orders")) or 0.0 for r in sub)
            out[f"{prefix}_count"] = len(sub)
            out[f"{prefix}_listing_share"] = round(len(sub) / n_age, 4) if n_age else None
            out[f"{prefix}_sales_total"] = round(sub_sales, 1)
            out[f"{prefix}_sales_share"] = round(sub_sales / age_total_sales, 4) if age_total_sales > 0 else None
            brands = {str(r.get("brand") or "").strip().lower() for r in sub if str(r.get("brand") or "").strip()}
            sellers = {str(r.get("seller") or r.get("seller_name") or "").strip().lower()
                       for r in sub if str(r.get("seller") or r.get("seller_name") or "").strip()}
            out[f"{prefix}_unique_brands"] = len(brands)
            out[f"{prefix}_unique_sellers"] = len(sellers) if sellers else None
    else:
        out["new_release_age_missing"] = True
    amz_brands = {"amazon", "amazon basics", "amazonbasics", "amazon essentials", "amazon commercial", "solimo"}
    amz_sales = 0.0
    amz_top_rev = 0.0
    for r in rows:
        b = str(r.get("brand") or "").strip().lower()
        is_amz = bool(r.get("is_amazon_retail")) or b in amz_brands or str(r.get("seller_type") or "").upper() == "AMZ"
        if is_amz:
            mo = _f(r.get("monthly_orders")) or 0.0
            pr = _f(r.get("price")) or 0.0
            amz_sales += mo
            amz_top_rev = max(amz_top_rev, round(mo * pr, 2))
    if total_sales > 0:
        out["amazon_retail_share"] = round(amz_sales / total_sales, 4)
        out["amazon_retail_top_revenue_usd"] = round(amz_top_rev, 2) if amz_top_rev > 0 else 0.0
    out["top_competitors_sample"] = [
        {"asin": r.get("asin"), "title": r.get("title"), "price": _f(r.get("price")),
         "rating": _f(r.get("rating")), "reviews": _f(r.get("reviews")),
         "monthly_orders": _f(r.get("monthly_orders")), "brand": r.get("brand")}
        for r in rows[:10]]
    return out


def peer_params(sources: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """同特征筛查 → 六道门参数（peer_count / S / 低评论档均值 / 参照档中位）。
    引擎只在用户没手填这些值时注入，并带上 peer_auto=True 让置信度封顶「中」。"""
    peer = sources.get("peer_screen") or {}
    if not peer.get("payload"):
        return None
    rows = screen_rows(peer["payload"], str(peer.get("connector") or ""))
    d = peer_metrics(rows,
                     low_review_max=int(sources.get("low_review_max") or 30),
                     ref_reviews_min=int(sources.get("ref_reviews_min") or 100),
                     ref_reviews_max=int(sources.get("ref_reviews_max") or 200))
    out = {k: d[k] for k in ("peer_count", "peer_avg_monthly", "low_review_avg", "ref_reviews_median")
           if d.get(k) is not None}
    if not out:
        return None
    out["peer_auto"] = True
    return out


# ---------------- 汇总 ----------------

def build(sources: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """
    sources: {group: {"connector": str, "payload": Any, "eid": str}}
    返回 {"facts": {...}, "evidence_refs": {fact_key: eid}, "assumptions": [...]}
    """
    facts: Dict[str, Any] = {}
    refs: Dict[str, str] = {}
    assumptions: List[str] = []

    def merge(data: Dict[str, Any], eid: str, keys: Iterable[str]) -> None:
        for k in keys:
            if data.get(k) is not None:
                facts[k] = data[k]
                refs[k] = eid

    for key in ("keyword", "keyword_zh"):
        if sources.get(key):
            facts[key] = sources[key]

    trend = sources.get("trend") or {}
    if trend.get("payload"):
        if trend.get("connector") == "xydc":
            d = parse_xydc_trend(trend["payload"])
        else:
            d = parse_sif_trend(trend["payload"])
        merge(d, trend["eid"], ("search_volume_weekly", "search_volume_trend_pct", "trend_basis",
                                "keyword_rank", "demand_structure", "longtail_share"))

    comp = sources.get("competition") or {}
    if comp.get("payload"):
        if comp.get("connector") == "xydc":
            d = parse_xydc_competition(comp["payload"])
        else:
            d = parse_sif_competition(comp["payload"], young_days=int(sources.get("young_days") or 365),
                                      low_review_max=int(sources.get("low_review_max") or 30),
                                      ref_reviews_min=int(sources.get("ref_reviews_min") or 100),
                                      ref_reviews_max=int(sources.get("ref_reviews_max") or 200))
        merge(d, comp["eid"], ("top3_click_share", "visible_asin_count", "median_reviews",
                               "young_listing_share", "avg_price_usd", "price_iqr_ratio",
                               "natural_share", "concentration_level", "competition_mode",
                               "top_competitors_sample", "review_band_difficulty_pct",
                               "low_review_sellers", "head_monthly_sales", "unsaturation_ratio",
                               "unsaturation_ref_n"))

    up = sources.get("competition_upload") or {}
    up_eid = up.get("eid") or ""
    if up.get("payload"):
        d = parse_sif_competition(up["payload"], young_days=int(sources.get("young_days") or 365),
                                  low_review_max=int(sources.get("low_review_max") or 30),
                                  ref_reviews_min=int(sources.get("ref_reviews_min") or 100),
                                  ref_reviews_max=int(sources.get("ref_reviews_max") or 200))
        # 自有数据只补缺，不覆盖实时数据
        merge({k: v for k, v in d.items() if facts.get(k) is None}, up["eid"],
              ("median_reviews", "young_listing_share", "avg_price_usd", "price_iqr_ratio",
               "top_competitors_sample", "review_band_difficulty_pct", "low_review_sellers",
               "head_monthly_sales", "unsaturation_ratio", "unsaturation_ref_n"))

    # 同特征竞品筛查（关键词商品样本，≤100 行）：比 SIF 竞争格局的 top10 大一个量级，
    # 六道门上游数字以它为准；但用户上传的自有竞品表是人工口径，不让自动样本盖掉。
    peer = sources.get("peer_screen") or {}
    if peer.get("payload"):
        rows = screen_rows(peer["payload"], str(peer.get("connector") or ""))
        d = peer_metrics(rows,
                         low_review_max=int(sources.get("low_review_max") or 30),
                         ref_reviews_min=int(sources.get("ref_reviews_min") or 100),
                         ref_reviews_max=int(sources.get("ref_reviews_max") or 200),
                         young_days=int(sources.get("young_days") or 365))
        user_keys = {k for k, v in refs.items() if v and v == up_eid}
        merge({k: v for k, v in d.items() if k not in user_keys}, peer.get("eid") or "",
              ("head_monthly_sales", "review_band_difficulty_pct", "low_review_sellers",
               "low_review_avg", "ref_reviews_median", "unsaturation_ratio", "unsaturation_ref_n",
               "peer_count", "peer_avg_monthly", "peer_sample_n", "peer_cliff",
               "median_reviews", "avg_price_usd", "young_listing_share", "top_competitors_sample",
               "new_180d_listing_share", "new_180d_sales_share", "new_90d_listing_share",
               "new_90d_sales_share", "amazon_retail_share"))
        if d.get("peer_sample_n"):
            facts["peer_screen_source"] = f"{peer.get('connector') or '?'}（{d['peer_sample_n']} 个样本）"
            refs["peer_screen_source"] = peer.get("eid") or ""


    # 非美站搜索样本经常只有 price，没有币种。保留原始本币参考样本，但不要用裸数冒充美元测算。
    market = sources.get("target_market") or "US"
    if market != "US" and "avg_price_usd" in facts:
        price_source = next((s for s in (comp, peer, up) if s.get("eid") == refs.get("avg_price_usd")), {})
        payload = price_source.get("payload")
        currency = payload.get("currency") if isinstance(payload, dict) else None
        if price_source is not up and currency != "USD":
            orig_ref = refs.pop("avg_price_usd", None)
            price = facts.pop("avg_price_usd")
            site_cur = {
                "UK": "GBP", "GB": "GBP", "DE": "EUR", "FR": "EUR", "IT": "EUR", "ES": "EUR",
                "JP": "JPY", "CA": "CAD", "AU": "AUD", "MX": "MXN",
            }.get(str(market).upper(), str(currency or "LOCAL"))
            facts["competitor_price_local_median"] = price
            facts["competitor_price_currency"] = site_cur
            if orig_ref:
                refs["competitor_price_local_median"] = orig_ref
            assumptions.append(
                f"{market} 站竞品中位价 {price}（口径参考：{site_cur}）未确认美元口径，未自动填入美元目标售价；请补充目标售价后重算毛利"
            )

    info = sources.get("keyword_info") or {}
    if info.get("payload"):
        d = parse_xydc_keyword_info(info["payload"], facts.get("keyword", ""))
        merge(d, info["eid"], ("search_volume_weekly", "top3_click_share", "keyword_rank",
                               "click_conversion_rate"))

    demand = sources.get("demand") or {}
    if demand.get("payload"):
        d = parse_sif_demand(demand["payload"], facts.get("keyword", ""))
        merge(d, demand["eid"], ("weeks_to_peak", "peak_month", "seasonality", "season_position",
                                 "annual_growth_pct", "search_volume_trend_pct", "trend_basis",
                                 "demand_diagnosis", "demand_interpretation"))

    supply = sources.get("supply") or {}
    if _fetched(supply):
        d = parse_1688(supply.get("payload") or [], str(supply.get("query") or facts.get("keyword_zh")
                                                        or facts.get("keyword") or ""), sources.get("product_title") or "")
        if not d:
            # 查成功、一条报价都没回：1688 0 报价是事实，不是缺数据（回了但全对不上的，parse 会记 raw_count）
            d = {"supply_offers": 0}
        merge(d, supply["eid"], ("supply_offers", "supply_supplier_count", "supply_price_cny_min",
                                 "supply_price_cny_median", "supply_moq_min",
                                 "supply_moq_median", "supply_samples", "supply_raw_count"))

    ip = sources.get("ip") or {}
    if ip.get("payload") is not None:
        d = parse_patents(ip["payload"])
        merge(d, ip["eid"], ("ip_findings_count", "ip_samples"))

    # 图片识货：识别结果是「这个产品是什么」的说明，不参与阈值判定；
    # 以图搜同款、外观专利以图检索的结果才是事实，能补上关键词路线漏掉的东西。
    img = sources.get("image") or {}
    a = img.get("analysis") or {}
    if a:
        merge({"image_product_zh": a.get("product_name_zh"), "image_product_en": a.get("product_name_en"),
               "image_keyword": a.get("keyword"), "image_keyword_zh": a.get("keyword_zh"),
               "image_confidence": a.get("confidence"), "image_category": a.get("category"),
               "image_features": a.get("features"), "image_risk_flags": a.get("risk_flags"),
               "image_url": img.get("image_url") or img.get("public_url")},
              img.get("eid") or "", ("image_product_zh", "image_product_en", "image_keyword",
                                     "image_keyword_zh", "image_confidence", "image_category",
                                     "image_features", "image_risk_flags", "image_url"))

    sup_img = sources.get("supply_image") or {}
    if _fetched(sup_img):
        # 以图搜回来的本身就是同款候选，title 跟图片并不共享字面，别再过文字相关性
        d = parse_1688(sup_img.get("payload") or [], "") or {"supply_offers": 0}
        merge({f"image_supply_{k[len('supply_'):]}": v for k, v in d.items() if k.startswith("supply_")},
              sup_img["eid"], ("image_supply_offers", "image_supply_price_cny_min", "image_supply_samples"))

    ip_img = sources.get("ip_image") or {}
    if ip_img.get("payload") is not None:
        d = parse_patents(ip_img["payload"])
        hits = d.get("ip_findings_count")
        merge({"image_ip_findings_count": hits, "image_ip_samples": d.get("ip_samples")},
              ip_img["eid"], ("image_ip_findings_count", "image_ip_samples"))
        # 关键词和以图两路查专利，取大者：任一路查到就算有风险，不能被另一路的 0 抹掉
        # 关键词那一路没跑通时，以图这一路的结果（含 0 命中）就是唯一的专利检索结论
        kw_hits = facts.get("ip_findings_count")
        if isinstance(hits, (int, float)) and (kw_hits is None or kw_hits < hits):
            facts["ip_findings_count"] = hits
            refs["ip_findings_count"] = ip_img["eid"]

    voc = sources.get("voc") or {}
    if _fetched(voc):
        d = parse_voc(voc.get("payload"), str(voc.get("query") or "")) if voc.get("payload") else {}
        if d.get("voc_dropped"):
            assumptions.append(f"用户声音：Reddit 搜到 {d['voc_total']} 条，其中 {d['voc_dropped']} 条与「{voc.get('query')}」无关，已剔除")
        if d.get("voc_samples"):
            merge(d, voc["eid"], ("has_voc", "voc_samples"))
            facts["voc_count"] = len(d["voc_samples"])
            refs["voc_count"] = voc["eid"]
        else:
            # 取到了、但一条讨论都没有：这是事实（0 条），不是缺数据。
            # 记下来，报告里要写明「没搜到」，别让它跟「没查」混为一谈。
            merge({"has_voc": False, "voc_count": 0}, voc["eid"], ("has_voc", "voc_count"))

    eco = sources.get("economics") or {}
    if eco:
        merge(eco.get("facts") or {}, eco.get("eid", ""), FACT_KEYS)
        assumptions.extend(eco.get("assumptions") or [])

    ov = sources.get("override") or {}
    if ov.get("facts"):
        merge(ov["facts"], ov.get("eid", ""), tuple(ov["facts"].keys()))
        assumptions.append("以下数值由用户手动提供：" + "、".join(ov["facts"].keys()))

    return {"facts": facts, "evidence_refs": refs, "assumptions": assumptions}


# 允许用户手填覆盖的事实（数值型）
OVERRIDABLE = ("search_volume_weekly", "search_volume_trend_pct", "top3_click_share", "visible_asin_count",
               "median_reviews", "young_listing_share", "avg_price_usd", "natural_share", "supply_offers",
               "supply_moq_min", "ip_findings_count", "review_band_difficulty_pct", "weeks_to_peak",
               "head_monthly_sales", "unsaturation_ratio", "unsaturation_ref_n")


def clean_overrides(raw: Any) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if k in OVERRIDABLE and _f(v) is not None:
                out[k] = _ratio(v) if k in ("top3_click_share", "young_listing_share", "natural_share") else _f(v)
    return out


def missing_groups(sources: Dict[str, Dict[str, Any]]) -> List[Dict[str, str]]:
    """哪些数据组没拿到，用于报告里的“缺口清单”。"""
    out = []
    groups = (("trend", "需求趋势"), ("competition", "竞争格局"),
              ("demand", "需求生命周期"), ("supply", "1688 货源"),
              ("ip", "专利初筛"), ("economics", "成本与毛利"))
    for key, label in groups:
        src = sources.get(key) or {}
        got = bool(src.get("facts")) if key == "economics" else bool(src.get("payload"))
        if not got:
            out.append({"group": key, "label": label, "error": src.get("error") or "未获取"})
    return out


# ---------------- P0-2 增量解析器（长尾词 / 标价历史 / 类目新品分布 / Google Trends） ----------------

def parse_longtail_keywords(payload: Any, connector: str = "", limit: int = 3) -> List[Dict[str, Any]]:
    """兼容 SIF / 西柚 / Sorftime / 卖家精灵长尾词扩展返回，优先取有搜索量索引的前 limit 个精确长尾词。"""
    rows: List[Dict[str, Any]] = []
    for lst in _lists(payload):
        dicts = [x for x in lst if isinstance(x, dict) and any(
            x.get(k) for k in ("keyword", "searchTerm", "search_term", "word", "term", "keywords")
        )]
        if len(dicts) > len(rows):
            rows = dicts
    # SIF 返回会混排 data_status="not_indexed"（search_volume=null）行，排序时让有实测搜索量的排前面
    indexed: List[Dict[str, Any]] = []
    unindexed: List[Dict[str, Any]] = []
    seen = set()
    for r in rows:
        kw = str(r.get("keyword") or r.get("searchTerm") or r.get("search_term") or r.get("word") or r.get("term") or "").strip().lower()
        if not kw or kw in seen:
            continue
        seen.add(kw)
        vol = _first_num(r, ("weeklySearchVolume", "weekly_search_volume", "search_volume", "searches", "monthly_searches", "searchVolume"))
        tr = _first_num(r, ("trend_pct", "yoy_change", "growth_rate", "searchTrend"))
        item: Dict[str, Any] = {"keyword": kw, "volume": vol, "trend_pct": tr, "connector": connector}
        vol90 = _first_num(r, ("search_volume_90d", "searchVolume90d"))
        if vol90 is not None:
            item["volume_90d"] = vol90
        c3 = _first_num(r, ("click_share_top3", "clickShareTop3"))
        if c3 is not None:
            item["click_share_top3"] = c3
        cv3 = _first_num(r, ("conversion_share_top3", "conversionShareTop3"))
        if cv3 is not None:
            item["conversion_share_top3"] = cv3
        cvr = _first_num(r, ("cvr",))
        if cvr is not None:
            item["cvr"] = cvr
        cpc = _first_num(r, ("cpc",))
        if cpc is not None:
            item["cpc"] = cpc
        if r.get("entry_signal"):
            item["entry_signal"] = str(r["entry_signal"])[:160]
        if r.get("data_status"):
            item["data_status"] = str(r["data_status"])
        if vol is not None and str(r.get("data_status") or "") != "not_indexed":
            indexed.append(item)
        else:
            unindexed.append(item)
    return (indexed + unindexed)[: max(1, int(limit))]


def _extract_time_series_values(series: Any, *, min_val: float = 0.0, max_val: float = 1e9) -> List[float]:
    """抽取 Keepa / Sellersprite 时间序列（[{timePoint, value}, ...] 或 [[ts, val], ...]），按时间排序。"""
    if not isinstance(series, list):
        return []
    pairs: List[Tuple[float, float]] = []
    for idx, pt in enumerate(series):
        ts = float(idx)
        val = None
        if isinstance(pt, dict):
            val = _first_num(pt, ("value", "price", "val", "amount"))
            t = _first_num(pt, ("timePoint", "time", "timestamp", "date"))
            if t is not None:
                ts = t
        elif isinstance(pt, (list, tuple)) and len(pt) >= 2:
            t = _f(pt[0])
            val = _f(pt[1])
            if t is not None:
                ts = t
        if val is not None and min_val <= val <= max_val:
            pairs.append((ts, val))
    pairs.sort(key=lambda x: x[0])
    return [v for _, v in pairs]


def parse_price_history(payload: Any, connector: str = "") -> Dict[str, Any]:
    """解析卖家精灵 keepa_info / Sorftime product_trend / 西柚 get_asin_info_trends 的标价历史与促销波动。"""
    prices: List[float] = []
    coupons: List[float] = []
    list_prices: List[float] = []
    deal_points = 0

    # 1) 优先识别卖家精灵 Keepa 嵌套时间序列（data.buyBox / data.price / data.priceList / data.dealPrice / data.coupon）
    body = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else payload
    if isinstance(body, dict):
        for key in ("buyBox", "price", "buyBoxPrice", "amazonPrice", "new"):
            if isinstance(body.get(key), list) and body.get(key):
                vals = _extract_time_series_values(body[key], min_val=0.5, max_val=5000.0)
                if vals:
                    prices = vals
                    break
        if isinstance(body.get("priceList"), list):
            list_prices = _extract_time_series_values(body["priceList"], min_val=0.5, max_val=5000.0)
        if isinstance(body.get("dealPrice"), list):
            deal_points = len(_extract_time_series_values(body["dealPrice"], min_val=0.5, max_val=5000.0))
        for ckey in ("coupon", "couponHistory", "coupons"):
            if isinstance(body.get(ckey), list) and body.get(ckey):
                coupons = _extract_time_series_values(body[ckey], min_val=0.0, max_val=90.0)
                if coupons:
                    break

    # 2) 回落：兼容 Sorftime product_trend / 西柚 get_asin_info_trends 及扁平点列表
    if not prices:
        for d in _dicts(payload):
            p = _first_num(d, ("price", "buyBoxPrice", "amazonPrice", "avgPrice", "sale_price", "listingPrice"))
            if p is not None and 0.5 <= p <= 5000:
                prices.append(p)
            c = _first_num(d, ("coupon", "coupon_pct", "couponDiscount", "discount_pct", "promo_pct"))
            if c is not None and 0 <= c <= 90:
                coupons.append(c)

    if not prices:
        return {"ok": False, "connector": connector, "price_history_stable": None, "points": 0}
    med = round(median(prices), 2)
    pmin, pmax = round(min(prices), 2), round(max(prices), 2)
    drop_pct = round((pmax - pmin) / pmax * 100, 1) if pmax > 0 else 0.0
    max_coupon = round(max(coupons), 1) if coupons else 0.0
    # 标价长期振幅 > 35% 或高频大额券 >= 25% 视为促销驱动/价格不稳
    stable = drop_pct <= 35.0 and max_coupon < 25.0
    out: Dict[str, Any] = {
        "ok": True,
        "connector": connector,
        "points": len(prices),
        "median_price": med,
        "min_price": pmin,
        "max_price": pmax,
        "price_drop_pct": drop_pct,
        "coupon_pct": max_coupon,
        "deal_points": deal_points,
        "price_history_stable": stable,
    }
    if list_prices:
        out["list_price_median"] = round(median(list_prices), 2)
    return out


def parse_category_new_releases(payload: Any, connector: str = "") -> Dict[str, Any]:
    """解析卖家精灵 market_listing_date_distribution（按上架周期分组）为新品数量/销量双份额结构。"""
    rows = deep_get(payload, "data", "list", default=None) if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or not rows:
        return {"ok": False, "connector": connector}
    buckets = [r for r in rows if isinstance(r, dict) and (r.get("label") or r.get("shelfTime"))]
    if not buckets:
        return {"ok": False, "connector": connector}

    total_products = 0
    total_units = 0.0
    n90_cnt, n90_units, n90_ratio = 0, 0.0, 0.0
    n180_cnt, n180_units, n180_ratio = 0, 0.0, 0.0
    has_ratio = False

    def _bucket_months(label: str) -> Optional[int]:
        s = label.strip().lower()
        if any(tok in s for tok in ("1个月", "1 month", "30天", "30 day")):
            return 1
        if any(tok in s for tok in ("3个月", "3 month", "90天", "90 day")):
            return 3
        if any(tok in s for tok in ("半年", "6个月", "6 month", "180天", "180 day")):
            return 6
        if "1年半" in s or "18个月" in s:
            return 18
        if "1年" in s or "12个月" in s or "1 year" in s:
            return 12
        return None

    for b in buckets:
        label = str(b.get("label") or b.get("shelfTime") or "")
        prods = int(_first_num(b, ("products", "count", "asins_count")) or len(b.get("asins") or []) or 0)
        units = float(_first_num(b, ("units", "sales", "monthly_orders")) or 0.0)
        ratio = _first_num(b, ("unitsRatio", "salesRatio", "sales_share"))
        if ratio is not None:
            has_ratio = True
        total_products += prods
        total_units += units
        months = _bucket_months(label)
        if months is not None and months <= 3:
            n90_cnt += prods
            n90_units += units
            if ratio is not None:
                n90_ratio += ratio
        if months is not None and months <= 6:
            n180_cnt += prods
            n180_units += units
            if ratio is not None:
                n180_ratio += ratio

    if total_products <= 0:
        return {"ok": False, "connector": connector}
    s90 = round(n90_ratio, 4) if has_ratio else (round(n90_units / total_units, 4) if total_units > 0 else None)
    s180 = round(n180_ratio, 4) if has_ratio else (round(n180_units / total_units, 4) if total_units > 0 else None)
    return {
        "ok": True,
        "connector": connector,
        "total_listings": total_products,
        "total_monthly_sales": round(total_units, 1),
        "new_90d_count": n90_cnt,
        "new_90d_listing_share": round(n90_cnt / total_products, 4),
        "new_90d_total_monthly_sales": round(n90_units, 1),
        "new_90d_sales_share": s90,
        "new_180d_count": n180_cnt,
        "new_180d_listing_share": round(n180_cnt / total_products, 4),
        "new_180d_total_monthly_sales": round(n180_units, 1),
        "new_180d_sales_share": s180,
        "has_listed_age_days": True,
        "denominator_name": f"{connector or 'sellersprite'} 类目上架时间分布（Top{total_products}）",
    }


def _parse_trend_date(dt: Any) -> Tuple[Optional[float], Optional[int]]:
    """把 ISO 日期串或毫秒/秒级 Unix 时间戳统一转为 (sort_ts, calendar_year)。"""
    if dt is None or isinstance(dt, bool):
        return None, None
    if isinstance(dt, (int, float)) or (isinstance(dt, str) and dt.strip().isdigit() and len(dt.strip()) >= 9):
        try:
            num = float(dt)
            sec = num / 1000.0 if num > 1e11 else num
            d = datetime.datetime.fromtimestamp(sec, tz=datetime.timezone.utc)
            return sec, d.year
        except (ValueError, OSError, OverflowError):
            return None, None
    s = str(dt).strip()
    m = re.match(r"^(\d{4})(?:[-/](\d{1,2})(?:[-/](\d{1,2}))?)?", s)
    if m:
        yr = int(m.group(1))
        mo = int(m.group(2) or 1)
        dy = int(m.group(3) or 1)
        try:
            ts = datetime.datetime(yr, max(1, min(12, mo)), max(1, min(28, dy)), tzinfo=datetime.timezone.utc).timestamp()
            return ts, yr
        except ValueError:
            return None, yr
    return None, None


def parse_google_trend(payload: Any) -> Dict[str, Any]:
    """解析卖家精灵 google_trend 返回（支持毫秒时间戳与 ISO 日期），抽出覆盖年数与方向。"""
    pts: List[Tuple[float, int, float]] = []
    for idx, d in enumerate(_dicts(payload)):
        v = _first_num(d, ("value", "interest", "score", "index", "trend"))
        dt = d.get("date") if d.get("date") is not None else (
            d.get("time") if d.get("time") is not None else (d.get("week") or d.get("month"))
        )
        if v is not None and dt is not None:
            ts, yr = _parse_trend_date(dt)
            if yr is not None:
                pts.append((ts if ts is not None else float(idx), yr, v))
    if len(pts) < 4:
        return {"ok": False, "direction": None, "years_covered": 0, "points": len(pts)}
    pts.sort(key=lambda x: x[0])
    vals = [x[2] for x in pts]
    years = sorted({x[1] for x in pts})
    mid = len(vals) // 2
    a = sum(vals[:mid]) / max(mid, 1)
    b = sum(vals[mid:]) / max(len(vals) - mid, 1)
    pct = round((b - a) / a * 100, 1) if a > 0 else 0.0
    direction = "up" if pct >= 8.0 else ("down" if pct <= -8.0 else "flat")
    return {
        "ok": True,
        "points": len(vals),
        "years_covered": max(1, len(years)),
        "year_range": f"{years[0]}-{years[-1]}" if len(years) >= 2 else str(years[0]),
        "change_pct": pct,
        "direction": direction,
    }


# ---------------- P0-1 逆向找品解析器（主品评论 / 关联曝光 / 变体 / 详情规格） ----------------

def parse_asin_reviews(
    payload: Any,
    connector: str = "",
    max_items: int = 30,
    fallback_asin: str = "",
) -> List[Dict[str, Any]]:
    """统一解析 Sorftime / 西柚 / 卖家精灵 的 ASIN 评论列表，重点提取 1–3 星差评原文。"""
    rows: List[Dict[str, Any]] = []
    for lst in _lists(payload):
        dicts = [x for x in lst if isinstance(x, dict) and any(
            x.get(k) for k in ("content", "body", "review_content", "text", "title", "reviewText")
        )]
        if len(dicts) > len(rows):
            rows = dicts
    anchor = clean_asin(fallback_asin)
    out: List[Dict[str, Any]] = []
    for r in rows[: max_items * 2]:
        text = " ".join(str(r.get(k) or "").strip() for k in ("title", "content", "body", "review_content", "text", "reviewText") if r.get(k)).strip()
        if not text:
            continue
        rating = _first_num(r, ("rating", "stars", "star", "score", "star_rating"))
        v_asin = clean_asin(r.get("asin") or r.get("variant_asin"))
        out.append({
            "asin": v_asin or anchor,
            "anchor_asin": anchor or v_asin,
            "variant_asin": v_asin,
            "variant_attribute": str(r.get("variant_attribute") or "")[:120],
            "rating": rating,
            "text": text[:400],
            "date": str(r.get("date") or r.get("review_date") or "")[:20],
            "is_vp": r.get("is_vp"),
            "helpful": int(_first_num(r, ("helpful",)) or 0),
            "connector": connector,
        })
        if len(out) >= max_items:
            break
    return out


def parse_related_exposure(payload: Any, connector: str = "", max_items: int = 20) -> List[Dict[str, Any]]:
    """统一解析 Sorftime related_product_exposure / 卖家精灵 asin_competitor 的同购/关联商品列表。

    Sorftime 返回按查询主品的子变体分组，真正的关联宿主 ASIN 位于每条记录的 `organic` / `ad` 数组内的 `host_asin` 字段。
    """
    rows: List[Dict[str, Any]] = []
    for lst in _lists(payload):
        dicts = [x for x in lst if isinstance(x, dict) and (x.get("asin") or x.get("related_asin") or x.get("title") or x.get("host_asin"))]
        if len(dicts) > len(rows):
            rows = dicts

    # 1) 检测 Sorftime 关联曝光结构（元素包含 organic / ad 数组且内含 host_asin）
    has_nested_host = any(
        isinstance(r.get("organic"), list) or isinstance(r.get("ad"), list)
        for r in rows
    )
    if has_nested_host:
        self_asins = {clean_asin(r.get("asin")) for r in rows if clean_asin(r.get("asin"))}
        agg: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            for etype in ("organic", "ad"):
                entries = r.get(etype)
                if not isinstance(entries, list):
                    continue
                for e in entries:
                    if not isinstance(e, dict):
                        continue
                    hasin = clean_asin(e.get("host_asin") or e.get("asin"))
                    if not hasin or hasin in self_asins:
                        continue
                    rec = agg.setdefault(hasin, {
                        "asin": hasin,
                        "title": str(e.get("title") or "").strip()[:160],
                        "price": _first_num(e, ("price", "sale_price")),
                        "brand": str(e.get("brand") or "")[:60],
                        "exposure_types": set(),
                        "page_positions": set(),
                        "exposure_hits": 0,
                        "connector": connector or "sorftime",
                    })
                    rec["exposure_types"].add(etype)
                    if e.get("page_position"):
                        rec["page_positions"].add(str(e["page_position"]))
                    rec["exposure_hits"] += 1
        ordered = sorted(
            agg.values(),
            key=lambda x: ("organic" not in x["exposure_types"], -x["exposure_hits"], x["asin"]),
        )
        out_nested: List[Dict[str, Any]] = []
        for rec in ordered[:max_items]:
            out_nested.append({
                "asin": rec["asin"],
                "title": rec["title"] or f"关联宿主 ASIN {rec['asin']}",
                "price": rec["price"],
                "brand": rec["brand"],
                "exposure_types": sorted(rec["exposure_types"]),
                "page_positions": sorted(rec["page_positions"]),
                "exposure_hits": rec["exposure_hits"],
                "connector": rec["connector"],
            })
        if out_nested:
            return out_nested

    # 2) 通用扁平关联列表（卖家精灵 asin_competitor / 兼容 fixture）
    out: List[Dict[str, Any]] = []
    seen = set()
    for r in rows:
        asin = clean_asin(r.get("asin") or r.get("related_asin") or r.get("product_asin") or r.get("host_asin"))
        title = html.unescape(str(r.get("title") or r.get("product_name") or r.get("name") or "")).strip()
        key = asin or title.lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append({
            "asin": asin,
            "title": title[:160],
            "price": _first_num(r, ("price", "sale_price")),
            "brand": html.unescape(str(r.get("brand") or ""))[:60],
            "connector": connector,
        })
        if len(out) >= max_items:
            break
    return out


def _parse_kv_property(prop: Any) -> Dict[str, str]:
    """解析 Sorftime 变体/属性串，支持 'Key:Val,Key2:Val2'、'K=V;K2=V2' 及 JSON 字符串交替数组。"""
    out: Dict[str, str] = {}
    if not prop:
        return out
    if isinstance(prop, dict):
        return {str(k).strip(): html.unescape(str(v)).strip() for k, v in prop.items() if k and v is not None}
    raw = prop
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("[") and s.endswith("]"):
            try:
                raw = json.loads(s)
            except ValueError:
                raw = s
    if isinstance(raw, list):
        # 支持交替键值数组 ["Brand","X","Size","7 oz"] 或 ["Brand:X", ...]
        if len(raw) >= 2 and all(isinstance(x, str) for x in raw) and not any(":" in x for x in raw[:4]):
            for i in range(0, len(raw) - 1, 2):
                k = html.unescape(str(raw[i])).strip()
                v = html.unescape(str(raw[i + 1])).strip()
                if k and v:
                    out[k] = v
            return out
        for entry in raw:
            if isinstance(entry, str):
                m = re.match(r"^\s*([^:=]+?)\s*[:=]\s*(.+?)\s*$", entry)
                if m:
                    out[html.unescape(m.group(1)).strip()] = html.unescape(m.group(2)).strip()
        return out
    if isinstance(raw, str):
        # 逗号或分号分隔的 "Flavor Name:Chicken,Set name:7 Ounce,Size:7 Ounce (Pack of 1)"
        for seg in re.split(r"\s*[,;｜|]\s*", raw):
            m = re.match(r"^\s*([^:=]+?)\s*[:=]\s*(.+?)\s*$", seg)
            if m:
                out[html.unescape(m.group(1)).strip()] = html.unescape(m.group(2)).strip()
    return out


def parse_asin_variations(payload: Any, connector: str = "", max_items: int = 30) -> List[Dict[str, Any]]:
    """解析 Sorftime / 西柚 的 ASIN 变体明细（规格、尺寸、销量/价格）。"""
    rows: List[Dict[str, Any]] = []
    for lst in _lists(payload):
        dicts = [x for x in lst if isinstance(x, dict) and (
            x.get("asin") or x.get("size") or x.get("color") or x.get("attributes") or x.get("property")
        )]
        if len(dicts) > len(rows):
            rows = dicts
    out: List[Dict[str, Any]] = []
    for r in rows[:max_items]:
        attrs = _parse_kv_property(r.get("property") or r.get("attributes"))
        attrs_low = {k.lower(): v for k, v in attrs.items()}
        size = str(
            r.get("size") or deep_get(r, "attributes.size", default="")
            or attrs_low.get("size") or attrs_low.get("set name") or attrs_low.get("capacity") or ""
        ).strip()
        color = str(
            r.get("color") or deep_get(r, "attributes.color", default="")
            or attrs_low.get("color") or attrs_low.get("color name")
            or attrs_low.get("flavor name") or attrs_low.get("flavor") or attrs_low.get("style") or ""
        ).strip()
        sales = _first_num(r, ("monthly_sales", "monthly_orders", "units", "sales_30d", "sales_volume"))
        if sales is not None and sales < 0:
            sales = None  # Sorftime 用 -1 表示近 15 天未抓到销量，不能当负销量
        out.append({
            "asin": clean_asin(r.get("asin")),
            "title": html.unescape(str(r.get("title") or ""))[:140],
            "size": size,
            "color": color,
            "property": str(r.get("property") or "")[:200],
            "attributes": attrs,
            "price": _first_num(r, ("price",)),
            "monthly_orders": sales,
            "sales_amount_date": str(r.get("sales_amount_date") or ""),
            "connector": connector,
        })
    return out


def parse_asin_content(payload: Any, connector: str = "") -> Dict[str, Any]:
    """解析 Sorftime product_content / 卖家精灵 asin_detail 的标题、五点与产品/包装规格。"""
    row = deep_get(payload, "data.0", "data", "list.0", default=payload)
    if not isinstance(row, dict):
        return {"ok": False, "connector": connector}

    # 合并 Sorftime 的 property 与 product_info 交替键值数组
    attrs: Dict[str, str] = {}
    attrs.update(_parse_kv_property(row.get("property")))
    attrs.update(_parse_kv_property(row.get("product_info")))
    attrs_low = {k.lower(): v for k, v in attrs.items()}

    bullets = row.get("bullets") or row.get("bullet_points") or row.get("feature_bullets") or row.get("features") or []
    if isinstance(bullets, str):
        bullets = [ln.strip() for ln in re.split(r"<br\s*/?>|\n+", bullets, flags=re.I) if ln.strip()]
    if not bullets and isinstance(row.get("description"), str) and row.get("description").strip():
        parts = re.split(r"<br\s*/?>|\n+", row["description"], flags=re.I)
        bullets = [html.unescape(re.sub(r"<[^>]+>", " ", p)).strip() for p in parts if p.strip()]
    bullets = [html.unescape(str(b)).strip()[:300] for b in bullets[:8] if str(b).strip()]

    brand = str(
        row.get("brand") or attrs_low.get("brand name") or attrs_low.get("brand") or attrs_low.get("manufacturer") or ""
    ).strip()
    brand = html.unescape(brand).replace("；", ";")[:80]

    labeled_dims = str(
        row.get("dimensions") or row.get("product_dimensions")
        or deep_get(row, "size.product", "size.package", default="")
        or attrs_low.get("product dimensions") or attrs_low.get("item dimensions lxwxh")
        or attrs_low.get("package dimensions") or ""
    ).strip()
    weight = str(
        row.get("weight") or deep_get(row, "weight.product", "weight.package", default="")
        or attrs_low.get("item weight") or attrs_low.get("package weight") or ""
    ).strip()
    return {
        "ok": True,
        "connector": connector,
        "asin": clean_asin(row.get("asin")),
        "title": html.unescape(str(row.get("title") or attrs_low.get("item type name") or ""))[:240],
        "brand": brand,
        "bullets": bullets,
        "labeled_dimensions": labeled_dims,
        "weight": weight,
        "attributes": attrs,
        "save_label": str(row.get("save_label") or "")[:120],
    }
