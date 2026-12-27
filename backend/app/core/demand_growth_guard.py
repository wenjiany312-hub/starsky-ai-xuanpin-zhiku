# -*- coding: utf-8 -*-
"""真需求评论分层、伪需求排雷与市场成长状态诊断内核（纯计算、零网络、确定性）。

覆盖方法论：
- XP-01：核心购买任务提取
- XP-14 / XP-32 / XP-04：1–5 星评论自动分桶、三数并列双分母痛点聚合（自动拦截低全样本伪高频）、4–5 星必保价值
- XP-37：宽词 vs 具体形态词与头部商品形态一致性自动初筛
- XP-31：新品数量占比 vs 销量占比双份额 + 亚马逊自营/巨头压制伪蓝海识别
- XP-05：父子体变体销量归因提示
- XP-06：低评新品单次促销脉冲假增长嫌疑提示
- XP-28：宏观类目 / 细分词簇 / 单款可达位次销量三层分离
- XP-43 / XP-44：导入表有效商品行数校验与 Excel 公式错误串检测
"""
from __future__ import annotations

import re
import statistics
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.core import micro_innovation as mi_mod

GROWTH_STATES: Dict[str, str] = {
    "sustained_growth": "持续真成长",
    "seasonal_window": "季节周期起量",
    "promo_spike_suspect": "单次促销异动假增长嫌疑",
    "monopoly_fake_blue_ocean": "巨头/自营压制伪蓝海",
    "demand_falsified": "当前窗口伪需求证伪",
    "pending_verification": "待补证",
}

PSEUDO_STATUS_LABELS: Dict[str, str] = {
    "passed": "通过（未见伪需求反证）",
    "warning": "预警（需重点核实）",
    "falsified": "已证伪（切勿盲目入场）",
    "pending": "待补证",
}

FORMULA_ERROR_TOKENS = ("#REF!", "#DIV/0!", "#VALUE!", "#N/A", "#NAME?", "#NUM!", "#NULL!")

# 1–3 星痛点规则词库：(id, 中文痛点名, 价值层级, 正则)
_PAIN_TAXONOMY: List[Tuple[str, str, str, re.Pattern]] = [
    ("leak", "漏水/渗漏/密封失效", "functional", re.compile(r"\b(leak\w*|spill\w*|drip\w*|seal\w* fail|not waterproof)\b|漏水|渗漏|密封差|漏液", re.I)),
    ("break", "易断裂/材质单薄/不耐用", "functional", re.compile(r"\b(broke|broken|break\w*|crack\w*|snap\w*|flimsy|cheap(?:ly)? made|fell apart|falls apart|rip\w*|tear\w*|bent|bend\w*|shatter\w*|durable|durability)\b|易断|易碎|裂开|单薄|廉价|不耐用|变形|坏了", re.I)),
    ("size_fit", "尺寸不符/适配偏差/过小过大", "functional", re.compile(r"\b(too small|too big|too tight|too loose|doesn'?t fit|does not fit|didn'?t fit|won'?t fit|wrong size|smaller than|not fit|sizing|fit issue|too short|too narrow)\b|尺寸不符|不适配|偏小|偏大|装不下|卡不住|太短|太窄", re.I)),
    ("install", "安装困难/易脱落/不稳固", "experience", re.compile(r"\b(hard to install|difficult to assemble|fell off|falls off|won'?t stay|doesn'?t stick|not stick|adhesive|suction|wobbl\w*|slip\w*|slide\w*|unstable|loose)\b|难安装|容易掉|粘不牢|吸不住|打滑|晃动|不稳", re.I)),
    ("odor_mat", "异味刺鼻/材质发霉生锈", "safety", re.compile(r"\b(smell\w*|odor|stink\w*|chemical smell|rust\w*|mold\w*|mildew|stain\w*|toxic|peel\w*)\b|异味|刺鼻|生锈|发霉|褪色|掉漆", re.I)),
    ("noise", "噪音过大/震动扰人", "experience", re.compile(r"\b(loud|noisy|noise|buzz\w*|rattl\w*|squeak\w*|vibrat\w*)\b|噪音|太吵|异响|震动", re.I)),
    ("power", "续航差/充电故障/不工作", "functional", re.compile(r"\b(battery|won'?t charge|not charging|stopped working|doesn'?t work|dead on arrival|malfunction|overheat\w*|power)\b|续航差|充不了电|不工作|发烫|失灵", re.I)),
    ("clean", "难清洗/藏污纳垢/易堵塞", "experience", re.compile(r"\b(hard to clean|difficult to clean|clog\w*|jam\w*|stuck|traps? dirt|dishwash)\b|难清洗|藏污|堵塞|卡住", re.I)),
    ("missing_pkg", "包装破损/缺件错发/说明书不清", "experience", re.compile(r"\b(missing part|missing piece|damaged box|crushed|no instructions|poor instructions|wrong item|incomplete)\b|缺件|少件|包装破损|无说明书|发错", re.I)),
    ("safety", "边缘割手/安全隐患/宠物误食风险", "safety", re.compile(r"\b(sharp edge|cut my|unsafe|dangerous|choking|hurt|injur\w*|pinch\w*|burn\w*)\b|割手|锋利|安全隐患|夹手|烫伤", re.I)),
    ("perf", "核心功能效果不达预期", "functional", re.compile(r"\b(useless|waste of money|doesn'?t hold|weak|poor performance|not effective|disappoint\w*|barely works)\b|没效果|不好用|智商税|承重差|不实用", re.I)),
]

