# -*- coding: utf-8 -*-
"""P0-1 美国站逆向找品核心引擎（纯计算、零网络、确定性）。

覆盖 4 条逆向支线：
- 支线 A（xp19_accessory / XP-19 主品倒推配件）：
  主品 1–3 星差评切独立解决件 + 跨多主品重复同购（单次同购仅入 lead）→ 兼容矩阵 + 反例拦截
  （仅兼容 1–2 型号 / 重型配重吃利润 / 需主品品牌授权 → hard_gate_paused）+ 缺兼容/销量证据 → pending_verification。
- 支线 B（xp20_action_kit / XP-20 按动作设计套装）：
  启动/完成/收尾动作拆解 → 任务—组件表 → 强制移除测试（删组件仍完整完成任务标需回改）→
  组合 vs 单买成本差额 + 包材/配送费档位跳档提醒；缺销量/净利实证绝不返执行通过。
- 支线 C（xp21_spec_upgrade / XP-21 老品拓尺寸或改功能）：
  强制双列尺寸证据（标注尺寸 vs 实测内净尺寸含单位）、安装干涉检查、宽词 vs 同形态精确词双取证、
  净增量提醒（拦截只看热词推尺寸/外宽当内宽/新增款当全量增量）。
- 支线 D（xp30_attribute_tree / XP-30 用户决策属性树）：
  核心任务分层 + 可编辑属性矩阵与属性来源锚点（title/image/bullets/reviews）+ 去重键与样本排除表；
  禁止用 ASIN 前缀替代上架日期；月销 <300 剔除作为可编辑参数化线索开关，且强制保留低销量新品校验层。
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.core import evidence_state as ev

BRANCHES: Tuple[str, ...] = (
    "xp19_accessory",
    "xp20_action_kit",
    "xp21_spec_upgrade",
    "xp30_attribute_tree",
)

BRANCH_LABELS: Dict[str, str] = {
    "xp19_accessory": "支线 A · 主品倒推配件（XP-19）",
    "xp20_action_kit": "支线 B · 按动作设计套装（XP-20）",
    "xp21_spec_upgrade": "支线 C · 老品拓尺寸或改功能（XP-21）",
    "xp30_attribute_tree": "支线 D · 用户决策属性树（XP-30）",
}

_PAIN_ACCESSORY_RE = re.compile(
    r"\b(wobble|wobbles|loose|scratch|scratches|crack|missing|gap|leak|slip|adapter|ring|plug|grommet|"
    r"protector|cover|mount|bracket|holder|reducer|spacer|pad|mat|sleeve|organizer|replacement)\b|"
    r"晃动|松动|刮花|漏|垫圈|保护套|转接|支架|配件|替换",
    re.I,
)
_SIZE_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")


def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _parse_first_size(text: Any) -> Optional[float]:
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    m = _SIZE_NUM_RE.search(str(text or ""))
    return float(m.group(1)) if m else None


def _cand_id(prefix: str, idx: int) -> str:
    return f"{prefix}-{idx:02d}-{uuid.uuid4().hex[:4].upper()}"


# ---------------- 支线 A：XP-19 主品倒推配件 ----------------

def evaluate_xp19_accessory(inp: Dict[str, Any], hints_map: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    site = str(inp.get("site") or "US").upper()
    anchors = [str(a).strip().upper() for a in (inp.get("anchor_asins") or []) if str(a).strip()]
    reviews = [r for r in (inp.get("anchor_reviews") or []) if isinstance(r, dict)]
    related_map = inp.get("related_exposures") if isinstance(inp.get("related_exposures"), dict) else {}
    compat_specs = [c for c in (inp.get("compatibility_specs") or []) if isinstance(c, dict)]
    sales_verified = inp.get("sales_verified")

    # 1) 主品 1–3 星差评切独立解决件
    pain_hits: List[Dict[str, Any]] = []
    for rv in reviews:
        rating = _num(rv.get("rating"))
        text = str(rv.get("text") or "").strip()
        if not text:
            continue
        if (rating is None or rating <= 3.0) and _PAIN_ACCESSORY_RE.search(text):
            pain_hits.append({
                "asin": str(rv.get("asin") or ""),
                "rating": rating,
                "excerpt": text[:240],
            })

    # 2) 跨多主品重复同购聚合（单次同购严格仅入 lead）
    agg: Dict[str, Dict[str, Any]] = {}
    for anchor_asin, items in related_map.items():
        if not isinstance(items, list):
            continue
        seen_in_anchor = set()
        for it in items:
            if not isinstance(it, dict):
                continue
            asin = str(it.get("asin") or "").strip().upper()
            title = str(it.get("title") or "").strip()
            key = asin or title.lower()
            if not key or key in seen_in_anchor:
                continue
            seen_in_anchor.add(key)
            rec = agg.setdefault(key, {
                "asin": asin,
                "title": title,
                "anchors": [],
                "fits_models_count": it.get("fits_models_count"),
                "is_heavy_ballast": bool(it.get("is_heavy_ballast")),
                "needs_brand_auth": bool(it.get("needs_brand_auth")),
                "price": _num(it.get("price")),
            })
            rec["anchors"].append(str(anchor_asin).strip().upper())
            if it.get("is_heavy_ballast"):
                rec["is_heavy_ballast"] = True
            if it.get("needs_brand_auth"):
                rec["needs_brand_auth"] = True
            if it.get("fits_models_count") is not None:
                rec["fits_models_count"] = it.get("fits_models_count")

    # 兼容矩阵：缺任意实测验证标记即 compat_pending=True
    compat_matrix: List[Dict[str, Any]] = []
    for sp in compat_specs:
        compat_matrix.append({
            "interface": str(sp.get("interface") or "兼容接口").strip(),
            "spec_range": str(sp.get("spec_range") or "").strip(),
            "verified": bool(sp.get("verified")),
            "source": str(sp.get("source") or "待核验").strip(),
        })
    compat_pending = (not compat_matrix) or any(not x["verified"] for x in compat_matrix)

    candidates: List[Dict[str, Any]] = []
    paused_reasons: List[str] = []
    idx = 0
    for rec in sorted(agg.values(), key=lambda x: (-len(x["anchors"]), x["title"])):
        idx += 1
        repeat_n = len(rec["anchors"])
        fits_n = _num(rec.get("fits_models_count"))
        hard_reasons: List[str] = []
        if fits_n is not None and fits_n <= 2:
            hard_reasons.append(f"仅兼容 {int(fits_n)} 个型号，适配面过窄")
        if rec.get("is_heavy_ballast"):
            hard_reasons.append("重型配重件头程与 FBA 费用极高，结构性吃净利")
        if rec.get("needs_brand_auth"):
            hard_reasons.append("需主品品牌授权，存在强 IP/授权硬门风险")

        if hard_reasons:
            c_state = ev.HARD_GATE_PAUSED
            c_reason = "触发 XP-19 反例硬门暂停：" + "；".join(hard_reasons)
            paused_reasons.extend(hard_reasons)
        elif repeat_n <= 1:
            c_state = ev.LEAD
            c_reason = "仅命中 1 个主品的单次同购，按铁律仅作线索（lead），需跨多主品重复同购验证"
        elif compat_pending or sales_verified is not True:
            c_state = ev.PENDING_VERIFICATION
            c_reason = f"跨 {repeat_n} 个主品重复同购" + ("，但物理兼容性未实测" if compat_pending else "") + ("，且缺少独立配件销量实证" if sales_verified is not True else "")
        else:
            c_state = ev.EVIDENCE_SUPPORTED
            c_reason = f"跨 {repeat_n} 个主品重复同购且兼容性与销量证据齐全（可进入六道门深验）"

        candidates.append({
            "id": _cand_id("XP19", idx),
            "asin": rec["asin"],
            "title": rec["title"] or rec["asin"],
            "source_type": "repeat_copurchase" if repeat_n >= 2 else "single_copurchase",
            "repeat_anchor_count": repeat_n,
            "matched_anchors": rec["anchors"],
            "fits_models_count": int(fits_n) if fits_n is not None else None,
            "is_heavy_ballast": bool(rec.get("is_heavy_ballast")),
            "needs_brand_auth": bool(rec.get("needs_brand_auth")),
            "compat_pending": compat_pending,
            "state": c_state,
            "state_label": ev.STATE_LABELS[c_state],
            "reason": c_reason,
            "can_enter_next_gate": c_state in (ev.EVIDENCE_SUPPORTED, ev.PENDING_VERIFICATION) and repeat_n >= 2 and not hard_reasons,
        })

    # 若无关联同购数据，但主品差评已切出明确独立解决件，也生成 1 条差评切入候选
    if not candidates and pain_hits:
        candidates.append({
            "id": _cand_id("XP19", 1),
            "asin": "",
            "title": str(inp.get("task") or "主品差评独立解决件")[:80],
            "source_type": "review_pain_cut",
            "repeat_anchor_count": 0,
            "matched_anchors": anchors[:3],
            "fits_models_count": None,
            "is_heavy_ballast": False,
            "needs_brand_auth": False,
            "compat_pending": True,
            "state": ev.PENDING_VERIFICATION,
            "state_label": ev.STATE_LABELS[ev.PENDING_VERIFICATION],
            "reason": f"从 {len(pain_hits)} 条主品差评切出独立配件线索，缺多主品重复同购与兼容实测证据",
            "can_enter_next_gate": False,
        })

    missing: List[str] = []
    if compat_pending:
        missing.append("physical_compatibility_evidence")
    if sales_verified is not True:
        missing.append("accessory_sales_evidence")
    if not anchors:
        missing.append("anchor_asins")

    active_non_paused = [c for c in candidates if c["state"] != ev.HARD_GATE_PAUSED]
    supported = [c for c in active_non_paused if c["state"] == ev.EVIDENCE_SUPPORTED]

    if not active_non_paused and candidates:
        rec_state = ev.build_state_record(
            ev.HARD_GATE_PAUSED,
            reason="所有候选配件均触发 XP-19 结构性反例拦截：" + "；".join(dict.fromkeys(paused_reasons)),
            missing_fields=missing,
            next_actions=["避开窄适配/重型配重/强授权壁垒件，改选通用接口轻小防护件"],
        )
    elif supported and not compat_pending and sales_verified is True:
        rec_state = ev.build_state_record(
            ev.EVIDENCE_SUPPORTED,
            reason=f"已筛选出 {len(supported)} 个跨多主品重复同购且兼容性已核实的配件候选（可进入六道门）",
            missing_fields=missing,
            next_actions=["送入加工台过六道门验证独立体量、真实 FBA 与专利风险"],
        )
    else:
        reasons = []
        if pain_hits:
            reasons.append(f"命中 {len(pain_hits)} 条主品差评痛点")
        if any(c["repeat_anchor_count"] >= 2 for c in active_non_paused):
            reasons.append("已识别跨多主品重复同购配件")
        if compat_pending:
            reasons.append("兼容矩阵尚缺物理实测证据")
        if sales_verified is not True:
            reasons.append("独立配件销量尚未核实（绝不伪造通过）")
        rec_state = ev.build_state_record(
            ev.PENDING_VERIFICATION,
            reason="；".join(reasons) or "缺少足够多主品同购与兼容性证据",
            missing_fields=missing,
            next_actions=[
                "补齐主品孔径/接口实测尺寸并更新兼容矩阵",
                "对候选配件送入加工台查独立精确词销量与六道门风控",
            ],
        )

    return {
        **rec_state,
        "branch": "xp19_accessory",
        "branch_label": BRANCH_LABELS["xp19_accessory"],
        "site": site,
        "anchor_asins": anchors,
        "pain_review_hits": pain_hits,
        "compatibility_matrix": compat_matrix,
        "compat_pending": compat_pending,
        "candidates": candidates,
        "hints": list(hints_map.values()),
    }


# ---------------- 支线 B：XP-20 按动作设计套装 ----------------

def evaluate_xp20_action_kit(inp: Dict[str, Any], hints_map: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    site = str(inp.get("site") or "US").upper()
    actions = inp.get("actions") if isinstance(inp.get("actions"), dict) else {}
    components = [c for c in (inp.get("components") or []) if isinstance(c, dict)]
    sales_verified = inp.get("sales_verified")
    profit_verified = inp.get("profit_verified")

    stage_labels = {"start": "启动动作", "execute": "完成动作", "wrap_up": "收尾动作"}
    task_component_table: List[Dict[str, Any]] = []
    removable_components: List[Dict[str, Any]] = []

    unit_cost_sum = 0.0
    standalone_price_sum = 0.0
    for idx, c in enumerate(components, 1):
        stage = str(c.get("action_stage") or "execute").strip().lower()
        essential = bool(c.get("essential_for_task", True))
        u_cost = _num(c.get("unit_cost_usd")) or 0.0
        s_price = _num(c.get("standalone_price_usd")) or 0.0
        unit_cost_sum += u_cost
        standalone_price_sum += s_price
        row = {
            "index": idx,
            "name": str(c.get("name") or f"组件{idx}").strip(),
            "action_stage": stage,
            "action_stage_label": stage_labels.get(stage, stage),
            "unit_cost_usd": round(u_cost, 2),
            "standalone_price_usd": round(s_price, 2),
            "essential_for_task": essential,
            "removal_test_result": "必需保留" if essential else "需回改（移除后仍可完整完成任务）",
        }
        task_component_table.append(row)
        if not essential:
            removable_components.append(row)

    pkg_cost = _num(inp.get("bundle_packaging_cost_usd")) or 0.0
    target_price = _num(inp.get("bundle_target_price_usd"))
    bundle_total_cost = round(unit_cost_sum + pkg_cost, 2)
    bundle_vs_single_delta = round(standalone_price_sum - target_price, 2) if (target_price is not None and standalone_price_sum > 0) else None

    single_tier = str(inp.get("single_size_tier") or "").strip()
    bundle_tier = str(inp.get("bundle_size_tier") or "").strip()
    fba_delta = _num(inp.get("fba_fee_delta_usd")) or 0.0
    tier_jump = bool((single_tier and bundle_tier and single_tier != bundle_tier) or fba_delta > 0)

    missing: List[str] = []
    if not task_component_table:
        missing.append("task_component_table")
    if sales_verified is not True:
        missing.append("bundle_sales_evidence")
    if profit_verified is not True:
        missing.append("bundle_net_profit_evidence")
    if target_price is None:
        missing.append("bundle_target_price_usd")

    notes: List[str] = []
    if removable_components:
        notes.append(f"移除测试发现 {len(removable_components)} 个非必需组件（{'、'.join(x['name'] for x in removable_components)}），建议回改剔除凑数件")
    if tier_jump:
        notes.append(f"合箱后触发 FBA 尺寸档位跳档（{single_tier or '单件'} → {bundle_tier or '套装'}，预计配送费增加 ${fba_delta:.2f}）")
    if sales_verified is not True or profit_verified is not True:
        notes.append("缺少套装真实销量与扣除合箱/跳档后的净利实证，按铁律绝不返回执行通过")

    state_val = ev.PENDING_VERIFICATION if (missing or removable_components) else ev.EVIDENCE_SUPPORTED
    rec_state = ev.build_state_record(
        state_val,
        reason="；".join(notes) or "任务—组件表、移除测试与组合成本校验通过（仅代表可进入六道门）",
        missing_fields=missing,
        next_actions=[
            *(["先剔除移除测试未通过的凑数组件并重算成本"] if removable_components else []),
            *(["核对合箱后包装尺寸段，尝试压回低一档 FBA 尺寸费"] if tier_jump else []),
            "补齐套装需求与落地净利核算后送入加工台过六道门",
        ],
    )

    candidate = {
        "id": _cand_id("XP20", 1),
        "title": str(inp.get("task") or "动作导向功能套装")[:80],
        "state": rec_state["state"],
        "state_label": rec_state["state_label"],
        "reason": rec_state["reason"],
        "compat_pending": False,
        "can_enter_next_gate": rec_state["state"] == ev.EVIDENCE_SUPPORTED,
    }

    return {
        **rec_state,
        "branch": "xp20_action_kit",
        "branch_label": BRANCH_LABELS["xp20_action_kit"],
        "site": site,
        "actions": {
            "start": list(actions.get("start") or []),
            "execute": list(actions.get("execute") or []),
            "wrap_up": list(actions.get("wrap_up") or []),
        },
        "task_component_table": task_component_table,
        "removal_test": {
            "passed": len(removable_components) == 0 and len(task_component_table) > 0,
            "removable_components": removable_components,
            "needs_revision": len(removable_components) > 0,
        },
        "cost_check": {
            "components_cost_sum_usd": round(unit_cost_sum, 2),
            "bundle_packaging_cost_usd": round(pkg_cost, 2),
            "bundle_total_cost_usd": bundle_total_cost,
            "standalone_price_sum_usd": round(standalone_price_sum, 2),
            "bundle_target_price_usd": target_price,
            "bundle_vs_single_delta_usd": bundle_vs_single_delta,
            "single_size_tier": single_tier or None,
            "bundle_size_tier": bundle_tier or None,
            "fba_fee_delta_usd": round(fba_delta, 2),
            "tier_jump_warning": tier_jump,
        },
        "candidates": [candidate],
        "hints": list(hints_map.values()),
    }


# ---------------- 支线 C：XP-21 老品拓尺寸或改功能（含 XP-37 双取证） ----------------

def evaluate_xp21_spec_upgrade(inp: Dict[str, Any], hints_map: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    site = str(inp.get("site") or "US").upper()
    dual = ev.check_broad_vs_exact_demand(
        broad_term=inp.get("broad_term"),
        broad_volume=inp.get("broad_volume"),
        broad_trend_pct=inp.get("broad_trend_pct"),
        exact_term=inp.get("exact_term"),
        exact_volume=inp.get("exact_volume"),
        exact_trend_pct=inp.get("exact_trend_pct"),
        min_ratio_hint=float((hints_map.get("exact_to_broad_min_ratio") or {}).get("value") or 0.10),
    )

    dim_rows_raw = [d for d in (inp.get("dimension_evidence") or []) if isinstance(d, dict)]
    dimension_evidence: List[Dict[str, Any]] = []
    interference_warnings: List[str] = []
    missing_dims = False

    for d in dim_rows_raw:
        labeled = str(d.get("labeled_size") or "").strip()
        measured = str(d.get("measured_inner_size") or "").strip()
        unit = str(d.get("unit") or "").strip()
        target_obj = str(d.get("target_object_size") or "").strip()
        interf_note = str(d.get("interference_note") or "").strip()
        if not labeled or not measured or not unit:
            missing_dims = True
        m_val = _parse_first_size(measured)
        t_val = _parse_first_size(target_obj)
        has_interf = bool(interf_note) or (m_val is not None and t_val is not None and m_val < t_val)
        if has_interf:
            interference_warnings.append(
                interf_note or f"{d.get('item') or '规格'}实测内净尺寸（{measured}）小于目标物尺寸（{target_obj}），存在安装/放入干涉"
            )
        dimension_evidence.append({
            "item": str(d.get("item") or "关键尺寸").strip(),
            "labeled_size": labeled or None,
            "measured_inner_size": measured or None,
            "unit": unit or None,
            "target_object_size": target_obj or None,
            "interference_detected": has_interf,
            "interference_note": interf_note,
        })

    if not dimension_evidence:
        missing_dims = True

    cat_growth = _num(inp.get("total_category_sales_growth_pct"))
    assumes_full = bool(inp.get("assumes_full_incremental"))
    net_inc_warn = None
    if assumes_full or (cat_growth is not None and cat_growth <= 0):
        net_inc_warn = (
            "净增量提醒：严禁把新增尺寸/改功能款的预期销量当成 100% 全量增量，"
            "大盘未扩张时新规格会显著分流既有规格存量，需按净增量重估备货。"
        )

    missing = list(dual.get("missing_fields") or [])
    if missing_dims:
        missing.append("dual_column_dimension_evidence")

    # 状态判定：宽词与精确词冲突优先拦截（XP-37 宽词伪需求护栏）
    if dual.get("state") == ev.EVIDENCE_CONFLICT:
        rec_state = ev.build_state_record(
            ev.EVIDENCE_CONFLICT,
            reason=dual["reason"] + ("；同时存在内净尺寸干涉风险" if interference_warnings else ""),
            missing_fields=missing,
            falsified_hypothesis=dual.get("falsified_hypothesis"),
            next_actions=(dual.get("next_actions") or []) + (["先解决内净尺寸与外宽差异带来的安装干涉"] if interference_warnings else []),
        )
    elif dual.get("state") == ev.WINDOW_FALSIFIED:
        rec_state = ev.build_state_record(
            ev.WINDOW_FALSIFIED,
            reason=dual["reason"],
            missing_fields=missing,
            falsified_hypothesis=dual.get("falsified_hypothesis"),
            next_actions=dual.get("next_actions") or [],
        )
    elif missing_dims or interference_warnings or dual.get("state") == ev.PENDING_VERIFICATION:
        reasons = []
        if dual.get("state") == ev.PENDING_VERIFICATION:
            reasons.append(dual["reason"])
        if missing_dims:
            reasons.append("缺少双列尺寸证据（标注尺寸 vs 实测内净尺寸及单位），禁止拿外宽当内宽")
        if interference_warnings:
            reasons.append("检测到安装/使用干涉风险：" + "；".join(interference_warnings))
        rec_state = ev.build_state_record(
            ev.PENDING_VERIFICATION,
            reason="；".join(reasons),
            missing_fields=missing,
            next_actions=["补齐样品实测内净尺寸与干涉复核后，再结合净增量评估送入六道门"],
        )
    else:
        rec_state = ev.build_state_record(
            ev.EVIDENCE_SUPPORTED,
            reason=f"{dual['reason']}；双列尺寸证据已齐且无干涉（可进入六道门）",
            missing_fields=missing,
            next_actions=["按净增量口径测算首批备货，送入加工台过六道门"],
        )

    candidate = {
        "id": _cand_id("XP21", 1),
        "title": str(inp.get("exact_term") or inp.get("task") or "老品尺寸/功能改良款")[:80],
        "state": rec_state["state"],
        "state_label": rec_state["state_label"],
        "reason": rec_state["reason"],
        "compat_pending": bool(missing_dims or interference_warnings),
        "can_enter_next_gate": rec_state["state"] == ev.EVIDENCE_SUPPORTED,
    }

    return {
        **rec_state,
        "branch": "xp21_spec_upgrade",
        "branch_label": BRANCH_LABELS["xp21_spec_upgrade"],
        "site": site,
        "dual_demand": dual,
        "dimension_evidence": dimension_evidence,
        "interference_warnings": interference_warnings,
        "net_increment_warning": net_inc_warn,
        "compat_pending": bool(missing_dims or interference_warnings),
        "candidates": [candidate],
        "hints": list(hints_map.values()),
    }


# ---------------- 支线 D：XP-30 用户决策属性树 ----------------

def evaluate_xp30_attribute_tree(inp: Dict[str, Any], hints_map: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    site = str(inp.get("site") or "US").upper()
    samples = [s for s in (inp.get("samples") or []) if isinstance(s, dict)]
    enable_prune = bool(inp.get("enable_sales_prune", False))
    prune_threshold = _num(inp.get("monthly_sales_prune_max"))
    if prune_threshold is None:
        prune_threshold = float((hints_map.get("monthly_sales_prune_max") or {}).get("value") or 300)
    else:
        hints_map["monthly_sales_prune_max"] = {
            **hints_map["monthly_sales_prune_max"],
            "value": prune_threshold,
            "editable": True,
        }

    seen_keys = set()
    attribute_matrix: List[Dict[str, Any]] = []
    excluded_samples: List[Dict[str, Any]] = []
    low_sales_new_layer: List[Dict[str, Any]] = []
    asin_prefix_rejected: List[Dict[str, Any]] = []

    for s in samples:
        asin = str(s.get("asin") or "").strip().upper()
        title = str(s.get("title") or "").strip()
        dedup_key = str(s.get("dedup_key") or asin or title.lower()).strip()
        excl = str(s.get("exclude_reason") or "").strip()

        if excl:
            excluded_samples.append({"asin": asin, "title": title, "dedup_key": dedup_key, "reason": excl})
            continue
        if dedup_key in seen_keys:
            excluded_samples.append({"asin": asin, "title": title, "dedup_key": dedup_key, "reason": "去重键重复（同款/同变体）"})
            continue
        seen_keys.add(dedup_key)

        launch_src = str(s.get("launch_date_source") or "").strip().lower()
        age_days = _num(s.get("listed_age_days"))
        if launch_src == "asin_prefix":
            # 铁律：严禁用 ASIN 字母前缀替代真实上架日期
            age_days = None
            asin_prefix_rejected.append({
                "asin": asin,
                "title": title,
                "reason": "禁止用 ASIN 前缀推断上架日期，已置空上架天数并标待核验",
            })

        sales = _num(s.get("monthly_sales"))
        raw_attrs = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
        norm_attrs: Dict[str, Dict[str, str]] = {}
        for k, v in raw_attrs.items():
            if isinstance(v, dict):
                norm_attrs[str(k)] = {
                    "value": str(v.get("value") or "").strip(),
                    "source_anchor": str(v.get("source_anchor") or "unspecified").strip(),
                }
            else:
                norm_attrs[str(k)] = {"value": str(v or "").strip(), "source_anchor": "unspecified"}

        row = {
            "asin": asin,
            "dedup_key": dedup_key,
            "title": title,
            "monthly_sales": sales,
            "listed_age_days": age_days,
            "launch_date_source": launch_src or "unknown",
            "attributes": norm_attrs,
            "editable": True,
        }

        # 参数化低销量剔除开关：剔除主层时必须保留低销量新品校验层（≤180天），防误杀新趋势
        if enable_prune and sales is not None and sales < prune_threshold:
            if age_days is not None and age_days <= 180:
                row["layer"] = "low_sales_new_verification"
                low_sales_new_layer.append(row)
            else:
                excluded_samples.append({
                    "asin": asin,
                    "title": title,
                    "dedup_key": dedup_key,
                    "reason": f"低于可编辑参数线 monthly_sales_prune_max({prune_threshold:g}) 且非近180天新品",
                })
            continue

        row["layer"] = "main_attribute_tree"
        attribute_matrix.append(row)

    # 按核心属性聚合分层统计
    layers: Dict[str, List[str]] = {}
    for row in attribute_matrix + low_sales_new_layer:
        for attr_k, attr_v in (row.get("attributes") or {}).items():
            val = attr_v.get("value")
            if val:
                layers.setdefault(attr_k, [])
                if val not in layers[attr_k]:
                    layers[attr_k].append(val)

    missing: List[str] = []
    if not attribute_matrix:
        missing.append("attribute_matrix_samples")
    if asin_prefix_rejected:
        missing.append("valid_launch_date_source")
    if any(
        a.get("source_anchor") == "unspecified"
        for r in attribute_matrix
        for a in (r.get("attributes") or {}).values()
    ):
        missing.append("attribute_source_anchors")

    if missing:
        reasons = []
        if asin_prefix_rejected:
            reasons.append(f"拦截 {len(asin_prefix_rejected)} 条使用 ASIN 前缀推算上架日期的样本")
        if low_sales_new_layer:
            reasons.append(f"已保留 {len(low_sales_new_layer)} 条低销量新品在独立校验层防误杀")
        if not attribute_matrix:
            reasons.append("有效属性树主样本不足")
        rec_state = ev.build_state_record(
            ev.PENDING_VERIFICATION,
            reason="；".join(reasons) or "属性树样本尚缺合规上架日期或来源锚点",
            missing_fields=missing,
            next_actions=[
                "使用 Keepa / 卖家精灵真实首次上架日期替换 ASIN 前缀估算",
                "核对低销量新品校验层，确认是否正在切出新结构细分（如金属导轨替代塑料推进器）",
            ],
        )
    else:
        rec_state = ev.build_state_record(
            ev.EVIDENCE_SUPPORTED,
            reason=f"已完成 {len(attribute_matrix)} 条样本属性树分层（保留 {len(low_sales_new_layer)} 条低销量新品校验层，排除 {len(excluded_samples)} 条噪声）",
            missing_fields=[],
            next_actions=["从属性空白格挑出候选形态，送入加工台做双取证与六道门风控"],
        )

    candidates = [
        {
            "id": _cand_id("XP30", i),
            "asin": r["asin"],
            "title": r["title"],
            "state": ev.PENDING_VERIFICATION if r["layer"] == "low_sales_new_verification" else rec_state["state"],
            "state_label": ev.STATE_LABELS[ev.PENDING_VERIFICATION if r["layer"] == "low_sales_new_verification" else rec_state["state"]],
            "layer": r["layer"],
            "compat_pending": False,
            "reason": "低销量新品校验层保留候选（防低销量阈值误杀新趋势）" if r["layer"] == "low_sales_new_verification" else "属性树主分层样本",
            "can_enter_next_gate": rec_state["state"] == ev.EVIDENCE_SUPPORTED,
        }
        for i, r in enumerate(low_sales_new_layer + attribute_matrix[:5], 1)
    ]

    return {
        **rec_state,
        "branch": "xp30_attribute_tree",
        "branch_label": BRANCH_LABELS["xp30_attribute_tree"],
        "site": site,
        "task_layering": {"core_task": str(inp.get("task") or ""), "attribute_axes": layers},
        "enable_sales_prune": enable_prune,
        "attribute_matrix": attribute_matrix,
        "low_sales_new_verification_layer": low_sales_new_layer,
        "excluded_samples": excluded_samples,
        "asin_prefix_rejected_items": asin_prefix_rejected,
        "candidates": candidates,
        "hints": list(hints_map.values()),
    }


# ---------------- 统一分发入口 ----------------

def evaluate_reverse_branch(
    inp: Dict[str, Any],
    *,
    hints_override: Optional[Dict[str, Any]] = None,
    observe_only: bool = True,
) -> Dict[str, Any]:
    inp = inp or {}
    branch = str(inp.get("branch") or "xp19_accessory").strip().lower()
    if branch not in BRANCHES:
        branch = "xp19_accessory"
    site = str(inp.get("site") or "US").upper()
    hints_map = ev.merge_hints(hints_override or inp.get("hints_override"), site=site, category=str(inp.get("category") or "general"))

    if branch == "xp19_accessory":
        res = evaluate_xp19_accessory(inp, hints_map)
    elif branch == "xp20_action_kit":
        res = evaluate_xp20_action_kit(inp, hints_map)
    elif branch == "xp21_spec_upgrade":
        res = evaluate_xp21_spec_upgrade(inp, hints_map)
    else:
        res = evaluate_xp30_attribute_tree(inp, hints_map)

    if site != "US" and res.get("state") == ev.EVIDENCE_SUPPORTED:
        res = {
            **res,
            **ev.build_state_record(
                ev.PENDING_VERIFICATION,
                reason=f"第 1 批逆向找品聚焦美国站（US），当前站点 {site} 需人工核对站点口径",
                missing_fields=list(res.get("missing_fields") or []) + ["us_site_only_batch1"],
                next_actions=res.get("next_actions") or [],
            ),
        }

    res["observe_only"] = bool(observe_only)
    res["shadow_observation"] = ev.build_shadow_observation(
        rule_id=f"OBS-P0-1-{branch.upper()}",
        module="reverse_discovery",
        title=res.get("branch_label") or branch,
        state=res["state"],
        summary=res["reason"],
        observe_only=bool(observe_only),
        metrics={"branch": branch, "candidates_count": len(res.get("candidates") or [])},
        missing_fields=res.get("missing_fields") or [],
        falsified_hypothesis=res.get("falsified_hypothesis"),
        hints=res.get("hints") or [],
    )
    return res
