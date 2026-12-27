# -*- coding: utf-8 -*-
"""P0-2 美国站站外热点证伪核心引擎（纯计算、零网络、确定性）。

覆盖方法论：
- XP-03：6 维可复用标签（buyer/scene/problem/substitute/purchase_intent/product_form）、
  创作者+帖子去重、传播热度（点/赞/播放仅 lead）与买家购买意图分离、英文同义词+宽词+精确形态词双链校验、
  统一状态机与证伪留证（window_falsified 必填 falsified_hypothesis）。
- XP-31：新品数量占比 vs 新品销量占比双拆 + 亚马逊自营集中度校验，拦截“新品多但没销量/自营垄断”伪蓝海；
  样本缺 listed_age_days 或缺分母口径时一律置 pending_verification。
- XP-36：US 同地域同周多年曲线对齐（覆盖年数、起量/峰值/回落/异常促销点）；
  仅 1 年基线、原始曲线未重跑或亚马逊与 Google Trends 趋势分歧 → pending_verification + 小样量与 /calendar 建议。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from app.core import evidence_state as ev

TAG_KEYS: Tuple[str, ...] = (
    "buyer",
    "scene",
    "problem",
    "substitute",
    "purchase_intent",
    "product_form",
)
TAG_LABELS: Dict[str, str] = {
    "buyer": "买家画像",
    "scene": "使用场景",
    "problem": "待解痛点",
    "substitute": "现有替代方案",
    "purchase_intent": "购买意图信号",
    "product_form": "商品形态",
}

_INTENT_RE = re.compile(
    r"\b(where to buy|link in bio|amazon|bought|buy|recommend|alternative|substitute|under \$|price|"
    r"worth buying|looking for|need a|switched to|repurchase)\b|哪里买|求链接|平替|值不值得买|下单|复购",
    re.I,
)
_MEDIA_VIRAL_RE = re.compile(
    r"\b(viral|tiktok made me|fyp|trending video|views|million views|unboxing|aesthetic)\b|爆火|播放|点赞|刷屏|网红",
    re.I,
)


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def classify_signal_kind(text: str, *, buyer_intent_comments: int = 0, platform: str = "") -> Dict[str, Any]:
    """区分素材传播（media_propagation，仅 lead）vs 买家意图（buyer_intent）。"""
    t = str(text or "")
    has_intent_text = bool(_INTENT_RE.search(t))
    has_media_text = bool(_MEDIA_VIRAL_RE.search(t))
    if buyer_intent_comments > 0 or has_intent_text or platform == "reddit":
        return {
            "kind": "buyer_intent",
            "label": "买家意图信号",
            "propagation_only": False,
        }
    return {
        "kind": "media_propagation",
        "label": "素材传播信号（仅作线索）",
        "propagation_only": True,
        "media_viral_hit": has_media_text,
    }


def dedup_offsite_posts(posts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按创作者 + 帖子去重，拆分自然 vs 付费、传播热度（播放/点赞仅作线索）vs 买家意图评论数。"""
    seen_post = set()
    creators = set()
    clean_posts: List[Dict[str, Any]] = []
    organic_posts = 0
    paid_posts = 0
    total_likes = 0
    total_views = 0
    total_intent_comments = 0
    intent_text_hits = 0

    for idx, raw in enumerate(posts or []):
        if not isinstance(raw, dict):
            continue
        pid = str(raw.get("post_id") or raw.get("url") or f"row_{idx}").strip()
        cid = str(raw.get("creator_id") or raw.get("author") or raw.get("creator_dedup_key") or f"anon_{idx}").strip().lower()
        dedup_key = f"{cid}::{pid}"
        if dedup_key in seen_post:
            continue
        seen_post.add(dedup_key)
        creators.add(cid)
        is_paid = bool(raw.get("is_paid"))
        if is_paid:
            paid_posts += 1
        else:
            organic_posts += 1
        likes = int(_num(raw.get("likes")) or 0)
        views = int(_num(raw.get("views")) or 0)
        intent_cnt = int(_num(raw.get("buyer_intent_comments")) or 0)
        text = str(raw.get("text") or raw.get("title") or "").strip()
        if _INTENT_RE.search(text):
            intent_text_hits += 1
        total_likes += likes
        total_views += views
        total_intent_comments += intent_cnt
        clean_posts.append({
            "post_id": pid,
            "creator_id": cid,
            "url": str(raw.get("url") or "").strip(),
            "is_paid": is_paid,
            "likes": likes,
            "views": views,
            "buyer_intent_comments": intent_cnt,
            "text": text[:280],
        })

    propagation_only = (total_intent_comments == 0 and intent_text_hits == 0 and len(clean_posts) > 0)
    return {
        "unique_posts": len(clean_posts),
        "unique_creators": len(creators),
        "organic_posts": organic_posts,
        "paid_posts": paid_posts,
        "total_likes": total_likes,
        "total_views": total_views,
        "buyer_intent_comments": total_intent_comments,
        "intent_text_hits": intent_text_hits,
        "propagation_only": propagation_only,
        "posts": clean_posts,
    }


