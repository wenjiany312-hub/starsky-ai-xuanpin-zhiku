# -*- coding: utf-8 -*-
"""P0-3-1 至 P0-3-4 纯计算核心：评论双分母归因、供给空位矩阵、四维可打样动作与 PRD 可追溯链。

纯计算、零网络、零外部依赖，直接复用 backend/app/core/evidence_state.py 的 7 态状态机与 ParameterizedHint。
覆盖规则：
- P0-3-1（XP-14 / XP-32 / XP-04）：本体锁、1–5 星分桶、三数并列双分母归因、低全样本伪高频与缺证拦截
- P0-3-2（XP-15）：四轴直竞入池/排错配、需求×供给空位矩阵、4 类伪空位拦截、功能叠加 0 项复核
- P0-3-3（XP-16 / XP-41）：四维可打样动作（拦截空泛词）、五维去重、首轮可配置权重线索、打样任务单双要件
- P0-3-4（XP-27 / XP-34）：痛点→竞品→改动→规格书→BOM→PRD→工艺分层可追溯链、跨表版本错配冲突检测
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.core import evidence_state as ev_state

STAR_BUCKET_ROLES: Dict[int, Dict[str, str]] = {
    1: {"key": "severe_failure", "label": "1星·严重失效", "purpose": "锁定致命故障边界与底线需求"},
    2: {"key": "structure_gap", "label": "2星·结构缺口", "purpose": "识别结构/材质短板与微创新切口"},
    3: {"key": "experience_opt", "label": "3星·体验优化", "purpose": "提炼易用性与细节优化线索"},
    4: {"key": "minor_gap_keep", "label": "4星·小缺口保留", "purpose": "核对轻度不满并保留已认可体验"},
    5: {"key": "must_keep_core", "label": "5星·不可破坏核心价值", "purpose": "锁定高星满意点，改款严禁破坏"},
}

VALUE_TIERS = ("baseline", "experience", "premium")
SIGNAL_LEVELS = ("strong", "medium", "weak")
PROCESS_TIERS = ("off_the_shelf", "minor_mod", "module_custom", "private_mold")

PROCESS_TIER_LABELS: Dict[str, str] = {
    "off_the_shelf": "公模现成微调",
    "minor_mod": "轻改/局部改件",
    "module_custom": "模块定制",
    "private_mold": "开私模",
}

PSEUDO_GAP_TYPES: Dict[str, str] = {
    "capacity_stacking": "堆容量标配",
    "cross_surface_copy": "跨使用面照搬（转拓品观察）",
    "color_only_swap": "纯换色（合并进材质/CMF分区）",
    "blind_accessory_pile": "盲目堆配件",
}

DEDUP_DIMENSIONS: Tuple[Tuple[str, str], ...] = (
    ("same_demand", "同需求"),
    ("same_structure", "同结构"),
    ("same_visual", "同视觉"),
    ("same_scene", "同场景"),
    ("same_selling_point", "同卖点"),
)

_VAGUE_ACTION_RE = re.compile(
    r"(更耐用|更美观|更牢固|更结实|更方便|更好用|更舒适|升级版|高端感|高品质|优化体验|提升质感|加强质量|更好看"
    r"|premium|better quality|improved|upgrade|more durable|nicer look|enhanced experience)",
    re.I,
)
_COLOR_ONLY_RE = re.compile(r"(纯换色|换色|新颜色|改颜色|配色|换个颜色|color\s*only|new\s*color|colorway)", re.I)
_CAPACITY_STACK_RE = re.compile(r"(堆容量|加大容量|单纯加长|单纯加宽|多一层标配|stack\s*capacity)", re.I)
_ACCESSORY_PILE_RE = re.compile(r"(堆配件|送配件|赠品堆叠|盲目加配件|bonus\s*accessor|extra\s*freebie)", re.I)


def _to_float(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        n = float(v)
        return n if n == n else None
    except (TypeError, ValueError):
        return None


def _to_int(v: Any) -> Optional[int]:
    n = _to_float(v)
    return int(round(n)) if n is not None else None


def _clean_list(items: Any) -> List[str]:
    if not items:
        return []
    if isinstance(items, str):
        return [s.strip() for s in re.split(r"[,，;；\n]+", items) if s.strip()]
    return [str(x).strip() for x in items if str(x).strip()]


def _norm_token(text: Any) -> str:
    return re.sub(r"[\s_\-—/·,，.。:：()（）]+", "", str(text or "").strip().lower())


def default_p0_3_hints(site: str = "US", category: str = "general",
                       overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """P0-3 可编辑参数化线索（包含 XP-16/XP-41 首轮 32/24/24/10/10 权重与双分母伪高频护栏参考线）。"""
    hints = [
        ev_state.make_hint(
            "dual_denom_all_share_min", 0.02, site=site, category=category,
            denominator_name="痛点提及条数 / 全样本有效评论数",
            source_ref="XP-14/dual_denominator",
            label="全样本痛点占比参考下限", unit="占比",
            note="差评内占比高但全样本占比极低（如 2/7=28.6% 但 2/382=0.52%）时拦截伪高频改模",
        ),
        ev_state.make_hint(
            "dual_denom_pseudo_neg_share_trigger", 0.15, site=site, category=category,
            denominator_name="痛点提及条数 / 差评分母评论数",
            source_ref="XP-14/dual_denominator",
            label="差评内看似高频触发阈值", unit="占比",
            note="用于识别小样本差评分母造成的占比虚高假象",
        ),
        ev_state.make_hint(
            "weight_pain_severity", 32, site=site, category=category,
            denominator_name="首轮打样候选综合排序权重（总和 100）",
            source_ref="XP-16/XP-41",
            label="痛点强度与刚需权重", unit="分",
            note="首轮参考权重，可按类目与团队策略调整，严禁作静默硬否决线",
        ),
        ev_state.make_hint(
            "weight_supply_gap", 24, site=site, category=category,
            denominator_name="首轮打样候选综合排序权重（总和 100）",
            source_ref="XP-16/XP-41",
            label="直接竞品供给空位权重", unit="分",
            note="首轮参考权重，可编辑",
        ),
        ev_state.make_hint(
            "weight_visual_proof", 24, site=site, category=category,
            denominator_name="首轮打样候选综合排序权重（总和 100）",
            source_ref="XP-16/XP-41",
            label="主图与满载可见度权重", unit="分",
            note="首轮参考权重，可编辑",
        ),
        ev_state.make_hint(
            "weight_cost_feasibility", 10, site=site, category=category,
            denominator_name="首轮打样候选综合排序权重（总和 100）",
            source_ref="XP-16/XP-41",
            label="成本与包规可行性权重", unit="分",
            note="首轮参考权重，可编辑",
        ),
        ev_state.make_hint(
            "weight_tooling_speed", 10, site=site, category=category,
            denominator_name="首轮打样候选综合排序权重（总和 100）",
            source_ref="XP-16/XP-41",
            label="打样速度与模具门槛权重", unit="分",
            note="首轮参考权重，可编辑",
        ),
    ]
    out = {h["key"]: h for h in hints}
    if isinstance(overrides, dict):
        for k, val in overrides.items():
            if k not in out:
                continue
            updated = dict(out[k])
            if isinstance(val, dict) and "value" in val:
                for fld in ("value", "site", "category", "denominator_name", "sampled_at", "source_ref", "note"):
                    if val.get(fld) is not None:
                        updated[fld] = val[fld]
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                updated["value"] = val
            updated["editable"] = True
            out[k] = updated
    return out


# ---------------- P0-3-1：评论双分母归因、分星级取样与本体锁 ----------------

def evaluate_review_dual_denom(payload: Dict[str, Any], *,
                               hints: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """P0-3-1（XP-14 / XP-32 / XP-04）：本体锁 + 1–5 星分桶 + 三数并列双分母痛点拦截。"""
    site = str(payload.get("site") or "US").upper()
    hints_map = hints or default_p0_3_hints(site=site, overrides=payload.get("hints_override"))
    all_share_min = float((hints_map.get("dual_denom_all_share_min") or {}).get("value") or 0.02)
    pseudo_neg_trigger = float((hints_map.get("dual_denom_pseudo_neg_share_trigger") or {}).get("value") or 0.15)

    # 1) 本体锁
    onto_raw = payload.get("ontology") if isinstance(payload.get("ontology"), dict) else {}
    ontology = {
        "product_identity": str(onto_raw.get("product_identity") or payload.get("product_identity") or "").strip(),
        "core_task": str(onto_raw.get("core_task") or payload.get("core_task") or "").strip(),
        "target_user": str(onto_raw.get("target_user") or payload.get("target_user") or "").strip(),
        "usage_scene": str(onto_raw.get("usage_scene") or payload.get("usage_scene") or "").strip(),
        "structure_slots": _clean_list(onto_raw.get("structure_slots") or payload.get("structure_slots")),
        "failure_boundaries": _clean_list(onto_raw.get("failure_boundaries") or payload.get("failure_boundaries")),
        "must_keep_values": _clean_list(onto_raw.get("must_keep_values") or payload.get("must_keep_values")),
    }
    onto_missing: List[str] = []
    for req_k in ("product_identity", "core_task", "target_user", "usage_scene"):
        if not ontology[req_k]:
            onto_missing.append(f"ontology.{req_k}")
    if not ontology["structure_slots"]:
        onto_missing.append("ontology.structure_slots")
    if not ontology["failure_boundaries"]:
        onto_missing.append("ontology.failure_boundaries")
    ontology["missing_fields"] = onto_missing
    ontology["locked"] = len(onto_missing) == 0

    # 2) 1–5 星分桶统计
    raw_reviews = [r for r in (payload.get("reviews") or []) if isinstance(r, dict)]
    star_counts_in = payload.get("star_counts") if isinstance(payload.get("star_counts"), dict) else {}
    buckets: Dict[str, Dict[str, Any]] = {}
    for star in (1, 2, 3, 4, 5):
        from_map = _to_int(star_counts_in.get(str(star)) if str(star) in star_counts_in else star_counts_in.get(star))
        from_rows = [r for r in raw_reviews if _to_int(r.get("rating") or r.get("star") or r.get("star_rating")) == star]
        cnt = from_map if from_map is not None else len(from_rows)
        role = STAR_BUCKET_ROLES[star]
        samples = [
            {
                "review_id": str(r.get("review_id") or r.get("id") or "").strip() or None,
                "asin": str(r.get("asin") or "").strip() or None,
                "variant": str(r.get("variant") or r.get("variant_attribute") or "").strip() or None,
                "excerpt": str(r.get("text") or r.get("content") or r.get("title") or "").strip()[:180],
            }
            for r in from_rows[:5]
        ]
        buckets[str(star)] = {
            "star": star,
            "role_key": role["key"],
            "role_label": role["label"],
            "purpose": role["purpose"],
            "count": cnt,
            "samples": samples,
        }

    sum_stars = sum(int(buckets[str(s)]["count"] or 0) for s in (1, 2, 3, 4, 5))
    all_valid_denom_global = _to_int(payload.get("all_valid_denominator"))
    if all_valid_denom_global is None and sum_stars > 0:
        all_valid_denom_global = sum_stars
    neg_scope_global = str(payload.get("neg_denominator_scope") or "").strip()
    if neg_scope_global not in ("1-2星", "1-3星"):
        neg_scope_global = "1-2星" if (buckets["1"]["count"] + buckets["2"]["count"] > 0 and buckets["3"]["count"] == 0) else "1-3星"
    neg_1_2_count = int(buckets["1"]["count"]) + int(buckets["2"]["count"])
    neg_1_3_count = neg_1_2_count + int(buckets["3"]["count"])
    neg_denom_global = _to_int(payload.get("neg_denominator"))
    if neg_denom_global is None:
        neg_denom_global = neg_1_2_count if neg_scope_global == "1-2星" else neg_1_3_count
        if neg_denom_global == 0:
            neg_denom_global = None

    # 3) 5星不可破坏核心价值补充（如未手填则从5星评论摘录）
    must_keep = list(ontology["must_keep_values"])
    if not must_keep and buckets["5"]["samples"]:
        for smp in buckets["5"]["samples"][:3]:
            if smp.get("excerpt"):
                must_keep.append(f"5星保留线索：{smp['excerpt'][:80]}")
    ontology["must_keep_values"] = must_keep

    # 4) 痛点三数并列与拦截护栏
    raw_pains = [p for p in (payload.get("pain_points") or []) if isinstance(p, dict)]
    evaluated_pains: List[Dict[str, Any]] = []
    intercepted_count = 0
    pseudo_high_freq_count = 0
    supported_count = 0
    missing_fields: List[str] = list(onto_missing)

    for idx, raw in enumerate(raw_pains, 1):
        pid = str(raw.get("pain_id") or f"P{idx:02d}").strip()
        title = str(raw.get("title") or raw.get("pain") or raw.get("name") or f"痛点 {idx}").strip()
        issue_count = _to_int(raw.get("issue_count") if raw.get("issue_count") is not None else raw.get("count"))
        neg_scope = str(raw.get("neg_denominator_scope") or neg_scope_global or "1-3星").strip()
        if neg_scope not in ("1-2星", "1-3星"):
            neg_scope = "1-3星"
        neg_denom = _to_int(raw.get("neg_denominator"))
        if neg_denom is None:
            neg_denom = neg_denom_global
        all_denom = _to_int(raw.get("all_valid_denominator"))
        if all_denom is None:
            all_denom = all_valid_denom_global

        review_ids = _clean_list(raw.get("evidence_review_ids") or raw.get("review_ids"))
        affected_asins = _clean_list(raw.get("affected_asins") or raw.get("asins"))
        value_tier = str(raw.get("value_tier") or "experience").strip().lower()
        if value_tier not in VALUE_TIERS:
            value_tier = "experience"
        target_slot = str(raw.get("target_slot") or "").strip()
        cross_variant_merged = bool(raw.get("cross_variant_merged", False))
        variant_labeled = bool(raw.get("variant_attribution_labeled", not cross_variant_merged))
        variant_tags = _clean_list(raw.get("variant_tags") or raw.get("variants"))
        if cross_variant_merged and variant_tags:
            variant_labeled = True

        neg_share = round(issue_count / neg_denom, 4) if (issue_count is not None and neg_denom and neg_denom > 0) else None
        all_share = round(issue_count / all_denom, 4) if (issue_count is not None and all_denom and all_denom > 0) else None

        # 信号强度分层
        raw_sig = str(raw.get("signal_level") or "").strip().lower()
        if raw_sig in SIGNAL_LEVELS:
            signal_level = raw_sig
        elif all_share is not None and all_share >= 0.08 and (issue_count or 0) >= 5:
            signal_level = "strong"
        elif all_share is not None and all_share >= all_share_min and (issue_count or 0) >= 3:
            signal_level = "medium"
        else:
            signal_level = "weak"

        blocked_reasons: List[str] = []
        pain_missing: List[str] = []
        pseudo_high_freq = False

        if issue_count is None or issue_count <= 0:
            blocked_reasons.append("缺少有效痛点提及条数（issue_count）")
            pain_missing.append(f"{pid}.issue_count")
        if not review_ids:
            blocked_reasons.append("缺少原始评论 ID 证据（evidence_review_ids），严禁晋级证据支持")
            pain_missing.append(f"{pid}.evidence_review_ids")
        if all_denom is None or all_denom <= 0:
            blocked_reasons.append("缺少全样本有效评论分母（all_valid_denominator），严禁单凭差评占比定性")
            pain_missing.append(f"{pid}.all_valid_denominator")
        if neg_denom is None or neg_denom <= 0:
            blocked_reasons.append("缺少差评分母（neg_denominator）")
            pain_missing.append(f"{pid}.neg_denominator")
        if cross_variant_merged and not variant_labeled:
            blocked_reasons.append("跨变体评论合并但未标注变体归属，严禁跨规格归因")
            pain_missing.append(f"{pid}.variant_attribution")

        # 低全样本伪高频拦截（如 2/7=28.6% 但全样本仅 2/382=0.52%）
        if (
            issue_count is not None
            and neg_share is not None
            and all_share is not None
            and all_share < all_share_min
            and (neg_share >= pseudo_neg_trigger or issue_count <= 3)
        ):
            pseudo_high_freq = True
            pseudo_high_freq_count += 1
            blocked_reasons.append(
                f"低全样本伪高频拦截：差评内占 {neg_share:.1%}（{issue_count}/{neg_denom}，{neg_scope}），"
                f"但全样本仅 {all_share:.2%}（{issue_count}/{all_denom} < {all_share_min:.1%}），"
                "严禁据此直接改模或晋级 evidence_supported"
            )
            pain_missing.append(f"{pid}.larger_full_sample_validation")
        elif all_share is not None and all_share < all_share_min:
            blocked_reasons.append(
                f"全样本占比偏低（{all_share:.2%} < {all_share_min:.1%}），仅作弱信号观察，待扩大样本复核"
            )

        if blocked_reasons:
            intercepted_count += 1
            p_state = ev_state.PENDING_VERIFICATION
            missing_fields.extend(pain_missing)
        else:
            supported_count += 1
            p_state = ev_state.EVIDENCE_SUPPORTED

        evaluated_pains.append({
            "pain_id": pid,
            "title": title,
            "issue_count": issue_count,
            "neg_denominator": neg_denom,
            "neg_denominator_scope": neg_scope,
            "all_valid_denominator": all_denom,
            "neg_share": neg_share,
            "all_share": all_share,
            "triple_display": (
                f"{issue_count if issue_count is not None else '—'} / "
                f"{neg_denom if neg_denom is not None else '—'}({neg_scope}) / "
                f"{all_denom if all_denom is not None else '—'}(全样本)"
            ),
            "affected_asins": affected_asins,
            "evidence_review_ids": review_ids,
            "value_tier": value_tier,
            "signal_level": signal_level,
            "target_slot": target_slot or None,
            "cross_variant_merged": cross_variant_merged,
            "variant_attribution_labeled": variant_labeled,
            "variant_tags": variant_tags,
            "pseudo_high_freq_intercepted": pseudo_high_freq,
            "blocked_reasons": blocked_reasons,
            "state": p_state,
            "state_label": ev_state.STATE_LABELS[p_state],
            "can_promote": p_state == ev_state.EVIDENCE_SUPPORTED,
        })

    if not evaluated_pains:
        missing_fields.append("pain_points")
        state_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason="尚未提取带双分母与原评论 ID 的结构化痛点，暂停留待验证",
            missing_fields=missing_fields,
            next_actions=["补充 1–5 星全样本评论与双分母痛点归因表"],
        )
    elif supported_count == 0:
        reason = (
            f"全部 {len(evaluated_pains)} 条痛点均被双分母/证据护栏拦截"
            + (f"（含 {pseudo_high_freq_count} 条低全样本伪高频）" if pseudo_high_freq_count else "")
            + "，停留待验证，禁止盲目改模"
        )
        state_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason=reason,
            missing_fields=missing_fields,
            next_actions=[
                "补采同形态直接竞品更大规模 1–5 星全样本评论",
                "核对低全样本痛点是否为偶发物流/单批次瑕疵，切勿据此改模",
            ],
        )
    elif not ontology["locked"]:
        state_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason=f"已有 {supported_count} 条痛点满足双分母证据，但本体锁缺失字段（{', '.join(onto_missing)}），暂不放行",
            missing_fields=missing_fields,
            next_actions=["补齐本体锁的形态/任务/人群/场景/结构槽位/失效边界"],
        )
    else:
        state_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_SUPPORTED,
            reason=(
                f"本体已锁定，{supported_count}/{len(evaluated_pains)} 条痛点通过三数并列双分母归因"
                + (f"（已拦截 {intercepted_count} 条弱/缺证痛点）" if intercepted_count else "")
            ),
            missing_fields=missing_fields,
            next_actions=["进入直接竞品四轴入池与需求×供给空位矩阵筛选"],
        )

    return {
        "rule_ref": "P0-3-1 (XP-14/XP-32/XP-04)",
        "ontology": ontology,
        "star_buckets": buckets,
        "sample_summary": {
            "all_valid_denominator": all_valid_denom_global,
            "neg_denominator": neg_denom_global,
            "neg_denominator_scope": neg_scope_global,
            "neg_1_2_count": neg_1_2_count,
            "neg_1_3_count": neg_1_3_count,
            "five_star_count": int(buckets["5"]["count"] or 0),
        },
        "pain_points": evaluated_pains,
        "supported_pain_count": supported_count,
        "intercepted_pain_count": intercepted_count,
        "pseudo_high_freq_count": pseudo_high_freq_count,
        **state_rec,
    }


# ---------------- P0-3-2：需求强度 × 直接竞品供给空位矩阵与伪空位拦截 ----------------

def evaluate_gap_matrix(payload: Dict[str, Any], review_res: Dict[str, Any]) -> Dict[str, Any]:
    """P0-3-2（XP-15）：四轴竞品入池/排错配 + 需求×供给矩阵 + 4 类伪空位拦截 + 功能叠加 0 项复核。"""
    # 1) 四轴直接竞品过滤（形态 / 任务 / 价带 / 购买理由）
    raw_comps = [c for c in (payload.get("competitors") or []) if isinstance(c, dict)]
    direct_pool: List[Dict[str, Any]] = []
    excluded_pool: List[Dict[str, Any]] = []
    axes_labels = {
        "form_match": "形态错配",
        "task_match": "任务错配",
        "price_band_match": "价带错配",
        "purchase_reason_match": "购买理由错配",
    }
    for idx, comp in enumerate(raw_comps, 1):
        asin = str(comp.get("asin") or f"COMP-{idx:03d}").strip()
        title = str(comp.get("title") or asin).strip()
        reasons: List[str] = []
        for ax_key, ax_label in axes_labels.items():
            if comp.get(ax_key) is False:
                reasons.append(ax_label)
        if comp.get("exclude_reason"):
            reasons.append(str(comp["exclude_reason"]).strip())
        row = {
            "asin": asin,
            "title": title,
            "price_usd": _to_float(comp.get("price_usd") if comp.get("price_usd") is not None else comp.get("price")),
            "covered_slots": _clean_list(comp.get("covered_slots") or comp.get("features")),
            "exclude_reasons": list(dict.fromkeys(reasons)),
        }
        if reasons:
            excluded_pool.append(row)
        else:
            direct_pool.append(row)

    direct_count = _to_int(payload.get("direct_competitor_count"))
    if direct_count is None:
        direct_count = len(direct_pool) if raw_comps else None
    total_scanned = _to_int(payload.get("total_competitors_scanned"))
    if total_scanned is None:
        total_scanned = len(raw_comps) if raw_comps else direct_count

    pain_by_id = {p["pain_id"]: p for p in (review_res.get("pain_points") or [])}
    raw_candidates = [c for c in (payload.get("gap_candidates") or []) if isinstance(c, dict)]
    if not raw_candidates:
        # 从痛点自动投影最小候选槽位
        for p in review_res.get("pain_points") or []:
            raw_candidates.append({
                "gap_id": f"GAP-{p['pain_id']}",
                "pain_id": p["pain_id"],
                "title": p["title"],
                "target_slot": p.get("target_slot"),
                "demand_strength": p.get("signal_level"),
                "supply_coverage_ratio": None,
            })

    matrix_rows: List[Dict[str, Any]] = []
    pseudo_interceptions: List[Dict[str, Any]] = []
    expand_observations: List[Dict[str, Any]] = []
    cmf_merged_items: List[Dict[str, Any]] = []
    zero_review_flagged: List[Dict[str, Any]] = []
    true_gaps: List[Dict[str, Any]] = []

    for idx, cand in enumerate(raw_candidates, 1):
        gid = str(cand.get("gap_id") or f"GAP-{idx:02d}").strip()
        title = str(cand.get("title") or f"空位候选 {idx}").strip()
        pain_id = str(cand.get("pain_id") or "").strip() or None
        linked_pain = pain_by_id.get(pain_id or "")
        blob = f"{title} {cand.get('description') or ''} {cand.get('note') or ''}"

        # 供给覆盖度计算：优先用显式直接竞品覆盖数 / 直接竞品池分母
        covered_n = _to_int(cand.get("direct_supply_count"))
        if covered_n is None and direct_pool and cand.get("target_slot"):
            slot_norm = _norm_token(cand["target_slot"])
            covered_n = sum(
                1 for c in direct_pool
                if any(slot_norm and slot_norm in _norm_token(s) for s in c["covered_slots"])
            )
        supply_ratio = _to_float(cand.get("supply_coverage_ratio"))
        if supply_ratio is not None and supply_ratio > 1.5:
            supply_ratio = round(supply_ratio / 100.0, 4)
        if supply_ratio is None and covered_n is not None and direct_count and direct_count > 0:
            supply_ratio = round(covered_n / direct_count, 4)

        demand_strength = str(
            cand.get("demand_strength")
            or (linked_pain.get("signal_level") if linked_pain else "weak")
        ).strip().lower()
        if demand_strength not in SIGNAL_LEVELS:
            demand_strength = "weak"

        # 4 类伪空位识别
        pseudo_kind = str(cand.get("pseudo_gap_type") or "").strip().lower() or None
        if not pseudo_kind:
            if cand.get("cross_surface") or cand.get("is_cross_surface"):
                pseudo_kind = "cross_surface_copy"
            elif cand.get("color_only") or _COLOR_ONLY_RE.search(blob):
                pseudo_kind = "color_only_swap"
            elif cand.get("capacity_stacking") or _CAPACITY_STACK_RE.search(blob):
                pseudo_kind = "capacity_stacking"
            elif cand.get("blind_accessory_pile") or _ACCESSORY_PILE_RE.search(blob):
                pseudo_kind = "blind_accessory_pile"

        # 功能叠加 0 项复核
        stacked_zero = bool(
            cand.get("is_feature_stacking")
            and (
                _to_int(cand.get("independent_review_evidence_count")) in (None, 0)
                or (linked_pain is not None and not linked_pain.get("can_promote"))
            )
        )
        if stacked_zero:
            zero_review_flagged.append({
                "gap_id": gid,
                "title": title,
                "reason": "功能叠加 0 项复核未通过：无独立评论/需求实证支撑，禁止按真实空位立项",
            })

        # 分类输出：table_stakes / crowded / true_gap / expand_product / pseudo_gap
        classification = "pseudo_gap"
        route_note = ""
        if pseudo_kind == "cross_surface_copy":
            classification = "expand_product"
            route_note = "跨使用面/形态照搬（如孔板墙/不同安装基面），分流至拓品观察，不混入当前主品打样"
            pseudo_interceptions.append({
                "gap_id": gid, "title": title, "pseudo_type": pseudo_kind,
                "pseudo_label": PSEUDO_GAP_TYPES[pseudo_kind], "action": "转拓品观察（expand_product）",
            })
            expand_observations.append({"gap_id": gid, "title": title, "reason": route_note})
        elif pseudo_kind == "color_only_swap":
            classification = "pseudo_gap"
            route_note = "纯换色不属于独立结构空位，自动合并进材质/CMF 分区"
            pseudo_interceptions.append({
                "gap_id": gid, "title": title, "pseudo_type": pseudo_kind,
                "pseudo_label": PSEUDO_GAP_TYPES[pseudo_kind], "action": "合并进材质/CMF分区",
            })
            cmf_merged_items.append({"gap_id": gid, "title": title, "merged_into": "id_cmf_dims"})
        elif pseudo_kind in ("capacity_stacking", "blind_accessory_pile"):
            classification = "pseudo_gap"
            route_note = f"命中伪空位拦截（{PSEUDO_GAP_TYPES[pseudo_kind]}），不作为差异化主线"
            pseudo_interceptions.append({
                "gap_id": gid, "title": title, "pseudo_type": pseudo_kind,
                "pseudo_label": PSEUDO_GAP_TYPES[pseudo_kind], "action": "拦截伪空位",
            })
        elif stacked_zero:
            classification = "pseudo_gap"
            route_note = "功能叠加 0 项复核拦截：缺乏独立买家实证"
        elif linked_pain is not None and not linked_pain.get("can_promote"):
            classification = "pseudo_gap"
            route_note = "关联痛点未通过双分母证据护栏，暂不能判为真实空位"
        elif supply_ratio is None:
            classification = "crowded" if demand_strength == "weak" else "table_stakes"
            route_note = "缺少直接竞品供给覆盖率分母，保守不判 true_gap"
        elif supply_ratio >= 0.65:
            classification = "table_stakes" if demand_strength in ("strong", "medium") else "crowded"
            route_note = f"直接竞品供给覆盖率 {supply_ratio:.1%}，属标配/拥挤带"
        elif supply_ratio >= 0.35:
            classification = "crowded"
            route_note = f"直接竞品供给覆盖率 {supply_ratio:.1%}，中度拥挤"
        elif demand_strength in ("strong", "medium"):
            classification = "true_gap"
            route_note = f"需求强度={demand_strength} 且直接竞品覆盖率仅 {supply_ratio:.1%}，确认真实空位"
        else:
            classification = "pseudo_gap"
            route_note = "需求强度偏弱，仅低供给不足以构成真实空位"

        row = {
            "gap_id": gid,
            "pain_id": pain_id,
            "title": title,
            "target_slot": cand.get("target_slot"),
            "demand_strength": demand_strength,
            "direct_supply_count": covered_n,
            "direct_competitor_denominator": direct_count,
            "supply_coverage_ratio": supply_ratio,
            "classification": classification,
            "pseudo_gap_type": pseudo_kind,
            "feature_stacking_zero_flagged": stacked_zero,
            "note": route_note,
        }
        matrix_rows.append(row)
        if classification == "true_gap":
            true_gaps.append(row)

    missing: List[str] = []
    if direct_count is None or direct_count == 0:
        missing.append("direct_competitor_pool")
    if not matrix_rows:
        missing.append("gap_matrix_candidates")

    if true_gaps and direct_count and direct_count > 0:
        st_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_SUPPORTED,
            reason=(
                f"四轴入池直接竞品 {direct_count} 款（剔除错配 {len(excluded_pool)} 款），"
                f"识别 {len(true_gaps)} 个真实供给空位，拦截 {len(pseudo_interceptions)} 个伪空位/拓品项"
            ),
            missing_fields=missing,
            next_actions=["对真实空位编写四维可打样动作并完成五维去重"],
        )
    else:
        st_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason=(
                f"当前未形成经直接竞品分母验证的真实空位（true_gap=0，拦截伪空位/拓品 {len(pseudo_interceptions)} 项，"
                f"功能叠加0项复核标记 {len(zero_review_flagged)} 项）"
            ),
            missing_fields=missing,
            next_actions=["核查直接竞品四轴分母或回查痛点双分母证据"],
        )

    return {
        "rule_ref": "P0-3-2 (XP-15)",
        "competitor_pool": {
            "total_scanned": total_scanned,
            "direct_competitor_count": direct_count,
            "excluded_count": len(excluded_pool),
            "direct_competitors": direct_pool[:50],
            "excluded_competitors": excluded_pool[:50],
        },
        "gap_matrix": matrix_rows,
        "true_gaps": true_gaps,
        "pseudo_gap_interceptions": pseudo_interceptions,
        "expand_product_observations": expand_observations,
        "cmf_merged_items": cmf_merged_items,
        "feature_stacking_zero_review": {
            "passed": len(zero_review_flagged) == 0,
            "flagged_count": len(zero_review_flagged),
            "flagged_items": zero_review_flagged,
        },
        **st_rec,
    }


# ---------------- P0-3-3：四维可打样动作、五维去重与打样任务单 ----------------

def evaluate_sampling_actions(
    payload: Dict[str, Any],
    review_res: Dict[str, Any],
    gap_res: Dict[str, Any],
    *,
    hints: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """P0-3-3（XP-16 / XP-41）：四维可打样动作、五维去重、可配置权重与打样任务单晋级校验。"""
    site = str(payload.get("site") or "US").upper()
    hints_map = hints or default_p0_3_hints(site=site, overrides=payload.get("hints_override"))
    weights = {
        "pain_severity": float((hints_map["weight_pain_severity"])["value"]),
        "supply_gap": float((hints_map["weight_supply_gap"])["value"]),
        "visual_proof": float((hints_map["weight_visual_proof"])["value"]),
        "cost_feasibility": float((hints_map["weight_cost_feasibility"])["value"]),
        "tooling_speed": float((hints_map["weight_tooling_speed"])["value"]),
    }
    w_sum = sum(weights.values()) or 100.0

    true_gap_ids = {g["gap_id"] for g in (gap_res.get("true_gaps") or [])}
    true_gap_pains = {g.get("pain_id") for g in (gap_res.get("true_gaps") or []) if g.get("pain_id")}
    pain_by_id = {p["pain_id"]: p for p in (review_res.get("pain_points") or [])}

    raw_actions = [a for a in (payload.get("sampling_actions") or []) if isinstance(a, dict)]
    validated: List[Dict[str, Any]] = []
    vague_intercepted: List[Dict[str, Any]] = []
    missing_fields: List[str] = []

    for idx, raw in enumerate(raw_actions, 1):
        aid = str(raw.get("action_id") or f"ACT-{idx:02d}").strip()
        title = str(raw.get("title") or f"微创新动作 {idx}").strip()
        gap_id = str(raw.get("gap_id") or "").strip() or None
        pain_id = str(raw.get("pain_id") or "").strip() or None

        part_role = str(raw.get("part_role") or "").strip()
        form_action = str(raw.get("form_action") or "").strip()
        material_process = str(raw.get("material_process") or "").strip()
        failure_boundary = str(raw.get("failure_boundary") or "").strip()

        dim_missing: List[str] = []
        for dk, dv in (
            ("part_role", part_role),
            ("form_action", form_action),
            ("material_process", material_process),
            ("failure_boundary", failure_boundary),
        ):
            if not dv:
                dim_missing.append(dk)

        # 拦截纯空泛形容词（无具体尺寸/工艺/结构动作）
        action_text = f"{title} {part_role} {form_action} {material_process} {failure_boundary}"
        has_vague_word = bool(_VAGUE_ACTION_RE.search(action_text))
        has_concrete_spec = bool(re.search(r"\d+(?:\.\d+)?\s*(?:mm|cm|in|inch|kg|lb|g|°|度|件|层|槽|颗|N|MPa|HRC|A|V|W|oz|%)", action_text, re.I))
        is_color_only = bool(raw.get("color_only") or _COLOR_ONLY_RE.search(action_text))
        is_vague_only = (bool(dim_missing) and has_vague_word) or (
            has_vague_word and not has_concrete_spec and len(form_action) < 8
        )

        # 主图/满载可见证据 + 原版 vs 改版对照实测动作
        visual_proof = str(raw.get("main_image_or_loaded_visual_proof") or raw.get("visual_proof") or "").strip()
        ab_test = str(raw.get("ab_control_test_plan") or raw.get("control_test_plan") or "").strip()
        brief_missing: List[str] = []
        if not visual_proof:
            brief_missing.append("main_image_or_loaded_visual_proof")
        if not ab_test:
            brief_missing.append("ab_control_test_plan")

        # 检查是否关联到被双分母拦截的痛点或非真实空位
        linked_pain = pain_by_id.get(pain_id or "")
        pain_blocked = bool(linked_pain and not linked_pain.get("can_promote"))
        gap_matched = bool(
            (gap_id and gap_id in true_gap_ids)
            or (pain_id and pain_id in true_gap_pains)
            or (not true_gap_ids and not pain_blocked and bool(raw.get("verified_true_gap")))
        )

        # 可配置首轮参考分（输入子项 0–100，默认按是否达标折算，严禁作静默硬否决）
        sub_scores_in = raw.get("scores") if isinstance(raw.get("scores"), dict) else {}
        sub_scores = {
            "pain_severity": _to_float(sub_scores_in.get("pain_severity")) or (85.0 if (linked_pain and linked_pain.get("signal_level") == "strong") else 65.0),
            "supply_gap": _to_float(sub_scores_in.get("supply_gap")) or (85.0 if gap_matched else 40.0),
            "visual_proof": _to_float(sub_scores_in.get("visual_proof")) or (85.0 if visual_proof else 30.0),
            "cost_feasibility": _to_float(sub_scores_in.get("cost_feasibility")) or 70.0,
            "tooling_speed": _to_float(sub_scores_in.get("tooling_speed")) or 75.0,
        }
        weighted_score = round(sum(sub_scores[k] * weights[k] for k in weights) / w_sum, 1)

        blockers: List[str] = []
        if dim_missing:
            blockers.append(f"四维打样动作缺项：{', '.join(dim_missing)}")
        if is_vague_only:
            blockers.append("命中空泛形容词拦截（缺少具体部件/结构/材质工艺/失效边界参数）")
            vague_intercepted.append({"action_id": aid, "title": title, "reason": blockers[-1]})
        if is_color_only:
            blockers.append("纯换色动作不单独占微创新打样位，已归并至材质/CMF 分区")
        if pain_blocked:
            blockers.append("关联痛点未通过双分母护栏，禁止据此立项打样")
        if not gap_matched and not is_color_only:
            blockers.append("未对应已确认的真实供给空位（true_gap）")
        if brief_missing:
            blockers.append(f"打样任务单缺少必备要件：{', '.join(brief_missing)}")

        dedup_keys = {
            "same_demand": _norm_token(raw.get("demand_key") or pain_id or title),
            "same_structure": _norm_token(raw.get("structure_key") or f"{part_role}_{form_action}"),
            "same_visual": _norm_token(raw.get("visual_key") or visual_proof[:30]),
            "same_scene": _norm_token(raw.get("scene_key") or (review_res.get("ontology") or {}).get("usage_scene")),
            "same_selling_point": _norm_token(raw.get("selling_point_key") or title),
        }

        validated.append({
            "action_id": aid,
            "title": title,
            "gap_id": gap_id,
            "pain_id": pain_id,
            "four_dim": {
                "part_role": part_role or None,
                "form_action": form_action or None,
                "material_process": material_process or None,
                "failure_boundary": failure_boundary or None,
                "complete": len(dim_missing) == 0 and not is_vague_only,
            },
            "vague_action_intercepted": is_vague_only,
            "color_only_merged": is_color_only,
            "main_image_or_loaded_visual_proof": visual_proof or None,
            "ab_control_test_plan": ab_test or None,
            "reference_priority_score": weighted_score,
            "sub_scores": sub_scores,
            "dedup_keys": dedup_keys,
            "blockers": blockers,
            "ready_for_sampling_review": len(blockers) == 0,
        })

    # 五维去重：按参考优先级降序，先保留更完整/高优先级的，合并重复项
    ordered = sorted(validated, key=lambda x: (not x["ready_for_sampling_review"], -x["reference_priority_score"]))
    kept: List[Dict[str, Any]] = []
    merged_duplicates: List[Dict[str, Any]] = []

    for act in ordered:
        if act["color_only_merged"]:
            merged_duplicates.append({
                "action_id": act["action_id"],
                "title": act["title"],
                "merged_into": "材质/CMF 分区",
                "matched_dimensions": ["same_visual", "same_selling_point"],
                "reason": "纯换色合并进材质/CMF 分区，不独立占结构微创新打样名额",
            })
            continue
        dup_of: Optional[Tuple[str, List[str]]] = None
        for existing in kept:
            matched_dims = [
                dim_key for dim_key, _lbl in DEDUP_DIMENSIONS
                if act["dedup_keys"].get(dim_key)
                and act["dedup_keys"][dim_key] == existing["dedup_keys"].get(dim_key)
            ]
            # 命中 >=2 个去重维度（或同结构+同需求/同视觉）判定为重复微创新动作
            if len(matched_dims) >= 2 or ("same_structure" in matched_dims and "same_demand" in matched_dims):
                dup_of = (existing["action_id"], matched_dims)
                break
        if dup_of is not None:
            merged_duplicates.append({
                "action_id": act["action_id"],
                "title": act["title"],
                "merged_into": dup_of[0],
                "matched_dimensions": dup_of[1],
                "reason": f"五维去重命中 {', '.join(dup_of[1])}，合并至 {dup_of[0]}",
            })
        else:
            kept.append(act)

    ready_actions = [a for a in kept if a["ready_for_sampling_review"]]
    if not raw_actions:
        missing_fields.append("sampling_actions")
    for act in kept:
        if not act["ready_for_sampling_review"]:
            if not act["main_image_or_loaded_visual_proof"]:
                missing_fields.append(f"{act['action_id']}.main_image_or_loaded_visual_proof")
            if not act["ab_control_test_plan"]:
                missing_fields.append(f"{act['action_id']}.ab_control_test_plan")
            if not act["four_dim"]["complete"]:
                missing_fields.append(f"{act['action_id']}.four_dim_action")

    if ready_actions and review_res.get("state") == ev_state.EVIDENCE_SUPPORTED:
        st_rec = ev_state.build_state_record(
            ev_state.SAMPLING_REVIEW,
            reason=(
                f"{len(ready_actions)} 项四维打样动作已配齐主图/满载可见证据与原版对照实测方案，"
                f"可进入打样待审（sampling_review）；五维去重合并 {len(merged_duplicates)} 项。注意：仍未批准大货"
            ),
            missing_fields=missing_fields,
            next_actions=["下发打样任务单，执行原版 vs 改版对照实测并录入闸口 A/B 验收记录"],
        )
    else:
        st_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason=(
                f"尚无满足四维打样与双要件的动作可进入打样待审（就绪={len(ready_actions)}，"
                f"空泛词拦截={len(vague_intercepted)}，去重合并={len(merged_duplicates)}）"
            ),
            missing_fields=missing_fields,
            next_actions=["补齐四维打样动作参数、主图/满载可见证据及原版 vs 改版对照实测方案"],
        )

    weight_hints = [
        hints_map[k]
        for k in ("weight_pain_severity", "weight_supply_gap", "weight_visual_proof",
                  "weight_cost_feasibility", "weight_tooling_speed")
        if k in hints_map
    ]

    return {
        "rule_ref": "P0-3-3 (XP-16/XP-41)",
        "kept_actions": kept,
        "ready_actions": ready_actions,
        "vague_intercepted": vague_intercepted,
        "dedup_report": {
            "dimensions": [{"key": k, "label": lbl} for k, lbl in DEDUP_DIMENSIONS],
            "input_count": len(raw_actions),
            "kept_count": len(kept),
            "merged_count": len(merged_duplicates),
            "merged_duplicates": merged_duplicates,
        },
        "weight_hints": weight_hints,
        "sampling_brief_ready": len(ready_actions) > 0,
        **st_rec,
    }


# ---------------- P0-3-4：痛点→规格书→BOM→PRD→分档利润可追溯链 ----------------

def evaluate_traceability_prd(
    payload: Dict[str, Any],
    review_res: Dict[str, Any],
    actions_res: Dict[str, Any],
) -> Dict[str, Any]:
    """P0-3-4（XP-27 / XP-34）：打通可追溯链 + 工艺分层 + 跨表配置版本锁。"""
    pain_by_id = {p["pain_id"]: p for p in (review_res.get("pain_points") or [])}
    action_by_id = {a["action_id"]: a for a in (actions_res.get("kept_actions") or [])}

    raw_chains = [c for c in (payload.get("traceability_chain") or []) if isinstance(c, dict)]
    if not raw_chains:
        # 自动基于就绪动作构建基础可追溯链
        for act in actions_res.get("kept_actions") or []:
            linked_p = pain_by_id.get(act.get("pain_id") or "")
            raw_chains.append({
                "pain_id": act.get("pain_id"),
                "action_id": act.get("action_id"),
                "comp_asins": (linked_p or {}).get("affected_asins") or [],
                "design_change": act.get("title"),
                "spec_item": (act.get("four_dim") or {}).get("form_action"),
                "bom_part": {
                    "part_name": (act.get("four_dim") or {}).get("part_role"),
                    "material": (act.get("four_dim") or {}).get("material_process"),
                    "tolerance": (act.get("four_dim") or {}).get("failure_boundary"),
                },
                "process_tier": "minor_mod",
            })

    prd_in = payload.get("prd_sections") if isinstance(payload.get("prd_sections"), dict) else {}
    ontology = review_res.get("ontology") or {}
    prd_sections = {
        "overview": prd_in.get("overview") or {
            "product_identity": ontology.get("product_identity"),
            "core_task": ontology.get("core_task"),
            "target_user": ontology.get("target_user"),
            "usage_scene": ontology.get("usage_scene"),
        },
        "id_cmf_dims": prd_in.get("id_cmf_dims") or {},
        "functions": prd_in.get("functions") or [
            a["title"] for a in (actions_res.get("ready_actions") or [])
        ],
        "cert_patents": prd_in.get("cert_patents") or {},
        "packaging_bom": prd_in.get("packaging_bom") or {},
    }

    chains: List[Dict[str, Any]] = []
    tier_counts: Dict[str, int] = {k: 0 for k in PROCESS_TIERS}
    broken_links: List[str] = []

    for idx, item in enumerate(raw_chains, 1):
        pid = str(item.get("pain_id") or "").strip() or None
        aid = str(item.get("action_id") or "").strip() or None
        comp_asins = _clean_list(item.get("comp_asins"))
        if not comp_asins and pid and pid in pain_by_id:
            comp_asins = list(pain_by_id[pid].get("affected_asins") or [])
        design_change = str(item.get("design_change") or (action_by_id.get(aid or "") or {}).get("title") or "").strip()
        spec_item = str(item.get("spec_item") or "").strip()
        bom_raw = item.get("bom_part") if isinstance(item.get("bom_part"), dict) else {}
        bom_part = {
            "part_name": str(bom_raw.get("part_name") or "").strip() or None,
            "material": str(bom_raw.get("material") or "").strip() or None,
            "tolerance": str(bom_raw.get("tolerance") or "").strip() or None,
            "unit_cost_delta_cny": _to_float(bom_raw.get("unit_cost_delta_cny")),
        }
        tier = str(item.get("process_tier") or "minor_mod").strip().lower()
        if tier not in PROCESS_TIERS:
            tier = "minor_mod"
        tier_counts[tier] += 1

        complete = bool(pid and design_change and spec_item and bom_part["part_name"] and bom_part["material"])
        if not complete:
            broken_links.append(f"TRACE-{idx:02d}")
        chains.append({
            "trace_id": f"TRACE-{idx:02d}",
            "pain_id": pid,
            "action_id": aid,
            "comp_asins": comp_asins,
            "design_change": design_change or None,
            "spec_item": spec_item or None,
            "bom_part": bom_part,
            "process_tier": tier,
            "process_tier_label": PROCESS_TIER_LABELS[tier],
            "complete": complete,
        })

    # 版本锁与跨表配置一致性检查（规格 / BOM / 利润表）
    vlock_in = payload.get("version_lock") if isinstance(payload.get("version_lock"), dict) else {}
    config_ver = str(vlock_in.get("config_version") or "v1").strip()
    locked_price = _to_float(vlock_in.get("target_price_usd"))
    locked_pkg = str(vlock_in.get("package_spec_version") or "").strip() or None

    tables = vlock_in.get("cross_table_configs") if isinstance(vlock_in.get("cross_table_configs"), dict) else {}
    mismatches: List[str] = []
    if tables:
        ver_vals = {
            tname: str(tcfg.get("config_version")).strip()
            for tname, tcfg in tables.items()
            if isinstance(tcfg, dict) and tcfg.get("config_version") not in (None, "")
        }
        if len(set(ver_vals.values())) > 1:
            mismatches.append(f"跨表配置版本不一致：{ver_vals}")
        price_vals = {
            tname: _to_float(tcfg.get("target_price_usd"))
            for tname, tcfg in tables.items()
            if isinstance(tcfg, dict) and _to_float(tcfg.get("target_price_usd")) is not None
        }
        if len(set(round(v, 2) for v in price_vals.values() if v is not None)) > 1:
            mismatches.append(f"跨表锁定售价不一致：{price_vals}")
        pkg_vals = {
            tname: str(tcfg.get("package_spec_version")).strip()
            for tname, tcfg in tables.items()
            if isinstance(tcfg, dict) and str(tcfg.get("package_spec_version") or "").strip()
        }
        if len(set(pkg_vals.values())) > 1:
            mismatches.append(f"跨表包规版本不一致：{pkg_vals}")

    version_lock = {
        "config_version": config_ver,
        "target_price_usd": locked_price,
        "package_spec_version": locked_pkg,
        "cross_table_mismatch": len(mismatches) > 0,
        "mismatches": mismatches,
    }

    if mismatches:
        st_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_CONFLICT,
            reason="规格/BOM/利润跨表配置或包规版本冲突：" + "；".join(mismatches),
            missing_fields=["aligned_config_version"],
            next_actions=["先统一配置版本、锁定售价与实测包规版本后再重算利润与打样规格"],
        )
    elif chains and not broken_links:
        st_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_SUPPORTED,
            reason=f"已建立 {len(chains)} 条痛点→规格书→BOM→PRD 完整可追溯链，配置版本 {config_ver} 一致",
            next_actions=["将 PRD 与 BOM 清单同步至工厂打样与合规/成本校验"],
        )
    else:
        st_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason=f"可追溯链尚不完整（共 {len(chains)} 条，待补 {len(broken_links)} 条）",
            missing_fields=["traceability_bom_spec"] if (broken_links or not chains) else [],
            next_actions=["补齐每条改动的规格项、BOM 材质与公差要求"],
        )

    return {
        "rule_ref": "P0-3-4 (XP-27/XP-34)",
        "traceability_chain": chains,
        "process_tier_summary": tier_counts,
        "prd_sections": prd_sections,
        "version_lock": version_lock,
        **st_rec,
    }


def evaluate_micro_innovation(payload: Dict[str, Any]) -> Dict[str, Any]:
    """组合执行 P0-3-1 至 P0-3-4。"""
    site = str(payload.get("site") or "US").upper()
    category = str(payload.get("category") or "general").strip()
    hints = default_p0_3_hints(site=site, category=category, overrides=payload.get("hints_override"))

    review_res = evaluate_review_dual_denom(payload, hints=hints)
    gap_res = evaluate_gap_matrix(payload, review_res)
    actions_res = evaluate_sampling_actions(payload, review_res, gap_res, hints=hints)
    trace_res = evaluate_traceability_prd(payload, review_res, actions_res)

    # 综合微创新状态（不含双闸口/P75/合规硬门，硬门在 sampling_prd.py 叠加）
    if trace_res.get("state") == ev_state.EVIDENCE_CONFLICT:
        state_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_CONFLICT,
            reason=trace_res.get("reason") or "跨表配置版本冲突",
            missing_fields=trace_res.get("missing_fields") or [],
            next_actions=trace_res.get("next_actions") or [],
        )
    elif actions_res.get("state") == ev_state.SAMPLING_REVIEW:
        state_rec = ev_state.build_state_record(
            ev_state.SAMPLING_REVIEW,
            reason=actions_res.get("reason") or "已具备打样待审条件",
            missing_fields=list(dict.fromkeys((review_res.get("missing_fields") or []) + (actions_res.get("missing_fields") or []))),
            next_actions=actions_res.get("next_actions") or [],
        )
    elif review_res.get("state") == ev_state.EVIDENCE_SUPPORTED and gap_res.get("state") == ev_state.EVIDENCE_SUPPORTED:
        state_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_SUPPORTED,
            reason="评论双分母与直接竞品供给空位已成立，待补齐四维打样任务单双要件进入打样待审",
            missing_fields=actions_res.get("missing_fields") or [],
            next_actions=actions_res.get("next_actions") or [],
        )
    else:
        combined_missing = list(dict.fromkeys(
            (review_res.get("missing_fields") or [])
            + (gap_res.get("missing_fields") or [])
            + (actions_res.get("missing_fields") or [])
        ))
        state_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason=review_res.get("reason") if review_res.get("state") != ev_state.EVIDENCE_SUPPORTED else (
                gap_res.get("reason") if gap_res.get("state") != ev_state.EVIDENCE_SUPPORTED else actions_res.get("reason")
            ),
            missing_fields=combined_missing,
            next_actions=list(dict.fromkeys(
                (review_res.get("next_actions") or [])
                + (gap_res.get("next_actions") or [])
            ))[:4],
        )

    return {
        "site": site,
        "category": category,
        "review_dual_denom": review_res,
        "gap_matrix": gap_res,
        "sampling_actions": actions_res,
        "traceability_prd": trace_res,
        "hints": list(hints.values()),
        **state_rec,
    }
