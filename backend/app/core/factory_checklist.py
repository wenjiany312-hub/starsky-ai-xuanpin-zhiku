# -*- coding: utf-8 -*-
"""单品报告「工厂沟通 & 拿样二次小改清单」与本地询盘话术生成（纯本地计算，绝不外发或联系工厂）。"""
from __future__ import annotations

import datetime
from typing import Any, Dict, List, Optional

from app.core import factory_score as factory_mod


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _extract_pain_points(facts: Dict[str, Any]) -> List[str]:
    pains: List[str] = []
    di = facts.get("customer_demand_insight")
    if isinstance(di, dict):
        for p in di.get("validated_pains") or di.get("pains") or []:
            if isinstance(p, dict):
                t = str(p.get("title") or p.get("pain") or p.get("summary") or "").strip()
                if t:
                    pains.append(t)
            elif isinstance(p, str) and p.strip():
                pains.append(p.strip())
    voc = ((facts.get("voc_lead_detail") or {}).get("annotation") or {}) if isinstance(facts.get("voc_lead_detail"), dict) else {}
    for p in voc.get("pain_points") or []:
        if isinstance(p, dict) and p.get("name"):
            pains.append(str(p["name"]).strip())
    return list(dict.fromkeys(pains))[:4]


def build_inquiry_script(
    *,
    title: str,
    market: str,
    facts: Dict[str, Any],
    items: List[Dict[str, Any]],
) -> str:
    """生成可直接复制的本地工厂询盘话术（绝不自动外发或联系工厂）。"""
    kw_zh = str(facts.get("keyword_zh") or title or "目标产品").strip()
    sup_price = facts.get("supply_price_cny_median") or facts.get("supply_price_cny_min")
    price_line = f"（参考 1688 页面标价中位约 ¥{sup_price}，请按实际含税成交价报阶梯价）" if sup_price else ""
    cat_bucket = factory_mod.detect_category_bucket(f"{title} {facts.get('keyword') or ''} {kw_zh}")

    lines = [
        f"您好，我们正在评估亚马逊 {market or 'US'} 站「{kw_zh}」产品{price_line}，计划先拿样评估，首批试单 200–300 件，麻烦您协助确认以下几项：",
        "",
        "1. 【报价与开票】请提供 100 / 300 / 500 / 1000 件含税（专票/普票）出厂阶梯报价，及当前最低起订量（MOQ）。",
        "2. 【跨境贴标与箱唛】是否支持按亚马逊要求贴 FNSKU 条码与外箱箱唛？单件贴标及换包装费用怎么算？",
        "3. 【打样与大货交期】寄样费用、打样周期几天？确认样品后大货生产周期及旺季排产交期多久？",
        "4. 【包装实测尺寸与毛重】请提供单件彩盒/OPP 袋包装后的实测长×宽×高（cm）与毛重（kg），以及整箱装箱数与外箱尺寸，用于核算 FBA 配送费与头程。",
    ]
    if cat_bucket == "apparel":
        lines.append("5. 【服装专项品质】请确认面料成分与克重、水洗缩水/起球测试情况、目标站尺码表公差、缝线品控及洗水标/成分标定制要求。")
    else:
        lines.append("5. 【拿样质量与合规】产品是否为公模？是否涉及外观专利风险？能否提供质检标准与必要合规检测报告？")

    mod_items = [it for it in items if it.get("group") in ("micro_mod", "custom_plan")]
    if mod_items:
        lines.append("6. 【二次小改 / 定制确认项】")
        for it in mod_items:
            lines.append(f"   - {it.get('title')}: {it.get('detail') or '请确认是否可做及增加成本/MOQ'}")
    lines += [
        "",
        "如可配合，请发一下产品细节图、含税报价单和寄样流程，谢谢！",
    ]
    return "\n".join(lines)