def evaluate_new_release_reality(
    onsite: Dict[str, Any],
    hints: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """XP-31：新品数量占比 vs 新品销量占比双拆 + 亚马逊自营压制校验。"""
    nr = onsite.get("new_release_summary")
    comps = onsite.get("direct_competitors") or []

    # 从 direct_competitors 实时聚合（若未显式提供 new_release_summary）
    if not isinstance(nr, dict) or not nr:
        if not comps:
            return {
                "ok": False,
                "state": ev.PENDING_VERIFICATION,
                "fake_blue_ocean_intercepted": False,
                "missing_fields": ["new_release_dual_share"],
                "denominator_name": "Top 竞品样本（缺失）",
                "reason": "缺少同周期竞品新品数量与销量占比数据，暂不判蓝海或伪蓝海",
            }
        age_rows = [c for c in comps if isinstance(c, dict) and _num(c.get("listed_age_days")) is not None]
        if not age_rows:
            return {
                "ok": False,
                "state": ev.PENDING_VERIFICATION,
                "fake_blue_ocean_intercepted": False,
                "missing_fields": ["listed_age_days"],
                "denominator_name": f"直接竞品样本（n={len(comps)}，缺上架天数）",
                "reason": "竞品样本缺少上架时间（listed_age_days），口径不齐，置为待验证",
            }
        total_n = len(age_rows)
        total_sales = sum(_num(c.get("monthly_orders")) or 0.0 for c in age_rows)
        new_180 = [c for c in age_rows if (_num(c.get("listed_age_days")) or 99999) <= 180]
        new_90 = [c for c in age_rows if (_num(c.get("listed_age_days")) or 99999) <= 90]
        sales_180 = sum(_num(c.get("monthly_orders")) or 0.0 for c in new_180)
        sales_90 = sum(_num(c.get("monthly_orders")) or 0.0 for c in new_90)
        amz_sales = sum((_num(c.get("monthly_orders")) or 0.0) for c in age_rows if c.get("is_amazon_retail"))
        amz_top_rev = max(
            ((_num(c.get("monthly_orders")) or 0.0) * (_num(c.get("price")) or 0.0)
             for c in age_rows if c.get("is_amazon_retail")),
            default=0.0,
        )
        nr = {
            "total_listings": total_n,
            "new_180d_count": len(new_180),
            "new_180d_listing_share": round(len(new_180) / total_n, 4) if total_n else None,
            "new_180d_total_monthly_sales": round(sales_180, 1),
            "new_180d_sales_share": round(sales_180 / total_sales, 4) if total_sales > 0 else None,
            "new_90d_count": len(new_90),
            "new_90d_listing_share": round(len(new_90) / total_n, 4) if total_n else None,
            "new_90d_sales_share": round(sales_90 / total_sales, 4) if total_sales > 0 else None,
            "new_180d_unique_brands": len({str(c.get("brand") or "").strip().lower() for c in new_180 if c.get("brand")}),
            "amazon_retail_share": round(amz_sales / total_sales, 4) if total_sales > 0 else 0.0,
            "amazon_retail_top_revenue_usd": round(amz_top_rev, 2),
            "denominator_name": f"US 直接竞品样本（n={total_n}）",
            "has_listed_age_days": True,
        }

    if nr.get("has_listed_age_days") is False:
        return {
            **nr,
            "ok": False,
            "state": ev.PENDING_VERIFICATION,
            "fake_blue_ocean_intercepted": False,
            "missing_fields": ["listed_age_days"],
            "reason": "样本缺少上架日期，无法核验同周期新品真实占比，置为待验证",
        }

    total_n = _num(nr.get("total_listings")) or 0.0
    n180 = _num(nr.get("new_180d_count"))
    l180 = _num(nr.get("new_180d_listing_share"))
    if l180 is None and n180 is not None and total_n > 0:
        l180 = round(n180 / total_n, 4)
    s180 = _num(nr.get("new_180d_sales_share"))
    n90 = _num(nr.get("new_90d_count"))
    l90 = _num(nr.get("new_90d_listing_share"))
    if l90 is None and n90 is not None and total_n > 0:
        l90 = round(n90 / total_n, 4)
    s90 = _num(nr.get("new_90d_sales_share"))
    amz_share = _num(nr.get("amazon_retail_share")) or 0.0
    amz_rev = _num(nr.get("amazon_retail_top_revenue_usd")) or 0.0
    sales_180_total = _num(nr.get("new_180d_total_monthly_sales"))

    h_l180 = float((hints.get("new_180d_listing_share_min") or {}).get("value") or 0.20)
    h_s180 = float((hints.get("new_180d_sales_share_min") or {}).get("value") or 0.10)
    h_amz = float((hints.get("amazon_retail_share_max") or {}).get("value") or 0.20)

    missing: List[str] = []
    if l180 is None:
        missing.append("new_180d_listing_share")
    if s180 is None:
        missing.append("new_180d_sales_share")
    if not str(nr.get("denominator_name") or "").strip():
        missing.append("new_release_denominator_name")

    # 伪蓝海拦截（XP-31）：新品数量多（>=参考线），但新品销量份额极低（<3% 或远低于参考线且单新品均销极低），或叠加自营垄断
    many_new_no_sales = (l180 is not None and l180 >= h_l180 and s180 is not None and s180 < 0.03)
    retail_压制 = (amz_share >= h_amz) or (amz_rev >= 10000.0 and (s180 is not None and s180 < h_s180))
    fake_blue = bool(many_new_no_sales or (many_new_no_sales and retail_压制) or (l180 is not None and l180 >= h_l180 and retail_压制 and s180 is not None and s180 < h_s180))

    summary = {
        "ok": True,
        "total_listings": int(total_n) if total_n else None,
        "new_180d_count": int(n180) if n180 is not None else None,
        "new_180d_listing_share": l180,
        "new_180d_total_monthly_sales": sales_180_total,
        "new_180d_sales_share": s180,
        "new_90d_count": int(n90) if n90 is not None else None,
        "new_90d_listing_share": l90,
        "new_90d_sales_share": s90,
        "new_180d_unique_brands": nr.get("new_180d_unique_brands"),
        "amazon_retail_share": amz_share,
        "amazon_retail_top_revenue_usd": amz_rev,
        "denominator_name": str(nr.get("denominator_name") or ""),
        "missing_fields": missing,
        "fake_blue_ocean_intercepted": fake_blue,
    }

    if fake_blue:
        bits = []
        if l180 is not None and s180 is not None:
            bits.append(f"近6个月新品数量占比 {l180:.1%}（{int(n180 or 0)}条），但销量份额仅 {s180:.2%}")
        if sales_180_total is not None:
            bits.append(f"新品合计月销仅 {sales_180_total:g}")
        if amz_share >= h_amz or amz_rev >= 10000:
            bits.append(f"亚马逊自营占比 {amz_share:.1%}（单条自营月销额 ${amz_rev:,.0f}）")
        summary["state"] = ev.WINDOW_FALSIFIED
        summary["reason"] = "拦截新品伪蓝海：" + "，".join(bits)
        summary["falsified_hypothesis"] = "假设新品数量占比高即存在蓝海新品切入窗口，实测新品无有效销量份额且存在自营/头部压制"
        return summary

    if missing:
        summary["state"] = ev.PENDING_VERIFICATION
        summary["reason"] = "新品双份额或分母口径不完整，暂置为待验证"
        return summary

    summary["state"] = ev.EVIDENCE_SUPPORTED
    summary["reason"] = (
        f"新品双份额正常：6个月新品数量占比 {l180:.1%}、销量占比 {s180:.1%}，自营占比 {amz_share:.1%}"
    )
    return summary


def evaluate_multiyear_curve(onsite: Dict[str, Any]) -> Dict[str, Any]:
    """XP-36：US 同地域同周多年曲线对齐校验。"""
    curve = onsite.get("curve") if isinstance(onsite.get("curve"), dict) else {}
    region = str(curve.get("region") or "US").upper()
    years = int(_num(curve.get("years_covered")) or 0)
    raw_rerun = curve.get("raw_curve_rerun")
    amz_dir = str(curve.get("amazon_direction") or "").strip().lower() or None
    gt_dir = str(curve.get("google_trend_direction") or "").strip().lower() or None
    peak_weeks = list(curve.get("peak_weeks") or [])
    promo_anomalies = list(curve.get("promo_anomalies") or [])

    missing: List[str] = []
    if region != "US":
        missing.append("us_region_curve_alignment")
    if years < 2:
        missing.append("multi_year_baseline_ge_2y")
    if raw_rerun is False:
        missing.append("raw_curve_rerun")
    if not amz_dir:
        missing.append("amazon_curve_direction")

    divergent = bool(amz_dir and gt_dir and amz_dir != gt_dir and {amz_dir, gt_dir} == {"up", "down"})
    out = {
        "region": region,
        "years_covered": years,
        "raw_curve_rerun": raw_rerun,
        "amazon_direction": amz_dir,
        "google_trend_direction": gt_dir,
        "divergent": divergent,
        "peak_weeks": peak_weeks,
        "promo_anomalies": promo_anomalies,
        "missing_fields": missing,
        "calendar_suggestion": "/calendar",
        "small_batch_hint": False,
    }

    if raw_rerun is False or years < 2 or divergent or not amz_dir:
        reasons = []
        if raw_rerun is False:
            reasons.append("原始多年曲线未重跑核验")
        if years < 2:
            reasons.append(f"当前仅覆盖 {years} 年基线（需 ≥2 年同周对照以区分季节性与趋势）")
        if divergent:
            reasons.append(f"亚马逊趋势（{amz_dir}）与 Google Trends（{gt_dir}）方向分歧")
        if not amz_dir:
            reasons.append("缺少亚马逊站内曲线方向")
        out["state"] = ev.PENDING_VERIFICATION
        out["small_batch_hint"] = True
        out["reason"] = "；".join(reasons) + "，建议先小样量验证并联动选品日历核对季节窗口"
        return out

    out["state"] = ev.EVIDENCE_SUPPORTED
    out["reason"] = f"{region} 站同周 {years} 年曲线已重跑对齐（站内方向：{amz_dir}" + (f"，Google Trends：{gt_dir}" if gt_dir else "") + "）"
    return out


def evaluate_price_history(onsite: Dict[str, Any]) -> Dict[str, Any]:
    """核验直接竞品标价历史与促销依赖度。"""
    comps = [c for c in (onsite.get("direct_competitors") or []) if isinstance(c, dict)]
    if not comps:
        return {"ok": False, "stable_ratio": None, "avg_coupon_pct": None, "distorted": False, "note": "缺直接竞品价格样本"}
    stables = [c.get("price_history_stable") for c in comps if c.get("price_history_stable") is not None]
    coupons = [_num(c.get("coupon_pct")) for c in comps if _num(c.get("coupon_pct")) is not None]
    stable_ratio = round(sum(1 for x in stables if x) / len(stables), 3) if stables else None
    avg_coupon = round(sum(coupons) / len(coupons), 1) if coupons else None
    distorted = (stable_ratio is not None and stable_ratio < 0.5) or (avg_coupon is not None and avg_coupon >= 25.0)
    return {
        "ok": True,
        "sample_count": len(comps),
        "stable_ratio": stable_ratio,
        "avg_coupon_pct": avg_coupon,
        "distorted": distorted,
        "note": "存在高频大额 Coupon 或价格剧烈下探，需防低价内卷" if distorted else "竞品标价总体稳定",
    }


def evaluate_hotspot(
    inp: Dict[str, Any],
    *,
    hints_override: Optional[Dict[str, Any]] = None,
    observe_only: bool = True,
) -> Dict[str, Any]:
    """P0-2 站外热点证伪主入口（纯函数，可直接用于实时服务与离线回放）。"""
    inp = inp or {}
    site = str(inp.get("site") or "US").upper()
    category = str(inp.get("category") or "general")
    hints_map = ev.merge_hints(hints_override or inp.get("hints_override"), site=site, category=category)
    offsite = inp.get("offsite") if isinstance(inp.get("offsite"), dict) else {}
    onsite = inp.get("onsite") if isinstance(inp.get("onsite"), dict) else {}
    manual = inp.get("manual_evidence") if isinstance(inp.get("manual_evidence"), dict) else {}

    # 合并人工补录到站外/站内字段（零额度重算）
    posts = list(offsite.get("posts") or [])
    if manual.get("source_urls") or manual.get("creator_dedup_key") or manual.get("buyer_intent_comments") is not None:
        for i, u in enumerate(manual.get("source_urls") or ["manual://evidence"]):
            posts.append({
                "post_id": f"manual_{i}_{u}",
                "creator_id": manual.get("creator_dedup_key") or f"manual_creator_{i}",
                "url": str(u),
                "is_paid": bool(manual.get("is_paid")),
                "likes": int(_num(manual.get("likes")) or 0),
                "views": int(_num(manual.get("views")) or 0),
                "buyer_intent_comments": int(_num(manual.get("buyer_intent_comments")) or 0),
                "text": str(manual.get("note") or ""),
            })

    dedup = dedup_offsite_posts(posts)
    raw_tags = {**(offsite.get("tags") or {}), **(manual.get("tags") or {})}
    tags = {k: str(raw_tags.get(k) or "").strip() for k in TAG_KEYS}
    missing_tags = [k for k in TAG_KEYS if not tags[k]]

    # 传播热度 vs 买家意图分离
    sig_kind = classify_signal_kind(
        " ".join(p["text"] for p in dedup["posts"]) + " " + tags.get("purchase_intent", ""),
        buyer_intent_comments=dedup["buyer_intent_comments"],
        platform=str(inp.get("platform") or ""),
    )

    # 缺失分母保留告警（若仅给出站外占比但缺抽样分母口径）
    denominator_warnings: List[str] = []
    if offsite.get("gap_denominator_missing") or (
        offsite.get("gap_mention_pct") is not None and not str(offsite.get("gap_denominator_name") or "").strip()
    ):
        denominator_warnings.append(
            f"站外痛点/空白占比（{offsite.get('gap_mention_pct')}%）缺少原始分母口径，已保留告警提示待复核"
        )

    # 众筹手动留证检查
    platform = str(inp.get("platform") or "").lower()
    crowdfunding_missing: List[str] = []
    if platform in ("crowdfunding", "kickstarter", "indiegogo"):
        cf_raised = manual.get("crowdfunding_raised_usd") or offsite.get("crowdfunding_raised_usd")
        cf_status = manual.get("crowdfunding_fulfillment_status") or offsite.get("crowdfunding_fulfillment_status")
        if cf_raised is None:
            crowdfunding_missing.append("crowdfunding_raised_usd")
        if not cf_status:
            crowdfunding_missing.append("crowdfunding_fulfillment_status")

    # 站内双链校验
    broad_vol = _num(onsite.get("broad_volume_weekly")) or _num(onsite.get("broad_volume_monthly"))
    exact_vol = _num(onsite.get("exact_volume_weekly")) or _num(onsite.get("exact_volume_monthly"))
    exact_weekly = _num(onsite.get("exact_volume_weekly"))
    exact_trend = _num(onsite.get("exact_trend_pct"))
    top3 = _num(onsite.get("top3_click_share"))
    period = "weekly" if onsite.get("exact_volume_weekly") is not None else "monthly"

    dual_demand = ev.check_broad_vs_exact_demand(
        broad_term=inp.get("keyword_broad"),
        broad_volume=broad_vol,
        broad_trend_pct=onsite.get("broad_trend_pct"),
        exact_term=inp.get("keyword_exact") or inp.get("keyword_market"),
        exact_volume=exact_vol,
        exact_trend_pct=exact_trend,
        period=period,
        min_ratio_hint=float((hints_map.get("exact_to_broad_min_ratio") or {}).get("value") or 0.10),
    )

    new_release_check = evaluate_new_release_reality(onsite, hints_map)
    curve_check = evaluate_multiyear_curve(onsite)
    price_check = evaluate_price_history(onsite)

    profit_verified = manual.get("profit_verified")
    if profit_verified is None:
        profit_verified = onsite.get("profit_verified")

    missing_fields: List[str] = []
    missing_fields.extend(crowdfunding_missing)
    missing_fields.extend(dual_demand.get("missing_fields") or [])
    missing_fields.extend(new_release_check.get("missing_fields") or [])
    missing_fields.extend(curve_check.get("missing_fields") or [])
    if profit_verified is False:
        missing_fields.append("profit_verification")
    if site != "US":
        missing_fields.append("us_site_only_batch1")

    next_actions: List[str] = []
    if curve_check.get("small_batch_hint"):
        next_actions.append("建议小样量验证，并点击联动 /calendar 核对 US 站季节备货窗口")
    if denominator_warnings:
        next_actions.append("复核站外讨论比例的原始抽样分母，防止口径偏差")
    if missing_tags:
        next_actions.append("补齐 6 维可复用标签缺失项：" + "、".join(TAG_LABELS[k] for k in missing_tags))

    # ---------------- 统一状态裁决 ----------------
    exact_kw_label = str(inp.get("keyword_exact") or inp.get("keyword_market") or "目标形态词")
    synonyms = [str(x).strip() for x in (inp.get("synonyms") or []) if str(x).strip()]

    # 1) 明确反证 1：新品伪蓝海（XP-31）
    if new_release_check.get("fake_blue_ocean_intercepted"):
        state_rec = ev.build_state_record(
            ev.WINDOW_FALSIFIED,
            reason=new_release_check["reason"],
            missing_fields=missing_fields,
            falsified_hypothesis=new_release_check.get("falsified_hypothesis")
            or f"假设「{exact_kw_label}」存在新品蓝海切入窗口，但新品销量份额极低且存在自营压制",
            next_actions=next_actions + ["切勿仅凭新品上架数入场；若要跟进需更换细分形态或避开自营正面价带"],
        )
    # 2) 明确反证 2：精确词在目标站体量极低且显著下滑
    elif (exact_weekly is not None and exact_weekly < 300) and (exact_trend is not None and exact_trend <= -15.0):
        syn_tip = f"（备选同义词：{' / '.join(synonyms[:3])}）" if synonyms else ""
        state_rec = ev.build_state_record(
            ev.WINDOW_FALSIFIED,
            reason=f"目标站 US 精确词「{exact_kw_label}」周搜仅 {int(exact_weekly)} 且同比 {exact_trend:+.1f}%，站外热度未转化为亚马逊有效搜索",
            missing_fields=missing_fields,
            falsified_hypothesis=f"假设站外对「{exact_kw_label}」的讨论已在 US 亚马逊形成可承接的上升搜索需求",
            next_actions=next_actions + [
                f"排查英文同义词与词汇迁移{syn_tip}，并核查需求是否落在独立站/专卖店等替代渠道",
            ],
        )
    # 3) 明确反证 3：Top3 点击集中度锁死（>= 60%）
    elif top3 is not None and top3 >= 0.60:
        state_rec = ev.build_state_record(
            ev.WINDOW_FALSIFIED,
            reason=f"US 站 Top3 点击集中度达 {top3:.1%}（≥60%），头部格局锁死",
            missing_fields=missing_fields,
            falsified_hypothesis=f"假设「{exact_kw_label}」在 US 亚马逊仍有分散竞争切入窗口",
            next_actions=next_actions + ["尝试下探更细分的长尾同义词，或放弃当前红海形态"],
        )
    # 4) 仅素材传播（无买家购买意图信号）→ 严格留作 lead
    elif sig_kind.get("propagation_only") and dedup["propagation_only"]:
        state_rec = ev.build_state_record(
            ev.LEAD,
            reason="当前仅观测到点赞/播放等素材传播热度，缺乏明确买家购买意图证据，按铁律仅保留为线索",
            missing_fields=missing_fields + ["buyer_intent_evidence"],
            next_actions=next_actions + ["补录评论区真实购买意图或站内精确词趋势后再推进验证"],
        )
    # 5) 证据冲突：宽词与精确词背离或价格历史严重失真
    elif dual_demand.get("state") == ev.EVIDENCE_CONFLICT:
        state_rec = ev.build_state_record(
            ev.EVIDENCE_CONFLICT,
            reason=dual_demand["reason"],
            missing_fields=missing_fields,
            falsified_hypothesis=dual_demand.get("falsified_hypothesis"),
            next_actions=next_actions + (dual_demand.get("next_actions") or []),
        )
    # 6) 缺证据 / 仅 1 年基线 / 原始曲线未重跑 / 利润未核 / 非 US 站 → pending_verification（绝不判 0 分）
    elif (
        site != "US"
        or dual_demand.get("state") == ev.PENDING_VERIFICATION
        or curve_check.get("state") == ev.PENDING_VERIFICATION
        or new_release_check.get("state") == ev.PENDING_VERIFICATION
        or profit_verified is False
        or bool(crowdfunding_missing)
    ):
        reasons = []
        if site != "US":
            reasons.append(f"当前批次聚焦 US 站，{site} 站口径待核")
        if dual_demand.get("state") == ev.PENDING_VERIFICATION:
            reasons.append(dual_demand.get("reason") or "缺同形态精确词双取证")
        if curve_check.get("state") == ev.PENDING_VERIFICATION:
            reasons.append(curve_check.get("reason") or "多年曲线未对齐")
        if new_release_check.get("state") == ev.PENDING_VERIFICATION:
            reasons.append(new_release_check.get("reason") or "新品双份额缺口")
        if profit_verified is False:
            reasons.append("利润与落地成本尚未实测核验")
        if crowdfunding_missing:
            reasons.append("众筹项目缺少筹款金额/履约状态人工留证")
        state_rec = ev.build_state_record(
            ev.PENDING_VERIFICATION,
            reason="；".join(dict.fromkeys(reasons)),
            missing_fields=missing_fields,
            next_actions=next_actions + ["补齐缺失证据或人工留证后零额度重算"],
        )
    # 7) 全部通过 → evidence_supported（仅代表值得进入下一道门，绝不等于直接执行通过）
    else:
        summary_bits = [f"站外 {dedup['unique_creators']} 位去重创作者/{dedup['unique_posts']} 条含购买意图信号"]
        if exact_vol is not None:
            summary_bits.append(f"US 精确词「{exact_kw_label}」搜索量 {exact_vol:g}" + (f"（同比 {exact_trend:+.1f}%）" if exact_trend is not None else ""))
        if top3 is not None:
            summary_bits.append(f"Top3 集中度 {top3:.1%}")
        if denominator_warnings:
            summary_bits.append("已标记缺失分母告警待复核")
        state_rec = ev.build_state_record(
            ev.EVIDENCE_SUPPORTED,
            reason="；".join(summary_bits) + "（仅代表值得进入加工台下一道门，不代表直接执行通过）",
            missing_fields=missing_fields,
            next_actions=next_actions + ["送入加工台按六道门核验合规、真实 FBA 与利润账"],
        )

    shadow_obs = ev.build_shadow_observation(
        rule_id="OBS-P0-2-HOTSPOT",
        module="hotspot_verify",
        title=f"站外热点证伪观察（{inp.get('title_zh') or exact_kw_label}）",
        state=state_rec["state"],
        summary=state_rec["reason"],
        observe_only=bool(observe_only),
        metrics={
            "exact_volume": exact_vol,
            "exact_trend_pct": exact_trend,
            "top3_click_share": top3,
            "new_180d_listing_share": new_release_check.get("new_180d_listing_share"),
            "new_180d_sales_share": new_release_check.get("new_180d_sales_share"),
            "amazon_retail_share": new_release_check.get("amazon_retail_share"),
            "curve_years": curve_check.get("years_covered"),
        },
        missing_fields=state_rec["missing_fields"],
        falsified_hypothesis=state_rec["falsified_hypothesis"],
        hints=list(hints_map.values()),
    )

    return {
        **state_rec,
        "site": site,
        "signal_id": inp.get("signal_id"),
        "platform": inp.get("platform") or "offsite",
        "title_zh": inp.get("title_zh") or exact_kw_label,
        "keyword_broad": inp.get("keyword_broad") or "",
        "keyword_exact": exact_kw_label,
        "synonyms": synonyms,
        "signal_kind": sig_kind,
        "tags": tags,
        "tag_labels": TAG_LABELS,
        "offsite_chain": {
            **dedup,
            "gap_mention_pct": offsite.get("gap_mention_pct"),
            "gap_denominator_name": offsite.get("gap_denominator_name") or "",
            "manual_evidence": manual,
        },
        "onsite_chain": {
            "dual_demand": dual_demand,
            "top3_click_share": top3,
            "price_check": price_check,
            "new_release_check": new_release_check,
            "curve_check": curve_check,
            "profit_verified": profit_verified,
            "longtails": onsite.get("longtails") or [],
        },
        "dual_demand": dual_demand,
        "new_release_check": new_release_check,
        "curve_check": curve_check,
        "price_check": price_check,
        "denominator_warnings": denominator_warnings,
        "hints": list(hints_map.values()),
        "calendar_link": "/calendar",
        "shadow_observation": shadow_obs,
        "observe_only": bool(observe_only),
    }