# 4–5 星必保价值词库
_VALUE_TAXONOMY: List[Tuple[str, str, re.Pattern]] = [
    ("easy_use", "安装/使用顺手省心", re.compile(r"\b(easy to (?:use|install|assemble|clean|set up)|effortless|convenient|simple)\b|好安装|好用|方便|省心", re.I)),
    ("sturdy", "结构稳固与材质质感好", re.compile(r"\b(sturdy|solid|well made|heavy duty|high quality|durable|thick|premium)\b|结实|稳固|质感好|厚实|耐用", re.I)),
    ("exact_fit", "尺寸贴合与适配精准", re.compile(r"\b(fits? perfectly|perfect fit|exact fit|great size|just right|snug fit)\b|严丝合缝|尺寸刚好|完美适配", re.I)),
    ("space_save", "省空间与整洁收纳效果显著", re.compile(r"\b(space saver|saves? space|organized|neat|tidy|holds? a lot|capacity)\b|省空间|整洁|容量大|收纳", re.I)),
    ("effective", "核心功能解决痛点明显", re.compile(r"\b(works? great|works? well|game changer|life ?saver|no more|solved|effective|quiet)\b|效果好|解决|安静|真香", re.I)),
    ("value", "性价比高/送礼体面", re.compile(r"\b(worth every|great value|good price|gift|looks? great|aesthetic|cute|elegant)\b|性价比|好看|送礼|颜值", re.I)),
]

_STOP_FORM_TOKENS = {
    "for", "with", "and", "the", "new", "best", "set", "pack", "pcs", "pc", "inch", "in",
    "amazon", "us", "home", "kitchen", "amazon", "2024", "2025", "2026", "2027",
}


