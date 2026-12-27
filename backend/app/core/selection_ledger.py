# -*- coding: utf-8 -*-
"""选品资产沉淀中枢核心：选品台账总表、5 态漏斗、收藏夹、淘汰防坑复盘、模板复用与 Excel/CSV 导出。

纯本地计算与序列化，绝不联网、不污染历史运行目录。
"""
from __future__ import annotations

import csv
import datetime
import hashlib
import io
import re
from typing import Any, Dict, List, Optional, Tuple

from app.core import demand_growth_guard as dgg

FUNNEL_STAGES: List[Dict[str, str]] = [
    {"id": "saved_lead", "label": "收藏待研", "short": "⭐ 收藏待研", "desc": "灵感/线索已收藏，待深度拉数与验证"},
    {"id": "deep_verifying", "label": "深度验证中", "short": "🔍 深度验证中", "desc": "已进入加工台验需求、评论与利润账"},
    {"id": "sampling_quoting", "label": "打样询价中", "short": "🧪 打样询价中", "desc": "已联系 1688 工厂拿样、核包规与过双闸口"},
    {"id": "approved_launch", "label": "定款待上架", "short": "🚀 定款待上架", "desc": "双闸口与利润过关，按档期准备首批备货上架"},
    {"id": "archived_rejected", "label": "淘汰复盘库", "short": "🗄️ 淘汰复盘库", "desc": "已放弃款项，沉淀淘汰原因防止日后重复踩坑"},
]
FUNNEL_STAGE_MAP: Dict[str, str] = {x["id"]: x["label"] for x in FUNNEL_STAGES}

PRODUCT_TYPES: List[str] = [
    "标品",
    "半标品",
    "非标品",
    "季节品",
    "配件耗材",
    "套装礼品",
    "高客单大件",
]

REJECT_CATEGORIES: List[Dict[str, str]] = [
    {"id": "pseudo_demand", "label": "伪需求/形态不符"},
    {"id": "no_profit", "label": "采购超红线无利"},
    {"id": "ip_compliance", "label": "专利/合规风险"},
    {"id": "monopoly", "label": "巨头/自营垄断"},
    {"id": "missed_season", "label": "赶不上季节档期"},
    {"id": "supply_delivery", "label": "供应链无法交付"},
    {"id": "other", "label": "其他"},
]
REJECT_CATEGORY_MAP: Dict[str, str] = {x["id"]: x["label"] for x in REJECT_CATEGORIES}


def now_iso(now: Any = None) -> str:
    if isinstance(now, str) and now.strip():
        return now.strip()
    if isinstance(now, datetime.datetime):
        return now.isoformat(timespec="seconds")
    return datetime.datetime.now().isoformat(timespec="seconds")


def _f(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool) or v == "":
        return None
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _int(v: Any) -> Optional[int]:
    x = _f(v)
    return int(round(x)) if x is not None else None


def _norm_key(text: str) -> str:
    s = re.sub(r"\s+", " ", str(text or "").strip().lower())
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff ]+", "", s)
    return s.strip()[:120]


def make_fingerprint(*, site: str = "US", asin: Optional[str] = None, keyword: Optional[str] = None, title: Optional[str] = None) -> str:
    """按 站点 + 标准化 ASIN 或核心词 生成去重归并指纹。"""
    s = str(site or "US").strip().upper() or "US"
    a = re.sub(r"[^A-Z0-9]", "", str(asin or "").upper())
    if len(a) == 10 and a.startswith("B0"):
        return f"{s}::asin::{a}"
    core = _norm_key(keyword or title or "")
    if not core:
        core = "untitled"
    return f"{s}::kw::{core}"


def make_ledger_id(seed: str) -> str:
    h = hashlib.sha1(seed.encode("utf-8", errors="replace")).hexdigest()[:10].upper()
    return f"LDG-{h}"