def build_default_checklist(
    *,
    task_id: str,
    run_doc: Optional[Dict[str, Any]] = None,
    facts_doc: Optional[Dict[str, Any]] = None,
    custom_pack: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """按运行品类、实测痛点与自定义方案工厂关注项生成结构化清单。"""
    task = (run_doc or {}).get("task") if isinstance(run_doc, dict) else {}
    if not isinstance(task, dict):
        task = {}
    facts = (facts_doc or {}).get("facts") if isinstance(facts_doc, dict) else {}
    if not isinstance(facts, dict):
        facts = {}

    title = str(task.get("title") or facts.get("keyword_zh") or facts.get("keyword") or task_id).strip()
    market = str(task.get("target_market") or facts.get("site") or "US").strip().upper()
    kw = str(facts.get("keyword") or "").strip()
    kw_zh = str(facts.get("keyword_zh") or "").strip()
    cat_hint = f"{title} {kw} {kw_zh}"
    cat_bucket = factory_mod.detect_category_bucket(cat_hint)
    pains = _extract_pain_points(facts)
    suggestions = factory_mod.improvement_suggestions(pains, offers=None, limit=3, category_hint=cat_hint)

    items: List[Dict[str, Any]] = [
        {
            "id": "fnsku_label",
            "group": "compliance_ops",
            "group_label": "贴标与出货",
            "title": "确认 FNSKU 贴标与单件包装规范",
            "detail": "确认工厂能否代贴 FNSKU 条码、透明袋窒息警告标及单件贴标费用。",
            "checked": False,
            "note": "",
        },
        {
            "id": "carton_mark",
            "group": "compliance_ops",
            "group_label": "贴标与出货",
            "title": "确认亚马逊外箱箱唛与装箱单标准",
            "detail": "核对外箱单箱重量（避免超重费）、尺寸限制及贴 FBA 箱唛配合度。",
            "checked": False,
            "note": "",
        },
        {
            "id": "tax_invoice",
            "group": "quote_terms",
            "group_label": "报价与开票",
            "title": "索取含税开票（专票/普票）阶梯报价",
            "detail": "要求按 100/300/500/1000 件书面报含税出厂价，严禁直接用 1688 页面起价下单。",
            "checked": False,
            "note": "",
        },
        {
            "id": "moq_trial",
            "group": "quote_terms",
            "group_label": "报价与开票",
            "title": "确认起订量 MOQ 与小批量试单条件",
            "detail": f"核对首批试单起订量（当前页面最低起订：{facts.get('supply_moq_min') if facts.get('supply_moq_min') is not None else '待向工厂确认'}）与定制改款起订门槛。",
            "checked": False,
            "note": "",
        },
        {
            "id": "sample_leadtime",
            "group": "delivery",
            "group_label": "打样与交期",
            "title": "书面确认打样周期、样品费与大货旺季交期",
            "detail": "明确寄样时间、样品费可否抵货款、常季与旺季大货生产周期及违约应对。",
            "checked": False,
            "note": "",
        },
        {
            "id": "sample_qc_dims",
            "group": "sample_qc",
            "group_label": "拿样质检",
            "title": "拿样质量验收与实测包装尺寸/毛重复核",
            "detail": "收样后实测单件包装长×宽×高（cm）与毛重（kg），回填成本模型确认不触发 FBA 跳档。",
            "checked": False,
            "note": "",
        },
    ]

    if cat_bucket == "apparel":
        items.append({
            "id": "apparel_qc",
            "group": "sample_qc",
            "group_label": "拿样质检",
            "title": "服装专项：尺码公差、面料缩水/起球与洗水标核验",
            "detail": f"针对 {market} 站尺码习惯实测样衣胸围/衣长/袖长，检查克重、线头、水洗缩水及成分洗水标。",
            "checked": False,
            "note": "",
        })

    if pains:
        for idx, tip in enumerate(suggestions[:2], 1):
            items.append({
                "id": f"micro_mod_{idx}",
                "group": "micro_mod",
                "group_label": "二次小改确认",
                "title": f"实测痛点二次小改 #{idx}",
                "detail": tip,
                "checked": False,
                "note": "",
            })
    else:
        items.append({
            "id": "micro_mod_pending",
            "group": "micro_mod",
            "group_label": "二次小改确认",
            "title": "二次小改项（待补证：暂无足够评论痛点样本）",
            "detail": suggestions[0] if suggestions else "待补证：建议先补采亚马逊 1–3 星差评或实测竞品后再确定微改良项，切勿盲目套用跨品类改动。",
            "checked": False,
            "note": "",
        })

    for idx, focus in enumerate((custom_pack or {}).get("factory_focus") or [], 1):
        f_txt = str(focus or "").strip()
        if not f_txt:
            continue
        items.append({
            "id": f"custom_focus_{idx}",
            "group": "custom_plan",
            "group_label": "自定义方案关注",
            "title": f"方案重点确认 #{idx}",
            "detail": f_txt,
            "checked": False,
            "note": "",
        })

    return {
        "schema_version": 1,
        "task_id": task_id,
        "title": title,
        "market": market,
        "category_bucket": cat_bucket,
        "pain_points_used": pains,
        "items": items,
        "follow_up_note": "",
        "inquiry_script": build_inquiry_script(title=title, market=market, facts=facts, items=items),
        "updated_at": _now_iso(),
        "local_only_notice": "清单进度与备注仅保存至本机运行目录并同步选品台账；话术仅复制到剪贴板，绝不自动联系工厂或外发。",
    }


def summarize_checklist(doc: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(doc, dict):
        return {"done": 0, "total": 0, "follow_up_note": "", "updated_at": ""}
    items = [x for x in (doc.get("items") or []) if isinstance(x, dict)]
    done = sum(1 for x in items if x.get("checked"))
    return {
        "done": done,
        "total": len(items),
        "follow_up_note": str(doc.get("follow_up_note") or "").strip()[:300],
        "updated_at": str(doc.get("updated_at") or ""),
    }
