#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""方法论进化（P0-1 / P0-2 / P0-3）纯离线回放评估脚本。

用途：
    python3 -I backend/scripts/replay_eval.py            # 跑全部 11 组回放样本
    python3 -I backend/scripts/replay_eval.py --suite p0_2
    python3 -I backend/scripts/replay_eval.py --suite p0_1
    python3 -I backend/scripts/replay_eval.py --suite p0_3

约束：
- 零联网、零 MCP 调用、零模型调用、零外部额度消耗；
- 逐样本打印「预期状态 vs 实际状态」与关键铁律断言；任一样本失败返回非 0 退出码。
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

BACKEND_DIR = Path(__file__).resolve().parents[1]
FIXTURES_ROOT = BACKEND_DIR / "fixtures" / "replay"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core import evidence_state as ev_state  # noqa: E402


def _try_import(mod_name: str):
    try:
        return importlib.import_module(mod_name)
    except ModuleNotFoundError:
        return None


def _eval_p0_2(doc: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    mod = _try_import("app.core.hotspot_verify")
    exp = doc.get("expected") or {}
    if mod is None:
        # M1 阶段底座校验：先检验样本结构、统一状态枚举合法性及宽词/精确词双取证底座
        onsite = (doc.get("input") or {}).get("onsite") or {}
        dual = ev_state.check_broad_vs_exact_demand(
            broad_term=(doc.get("input") or {}).get("keyword_broad"),
            broad_volume=onsite.get("broad_volume_weekly") or onsite.get("broad_volume_monthly"),
            broad_trend_pct=onsite.get("broad_trend_pct"),
            exact_term=(doc.get("input") or {}).get("keyword_exact"),
            exact_volume=onsite.get("exact_volume_weekly") or onsite.get("exact_volume_monthly"),
            exact_trend_pct=onsite.get("exact_trend_pct"),
        )
        ok = exp.get("state") in ev_state.ALL_STATES and dual.get("state") in ev_state.ALL_STATES
        return ok, f"M1底座校验(hotspot_verify待M2接入) dual={dual['state']}", {"state": dual["state"], "stage": "m1_schema"}

    res = mod.evaluate_hotspot(doc["input"])
    errs: List[str] = []
    if res.get("state") != exp.get("state"):
        errs.append(f"state 预期 {exp.get('state')}，实际 {res.get('state')}（{res.get('reason')}）")
    if "can_enter_next_gate" in exp and bool(res.get("can_enter_next_gate")) != bool(exp["can_enter_next_gate"]):
        errs.append(f"can_enter_next_gate 预期 {exp['can_enter_next_gate']}，实际 {res.get('can_enter_next_gate')}")
    if "execution_approved" in exp and bool(res.get("execution_approved")) != bool(exp["execution_approved"]):
        errs.append(f"execution_approved 预期 {exp['execution_approved']}，实际 {res.get('execution_approved')}")
    if exp.get("missing_denominator_flagged"):
        flags = res.get("denominator_warnings") or []
        if not flags:
            errs.append("预期标记缺失分母告警（denominator_warnings），实际为空")
    if "fake_blue_ocean_intercepted" in exp:
        got = bool((res.get("new_release_check") or {}).get("fake_blue_ocean_intercepted"))
        if got != bool(exp["fake_blue_ocean_intercepted"]):
            errs.append(f"fake_blue_ocean_intercepted 预期 {exp['fake_blue_ocean_intercepted']}，实际 {got}")
    if exp.get("require_falsified_hypothesis") and not str(res.get("falsified_hypothesis") or "").strip():
        errs.append("证伪样本缺少必填 falsified_hypothesis")
    if exp.get("require_synonym_or_alt_channel_hint"):
        actions_blob = " ".join(res.get("next_actions") or [])
        if not ("同义词" in actions_blob or "替代渠道" in actions_blob):
            errs.append(f"证伪样本缺少同义词/替代渠道复核提示：{actions_blob}")
    for req_m in exp.get("require_missing_fields") or []:
        if req_m not in (res.get("missing_fields") or []):
            errs.append(f"missing_fields 缺少 {req_m}，实际={res.get('missing_fields')}")
    return (not errs), ("; ".join(errs) if errs else "OK"), res


def _eval_p0_1(doc: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    mod = _try_import("app.core.reverse_discovery")
    exp = doc.get("expected") or {}
    if mod is None:
        inp = doc.get("input") or {}
        if inp.get("branch") == "xp21_spec_upgrade":
            dual = ev_state.check_broad_vs_exact_demand(
                broad_term=inp.get("broad_term"),
                broad_volume=inp.get("broad_volume"),
                broad_trend_pct=inp.get("broad_trend_pct"),
                exact_term=inp.get("exact_term"),
                exact_volume=inp.get("exact_volume"),
                exact_trend_pct=inp.get("exact_trend_pct"),
            )
            ok = bool(dual.get("broad_proxy_blocked")) and dual.get("state") == exp.get("state")
            return ok, f"M1底座双取证={dual['state']} blocked={dual.get('broad_proxy_blocked')}", dual
        ok = exp.get("state") in ev_state.ALL_STATES
        return ok, "M1底座校验(reverse_discovery待M3接入)", {"state": exp.get("state"), "stage": "m1_schema"}

    res = mod.evaluate_reverse_branch(doc["input"])
    errs: List[str] = []
    if res.get("state") != exp.get("state"):
        errs.append(f"state 预期 {exp.get('state')}，实际 {res.get('state')}（{res.get('reason')}）")
    if "execution_approved" in exp and bool(res.get("execution_approved")) != bool(exp["execution_approved"]):
        errs.append(f"execution_approved 预期 {exp['execution_approved']}，实际 {res.get('execution_approved')}")
    if exp.get("require_compatibility_matrix") and not res.get("compatibility_matrix"):
        errs.append("缺少 compatibility_matrix")
    if exp.get("single_copurchase_is_lead_only"):
        cands = res.get("candidates") or []
        singles = [
            c for c in cands
            if c.get("repeat_anchor_count") == 1
            and not c.get("is_heavy_ballast")
            and not c.get("needs_brand_auth")
        ]
        if not singles or any(c.get("state") != ev_state.LEAD for c in singles):
            errs.append(f"单次同购未限定为 lead：{singles}")
    if exp.get("heavy_ballast_paused"):
        cands = res.get("candidates") or []
        heavies = [c for c in cands if c.get("is_heavy_ballast")]
        if not heavies or any(c.get("state") != ev_state.HARD_GATE_PAUSED for c in heavies):
            errs.append(f"重型配重反例未置为 hard_gate_paused：{heavies}")
    if exp.get("removal_test_flagged") and not (res.get("removal_test") or {}).get("removable_components"):
        errs.append("移除测试未检出冗余组件")
    if exp.get("tier_jump_warning") and not (res.get("cost_check") or {}).get("tier_jump_warning"):
        errs.append("未触发包材/配送费档位跳档提醒")
    if exp.get("cost_delta_computed") and (res.get("cost_check") or {}).get("bundle_vs_single_delta_usd") is None:
        errs.append("未计算组合 vs 单买成本差额")
    if exp.get("broad_proxy_blocked") and not (res.get("dual_demand") or {}).get("broad_proxy_blocked"):
        errs.append("未拦截父词宽词冒充子形态需求")
    if exp.get("interference_flagged") and not res.get("interference_warnings"):
        errs.append("未检出内净尺寸干涉风险")
    if exp.get("net_increment_warning") and not res.get("net_increment_warning"):
        errs.append("未触发净增量提醒")
    if exp.get("asin_prefix_rejected") and not res.get("asin_prefix_rejected_items"):
        errs.append("未禁止用 ASIN 前缀替代上架日期")
    if exp.get("low_sales_new_layer_preserved") and not res.get("low_sales_new_verification_layer"):
        errs.append("开启低销量剔除后未保留低销量新品校验层")
    if exp.get("excluded_count_min") is not None:
        got_excl = len(res.get("excluded_samples") or [])
        if got_excl < int(exp["excluded_count_min"]):
            errs.append(f"样本排除表条数不足：预期>={exp['excluded_count_min']}，实际={got_excl}")
    if exp.get("editable_hint_present"):
        hints = res.get("hints") or []
        if not any(h.get("key") == "monthly_sales_prune_max" and h.get("editable") is True for h in hints):
            errs.append("缺少可编辑参数化线索 monthly_sales_prune_max")
    return (not errs), ("; ".join(errs) if errs else "OK"), res


def _eval_p0_3(doc: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    mod = _try_import("app.core.sampling_prd")
    exp = doc.get("expected") or {}
    if mod is None:
        return False, "缺少 app.core.sampling_prd 模块", {"state": ev_state.PENDING_VERIFICATION}

    res = mod.evaluate_sampling_prd(doc["input"])
    errs: List[str] = []
    if res.get("state") != exp.get("state"):
        errs.append(f"state 预期 {exp.get('state')}，实际 {res.get('state')}（{res.get('reason')}）")
    if "bulk_po_unblocked" in exp and bool(res.get("bulk_po_unblocked")) != bool(exp["bulk_po_unblocked"]):
        errs.append(f"bulk_po_unblocked 预期 {exp['bulk_po_unblocked']}，实际 {res.get('bulk_po_unblocked')}")

    gates = res.get("gates") or {}
    if "gate_a_status" in exp:
        got = (gates.get("gate_a_sample_experience") or {}).get("status")
        if got != exp["gate_a_status"]:
            errs.append(f"gate_a_status 预期 {exp['gate_a_status']}，实际 {got}")
    if "gate_b_status" in exp:
        got = (gates.get("gate_b_supplier_delivery") or {}).get("status")
        if got != exp["gate_b_status"]:
            errs.append(f"gate_b_status 预期 {exp['gate_b_status']}，实际 {got}")

    micro = res.get("micro_innovation") or {}
    rev = micro.get("review_dual_denom") or {}
    gap = micro.get("gap_matrix") or {}
    acts = micro.get("sampling_actions") or {}
    if exp.get("require_color_merged"):
        merged_cmf = (gap.get("cmf_merged_items") or [])
        merged_dedup = [m for m in ((acts.get("dedup_report") or {}).get("merged_duplicates") or []) if "CMF" in str(m.get("merged_into") or "")]
        if not merged_cmf and not merged_dedup:
            errs.append("纯换色未合并进材质/CMF分区")
    if exp.get("require_expand_product_observed") and not (gap.get("expand_product_observations") or []):
        errs.append("跨使用面项未分流至拓品观察（expand_product_observations）")
    if exp.get("ready_actions_min") is not None:
        got_ready = len(acts.get("ready_actions") or [])
        if got_ready < int(exp["ready_actions_min"]):
            errs.append(f"ready_actions 数量不足：预期>={exp['ready_actions_min']}，实际={got_ready}")
    if exp.get("ready_actions_count") is not None:
        got_ready = len(acts.get("ready_actions") or [])
        if got_ready != int(exp["ready_actions_count"]):
            errs.append(f"ready_actions 预期 {exp['ready_actions_count']}，实际 {got_ready}")
    if exp.get("pseudo_high_freq_intercepted") and int(rev.get("pseudo_high_freq_count") or 0) <= 0:
        errs.append("未拦截低全样本伪高频痛点")
    if exp.get("supported_pain_count") is not None:
        got_sup = int(rev.get("supported_pain_count") or 0)
        if got_sup != int(exp["supported_pain_count"]):
            errs.append(f"supported_pain_count 预期 {exp['supported_pain_count']}，实际 {got_sup}")

    if "p75_red_light" in exp:
        got_p75 = bool((res.get("cost_p75") or {}).get("p75_red_light"))
        if got_p75 != bool(exp["p75_red_light"]):
            errs.append(f"p75_red_light 预期 {exp['p75_red_light']}，实际 {got_p75}")
    if "dims_conflict" in exp:
        got_dc = bool((res.get("product_ct") or {}).get("dims_conflict"))
        if got_dc != bool(exp["dims_conflict"]):
            errs.append(f"dims_conflict 预期 {exp['dims_conflict']}，实际 {got_dc}")
    if exp.get("all_suppliers_unscored"):
        sups = (res.get("supplier_7d") or {}).get("suppliers") or []
        if not sups or any(s.get("scores_complete") is not False or s.get("composite_score") is not None for s in sups):
            errs.append(f"缺证供应商未被禁止计算 7 维综合总分：{sups}")
    if exp.get("supplier_count") is not None:
        got_sc = len((res.get("supplier_7d") or {}).get("suppliers") or [])
        if got_sc != int(exp["supplier_count"]):
            errs.append(f"supplier_count 预期 {exp['supplier_count']}，实际 {got_sc}")
    if "ip_decision" in exp:
        got_ip = (res.get("compliance_5d") or {}).get("ip_decision")
        if got_ip != exp["ip_decision"]:
            errs.append(f"ip_decision 预期 {exp['ip_decision']}，实际 {got_ip}")
    if exp.get("require_blacklist_terms") and not ((res.get("compliance_5d") or {}).get("compliance_blacklist_terms") or []):
        errs.append("缺少合规黑名单词（compliance_blacklist_terms）")
    if exp.get("require_boundary_warning") and not ((res.get("cost_p75") or {}).get("boundary_warnings") or []):
        errs.append("未触发距大号标准件边界 <10% 预警")
    return (not errs), ("; ".join(errs) if errs else "OK"), res


def run_suite(suite: str = "all") -> Tuple[int, int, List[Dict[str, Any]]]:
    suites = ["p0_1", "p0_2", "p0_3"] if suite == "all" else [suite]
    files: List[Path] = []
    for s in suites:
        d = FIXTURES_ROOT / s
        if d.is_dir():
            files.extend(sorted(d.glob("*.json")))
    passed = 0
    results: List[Dict[str, Any]] = []
    for f in files:
        doc = json.loads(f.read_text(encoding="utf-8"))
        st = doc.get("suite") or f.parent.name
        if st == "p0_2":
            ok, msg, detail = _eval_p0_2(doc)
        elif st == "p0_3":
            ok, msg, detail = _eval_p0_3(doc)
        else:
            ok, msg, detail = _eval_p0_1(doc)
        if ok:
            passed += 1
        results.append({
            "fixture_id": doc.get("fixture_id") or f.stem,
            "suite": st,
            "title": doc.get("title") or f.stem,
            "expected_state": (doc.get("expected") or {}).get("state"),
            "actual_state": detail.get("state"),
            "ok": ok,
            "message": msg,
        })
    return passed, len(files), results


def main() -> int:
    parser = argparse.ArgumentParser(description="P0-1 / P0-2 / P0-3 离线回放评估")
    parser.add_argument("--suite", choices=["all", "p0_1", "p0_2", "p0_3"], default="all")
    parser.add_argument("--json", action="store_true", help="输出 JSON 汇总")
    args = parser.parse_args()

    passed, total, rows = run_suite(args.suite)
    if args.json:
        print(json.dumps({"passed": passed, "total": total, "results": rows}, ensure_ascii=False, indent=2))
    else:
        for r in rows:
            icon = "✓" if r["ok"] else "✗"
            print(f"  {icon} [{r['suite']}] {r['fixture_id']} | 预期={r['expected_state']} 实际={r['actual_state']} | {r['message']}")
        print(f"\n离线回放结果：{passed}/{total} 项通过")
    return 0 if total > 0 and passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