def infer_product_type(title: str, keyword: str = "", method_pack_id: str = "", sale_price_usd: Optional[float] = None) -> str:
    txt = f"{title} {keyword}".lower()
    if method_pack_id == "seasonal-window" or any(k in txt for k in ("christmas", "halloween", "valentine", "easter", "圣诞", "万圣", "情人节", "节日", "倒数日历")):
        return "季节品"
    if any(k in txt for k in ("kit", "set", "gift", "bundle", "套装", "礼盒", "组合")):
        return "套装礼品"
    if any(k in txt for k in ("replacement", "filter", "refill", "pad", "gasket", "accessory", "配件", "滤芯", "垫圈", "替换")):
        return "配件耗材"
    if method_pack_id == "kc-quant02-high-ticket" or (sale_price_usd is not None and sale_price_usd >= 60.0):
        return "高客单大件"
    if any(k in txt for k in ("organizer", "rack", "holder", "tray", "mat", "storage", "收纳", "支架", "垫")):
        return "半标品"
    return "标品"


def infer_funnel_stage(
    *,
    verdict: Optional[str] = None,
    prd_doc: Optional[Dict[str, Any]] = None,
    method_lab_reject: Optional[str] = None,
    has_run: bool = False,
) -> str:
    if method_lab_reject:
        return "archived_rejected"
    if isinstance(prd_doc, dict):
        if prd_doc.get("bulk_po_unblocked") is True:
            return "approved_launch"
        ga = (prd_doc.get("gates") or {}).get("gate_a_sample_experience") or {}
        gb = (prd_doc.get("gates") or {}).get("gate_b_supplier_delivery") or {}
        if ga.get("sample_received") or gb.get("factory_audit_passed") is not None or prd_doc.get("state") == "sampling_review":
            return "sampling_quoting"
    if verdict == "不做":
        return "archived_rejected"
    if has_run:
        return "deep_verifying"
    return "saved_lead"


