# -*- coding: utf-8 -*-
"""智能方法论适配引擎（7 类产品形态 × 6 类入场线索 → 首选方法包 + 6 阶段必过 XP 链 + /new 预填）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.core.xp_catalog_registry import (
    PRODUCT_TYPE_MAP,
    PRODUCT_TYPES,
    STAGES,
    XP_CARD_MAP,
    XP_CARDS_LIST,
)

ENTRY_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "zero_trend",
        "label": "从零找趋势 / 蓝海方向",
        "short": "从零找趋势",
        "desc": "刚准备切入新方向，想通过词根衍生与双市场交叉筛选低竞争稳健赛道。",
    },
    {
        "id": "offsite_hotspot",
        "label": "站外热点 / TikTok / Reddit 爆款核验",
        "short": "站外热点核验",
        "desc": "在 TikTok、Reddit、Pinterest 或众筹看到爆火产品，核实美国站内是否真有人买。",
    },
    {
        "id": "review_micro_innovation",
        "label": "老款差评痛点微创新（红海突围）",
        "short": "差评微创新",
        "desc": "大盘够大但竞争激烈，准备从 1–3 星差评抓真实高频痛点做结构改款拿溢价。",
    },
    {
        "id": "accessory_or_bundle",
        "label": "主品切配件 / 动作链路组套装",
        "short": "切配件/组套装",
        "desc": "顺着高保有量主机切配件耗材，或按同一动作链路把刚需件组成套装拉客单。",
    },
    {
        "id": "supply_chain_expand",
        "label": "1688 垂直供应链 / 老品扩款",
        "short": "老厂垂直扩款",
        "desc": "已有合作工厂或已验证老品，想复用工艺、包规与交期优势快速测新款。",
    },
    {
        "id": "cross_site_to_us",
        "label": "跨站搬品（日/欧/国内爆款迁美国站）",
        "short": "跨站迁美国站",
        "desc": "把欧洲、日本、国内或他平台爆款迁到亚马逊美国站，重采本地证据防踩坑。",
    },
]
ENTRY_SCENARIO_MAP: Dict[str, Dict[str, Any]] = {s["id"]: s for s in ENTRY_SCENARIOS}

PACK_NAMES: Dict[str, str] = {
    "starsky-s1-quick": "星空 S1 快速版",
    "pb01-jingpu": "精铺多变体（PB-01）",
    "pb02-zero-to-one": "从 0 到 1 破局（PB-02）",
    "pb04-pain-point": "红海突围 · 痛点微创新（PB-04）",
    "six-gates": "六道门风控定档",
    "blue-ocean-scan": "蓝海快扫",
    "dual-market-niche": "双市场交叉验证选赛道",
    "kc-quant02-high-ticket": "高客单蓝海 · 单位经济倒逼（KC-QUANT-02）",
    "seasonal-window": "季节档期选品",
    "voc-reddit-lead": "社媒 VOC 前导选品（三重验证）",
}

# 与选品台账中文标签对齐
PRODUCT_TYPE_TO_LEDGER_LABEL: Dict[str, str] = {
    "general": "常规标品",
    "standard": "标品",
    "semi_standard": "半标品",
    "non_standard": "非标品",
    "seasonal": "季节品",
    "accessory_consumable": "配件耗材",
    "bundle_gift": "套装礼品",
    "high_ticket_bulky": "高客单大件",
}

_LEDGER_LABEL_TO_TYPE: Dict[str, str] = {v: k for k, v in PRODUCT_TYPE_TO_LEDGER_LABEL.items()}
_LEDGER_LABEL_TO_TYPE.update({
    "常规标品": "standard",
    "半标/结构改款品": "semi_standard",
    "非标视觉/纺织家居品": "non_standard",
    "季节/节日档期品": "seasonal",
    "配件/耗材": "accessory_consumable",
    "套装/多件装/礼品": "bundle_gift",
    "高客单/大件重货": "high_ticket_bulky",
})


def normalize_product_type(raw: Optional[str]) -> str:
    s = str(raw or "").strip()
    if not s:
        return "standard"
    if s in PRODUCT_TYPE_MAP:
        return s
    return _LEDGER_LABEL_TO_TYPE.get(s, "standard")


def recommend_methodology(
    *,
    product_type: str = "standard",
    entry_scenario: str = "zero_trend",
    target_price_usd: Optional[float] = None,
    is_bulky: bool = False,
    site: str = "US",
    keyword: str = "",
) -> Dict[str, Any]:
    """智能匹配首选方法包、6 阶段必过 XP 卡链及选品加工台预填参数。"""
    pt = normalize_product_type(product_type)
    sc = entry_scenario if entry_scenario in ENTRY_SCENARIO_MAP else "zero_trend"
    high_ticket = bool(is_bulky or pt == "high_ticket_bulky" or (target_price_usd is not None and target_price_usd >= 49.99))

    # 1) 决策首选方法包 + 备选方法包 + 清晰中文理由
    pack_id = "starsky-s1-quick"
    alt_packs: List[str] = ["six-gates"]
    reasons: List[str] = []

    if sc == "offsite_hotspot":
        pack_id = "voc-reddit-lead"
        alt_packs = ["starsky-s1-quick", "dual-market-niche"]
        reasons.append("站外爆款最怕「爱看不爱买」，首选社媒 VOC 三重验证包，先用站内精准词与同窗点击形态证伪（XP-03/XP-37）。")
    elif pt == "seasonal":
        pack_id = "seasonal-window"
        alt_packs = ["six-gates", "starsky-s1-quick"]
        reasons.append("季节/节日品生死在档期，首选季节档期方法包，强挂 6 年趋势与最晚启动倒排（XP-36/XP-07），赶不上直接推迟。")
    elif high_ticket:
        pack_id = "kc-quant02-high-ticket"
        alt_packs = ["six-gates", "pb04-pain-point"]
        reasons.append("高客单/大件容错低且资金重，首选高客单蓝海单位经济倒逼包（XP-26），叠加大件退货分去向成本（XP-40）与现金流上限（XP-22）。")
    elif sc == "review_micro_innovation" or pt == "semi_standard":
        pack_id = "pb04-pain-point"
        alt_packs = ["starsky-s1-quick", "six-gates"]
        reasons.append("半标/结构改款品核心在于用 1–5 星双分母锁定真痛点、保住 5 星优点并用愿付价差核验微创新（XP-14/32/04/18/41）。")
    elif pt == "non_standard":
        pack_id = "pb01-jingpu" if sc in ("supply_chain_expand", "zero_trend") else "dual-market-niche"
        alt_packs = ["dual-market-niche", "starsky-s1-quick"]
        reasons.append("非标视觉/纺织家居品重点看主题销量份额 vs 供给份额错配（XP-24）和子体拆解（XP-05），适合轻量化测款与多主题筛选。")
    elif pt == "accessory_consumable" or sc == "accessory_or_bundle":
        if pt == "bundle_gift":
            pack_id = "pb04-pain-point"
            alt_packs = ["starsky-s1-quick", "kc-quant02-high-ticket"]
            reasons.append("套装/多件装必须按同一动作链路组合（XP-20）并核对组套后 FBA 档位跳档（XP-17），杜绝凑赠品伪需求。")
        else:
            pack_id = "pb01-jingpu"
            alt_packs = ["blue-ocean-scan", "starsky-s1-quick"]
            reasons.append("配件/耗材依托成熟主机存量（XP-19），核心防接口不兼容退货与主机品牌词侵权（XP-51），适合低 MOQ 快反验证。")
    elif sc == "cross_site_to_us":
        pack_id = "dual-market-niche"
        alt_packs = ["starsky-s1-quick", "six-gates"]
        reasons.append("跨站迁美国站严禁照搬他站数据，首选双市场交叉验证并强制叠加 XP-29 推荐核验与 XP-42 美国站 7 项现地重采清单。")
    elif sc == "supply_chain_expand":
        pack_id = "starsky-s1-quick"
        alt_packs = ["pb01-jingpu", "pb04-pain-point"]
        reasons.append("老厂垂直扩款可复用工艺与包规，但必须通过 XP-12 独立核验新候选品美国站需求、IP 与新规格打样，避免熟厂现货惯性踩坑。")
    else:
        pack_id = "pb02-zero-to-one" if pt == "standard" else "dual-market-niche"
        alt_packs = ["blue-ocean-scan", "starsky-s1-quick"]
        reasons.append("常规标品从零破局首选从 0 到 1 破局包，严控评论中位数与品牌集中度（XP-13/25/31），并用直竞池清洗（XP-02）防混池误判。")

    # 2) 按 6 大阶段组装专属 XP 链，并明确区分三层执行方式
    # 主流程自动跑的基础通用骨架
    auto_mainchain_ids = [
        "XP-01", "XP-43", "XP-37", "XP-14", "XP-32",
        "XP-02", "XP-13", "XP-25", "XP-30", "XP-31", "XP-45", "XP-54",
        "XP-08", "XP-50", "XP-55",
    ]
    category_ids: List[str] = []
    manual_preflight_ids: List[str] = ["XP-10", "XP-33", "XP-34", "XP-49", "XP-51", "XP-09", "XP-35", "XP-52"]

    # 按产品形态追加
    if pt == "semi_standard":
        category_ids += ["XP-11", "XP-04", "XP-15", "XP-16", "XP-18", "XP-27", "XP-41", "XP-05", "XP-17", "XP-56"]
    elif pt == "non_standard":
        category_ids += ["XP-24", "XP-05", "XP-06", "XP-48", "XP-17"]
    elif pt == "seasonal":
        category_ids += ["XP-36", "XP-07", "XP-06", "XP-22"]
        manual_preflight_ids.insert(0, "XP-07")
    elif pt == "accessory_consumable":
        category_ids += ["XP-19", "XP-05", "XP-04", "XP-27", "XP-48", "XP-41"]
    elif pt == "bundle_gift":
        category_ids += ["XP-20", "XP-11", "XP-15", "XP-18", "XP-17", "XP-23"]
    elif pt == "high_ticket_bulky" or high_ticket:
        category_ids += ["XP-26", "XP-40", "XP-22", "XP-17", "XP-23", "XP-27", "XP-28", "XP-48"]
    else:  # standard
        category_ids += ["XP-21", "XP-28", "XP-38", "XP-46", "XP-47", "XP-22", "XP-39"]

    # 按入场线索追加
    if sc == "offsite_hotspot":
        category_ids += ["XP-03", "XP-06", "XP-29"]
    elif sc == "review_micro_innovation":
        category_ids += ["XP-04", "XP-15", "XP-16", "XP-18", "XP-41", "XP-27"]
    elif sc == "accessory_or_bundle":
        category_ids += ["XP-19", "XP-20", "XP-11", "XP-17"]
    elif sc == "supply_chain_expand":
        category_ids += ["XP-12", "XP-44", "XP-27"]
    elif sc == "cross_site_to_us":
        category_ids += ["XP-29", "XP-42", "XP-46"]
        manual_preflight_ids.insert(0, "XP-42")
    elif sc == "zero_trend":
        category_ids += ["XP-21", "XP-38", "XP-28", "XP-06"]

    # 去重保序
    auto_set = set(auto_mainchain_ids)
    category_ids = list(dict.fromkeys(x for x in category_ids if x not in auto_set))
    cat_set = set(category_ids)
    manual_preflight_ids = list(dict.fromkeys(x for x in manual_preflight_ids if x not in auto_set and x not in cat_set))

    all_selected_ids = list(dict.fromkeys(auto_mainchain_ids + category_ids + manual_preflight_ids))

    # 按 6 阶段分组输出卡片摘要
    stage_roadmap: List[Dict[str, Any]] = []
    for s in STAGES:
        s_cards = []
        for cid in all_selected_ids:
            c = XP_CARD_MAP.get(cid)
            if not c or c["stage_module"] != s["id"]:
                continue
            role = (
                "auto_mainchain" if cid in auto_set
                else "category_triggered" if cid in cat_set
                else "manual_preflight"
            )
            role_label = {
                "auto_mainchain": "主流程自动执行",
                "category_triggered": "按品类/场景专项触发",
                "manual_preflight": "立项/打样前人工必勾",
            }[role]
            s_cards.append({
                "card_id": cid,
                "title": c["title"],
                "evidence_grade": c["evidence_grade"],
                "execution_tier": c["execution_tier"],
                "role": role,
                "role_label": role_label,
                "plain_summary": c["plain_summary"],
            })
        stage_roadmap.append({
            "stage_id": s["id"],
            "stage_name": s["name"],
            "stage_short": s["short"],
            "cards": s_cards,
        })

    pt_info = PRODUCT_TYPE_MAP.get(pt, PRODUCT_TYPE_MAP["standard"])
    sc_info = ENTRY_SCENARIO_MAP[sc]
    ledger_product_type = PRODUCT_TYPE_TO_LEDGER_LABEL.get(pt, "标品")

    workbench_query: Dict[str, str] = {
        "pack": pack_id,
        "product_type": ledger_product_type,
        "entry_scenario": sc,
        "xp_chain": ",".join(all_selected_ids[:16]),
        "site": str(site or "US").upper(),
        "source_note": f"智能选法向导 · {pt_info['short']} × {sc_info['short']} → {PACK_NAMES.get(pack_id, pack_id)}",
    }
    if keyword and keyword.strip():
        workbench_query["kw"] = keyword.strip()
        workbench_query["title"] = keyword.strip()
    if target_price_usd is not None and target_price_usd > 0:
        workbench_query["sale"] = str(round(float(target_price_usd), 2))

    return {
        "product_type": pt,
        "product_type_label": pt_info["label"],
        "ledger_product_type": ledger_product_type,
        "entry_scenario": sc,
        "entry_scenario_label": sc_info["label"],
        "recommended_pack": {
            "id": pack_id,
            "name": PACK_NAMES.get(pack_id, pack_id),
            "reason": " ".join(reasons),
        },
        "alternative_packs": [
            {"id": pid, "name": PACK_NAMES.get(pid, pid)} for pid in alt_packs if pid != pack_id
        ],
        "summary_counts": {
            "total_recommended_cards": len(all_selected_ids),
            "auto_mainchain_count": len(auto_mainchain_ids),
            "category_triggered_count": len(category_ids),
            "manual_preflight_count": len(manual_preflight_ids),
        },
        "auto_mainchain_cards": auto_mainchain_ids,
        "category_triggered_cards": category_ids,
        "manual_preflight_cards": manual_preflight_ids,
        "xp_chain": all_selected_ids,
        "stage_roadmap": stage_roadmap,
        "workbench_query": workbench_query,
    }


def list_wizard_options() -> Dict[str, Any]:
    return {
        "product_types": [p for p in PRODUCT_TYPES if p["id"] != "general"],
        "entry_scenarios": ENTRY_SCENARIOS,
        "total_catalog_cards": len(XP_CARDS_LIST),
    }
