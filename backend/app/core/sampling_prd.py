# -*- coding: utf-8 -*-
"""P0-3-5 至 P0-3-8 纯计算核心：独立双闸口、产品 CT + 7 维缺证护栏、包装厚度×P75 红灯、五维合规尺子与总装评估。

纯计算、零网络、零外部依赖，复用 backend/app/core/evidence_state.py 的 7 态统一状态机。
覆盖规则：
- P0-3-5（XP-33）：闸口 A（样品体验与6类缺陷台账，任一 unacceptable 一票否决严禁冲抵）+ 闸口 B（供应商交付）+ 大货放行锁
- P0-3-6（XP-49）：产品 CT（来源层级/禁用边界/展开与包规分离/0值不补零/尺寸冲突）+ 7 维供应商缺证禁打总分
- P0-3-7（XP-50 / XP-40）：成本输入来源分层、禁把零假设当免费、包装厚度/大号标准件边界(<10%预警)反推采购上限、P75红灯拦截
- P0-3-8（XP-51）：合规尺子五维并列 + 四色灯 + 官方库报错/未反搜禁标无风险 + fix_required / veto 门禁
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.core import evidence_state as ev_state
from app.core import micro_innovation as mi_mod

# ---------------- 常量定义 ----------------

DEFECT_CATEGORIES: Tuple[Tuple[str, str], ...] = (
    ("appearance", "外观"),
    ("experience", "体验"),
    ("design", "设计"),
    ("process", "工艺"),
    ("function", "功能"),
    ("customization", "定制"),
)
_DEFECT_CAT_MAP: Dict[str, str] = {
    **{k: k for k, _ in DEFECT_CATEGORIES},
    **{zh: k for k, zh in DEFECT_CATEGORIES},
}

DEFECT_SEVERITIES = ("unacceptable", "temp_acceptable", "acceptable")

CT_SOURCE_TIERS = ("image_labeled", "page_text", "user_confirmed", "image_inferred", "unknown")

COST_SOURCE_TIERS = ("actual", "page", "scenario", "missing")

SUPPLIER_REQUIRED_PROOFS: Tuple[Tuple[str, str], ...] = (
    ("business_license", "营业执照与源头工厂核验"),
    ("target_sku_tax_quote", "目标 SKU 含税阶梯报价（按 MOQ 分档）"),
    ("sample_qc", "寄样质检与实测记录"),
    ("lead_time_confirmed", "大货排产与交期书面确认"),
    ("ip_image_ownership", "图片/外观专利权属与无侵权承诺"),
)

COMPLIANCE_5D: Tuple[Tuple[str, str], ...] = (
    ("trademark", "商标"),
    ("design_patent", "外观专利"),
    ("utility_patent", "发明专利"),
    ("image_ownership", "图片权属"),
    ("compliance_claims_access", "合规声明与类目准入"),
)
TRAFFIC_LIGHTS = ("red", "orange", "yellow", "white", "green")

# 美国站大号标准件（Large Standard）外箱尺寸参考边界（cm）：18 x 14 x 8 inch
US_LARGE_STANDARD_LIMIT_CM: Tuple[float, float, float] = (45.72, 35.56, 20.32)
US_SMALL_STANDARD_THICKNESS_CM: float = 1.905  # 0.75 inch


def _to_float(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        n = float(v)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _to_int(v: Any) -> Optional[int]:
    n = _to_float(v)
    return int(round(n)) if n is not None else None


def _clean_list(items: Any) -> List[str]:
    if not items:
        return []
    if isinstance(items, str):
        return [x.strip() for x in items.replace("；", ",").replace("，", ",").split(",") if x.strip()]
    return [str(x).strip() for x in items if str(x).strip()]


def _sanitize_dim(val: Any) -> Tuple[Optional[float], bool]:
    """接口报错或长宽高返回 0 一律记 None，绝不补零。返回 (值或None, 是否触发0值清洗)。"""
    n = _to_float(val)
    if n is None:
        return None, False
    if n <= 0:
        return None, True
    return round(n, 2), False


# ---------------- P0-3-5：独立双闸口与缺陷台账（XP-33） ----------------

def evaluate_gate_a_sample_experience(gate_a_in: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """闸口 A（样品体验与 6 类缺陷台账）：任一未关闭 unacceptable 或关键宣称缺实测报告直接 FAIL，严禁通过率冲抵。"""
    raw = gate_a_in if isinstance(gate_a_in, dict) else {}
    sample_received = bool(raw.get("sample_received", False))
    raw_defects = [d for d in (raw.get("defects") or []) if isinstance(d, dict)]
    raw_ab = [t for t in (raw.get("pain_ab_tests") or []) if isinstance(t, dict)]
    raw_keep = [k for k in (raw.get("high_star_retention_checks") or []) if isinstance(k, dict)]
    raw_claims = [c for c in (raw.get("key_claim_test_reports") or []) if isinstance(c, dict)]

    defects: List[Dict[str, Any]] = []
    unclosed_unacceptable: List[Dict[str, Any]] = []
    temp_acceptable_open: List[Dict[str, Any]] = []
    category_counts: Dict[str, int] = {k: 0 for k, _ in DEFECT_CATEGORIES}

    for idx, d in enumerate(raw_defects, 1):
        cat_raw = str(d.get("category") or "experience").strip()
        cat_key = _DEFECT_CAT_MAP.get(cat_raw, "experience")
        cat_label = dict(DEFECT_CATEGORIES).get(cat_key, "体验")
        sev = str(d.get("severity") or "acceptable").strip().lower()
        if sev not in DEFECT_SEVERITIES:
            sev = "temp_acceptable"
        status = str(d.get("status") or "open").strip().lower()
        if status not in ("open", "rework", "closed"):
            status = "open"
        row = {
            "defect_id": str(d.get("defect_id") or f"DEF-{idx:02d}"),
            "category": cat_key,
            "category_label": cat_label,
            "severity": sev,
            "status": status,
            "description": str(d.get("description") or "").strip(),
            "remediation": str(d.get("remediation") or "").strip(),
            "evidence_ref": str(d.get("evidence_ref") or "").strip() or None,
        }
        defects.append(row)
        category_counts[cat_key] += 1
        if sev == "unacceptable" and status != "closed":
            unclosed_unacceptable.append(row)
        elif sev == "temp_acceptable" and status != "closed":
            temp_acceptable_open.append(row)

    # 统计总表通过率（仅作展示，严禁用来冲抵 unacceptable 一票否决）
    explicit_total = _to_int(raw.get("total_check_items"))
    explicit_passed = _to_int(raw.get("passed_check_items"))
    check_total = explicit_total if explicit_total is not None else (len(raw_ab) + len(raw_keep) + len(raw_claims) + len(defects))
    if explicit_passed is not None:
        check_passed = explicit_passed
    else:
        check_passed = (
            sum(1 for t in raw_ab if t.get("passed") is True)
            + sum(1 for k in raw_keep if k.get("preserved") is True)
            + sum(1 for c in raw_claims if c.get("has_report") is True and c.get("passed") is True)
            + sum(1 for d in defects if d["severity"] == "acceptable" or d["status"] == "closed")
        )
    overall_pass_rate = round(check_passed / check_total, 4) if check_total and check_total > 0 else None

    veto_reasons: List[str] = []
    pending_reasons: List[str] = []

    if unclosed_unacceptable:
        for u in unclosed_unacceptable:
            veto_reasons.append(
                f"存在未关闭不可接受缺陷 [{u['defect_id']}·{u['category_label']}]：{u['description'] or '未说明'}（严禁用总表通过率冲抵）"
            )

    missing_claim_reports = [
        c for c in raw_claims
        if not c.get("has_report") or c.get("passed") is False
    ]
    for mc in missing_claim_reports:
        claim_name = str(mc.get("claim") or "关键宣称").strip()
        if mc.get("passed") is False:
            veto_reasons.append(f"关键宣称实测不通过：{claim_name}")
        else:
            veto_reasons.append(f"关键宣称缺少实测报告：{claim_name}")

    failed_ab = [t for t in raw_ab if t.get("passed") is False]
    for ft in failed_ab:
        veto_reasons.append(f"痛点对照实测未通过：{ft.get('pain_id') or ft.get('item') or '未命名'}")

    broken_high_star = [k for k in raw_keep if k.get("preserved") is False]
    for bk in broken_high_star:
        veto_reasons.append(f"5星不可破坏核心价值被破坏：{bk.get('value') or bk.get('item') or '未命名'}")

    if not sample_received and not defects and not raw_ab and not raw_claims:
        pending_reasons.append("尚未收样并完成样品体验验收")
    else:
        if not raw_ab:
            pending_reasons.append("缺少原版 vs 改版痛点对照实测记录")
        elif any(t.get("passed") is None for t in raw_ab):
            pending_reasons.append("仍有痛点对照实测未出结论")
        if not raw_keep:
            pending_reasons.append("缺少高星保留项核验记录")
        elif any(k.get("preserved") is None for k in raw_keep):
            pending_reasons.append("仍有高星保留项未完成核验")

    if veto_reasons:
        status = "FAIL"
        state = ev_state.HARD_GATE_PAUSED
        reason = "闸口 A（样品体验）一票否决：" + "；".join(veto_reasons)
    elif pending_reasons:
        status = "PENDING"
        state = ev_state.PENDING_VERIFICATION
        reason = "闸口 A（样品体验）待补验：" + "；".join(pending_reasons)
    else:
        status = "PASS"
        state = ev_state.EVIDENCE_SUPPORTED
        reason = f"闸口 A（样品体验）通过：0 条未关闭不可接受缺陷，痛点对照与高星保留项均核验通过"

    return {
        "gate": "gate_a_sample_experience",
        "label": "闸口 A · 样品体验与缺陷台账",
        "status": status,
        "state": state,
        "state_label": ev_state.STATE_LABELS[state],
        "reason": reason,
        "sample_received": sample_received,
        "overall_pass_rate": overall_pass_rate,
        "overall_pass_rate_pct": round(overall_pass_rate * 100, 1) if overall_pass_rate is not None else None,
        "veto_triggered": bool(veto_reasons),
        "veto_reasons": veto_reasons,
        "pending_reasons": pending_reasons,
        "category_counts": category_counts,
        "unclosed_unacceptable_count": len(unclosed_unacceptable),
        "temp_acceptable_open_count": len(temp_acceptable_open),
        "defects": defects,
        "pain_ab_tests": raw_ab,
        "high_star_retention_checks": raw_keep,
        "key_claim_test_reports": raw_claims,
    }


def evaluate_gate_b_supplier_delivery(gate_b_in: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """闸口 B（供应商交付）：验厂、1–5 级、公/私模、含税阶梯报价对比目标价、验货不良率、交期、账期与 IQC/QC。"""
    raw = gate_b_in if isinstance(gate_b_in, dict) else {}
    factory_audit = raw.get("factory_audit_passed")  # True / False / None
    supplier_grade = _to_int(raw.get("supplier_grade"))  # 1(最佳)..5(高风险) 或 1..5星，按 grade_scale 解释
    # 默认约定：1–5 级（1=S/优选级 ... 3=合格级，4–5=淘汰/高风险；若传 grade_higher_is_better=True 则 1–2 为不合格）
    higher_is_better = bool(raw.get("grade_higher_is_better", False))
    mold_type = str(raw.get("mold_type") or "").strip().lower() or None  # public / private / shared
    mold_ownership_clear = raw.get("mold_ownership_clear")
    quote_cny = _to_float(raw.get("tax_included_tiered_quote_cny"))
    target_cny = _to_float(raw.get("target_ex_factory_cny"))
    defect_rate_pct = _to_float(raw.get("inspection_defect_rate_pct"))
    max_defect_rate_pct = _to_float(raw.get("max_defect_rate_pct"))
    if max_defect_rate_pct is None:
        max_defect_rate_pct = 2.0
    lead_time_days = _to_int(raw.get("lead_time_days"))
    max_lead_time_days = _to_int(raw.get("max_lead_time_days")) or 45
    payment_terms = str(raw.get("payment_terms") or "").strip() or None
    iqc_qc_ready = raw.get("iqc_qc_ready")

    fail_reasons: List[str] = []
    pending_reasons: List[str] = []

    if factory_audit is False:
        fail_reasons.append("验厂未通过")
    elif factory_audit is None:
        pending_reasons.append("缺少验厂结论")

    if supplier_grade is None:
        pending_reasons.append("缺少供应商 1–5 级评定")
    else:
        grade_bad = (supplier_grade <= 2) if higher_is_better else (supplier_grade >= 4)
        if grade_bad:
            fail_reasons.append(f"供应商分级不达标（当前 {supplier_grade} 级）")

    if not mold_type:
        pending_reasons.append("未确认公模/私模类型")
    if mold_ownership_clear is False:
        fail_reasons.append("公/私模权属不清晰或存在排他冲突")
    elif mold_ownership_clear is None:
        pending_reasons.append("未书面确认模具权属")

    if quote_cny is None:
        pending_reasons.append("缺少目标 SKU 含税阶梯报价")
    elif target_cny is not None and quote_cny > target_cny:
        fail_reasons.append(f"含税报价 ¥{quote_cny:g} 高于目标出厂上限 ¥{target_cny:g}")

    if defect_rate_pct is None:
        pending_reasons.append("缺少验货不良率实测")
    elif defect_rate_pct > max_defect_rate_pct:
        fail_reasons.append(f"验货不良率 {defect_rate_pct:.2f}% 超过上限 {max_defect_rate_pct:.2f}%")

    if lead_time_days is None:
        pending_reasons.append("缺少书面交期确认")
    elif lead_time_days > max_lead_time_days:
        fail_reasons.append(f"交期 {lead_time_days} 天超过上限 {max_lead_time_days} 天")

    if not payment_terms:
        pending_reasons.append("缺少账期与付款条款确认")

    if iqc_qc_ready is False:
        fail_reasons.append("IQC/QC 检验标准未通过或工厂拒绝配合")
    elif iqc_qc_ready is None:
        pending_reasons.append("缺少 IQC/QC 检验方案确认")

    if fail_reasons:
        status = "FAIL"
        state = ev_state.HARD_GATE_PAUSED
        reason = "闸口 B（供应商交付）硬门未通过：" + "；".join(fail_reasons)
    elif pending_reasons:
        status = "PENDING"
        state = ev_state.PENDING_VERIFICATION
        reason = "闸口 B（供应商交付）待补齐：" + "；".join(pending_reasons)
    else:
        status = "PASS"
        state = ev_state.EVIDENCE_SUPPORTED
        reason = f"闸口 B（供应商交付）通过：报价 ¥{quote_cny:g}、交期 {lead_time_days} 天、不良率 {defect_rate_pct:.2f}%"

    return {
        "gate": "gate_b_supplier_delivery",
        "label": "闸口 B · 供应商交付与品控",
        "status": status,
        "state": state,
        "state_label": ev_state.STATE_LABELS[state],
        "reason": reason,
        "factory_audit_passed": factory_audit,
        "supplier_grade": supplier_grade,
        "mold_type": mold_type,
        "mold_ownership_clear": mold_ownership_clear,
        "tax_included_tiered_quote_cny": quote_cny,
        "target_ex_factory_cny": target_cny,
        "inspection_defect_rate_pct": defect_rate_pct,
        "max_defect_rate_pct": max_defect_rate_pct,
        "lead_time_days": lead_time_days,
        "max_lead_time_days": max_lead_time_days,
        "payment_terms": payment_terms,
        "iqc_qc_ready": iqc_qc_ready,
        "fail_reasons": fail_reasons,
        "pending_reasons": pending_reasons,
    }


# ---------------- P0-3-6：产品 CT + 7 维供应商「缺证不打综合分」（XP-49） ----------------

def evaluate_product_ct(ct_in: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """产品 CT（是什么/不是什么）：来源层级标注、未知字段禁入文案、展开/包规分离、0值不补零、尺寸冲突标 evidence_conflict。"""
    raw = ct_in if isinstance(ct_in, dict) else {}
    fields_in = raw.get("attributes") if isinstance(raw.get("attributes"), list) else []
    normalized_attrs: List[Dict[str, Any]] = []
    unknown_blocked: List[str] = []

    for item in fields_in:
        if not isinstance(item, dict):
            continue
        name = str(item.get("field") or item.get("name") or "").strip()
        if not name:
            continue
        val = item.get("value")
        tier = str(item.get("source_tier") or "unknown").strip().lower()
        if tier not in CT_SOURCE_TIERS:
            tier = "unknown"
        if val in (None, "", "unknown", "未知"):
            tier = "unknown"
            val = None
        copy_allowed = tier in ("image_labeled", "page_text", "user_confirmed") and val is not None
        if tier == "unknown":
            unknown_blocked.append(name)
        normalized_attrs.append({
            "field": name,
            "value": val,
            "source_tier": tier,
            "copy_allowed": copy_allowed,
            "note": "未知字段禁止写入文案与主图" if tier == "unknown" else (
                "仅图推断，需实测/确认后再上主图" if tier == "image_inferred" else "可核验来源"
            ),
        })

    # 展开尺寸 vs 折叠包规分离 + 0 值清洗
    exp_in = raw.get("expanded_dims_cm") if isinstance(raw.get("expanded_dims_cm"), dict) else {}
    pkg_in = raw.get("folded_package_dims_cm") if isinstance(raw.get("folded_package_dims_cm"), dict) else {}
    zero_sanitized = False

    def _clean_dim_dict(d: Dict[str, Any]) -> Dict[str, Optional[float]]:
        nonlocal zero_sanitized
        out: Dict[str, Optional[float]] = {}
        for axis in ("length", "width", "height"):
            v, was_zero = _sanitize_dim(d.get(axis))
            if was_zero:
                zero_sanitized = True
            out[axis] = v
        return out

    expanded_dims = _clean_dim_dict(exp_in)
    folded_dims = _clean_dim_dict(pkg_in)
    if raw.get("api_dim_error"):
        expanded_dims = {"length": None, "width": None, "height": None}
        folded_dims = {"length": None, "width": None, "height": None}

    # 冲突检测：1) 显式多来源尺寸声明冲突（如 43cm vs 45cm）；2) 折叠包规某边反而大于展开对应最大边（超出合理包材余量）
    dim_conflicts: List[str] = []
    for rec in (raw.get("dimension_sources") or []):
        if isinstance(rec, dict) and rec.get("conflict"):
            dim_conflicts.append(str(rec.get("note") or f"尺寸来源冲突：{rec}"))

    src_vals = [
        _to_float(rec.get("length_cm") or rec.get("value_cm"))
        for rec in (raw.get("dimension_sources") or [])
        if isinstance(rec, dict) and _to_float(rec.get("length_cm") or rec.get("value_cm")) is not None
    ]
    if len(src_vals) >= 2 and (max(src_vals) - min(src_vals)) >= 1.5:
        dim_conflicts.append(
            f"不同来源标注主边尺寸冲突：{min(src_vals):g}cm vs {max(src_vals):g}cm（差值 {max(src_vals)-min(src_vals):g}cm），需实测复核"
        )

    exp_nums = sorted([v for v in expanded_dims.values() if v is not None], reverse=True)
    pkg_nums = sorted([v for v in folded_dims.values() if v is not None], reverse=True)
    if len(exp_nums) == 3 and len(pkg_nums) == 3:
        # 若折叠包规最长边比展开最长边大 3cm 以上，标为展开与包规冲突
        if pkg_nums[0] - exp_nums[0] > 3.0:
            dim_conflicts.append(
                f"折叠包规最长边（{pkg_nums[0]}cm）明显大于展开尺寸（{exp_nums[0]}cm），存在展开/包规混淆冲突"
            )
    if raw.get("expanded_vs_package_conflict_note"):
        dim_conflicts.append(str(raw["expanded_vs_package_conflict_note"]).strip())

    # 价格分离：页面串价 vs 目标 SKU 阶梯价
    page_mixed_price = _to_float(raw.get("page_mixed_price_cny"))
    target_quotes = [q for q in (raw.get("target_sku_tiered_quotes") or []) if isinstance(q, dict)]

    is_what = _clean_list(raw.get("is_what"))
    is_not_what = _clean_list(raw.get("is_not_what"))

    missing: List[str] = []
    if not is_what:
        missing.append("product_ct.is_what")
    if not is_not_what:
        missing.append("product_ct.is_not_what")
    if any(v is None for v in folded_dims.values()):
        missing.append("product_ct.folded_package_dims_cm")
    if not target_quotes:
        missing.append("product_ct.target_sku_tiered_quotes")

    if dim_conflicts:
        st_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_CONFLICT,
            reason="产品 CT 存在尺寸/包规冲突：" + "；".join(dim_conflicts),
            missing_fields=missing,
            next_actions=["向工厂索取实测展开尺寸与单品折后外箱尺寸照片（带标尺）"],
        )
    elif not missing:
        st_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_SUPPORTED,
            reason="产品 CT 是什么/不是什么、展开与包规及目标 SKU 阶梯价均已分离核实",
        )
    else:
        st_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason=f"产品 CT 尚缺 {len(missing)} 项关键核实字段（未知字段 {len(unknown_blocked)} 项已禁止进入文案与主图）",
            missing_fields=missing,
            next_actions=["补齐折叠包规实测尺寸与目标 SKU 含税阶梯报价，严禁拿页面串价入账"],
        )

    return {
        "rule_ref": "P0-3-6 (XP-49)",
        "is_what": is_what,
        "is_not_what": is_not_what,
        "attributes": normalized_attrs,
        "unknown_fields_blocked_from_copy": unknown_blocked,
        "expanded_dims_cm": expanded_dims,
        "folded_package_dims_cm": folded_dims,
        "zero_dims_sanitized": zero_sanitized,
        "dims_conflict": len(dim_conflicts) > 0,
        "dim_conflicts": list(dict.fromkeys(dim_conflicts)),
        "page_mixed_price_cny": page_mixed_price,
        "target_sku_tiered_quotes": target_quotes,
        **st_rec,
    }


def evaluate_supplier_7d(suppliers_in: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    """货源 7 维评估「缺证不打综合分」护栏（XP-49）。"""
    raw_list = [s for s in (suppliers_in or []) if isinstance(s, dict)]
    evaluated: List[Dict[str, Any]] = []
    all_checklist: List[str] = []

    for idx, sup in enumerate(raw_list, 1):
        sid = str(sup.get("supplier_id") or sup.get("offer_id") or f"SUP-{idx:02d}").strip()
        name = str(sup.get("name") or sup.get("supplier") or sup.get("company") or f"候选供应商 {idx}").strip()
        proofs_in = sup.get("proofs") if isinstance(sup.get("proofs"), dict) else {}
        proofs_status: Dict[str, bool] = {}
        missing_proofs: List[str] = []
        checklist: List[str] = []
        for pkey, plabel in SUPPLIER_REQUIRED_PROOFS:
            ok = bool(proofs_in.get(pkey) if pkey in proofs_in else sup.get(pkey))
            proofs_status[pkey] = ok
            if not ok:
                missing_proofs.append(pkey)
                checklist.append(f"请向「{name}」索取/核实：{plabel}")

        dim_scores_in = sup.get("dimension_scores") if isinstance(sup.get("dimension_scores"), dict) else {}
        valid_dim_scores = [
            _to_float(v) for v in dim_scores_in.values()
            if _to_float(v) is not None and 1.0 <= float(v) <= 5.0
        ]
        # 严格护栏：5 项硬证任一缺失 OR 7 维评分未齐 → scores_complete=False 且 composite_score=None
        scores_complete = (len(missing_proofs) == 0) and (len(valid_dim_scores) >= 7)
        composite_score = round(sum(valid_dim_scores[:7]) / 7.0, 2) if scores_complete else None
        all_checklist.extend(checklist)

        evaluated.append({
            "supplier_id": sid,
            "name": name,
            "proofs": proofs_status,
            "missing_proofs": missing_proofs,
            "dimension_scores": dim_scores_in,
            "scores_complete": scores_complete,
            "composite_score": composite_score,
            "score_blocked_reason": (
                None if scores_complete else "缺少关键资质/阶梯报价/寄样/交期或权属实证，按护栏严禁强算 7 维综合总分"
            ),
            "confirmation_checklist": checklist,
        })

    complete_count = sum(1 for x in evaluated if x["scores_complete"])
    if not evaluated:
        st_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason="尚未录入候选供应商 7 维核实记录",
            missing_fields=["supplier_7d_candidates"],
            next_actions=["至少筛出 3 家同形态 1688 工厂并逐项核实 5 类硬证"],
        )
    elif complete_count == 0:
        st_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason=f"共 {len(evaluated)} 家候选供应商均未补齐 5 类硬证（scores_complete=False），已禁止计算 7 维综合总分并生成厂家确认清单",
            missing_fields=["supplier_7d_complete_proofs"],
            next_actions=["按厂家确认清单补齐营业执照、目标 SKU 含税阶梯价、寄样质检、交期与图片/专利权属"],
        )
    else:
        st_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_SUPPORTED,
            reason=f"{complete_count}/{len(evaluated)} 家供应商已完成 7 维完整核实并可比较综合分",
        )

    return {
        "rule_ref": "P0-3-6 (XP-49)",
        "supplier_count": len(evaluated),
        "complete_count": complete_count,
        "all_scores_complete": bool(evaluated) and complete_count == len(evaluated),
        "suppliers": evaluated,
        "factory_confirmation_checklist": list(dict.fromkeys(all_checklist))[:25],
        **st_rec,
    }


# ---------------- P0-3-7：包装厚度反向寻优与 P75 红灯拦截（XP-50 / XP-40） ----------------

def evaluate_cost_p75_envelope(cost_in: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """统一成本输入分层、包装厚度边界预警(<10%)、多源 CPC 保守上沿与 P75 红灯拦截。"""
    raw = cost_in if isinstance(cost_in, dict) else {}
    cny_per_usd = _to_float(raw.get("cny_per_usd")) or 7.15
    referral_rate = _to_float(raw.get("referral_rate"))
    if referral_rate is None:
        referral_rate = 0.15
    elif referral_rate > 1.0:
        referral_rate /= 100.0
    target_margin_pct = _to_float(raw.get("target_margin_pct"))
    if target_margin_pct is None:
        target_margin_pct = 40.0
    target_margin = target_margin_pct / 100.0 if target_margin_pct > 1.0 else target_margin_pct
    return_rate = _to_float(raw.get("return_rate"))
    if return_rate is None:
        return_rate = 0.05
    elif return_rate > 1.0:
        return_rate /= 100.0
    return_disposal_usd = _to_float(raw.get("return_disposal_cost_usd")) or 0.0

    # 1) 成本输入来源审计（actual / page / scenario / missing），禁止把零假设当免费
    cost_sources_in = raw.get("input_sources") if isinstance(raw.get("input_sources"), dict) else {}
    zero_assumption_warnings: List[str] = []
    audited_inputs: Dict[str, Dict[str, Any]] = {}
    for key, label in (
        ("ex_factory_cny", "出厂采购价"),
        ("domestic_freight_cny", "国内运费"),
        ("labeling_cny", "贴标/包材加工费"),
        ("duty_rate", "进口关税率"),
        ("freight_usd", "头程运费"),
        ("fba_fee_usd", "FBA 配送费"),
        ("return_disposal_cost_usd", "中大件/易损件退货处置费"),
    ):
        val = _to_float(raw.get(key))
        src = str(cost_sources_in.get(key) or ("missing" if val is None else "scenario")).strip().lower()
        if src not in COST_SOURCE_TIERS:
            src = "scenario"
        if val == 0 and src != "actual":
            zero_assumption_warnings.append(
                f"「{label}」当前为 0 但来源为 {src}（非 actual 实测/合同），严禁当作已确认免费"
            )
        audited_inputs[key] = {"label": label, "value": val, "source": src}

    # 2) 多源 CPC 取保守上沿（绝不平均），清洗 click_90d=0 / cpo=-1
    cpc_sources_in = [c for c in (raw.get("cpc_sources") or []) if isinstance(c, dict)]
    valid_cpcs: List[float] = []
    cpc_anomalies: List[str] = []
    cleaned_cpc_rows: List[Dict[str, Any]] = []
    for row in cpc_sources_in:
        src_name = str(row.get("source") or "unknown").strip()
        cpc_val = _to_float(row.get("cpc_usd") if row.get("cpc_usd") is not None else row.get("cpc"))
        click_90d = _to_int(row.get("click_90d"))
        cpo_val = _to_float(row.get("cpo"))
        if click_90d is not None and click_90d <= 0:
            cpc_anomalies.append(f"{src_name}: click_90d=0 记为缺失，不作有效点击样本")
            click_90d = None
        if cpo_val is not None and cpo_val < 0:
            cpc_anomalies.append(f"{src_name}: CPO={cpo_val:g}（哨兵值）记为缺失")
            cpo_val = None
        if cpc_val is not None and cpc_val > 0:
            valid_cpcs.append(cpc_val)
        cleaned_cpc_rows.append({
            "source": src_name,
            "cpc_usd": cpc_val if (cpc_val is not None and cpc_val > 0) else None,
            "click_90d": click_90d,
            "cpo": cpo_val,
        })
    if not valid_cpcs and _to_float(raw.get("cpc_usd")) is not None and float(raw["cpc_usd"]) > 0:
        valid_cpcs.append(float(raw["cpc_usd"]))
    conservative_cpc_usd = round(max(valid_cpcs), 2) if valid_cpcs else None

    # 3) 包装厚度与大号标准件边界检查（距边界 <10% 预警）+ 反向求解各价位采购上限
    scenarios_in = [s for s in (raw.get("packaging_scenarios") or []) if isinstance(s, dict)]
    if not scenarios_in:
        # 构造单情景回退
        base_price = _to_float(raw.get("target_price_usd")) or _to_float(raw.get("same_form_p75_price_usd"))
        if base_price is not None:
            scenarios_in = [{
                "name": "当前包规基准",
                "dims_cm": raw.get("package_dims_cm") or {},
                "fba_fee_usd": _to_float(raw.get("fba_fee_usd")) or 0.0,
                "freight_usd": _to_float(raw.get("freight_usd")) or 0.0,
                "target_prices_usd": [base_price],
            }]

    boundary_warnings: List[str] = []
    solved_scenarios: List[Dict[str, Any]] = []
    for sc in scenarios_in:
        sc_name = str(sc.get("name") or "包装方案").strip()
        dims = sc.get("dims_cm") if isinstance(sc.get("dims_cm"), dict) else {}
        l_cm, _ = _sanitize_dim(dims.get("length"))
        w_cm, _ = _sanitize_dim(dims.get("width"))
        h_cm, _ = _sanitize_dim(dims.get("height") if dims.get("height") is not None else sc.get("thickness_cm"))
        sorted_dims = sorted([x for x in (l_cm, w_cm, h_cm) if x is not None], reverse=True)

        prox_flags: List[str] = []
        if len(sorted_dims) == 3:
            for idx_ax, (dim_v, lim_v, ax_lbl) in enumerate(zip(sorted_dims, US_LARGE_STANDARD_LIMIT_CM, ("最长边", "中边", "最短边/厚度"))):
                ratio = dim_v / lim_v
                if ratio > 1.0:
                    prox_flags.append(f"{sc_name} {ax_lbl} {dim_v}cm 超出大号标准件上限 {lim_v}cm（触发超大件跳档）")
                elif (1.0 - ratio) < 0.10:
                    prox_flags.append(f"{sc_name} {ax_lbl} {dim_v}cm 距大号标准件上限 {lim_v}cm 不足 10%（公差跳档预警）")
        elif h_cm is not None:
            ratio_h = h_cm / US_LARGE_STANDARD_LIMIT_CM[2]
            if ratio_h > 1.0:
                prox_flags.append(f"{sc_name} 厚度 {h_cm}cm 超出大号标准件 20.32cm 边界")
            elif (1.0 - ratio_h) < 0.10:
                prox_flags.append(f"{sc_name} 厚度 {h_cm}cm 距大号标准件 20.32cm 边界不足 10%（预警）")
        boundary_warnings.extend(prox_flags)

        fba_usd = _to_float(sc.get("fba_fee_usd"))
        if fba_usd is None:
            fba_usd = _to_float(raw.get("fba_fee_usd")) or 0.0
        freight_usd = _to_float(sc.get("freight_usd"))
        if freight_usd is None:
            freight_usd = _to_float(raw.get("freight_usd")) or 0.0
        duty_rate = _to_float(sc.get("duty_rate"))
        if duty_rate is None:
            duty_rate = _to_float(raw.get("duty_rate")) or 0.0
        if duty_rate > 1.0:
            duty_rate /= 100.0
        sc_disposal = _to_float(sc.get("return_disposal_cost_usd"))
        if sc_disposal is None:
            sc_disposal = return_disposal_usd

        prices = [_to_float(p) for p in (sc.get("target_prices_usd") or []) if _to_float(p) is not None and float(p) > 0]
        if not prices and _to_float(raw.get("target_price_usd")):
            prices = [float(raw["target_price_usd"])]

        price_tiers: List[Dict[str, Any]] = []
        for price in prices:
            referral_usd = price * referral_rate
            return_loss_usd = price * return_rate + sc_disposal
            # 广告前达到 target_margin 时的采购出厂上限（含关税折算）
            pre_ad_budget_usd = price * (1.0 - referral_rate - return_rate - target_margin) - fba_usd - freight_usd - sc_disposal
            max_ex_factory_usd = max(0.0, pre_ad_budget_usd / (1.0 + duty_rate))
            max_ex_factory_cny = round(max_ex_factory_usd * cny_per_usd, 2)

            # 若已知实际/场景出厂价，计算保本 ACOS / 最大 CPA / 保本点击 CVR
            ex_cny = _to_float(sc.get("ex_factory_cny"))
            if ex_cny is None:
                ex_cny = _to_float(raw.get("ex_factory_cny"))
            if ex_cny is not None:
                landed_usd = (ex_cny / cny_per_usd) * (1.0 + duty_rate) + freight_usd
                pre_ad_profit_usd = price - referral_usd - fba_usd - landed_usd - return_loss_usd
            else:
                pre_ad_profit_usd = price * target_margin

            breakeven_acos_pct = round((pre_ad_profit_usd / price) * 100.0, 1) if price > 0 else None
            max_cpa_usd = round(max(0.0, pre_ad_profit_usd), 2)
            breakeven_click_cvr_pct = (
                round((conservative_cpc_usd / max_cpa_usd) * 100.0, 2)
                if (conservative_cpc_usd is not None and max_cpa_usd > 0)
                else None
            )
            price_tiers.append({
                "target_price_usd": round(price, 2),
                "max_ex_factory_cny": max_ex_factory_cny,
                "pre_ad_profit_usd": round(pre_ad_profit_usd, 2),
                "breakeven_acos_pct": breakeven_acos_pct,
                "max_cpa_usd": max_cpa_usd,
                "breakeven_click_cvr_pct": breakeven_click_cvr_pct,
            })

        solved_scenarios.append({
            "name": sc_name,
            "dims_cm": {"length": l_cm, "width": w_cm, "height": h_cm},
            "fba_fee_usd": round(fba_usd, 2),
            "freight_usd": round(freight_usd, 2),
            "return_disposal_cost_usd": round(sc_disposal, 2),
            "boundary_warnings": prox_flags,
            "price_tiers": price_tiers,
        })

    # 4) 目标毛利反推售价 vs 同形态 P75 红灯拦截
    p75_price = _to_float(raw.get("same_form_p75_price_usd"))
    req_price = _to_float(raw.get("target_price_for_margin_usd"))
    if req_price is None:
        ex_cny = _to_float(raw.get("ex_factory_cny"))
        fba_usd = _to_float(raw.get("fba_fee_usd"))
        freight_usd = _to_float(raw.get("freight_usd")) or 0.0
        duty_rate = _to_float(raw.get("duty_rate")) or 0.0
        if duty_rate > 1.0:
            duty_rate /= 100.0
        denom = 1.0 - referral_rate - return_rate - target_margin
        if ex_cny is not None and fba_usd is not None and denom > 0.05:
            landed_usd = (ex_cny / cny_per_usd) * (1.0 + duty_rate) + freight_usd
            req_price = round((landed_usd + fba_usd + return_disposal_usd) / denom, 2)

    verified_premium = bool(raw.get("verified_strong_premium", False))
    measured_cost_cut = bool(raw.get("measured_cost_reduction_path", False))
    p75_exceeded = bool(req_price is not None and p75_price is not None and req_price > p75_price)
    p75_red_light = p75_exceeded and not (verified_premium or measured_cost_cut)

    missing_fields: List[str] = []
    if p75_price is None:
        missing_fields.append("same_form_p75_price_usd")
    if req_price is None:
        missing_fields.append("target_price_for_margin_usd")

    if p75_red_light:
        cost_gate_status = "FAIL"
        st_rec = ev_state.build_state_record(
            ev_state.HARD_GATE_PAUSED,
            reason=(
                f"成本 P75 红灯拦截：满足 {target_margin*100:g}% 毛利目标的反推售价 ${req_price:.2f} "
                f"高于同形态竞品 P75 价位 ${p75_price:.2f}，且无已验证强溢价或已实测降本路径"
            ),
            missing_fields=missing_fields,
            next_actions=[
                "通过压薄包装厚度降低 FBA/头程档位，或复核工厂阶梯降本路径",
                "若无法把反推价压至 P75 以下且无硬溢价证据，暂停立项",
            ],
        )
    elif missing_fields:
        cost_gate_status = "PENDING"
        st_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason="缺少同形态 P75 价带或毛利反推售价，暂无法完成成本红灯校验",
            missing_fields=missing_fields,
            next_actions=["补齐同形态直接竞品 P75 价位、实测包装尺寸与目标 SKU 含税报价"],
        )
    else:
        cost_gate_status = "PASS"
        st_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_SUPPORTED,
            reason=(
                f"成本边界通过：目标毛利反推价 ${req_price:.2f} ≤ 同形态 P75 ${p75_price:.2f}"
                if not p75_exceeded else
                f"反推价 ${req_price:.2f} 高于 P75 ${p75_price:.2f}，但已具备实证溢价/降本路径放行至下一道门"
            ),
            missing_fields=missing_fields,
        )

    return {
        "rule_ref": "P0-3-7 (XP-50/XP-40)",
        "cost_gate_status": cost_gate_status,
        "target_margin_pct": round(target_margin * 100.0, 1),
        "same_form_p75_price_usd": p75_price,
        "target_price_for_margin_usd": req_price,
        "p75_exceeded": p75_exceeded,
        "p75_red_light": p75_red_light,
        "verified_strong_premium": verified_premium,
        "measured_cost_reduction_path": measured_cost_cut,
        "conservative_cpc_usd": conservative_cpc_usd,
        "cpc_method": "conservative_upper_bound",
        "cpc_sources": cleaned_cpc_rows,
        "cpc_anomalies": cpc_anomalies,
        "input_source_audit": audited_inputs,
        "zero_assumption_warnings": zero_assumption_warnings,
        "boundary_warnings": list(dict.fromkeys(boundary_warnings)),
        "packaging_scenarios": solved_scenarios,
        **st_rec,
    }


# ---------------- P0-3-8：合规尺子五维初筛与 IP fix_required 门禁（XP-51） ----------------

def evaluate_compliance_5d(comp_in: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """五维并列 + 四色灯（red/orange/yellow/white，绿灯仅在完成检索确认清白时）+ fix_required / veto 门禁。"""
    raw = comp_in if isinstance(comp_in, dict) else {}
    dims_in = raw.get("dimensions") if isinstance(raw.get("dimensions"), dict) else {}

    dimensions: Dict[str, Dict[str, Any]] = {}
    required_changes: List[str] = list(_clean_list(raw.get("required_changes")))
    blacklist_terms: List[str] = list(_clean_list(raw.get("compliance_blacklist_terms")))
    red_dims: List[str] = []
    orange_dims: List[str] = []
    yellow_white_dims: List[str] = []
    missing_fields: List[str] = []

    for dkey, dlabel in COMPLIANCE_5D:
        d = dims_in.get(dkey) if isinstance(dims_in.get(dkey), dict) else {}
        light = str(d.get("light") or "white").strip().lower()
        if light not in TRAFFIC_LIGHTS:
            light = "white"
        db_error = bool(d.get("official_db_error", False))
        image_reverse_done = d.get("image_reverse_search_done")
        image_reuse_forbidden = bool(d.get("image_reuse_forbidden", False))
        summary = str(d.get("summary") or "").strip()

        # 铁律：官方库报错或未完成逐图反搜，严禁标“0 命中/无风险”(green)，必须留黄/白灯
        guardrail_note = None
        if db_error and light == "green":
            light = "white"
            guardrail_note = "官方检索库报错，严禁标无风险，已强制降为白灯（待重查）"
        if dkey in ("design_patent", "image_ownership") and image_reverse_done is False and light == "green":
            light = "yellow"
            guardrail_note = "尚未完成逐图反搜，严禁标 0 命中/无风险，已保留黄灯"
        if dkey == "image_ownership" and image_reuse_forbidden and light in ("green", "yellow", "white"):
            light = "orange"
            guardrail_note = "厂家/页面图片禁止转用，必须独立重拍（fix_required）"

        # 收集整改与黑名单词
        for ch in _clean_list(d.get("required_changes")):
            required_changes.append(ch)
        for term in _clean_list(d.get("blacklist_terms")):
            blacklist_terms.append(term)
        if image_reuse_forbidden and "必须独立实拍主副图，禁止复用 1688/竞品原图" not in required_changes:
            required_changes.append("必须独立实拍主副图，禁止复用 1688/竞品原图")

        if light == "red":
            red_dims.append(dlabel)
        elif light == "orange":
            orange_dims.append(dlabel)
        elif light in ("yellow", "white"):
            yellow_white_dims.append(dlabel)
            missing_fields.append(f"compliance.{dkey}")

        dimensions[dkey] = {
            "key": dkey,
            "label": dlabel,
            "light": light,
            "official_db_error": db_error,
            "image_reverse_search_done": image_reverse_done,
            "image_reuse_forbidden": image_reuse_forbidden,
            "summary": summary or (guardrail_note or "待完成官方库核验"),
            "guardrail_note": guardrail_note,
            "evidence_refs": _clean_list(d.get("evidence_refs")),
        }

    required_changes = list(dict.fromkeys(required_changes))
    blacklist_terms = list(dict.fromkeys(blacklist_terms))

    if red_dims:
        ip_decision = "veto"
        compliance_gate_status = "FAIL"
        st_rec = ev_state.build_state_record(
            ev_state.HARD_GATE_PAUSED,
            reason=f"合规/IP 五维红灯否决（{'、'.join(red_dims)}），直接硬门暂停并锁死大货放行",
            missing_fields=missing_fields,
            next_actions=required_changes or ["存在红灯硬性侵权/准入风险，必须彻底规避设计或放弃该款"],
        )
    elif orange_dims:
        ip_decision = "fix_required"
        compliance_gate_status = "PENDING"
        st_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason=f"合规/IP 五维触发 fix_required（{'、'.join(orange_dims)}）：允许按整改清单改型打样，但锁死大货放行",
            missing_fields=missing_fields + [f"fix_required:{','.join(orange_dims)}"],
            next_actions=required_changes or ["逐项完成外观/商标/图片重拍/准入单证整改并留存官方检索证据"],
        )
    elif yellow_white_dims:
        ip_decision = "fix_required" if required_changes else "pending"
        compliance_gate_status = "PENDING"
        st_rec = ev_state.build_state_record(
            ev_state.PENDING_VERIFICATION,
            reason=f"合规/IP 仍有 {len(yellow_white_dims)} 维待完成官方核验（{'、'.join(yellow_white_dims)}），严禁标无风险",
            missing_fields=missing_fields,
            next_actions=["完成官方商标/外观/发明专利库查询与逐图反搜后更新结论"],
        )
    else:
        ip_decision = "pass"
        compliance_gate_status = "PASS"
        st_rec = ev_state.build_state_record(
            ev_state.EVIDENCE_SUPPORTED,
            reason="合规/IP 五维初筛均已完成核验且无红/橙阻断项",
        )

    return {
        "rule_ref": "P0-3-8 (XP-51)",
        "ip_decision": ip_decision,
        "compliance_gate_status": compliance_gate_status,
        "dimensions": dimensions,
        "red_dimensions": red_dims,
        "orange_dimensions": orange_dims,
        "pending_dimensions": yellow_white_dims,
        "required_changes": required_changes,
        "compliance_blacklist_terms": blacklist_terms,
        **st_rec,
    }


# ---------------- 总装编排：P0-3 全链路评估 ----------------

def evaluate_sampling_prd(payload: Dict[str, Any]) -> Dict[str, Any]:
    """P0-3 总评估入口：串联 P0-3-1..P0-3-8，输出独立双闸口、大货锁与只读 shadow_observations。"""
    inp = dict(payload or {})
    micro = mi_mod.evaluate_micro_innovation(inp)
    gate_a = evaluate_gate_a_sample_experience(inp.get("gate_a"))
    gate_b = evaluate_gate_b_supplier_delivery(inp.get("gate_b"))
    product_ct = evaluate_product_ct(inp.get("product_ct"))
    supplier_7d = evaluate_supplier_7d(inp.get("suppliers"))
    cost_p75 = evaluate_cost_p75_envelope(inp.get("cost_p75"))
    compliance_5d = evaluate_compliance_5d(inp.get("compliance_5d"))

    # 合并合规与成本门（gate_compliance_cost）
    if cost_p75["cost_gate_status"] == "FAIL" or compliance_5d["compliance_gate_status"] == "FAIL":
        gate_cc_status = "FAIL"
    elif (
        cost_p75["cost_gate_status"] == "PASS"
        and compliance_5d["compliance_gate_status"] == "PASS"
        and compliance_5d["ip_decision"] == "pass"
    ):
        gate_cc_status = "PASS"
    else:
        gate_cc_status = "PENDING"

    bulk_po_unblocked = (
        gate_a["status"] == "PASS"
        and gate_b["status"] == "PASS"
        and gate_cc_status == "PASS"
        and not product_ct["dims_conflict"]
        and not (micro["traceability_prd"]["version_lock"].get("cross_table_mismatch"))
    )

    # 汇总硬门暂停与冲突原因
    hard_pause_reasons: List[str] = []
    if gate_a["status"] == "FAIL":
        hard_pause_reasons.append(gate_a["reason"])
    if gate_b["status"] == "FAIL":
        hard_pause_reasons.append(gate_b["reason"])
    if cost_p75["p75_red_light"]:
        hard_pause_reasons.append(cost_p75["reason"])
    if compliance_5d["ip_decision"] == "veto" or compliance_5d["compliance_gate_status"] == "FAIL":
        hard_pause_reasons.append(compliance_5d["reason"])

    conflict_reasons: List[str] = []
    if product_ct["dims_conflict"]:
        conflict_reasons.extend(product_ct["dim_conflicts"])
    if micro["traceability_prd"]["version_lock"].get("cross_table_mismatch"):
        conflict_reasons.extend(micro["traceability_prd"]["version_lock"].get("mismatches") or [])

    all_missing = list(dict.fromkeys(
        (micro.get("missing_fields") or [])
        + (product_ct.get("missing_fields") or [])
        + (supplier_7d.get("missing_fields") or [])
        + (cost_p75.get("missing_fields") or [])
        + (compliance_5d.get("missing_fields") or [])
    ))

    if hard_pause_reasons:
        overall_state = ev_state.HARD_GATE_PAUSED
        overall_reason = "触发硬门暂停：" + "；".join(hard_pause_reasons)
        next_actions = list(dict.fromkeys(
            (cost_p75.get("next_actions") or [])
            + (compliance_5d.get("next_actions") or [])
            + (gate_a.get("veto_reasons") or [])
            + (gate_b.get("fail_reasons") or [])
        ))[:6]
    elif conflict_reasons:
        overall_state = ev_state.EVIDENCE_CONFLICT
        overall_reason = "存在跨表或尺寸证据冲突：" + "；".join(conflict_reasons)
        next_actions = ["先实测统一展开尺寸、折叠包规与跨表配置版本，再推进打样与算账"]
    elif micro.get("state") == ev_state.SAMPLING_REVIEW:
        overall_state = ev_state.SAMPLING_REVIEW
        overall_reason = (
            f"{micro.get('reason')}｜双闸口状态：A={gate_a['status']}、B={gate_b['status']}、"
            f"合规与成本={gate_cc_status}（大货放行锁={'已解锁' if bulk_po_unblocked else '锁定'}）"
        )
        next_actions = list(dict.fromkeys(
            (micro.get("next_actions") or [])
            + (gate_a.get("pending_reasons") or [])
            + (gate_b.get("pending_reasons") or [])
            + (compliance_5d.get("required_changes") or [])
        ))[:6]
    elif micro.get("state") == ev_state.EVIDENCE_SUPPORTED:
        overall_state = ev_state.EVIDENCE_SUPPORTED
        overall_reason = micro.get("reason") or "已通过痛点双分母与空位验证，待补全打样任务单"
        next_actions = micro.get("next_actions") or []
    else:
        overall_state = ev_state.PENDING_VERIFICATION
        overall_reason = micro.get("reason") or "缺少关键证据，停留待验证"
        next_actions = list(dict.fromkeys(
            (micro.get("next_actions") or [])
            + (product_ct.get("next_actions") or [])
            + (supplier_7d.get("next_actions") or [])
        ))[:6]

    state_rec = ev_state.build_state_record(
        overall_state,
        reason=overall_reason,
        missing_fields=all_missing,
        next_actions=next_actions,
    )

    # 构造只读观察态（仅写入 verdict.json.shadow_observations，严禁污染主结论与规则覆蓋率）
    shadow_observations = build_p0_3_shadow_observations(
        micro=micro,
        gate_a=gate_a,
        gate_b=gate_b,
        product_ct=product_ct,
        supplier_7d=supplier_7d,
        cost_p75=cost_p75,
        compliance_5d=compliance_5d,
        overall_state=overall_state,
        overall_reason=overall_reason,
        bulk_po_unblocked=bulk_po_unblocked,
    )

    return {
        "schema_version": 1,
        "site": micro["site"],
        "category": micro["category"],
        "product_name": str(inp.get("product_name") or (micro["review_dual_denom"]["ontology"].get("product_identity")) or "").strip(),
        **state_rec,
        "bulk_po_unblocked": bulk_po_unblocked,
        "gates": {
            "gate_a_sample_experience": gate_a,
            "gate_b_supplier_delivery": gate_b,
            "gate_compliance_cost": {
                "status": gate_cc_status,
                "cost_gate_status": cost_p75["cost_gate_status"],
                "compliance_gate_status": compliance_5d["compliance_gate_status"],
                "ip_decision": compliance_5d["ip_decision"],
            },
        },
        "micro_innovation": micro,
        "product_ct": product_ct,
        "supplier_7d": supplier_7d,
        "cost_p75": cost_p75,
        "compliance_5d": compliance_5d,
        "hints": micro.get("hints") or [],
        "shadow_observations": shadow_observations,
    }


def build_p0_3_shadow_observations(
    *,
    micro: Dict[str, Any],
    gate_a: Dict[str, Any],
    gate_b: Dict[str, Any],
    product_ct: Dict[str, Any],
    supplier_7d: Dict[str, Any],
    cost_p75: Dict[str, Any],
    compliance_5d: Dict[str, Any],
    overall_state: str,
    overall_reason: str,
    bulk_po_unblocked: bool,
) -> List[Dict[str, Any]]:
    """生成写入 verdict.json.shadow_observations 的 P0-3 只读观察记录（observe_only=True）。"""
    obs: List[Dict[str, Any]] = []
    rev = micro["review_dual_denom"]
    gap = micro["gap_matrix"]
    acts = micro["sampling_actions"]

    obs.append(ev_state.build_shadow_observation(
        rule_id="OBS-P03-MICRO",
        module="p0_3_micro_innovation",
        title="评论双分母与微创新打样状态",
        state=overall_state,
        summary=overall_reason,
        observe_only=True,
        metrics={
            "supported_pains": rev.get("supported_pain_count"),
            "pseudo_high_freq_intercepted": rev.get("pseudo_high_freq_count"),
            "true_gaps": len(gap.get("true_gaps") or []),
            "pseudo_gaps_intercepted": len(gap.get("pseudo_gap_interceptions") or []),
            "ready_sampling_actions": len(acts.get("ready_actions") or []),
            "bulk_po_unblocked": bulk_po_unblocked,
        },
        missing_fields=rev.get("missing_fields") or [],
    ))

    if gate_a["status"] != "PENDING" or gate_b["status"] != "PENDING":
        g_state = (
            ev_state.HARD_GATE_PAUSED
            if (gate_a["status"] == "FAIL" or gate_b["status"] == "FAIL")
            else (ev_state.EVIDENCE_SUPPORTED if (gate_a["status"] == "PASS" and gate_b["status"] == "PASS") else ev_state.PENDING_VERIFICATION)
        )
        obs.append(ev_state.build_shadow_observation(
            rule_id="OBS-P03-DUAL-GATE",
            module="p0_3_dual_gate",
            title="样品体验(闸口A) × 供应商交付(闸口B)",
            state=g_state,
            summary=f"闸口A={gate_a['status']}（{gate_a['reason']}）｜闸口B={gate_b['status']}（{gate_b['reason']}）",
            observe_only=True,
            metrics={
                "gate_a": gate_a["status"],
                "gate_b": gate_b["status"],
                "overall_pass_rate_pct": gate_a.get("overall_pass_rate_pct"),
                "unclosed_unacceptable_count": gate_a.get("unclosed_unacceptable_count"),
                "bulk_po_unblocked": bulk_po_unblocked,
            },
        ))

    if product_ct["dims_conflict"] or not supplier_7d.get("all_scores_complete"):
        ct_state = ev_state.EVIDENCE_CONFLICT if product_ct["dims_conflict"] else ev_state.PENDING_VERIFICATION
        obs.append(ev_state.build_shadow_observation(
            rule_id="OBS-P03-CT-7D",
            module="p0_3_ct_supplier_7d",
            title="产品 CT 核实与 7 维缺证护栏",
            state=ct_state,
            summary=(
                ("尺寸冲突：" + "；".join(product_ct["dim_conflicts"]) + "｜") if product_ct["dims_conflict"] else ""
            ) + f"供应商 7 维完整核实 {supplier_7d.get('complete_count', 0)}/{supplier_7d.get('supplier_count', 0)} 家",
            observe_only=True,
            metrics={
                "dims_conflict": product_ct["dims_conflict"],
                "unknown_fields_blocked": len(product_ct.get("unknown_fields_blocked_from_copy") or []),
                "suppliers_complete": supplier_7d.get("complete_count"),
                "suppliers_total": supplier_7d.get("supplier_count"),
            },
            missing_fields=(product_ct.get("missing_fields") or []) + (supplier_7d.get("missing_fields") or []),
        ))

    if cost_p75["p75_red_light"] or cost_p75["boundary_warnings"] or compliance_5d["ip_decision"] != "pass":
        cc_state = (
            ev_state.HARD_GATE_PAUSED
            if (cost_p75["p75_red_light"] or compliance_5d["ip_decision"] == "veto")
            else ev_state.PENDING_VERIFICATION
        )
        obs.append(ev_state.build_shadow_observation(
            rule_id="OBS-P03-COST-IP",
            module="p0_3_cost_compliance",
            title="包装厚度×P75 红灯与五维合规门禁",
            state=cc_state,
            summary=f"成本={cost_p75['cost_gate_status']}（{cost_p75['reason']}）｜合规={compliance_5d['ip_decision']}（{compliance_5d['reason']}）",
            observe_only=True,
            metrics={
                "p75_red_light": cost_p75["p75_red_light"],
                "target_price_for_margin_usd": cost_p75.get("target_price_for_margin_usd"),
                "same_form_p75_price_usd": cost_p75.get("same_form_p75_price_usd"),
                "ip_decision": compliance_5d["ip_decision"],
                "blacklist_terms_count": len(compliance_5d.get("compliance_blacklist_terms") or []),
            },
            missing_fields=(cost_p75.get("missing_fields") or []) + (compliance_5d.get("missing_fields") or []),
        ))

    return obs