def build_entry_from_run(
    *,
    task_id: str,
    run_doc: Dict[str, Any],
    facts_doc: Optional[Dict[str, Any]] = None,
    verdict_doc: Optional[Dict[str, Any]] = None,
    prd_doc: Optional[Dict[str, Any]] = None,
    lab_doc: Optional[Dict[str, Any]] = None,
    checklist_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """从运行目录产物安全汇总全维度选品台账字段（100% 兼容历史无新字段的旧快照）。"""
    task = run_doc.get("task") if isinstance(run_doc, dict) else {}
    if not isinstance(task, dict):
        task = {}
    facts = (facts_doc or {}).get("facts") if isinstance(facts_doc, dict) else {}
    if not isinstance(facts, dict):
        facts = {}
    verdict = (verdict_doc or {}).get("verdict") if isinstance(verdict_doc, dict) else {}
    if not isinstance(verdict, dict):
        verdict = task.get("verdict") if isinstance(task.get("verdict"), dict) else {}
    summary = task.get("results_summary") if isinstance(task.get("results_summary"), dict) else {}
    params = task.get("parameters") if isinstance(task.get("parameters"), dict) else {}
    study = (lab_doc or {}).get("study") if isinstance(lab_doc, dict) and isinstance((lab_doc or {}).get("study"), dict) else {}

    title = str(task.get("title") or facts.get("keyword_zh") or facts.get("keyword") or task_id).strip()
    site = str(task.get("target_market") or facts.get("site") or "US").strip().upper()
    keyword = str(facts.get("keyword") or params.get("keyword") or summary.get("keyword") or "").strip()

    comps = [c for c in (facts.get("top_competitors_sample") or []) if isinstance(c, dict)]
    rep_asin = ""
    if params.get("anchor_asins") and isinstance(params["anchor_asins"], list) and params["anchor_asins"]:
        rep_asin = str(params["anchor_asins"][0]).strip().upper()
    elif comps and comps[0].get("asin"):
        rep_asin = str(comps[0]["asin"]).strip().upper()

    # 需求与成长诊断（旧运行如未落盘则按 facts 零网络现场补算）
    diag = facts.get("demand_growth_diagnosis") if isinstance(facts.get("demand_growth_diagnosis"), dict) else None
    if not diag:
        diag = dgg.diagnose_demand_and_growth(facts, params=params, prd_doc=prd_doc if isinstance(prd_doc, dict) else None)

    demand_ins = facts.get("customer_demand_insight") if isinstance(facts.get("customer_demand_insight"), dict) else {}
    pain_summary = str(demand_ins.get("pain_summary_line") or summary.get("pain_summary_line") or "").strip()
    if not pain_summary:
        # 退回读取 Reddit VOC 标注痛点
        voc_ann = ((facts.get("voc_lead_detail") or {}).get("annotation") or {}) if isinstance(facts.get("voc_lead_detail"), dict) else {}
        v_pains = [p.get("name") for p in (voc_ann.get("pain_points") or []) if isinstance(p, dict) and p.get("name")]
        if v_pains:
            pain_summary = "社媒 VOC 高频痛点：" + "、".join(v_pains[:3])
        elif facts.get("voc_samples_zh"):
            pain_summary = f"社媒讨论线索：{str(facts['voc_samples_zh'][0])[:60]}"
        else:
            pain_summary = "待补亚马逊 1–5 星评论样本"

    must_keep = list(demand_ins.get("must_keep_values") or [])
    must_keep_summary = "；".join(must_keep[:2]) if must_keep else "—"

    # 财务指标（兼容主流程 + MethodLab）
    cost_model = facts.get("cost_model") if isinstance(facts.get("cost_model"), dict) else {}
    cm_inputs = cost_model.get("inputs") if isinstance(cost_model.get("inputs"), dict) else {}
    cm_summary = cost_model.get("summary") if isinstance(cost_model.get("summary"), dict) else {}
    three = facts.get("three_scenario_economics") if isinstance(facts.get("three_scenario_economics"), dict) else {}

    sale_price_usd = _f(facts.get("sale_price_usd") or facts.get("avg_price_usd") or summary.get("avg_price_usd"))
    purchase_price_cny = _f(
        cm_inputs.get("purchase_cost_cny")
        or params.get("purchase_price_cny")
        or facts.get("supply_price_cny_median")
        or facts.get("supply_price_cny_min")
    )
    pre_ad_ceiling_cny = _f(facts.get("pre_ad_ceiling_cny") or three.get("base_pre_ad_ceiling_cny") or cm_summary.get("cost_ceiling_cny"))
    after_ad_ceiling_cny = _f(facts.get("after_ad_ceiling_cny") or three.get("base_after_ad_ceiling_cny"))
    fba_fee_usd = _f(facts.get("fba_fee_usd"))
    freight_usd = _f(facts.get("freight_usd"))
    is_est_log = bool(facts.get("is_estimated_logistics") or cost_model.get("is_estimated_logistics") or facts.get("economics_estimated"))
    pre_ad_margin_pct = _f(facts.get("gross_margin_pct") if facts.get("gross_margin_pct") is not None else cm_summary.get("pre_ad_margin_pct"))
    after_ad_margin_pct = _f(facts.get("net_margin_after_ad_pct") if facts.get("net_margin_after_ad_pct") is not None else cm_summary.get("net_margin_after_ad_pct"))
    net_profit_after_ad_usd = _f(facts.get("net_profit_after_ad_usd") if facts.get("net_profit_after_ad_usd") is not None else cm_summary.get("net_profit_usd"))

    # 供应商与双闸口
    fs = facts.get("factory_score") if isinstance(facts.get("factory_score"), dict) else {}
    shortlist = [s for s in (fs.get("shortlist") or []) if isinstance(s, dict)]
    top_sup = shortlist[0] if shortlist else {}
    recommended_supplier = str(top_sup.get("supplier") or top_sup.get("company") or top_sup.get("title") or "").strip()[:60]
    supplier_grade = str(top_sup.get("grade") or "").strip()
    supplier_moq = _int(top_sup.get("moq") or facts.get("supply_moq_min"))
    if isinstance(prd_doc, dict):
        s7 = prd_doc.get("supplier_7d") or {}
        complete_sups = [x for x in (s7.get("suppliers") or []) if isinstance(x, dict) and x.get("scores_complete")]
        if complete_sups:
            recommended_supplier = str(complete_sups[0].get("name") or recommended_supplier)[:60]
            supplier_grade = f"7维完证 {complete_sups[0].get('composite_score')}分"

    gates = (prd_doc or {}).get("gates") if isinstance(prd_doc, dict) else {}
    gate_a_status = str((gates.get("gate_a_sample_experience") or {}).get("status") or "未启动")
    gate_b_status = str((gates.get("gate_b_supplier_delivery") or {}).get("status") or "未启动")

    # 档期与首批测款资金
    weeks_to_peak = _int(facts.get("weeks_to_peak"))
    launch_window = ""
    latest_start_date = ""
    if weeks_to_peak is not None:
        today = datetime.date.today()
        peak_d = today + datetime.timedelta(weeks=weeks_to_peak)
        launch_d = peak_d - datetime.timedelta(days=45)
        start_d = launch_d - datetime.timedelta(days=56)
        launch_window = f"{launch_d.strftime('%Y-%m')} 前上架（距旺季约 {weeks_to_peak} 周）"
        latest_start_date = start_d.isoformat()
    else:
        launch_window = "常规非强季节品（打样验收后择机上架）"

    fb = facts.get("first_batch_budget") if isinstance(facts.get("first_batch_budget"), dict) else (three.get("first_batch") or {})
    first_batch_qty = _int(fb.get("qty") or params.get("batch_first_pcs") or study.get("quantity"))
    first_batch_budget_cny = _f(fb.get("working_capital_cny"))
    zero_recovery_max_loss_cny = _f(fb.get("zero_recovery_max_loss_cny"))

    method_pack_id = str(task.get("method_pack_id") or (verdict_doc or {}).get("method_pack") or "starsky-s1-quick")
    method_pack_name = str(summary.get("method_pack_name") or method_pack_id)
    adaptation = verdict.get("methodology_adaptation") if isinstance(verdict.get("methodology_adaptation"), dict) else {}
    xp_cards = list(diag.get("xp_triggers") or [])
    for x in (adaptation.get("xp_chain") or []):
        xs = str(x).strip().upper()
        if xs and xs not in xp_cards:
            xp_cards.append(xs)
    if params.get("xp_chain"):
        raw_xps = params["xp_chain"] if isinstance(params["xp_chain"], list) else str(params["xp_chain"]).split(",")
        for x in raw_xps:
            xs = str(x).strip().upper()
            if xs and xs not in xp_cards:
                xp_cards.append(xs)
    if demand_ins.get("ok"):
        for x in ("XP-01", "XP-14", "XP-32"):
            if x not in xp_cards:
                xp_cards.append(x)
    if three.get("ok"):
        for x in ("XP-09", "XP-22", "XP-40"):
            if x not in xp_cards:
                xp_cards.append(x)

    verdict_val = str(verdict.get("verdict") or summary.get("verdict") or "未研判")
    core_reason = str(verdict.get("reason") or summary.get("reason") or "待补充关键数据后判定").strip()
    source_channel = str(params.get("source_context") or "选品加工台运行").strip()[:80]
    reject_text = str(study.get("reject") or "").strip()

    reject_category = ""
    reject_reason = reject_text
    if verdict_val == "不做" and not reject_reason:
        reject_reason = core_reason[:200]
        if diag.get("growth_state") == "demand_falsified":
            reject_category = "pseudo_demand"
        elif diag.get("growth_state") == "monopoly_fake_blue_ocean":
            reject_category = "monopoly"
        elif three.get("all_scenarios_exceed_pre_ad_ceiling"):
            reject_category = "no_profit"
        else:
            reject_category = "other"

    fp = make_fingerprint(site=site, asin=rep_asin, keyword=keyword, title=title)
    funnel = infer_funnel_stage(
        verdict=verdict_val,
        prd_doc=prd_doc if isinstance(prd_doc, dict) else None,
        method_lab_reject=reject_text,
        has_run=True,
    )
    explicit_pt = str(params.get("product_type") or adaptation.get("ledger_product_type") or "").strip()
    prod_type = explicit_pt if explicit_pt in PRODUCT_TYPES else infer_product_type(title, keyword, method_pack_id, sale_price_usd)

    from app.core import factory_checklist as fc_mod
    fc_sum = fc_mod.summarize_checklist(checklist_doc)
    return {
        "fingerprint": fp,
        "task_id": task_id,
        "title": title,
        "keyword": keyword,
        "asin": rep_asin,
        "site": site,
        "source_channel": source_channel,
        "product_type": prod_type,
        "funnel_stage": funnel,
        "funnel_label": FUNNEL_STAGE_MAP.get(funnel, funnel),
        "verdict": verdict_val,
        "points": _f(verdict.get("points")),
        "core_reason": core_reason,
        "pain_summary": pain_summary,
        "must_keep_summary": must_keep_summary,
        "pseudo_demand_status": diag.get("pseudo_demand_status") or "pending",
        "pseudo_demand_label": diag.get("pseudo_demand_label") or "待补证",
        "pseudo_demand_summary": diag.get("pseudo_demand_summary") or "",
        "method_pack_id": method_pack_id,
        "method_pack_name": method_pack_name,
        "xp_cards": list(dict.fromkeys(xp_cards)),
        "growth_state": diag.get("growth_state") or "pending_verification",
        "growth_state_label": diag.get("growth_state_label") or "待补证",
        "sale_price_usd": sale_price_usd,
        "purchase_price_cny": purchase_price_cny,
        "pre_ad_ceiling_cny": pre_ad_ceiling_cny,
        "after_ad_ceiling_cny": after_ad_ceiling_cny,
        "fba_fee_usd": fba_fee_usd,
        "freight_usd": freight_usd,
        "is_estimated_logistics": is_est_log,
        "pre_ad_margin_pct": pre_ad_margin_pct,
        "after_ad_margin_pct": after_ad_margin_pct,
        "net_profit_after_ad_usd": net_profit_after_ad_usd,
        "recommended_supplier": recommended_supplier,
        "supplier_grade": supplier_grade,
        "supplier_moq": supplier_moq,
        "gate_a_status": gate_a_status,
        "gate_b_status": gate_b_status,
        "launch_window": launch_window,
        "latest_start_date": latest_start_date,
        "first_batch_qty": first_batch_qty,
        "first_batch_budget_cny": first_batch_budget_cny,
        "zero_recovery_max_loss_cny": zero_recovery_max_loss_cny,
        "reject_category": reject_category,
        "reject_category_label": REJECT_CATEGORY_MAP.get(reject_category, ""),
        "reject_reason": reject_reason,
        "guardrail_checks": verdict.get("guardrail_checks") or [],
        "in_method_lab_pool": bool((lab_doc or {}).get("member")) if isinstance(lab_doc, dict) else False,
        "factory_checklist_done": fc_sum["done"],
        "factory_checklist_total": fc_sum["total"],
        "factory_follow_up_note": fc_sum["follow_up_note"],
        "run_created_at": str(task.get("created_at") or ""),
    }


def extract_reusable_template(
    entry: Dict[str, Any],
    *,
    facts: Optional[Dict[str, Any]] = None,
    prd_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """XP-12 垂直供应链/历史资产复用：提取包规、头程、毛利目标、供应商与痛点模板，生成 /new 跳转参数。"""
    f = facts if isinstance(facts, dict) else {}
    cm_in = (f.get("cost_model") or {}).get("inputs") if isinstance(f.get("cost_model"), dict) else {}
    ct = (prd_doc or {}).get("product_ct") if isinstance(prd_doc, dict) else {}
    pkg_dims = ct.get("folded_package_dims_cm") if isinstance(ct, dict) else {}
    prd_in = (prd_doc or {}).get("input") if isinstance(prd_doc, dict) else {}
    ct_in = (prd_in.get("product_ct") or {}) if isinstance(prd_in, dict) else {}

    site = str(entry.get("site") or "US").upper()
    pack = str(entry.get("method_pack_id") or "starsky-s1-quick")
    target_margin = _f((cm_in or {}).get("target_margin_pct"))
    freight_usd = _f(entry.get("freight_usd"))
    fba_usd = _f(entry.get("fba_fee_usd"))
    sale_usd = _f(entry.get("sale_price_usd"))
    cost_cny = _f(entry.get("purchase_price_cny"))

    source_note_parts = [f"复用历史台账「{entry.get('title')}」（{entry.get('ledger_id')}）"]
    if entry.get("recommended_supplier"):
        source_note_parts.append(f"参考工厂：{entry['recommended_supplier']}")
    if entry.get("pain_summary"):
        source_note_parts.append(f"历史痛点参考：{entry['pain_summary'][:60]}")

    wb_query: Dict[str, str] = {
        "market": site,
        "pack": pack,
        "title": f"{entry.get('title') or ''}（新款延展）"[:80],
        "source_note": " ｜ ".join(source_note_parts)[:240],
    }
    if entry.get("keyword"):
        wb_query["kw"] = str(entry["keyword"])[:80]
    if sale_usd and 1 <= sale_usd <= 2000:
        wb_query["sale"] = f"{sale_usd:g}"
    if cost_cny and cost_cny > 0:
        wb_query["cost"] = f"{cost_cny:g}"
    if freight_usd is not None and freight_usd > 0:
        wb_query["freight"] = f"{freight_usd:g}"
    if fba_usd is not None and fba_usd > 0:
        wb_query["fba"] = f"{fba_usd:g}"
    if target_margin is not None and 0 < target_margin < 100:
        wb_query["target_margin_pct"] = f"{target_margin:g}"

    return {
        "source_ledger_id": entry.get("ledger_id"),
        "source_title": entry.get("title"),
        "site": site,
        "product_type": entry.get("product_type") or "标品",
        "method_pack_id": pack,
        "package_dims_cm": pkg_dims if isinstance(pkg_dims, dict) else {},
        "package_weight_kg": _f(ct_in.get("package_weight_kg")),
        "freight_usd": freight_usd,
        "fba_fee_usd": fba_usd,
        "target_margin_pct": target_margin,
        "supplier_note": entry.get("recommended_supplier") or "",
        "supplier_moq": entry.get("supplier_moq"),
        "pain_template": entry.get("pain_summary") or "",
        "must_keep_template": entry.get("must_keep_summary") or "",
        "workbench_query": wb_query,
    }


# ---------------- Excel (.xlsx) 与 CSV (UTF-8 BOM) 导出 ----------------

MAIN_EXPORT_COLUMNS: List[Tuple[str, str, int, str]] = [
    ("ledger_id", "台账编号", 15, "text"),
    ("starred_text", "收藏", 8, "text"),
    ("funnel_label", "漏斗阶段", 14, "text"),
    ("title", "产品名称/概念", 26, "text"),
    ("keyword", "核心搜索词", 22, "text"),
    ("asin", "代表 ASIN", 14, "text"),
    ("site", "站点", 8, "text"),
    ("source_channel", "来源平台/入口", 18, "text"),
    ("product_type", "产品类型", 12, "text"),
    ("verdict", "AI可行性结论", 14, "text"),
    ("points", "综合分", 9, "num1"),
    ("core_reason", "一句话核心原因（为什么）", 38, "text"),
    ("pain_summary", "解决用户核心痛点（双分母）", 34, "text"),
    ("must_keep_summary", "4-5星必保价值", 26, "text"),
    ("pseudo_demand_label", "伪需求排雷", 18, "text"),
    ("growth_state_label", "市场成长状态", 20, "text"),
    ("method_pack_name", "采用方法包", 20, "text"),
    ("xp_cards_text", "触发 XP 方法卡", 22, "text"),
    ("sale_price_usd", "目标售价($)", 13, "usd"),
    ("purchase_price_cny", "采购报价(¥)", 13, "cny"),
    ("pre_ad_ceiling_cny", "广告前采购上限(¥)", 17, "cny"),
    ("after_ad_ceiling_cny", "广告后采购上限(¥)", 17, "cny"),
    ("fba_fee_usd", "FBA费($)", 12, "usd"),
    ("freight_usd", "头程($)", 11, "usd"),
    ("logistics_basis", "物流口径", 16, "text"),
    ("pre_ad_margin_pct", "广告前毛利率", 14, "pct"),
    ("after_ad_margin_pct", "广告后净利率", 14, "pct"),
    ("net_profit_after_ad_usd", "广告后单件净利($)", 16, "usd"),
    ("recommended_supplier", "推荐供应商", 22, "text"),
    ("supplier_moq", "MOQ", 9, "int"),
    ("gate_a_status", "样品体验闸口A", 14, "text"),
    ("gate_b_status", "供应交付闸口B", 14, "text"),
    ("launch_window", "建议上架窗口", 24, "text"),
    ("latest_start_date", "最晚启动日(XP-07)", 17, "text"),
    ("first_batch_qty", "首批测款件数", 14, "int"),
    ("first_batch_budget_cny", "首批周转资金(¥)", 16, "cny"),
    ("zero_recovery_max_loss_cny", "零回收最大止损(¥)", 17, "cny"),
    ("tags_text", "标签", 16, "text"),
    ("notes", "人工备注", 26, "text"),
    ("updated_at", "更新时间", 20, "text"),
]

REJECT_EXPORT_COLUMNS: List[Tuple[str, str, int, str]] = [
    ("ledger_id", "台账编号", 15, "text"),
    ("title", "淘汰产品名称", 26, "text"),
    ("keyword", "核心词", 22, "text"),
    ("asin", "代表 ASIN", 14, "text"),
    ("site", "站点", 8, "text"),
    ("product_type", "产品类型", 12, "text"),
    ("reject_category_label", "淘汰主因分类(XP-35)", 20, "text"),
    ("reject_reason", "淘汰复盘与防坑记录(XP-52)", 42, "text"),
    ("verdict", "末次AI结论", 14, "text"),
    ("growth_state_label", "市场成长状态", 20, "text"),
    ("sale_price_usd", "当时参考售价($)", 15, "usd"),
    ("purchase_price_cny", "当时采购报价(¥)", 15, "cny"),
    ("pre_ad_ceiling_cny", "当时广告前上限(¥)", 17, "cny"),
    ("initial_verdict", "首判入场结论", 15, "text"),
    ("initial_recorded_at", "首判时间", 20, "text"),
    ("updated_at", "淘汰更新时间", 20, "text"),
]


def _flatten_row(item: Dict[str, Any]) -> Dict[str, Any]:
    snap = item.get("initial_snapshot") if isinstance(item.get("initial_snapshot"), dict) else {}
    return {
        **item,
        "starred_text": "★" if item.get("starred") else "",
        "xp_cards_text": " / ".join(item.get("xp_cards") or []),
        "tags_text": "、".join(item.get("tags") or []),
        "logistics_basis": "默认估算·待实测" if item.get("is_estimated_logistics") else "已指定/实测",
        "reject_category_label": item.get("reject_category_label") or REJECT_CATEGORY_MAP.get(str(item.get("reject_category") or ""), ""),
        "initial_verdict": snap.get("verdict") or "",
        "initial_recorded_at": snap.get("recorded_at") or "",
    }


def _csv_val(val: Any, fmt: str) -> str:
    if val is None or val == "":
        return ""
    if fmt == "pct":
        x = _f(val)
        return f"{x:.1f}%" if x is not None else ""
    if fmt in ("usd", "cny"):
        x = _f(val)
        return f"{x:.2f}" if x is not None else ""
    if fmt == "num1":
        x = _f(val)
        return f"{x:.1f}" if x is not None else ""
    if fmt == "int":
        x = _int(val)
        return str(x) if x is not None else ""
    return str(val).replace("\r\n", " ").replace("\n", " ")


def build_csv_bytes(items: List[Dict[str, Any]]) -> bytes:
    """生成 UTF-8 BOM CSV，确保 Excel 双击打开中文不乱码。"""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([col[1] for col in MAIN_EXPORT_COLUMNS])
    for item in items:
        flat = _flatten_row(item)
        writer.writerow([_csv_val(flat.get(k), fmt) for k, _label, _w, fmt in MAIN_EXPORT_COLUMNS])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def build_xlsx_bytes(items: List[Dict[str, Any]]) -> bytes:
    """使用 openpyxl 生成标准双 Sheet 选品台账 Excel（首行冻结、样式表头、数字格式）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    header_fill_main = PatternFill(start_color="0F7166", end_color="0F7166", fill_type="solid")
    header_fill_reject = PatternFill(start_color="8B2635", end_color="8B2635", fill_type="solid")
    zebra_fill = PatternFill(start_color="F7F6F2", end_color="F7F6F2", fill_type="solid")
    header_font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Microsoft YaHei", size=10, color="141920")

    def _populate(ws, cols, rows_data, hfill):
        ws.freeze_panes = "A2"
        ws.row_dimensions[1].height = 24
        for c_idx, (_k, label, width, _fmt) in enumerate(cols, 1):
            cell = ws.cell(row=1, column=c_idx, value=label)
            cell.fill = hfill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(c_idx)].width = width
        for r_idx, item in enumerate(rows_data, 2):
            flat = _flatten_row(item)
            ws.row_dimensions[r_idx].height = 22
            for c_idx, (key, _label, _width, fmt) in enumerate(cols, 1):
                raw = flat.get(key)
                val: Any = raw
                num_fmt = None
                if fmt == "pct":
                    x = _f(raw)
                    val = (x / 100.0) if x is not None else None
                    num_fmt = "0.0%"
                elif fmt == "usd":
                    val = _f(raw)
                    num_fmt = "$#,##0.00"
                elif fmt == "cny":
                    val = _f(raw)
                    num_fmt = "¥#,##0.00"
                elif fmt == "num1":
                    val = _f(raw)
                    num_fmt = "0.0"
                elif fmt == "int":
                    val = _int(raw)
                    num_fmt = "#,##0"
                else:
                    val = "" if raw is None else str(raw)
                cell = ws.cell(row=r_idx, column=c_idx, value=val)
                cell.font = body_font
                if num_fmt:
                    cell.number_format = num_fmt
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                if r_idx % 2 == 1:
                    cell.fill = zebra_fill

    ws_main = wb.active
    ws_main.title = "选品决策总台账"
    active_items = [x for x in items if x.get("funnel_stage") != "archived_rejected"]
    rejected_items = [x for x in items if x.get("funnel_stage") == "archived_rejected"]
    # 总表保留全部筛选条目（若仅含未淘汰项则直接放 active，若筛选了全量则把全部放总表、淘汰单列复盘 Sheet）
    _populate(ws_main, MAIN_EXPORT_COLUMNS, active_items if active_items else items, header_fill_main)

    ws_reject = wb.create_sheet(title="淘汰防坑复盘库")
    _populate(ws_reject, REJECT_EXPORT_COLUMNS, rejected_items, header_fill_reject)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
