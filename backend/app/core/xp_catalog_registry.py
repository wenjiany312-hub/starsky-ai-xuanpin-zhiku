# -*- coding: utf-8 -*-
"""全量 56 张选品方法卡权威注册表（XP-01 ～ XP-56，V5.0 标准化选品规则体系）。

设计原则：
1. 56 张卡一张不落，精确归口 6 大实战阶段（8/5/10/15/6/12 = 56）与 7 类适用产品形态（+通用）；
2. 每张卡同时提供面向卖家的大白话说明（解决什么问题、何时必用、判断步骤、反例防伪需求、缺数据降级）
   以及清晰的规则依据口径与系统代码入口；
3. XP-29 遵循原卡等级 D，并在 grade_note 中保留“速查易误标 C，按等级 D 仅作候选入口”说明；
4. XP-07/11/29/37 在本目录中统一为标准元数据（同时保留 method_library.py 原接口兼容）；
5. 静态防雷核查卡（XP-42、XP-53）内置结构化可勾选清单，其余 54 张卡全部标注 replay_verified 可运行/主链闭环入口。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Optional

CATALOG_VERSION = "5.0-xp56"
SOURCE_EDITION = "AI 选品智库 V5.0 标准化 56 项选品规则体系"

STAGES: List[Dict[str, Any]] = [
    {
        "id": "stage_1_discovery",
        "order": 1,
        "name": "① 线索发现与跨站/词根衍生",
        "short": "① 找品与线索衍生",
        "desc": "先定人群/场景/痛点，再用主品切配件、词根衍生、跨站迁移与到期专利找候选，严禁把推荐榜直接当结论。",
        "expected_count": 8,
    },
    {
        "id": "stage_2_demand_verify",
        "order": 2,
        "name": "② 真实需求与伪需求证伪",
        "short": "② 真需求与证伪",
        "desc": "区分站外热度与站内意图、宽词与具体形态，先验数据可用性与多源样本口径，再排查不可复制灰信号。",
        "expected_count": 5,
    },
    {
        "id": "stage_3_review_prd",
        "order": 3,
        "name": "③ 评论痛点、微创新与 PRD 打样",
        "short": "③ 评论痛点与打样",
        "desc": "1–5星分层与双分母过滤伪高频痛点，锁死 5 星必保项，评估用户愿付价差并落成可交工厂验证的打样规格。",
        "expected_count": 10,
    },
    {
        "id": "stage_4_growth_competition",
        "order": 4,
        "name": "④ 市场成长与竞争格局",
        "short": "④ 成长与竞争格局",
        "desc": "按同场景重建直竞池，拆父子体真实销量，区分持续真成长、促销假脉冲、自营/巨头伪蓝海与三层体量。",
        "expected_count": 15,
    },
    {
        "id": "stage_5_cost_ceiling",
        "order": 5,
        "name": "⑤ 精细成本、FBA、广告退货与采购上限",
        "short": "⑤ 成本与采购红线",
        "desc": "拆解佣金、实测 FBA 档位、大件退货损耗、广告折损与周转资金，用三情景反推广告前/后采购双上限红线。",
        "expected_count": 6,
    },
    {
        "id": "stage_6_supply_trial_ledger",
        "order": 6,
        "name": "⑥ 供应商、季节倒排、试单及复盘",
        "short": "⑥ 供货、档期与复盘",
        "desc": "三证立项、7 维评厂 5 项硬证、旺季最晚启动倒排、小批可证伪试单、合规五维尺子与台账来源复盘闭环。",
        "expected_count": 12,
    },
]
STAGE_MAP: Dict[str, Dict[str, Any]] = {s["id"]: s for s in STAGES}

PRODUCT_TYPES: List[Dict[str, Any]] = [
    {"id": "general", "label": "全品类通用", "short": "通用", "desc": "所有亚马逊 US 选品均须遵守的底层红线与通用方法。"},
    {"id": "standard", "label": "标品", "short": "标品", "desc": "功能与规格高度统一，拼成本、评论护城河、转化与资金效率。"},
    {"id": "semi_standard", "label": "半标 / 结构改款品", "short": "半标改款", "desc": "核心用途明确但可通过结构/材质微创新解决差评痛点拿溢价。"},
    {"id": "non_standard", "label": "非标视觉 / 纺织家居品", "short": "非标视觉", "desc": "依靠图案/款式/主题审美驱动，重点看主题供需份额与变体拆分。"},
    {"id": "seasonal", "label": "季节 / 节日档期品", "short": "季节档期", "desc": "强季节起量退潮明显，重点看 6 年趋势、最晚启动倒排与清货敞口。"},
    {"id": "accessory_consumable", "label": "配件 / 耗材", "short": "配件耗材", "desc": "围绕已普及主机/高频场景做兼容性配件与复购耗材，警惕接口变更。"},
    {"id": "bundle_gift", "label": "套装 / 多件装 / 礼品", "short": "套装礼品", "desc": "按同一使用任务动作链路组合，杜绝为凑客单乱塞低频赠品。"},
    {"id": "high_ticket_bulky", "label": "高客单 / 大件重货 / 轻泡品", "short": "高客单大件", "desc": "高客单或 FBA 档位/退货损耗敏感，重点压包装体积、控破损与资金占用。"},
]
PRODUCT_TYPE_MAP: Dict[str, Dict[str, Any]] = {p["id"]: p for p in PRODUCT_TYPES}

EXECUTION_TIERS: Dict[str, str] = {
    "replay_verified": "已编码且通过离线三态回放",
    "static_guide": "静态防雷核查清单（支持逐项勾选）",
}

# 静态防雷核查清单（XP-42 / XP-53）
STATIC_CHECKLISTS: Dict[str, List[Dict[str, str]]] = {
    "XP-42": [
        {"id": "us_units", "title": "美制/英制尺寸与规格换算核实", "detail": "确认英寸/磅/美标家居/厨卫接口尺寸与原站（如欧/日/国内）无错配。"},
        {"id": "us_climate_space", "title": "北美气候、居住空间与使用习惯核实", "detail": "核对美国家庭台面深度、车库/院子/季节温湿度是否真实存在该痛点。"},
        {"id": "us_voltage_cert", "title": "美国站电压/插头与安规准入核实", "detail": "核实 110V/60Hz、UL/FCC/FDA/CPC/EPA 等美国强制合规与认证成本。"},
        {"id": "us_substitutes", "title": "美国站主流替代品与本土竞品排查", "detail": "排查沃尔玛/Target/Amazon US 本土已有更便宜或更成熟的替代方案。"},
        {"id": "us_fba_duty", "title": "美国站实测 FBA 档位与关税重算", "detail": "禁止套用他站运费/佣金，必须按美国站实测三边毛重与最新税率重算。"},
        {"id": "us_price_band", "title": "美国站美元主力价带与愿付溢价核实", "detail": "核实同形态美国站 P25/P50/P75 价带，避免按他站高溢价误判。"},
        {"id": "us_native_terms", "title": "英文母语搜索词与同窗验证（转 XP-37）", "detail": "用英文母语词而非直译词，在 US 同窗验证宽词/精确词/点击形态。"},
    ],
    "XP-53": [
        {"id": "patent_legal_status", "title": "官方专利局核实失效/届满法律状态", "detail": "在 USPTO/Google Patents 核实确已届满或未缴年费永久失效（非可恢复宽限期）。"},
        {"id": "patent_family_cip", "title": "同族延续案 / 部分延续案（CIP）排查", "detail": "排查原权利人是否已提交延续案、分案或 CIP 仍在保护核心结构。"},
        {"id": "surrounding_valid", "title": "周边在有效期内的改良结构/局部外观专利排查", "detail": "主专利过期不代表改良件、卡扣、局部外观或新工艺无现行有效专利。"},
        {"id": "feature_mapping", "title": "拟做结构逐特征（All-Elements）比对", "detail": "把拟售样品分解到每个结构特征，确认不落入任何周边有效专利独立权利要求。"},
        {"id": "trademark_copyright", "title": "品牌词、包装文案与图片版权独立排查", "detail": "专利过期不等于商标与版权失效，严禁沿用原品牌词、说明书或实拍图。"},
        {"id": "handoff_xp51", "title": "移交 XP-51 五维合规尺子人工签字放行", "detail": "保留官方检索记录与比对表，经 XP-51 五维核验与人工确认后方可立项。"},
    ],
}


OWNED_ENGINE_CARD_IDS = {
    "XP-08", "XP-13", "XP-16", "XP-17", "XP-25", "XP-26", "XP-27", "XP-30",
    "XP-31", "XP-33", "XP-34", "XP-38", "XP-45", "XP-47", "XP-48", "XP-49",
    "XP-50", "XP-54", "XP-55", "XP-56",
}


def _classify_card_rights(card_id: str, source_refs: str) -> Dict[str, str]:
    """如实区分本系统确定性工程规则 vs 公开平台口径与通用电商商业常识，措辞客观中立。"""
    src = str(source_refs or "").strip()
    if card_id in OWNED_ENGINE_CARD_IDS:
        return {
            "rights_review_status": "owned_engineering_rule",
            "rights_review_label": "系统内置确定性工程规则",
            "attribution_note": f"规则依据：{src or card_id}。基于亚马逊公开平台费率/指标口径与本系统自有工程逻辑构建，实际执行须以当期平台后台数据为准。",
        }
    return {
        "rights_review_status": "public_commerce_heuristic",
        "rights_review_label": "公开平台规则与通用电商商业口径",
        "attribution_note": f"规则依据：{src or card_id}。基于亚马逊公开站点规则、通用商业财务数学、评论统计学与合规常识独立整理，仅供参考与核验。",
    }


def _card(
    card_id: str,
    title: str,
    stage_module: str,
    evidence_grade: str,
    product_types: List[str],
    source_refs: str,
    plain_summary: str,
    when_to_use: str,
    required_inputs: List[str],
    decision_steps: List[str],
    anti_patterns: List[str],
    missing_evidence_rule: str,
    recommended_pack_ids: List[str],
    code_entry: str,
    *,
    execution_tier: str = "replay_verified",
    grade_note: str = "",
    trigger_mode: str = "mainchain",  # mainchain | category | optional | static
) -> Dict[str, Any]:
    rights = _classify_card_rights(card_id, source_refs)
    return {
        "card_id": card_id,
        "title": title,
        "stage_module": stage_module,
        "stage_name": STAGE_MAP[stage_module]["name"],
        "stage_short": STAGE_MAP[stage_module]["short"],
        "evidence_grade": evidence_grade,
        "grade_note": grade_note,
        "source_refs": source_refs,
        "source_edition": SOURCE_EDITION,
        "aligned_status": "v5_standardized",
        **rights,
        "product_types": product_types,
        "plain_summary": plain_summary,
        "Plain_summary": plain_summary,
        "when_to_use": when_to_use,
        "required_inputs": required_inputs,
        "decision_steps": decision_steps,
        "anti_patterns": anti_patterns,
        "missing_evidence_rule": missing_evidence_rule,
        "execution_tier": execution_tier,
        "execution_tier_label": EXECUTION_TIERS[execution_tier],
        "trigger_mode": trigger_mode,
        "recommended_pack_ids": recommended_pack_ids,
        "code_entry": code_entry,
        "checklist": deepcopy(STATIC_CHECKLISTS.get(card_id, [])),
    }


# ==================== 全量 56 张 XP 卡定义 ====================
XP_CARDS_LIST: List[Dict[str, Any]] = [
    # ---------- Stage 1: 线索发现与跨站/词根衍生 (8 张) ----------
    _card(
        "XP-01", "先按人群、使用场景和痛点定义候选", "stage_1_discovery", "D",
        ["general", "standard", "semi_standard", "non_standard"],
        "亚马逊站内人群/场景/痛点一致性检验口径 · xp_gap_evaluators::eval_xp01",
        "选品第一步不是拍脑袋挑榜单热品，而是说清楚“谁在什么场景下遇到什么具体痛点、损失多大”，再核对站内真实购买证据。",
        "任何新品方向立项前、看到榜单或社媒爆款想跟进时必用。",
        ["目标人群", "具体使用场景与任务", "当前痛点与损失", "亚马逊站内搜索词与前排点击竞品任务"],
        [
            "写出清晰的一句话产品任务：目标人群 + 场景 + 核心痛点。",
            "核对站内核心词点击前排竞品是否都在解决同一任务。",
            "只有任务明确且站内存在真实购买证据时，才进入下一阶段深研。",
        ],
        [
            "只丢一个类目热榜截图或大词，说不清具体用户痛点与使用场景。",
            "同搜索词下买家点击购买的竞品其实都在解决完全不同的任务。",
        ],
        "缺少目标人群、任务痛点或站内购买证据时返回待验证（pending_verification），不得直接立项。",
        ["starsky-s1-quick", "pb04-pain-point", "voc-reddit-lead"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp01",
    ),
    _card(
        "XP-11", "用原词、用途和组合交付定义同用途组合规格", "stage_1_discovery", "C",
        ["semi_standard", "bundle_gift", "accessory_consumable"],
        "亚马逊多词根点击用途交集与组合交付核验口径 · discovery_cards::Spec",
        "通过交叉比对两组独立搜索词的完整点击用途，确认买家确实在同一任务下买组合属性，避免硬拼伪需求。",
        "准备把两个卖点拼到一个产品上，或基于多词根组合定义微创新形态时使用。",
        ["目标使用任务", "至少两组独立原词及完整点击ASIN用途", "交集组合属性", "组合供给与工厂交付凭证"],
        [
            "核对两组独立原词的点击前排是否全部指向同一使用任务。",
            "提取两组词的共享/互补属性交集。",
            "核查市场上是否存在组合供给或工厂可落地交付证据。",
        ],
        [
            "把两个点击用途完全不同的关键词硬拼成一个“二合一伪功能产品”。",
            "仅看词面拼接，未验证工厂能否稳定交付组合结构。",
        ],
        "缺独立原词、点击用途不完整或无交付凭证时返回待验证，仅允许作为规格草案。",
        ["pb04-pain-point", "starsky-s1-quick"],
        "backend/app/core/discovery_cards.py::Spec",
        trigger_mode="optional",
    ),
    _card(
        "XP-19", "从已普及主机和稳定任务里找配件", "stage_1_discovery", "C",
        ["accessory_consumable"],
        "主机存量接口兼容与耗材配件逆向推导口径 · reverse_discovery::evaluate_accessory_branch",
        "不硬卷主机红海，顺着高保有量主机/大件的固定接口与耗材损耗找低竞争配件机会。",
        "切入配件、耗材、替换件或周边适配赛道时必用。",
        ["宿主主机保有量与在售周期", "接口/型号兼容性列表", "配件复购或损坏频次", "官方配件价差与差评槽点"],
        [
            "确认宿主主机具备稳定存量且未临近停产换代。",
            "逐一核对接口尺寸/型号兼容性，防止高退货。",
            "避开原厂商标与专属专利接口，确认独立兼容卖点。",
        ],
        [
            "做即将停产老机型或冷门小众主机的配件，市场天花板迅速萎缩。",
            "接口公差不稳导致“装不上/松动”高退货，或侵权主机品牌词。",
        ],
        "缺少宿主保有量、兼容清单或退货验证时停留在待验证，不得直接备货。",
        ["pb01-jingpu", "blue-ocean-scan", "starsky-s1-quick"],
        "backend/app/core/reverse_discovery.py::evaluate_accessory_branch",
        trigger_mode="category",
    ),
    _card(
        "XP-20", "按同一使用任务的动作链路组合套装", "stage_1_discovery", "C",
        ["bundle_gift", "semi_standard"],
        "同任务动作链路组合与 FBA 包装分档核算口径 · reverse_discovery::evaluate_bundle_branch",
        "真正高转化的套装必须服务同一个完整动作链路（缺一不可或前后衔接），而不是拿廉价小赠品凑高价。",
        "规划多件装、套装、礼盒装或客单价拉升方案时必用。",
        ["核心动作链路拆解", "主件与配角件各自刚需度", "单买总价 vs 套装愿付价", "组合包装体积与 FBA 档位变化"],
        [
            "按动作前后顺序列出用户完成一次任务所需全部工具。",
            "剔除低频凑数赠品，只保留真实高频联动件。",
            "核查组合后的外箱三边，防止为凑件数导致 FBA 跳档吞掉利润。",
        ],
        [
            "把毫不相干的低成本小东西塞进盒子里充当“超值大礼包”。",
            "套装件数增加导致 FBA 尺码跳档，净贡献反不如单品。",
        ],
        "缺少动作链路与套装成本/体积对比时返回待验证。",
        ["pb04-pain-point", "kc-quant02-high-ticket", "starsky-s1-quick"],
        "backend/app/core/reverse_discovery.py::evaluate_bundle_branch",
        trigger_mode="category",
    ),
    _card(
        "XP-21", "围绕功能词根与相邻痛点横向衍生细分品", "stage_1_discovery", "C",
        ["general", "semi_standard", "standard"],
        "功能修饰词根树展开与细分形态需求校验口径 · reverse_discovery::evaluate_keyword_tree_branch",
        "从一个已验证高需求母词出发，按空间位置、材质、固定方式、人群拆出低竞争长尾细分形态。",
        "母词太卷但不想换赛道、需要围绕熟悉类目拓展垂直产品线时使用。",
        ["母词与细分修饰词根", "各分支细分词搜索量与头部评论门槛", "形态差异与供应链复用度"],
        [
            "围绕母词按“安装位置/材质/容量/防滑防水特性”展开词根树。",
            "筛选评论门槛低且搜索趋势稳健的叶子词形态。",
            "将筛出的细分形态送入 XP-37 与直竞池独立验证。",
        ],
        [
            "只看修饰词搜索量，不看点击结果是否仍被母词通用大爆款通吃。",
        ],
        "词根衍生仅产出候选线索，未经 US 同窗形态验证一律标为待验证。",
        ["blue-ocean-scan", "dual-market-niche", "pb02-zero-to-one"],
        "backend/app/core/reverse_discovery.py::evaluate_keyword_tree_branch",
    ),
    _card(
        "XP-29", "分开扩站、新品推荐与类目研究并独立核实美国站", "stage_1_discovery", "D",
        ["general", "standard", "semi_standard", "non_standard"],
        "亚马逊商机/扩站/新品推荐与类目研究隔离核验口径（等级 D） · discovery_cards::Referral",
        "把亚马逊后台商机/扩站推荐、新品榜、类目大盘严格拆开，绝不拿推荐分直接立项，必须逐项补齐 US 独立证据。",
        "从商机探测器、他站热卖榜或新品推荐池挑线索准备做美国站时必用。",
        ["推荐来源类型（扩站/新品推荐/类目研究）", "原字段定义与预测期", "US 用途/规格/价带/直竞/费用/准入 6 项独立复核"],
        [
            "先区分线索属于扩站、新品推荐还是类目研究（类目研究只作背景，不得直接选款）。",
            "逐项核实 US 真实用途、规格适配、美元价带、直竞、费用与准入。",
            "全部吻合也仅升级为“候选”，再送 XP-37 同窗验证。",
        ],
        [
            "把类目研究大盘当成具体单品机会，或照搬他站热销款忽略美国用途差异。",
            "把官方推荐分/预测区间当成销量承诺直接下单。",
        ],
        "缺失预测期、原字段定义或 6 项 US 独立核实中任意一项时返回待验证；已核实用途不适配直接判用途证伪。",
        ["dual-market-niche", "starsky-s1-quick"],
        "backend/app/core/discovery_cards.py::Referral",
        grade_note="原卡明确标注等级 D（仅作候选入口）；速查手册误标 C，按原卡 D 执行。",
        trigger_mode="optional",
    ),
    _card(
        "XP-42", "跨站复制调研结构时重采本地证据", "stage_1_discovery", "D",
        ["general", "standard", "semi_standard", "non_standard"],
        "亚马逊美国站美制规格/电压认证/本土税费重采清单 · STATIC_CHECKLISTS['XP-42']",
        "参考欧洲、日本、TikTok 或国内爆款结构迁往美国站时，可以复用分析框架，但所有本地数据与合规证据必须在美国站从零重采。",
        "跨站搬品（如日/欧/国内爆款转做 Amazon US）或执行 XP-29 扩站核验时必用。",
        ["美制/英制尺寸核实", "北美气候与居住习惯", "110V/UL/FDA/CPC 合规", "US 本土替代品与 FBA 税费", "英文母语词"],
        [
            "逐条核对 7 项美国站本地化防雷清单。",
            "严禁直接套用他站售价、转化率、运费或差评分布。",
            "全部重采后再转入 XP-37 做 US 同窗需求验证。",
        ],
        [
            "直接把国内 1688 规格或欧标插头/公制尺寸卖到美国导致大面积尺寸不符退货。",
            "用机翻中文直译词查美国搜索量误以为是蓝海。",
        ],
        "任何一项美国本地证据未重采前，仅可记为跨站线索，禁止进入打样或备货。",
        ["dual-market-niche", "starsky-s1-quick"],
        "backend/app/core/xp_catalog_registry.py::STATIC_CHECKLISTS['XP-42']",
        execution_tier="static_guide",
        trigger_mode="static",
    ),
    _card(
        "XP-53", "过期专利与即将过期专利选品法及周边有效专利防雷", "stage_1_discovery", "C",
        ["semi_standard", "standard", "high_ticket_bulky"],
        "WIPO / USPTO 公开专利法律状态检索与周边有效专利排查常识 · STATIC_CHECKLISTS['XP-53']",
        "利用核心基础专利到期释放的市场窗口找高溢价品，但必须排查同族延续案、CIP 及周边有效改良专利，绝不盲目照抄。",
        "准备切入到期专利产品或解禁品牌专利赛道时必用。",
        ["官方专利法律状态证明", "同族延续案/CIP 排查", "周边有效改良/局部外观专利列表", "逐特征比对表", "商标与版权排查"],
        [
            "在官方数据库核实主专利已届满或永久失效（非可恢复状态）。",
            "排查延续案、分案及近 10 年周边改良结构/外观专利。",
            "完成逐特征不侵权比对并移交 XP-51 五维尺子签字放行。",
        ],
        [
            "只看到一篇主专利到期就直接开模，踩中权利人后续申请的局部外观或卡扣改良专利。",
            "把专利过期误解为商标和原包装图片也可以沿用。",
        ],
        "6 项防雷核查任一未签字确认前，严禁进入模具开发或大货采购。",
        ["six-gates", "pb04-pain-point"],
        "backend/app/core/xp_catalog_registry.py::STATIC_CHECKLISTS['XP-53']",
        execution_tier="static_guide",
        trigger_mode="static",
    ),

    # ---------- Stage 2: 真实需求与伪需求证伪 (5 张) ----------
    _card(
        "XP-03", "区分站外热度与亚马逊站内真实购买意图", "stage_2_demand_verify", "C",
        ["general", "non_standard", "semi_standard", "seasonal"],
        "站外社媒热度与亚马逊站内精准搜索意图交叉证伪口径 · hotspot_verify::verify_hotspot",
        "TikTok/Reddit/Pinterest 爆火只说明“有人爱看”，不等于“有人愿意上亚马逊掏钱买”；必须用站内精准词搜索与动销交叉验证。",
        "从社媒热点、TikTok Shop、众筹或灵感雷达发现爆款线索时必用。",
        ["站外热度曲线与爆发时间", "亚马逊站内精准词趋势", "站内点击集中度与有效承接商品销量"],
        [
            "记录站外话题热度起爆时间与核心卖点。",
            "拉取同时间窗亚马逊站内精准形态词搜索与点击数据。",
            "若站外高热但站内搜索低迷或无承接转化，判定为情绪围观型伪需求。",
        ],
        [
            "看到短视频百万播放就直接 1688 拿货发 FBA，忽略站内根本没人搜。",
            "站外单周脉冲已退潮，仍按峰值备货导致长期滞销。",
        ],
        "缺站内同窗承接数据时只能标为待验证线索，严禁判「做」。",
        ["voc-reddit-lead", "starsky-s1-quick"],
        "backend/app/core/hotspot_verify.py::verify_hotspot",
    ),
    _card(
        "XP-37", "同窗核对宽词、精确形态词、同义词与主要点击形态", "stage_2_demand_verify", "C",
        ["general", "standard", "semi_standard", "non_standard"],
        "亚马逊 US 同窗宽词/精确形态词/同义词与点击形态校验口径 · discovery_cards::Demand",
        "拆穿“大词看着很火、其实买家点的全是另一种产品”的伪需求陷阱：同周对比宽词、精确形态词、同义词与前排点击形态。",
        "所有美国站候选品进入深验前、发现宽词搜索量很大但不知自己形态有没有量时必用。",
        ["US 同窗周起始日序列", "宽词/精确形态词/同义词原曲线", "完整主要点击 ASIN 实际产品形态"],
        [
            "核对宽词、精确形态词与同义词是否处于完全一致的美国站时间窗。",
            "检查前排主要点击 ASIN 的真实形态是否与拟做规格一致。",
            "精确与同义均降且点击全为其他形态时，直接判本窗证伪。",
        ],
        [
            "用大词（如 organizer）的上涨趋势替细分冷门形态背书。",
            "前排点击商品清一色都是替代形态，仍硬上老结构。",
        ],
        "未提供完整同窗曲线或点击形态未核全时返回待验证；已证伪直接触发主流程硬拦截降档。",
        ["starsky-s1-quick", "dual-market-niche", "voc-reddit-lead"],
        "backend/app/core/discovery_cards.py::Demand",
    ),
    _card(
        "XP-39", "多工具拓词先做 ASIN 样本对齐", "stage_2_demand_verify", "D",
        ["general", "standard", "semi_standard"],
        "多数据源（SIF/卖家精灵/西柚）同窗 ASIN 样本对齐口径 · xp_gap_evaluators::eval_xp39",
        "合并 SIF、卖家精灵、西柚等不同工具的词表前，必须核对站点、ASIN 样本集（含父子体口径）与时间窗，严禁跨样本乱加权。",
        "同时使用多个选品工具反查竞品流量词、合并导表或对比搜索量时必用。",
        ["各工具来源与站点", "各表使用的 ASIN 样本集与父子体口径", "各表采样日期/时间窗", "词形去重结果"],
        [
            "逐表检查站点、父子体口径与采样时间窗是否一致。",
            "样本集或时间窗不一致时禁止直接合并加权，分别保留分源原值。",
            "同窗同样本对齐后再合并单复数词形，单列某工具独有词待核。",
        ],
        [
            "把上个月 10 个大卖 ASIN 导出的词表和本月 3 个新品 ASIN 导出的词表混在一起算平均搜索量。",
        ],
        "多源样本或时间窗冲突时返回证据冲突/待验证，并保留分源明细。",
        ["starsky-s1-quick", "pb02-zero-to-one"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp39",
    ),
    _card(
        "XP-43", "先验收数据可用性，再决定是否花钱验证", "stage_2_demand_verify", "D",
        ["general", "standard", "semi_standard", "non_standard"],
        "数据抓取有效行数与核心字段完整率前置验收规范 · xp_gap_evaluators::eval_xp43",
        "接口返回 200 SUCCESS 不代表拿到了有效商品数据！必须先验有效行数与关键字段完整率，绝不把抓取失败的空表误判为“零竞争蓝海”。",
        "每次 MCP 抓数或导入导出表后的第一道门槛自动执行。",
        ["接口/文件状态码", "页面渲染或异常提示", "有效商品行数", "价格/销量/评论核心字段完整率"],
        [
            "检查是否存在登录失效、风控页、空响应或核心字段全空。",
            "统计有效商品行数与价格/销量/评论完整率。",
            "数据无效时立即拦截并标 data_invalid，禁止继续判蓝海或算利润。",
        ],
        [
            "抓取返回 0 条竞品，系统误以为竞争度极低而给出“蓝海推荐”。",
            "导表里价格和销量列全为空，仍继续跑五维打分。",
        ],
        "有效记录不足或核心字段缺失率过高时直接判数据不可用（pending_verification），严禁判蓝海。",
        ["starsky-s1-quick", "blue-ocean-scan", "six-gates"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp43",
    ),
    _card(
        "XP-46", "灰手段公开信号组合判读与只识别不复制红线", "stage_2_demand_verify", "B",
        ["general", "standard", "semi_standard"],
        "评销比/变体历史/品牌私域异常信号识别与风控红线 · xp_gap_evaluators::eval_xp46",
        "识别竞品是否靠合并老僵尸变体、异常刷评或纯品牌私域撑起虚高销量；只识别避坑、严禁给出任何违规跟风建议。",
        "发现低龄新链接评论暴涨、老链接跨类目突变或自然词销量极低却排类目前列时必用。",
        ["评论增速 vs 销量增速比", "变体跨类合并/旧评异常痕迹", "品牌词占自然流量比例", "独立自然词可复制需求"],
        [
            "组合检查评销比异常、跨类老变体嫁接、品牌词流量垄断三类公开风险信号。",
            "评估剔除不可复制灰手段/品牌私域后，白牌自然词是否仍有足够需求。",
            "若销量主要由不可复制信号支撑，直接判“可复制性不足”避坑。",
        ],
        [
            "看见竞品上架 2 个月 800 个好评月销 3000 就盲目跟进，没发现它合并了无关老链接。",
            "企图模仿竞品违规操作——本系统严守只识别不复制红线。",
        ],
        "缺少变体历史或流量结构数据时仅标“风险未知（pending_verification）”，不臆测违规。",
        ["six-gates", "pb02-zero-to-one", "starsky-s1-quick"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp46",
    ),

    # ---------- Stage 3: 评论痛点、微创新与 PRD 打样 (10 张) ----------
    _card(
        "XP-04", "将差评改进写成可交给工厂验证的规格", "stage_3_review_prd", "D",
        ["semi_standard", "standard", "high_ticket_bulky", "accessory_consumable"],
        "差评故障归因拆解与工厂试样验收规格转化口径 · xp_gap_evaluators::eval_xp04",
        "把模糊的“质量不好/容易坏”拆成故障归因（质量/误解/缺件/物流），并绑定具体零件、工厂试样验收标准和增量成本。",
        "提炼完竞品差评准备向工厂提打样需求、写 PRD 规格书时必用。",
        ["差评归因分类（质量/误解/缺件/物流）", "双分母占比", "目标部件与结构改动", "工厂验收测试标准与增量报价"],
        [
            "先区分是本体质量缺陷、说明书误解、漏件还是运输摔损（物流问题改包材而非瞎改结构）。",
            "按双分母确认真实高频高损痛点，避免拿低星抽样虚报全体故障率。",
            "为每项改进写明具体部件、验收动作（如跌落/承重/漏水测试）和增量成本。",
        ],
        [
            "只抽了 20 条 1 星差评就宣称“全市场 60% 产品都会漏水”。",
            "实样复现是纸箱抗压不够摔坏，却花钱去改产品本体模具。",
        ],
        "缺少部件绑定、验收标准或增量报价时返回待验证，禁止发大货。",
        ["pb04-pain-point", "starsky-s1-quick"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp04",
    ),
    _card(
        "XP-14", "1–5星评论分桶与双分母真实痛点过滤", "stage_3_review_prd", "C",
        ["general", "semi_standard", "standard", "non_standard"],
        "亚马逊 1–5 星评论分层统计与双分母痛点过滤口径 · demand_growth_guard::stratify_amazon_reviews",
        "必须同时看“占差评比例”和“占全样本比例”两个分母，拦截偶发伪高频痛点；1–2星找硬伤、3星找微创新、4–5星保底线。",
        "每次拉取亚马逊竞品评论做 VOC 分析时自动执行。",
        ["1–2星/3星/4–5星全星级样本", "单痛点差评提及数", "差评分母与全有效样本分母"],
        [
            "按 1–2 星、3 星、4–5 星自动分桶，禁止只抓差评忽略好评。",
            "计算每个痛点的差评占比与全样本占比双分母。",
            "差评占比看似高但全样本占比极低（如 <2%）的偶发抱怨自动拦截。",
        ],
        [
            "一共才 5 条差评，其中 3 条吐槽颜色略深，就被当成 60% 致命大痛点大动干戈。",
        ],
        "评论样本不足或缺少全样本分母时标待补证，不作为大额开模依据。",
        ["pb04-pain-point", "voc-reddit-lead", "starsky-s1-quick"],
        "backend/app/core/demand_growth_guard.py::stratify_amazon_reviews",
    ),
    _card(
        "XP-15", "同形态直接竞品属性空白矩阵与伪空白拦截", "stage_3_review_prd", "C",
        ["semi_standard", "standard", "bundle_gift"],
        "同形态直接竞品属性矩阵与无证据功能堆砌拦截口径 · micro_innovation::build_gap_matrix",
        "只在同形态直竞池里找真正的结构/规格空白，拦截“本来就没人要”的伪空白与无评论支撑的功能堆砌。",
        "规划微创新差异化卖点、写产品 PRD 方案时使用。",
        ["同形态直竞属性矩阵", "各空白点对应的评论/搜索佐证", "CMF 颜色外观归并"],
        [
            "先排除错形态竞品，在纯直竞池中比对规格与材质分布。",
            "每个候选空白点必须挂接真实评论痛点或搜索证据，零证据堆砌直接拦截。",
            "纯颜色/花纹微调归并入 CMF，不伪装成结构创新。",
        ],
        [
            "看到竞品都没加蓝牙/LED 灯就以为是蓝海空白，其实用户根本不想要。",
        ],
        "直竞池样本不全或空白点缺少评论佐证时停留在待验证。",
        ["pb04-pain-point", "starsky-s1-quick"],
        "backend/app/core/micro_innovation.py::build_gap_matrix",
    ),
    _card(
        "XP-16", "微创新三层可追溯 PRD（痛点→改动→BOM→验收）", "stage_3_review_prd", "C",
        ["semi_standard", "high_ticket_bulky", "accessory_consumable"],
        "微创新痛点→结构改动→BOM→工厂验收追溯链引擎 · micro_innovation::build_traceability_prd",
        "打样规格必须一条链穿透“用户痛点 → 结构改动 → BOM 零件材质公差与成本增量 → 工厂验收方法”，并锁定配置版本防错表。",
        "准备向工厂下打样单、做微创新改款开发时必用。",
        ["痛点 ID", "结构改动与部件", "BOM 材质/公差/增量成本", "配置版本与包装版本锁定"],
        [
            "为每条打样动作建立四段追溯链，过滤模糊口号（如“加强质量”）。",
            "检查目标售价、包装规格与报价表跨表版本一致。",
            "打样回寄后逐条按验收标准实测打勾。",
        ],
        [
            "给工厂发一句“帮我做厚一点好一点”，无公差、无测法、无成本红线。",
        ],
        "追溯链不完整或跨表版本冲突时暂停打样放行。",
        ["pb04-pain-point", "starsky-s1-quick"],
        "backend/app/core/micro_innovation.py::build_traceability_prd",
    ),
    _card(
        "XP-18", "用用户愿付的价差判断小改款是否值得做", "stage_3_review_prd", "D",
        ["semi_standard", "high_ticket_bulky", "bundle_gift"],
        "同品牌梯队改款愿付价差与单位净增贡献核算公式 · xp_gap_evaluators::eval_xp18",
        "不要为了微创新而微创新！必须在同品牌/同功能梯度下算清楚“消费者多付的钱扣掉增量成本/佣金/FBA后，单件净利是不是真变高了”。",
        "评估加材质、加配件、改工艺或做升级款是否划算时必用。",
        ["基准款与升级款同组对照售价", "是否同品牌梯队与同件数", "增量采购成本/佣金/物流", "净增单位贡献"],
        [
            "确保对照的基准款与升级款属于同一核心功能、相近品牌力与相同套装件数。",
            "计算消费者愿付价差（升级价 − 基准价）。",
            "扣除增量采购、亚马逊佣金差额与物流增量，净增贡献 > 0 才值得改款。",
        ],
        [
            "拿白牌基础款去比头部大牌升级款的价格，把品牌溢价误算成小改款溢价。",
            "改款多花 ¥12 成本，售价只能多卖 $1，扣完佣金反而倒亏。",
        ],
        "跨品牌/跨件数错位对比或缺少增量成本时返回待验证；净增贡献 ≤ 0 直接判暂缓改款（falsified）。",
        ["pb04-pain-point", "kc-quant02-high-ticket"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp18",
    ),
    _card(
        "XP-27", "真实物理规格 CT 与零尺寸清洗（防假参数写进文案）", "stage_3_review_prd", "C",
        ["general", "semi_standard", "high_ticket_bulky", "accessory_consumable"],
        "物理规格实测参数锁证与零尺寸防污染工程规范 · prd_sampling::build_product_ct",
        "把“是什么/不是什么”、展开净尺寸、折叠外包装三边与毛重按证据等级锁死，严禁把未实测或 0 尺寸假数据放进文案和算价。",
        "录入产品参数、准备打样核对包规及后续交给文案/视觉制作前必用。",
        ["产品定义（是什么/不是什么）", "实测展开尺寸", "实测外包装长×宽×高 cm 与毛重 kg", "同 SKU 阶梯含税报价"],
        [
            "剔除 0 尺寸占位并检查展开尺寸与外包装尺寸逻辑冲突。",
            "未核实参数一律标记禁止进入 Listing 文案。",
            "外包装实测尺寸回填后立即联动重算真实 FBA 档位。",
        ],
        [
            "直接抄 1688 页面混搭 SKU 的最低价和未核实尺寸算利润，发过去 FBA 账单翻倍。",
        ],
        "未回填实测外包装三边毛重时，物流只能标注默认估算且主结论封顶有条件做。",
        ["pb04-pain-point", "six-gates", "starsky-s1-quick"],
        "backend/app/core/prd_sampling.py::build_product_ct",
    ),
    _card(
        "XP-32", "4–5星必保核心价值点锁定（改款绝不弄丢原优点）", "stage_3_review_prd", "C",
        ["general", "semi_standard", "non_standard"],
        "4–5 星好评高频核心价值点保护统计口径 · demand_growth_guard::stratify_amazon_reviews",
        "解决 1–2 星差评时，绝不能把买家在 4–5 星反复夸赞的核心体验（如轻便、好装、手感好）给改没了。",
        "做评论分析、定改款方案与样品体验验收时必用。",
        ["4–5星高频正向评价主题", "拟改款动作对原优点的副作用评估"],
        [
            "从 4–5 星评论中提炼排名前 3 的不可破坏核心价值点。",
            "每项结构微创新必须自查是否破坏了安装便捷性、重量、收纳体积等原优点。",
        ],
        [
            "为了解决“不够结实”把轻便折叠款改成厚重死板款，结果失去核心购买人群。",
        ],
        "未拉取 4–5 星好评样本时需提示补采全星级评论。",
        ["pb04-pain-point", "voc-reddit-lead", "starsky-s1-quick"],
        "backend/app/core/demand_growth_guard.py::stratify_amazon_reviews",
    ),
    _card(
        "XP-34", "双闸口样品体验一票否决（未过实测体验禁止放行）", "stage_3_review_prd", "C",
        ["semi_standard", "standard", "high_ticket_bulky", "accessory_consumable"],
        "样品真实场景体验测试与致命缺陷硬闸门引擎 · prd_sampling::evaluate_dual_gates",
        "打样回来必须真刀真枪在真实场景下测完核心任务；只要存在未关闭的致命体验缺陷，样品体验闸口一票否决，严禁带病大货。",
        "收到工厂样品后、决定是否下首批试单前必用。",
        ["样品实测记录", "是否触发致命缺陷一票否决项", "缺陷关闭复测证据"],
        [
            "按真实场景与工厂验收标准逐条盲测样品。",
            "出现致命缺陷立即触发硬闸门暂停（hard_gate_paused），直至改样复测通过。",
        ],
        [
            "样品有一点小漏水/卡顿，心存侥幸觉得“大货让工厂注意下就行”直接下单。",
        ],
        "未完成样品实测记录前，闸口保持待验证；致命缺陷未关闭则主结论强制降档不做。",
        ["six-gates", "pb04-pain-point"],
        "backend/app/core/prd_sampling.py::evaluate_dual_gates",
    ),
    _card(
        "XP-41", "用目标场景定义可感知的样品改进", "stage_3_review_prd", "D",
        ["semi_standard", "accessory_consumable", "bundle_gift"],
        "原版直竞与改版样品同场景量化对照验收口径 · xp_gap_evaluators::eval_xp41",
        "样品好不好不是嘴上吹的，必须把原版竞品和改版样品放在同一个真实使用场景里对照测：失败次数、操作步数、适配范围是否可感知变好。",
        "打样对照验收、检验微创新是否真实可感知时必用。",
        ["真实对照测试场景", "原版 vs 改版失败次数/操作步数/兼容范围对比", "增量采购成本与交期影响"],
        [
            "买回主流直竞原版与我方改版样品做同场景同人实测对比。",
            "记录失败次数、安装步数、兼容尺寸等可量化可感知改善。",
            "结合增量采购成本和交期判断是否值得保留该改动。",
        ],
        [
            "只改了表面压花、换个配色或加个无用贴纸，核心使用失败率毫无改善。",
        ],
        "缺少原版对照实测或未回填增量成本/交期时返回待验证；核心指标零改善判证伪。",
        ["pb04-pain-point", "starsky-s1-quick"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp41",
    ),
    _card(
        "XP-56", "选品 PRD 增量交接星空 S1（不破坏 02_方向初筛五轴封印）", "stage_3_review_prd", "C",
        ["general", "semi_standard", "standard"],
        "选品打样 PRD 与合规黑名单平级导出规范 · starsky_export_service::export",
        "打样 PRD、痛点追溯与合规黑名单以平级文件增量交付给下游 Listing 文案和视觉设计，确保主流程五轴评分封印不被篡改。",
        "单品验证通过、准备导出到星空 S1 交给下游文案/作图/广告链路时使用。",
        ["已校验的 prd_sampling.json", "原 02_方向初筛.yaml 保持原样"],
        [
            "确认 PRD 中的产品 CT 参数与合规黑名单已核对完毕。",
            "平级导出 03_微创新PRD与打样规格 与 04_compliance_blacklist.yaml。",
        ],
        [
            "手动改写 02_方向初筛.yaml 的五轴评分结果导致下游封印校验冲突。",
        ],
        "未初始化 PRD 时只导出标准 02_方向初筛.yaml，不阻断白牌速通。",
        ["starsky-s1-quick", "pb04-pain-point"],
        "backend/app/service/starsky_export_service.py::StarskyExportService.export",
    ),

    # ---------- Stage 4: 市场成长与竞争格局 (15 张) ----------
    _card(
        "XP-02", "同站点同场景重建直接竞品池", "stage_4_growth_competition", "C",
        ["general", "standard", "semi_standard", "non_standard"],
        "同站点同形态直接竞品池去噪与父体去重统计口径 · xp_gap_evaluators::eval_xp02",
        "原始搜索页和类目榜里往往混着大量错形态产品；必须按“同用途、同核心结构、同搜索意图”去噪并按父体去重，重算直竞池。",
        "任何市场容量、均价、评论门槛、集中度计算之前必用。",
        ["原始榜单样本列表", "同用途/同结构/同意图判定", "父体去重标识", "未知子体销量标记"],
        [
            "剔除错形态噪音（如按摩枕榜里混入筋膜枪），明确标记“原混池统计作废”。",
            "同父体多变体去重，避免一个链接刷屏虚高链接数。",
            "按纯净直竞池重算均价、评论中位数、头部集中度；未知子体销量单列不瞎猜。",
        ],
        [
            "直接拿关键词前 50 混杂榜单算均价，把 $129 错形态机器拉高了 $25 产品的均价预期。",
        ],
        "清洗后有效直接竞品数不足时返回待验证，提示扩充同形态检索样本。",
        ["starsky-s1-quick", "dual-market-niche", "pb02-zero-to-one"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp02",
    ),
    _card(
        "XP-05", "先拆变体，再判断真正拉动销量的属性", "stage_4_growth_competition", "C",
        ["semi_standard", "non_standard", "standard", "accessory_consumable"],
        "亚马逊父子变体同窗销量与留评贡献拆解口径 · xp_gap_evaluators::eval_xp05",
        "父体月销 3000 可能是靠某一个经典颜色/尺寸卖出来的，绝不能直接假设你要做的那个冷门规格也在畅销。",
        "竞品存在多颜色、多尺寸、多件装等父子体结构时必用。",
        ["父体总销量与上架时长", "各子体同窗销量或留评占比", "拟做目标子规格的真实占比"],
        [
            "按同窗子体销量或按上架时长归一化的留评占比拆解各变体贡献。",
            "识别真正拉动 70%+ 销量的主力尺寸/颜色/件数。",
            "若目标拟做规格占比极低，直接证伪“该规格畅销”假设。",
        ],
        [
            "看到父体畅销就照着其中一个好看的小众颜色/冷门尺寸开大货。",
        ],
        "子体数据不可拆时保留父体数据并标待验证，仅允许小批多色对照测款。",
        ["pb01-jingpu", "pb04-pain-point", "starsky-s1-quick"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp05",
    ),
    _card(
        "XP-06", "把新品占比作为观察项并复查反常增长", "stage_4_growth_competition", "C",
        ["general", "seasonal", "semi_standard", "non_standard"],
        "新品占比观察与大促脉冲/非促基线回落复核口径 · xp_gap_evaluators::eval_xp06",
        "低评论新品突然暴涨不一定是“好进入的蓝海”，很可能是大促周、秒杀或一次性站外放量脉冲，促后就跌回原地。",
        "看到新品榜或榜单里出现多个低评论高销量黑马链接时必用。",
        ["新品数量/销量占比", "低评新品跨期销量序列", "大促周/站外放量标注", "促后回落基线对比"],
        [
            "将新品占比仅作观察线索，不直接当成放行分数。",
            "复查黑马新品在非促销周的持续动销和 BS 排名稳定性。",
            "仅促销周突增随后跌回原基线时，判定持续自然增长证伪。",
        ],
        [
            "把 Prime Day / 站外清仓脉冲当成市场爆发窗口，追高进场接盘。",
        ],
        "缺少跨期历史或促销曝光字段时返回待验证，主流程封顶有条件做。",
        ["blue-ocean-scan", "dual-market-niche", "starsky-s1-quick"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp06",
    ),
    _card(
        "XP-13", "市场集中度（品牌 CR3/CR5 & 商品垄断）红线", "stage_4_growth_competition", "C",
        ["general", "standard", "high_ticket_bulky"],
        "method_lab v3.1 market 组 / R04 品牌集中度规则",
        "核查 Top 3/Top 5 品牌与单品销量占比，防止一头扎进已被一两家大牌锁死流量的垄断市场。",
        "所有常规选品主流程竞争度评估自动执行。",
        ["Top3/Top5 品牌销量占比", "Top3 ASIN 销量占比", "Amazon 自营占比"],
        [
            "在净化后的直竞池计算品牌 CR3/CR5 与单品 CR3。",
            "识别头部品牌是否同时垄断核心自然词前排。",
        ],
        [
            "大盘月销很大，但前 3 名品牌吃掉 80% 份额且品牌词占比极高。",
        ],
        "缺少品牌分布数据时规则记缺数据并降低置信度。",
        ["blue-ocean-scan", "pb02-zero-to-one", "six-gates"],
        "backend/app/core/rules.py::R04",
    ),
    _card(
        "XP-23", "用价格两端的异常销量筛出可验证的溢价", "stage_4_growth_competition", "C",
        ["high_ticket_bulky", "semi_standard", "bundle_gift"],
        "同形态价带异常高价高销样本与白牌可复制溢价校验口径 · xp_gap_evaluators::eval_xp23",
        "在同形态市场中寻找“卖得比均价贵一截、销量却反常高”的款，但必须先剥离大牌效应与短脉冲，确认是结构/材质带来的可复制溢价。",
        "想做高客单或升级款突围、验证市场是否愿意为高价买单时使用。",
        ["同形态价带分布与异常高价高销样本", "是否强品牌溢价/站外脉冲", "可归因的结构或材质升级", "扣成本后净贡献对比"],
        [
            "标出高于同类均价但销量进入前列的价格异常点。",
            "剥离头部强品牌光环与短期站外放量因素。",
            "核实其高价是否来自明确结构/材质升级且扣除成本后单件贡献更高。",
        ],
        [
            "把知名国民大牌的商标溢价当成白牌也能卖高价的证据。",
        ],
        "归因要素不可拆时返回待验证；若高价畅销 100% 来自强品牌或短脉冲直接判白牌溢价证伪。",
        ["kc-quant02-high-ticket", "pb04-pain-point"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp23",
        trigger_mode="category",
    ),
    _card(
        "XP-24", "用主题的供给份额和销量份额交叉筛非标款", "stage_4_growth_competition", "C",
        ["non_standard", "seasonal"],
        "非标视觉品主题销量份额 vs 链接供给份额交叉矩阵口径 · xp_gap_evaluators::eval_xp24",
        "做窗帘、挂画、地毯、抱枕等非标视觉品，不能只看总大盘，要按主题/风格对比“销量份额 vs 链接供给份额”，找出供不应求的高转化主题。",
        "选非标视觉品、家居纺织、图案装饰、风格化礼品时必用。",
        ["同窗非标主题列表", "各主题销量份额与链接供给份额", "单一头部 ASIN 占比", "季节脉冲剥离校验"],
        [
            "在同一时间窗、同一分母下统计各视觉主题的销量份额与供给链接份额。",
            "锁定“销量份额显著高于供给份额”的错配机会主题。",
            "剔除单一超级爆款垄断和过季节日脉冲，确认主题整体真实起量。",
        ],
        [
            "一个主题销量份额高，拆开一看 90% 全是一个老链接卖出来的，其它新链接全零蛋。",
            "把万圣节刚过时的历史销量份额当成日常主题去铺货。",
        ],
        "缺少同窗完整主题样本时返回待验证；剔除单头部或过季后优势消失判证伪。",
        ["pb01-jingpu", "dual-market-niche"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp24",
        trigger_mode="category",
    ),
    _card(
        "XP-25", "评论门槛分布与新链接可进入性分层", "stage_4_growth_competition", "C",
        ["general", "standard", "pb02-zero-to-one"],
        "method_lab v3.1 market 组 / R05 评论门槛规则",
        "不只看平均评论数（容易被 1 个 5 万评老祖宗拉歪），重点看评论中位数与 100 评以下仍能出单的真实链接比例。",
        "所有选品评估新品冷启动难度与推广成本时自动执行。",
        ["直竞评论中位数", "低评（≤100/≤150评）有效出单链接占比", "前排自然位评论分布"],
        [
            "使用评论中位数而非均值评估真实进入门槛。",
            "核查首页是否存在低评论但稳定出单的参照样本。",
        ],
        [
            "只看均价利润好，忽视首页清一色 3000+ 评论，新品推词 CPC 极高且转化极差。",
        ],
        "无评论分布字段时标缺数据并提示先补竞品导表。",
        ["pb02-zero-to-one", "blue-ocean-scan", "starsky-s1-quick"],
        "backend/app/core/rules.py::R05",
    ),
    _card(
        "XP-28", "把宏观体量、细分销量和产品机会分成三层", "stage_4_growth_competition", "D",
        ["general", "standard", "semi_standard", "high_ticket_bulky"],
        "宏观类目/同形态细分词簇/单款可达位次三层销量分离口径 · xp_gap_evaluators::eval_xp28",
        "严禁拿整个大类目（如“废纸篓”）的宏大市场体量乘个拍脑袋比例，来估算自己具体小形态（如“桌面迷你桶”）的月销量。",
        "做销量预估、向老板/合伙人汇报市场容量与制定首单备货量时必用。",
        ["宏观大类体量（仅作背景）", "同形态细分词簇实证销量", "单款目标位次可达销量", "是否混用宏观比例拍脑袋推导"],
        [
            "将宏观大盘、同形态细分词簇、单款可达位次销量三层严格分开列示。",
            "仅用同形态细分池里对应目标排名段位的真实竞品销量估算可达月销。",
            "拦截拿宽泛大类体量乘比例替代细分实证的无效推算。",
        ],
        [
            "说“北美收纳市场 50 亿美元，我们哪怕拿 0.01% 也能卖 50 万美元”。",
        ],
        "缺少同形态细分实证数据时返回待验证；若细分实证显示容量不足则判证伪。",
        ["starsky-s1-quick", "six-gates", "kc-quant02-high-ticket"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp28",
    ),
    _card(
        "XP-30", "价格带分层与主流成交区间锚定", "stage_4_growth_competition", "C",
        ["general", "standard", "semi_standard", "high_ticket_bulky"],
        "method_lab v3.1 cost/market 组 · P25/P50/P75 价带锚定",
        "用同形态直竞 P25/P50/P75 成交价带锚定合理定价区间，拒绝脱离市场主价带空想高毛利售价。",
        "制定建议售价、跑三情景采购红线前自动执行。",
        ["直竞 P25/P50/P75 售价", "主力销量集中在哪个价格段"],
        [
            "提取同形态直竞池 P25/P50/P75 分位售价。",
            "自动带入三情景利润引擎检验各价位下的采购上限。",
        ],
        [
            "竞品 80% 卖 $19.99–$24.99，自己为了凑毛利强行按 $34.99 算账立项。",
        ],
        "缺竞品价格分布时回退基准价 ±10% 情景并提示补采直竞表。",
        ["starsky-s1-quick", "kc-quant02-high-ticket", "pb01-jingpu"],
        "backend/app/core/cost_engine.py::calculate_three_scenarios",
    ),
    _card(
        "XP-31", "新品数量占比 vs 销量占比双份额与自营/巨头伪蓝海识别", "stage_4_growth_competition", "C",
        ["general", "standard", "semi_standard"],
        "新品数量占比 vs 销量占比双份额与自营集中度引擎 · demand_growth_guard::diagnose_demand_and_growth",
        "新品链接很多不等于新品卖得动！必须同时对比“新品数量占比”和“新品销量占比”：新链接扎堆但销量极低 + 巨头/自营压制 = 典型伪蓝海陷阱。",
        "所有选品评估市场成长状态与新品生存概率时主流程自动执行。",
        ["新品数量占比", "新品销量占比", "Amazon 自营/头部品牌份额"],
        [
            "并列核对新品数量占比与新品销量占比。",
            "识别“新链接多但吃不到销量”的炮灰型伪蓝海以及自营垄断压制。",
            "命中伪蓝海时主结论自动封顶「有条件做」并醒目提示。",
        ],
        [
            "看到上架半年内的新链接占 40% 就以为好进，没看它们加起来只分到 4% 销量。",
        ],
        "缺新品双份额字段时成长状态标记待补证。",
        ["blue-ocean-scan", "dual-market-niche", "starsky-s1-quick"],
        "backend/app/core/demand_growth_guard.py::diagnose_demand_and_growth",
    ),
    _card(
        "XP-38", "红海分母 × 蓝海分子双市场趋势交叉验证", "stage_4_growth_competition", "C",
        ["general", "standard", "semi_standard", "non_standard"],
        "dual-market-niche 方法包 · 需求上涨 × 集中度下降窗口",
        "好赛道既要大盘需求稳步向上（红海给分母），又要头部集中度松动或痛点未满足（蓝海给分子），防止进入萎缩伪蓝海。",
        "判断一个大方向/细分类目值不值得持续深耕时使用。",
        ["类目/词簇同比搜索趋势", "头部集中度变化", "新品出单与痛点集中度"],
        [
            "核查需求趋势是否处于上升或高位企稳通道。",
            "核查集中度与评论门槛是否留有新卖家切入缝隙。",
        ],
        [
            "只挑没人做的冷门词，结果整个品类需求每年下滑 30%。",
        ],
        "缺同比趋势时降级为观察态，提示拉取 2–6 年趋势线。",
        ["dual-market-niche", "pb02-zero-to-one"],
        "backend/app/core/scoring.py::decide",
    ),
    _card(
        "XP-45", "市场搜索体量与有效词簇底线（防超小众天花板）", "stage_4_growth_competition", "C",
        ["general", "standard", "semi_standard"],
        "rules.py R01 搜索量门槛 · 市场容量底线",
        "确认精准词簇具备起码的搜索体量与动销底线，防止辛苦打样、开模、备货，结果做到类目第一每天只出 2 单。",
        "所有常规选品主流程容量评估自动执行。",
        ["核心词月/周搜索量", "直竞头部前 10 平均月销"],
        [
            "核对精准形态词搜索量与前排直竞真实月销体量。",
            "区分精铺小盘（PB-01）与爆款大盘（PB-02/PB-04）的不同底线。",
        ],
        [
            "只看低竞争高毛利，忽略整个词一个月搜索量不到 300。",
        ],
        "缺少搜索量数据时标缺数据并建议通过 SIF/卖家精灵/导表补齐。",
        ["starsky-s1-quick", "pb02-zero-to-one", "pb01-jingpu"],
        "backend/app/core/rules.py::R01",
    ),
    _card(
        "XP-47", "自然流量结构与广告依赖度初判", "stage_4_growth_competition", "C",
        ["general", "standard", "semi_standard"],
        "rules.py R10 / 流量结构与推广门槛评估",
        "检查竞品流量有多少来自自然搜索词，多少靠烧高价广告硬推；防止表面有销量、一停广告就归零的“给亚马逊打工品”。",
        "评估推广难度、设定广告 ACOS 与计算广告后净利前使用。",
        ["竞品自然词/广告词占比", "核心词预估 CPC 与 CVR", "头部广告位密度"],
        [
            "核查直竞自然流量占比与关键词分散度。",
            "将预估 CPC/CVR/ACOS 带入广告后净利与采购上限测算。",
        ],
        [
            "单价 $16.99，核心词 CPC 高达 $2.40，完全算不过广告账。",
        ],
        "缺 CPC/流量结构时按保守广告占比试算并提示补采词表。",
        ["pb01-jingpu", "kc-quant02-high-ticket", "starsky-s1-quick"],
        "backend/app/core/cost_engine.py::_calc_core",
    ),
    _card(
        "XP-48", "退货率与负面体验赛道级红线预警", "stage_4_growth_competition", "C",
        ["general", "non_standard", "accessory_consumable", "high_ticket_bulky"],
        "rules.py R09 / 退货损耗率与类目退货预警",
        "高退货类目（尺码偏差、易碎、适配复杂）会吞掉全部表面毛利，必须在选品阶段就把真实退货损耗算进成本模型。",
        "评估服饰、配件、玻璃易碎品、大件或高差评品类时必用。",
        ["类目/竞品平均退货率", "高退货原因（破损/尺码/不兼容）", "退货不可二售比例"],
        [
            "调取或保守预估目标品类的退货率并计入成本模型。",
            "检查退货主因是否能通过包装/详情页/结构改进可控降低。",
        ],
        [
            "套用 3% 默认退货率算账，实际服饰/大件退货高达 15%–22% 直接亏损。",
        ],
        "无实测退货率时按类目保守退货率试算并在报告标明假设口径。",
        ["six-gates", "kc-quant02-high-ticket", "starsky-s1-quick"],
        "backend/app/core/cost_engine.py::_calc_core",
    ),
    _card(
        "XP-54", "跨年长周期 Google Trends / 市场生命阶段识别", "stage_4_growth_competition", "C",
        ["general", "seasonal", "standard", "semi_standard"],
        "demand_lifecycle / Google Trends 多年趋势识别",
        "拉长到 3–6 年看趋势线，一眼分清产品是“多年持续真成长”、“每年固定周期波浪”还是“一次性网红退潮衰退品”。",
        "判断大方向生命周期、区分长期常青品与短命网红品时必用。",
        ["多年同比趋势序列", "近 12 个月 vs 历年同期波峰波谷", "季节波动系数"],
        [
            "拉取跨年趋势数据，对比历年同期高低点。",
            "识别持续增长、稳态常青、强季节波浪或明确下行趋势。",
        ],
        [
            "只看最近 3 个月环比上涨，没发现它每年 11 月涨、1 月暴跌 80%。",
        ],
        "离线无趋势序列时成长状态标注待补证，不伪造上升结论。",
        ["seasonal-window", "dual-market-niche", "starsky-s1-quick"],
        "backend/app/core/demand_growth_guard.py::diagnose_demand_and_growth",
    ),

    # ---------- Stage 5: 精细成本、FBA、广告退货与采购上限 (6 张) ----------
    _card(
        "XP-08", "三情景精细利润与广告前/后采购双上限红线", "stage_5_cost_ceiling", "C",
        ["general", "standard", "semi_standard", "non_standard", "high_ticket_bulky"],
        "method_lab v3.1 cost 组 · 第三批利润统一口径（test_margin_targets 验证）",
        "别拿单一理想售价算毛利！按 P25/P50/P75 三情景同时算出“广告前采购上限”和“广告后采购上限”，工厂报价超红线立刻亮红灯。",
        "所有选品拿到初步报价或准备去 1688 谈价前主流程自动执行。",
        ["P25/P50/P75 售价", "佣金/FBA/头程/关税/退货/汇率", "目标毛利率与预估广告 ACOS", "当前工厂含税报价"],
        [
            "用统一成本引擎同步跑出 P25、P50、P75 三情景净利与双采购上限。",
            "拿工厂真实含税报价对比广告前/后上限红线。",
            "三情景全部超出广告前红线时，主结论直接硬拦截降档。",
        ],
        [
            "只算广告前 35% 毛利就下单，忽略广告费、关税和退货后实际每卖一单倒贴钱。",
        ],
        "物流采用默认估算（$4.50 FBA / $0 头程）时醒目预警且主结论封顶有条件做。",
        ["starsky-s1-quick", "six-gates", "kc-quant02-high-ticket"],
        "backend/app/core/cost_engine.py::calculate_three_scenarios",
    ),
    _card(
        "XP-17", "外包装尺寸阶梯敏感度与压缩降档包络测算", "stage_5_cost_ceiling", "C",
        ["high_ticket_bulky", "semi_standard", "bundle_gift", "non_standard"],
        "P0-3 cost_p75 包装压缩包络（sampling_prd_service 自动联动）",
        "外箱厚 1 厘米可能让 FBA 配送费每件暴涨 $2+！回填实测包规后自动测算压缩体积/折叠包装后的降档省费空间。",
        "大件、轻泡家居、纺织品、套装或 FBA 费用占比过高的产品必用。",
        ["实测外包装长×宽×高 cm", "实测毛重 kg", "体积重与美国站 FBA 分档边界", "压缩/真空/折叠可行性"],
        [
            "按实测长宽高和毛重计算计费重（实重 vs 体积重取大）与 US FBA 档位。",
            "检查是否卡在跳档边缘，测算压缩包装降档后的单件净利提升。",
        ],
        [
            "随便用默认 $4.50 FBA 算账，实际轻泡体积重算下来 FBA 高达 $9.20 直接亏本。",
        ],
        "缺实测包规时标记 is_estimated_fba=True，待打样回填实测尺寸自动重算。",
        ["kc-quant02-high-ticket", "pb04-pain-point", "starsky-s1-quick"],
        "backend/app/core/cost_engine.py::estimate_us_fba_from_package",
    ),
    _card(
        "XP-22", "用目标利润与周转资金反推采购上限", "stage_5_cost_ceiling", "D",
        ["general", "high_ticket_bulky", "standard", "seasonal"],
        "目标净利与账期周转峰值资金双约束采购上限公式 · xp_gap_evaluators::eval_xp22",
        "单件毛利过关还不够，还要算现金流账！结合账期、库存周转天数与手头总资金预算，取“利润上限”和“资金上限”里更保守的采购红线。",
        "高客单、高 MOQ、长海运周期或团队现金流紧张时必用。",
        ["成交净额与除采购外单位全费用", "目标利润或目标利润率", "可达月销与库存周转天数", "账期天数与团队现金总预算"],
        [
            "先算单位扣除采购前贡献，若 ≤ 0 直接置空目标单量并判证伪。",
            "分别反推“满足目标利润的采购上限”与“不爆账期峰值现金预算的采购上限”，取两者最小值。",
            "若单件利润达标但资金峰值爆预算，暂停放行并提示谈账期、降首单或压规格。",
        ],
        [
            "单件利润看着不错，结果 60 天海运+回款周期把公司全部流动资金锁死导致断货。",
        ],
        "缺除采购外全费用、周转天数或现金预算时返回待验证。",
        ["kc-quant02-high-ticket", "six-gates", "starsky-s1-quick"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp22",
    ),
    _card(
        "XP-26", "高客单双 20% 成本红线倒逼立项（KC-QUANT-02）", "stage_5_cost_ceiling", "C",
        ["high_ticket_bulky"],
        "method_packs/builtin/kc-quant02-high-ticket · 单位经济倒逼",
        "高客单蓝海品在最前端用采购成本占比与物流成本占比双红线倒逼供应链，避免后期资金重、容错率低。",
        "客单价 ≥ $49.99 或大件高资金投入选品时必用。",
        ["目标售价（≥$49.99）", "采购成本占比", "头程+FBA 物流总成本占比", "目标广告后净利率"],
        [
            "核查采购成本占比与物流占比是否控制在安全区间。",
            "配合 XP-22 与 XP-40 检验高客单现金流与退货抗冲击能力。",
        ],
        [
            "客单价 $79 看着体面，采购+海运+大件 FBA 吃掉 68%，退货 2 单白干一天。",
        ],
        "未回填真实包规与报价时仅作估算预览。",
        ["kc-quant02-high-ticket", "six-gates"],
        "backend/app/core/cost_engine.py::_calc_core",
        trigger_mode="category",
    ),
    _card(
        "XP-40", "把配送资格和退货去向列入大件成本", "stage_5_cost_ceiling", "D",
        ["high_ticket_bulky"],
        "亚马逊大件/重货配送分档与四类退货去向加权成本核算公式 · xp_gap_evaluators::eval_xp40",
        "大件/重货/多箱品最怕退货！必须把退货率拆成“正常签收 / 配件补寄 / 可二售退回 / 不可二售弃置或海外仓退件”算加权真实净贡献。",
        "大件家居、健身器材、户外家具、多箱重货选品时必用。",
        ["实测单件/多箱重量与三边", "配送资格（标准/大件/海外仓）", "退货率与四类去向比例", "各去向单件逆向成本与残值"],
        [
            "核实产品实际重量尺寸对应的配送渠道资格与理赔规则。",
            "按四类签收/退货去向加权核算真实单件净贡献。",
            "若仅拿一次正向配送费掩盖退件损耗导致真实加权贡献 ≤ 0，直接判证伪。",
        ],
        [
            "按正向 FBA 费用算出每单赚 $12，实际 12% 退货全部不可二售弃置，平均每单净亏 $3。",
        ],
        "缺少实重三边、大件退件费率或理赔资格时返回待验证，禁止按普通小件估算放行。",
        ["kc-quant02-high-ticket", "six-gates"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp40",
        trigger_mode="category",
    ),
    _card(
        "XP-50", "目标毛利率与广告盈亏平衡 ACOS 反推", "stage_5_cost_ceiling", "C",
        ["general", "standard", "semi_standard", "non_standard"],
        "cost_engine.py · 盈亏平衡 ACOS 与广告安全边际",
        "明确算出一款产品“广告费最多能烧到多少 ACOS 才不亏钱”，确保实际类目 CPC 下有足够推广安全边际。",
        "所有选品利润测算与后续 S4 广告架构定价前自动执行。",
        ["广告前毛利率", "目标广告后净利率", "预估推广期与稳态期 ACOS"],
        [
            "计算广告前毛利率即盈亏平衡 ACOS 红线。",
            "核对目标广告后净利率所允许的最大广告占比是否覆盖类目真实 CPC/CVR。",
        ],
        [
            "广告前毛利率只有 22%，所在类目稳态 ACOS 都要 28%，注定越卖越亏。",
        ],
        "无实测 CPC/CVR 时按可配保守广告率试算并标明假设。",
        ["starsky-s1-quick", "six-gates", "pb01-jingpu"],
        "backend/app/core/cost_engine.py::_calc_core",
    ),

    # ---------- Stage 6: 供应商、季节倒排、试单及复盘 (12 张) ----------
    _card(
        "XP-07", "旺季倒排最晚启动日与库存清货敞口", "stage_6_supply_trial_ledger", "C",
        ["seasonal", "bundle_gift"],
        "亚马逊季节品起量/峰值/退潮与 FBA 物流交期倒排口径 · discovery_cards::Season",
        "承接季节起量/峰值/退潮曲线，按“入仓 + 运输 + 生产 + 验样”书面时长与缓冲一步步倒推最晚启动日，赶不上立刻推迟下一窗口。",
        "准备做季节品、节日礼品、庭院/冬夏强周期品时必用。",
        ["起量/峰值/退潮/最迟可售/最早启动日", "入仓/运输/生产/验样四段书面时长与缓冲", "旺季与全年清货情景"],
        [
            "核验最迟可售日早于起量日，且四段时长均具备书面依据与缓冲。",
            "从最迟可售日倒减四段周期得出最晚启动日。",
            "若当前最早启动日已晚于最晚启动日且无更快路径，果断推迟下一窗口不硬赌。",
        ],
        [
            "拍脑袋觉得“海运 30 天来得及”，忽略打样改模+入仓上架排队导致错过旺季清仓。",
        ],
        "缺任意一段书面时长或清货情景时返回待验证，不允许乐观拍板。",
        ["seasonal-window", "six-gates"],
        "backend/app/core/discovery_cards.py::Season",
        trigger_mode="category",
    ),
    _card(
        "XP-09", "把小批试单设计成可证伪的试验", "stage_6_supply_trial_ledger", "C",
        ["general", "standard", "semi_standard", "non_standard", "high_ticket_bulky"],
        "团队最大可承受试错额反推安全首单量与 MOQ 硬门公式 · xp_gap_evaluators::eval_xp09",
        "首批试单不是赌运气，而是受控试验：先定清楚要验什么假设、团队最多亏得起多少钱、哪天复盘、什么指标补货或止损，再反推安全首单量。",
        "定款后准备下首批采购单前必用。",
        ["待验证核心假设", "工厂硬 MOQ", "单件零回收全成本与团队最大可承受损失", "补货周期/复盘日/补停线"],
        [
            "用“最大可承受损失 ÷ 单件零回收全成本”反推最大安全首单量。",
            "对比工厂硬 MOQ：若最大安全首单量 < 硬 MOQ，立即触发硬门暂停重谈 MOQ。",
            "写明复盘日及清晰的补货线与止损清仓线。",
        ],
        [
            "团队最多承受 ¥2 万试错，工厂要求 MOQ 1000 件需砸 ¥6 万，仍咬牙硬赌。",
        ],
        "缺少试验目标、损失上限或真实全费用时返回待验证；安全首单量 < 硬 MOQ 判硬门暂停。",
        ["six-gates", "starsky-s1-quick", "pb01-jingpu"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp09",
    ),
    _card(
        "XP-10", "市场、供应链和 IP 都有证据才进入立项", "stage_6_supply_trial_ledger", "C",
        ["general", "standard", "semi_standard", "high_ticket_bulky"],
        "市场需求/供应链同规格交付/目标站 IP 合规三证立项硬门 · xp_gap_evaluators::eval_xp10",
        "立项三证硬门：必须同时集齐①同形态直竞需求证据、②同规格书面报价/样品/交期、③目标站 IP 与合规核验，少一证都不能正式立项。",
        "任何产品从“深度验证/打样询价”正式进入“定款待上架”前必过硬门。",
        ["直竞需求证据", "同规格工厂书面报价/样品/交期", "目标站 IP 与合规核验结论"],
        [
            "逐门核查市场需求、同规格供应链交付、目标站 IP/合规三张硬证。",
            "核对工厂现货规格是否与代表竞品规格真的一致。",
            "三门全过才可放行立项；任一冲突直接拦截，缺任一门暂停立项。",
        ],
        [
            "市场看着好就先定款下单，专利还没查、工厂也没寄样核对真实规格。",
        ],
        "任一门未核完返回待验证暂停立项；规格不符或 IP 冲突直接硬门暂停/证伪。",
        ["six-gates", "starsky-s1-quick"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp10",
    ),
    _card(
        "XP-12", "以已验证产品为起点扩展垂直供应链", "stage_6_supply_trial_ledger", "C",
        ["semi_standard", "standard", "accessory_consumable", "non_standard"],
        "老品优质供应链复用与新品独立需求/IP 强制复检纪律 · xp_gap_evaluators::eval_xp12",
        "基于已经跑通的老品和靠谱工厂做同工艺/同材料扩款能大幅降本提速，但绝不能因为“同厂有现货”就跳过新候选品在美国站的独立需求与 IP 核验。",
        "在选品台账点击「复用此品模板测新款」或基于老供应商扩品时必用。",
        ["已验证老品材料/工序/优质工厂资产", "新候选品 US 独立需求核验", "新候选品独立 IP 核验", "新规格打样核实"],
        [
            "一键复用老品的包规、头程口径、目标毛利与优质工厂档口资源。",
            "强制对新候选品独立核查 US 站内需求、IP 风险与新规格打样。",
            "仅凭同厂现成货而未核需求/IP 时禁止直接上新。",
        ],
        [
            "合作工厂推荐一个新款现货，碍于熟人关系没查美国站需求和专利就直接发了一批。",
        ],
        "缺目标站需求、IP 或新规格打样核实时返回待验证；需求已证伪直接判证伪。",
        ["pb01-jingpu", "pb04-pain-point", "starsky-s1-quick"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp12",
        trigger_mode="category",
    ),
    _card(
        "XP-33", "供应商 7 维评厂与 5 项硬证锁分机制", "stage_6_supply_trial_ledger", "C",
        ["general", "semi_standard", "standard", "high_ticket_bulky"],
        "method_lab v3.1 supplier 组 / P0-3 7维评厂 5 项硬证",
        "评工厂不能凭聊天感觉打高分！必须收齐“营业执照、同 SKU 含税阶梯报价、寄样质检、书面交期、公私模/图片权属”5 项硬证才解锁 7 维总分。",
        "1688 搜款筛厂、询价对比多家工厂与打样评估时必用。",
        ["5 项硬证勾选状态", "价格/MOQ/定制/打样/交期/跨境配合/品控 7 维评分"],
        [
            "逐家核实并勾选 5 项硬证，缺任一项自动锁定总分不参与放行排名。",
            "5 项硬证齐备后计算 7 维综合分并联动交付闸口。",
        ],
        [
            "工厂客服回复快就给打 4.8 分，连营业执照和同规格含税阶梯价都没拿到。",
        ],
        "5 项硬证未齐备时综合分置空，交付闸口保持待验证。",
        ["six-gates", "pb04-pain-point", "starsky-s1-quick"],
        "backend/app/core/prd_sampling.py::evaluate_supplier_7d",
    ),
    _card(
        "XP-35", "首个进入结论应绑定团队资源与可承受试错", "stage_6_supply_trial_ledger", "C",
        ["general", "standard", "semi_standard", "high_ticket_bulky"],
        "入场首判快照绑定团队资金/推广位次与停项线风控口径 · xp_gap_evaluators::eval_xp35",
        "没有脱离团队资源的好产品！首判必须同时写下入场快照：目标价带评价门槛、团队资金与推广可达位次、最大可承受试错额与停项线。",
        "做出“做/不做/放弃”首次决策并录入台账时必用。",
        ["首判入场快照（原假设）", "目标价带头部评价与资金门槛", "团队当前可用资金与推广可达位次", "最大试错额与停项线"],
        [
            "核对目标价带头部所需的评价/推广资金门槛是否超出团队当前能力上限。",
            "若明显超出团队可达上限，预警缩小验证范围或降级暂停。",
            "将首判快照原样锁定在选品台账中供日后复盘对照。",
        ],
        [
            "3 人小团队手头 8 万预算，看着大卖月销 5000 的标品眼红，硬冲首页 5000 评红海。",
        ],
        "缺少入场快照或预算/停项线时返回待验证；资源明显超限时判硬门暂停预警。",
        ["six-gates", "starsky-s1-quick", "pb02-zero-to-one"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp35",
    ),
    _card(
        "XP-36", "季节品起量/峰值/退潮三节点与全年淡季抗跌评估", "stage_6_supply_trial_ledger", "C",
        ["seasonal", "bundle_gift"],
        "亚马逊多年同周季节趋势三节点与淡旺季比锚定口径 · seasonal-window / discovery_cards::Season",
        "为季节品精确标定起量周、峰值周、退潮周，并区分“旺季爆发+淡季也能稳卖的偏季品”与“过季归零的纯赌货季节品”。",
        "所有带季节/节日属性的产品在倒排档期（XP-07）之前必用。",
        ["起量周/峰值周/退潮周", "淡旺季销量比", "当年距起量周剩余周数"],
        [
            "从多年历史曲线标出起量、峰值、退潮三个锚点。",
            "判断是否具备淡季承接能力，并将三节点传给 XP-07 倒排最晚启动日。",
        ],
        [
            "把退潮前 2 周当成起量期，货刚入仓旺季已经结束。",
        ],
        "缺少三节点历史数据时不得直接按常青品测算周转。",
        ["seasonal-window", "starsky-s1-quick"],
        "backend/app/core/discovery_cards.py::Season",
        trigger_mode="category",
    ),
    _card(
        "XP-44", "复用历史工作簿前检查外链和公式结果", "stage_6_supply_trial_ledger", "D",
        ["general", "standard", "semi_standard", "non_standard"],
        "Excel 历史工作簿外链断链与公式错值前置体检规范 · xp_gap_evaluators::eval_xp44",
        "复用自己或同事的旧 Excel 选品表/算价表前，先查有没有外部工作簿断链、`#REF!/#DIV/0!/#VALUE!/#N/A` 错值或公式无缓存值。",
        "导入 `.xlsx/.xlsm` 竞品表、词表或复用历史算价工作簿时自动执行。",
        ["公式错误单元格列表", "外部工作簿断链引用（如 [1] / 盘符路径）", "公式无缓存值检测", "是否有原始源表可重算"],
        [
            "扫描工作簿全部单元格的公式错误串与外部链接引用。",
            "发现外链断链、错值或无缓存值且缺源表重算时，拦截直接放行并标明污染位置。",
        ],
        [
            "复用去年留下的成本表，里面汇率单元格链接着同事电脑桌面的文件已经变成 #REF!。",
        ],
        "存在未修复断链或公式错误时禁止放行结论，需补源表重算后重新导入。",
        ["starsky-s1-quick", "six-gates"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp44",
        trigger_mode="category",
    ),
    _card(
        "XP-49", "供应商交付硬闸口（交期、MOQ 与产能留痕）", "stage_6_supply_trial_ledger", "C",
        ["general", "semi_standard", "high_ticket_bulky", "seasonal"],
        "P0-3 双闸口 Gate B 供应商交付校验",
        "除了样品好用，供应商必须具备书面交期、匹配团队试错能力的 MOQ、清晰公私模归属，才能通过交付硬闸口。",
        "打样完成准备下试单前必过双闸口之一。",
        ["5项硬证完备状态", "书面交期天数", "工厂硬 MOQ 与试单上限匹配度"],
        [
            "确认至少 1 家工厂补齐 5 项硬证并具备书面交期承诺。",
            "检查交期是否满足季节窗口（XP-07）且 MOQ 不超首单止损线（XP-09）。",
        ],
        [
            "样品满意但工厂大货排期要 60 天且拒绝签书面交期，上线后旺季断货。",
        ],
        "未补齐书面交期或 5 项硬证前，交付闸口保持待验证。",
        ["six-gates", "pb04-pain-point"],
        "backend/app/core/prd_sampling.py::evaluate_dual_gates",
    ),
    _card(
        "XP-51", "合规尺子五维初筛与 IP 整改放行条件", "stage_6_supply_trial_ledger", "B/C",
        ["general", "standard", "semi_standard", "non_standard", "accessory_consumable", "high_ticket_bulky"],
        "商标/专利/版权/安规认证/站内禁限售五维合规硬尺子 · xp_gap_evaluators::eval_xp51",
        "商标词、外观/发明专利、图片文案版权、材质安规认证（CPC/FDA/EPA/FCC/UL）、站点禁限售五维逐一过尺；严禁拿“1688公模在售/普通搜不到/直接用工厂图”当免死金牌！",
        "任何产品立项、打样或移交下游 Listing 前必过五维硬尺子。",
        ["商标词核验", "外观/发明专利核验", "图片与文案版权核验", "材质与安规认证核验", "美国站禁限售核验"],
        [
            "五维逐一填写官方检索或认证证据。",
            "系统自动拦截三大错误豁免借口（1688公模在售、普通搜索无结果、直接用供应商详情图）。",
            "存在高风险冲突未整改时硬门暂停；整改复检或五维均有证据后方可放行。",
        ],
        [
            "供应商说“大家都在 1688 卖这个公模，肯定没专利”，上架半个月被 TRO 冻结资金。",
            "在亚马逊普通搜一下没看到一样的外形就以为无专利。",
            "直接拿 1688 工厂发来的美工图上架，被原图版权方投诉下架。",
        ],
        "任一维度缺有效证据或使用了无效豁免借口时一律维持待验证/需整改；存在未整改高风险冲突直接硬门暂停。",
        ["six-gates", "starsky-s1-quick", "pb04-pain-point"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp51",
    ),
    _card(
        "XP-52", "来源账本、内容指纹与三层不混的知识治理纪律", "stage_6_supply_trial_ledger", "D",
        ["general", "standard", "semi_standard", "non_standard"],
        "数据来源指纹去重与方法规则/历史案例/当期实测三层隔离规范 · xp_gap_evaluators::eval_xp52",
        "同一份报表不要反复导入重复加分；更不能把“历史案例参考运费/报价”混充成“当期实测数据”来给今天的新品放行！",
        "多源合并、台账沉淀复盘与复用历史案例参数时必用。",
        ["各证据来源标识与采样时间", "内容指纹去重核验", "分层标注（方法规则 / 历史案例参考 / 当期实测）"],
        [
            "按内容指纹去重，防止同一份导出表被重复计入多重佐证。",
            "强制隔离方法规则、历史案例参考值、当期实测数据三层。",
            "拦截拿历史案例旧估价冒充当期实测数据放行的违规操作。",
        ],
        [
            "把 2024 年案例里的旧海运单价和旧 FBA 费直接当成本月实测成本通过立项。",
            "同一份卖家精灵表格导入 3 次，误以为有 3 个独立证据支持。",
        ],
        "缺少来源时间或指纹时返回待验证；三层混用直接判证据冲突/证伪拦截。",
        ["starsky-s1-quick", "six-gates"],
        "backend/app/core/xp_gap_evaluators.py::eval_xp52",
    ),
    _card(
        "XP-55", "淘汰防坑复盘库与首判快照留痕", "stage_6_supply_trial_ledger", "C",
        ["general", "standard", "semi_standard", "non_standard", "seasonal", "accessory_consumable", "bundle_gift", "high_ticket_bulky"],
        "selection_ledger.py · 淘汰归类、首判快照与双 Sheet 复盘导出",
        "淘汰掉的品比做成的品更有价值！每次放弃都记下结构化死因（伪需求/无利/侵权/巨头/赶不上档期）和首判快照，半年后绝不再踩同一个坑。",
        "在选品台账将任何候选流转至「淘汰复盘库」或阶段复盘时自动生效。",
        ["淘汰类别（7大死因）", "具体复盘原因", "首判入场快照保留"],
        [
            "流转至淘汰复盘库时选择结构化死因并记录一句防坑复盘。",
            "导出台账 Excel 时自动生成独立「淘汰防坑复盘库」Sheet 供团队定期回看。",
        ],
        [
            "看过 50 个品随手关掉网页，三个月后又把同一个伪需求品重新打了一遍样。",
        ],
        "即使未填写淘汰原因也保留首判快照，提示补齐防坑复盘说明。",
        ["starsky-s1-quick", "six-gates"],
        "backend/app/core/selection_ledger.py::build_xlsx_bytes",
    ),
]

XP_CARD_MAP: Dict[str, Dict[str, Any]] = {c["card_id"]: c for c in XP_CARDS_LIST}


def verify_registry_integrity() -> Dict[str, Any]:
    """启动/测试自检：确认 XP-01..XP-56 连续 56 张卡一张不落且 6 阶段计数精确。"""
    expected_ids = {f"XP-{i:02d}" for i in range(1, 57)}
    actual_ids = {c["card_id"] for c in XP_CARDS_LIST}
    missing = sorted(expected_ids - actual_ids)
    extra = sorted(actual_ids - expected_ids)
    stage_counts: Dict[str, int] = {s["id"]: 0 for s in STAGES}
    for c in XP_CARDS_LIST:
        stage_counts[c["stage_module"]] = stage_counts.get(c["stage_module"], 0) + 1
    mismatched_stages = {
        s["id"]: {"expected": s["expected_count"], "actual": stage_counts.get(s["id"], 0)}
        for s in STAGES
        if stage_counts.get(s["id"], 0) != s["expected_count"]
    }
    return {
        "ok": not missing and not extra and len(XP_CARDS_LIST) == 56 and not mismatched_stages,
        "total": len(XP_CARDS_LIST),
        "missing": missing,
        "extra": extra,
        "stage_counts": stage_counts,
        "mismatched_stages": mismatched_stages,
    }


def list_catalog(
    *,
    stage: Optional[str] = None,
    product_type: Optional[str] = None,
    tier: Optional[str] = None,
    grade: Optional[str] = None,
    q: Optional[str] = None,
) -> Dict[str, Any]:
    """按阶段、适用产品形态、运行层级、证据等级与关键词筛选 56 卡目录。"""
    items = [deepcopy(c) for c in XP_CARDS_LIST]
    if stage and stage != "all":
        items = [c for c in items if c["stage_module"] == stage]
    if product_type and product_type != "all":
        items = [c for c in items if product_type in c["product_types"] or "general" in c["product_types"]]
    if tier and tier != "all":
        items = [c for c in items if c["execution_tier"] == tier]
    if grade and grade != "all":
        g_up = grade.upper()
        items = [c for c in items if g_up in str(c["evidence_grade"]).upper()]
    if q and q.strip():
        needle = q.strip().lower()
        def _hit(c: Dict[str, Any]) -> bool:
            hay = " ".join([
                c["card_id"], c["title"], c["plain_summary"], c["when_to_use"],
                c["source_refs"], " ".join(c["decision_steps"]), " ".join(c["anti_patterns"]),
            ]).lower()
            return needle in hay
        items = [c for c in items if _hit(c)]

    stage_summary = []
    for s in STAGES:
        cnt = sum(1 for c in XP_CARDS_LIST if c["stage_module"] == s["id"])
        matched = sum(1 for c in items if c["stage_module"] == s["id"])
        stage_summary.append({**s, "total_count": cnt, "filtered_count": matched})

    product_summary = []
    for p in PRODUCT_TYPES:
        cnt = sum(1 for c in XP_CARDS_LIST if p["id"] in c["product_types"])
        product_summary.append({**p, "direct_count": cnt})

    return {
        "version": CATALOG_VERSION,
        "source_edition": SOURCE_EDITION,
        "total_cards": len(XP_CARDS_LIST),
        "filtered_count": len(items),
        "replay_verified_count": sum(1 for c in XP_CARDS_LIST if c["execution_tier"] == "replay_verified"),
        "static_guide_count": sum(1 for c in XP_CARDS_LIST if c["execution_tier"] == "static_guide"),
        "stages": stage_summary,
        "product_types": product_summary,
        "cards": items,
    }


def get_card(card_id: str) -> Optional[Dict[str, Any]]:
    cid = str(card_id or "").strip().upper()
    if cid.startswith("XP") and not cid.startswith("XP-"):
        cid = "XP-" + cid[2:].zfill(2)
    c = XP_CARD_MAP.get(cid)
    return deepcopy(c) if c else None