def _f(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _int(v: Any) -> Optional[int]:
    x = _f(v)
    return int(round(x)) if x is not None else None


def _norm_tokens(text: str) -> List[str]:
    toks = re.findall(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]{2,}", str(text or "").lower())
    return [t for t in toks if len(t) >= 2 and t not in _STOP_FORM_TOKENS]


# ---------------- XP-43 / XP-44：导表公式错误与有效行数校验 ----------------

def scan_formula_errors(rows: Iterable[Iterable[Any]], *, max_samples: int = 10) -> Dict[str, Any]:
    """XP-44：检测 Excel/CSV 导表单元格中的公式错误串（#REF!/#DIV/0!/#VALUE!/#N/A 等）。"""
    count = 0
    samples: List[str] = []
    for r_idx, row in enumerate(rows, 1):
        vals = row.values() if isinstance(row, dict) else row
        for c_idx, cell in enumerate(vals, 1):
            if cell is None:
                continue
            s = str(cell).strip().upper()
            if not s:
                continue
            hit = next((tok for tok in FORMULA_ERROR_TOKENS if tok in s), None)
            if hit:
                count += 1
                if len(samples) < max_samples:
                    samples.append(f"第 {r_idx} 行第 {c_idx} 列含 {hit}")
    warnings: List[str] = []
    if count > 0:
        warnings.append(
            f"XP-44 导表公式错误预警：检测到 {count} 处公式错误（{'; '.join(samples[:4])}），"
            "请先在原始 Excel 修复公式或按数值粘贴后重新导入，避免拉偏统计口径"
        )
    return {"formula_error_count": count, "samples": samples, "warnings": warnings}


def validate_product_row_count(valid_rows: int, total_rows: int, *, min_recommended: int = 10) -> Dict[str, Any]:
    """XP-43：校验导入表有效商品行数，避免空表或极小样本充当大盘结论。"""
    warnings: List[str] = []
    if valid_rows <= 0:
        warnings.append("XP-43 校验未通过：未识别到有效商品行，不能用于市场统计")
    elif valid_rows < min_recommended:
        warnings.append(
            f"XP-43 样本量偏薄：仅识别 {valid_rows} 条有效商品行（原表 {total_rows} 行，建议 ≥{min_recommended} 条），"
            "价格带与头部集中度仅供参考"
        )
    return {
        "valid_product_rows": int(valid_rows),
        "total_rows": int(total_rows),
        "sufficient": valid_rows >= min_recommended,
        "warnings": warnings,
    }


# ---------------- XP-14 / XP-32 / XP-04 / XP-01：1–5 星评论双分母真需求分层 ----------------

def analyze_reviews_to_demand_insight(
    reviews: List[Dict[str, Any]],
    *,
    product_title: str = "",
    keyword: str = "",
    site: str = "US",
) -> Dict[str, Any]:
    """把真实 1–5 星亚马逊评论分层解析为双分母痛点、5 星必保项与购买任务摘要。"""
    clean_rows: List[Dict[str, Any]] = []
    for idx, r in enumerate(reviews or [], 1):
        if not isinstance(r, dict):
            continue
        text = str(r.get("text") or r.get("content") or r.get("body") or r.get("title") or "").strip()
        if not text:
            continue
        rating = _int(r.get("rating") or r.get("star") or r.get("stars") or r.get("star_rating"))
        if rating is None or rating < 1 or rating > 5:
            continue
        rid = str(r.get("review_id") or r.get("id") or f"REV-{idx:03d}").strip()
        clean_rows.append({
            "review_id": rid,
            "asin": str(r.get("asin") or r.get("anchor_asin") or "").strip(),
            "variant": str(r.get("variant") or r.get("variant_attribute") or "").strip(),
            "rating": rating,
            "text": text[:400],
            "date": str(r.get("date") or "")[:20],
        })

    if not clean_rows:
        return {
            "ok": False,
            "site": site,
            "review_sample_count": 0,
            "neg_count": 0,
            "pos_count": 0,
            "has_all_stars": False,
            "star_buckets": {str(s): {"star": s, "count": 0, "role_label": mi_mod.STAR_BUCKET_ROLES[s]["label"], "samples": []} for s in (1, 2, 3, 4, 5)},
            "top_pains": [],
            "pseudo_high_freq_pains": [],
            "three_star_improvements": [],
            "must_keep_values": [],
            "core_buying_job": f"围绕「{product_title or keyword or '目标品'}」的核心购买任务待补评论样本核实",
            "pain_summary_line": "暂缺亚马逊竞品评论样本（待接入评论数据源或补录 1–5 星评论）",
            "review_rows_for_prd": [],
            "pain_points_for_prd": [],
            "dual_denom_eval": None,
        }

    # 按星级分桶
    by_star: Dict[int, List[Dict[str, Any]]] = {s: [] for s in (1, 2, 3, 4, 5)}
    for row in clean_rows:
        by_star[row["rating"]].append(row)

    neg_1_2 = by_star[1] + by_star[2]
    neg_3 = by_star[3]
    neg_all = neg_1_2 + neg_3
    pos_all = by_star[4] + by_star[5]
    total_n = len(clean_rows)
    neg_n = len(neg_all)
    has_all_stars = (len(neg_all) > 0 and len(pos_all) > 0)

    # 1–3 星痛点聚类
    raw_pain_points: List[Dict[str, Any]] = []
    three_star_notes: List[Dict[str, Any]] = []
    for p_idx, (code, label, vtier, rx) in enumerate(_PAIN_TAXONOMY, 1):
        hits = [r for r in neg_all if rx.search(r["text"])]
        if not hits:
            continue
        hits_1_2 = [r for r in hits if r["rating"] <= 2]
        hits_3 = [r for r in hits if r["rating"] == 3]
        variants = sorted({r["variant"] for r in hits if r["variant"]})
        asins = sorted({r["asin"] for r in hits if r["asin"]})
        raw_pain_points.append({
            "pain_id": f"P{p_idx:02d}",
            "code": code,
            "title": label,
            "issue_count": len(hits),
            "neg_1_2_count": len(hits_1_2),
            "neg_3_count": len(hits_3),
            "neg_denominator": neg_n,
            "neg_denominator_scope": "1-3星",
            "all_valid_denominator": total_n,
            "evidence_review_ids": [r["review_id"] for r in hits[:12]],
            "affected_asins": asins,
            "value_tier": vtier,
            "variant_tags": variants,
            "cross_variant_merged": len(variants) > 1,
            "variant_attribution_labeled": True if variants else False,
            "sample_quotes": [r["text"][:160] for r in hits[:3]],
            "severity_bucket": "1-2星核心失效" if len(hits_1_2) >= len(hits_3) else "3星体验改进",
        })
        if hits_3:
            three_star_notes.append({
                "title": label,
                "count": len(hits_3),
                "quote": hits_3[0]["text"][:160],
            })

    # 如果 1–3 星有评论但词典都没命中，保留一条通用未归类差评线索（仍受双分母校验）
    if neg_all and not raw_pain_points:
        raw_pain_points.append({
            "pain_id": "P99",
            "code": "other_neg",
            "title": "其他未归类差评抱怨（需人工精读原评）",
            "issue_count": len(neg_all),
            "neg_1_2_count": len(neg_1_2),
            "neg_3_count": len(neg_3),
            "neg_denominator": neg_n,
            "neg_denominator_scope": "1-3星",
            "all_valid_denominator": total_n,
            "evidence_review_ids": [r["review_id"] for r in neg_all[:8]],
            "affected_asins": sorted({r["asin"] for r in neg_all if r["asin"]}),
            "value_tier": "experience",
            "sample_quotes": [r["text"][:160] for r in neg_all[:2]],
            "severity_bucket": "1-3星综合",
        })

    # 4–5 星必保核心价值提取（XP-14 / XP-32）
    must_keep: List[str] = []
    for _code, vlabel, vrx in _VALUE_TAXONOMY:
        vhits = [r for r in pos_all if vrx.search(r["text"])]
        if vhits:
            pct = round(100.0 * len(vhits) / max(len(pos_all), 1), 1)
            must_keep.append(f"{vlabel}（4–5星提及 {len(vhits)}/{len(pos_all)}，{pct}%）")
    if not must_keep and pos_all:
        for r in pos_all[:2]:
            must_keep.append(f"5星原话保留：{r['text'][:70]}")

    # 交给 micro_innovation 双分母审核（自动拦截低全样本伪高频！）
    dual_eval = mi_mod.evaluate_review_dual_denom({
        "site": site,
        "ontology": {
            "product_identity": product_title or keyword or "目标品",
            "core_task": f"满足「{keyword or product_title}」买家的核心使用任务",
            "target_user": "美国站亚马逊真实买家",
            "usage_scene": "日常主力使用场景",
            "structure_slots": ["主体结构", "适配/尺寸接口", "包装与配件"],
            "failure_boundaries": [p["title"] for p in raw_pain_points[:3]] or ["核心结构失效"],
            "must_keep_values": must_keep[:4],
        },
        "reviews": clean_rows,
        "all_valid_denominator": total_n,
        "neg_denominator": neg_n if neg_n > 0 else None,
        "neg_denominator_scope": "1-3星",
        "pain_points": raw_pain_points,
    })

    eval_by_id = {p["pain_id"]: p for p in dual_eval.get("pain_points") or []}
    top_pains: List[Dict[str, Any]] = []
    pseudo_pains: List[Dict[str, Any]] = []
    for raw_p in sorted(raw_pain_points, key=lambda x: (-x["issue_count"], x["pain_id"])):
        ev_p = eval_by_id.get(raw_p["pain_id"]) or {}
        merged = {
            **raw_p,
            "neg_share": ev_p.get("neg_share"),
            "all_share": ev_p.get("all_share"),
            "triple_display": ev_p.get("triple_display") or f"{raw_p['issue_count']}条 / 差评{neg_n} / 全样本{total_n}",
            "signal_level": ev_p.get("signal_level") or "weak",
            "state": ev_p.get("state") or "pending_verification",
            "state_label": ev_p.get("state_label") or "待验证",
            "pseudo_high_freq_intercepted": bool(ev_p.get("pseudo_high_freq_intercepted")),
            "blocked_reasons": ev_p.get("blocked_reasons") or [],
        }
        if merged["pseudo_high_freq_intercepted"]:
            pseudo_pains.append(merged)
        else:
            top_pains.append(merged)

    # 构建简明痛点总结行（供台账总表与一屏摘要使用）
    if top_pains:
        parts = []
        for p in top_pains[:2]:
            ns = f"{p['neg_share']*100:.0f}%" if p.get("neg_share") is not None else "—"
            as_ = f"{p['all_share']*100:.1f}%" if p.get("all_share") is not None else "—"
            parts.append(f"{p['title']}(差评{ns}/全样本{as_})")
        pain_line = "；".join(parts)
        if pseudo_pains:
            pain_line += f"（已拦截 {len(pseudo_pains)} 项低全样本伪高频）"
    elif pseudo_pains:
        pain_line = f"已拦截 {len(pseudo_pains)} 项偶发伪高频差评，暂未见全样本高频共性痛点"
    else:
        pain_line = f"已抽检 {total_n} 条评论（1–3星 {neg_n} 条），暂无显著结构化痛点"

    job_parts = [f"围绕「{product_title or keyword or '本品'}」"]
    if top_pains:
        job_parts.append(f"重点解决「{top_pains[0]['title']}」")
    if must_keep:
        job_parts.append(f"并守住「{must_keep[0].split('（')[0]}」")
    core_buying_job = "，".join(job_parts)

    return {
        "ok": True,
        "site": site,
        "review_sample_count": total_n,
        "neg_count": neg_n,
        "pos_count": len(pos_all),
        "has_all_stars": has_all_stars,
        "star_buckets": dual_eval.get("star_buckets") or {},
        "top_pains": top_pains[:6],
        "pseudo_high_freq_pains": pseudo_pains[:6],
        "three_star_improvements": sorted(three_star_notes, key=lambda x: -x["count"])[:4],
        "must_keep_values": must_keep[:5],
        "core_buying_job": core_buying_job,
        "pain_summary_line": pain_line,
        "review_rows_for_prd": clean_rows[:60],
        "pain_points_for_prd": raw_pain_points[:8],
        "dual_denom_eval": {
            "state": dual_eval.get("state"),
            "state_label": dual_eval.get("state_label"),
            "supported_pain_count": dual_eval.get("supported_pain_count"),
            "intercepted_pain_count": dual_eval.get("intercepted_pain_count"),
            "pseudo_high_freq_count": dual_eval.get("pseudo_high_freq_count"),
        },
    }


# ---------------- XP-37 / XP-31 / XP-05 / XP-06 / XP-28：伪需求与市场成长综合诊断 ----------------

def diagnose_demand_and_growth(
    facts: Dict[str, Any],
    *,
    params: Optional[Dict[str, Any]] = None,
    prd_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """综合诊断伪需求与市场成长状态，供主流程护栏、报告摘要与选品台账直接消费。"""
    f = facts if isinstance(facts, dict) else {}
    p = params if isinstance(params, dict) else {}
    xp_triggers: List[str] = []
    reasons: List[str] = []

    # 1) XP-37：宽词 vs 具体形态 + 上游证伪状态 + 头部商品形态对齐初筛
    demand_falsified = False
    falsified_reasons: List[str] = []

    xp37_rev = p.get("xp37_review") if isinstance(p.get("xp37_review"), dict) else f.get("xp37_review")
    if isinstance(xp37_rev, dict):
        xp_triggers.append("XP-37")
        st37 = str(xp37_rev.get("state") or "").strip()
        if st37 in ("本窗证伪", "window_falsified", "falsified"):
            demand_falsified = True
            falsified_reasons.append(str(xp37_rev.get("reason") or "XP-37 精确词与同义词均降且主要点击全指向替代形态"))

    hotspot = p.get("hotspot_verification") if isinstance(p.get("hotspot_verification"), dict) else f.get("hotspot_verification")
    if isinstance(hotspot, dict):
        xp_triggers.append("XP-03")
        if str(hotspot.get("state") or "") == "window_falsified":
            demand_falsified = True
            falsified_reasons.append(str(hotspot.get("reason") or hotspot.get("falsified_hypothesis") or "上游站外热点已在当前窗口证伪"))

    for obs in (p.get("shadow_observations") or []):
        if isinstance(obs, dict) and str(obs.get("state") or "") == "window_falsified":
            if str(obs.get("module") or "") in ("hotspot_verify", "dual_demand", "xp37"):
                demand_falsified = True
                falsified_reasons.append(str(obs.get("summary") or obs.get("falsified_hypothesis") or "关联证据已在当前窗口证伪"))

    dual = f.get("dual_demand_check") if isinstance(f.get("dual_demand_check"), dict) else None
    form_mismatch_warn = False
    if isinstance(dual, dict):
        xp_triggers.append("XP-37")
        if dual.get("state") == "window_falsified":
            demand_falsified = True
            falsified_reasons.append(str(dual.get("reason") or "宽词与同形态精确词双取证被证伪"))
        elif dual.get("state") == "evidence_conflict":
            form_mismatch_warn = True
            reasons.append(str(dual.get("reason") or "宽词上涨但同形态精确词走弱，警惕用宽词假象冒充具体形态需求"))

    # 自动核对核心词与 Top 竞品标题的形态词重合度（不需手填即可初筛）
    kw = str(f.get("keyword") or p.get("keyword") or "").strip()
    comps = [c for c in (f.get("top_competitors_sample") or []) if isinstance(c, dict)]
    titled_comps = [c for c in comps if str(c.get("title") or "").strip()]
    form_match_ratio: Optional[float] = None
    if kw and len(titled_comps) >= 3:
        kw_toks = _norm_tokens(kw)
        if len(kw_toks) >= 2:
            matched = 0
            for c in titled_comps[:10]:
                t_toks = set(_norm_tokens(str(c.get("title") or "")))
                hit = sum(1 for tok in kw_toks if tok in t_toks)
                if hit >= max(1, (len(kw_toks) + 1) // 2):
                    matched += 1
            form_match_ratio = round(matched / len(titled_comps[:10]), 3)
            if form_match_ratio < 0.30:
                xp_triggers.append("XP-37")
                form_mismatch_warn = True
                reasons.append(
                    f"XP-37 形态偏差预警：头部商品标题与精确词「{kw}」形态重合度仅 {form_match_ratio:.0%}，"
                    "搜索结果可能以替代形态为主，请核实点击形态"
                )

    # 2) XP-31：新品数量占比 vs 新品销量占比双份额 + 自营/巨头压制
    l180 = _f(f.get("new_180d_listing_share"))
    s180 = _f(f.get("new_180d_sales_share"))
    amz_share = _f(f.get("amazon_retail_share")) or 0.0
    top3 = _f(f.get("top3_click_share"))
    monopoly_fake_blue = False
    if l180 is not None and s180 is not None and l180 >= 0.20 and s180 < 0.03:
        monopoly_fake_blue = True
        xp_triggers.append("XP-31")
        reasons.append(
            f"XP-31 伪蓝海拦截：近 180 天新品数量占比 {l180:.1%} 但销量份额仅 {s180:.2%}，属“新品扎堆但不出单”假蓝海"
        )
    if amz_share >= 0.25:
        monopoly_fake_blue = True
        xp_triggers.append("XP-31")
        reasons.append(f"XP-31 自营压制预警：亚马逊自营销量占比达 {amz_share:.1%}（≥25%），新品突围难度高")
    elif top3 is not None and top3 >= 0.60:
        monopoly_fake_blue = True
        xp_triggers.append("XP-31")
        reasons.append(f"头部垄断预警：Top3 点击集中度达 {top3:.1%}（≥60%），流量高度固化")

    # 3) XP-05：父子体变体归因提示
    xp05_note: Optional[str] = None
    multi_var_count = sum(1 for c in comps if (_int(c.get("variation_count") or c.get("variations")) or 0) > 1)
    demand_ins = f.get("customer_demand_insight") if isinstance(f.get("customer_demand_insight"), dict) else {}
    has_merged_variant_pain = any(
        bool(pt.get("cross_variant_merged")) for pt in (demand_ins.get("top_pains") or []) if isinstance(pt, dict)
    )
    if multi_var_count > 0 or has_merged_variant_pain:
        xp_triggers.append("XP-05")
        xp05_note = (
            "XP-05 父子体归因提示：头部竞品含多变体或跨变体评论合并，父体销量不能直接等同目标子规格独立需求，"
            "立项前请核实目标子规格的独立评论占比与单变体销量"
        )

    # 4) XP-06：低评新品单次促销脉冲假增长嫌疑
    trend_pct = _f(f.get("search_volume_trend_pct"))
    median_reviews = _f(f.get("median_reviews"))
    avg_coupon = _f(f.get("avg_coupon_pct"))
    max_drop = _f(f.get("max_price_drop_pct"))
    promo_anomalies = f.get("promo_anomalies") or []
    promo_spike_suspect = False
    xp06_note: Optional[str] = None
    if (
        bool(promo_anomalies)
        or (avg_coupon is not None and avg_coupon >= 25.0)
        or (max_drop is not None and max_drop >= 20.0)
        or (trend_pct is not None and trend_pct >= 60.0 and median_reviews is not None and median_reviews < 80 and not f.get("multi_year_verified"))
    ):
        promo_spike_suspect = True
        xp_triggers.append("XP-06")
        xp06_note = (
            "XP-06 脉冲异动嫌疑：观测到高额 Coupon/大幅降价或低评论区短期暴涨且缺多年同周基线，"
            "需排查是否为单次 Deal/网红冲量造成的假增长"
        )
        reasons.append(xp06_note)

    # 5) XP-28：三层销量口径分离（宏观类目 / 细分词簇 / 单款可达位次）
    weekly_vol = _f(f.get("search_volume_weekly"))
    orders_list = [_f(c.get("monthly_orders")) for c in comps if _f(c.get("monthly_orders")) is not None and (_f(c.get("monthly_orders")) or 0) > 0]
    reachable_monthly: Optional[int] = None
    if orders_list:
        med_ord = statistics.median(orders_list)
        # 保守按中位直竞的 35% 作为新品稳态可达位次参考，绝不拿大类目总量画饼
        reachable_monthly = max(1, int(round(med_ord * 0.35)))
    elif _f(f.get("peer_avg_monthly")):
        reachable_monthly = max(1, int(round((_f(f.get("peer_avg_monthly")) or 0) * 0.4)))
    xp28_tiers = {
        "macro_category": f.get("category") or f.get("image_category") or "未指定叶类目（禁混作单款容量）",
        "keyword_cluster_weekly": int(weekly_vol) if weekly_vol is not None else None,
        "reachable_single_sku_monthly": reachable_monthly,
        "note": "XP-28 三层口径分离：大类目盘子≠关键词簇搜索量≠单款新品稳态可达月销",
    }
    if weekly_vol is not None or reachable_monthly is not None:
        xp_triggers.append("XP-28")

    # 6) 判定 growth_state
    weeks_to_peak = _f(f.get("weeks_to_peak"))
    season_pos = str(f.get("season_position") or "").strip()
    is_seasonal = (
        (weeks_to_peak is not None and 0 <= weeks_to_peak <= 20)
        or any(k in season_pos for k in ("旺季", "起量", "节前", "季节", "peak", "rising"))
    )

    if demand_falsified:
        growth_state = "demand_falsified"
        reasons = falsified_reasons + reasons
    elif monopoly_fake_blue:
        growth_state = "monopoly_fake_blue_ocean"
    elif promo_spike_suspect:
        growth_state = "promo_spike_suspect"
    elif is_seasonal and (trend_pct is None or trend_pct >= -5.0):
        growth_state = "seasonal_window"
        reasons.append(f"季节周期起量窗口（距旺季 {int(weeks_to_peak)} 周）" if weeks_to_peak is not None else f"季节位置：{season_pos}")
    elif trend_pct is not None and trend_pct >= 5.0 and (weekly_vol is None or weekly_vol >= 300) and not form_mismatch_warn:
        growth_state = "sustained_growth"
        reasons.append(f"精确词需求呈正向增长（同比 {trend_pct:+.1f}%），暂未见自营压制或伪蓝海信号")
    elif trend_pct is not None and trend_pct <= -15.0:
        growth_state = "demand_falsified" if (weekly_vol is not None and weekly_vol < 300) else "pending_verification"
        if growth_state == "demand_falsified":
            demand_falsified = True
            reasons.append(f"周搜仅 {int(weekly_vol)} 且同比 {trend_pct:+.1f}%，当前窗口需求证伪")
        else:
            reasons.append(f"搜索趋势下行（{trend_pct:+.1f}%），需区分季节回落与结构性萎缩")
    else:
        growth_state = "pending_verification"
        if not reasons:
            reasons.append("缺少多年同周曲线或同形态精确词对照，成长状态暂标待补证")

    if demand_falsified:
        pseudo_status = "falsified"
        pseudo_summary = "；".join(dict.fromkeys(falsified_reasons or reasons))[:200]
    elif monopoly_fake_blue or promo_spike_suspect or form_mismatch_warn:
        pseudo_status = "warning"
        pseudo_summary = "；".join(dict.fromkeys(reasons))[:200]
    elif growth_state in ("sustained_growth", "seasonal_window") and (weekly_vol is not None and weekly_vol >= 300):
        pseudo_status = "passed"
        pseudo_summary = "宽词/精确词与头部形态未见明显背离，需求底盘可承接"
    else:
        pseudo_status = "pending"
        pseudo_summary = "需补充同形态精确词趋势或亚马逊 1–5 星评论样本完成排雷"

    # 检查 prd_doc 闸口 A 是否存在致命一票否决缺陷
    prd_gate_a_veto = False
    prd_gate_a_reason = ""
    if isinstance(prd_doc, dict):
        ga = (prd_doc.get("gates") or {}).get("gate_a_sample_experience") or {}
        if ga.get("veto_triggered") is True or (ga.get("status") == "FAIL" and (ga.get("open_unacceptable_count") or 0) > 0):
            prd_gate_a_veto = True
            prd_gate_a_reason = str(ga.get("reason") or "样品体验闸口存在未关闭不可接受缺陷（一票否决）")

    return {
        "growth_state": growth_state,
        "growth_state_label": GROWTH_STATES[growth_state],
        "pseudo_demand_status": pseudo_status,
        "pseudo_demand_label": PSEUDO_STATUS_LABELS[pseudo_status],
        "pseudo_demand_summary": pseudo_summary,
        "form_match_ratio": form_match_ratio,
        "xp_triggers": list(dict.fromkeys(xp_triggers)),
        "xp05_variation_note": xp05_note,
        "xp06_promo_note": xp06_note,
        "xp28_tiers": xp28_tiers,
        "reasons": list(dict.fromkeys(reasons)),
        "guardrail_flags": {
            "demand_falsified": demand_falsified,
            "monopoly_fake_blue_ocean": monopoly_fake_blue,
            "promo_spike_suspect": promo_spike_suspect,
            "form_mismatch_warn": form_mismatch_warn,
            "prd_gate_a_veto": prd_gate_a_veto,
            "prd_gate_a_reason": prd_gate_a_reason,
        },
    }
