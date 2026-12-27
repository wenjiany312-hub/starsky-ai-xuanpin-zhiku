# -*- coding: utf-8 -*-
"""补齐 24 张差集卡确定性三态校验器 + 第 4 批 4 张原卡友好表单适配器（纯计算，不联网）。

严格遵循证据优先校验纪律：
- 无原卡通用阈值时绝不硬写拍脑袋数字；
- 缺关键字段统一返回 `pending_verification`（待验证）；
- 命中原卡反例明确返回 `falsified`（证伪）、`hard_gate_paused`（硬门暂停）或 `evidence_conflict`（证据冲突）；
- 证据闭环返回 `evidence_supported`（证据支持）；
- 同时为 26 张可交互校验卡 + 2 张静态核查清单卡（XP-42 / XP-53）提供结构化中文表单定义与“支持 / 证伪 / 缺证”三态示范样例，
  让前端彻底告别手写原始 JSON！
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import json
import re
from typing import Any, Callable, Dict, List, Optional

from app.core import discovery_cards
from app.core.xp_catalog_registry import STATIC_CHECKLISTS, get_card

STATE_LABELS: Dict[str, str] = {
    "evidence_supported": "证据支持",
    "falsified": "已证伪 / 拦截",
    "hard_gate_paused": "硬闸门暂停",
    "evidence_conflict": "证据冲突 / 禁止混并",
    "pending_verification": "待补证 / 暂缓",
}

_FORMULA_ERR_TOKENS = ("#REF!", "#DIV/0!", "#VALUE!", "#N/A", "#NAME?", "#NUM!", "#NULL!")
_EXTERNAL_LINK_RE = re.compile(r"(\[[^\]]+\.xlsx?m?\]|[A-Za-z]:\\|\\\\|/Users/|/Volumes/|http://|https://)", re.IGNORECASE)
_BAD_IP_EXCUSES = (
    "1688公模", "公模在售", "大家都在卖", "工厂说没专利",
    "普通搜索无结果", "亚马逊搜不到", "随便搜了下",
    "直接用供应商详情图", "直接用工厂图", "供应商给的图",
)


def _num(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return None
    try:
        x = float(str(v).replace(",", "").replace("$", "").replace("¥", "").replace("%", "").strip())
        return x
    except Exception:  # noqa: BLE001
        return None


def _bool(v: Any) -> Optional[bool]:
    if isinstance(v, bool):
        return v
    if v is None or v == "":
        return None
    s = str(v).strip().lower()
    if s in ("true", "1", "yes", "y", "是", "通过", "有", "符合", "吻合", "一致"):
        return True
    if s in ("false", "0", "no", "n", "否", "不通过", "无", "不符合", "不适配", "不一致"):
        return False
    return None


def _str(v: Any) -> str:
    return str(v or "").strip()


def _list_str(v: Any) -> List[str]:
    if v is None or v == "":
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [p.strip() for p in re.split(r"[,，;；\n]+", str(v)) if p.strip()]


def _res(
    card_id: str,
    state: str,
    reason: str,
    *,
    matched_steps: Optional[List[str]] = None,
    warnings: Optional[List[str]] = None,
    details: Optional[Dict[str, Any]] = None,
    next_action: str = "",
) -> Dict[str, Any]:
    meta = get_card(card_id) or {}
    return {
        "card_id": card_id,
        "title": meta.get("title", card_id),
        "evidence_grade": meta.get("evidence_grade", ""),
        "state": state,
        "state_label": STATE_LABELS.get(state, state),
        "reason": reason,
        "matched_steps": matched_steps or [],
        "warnings": warnings or [],
        "details": details or {},
        "next_action": next_action,
        "source_refs": meta.get("source_refs", ""),
    }


# ==================== A. 17 张必补核心卡 ====================

def eval_xp01(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-01 先按人群、使用场景和痛点定义候选。"""
    audience = _str(ev.get("target_audience"))
    scene = _str(ev.get("usage_scene"))
    pain = _str(ev.get("pain_and_loss"))
    keyword = _str(ev.get("amazon_keyword"))
    clicked_match = _bool(ev.get("clicked_competitors_match_task"))
    clicked_task_note = _str(ev.get("clicked_competitors_actual_task"))

    # 反例优先：若已核实同词点击竞品实为其他使用任务 → 证伪
    if clicked_match is False:
        return _res(
            "XP-01", "falsified",
            f"站内词「{keyword or '目标词'}」前排点击竞品实际解决的是其他使用任务"
            + (f"（{clicked_task_note}）" if clicked_task_note else "")
            + "，当前人群/痛点假设在站内未获真实购买承接，判定证伪。",
            matched_steps=["核查站内同词前排点击竞品任务", "命中错位购买任务反例"],
            warnings=["禁止仅凭主观痛点想象或宽词搜索量强行立项"],
            next_action="重新切换真实对应搜索词，或直接淘汰进入防坑复盘库。",
        )

    missing = []
    if not audience:
        missing.append("目标人群")
    if not scene:
        missing.append("具体使用场景")
    if not pain:
        missing.append("痛点与具体损失")
    if not keyword or clicked_match is None:
        missing.append("亚马逊站内词及点击竞品任务核实")
    if missing:
        return _res(
            "XP-01", "pending_verification",
            f"仅凭榜单/概念尚不足以定义候选，缺少：{'、'.join(missing)}。",
            matched_steps=["检查四要素完备性"],
            details={"missing_fields": missing},
            next_action="补齐目标人群、场景痛点损失与站内核心词点击核验后再进入深研。",
        )

    return _res(
        "XP-01", "evidence_supported",
        f"候选定义闭环：面向「{audience}」在「{scene}」下解决「{pain}」，且站内词「{keyword}」前排点击竞品与该任务一致。",
        matched_steps=["锁定目标人群/场景/痛点损失", "核实站内词前排点击竞品任务一致"],
        details={"task_statement": f"{audience} · {scene} · {pain}"},
        next_action="转入 XP-37 同窗需求验证与 XP-02 重建直接竞品池。",
    )


def eval_xp02(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-02 同站点同场景重建直接竞品池。"""
    site = _str(ev.get("site") or "US").upper()
    raw_count = _num(ev.get("raw_sample_count"))
    wrong_form = _num(ev.get("wrong_form_removed_count")) or 0.0
    parent_deduped = _num(ev.get("parent_dedup_removed_count")) or 0.0
    valid_direct = _num(ev.get("valid_direct_competitor_count"))
    unknown_child_count = _num(ev.get("unknown_child_sales_count")) or 0.0
    min_required = _num(ev.get("min_direct_required")) or 5.0
    same_intent = _bool(ev.get("same_use_structure_intent_checked"))

    if raw_count is None or valid_direct is None or same_intent is None:
        return _res(
            "XP-02", "pending_verification",
            "缺少原始样本数、同用途/同结构/同意图清洗核验或净化后直竞数量，无法建立可信直竞池。",
            matched_steps=["校验清洗输入字段"],
            next_action="按同用途、同核心结构、同搜索意图过滤原始榜单并按父体去重。",
        )

    invalidated_raw = wrong_form > 0 or parent_deduped > 0
    if same_intent is False:
        return _res(
            "XP-02", "falsified",
            "样本池未通过同用途/同核心结构/同搜索意图三标准过滤，原混池统计结果作废。",
            matched_steps=["检出混池未按三标准清洗"],
            details={"raw_pool_invalidated": True},
            next_action="剔除错形态噪音并按父体去重后重新统计均价与评论门槛。",
        )

    if valid_direct < min_required:
        return _res(
            "XP-02", "pending_verification",
            f"{site} 站清洗错形态 {int(wrong_form)} 个、父体去重 {int(parent_deduped)} 个后，仅剩 {int(valid_direct)} 个有效直竞（低于基准 {int(min_required)} 个），样本偏薄待补采。",
            matched_steps=["剔除错形态并按父体去重", "校验直竞池样本厚度"],
            warnings=["原混池统计已作废" if invalidated_raw else "样本数量偏薄"],
            details={
                "raw_pool_invalidated": invalidated_raw,
                "valid_direct_count": int(valid_direct),
                "unknown_child_sales_listed_separately": int(unknown_child_count),
            },
            next_action="补充同形态精准词抓取更多有效直竞 ASIN 后再算集中度与价带。",
        )

    warnings = []
    if invalidated_raw:
        warnings.append(f"原混池统计已作废：已剔除错形态 {int(wrong_form)} 个、合并同父体重复 {int(parent_deduped)} 个，全部指标须按新直竞池重算")
    if unknown_child_count > 0:
        warnings.append(f"有 {int(unknown_child_count)} 个未知子体销量样本已单独列示，不混入主力均值")
    return _res(
        "XP-02", "evidence_supported",
        f"{site} 站直接竞品池重建完成：有效去重直竞 {int(valid_direct)} 个，同用途/结构/意图核验通过。",
        matched_steps=["三标准清洗错形态", "按父体去重", "单列未知子体销量"],
        warnings=warnings,
        details={
            "raw_pool_invalidated": invalidated_raw,
            "valid_direct_count": int(valid_direct),
            "unknown_child_sales_listed_separately": int(unknown_child_count),
        },
        next_action="使用净化后的直竞池重算 P25/P50/P75 价带、评论中位数与品牌 CR3。",
    )


def eval_xp04(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-04 将差评改进写成可交给工厂验证的规格。"""
    cause = _str(ev.get("root_cause_type"))  # quality_defect | operation_misuse | missing_part | logistics_damage
    change_target = _str(ev.get("proposed_change_target"))  # product_structure | packaging | manual_label | qc_pack
    only_low_star_claim = _bool(ev.get("claims_overall_rate_from_low_star_only"))
    part_bound = _str(ev.get("target_part"))
    acceptance_test = _str(ev.get("factory_acceptance_test"))
    delta_quote = _num(ev.get("delta_quote_cny"))

    if only_low_star_claim is True:
        return _res(
            "XP-04", "falsified",
            "仅抽取低星差评却声称全体故障率，违反双分母统计纪律，已拦截重判。",
            matched_steps=["检测低星样本误推全体故障率"],
            next_action="补齐全星级有效样本分母（XP-14），重算真实全样本故障占比。",
        )
    if cause == "logistics_damage" and change_target == "product_structure":
        return _res(
            "XP-04", "falsified",
            "实样复现原因为运输物流破损，但改进方向误设为改产品本体结构，已拦截并要求改为包材/抗压缓冲方案。",
            matched_steps=["核对故障归因与改进对象匹配度"],
            next_action="把改款动作切换为外箱抗压/内衬缓冲方案，并用跌落测试验收。",
        )

    missing = []
    if not cause:
        missing.append("差评归因分类（质量/误解/缺件/物流）")
    if not part_bound:
        missing.append("绑定的具体部件/包材")
    if not acceptance_test:
        missing.append("工厂可执行的试样验收标准")
    if delta_quote is None:
        missing.append("增量报价（¥）")
    if missing:
        return _res(
            "XP-04", "pending_verification",
            f"差评改进尚未达到可交工厂打样标准，缺少：{'、'.join(missing)}。",
            details={"missing_fields": missing},
            next_action="补齐部件、量化验收标准与增量含税报价后再发工厂打样。",
        )

    return _res(
        "XP-04", "evidence_supported",
        f"可验证打样规格已就绪：针对「{cause}」锁定部件「{part_bound}」，验收标准「{acceptance_test}」，增量成本 ¥{delta_quote:.2f}/件。",
        matched_steps=["确认真实故障归因", "绑定具体部件", "量化工厂验收标准与增量报价"],
        details={"delta_quote_cny": delta_quote, "target_part": part_bound},
        next_action="将增量成本带入 XP-18 验证用户愿付价差，并写入打样 PRD。",
    )


def eval_xp05(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-05 先拆变体，再判断真正拉动销量的属性。"""
    splittable = _bool(ev.get("child_data_splittable"))
    target_spec = _str(ev.get("target_variant_spec"))
    target_share = _num(ev.get("target_variant_share_pct"))
    top_spec = _str(ev.get("top_driver_variant_spec"))
    top_share = _num(ev.get("top_driver_share_pct"))
    comparable_window = _bool(ev.get("same_window_or_age_normalized"))

    if splittable is False or target_share is None or comparable_window is None:
        return _res(
            "XP-05", "pending_verification",
            "子体销量/留评数据不可拆分或未按上架时长归一化，保留父体总量作参考，暂无法证明拟做规格真实走量。",
            matched_steps=["检查子体可拆分性与同窗可比性"],
            warnings=["禁止直接把父体月销当成单个冷门子规格的预期销量"],
            next_action="补充子体评论分布或安排小批多规格对照测款。",
        )
    if comparable_window is False:
        return _res(
            "XP-05", "pending_verification",
            "各子体上架时长差异大且未做同窗/时长归一化，当前占比不可比。",
            next_action="按近 30 天新增评论或同窗子体销量重新归因。",
        )
    # 若父体主力销量集中在另一规格且拟做规格占比显著极低（<=10% 且主力规格 >=50% 且名称不同）
    if top_spec and target_spec and top_spec.lower() != target_spec.lower() and (top_share or 0) >= 50 and target_share <= 10:
        return _res(
            "XP-05", "falsified",
            f"变体拆解证伪：父体真实走量集中在「{top_spec}」（占 {top_share:.1f}%），拟做规格「{target_spec}」仅占 {target_share:.1f}%，该规格畅销假设不成立。",
            matched_steps=["同窗/时长归一化子体归因", "识别主力拉动规格与目标规格严重背离"],
            details={"target_share_pct": target_share, "top_driver_share_pct": top_share},
            next_action="切回主力走量规格重新评估，或直接放弃该冷门规格。",
        )
    return _res(
        "XP-05", "evidence_supported",
        f"变体归因支持：拟做规格「{target_spec or '目标规格'}」在同窗可比口径下占比 {target_share:.1f}%，具备真实拉动证据。",
        matched_steps=["同窗/时长归一化拆解变体", "确认拟做规格具备真实走量贡献"],
        details={"target_share_pct": target_share, "top_driver_variant_spec": top_spec},
        next_action="按该主力规格锁定 1688 报价与包规，转入成本红线核算。",
    )


def eval_xp06(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-06 把新品占比作为观察项并复查反常增长。"""
    has_history = _bool(ev.get("has_multi_period_history"))
    has_promo_flag = _bool(ev.get("has_promo_exposure_check"))
    promo_spike_only = _bool(ev.get("spike_only_in_promo_week"))
    reverted_to_baseline = _bool(ev.get("reverted_to_baseline_after_promo"))
    new_share = _num(ev.get("new_release_share_pct"))

    if has_history is False or has_promo_flag is False or promo_spike_only is None or reverted_to_baseline is None:
        return _res(
            "XP-06", "pending_verification",
            "缺少跨期销量序列或促销/站外曝光核查字段，新品占比只能作为观察线索，不能作为持续自然增长证据。",
            details={"new_release_share_pct": new_share},
            next_action="补拉至少 4–8 周跨期销量与大促/秒杀标记后再复核。",
        )
    if promo_spike_only is True and reverted_to_baseline is True:
        return _res(
            "XP-06", "falsified",
            "反常增长复查证伪：低评新品仅在促销/站外脉冲周突增且促后已跌回原基线，非持续自然成长窗口。",
            matched_steps=["核查低评新品跨期曲线", "确认促销脉冲促后回落原基线"],
            next_action="拦截追高入场，主流程结论不得判「做」。",
        )
    return _res(
        "XP-06", "evidence_supported",
        "跨期复查通过：新品在非促销周仍保持稳态自然动销，未见单次促销回落基线现象（新品占比仍作为辅助观察项）。",
        matched_steps=["跨期销量复查", "排除单次促销假增长脉冲"],
        details={"new_release_share_pct": new_share},
        next_action="结合 XP-31 新品销量份额与自营占比继续核查竞争格局。",
    )


def eval_xp09(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-09 把小批试单设计成可证伪的试验。"""
    hypothesis = _str(ev.get("hypothesis_to_verify"))
    moq = _num(ev.get("factory_hard_moq"))
    unit_loss = _num(ev.get("unit_zero_recovery_cost_cny"))
    max_loss = _num(ev.get("team_max_loss_cny"))
    review_date = _str(ev.get("review_date"))
    stop_or_reorder_rule = _str(ev.get("reorder_and_stop_rule"))

    missing = []
    if not hypothesis:
        missing.append("待验证核心假设")
    if moq is None or moq <= 0:
        missing.append("工厂硬 MOQ")
    if unit_loss is None or unit_loss <= 0:
        missing.append("单件零回收全成本（¥）")
    if max_loss is None or max_loss <= 0:
        missing.append("团队最大可承受损失上限（¥）")
    if not review_date or not stop_or_reorder_rule:
        missing.append("复盘日期与补货/止损线")
    if missing:
        return _res(
            "XP-09", "pending_verification",
            f"小批试单试验要素不全，缺少：{'、'.join(missing)}。",
            details={"missing_fields": missing},
            next_action="补齐零回收单件成本、团队止损上限与明确复盘补停线后再定首批数量。",
        )

    max_safe_qty = int(max_loss // unit_loss)
    moq_loss = round(moq * unit_loss, 2)
    if max_safe_qty < moq:
        return _res(
            "XP-09", "hard_gate_paused",
            f"硬门暂停：按团队最大可承受损失 ¥{max_loss:,.0f} 反推的最大安全首单仅 {max_safe_qty} 件，小于工厂硬 MOQ {int(moq)} 件（若按 MOQ 下单最大损失达 ¥{moq_loss:,.0f}）。",
            matched_steps=["反推最大安全首单量", "对比工厂硬 MOQ 触发资金止损硬门"],
            details={"max_safe_first_order_qty": max_safe_qty, "factory_hard_moq": int(moq), "moq_zero_recovery_loss_cny": moq_loss},
            next_action="重谈更低试单 MOQ、更换可小单快返工厂或暂停本项目。",
        )
    return _res(
        "XP-09", "evidence_supported",
        f"试单试验设计闭环：最大安全首单 {max_safe_qty} 件 ≥ 工厂硬 MOQ {int(moq)} 件，复盘日 {review_date}，假设与止损线清晰可证伪。",
        matched_steps=["反推最大安全首单量", "确认 MOQ 处于可承受止损线内", "锁定复盘日与补停线"],
        details={"max_safe_first_order_qty": max_safe_qty, "factory_hard_moq": int(moq), "moq_zero_recovery_loss_cny": moq_loss},
        next_action=f"按 {int(moq)}～{max_safe_qty} 件区间下首批试单，并在 {review_date} 严格按补停线复盘。",
    )


def eval_xp10(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-10 市场、供应链和 IP 都有证据才进入立项。"""
    market_ok = _bool(ev.get("market_direct_demand_verified"))
    supply_ok = _bool(ev.get("supply_quote_sample_leadtime_verified"))
    spec_match = _bool(ev.get("factory_spec_matches_target_asin"))
    ip_status = _str(ev.get("ip_compliance_status"))  # pass | conflict | pending

    if spec_match is False:
        return _res(
            "XP-10", "falsified",
            "三证立项拦截：代表畅销 ASIN 虽有销量，但工厂现货/报价规格与目标规格不一致，禁止拿错规格立项。",
            matched_steps=["核对代表 ASIN 与工厂规格一致性"],
            next_action="重新寻源同规格工厂或按改款流程重新打样核价。",
        )
    if ip_status == "conflict":
        return _res(
            "XP-10", "hard_gate_paused",
            "三证立项硬门暂停：目标站 IP / 合规核验存在冲突，未完成规避整改前禁止立项。",
            matched_steps=["检查目标站 IP 与合规核验结论"],
            next_action="进入 XP-51 执行外观/结构/商标规避整改并复检。",
        )

    missing = []
    if market_ok is not True:
        missing.append("① 同形态直竞需求证据")
    if supply_ok is not True or spec_match is not True:
        missing.append("② 同规格书面报价/样品/交期")
    if ip_status != "pass":
        missing.append("③ 目标站 IP 与合规核验通过")
    if missing:
        return _res(
            "XP-10", "pending_verification",
            f"立项三证尚未齐备，暂停立项，待补：{'、'.join(missing)}。",
            details={"missing_gates": missing},
            next_action="逐项补齐缺失硬证后再把台账流转至「定款待上架」。",
        )

    return _res(
        "XP-10", "evidence_supported",
        "市场直竞需求、同规格供应链交付、目标站 IP 合规三证齐全，准予进入正式立项与试单设计（XP-09）。",
        matched_steps=["市场直竞证据过关", "同规格报价/样品/交期过关", "目标站 IP 与合规核验过关"],
        next_action="进入 XP-09 设计小批可证伪试单，并在台账推进至「定款待上架」。",
    )


def eval_xp18(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-18 用用户愿付的价差判断小改款是否值得做。"""
    same_tier = _bool(ev.get("same_brand_tier_and_pack_count"))
    base_price = _num(ev.get("base_price_usd"))
    upgraded_price = _num(ev.get("upgraded_price_usd"))
    delta_cost_usd = _num(ev.get("delta_purchase_usd"))
    delta_logistics_usd = _num(ev.get("delta_logistics_usd")) or 0.0
    referral_rate = _num(ev.get("referral_fee_rate"))
    if referral_rate is None:
        referral_rate = 0.15
    elif referral_rate > 1:
        referral_rate = referral_rate / 100.0

    if same_tier is False:
        return _res(
            "XP-18", "pending_verification",
            "对照样本跨品牌梯队或跨套装件数错位比价，无法分离品牌/件数溢价与小改款真实溢价，需同组复验。",
            matched_steps=["校验同核心功能、同品牌梯队、同件数对照条件"],
            next_action="改选同品牌梯队、同件数的基准款与升级款重新测算愿付价差。",
        )
    if same_tier is None or base_price is None or upgraded_price is None or delta_cost_usd is None:
        return _res(
            "XP-18", "pending_verification",
            "缺少同组基准价、升级价或增量采购成本，无法核算改款净增单位贡献。",
            next_action="补齐同组对照组价格与工厂增量报价。",
        )

    price_diff = round(upgraded_price - base_price, 2)
    delta_ref = round(max(0.0, price_diff) * referral_rate, 2)
    net_delta = round(price_diff - delta_ref - delta_cost_usd - delta_logistics_usd, 2)
    details = {
        "willingness_to_pay_diff_usd": price_diff,
        "delta_referral_usd": delta_ref,
        "delta_purchase_usd": delta_cost_usd,
        "delta_logistics_usd": delta_logistics_usd,
        "net_incremental_contribution_usd": net_delta,
    }
    if price_diff <= 0 or net_delta <= 0:
        return _res(
            "XP-18", "falsified",
            f"同组对照下用户愿付价差 ${price_diff:.2f}，扣除增量佣金/采购/物流后净增贡献 ${net_delta:.2f} ≤ 0，小改款不划算，判暂缓改款。",
            matched_steps=["同组对照测算愿付价差", "扣除增量佣金/采购/物流得净增贡献 ≤ 0"],
            details=details,
            next_action="砍掉无效改款成本，或重新寻找消费者真愿付溢价的核心痛点。",
        )
    return _res(
        "XP-18", "evidence_supported",
        f"同组对照确认愿付价差 ${price_diff:.2f}，扣除增量成本后净增单件贡献 +${net_delta:.2f}，小改款经济性成立。",
        matched_steps=["同组同件数对照", "核算净增单位贡献 > 0"],
        details=details,
        next_action="锁定该项改款进入打样 PRD 与样品场景对照（XP-41）。",
    )


def eval_xp22(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-22 用目标利润与周转资金反推采购上限。"""
    net_sale_cny = _num(ev.get("net_sale_cny"))
    non_purchase_cost_cny = _num(ev.get("non_purchase_unit_cost_cny"))
    target_profit_cny = _num(ev.get("target_unit_profit_cny"))
    monthly_units = _num(ev.get("achievable_monthly_units"))
    turnover_days = _num(ev.get("inventory_turnover_days"))
    payment_cycle_days = _num(ev.get("cash_cycle_days"))
    cash_budget_cny = _num(ev.get("cash_budget_cny"))
    current_quote_cny = _num(ev.get("current_quote_cny"))

    if None in (net_sale_cny, non_purchase_cost_cny, target_profit_cny, monthly_units, turnover_days, cash_budget_cny):
        return _res(
            "XP-22", "pending_verification",
            "缺少成交净额、除采购外全费用、目标单位利润、可达月销、周转天数或现金总预算，无法反推利润与资金双采购上限。",
            next_action="补全单位费用、周转周期与现金总预算后重算。",
        )

    pre_purchase_contrib = round(net_sale_cny - non_purchase_cost_cny, 2)
    if pre_purchase_contrib <= 0:
        return _res(
            "XP-22", "falsified",
            f"扣除采购前的单位贡献仅 ¥{pre_purchase_contrib:.2f} ≤ 0（未算拿货价已经亏本），目标单量置空并直接证伪。",
            matched_steps=["校验扣除采购前单位贡献 ≤ 0"],
            details={"pre_purchase_contribution_cny": pre_purchase_contrib, "target_order_qty": None},
            next_action="提高售价、压低包装 FBA 档位或直接淘汰该品。",
        )

    profit_ceiling = round(pre_purchase_contrib - target_profit_cny, 2)
    cycle_days = max(turnover_days, payment_cycle_days or turnover_days)
    peak_units = max(1.0, (monthly_units / 30.0) * cycle_days)
    cash_ceiling = round(cash_budget_cny / peak_units, 2)
    conservative_ceiling = round(min(profit_ceiling, cash_ceiling), 2)
    details = {
        "pre_purchase_contribution_cny": pre_purchase_contrib,
        "profit_purchase_ceiling_cny": profit_ceiling,
        "cashflow_purchase_ceiling_cny": cash_ceiling,
        "conservative_purchase_ceiling_cny": conservative_ceiling,
        "peak_inventory_units": round(peak_units, 1),
        "current_quote_cny": current_quote_cny,
    }
    if profit_ceiling <= 0:
        return _res(
            "XP-22", "falsified",
            f"扣除目标单位利润 ¥{target_profit_cny:.2f} 后利润采购上限仅 ¥{profit_ceiling:.2f} ≤ 0，该价格与费用结构无法支撑目标利润。",
            details=details,
            next_action="下调目标利润或放弃当前价带。",
        )
    if current_quote_cny is not None:
        if current_quote_cny <= profit_ceiling and current_quote_cny > cash_ceiling:
            peak_need = round(current_quote_cny * peak_units, 2)
            return _res(
                "XP-22", "hard_gate_paused",
                f"硬门暂停：单件报价 ¥{current_quote_cny:.2f} 满足利润上限（≤¥{profit_ceiling:.2f}），但账期峰值需占用采购资金 ¥{peak_need:,.0f}，超出预算 ¥{cash_budget_cny:,.0f}（资金上限仅 ¥{cash_ceiling:.2f}/件）。",
                matched_steps=["反推利润采购上限", "反推现金流采购上限", "检出单件达标但资金峰值爆预算"],
                details={**details, "peak_cash_needed_cny": peak_need},
                next_action="谈供应商账期、压缩首批备货/周转天数、降规格或控制初期推广节奏。",
            )
        if current_quote_cny > profit_ceiling:
            return _res(
                "XP-22", "falsified",
                f"当前报价 ¥{current_quote_cny:.2f} 超过利润采购上限 ¥{profit_ceiling:.2f}（综合保守上限 ¥{conservative_ceiling:.2f}）。",
                details=details,
                next_action="向工厂压价至综合上限以内，否则淘汰。",
            )
    return _res(
        "XP-22", "evidence_supported",
        f"利润采购上限 ¥{profit_ceiling:.2f}、资金流采购上限 ¥{cash_ceiling:.2f}，综合保守采购红线 ¥{conservative_ceiling:.2f}/件"
        + (f"（当前报价 ¥{current_quote_cny:.2f} 在安全区内）。" if current_quote_cny is not None else "。"),
        matched_steps=["核验扣采购前正贡献", "同步反推利润上限与现金流上限取保守值"],
        details=details,
        next_action="将综合保守采购上限写入台账与谈价底线。",
    )


def eval_xp28(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-28 把宏观体量、细分销量和产品机会分成三层。"""
    macro_note = _str(ev.get("macro_category_size"))
    used_macro_ratio = _bool(ev.get("derived_from_macro_ratio"))
    niche_monthly = _num(ev.get("same_form_niche_monthly_units"))
    target_rank_units = _num(ev.get("target_rank_achievable_monthly_units"))
    min_viable_units = _num(ev.get("min_viable_monthly_units"))

    if used_macro_ratio is True:
        if niche_monthly is not None and min_viable_units is not None and (target_rank_units or niche_monthly) < min_viable_units:
            return _res(
                "XP-28", "falsified",
                f"已拦截用宏观大类体量乘比例推算单款销量；细分同形态实证可达月销仅 {int(target_rank_units or niche_monthly)} 件，低于可行底线 {int(min_viable_units)} 件，机会证伪。",
                matched_steps=["拦截宏观比例无效推导", "按细分实证检验低于可行底线"],
                next_action="放弃该细分形态，切回有真实细分容量的词簇。",
            )
        return _res(
            "XP-28", "pending_verification",
            "已拦截用宏观大类体量乘拍脑袋比例估算单款销量的无效推导；请补齐同形态细分词簇的实证销量样本。",
            matched_steps=["拦截宏观比例无效推导"],
            next_action="按同形态细分词簇采集前排真实月销，再估算目标位次可达量。",
        )

    if niche_monthly is None or target_rank_units is None:
        return _res(
            "XP-28", "pending_verification",
            "缺少同形态细分词簇实证月销或单款目标位次可达月销，无法完成三层分离评估。",
            details={"macro_category_size": macro_note or "未填"},
            next_action="补充同形态直竞对应目标排名段的真实月销实证。",
        )
    if min_viable_units is not None and target_rank_units < min_viable_units:
        return _res(
            "XP-28", "falsified",
            f"三层分离实证显示：同形态细分月销 {int(niche_monthly)} 件，单款目标位次可达仅 {int(target_rank_units)} 件 < 团队底线 {int(min_viable_units)} 件，机会容量不足。",
            details={"niche_monthly_units": niche_monthly, "target_rank_achievable_monthly_units": target_rank_units},
            next_action="放弃单款大投入或转为低 MOQ 轻量化精铺。",
        )
    return _res(
        "XP-28", "evidence_supported",
        f"三层体量严格分离：宏观背景（{macro_note or '已单列'}）仅作参考，同形态细分实证月销 {int(niche_monthly)} 件，单款目标位次可达 {int(target_rank_units)} 件。",
        matched_steps=["隔离宏观大类体量", "核验同形态细分词簇实证", "锚定单款目标位次可达量"],
        details={"niche_monthly_units": niche_monthly, "target_rank_achievable_monthly_units": target_rank_units},
        next_action="按目标位次可达月销带入 XP-22 资金周转与首单备货测算。",
    )


def eval_xp35(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-35 首个进入结论应绑定团队资源与可承受试错。"""
    snapshot = _str(ev.get("initial_entry_snapshot"))
    required_reviews = _num(ev.get("target_band_head_reviews"))
    team_max_reviews = _num(ev.get("team_reachable_reviews"))
    required_budget = _num(ev.get("required_launch_budget_cny"))
    team_budget = _num(ev.get("team_max_trial_budget_cny"))
    stop_line = _str(ev.get("stop_loss_line"))

    missing = []
    if not snapshot:
        missing.append("首判入场快照（原假设）")
    if required_budget is None or team_budget is None:
        missing.append("所需推广资金与团队最大试错预算")
    if not stop_line:
        missing.append("明确停项线")
    if missing:
        return _res(
            "XP-35", "pending_verification",
            f"首判尚未绑定完整团队资源与试错边界，缺少：{'、'.join(missing)}。",
            details={"missing_fields": missing},
            next_action="在台账首判快照中补全试错预算上限与停项线。",
        )

    over_budget = required_budget > team_budget
    over_review = (required_reviews is not None and team_max_reviews is not None and required_reviews > team_max_reviews)
    if over_budget or over_review:
        reasons = []
        if over_budget:
            reasons.append(f"所需启动/推广预算 ¥{required_budget:,.0f} 超出团队试错上限 ¥{team_budget:,.0f}")
        if over_review:
            reasons.append(f"目标价带头部评价门槛 {int(required_reviews)} 评超出团队可达上限 {int(team_max_reviews)} 评")
        return _res(
            "XP-35", "hard_gate_paused",
            "资源匹配硬门预警：" + "；".join(reasons) + "。建议缩小验证范围、切低门槛细分词或降级观察。",
            matched_steps=["比对目标价带门槛与团队资源上限"],
            details={"over_budget": over_budget, "over_review": over_review},
            next_action="调低目标价带/缩小试错规模，或把该项目记入淘汰防坑复盘库。",
        )
    return _res(
        "XP-35", "evidence_supported",
        f"首判资源匹配通过：所需预算 ¥{required_budget:,.0f} ≤ 团队试错上限 ¥{team_budget:,.0f}，已绑定入场快照与停项线（{stop_line}）。",
        matched_steps=["锁定首判入场快照", "确认门槛在团队资金与推广可达范围内"],
        next_action="保留首判快照于选品台账，后续复盘严禁事后改口。",
    )


def eval_xp39(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-39 多工具拓词先做 ASIN 样本对齐。"""
    sources = _list_str(ev.get("tool_sources"))
    same_site = _bool(ev.get("same_site"))
    same_asin_set = _bool(ev.get("same_asin_sample_set"))
    same_variant_scope = _bool(ev.get("same_parent_child_scope"))
    same_window = _bool(ev.get("same_time_window"))

    if not sources or None in (same_site, same_asin_set, same_variant_scope, same_window):
        return _res(
            "XP-39", "pending_verification",
            "缺少各词表来源、站点、ASIN 样本集、父子体口径或时间窗核对信息，暂禁止合并加权。",
            next_action="逐表登记工具名、站点、反查 ASIN 集合与采样周期后再决定是否合并。",
        )
    conflicts = []
    if not same_site:
        conflicts.append("站点不一致")
    if not same_asin_set:
        conflicts.append("反查 ASIN 样本集不一致")
    if not same_variant_scope:
        conflicts.append("父体/子体口径不一致")
    if not same_window:
        conflicts.append("采样时间窗错位")
    if conflicts:
        return _res(
            "XP-39", "evidence_conflict",
            f"多工具词表存在口径冲突（{'、'.join(conflicts)}），已拦截强行合并计权！请保留分源原值并单列独有词待验。",
            matched_steps=["逐项核对多源词表对齐四要素", "拦截跨样本/跨窗混并"],
            details={"sources": sources, "conflicts": conflicts},
            next_action="使用完全相同的直竞 ASIN 集在同一周重新导出，或按分源独立核查。",
        )
    return _res(
        "XP-39", "evidence_supported",
        f"多工具（{' / '.join(sources)}）站点、ASIN 样本集、父子体口径与时间窗全部对齐，准予合并词形并标注独有词。",
        matched_steps=["对齐站点与 ASIN 样本集", "对齐父子体口径与采样时间窗"],
        details={"sources": sources},
        next_action="合并词形后导入主流程或 S2 词库分池。",
    )


def eval_xp41(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-41 用目标场景定义可感知的样品改进。"""
    scene = _str(ev.get("real_test_scene"))
    tested_vs_orig = _bool(ev.get("tested_against_original_competitor"))
    orig_fail = _num(ev.get("original_failure_count"))
    new_fail = _num(ev.get("revised_failure_count"))
    perceptible = _bool(ev.get("measurable_task_improvement"))
    delta_cost = _num(ev.get("delta_cost_cny"))
    delta_days = _num(ev.get("delta_lead_time_days"))

    if not scene or tested_vs_orig is not True or delta_cost is None or delta_days is None:
        return _res(
            "XP-41", "pending_verification",
            "缺少真实对照测试场景、与原版直竞的实测对比记录或增量采购成本/交期回填，无法判定改进是否可感知。",
            next_action="在目标场景下拿原版竞品与改版样品实测对照，并回填增量成本与交期。",
        )
    no_improve = (perceptible is False) or (orig_fail is not None and new_fail is not None and new_fail >= orig_fail and perceptible is not True)
    if no_improve:
        return _res(
            "XP-41", "falsified",
            "场景对照实测证伪：改版样品仅属表面装饰性调整，任务失败次数/操作体验相对原版无实质改善。",
            matched_steps=["原版 vs 改版真实场景对照实测", "核心任务指标零改善拦截"],
            next_action="退回工厂重新聚焦结构性痛点改进，或取消该无用改动省去增量成本。",
        )
    return _res(
        "XP-41", "evidence_supported",
        f"在「{scene}」实测对照通过：任务体验具可感知改善"
        + (f"（失败次数 {int(orig_fail)}→{int(new_fail)}）" if orig_fail is not None and new_fail is not None else "")
        + f"，增量成本 ¥{delta_cost:.2f}/件、交期变动 {int(delta_days)} 天。",
        matched_steps=["真实场景原版对照实测", "确认可感知改善并量化成本与交期影响"],
        next_action="同步回填到打样 PRD 样品体验闸口并进入 XP-18 价差复算。",
    )


def eval_xp43(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-43 先验收数据可用性，再决定是否花钱验证。"""
    api_status = _str(ev.get("api_status") or "SUCCESS").upper()
    page_ok = _bool(ev.get("page_rendered_ok"))
    valid_rows = _num(ev.get("valid_product_rows"))
    completeness = _num(ev.get("core_field_completeness_pct"))
    claimed_blue_ocean = _bool(ev.get("would_claim_zero_competition_blue_ocean"))

    if page_ok is None or valid_rows is None or completeness is None:
        return _res(
            "XP-43", "pending_verification",
            "尚未完成数据可用性验收（缺少页面渲染状态、有效商品行数或核心字段完整率）。",
            details={"data_invalid": True},
            next_action="先核对导出表/接口返回的有效记录数与价格/销量/评论完整率。",
        )

    data_invalid = (api_status != "SUCCESS") or (page_ok is False) or (valid_rows <= 0) or (completeness < 60)
    if data_invalid:
        if claimed_blue_ocean is True:
            return _res(
                "XP-43", "falsified",
                f"反例拦截：接口虽报 {api_status}，但有效商品仅 {int(valid_rows)} 条、核心字段完整率 {completeness:.0f}%（页面正常={page_ok}），严禁把抓取无效/空返回误判为“零竞争蓝海”！",
                matched_steps=["区分状态码成功与有效数据可用性", "拦截空返回误判蓝海反例"],
                details={"data_invalid": True, "valid_product_rows": int(valid_rows), "core_field_completeness_pct": completeness},
                next_action="修复登录态/连接器或重新导表后再评估竞争格局。",
            )
        return _res(
            "XP-43", "pending_verification",
            f"数据采集无效（data_invalid=True）：有效商品仅 {int(valid_rows)} 条、核心字段完整率 {completeness:.0f}%、页面正常={page_ok}，暂停后续花钱验证。",
            matched_steps=["检测有效记录数与字段完整率不足"],
            details={"data_invalid": True, "valid_product_rows": int(valid_rows), "core_field_completeness_pct": completeness},
            next_action="重采有效竞品数据或手工导入完整表格后再跑主流程。",
        )
    return _res(
        "XP-43", "evidence_supported",
        f"数据可用性验收通过：页面渲染正常，有效商品 {int(valid_rows)} 条，核心字段完整率 {completeness:.0f}%。",
        matched_steps=["验收页面正常", "核实有效商品数与核心字段完整率"],
        details={"data_invalid": False, "valid_product_rows": int(valid_rows), "core_field_completeness_pct": completeness},
        next_action="继续推进 XP-02 清洗直竞池与深度利润测算。",
    )


def eval_xp46(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-46 灰手段公开信号组合判读与只识别不复制红线。"""
    has_fields = _bool(ev.get("has_variant_and_traffic_fields"))
    review_surge = _bool(ev.get("review_growth_far_exceeds_sales"))
    cross_merge = _bool(ev.get("cross_category_old_variant_merge_trace"))
    brand_monopoly = _bool(ev.get("brand_terms_dominate_organic_sales"))
    organic_ok = _bool(ev.get("independent_organic_demand_sufficient"))

    if has_fields is False or organic_ok is None:
        return _res(
            "XP-46", "pending_verification",
            "缺少变体历史与自然流量结构字段，灰手段风险目前为「未知」，不做主观定罪，也不直接按表面销量乐观放行。",
            warnings=["严格遵守只识别不复制红线，绝不提供任何违规操作建议"],
            next_action="补查竞品变体创建史与流量词结构后再判可复制性。",
        )

    signals = []
    if review_surge:
        signals.append("评论增速异常远超销量增速")
    if cross_merge:
        signals.append("存在跨类老变体异常合并痕迹")
    if brand_monopoly:
        signals.append("品牌词垄断绝大部分自然销量")

    if signals and organic_ok is False:
        return _res(
            "XP-46", "falsified",
            f"可复制性不足（证伪）：竞品高销量主要由不可复制信号支撑（{'、'.join(signals)}），剔除后独立自然可复制需求不足。严格只识别避坑、严禁复制灰手段。",
            matched_steps=["组合判读公开异常信号", "评估白牌独立自然可复制需求不足"],
            warnings=["红线：严禁效仿或复制任何违规灰手段"],
            details={"signals": signals, "replicable": False},
            next_action="避开该虚假高销陷阱，转向自然词需求扎实的可复制赛道。",
        )
    return _res(
        "XP-46", "evidence_supported",
        "公开信号复核通过：独立自然词需求具备白牌可复制性"
        + (f"（提示存在局部信号：{'、'.join(signals)}，入场仍需避开该链接直撞）" if signals else "，未见显著不可复制灰信号。"),
        matched_steps=["核查变体与流量公开信号", "确认白牌自然需求可复制"],
        details={"signals": signals, "replicable": True},
        next_action="按正规合规白牌打法推进。",
    )


def eval_xp51(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-51 合规尺子五维初筛与 IP 整改放行条件。"""
    dims = {
        "商标词": (_str(ev.get("trademark_status")), _str(ev.get("trademark_evidence"))),
        "外观/发明专利": (_str(ev.get("patent_status")), _str(ev.get("patent_evidence"))),
        "图片/文案版权": (_str(ev.get("copyright_status")), _str(ev.get("copyright_evidence"))),
        "材质与安规认证": (_str(ev.get("safety_cert_status")), _str(ev.get("safety_cert_evidence"))),
        "站点禁限售": (_str(ev.get("restricted_policy_status")), _str(ev.get("restricted_policy_evidence"))),
    }
    invalid_excuses: List[str] = []
    high_risk_dims: List[str] = []
    pending_dims: List[str] = []

    for label, (status, evidence) in dims.items():
        if any(bad in evidence for bad in _BAD_IP_EXCUSES):
            invalid_excuses.append(f"{label}（使用了无效豁免借口：{evidence}）")
            pending_dims.append(label)
            continue
        if status in ("conflict", "high_risk", "fail"):
            high_risk_dims.append(label)
        elif status not in ("pass", "rectified_pass") or not evidence:
            pending_dims.append(label)

    if high_risk_dims:
        return _res(
            "XP-51", "hard_gate_paused",
            f"五维合规硬门暂停：{'、'.join(high_risk_dims)} 存在未整改高风险冲突，严禁立项或发货！",
            matched_steps=["五维逐项过尺", "检出高风险冲突触发硬门暂停"],
            warnings=invalid_excuses,
            details={"high_risk_dims": high_risk_dims, "invalid_excuses": invalid_excuses},
            next_action="完成结构/外观/文案整改并保留官方复检凭证后，方可重新提交放行。",
        )
    if invalid_excuses or pending_dims:
        msg = "五维合规核验未闭环："
        if invalid_excuses:
            msg += "已拦截无效豁免借口（" + "；".join(invalid_excuses) + "）；"
        if pending_dims:
            msg += f"待补官方/合规证据维度：{'、'.join(dict.fromkeys(pending_dims))}。"
        return _res(
            "XP-51", "pending_verification",
            msg,
            matched_steps=["拦截三大错误豁免借口", "核验五维官方证据完备性"],
            warnings=invalid_excuses,
            details={"pending_dims": list(dict.fromkeys(pending_dims)), "invalid_excuses": invalid_excuses},
            next_action="逐维补齐 USPTO/商标库/原图权属/安规测试报告等真实凭证，不得用公模或普通搜索替代。",
        )
    return _res(
        "XP-51", "evidence_supported",
        "五维合规尺子全部核验通过（商标、专利、版权、安规认证、站点禁限售均具备有效证据或整改复检凭证）。",
        matched_steps=["五维逐项官方证据核验通过", "确认无三大无效豁免借口"],
        next_action="准予配合 XP-10 完成三证立项放行。",
    )


def eval_xp52(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-52 来源账本、内容指纹与三层不混的知识治理纪律。"""
    has_ts_fp = _bool(ev.get("has_source_time_and_fingerprint"))
    duplicate_reused = _bool(ev.get("duplicate_fingerprint_double_counted"))
    mixed_layers = _bool(ev.get("historical_case_mixed_as_current_actual"))

    if mixed_layers is True:
        return _res(
            "XP-52", "falsified",
            "三层隔离红线拦截：将历史案例中的旧运费/旧估价混充为当期实测数据参与放行，违反「方法规则 / 历史案例参考 / 当期实测」三层不混纪律，结论作废并降级。",
            matched_steps=["校验三层隔离纪律", "拦截历史案例估价冒充当期实测"],
            next_action="删除旧案例估价，重新录入当期真实报价、头程与 FBA 实测数据。",
        )
    if duplicate_reused is True:
        return _res(
            "XP-52", "evidence_conflict",
            "内容指纹冲突：同一份来源数据被多处重复导入并重复累加权重，已拦截虚增置信度。",
            matched_steps=["校验内容指纹去重"],
            next_action="按内容指纹去重合并，仅计入 1 次独立证据。",
        )
    if has_ts_fp is not True:
        return _res(
            "XP-52", "pending_verification",
            "缺少来源采样时间或内容指纹，暂无法验证证据独立性与时效性。",
            next_action="补齐每份数据的来源渠道、采样日期与内容指纹。",
        )
    return _res(
        "XP-52", "evidence_supported",
        "来源账本、内容指纹去重与三层数据隔离校验全部通过，证据可信可追溯。",
        matched_steps=["内容指纹去重通过", "方法规则/历史参考/当期实测三层清晰隔离"],
        next_action="归档至选品台账长期复用。",
    )


# ==================== B. 5 张按产品类型或导入场景自动启用的校验卡 ====================

def eval_xp12(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-12 以已验证产品为起点扩展垂直供应链。"""
    base_product = _str(ev.get("verified_base_product"))
    demand_status = _str(ev.get("new_item_us_demand_status"))  # supported | falsified | pending
    ip_checked = _bool(ev.get("new_item_ip_verified"))
    sample_checked = _bool(ev.get("new_spec_sample_verified"))

    if demand_status == "falsified":
        return _res(
            "XP-12", "falsified",
            "垂直扩款证伪：尽管同厂具备现成工艺与材料，但新候选品在美国站的独立需求已证伪，禁止因熟厂现货硬上。",
            matched_steps=["独立核查新候选品 US 需求", "拦截同厂现货惯性上新"],
            next_action="停止该扩款方向，重新在同工艺赛道筛真需求形态。",
        )
    missing = []
    if not base_product:
        missing.append("已验证老品/工厂复用基线")
    if demand_status != "supported":
        missing.append("新候选品 US 独立需求核验")
    if ip_checked is not True:
        missing.append("新候选品独立 IP 核验")
    if sample_checked is not True:
        missing.append("新规格独立打样核实")
    if missing:
        return _res(
            "XP-12", "pending_verification",
            f"不可仅凭“同厂有现成货”放行扩款，仍需独立补齐：{'、'.join(missing)}。",
            details={"missing_fields": missing},
            next_action="复用老品包规与头程参数送入加工台，补完独立需求、IP 与新规格打样。",
        )
    return _res(
        "XP-12", "evidence_supported",
        f"基于已验证老品「{base_product}」的垂直供应链扩款通过：新候选品 US 需求、IP 与新规格打样均已独立核闭环。",
        matched_steps=["复用已验证工艺与供应链", "完成新候选品 US 需求/IP/打样三项独立校验"],
        next_action="借助老厂交期与成本优势推进小批试单。",
    )


def eval_xp23(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-23 用价格两端的异常销量筛出可验证的溢价。"""
    brand_or_pulse_only = _bool(ev.get("purely_brand_or_short_pulse"))
    attributable_upgrade = _str(ev.get("attributable_structure_or_material_upgrade"))
    higher_net_contrib = _bool(ev.get("net_contribution_higher_after_cost"))

    if brand_or_pulse_only is True:
        return _res(
            "XP-23", "falsified",
            "白牌溢价证伪：高价端异常销量 100% 来自强品牌光环或短期站外脉冲，白牌无法直接复制该溢价。",
            matched_steps=["剥离头部大牌效应与短期脉冲", "判定白牌可复制溢价不成立"],
            next_action="退回主流价带竞争，或寻找具备明确结构升级抓手的细分款。",
        )
    if brand_or_pulse_only is None or not attributable_upgrade or higher_net_contrib is None:
        return _res(
            "XP-23", "pending_verification",
            "高价高销归因要素不可拆（未明确剥离品牌/脉冲影响，或未核对结构升级扣成本后净贡献），暂标待验证。",
            next_action="拆解高价款详情页/评论卖点与成本增量，验证白牌可复制性。",
        )
    if higher_net_contrib is False:
        return _res(
            "XP-23", "falsified",
            f"虽然可归因于「{attributable_upgrade}」，但扣除升级成本与费用后单件净贡献并未提升，高价溢价不划算。",
            next_action="暂缓高价升级方案。",
        )
    return _res(
        "XP-23", "evidence_supported",
        f"可复制溢价成立：已剥离大牌与脉冲因素，高价高销明确归因于「{attributable_upgrade}」，且扣成本后净贡献更高。",
        matched_steps=["识别高价端异常销量", "剥离品牌与短脉冲", "验证结构/材质升级带来更高净贡献"],
        next_action="按该可复制升级点制定微创新打样规格。",
    )


def eval_xp24(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-24 用主题的供给份额和销量份额交叉筛非标款。"""
    theme = _str(ev.get("theme_name"))
    same_window = _bool(ev.get("same_window_full_sample"))
    sales_share = _num(ev.get("theme_sales_share_pct"))
    supply_share = _num(ev.get("theme_supply_share_pct"))
    single_head_dominance = _bool(ev.get("advantage_vanishes_without_single_top_asin"))
    seasonal_pulse_only = _bool(ev.get("advantage_vanishes_without_seasonal_pulse"))

    if not theme or same_window is not True or sales_share is None or supply_share is None or single_head_dominance is None or seasonal_pulse_only is None:
        return _res(
            "XP-24", "pending_verification",
            "缺少同窗完整非标主题样本，或未完成单头部 ASIN 与季节脉冲剥离校验，暂无法确立主题机会。",
            next_action="在同一时间窗同分母统计各视觉主题的销量份额与供给份额，并排查单链接垄断。",
        )
    if single_head_dominance or seasonal_pulse_only:
        why = []
        if single_head_dominance:
            why.append("剔除单一头部超级 ASIN 后优势消失")
        if seasonal_pulse_only:
            why.append("剔除过季/节日脉冲后优势消失")
        return _res(
            "XP-24", "falsified",
            f"非标主题「{theme}」供需错配证伪：{'且'.join(why)}，非健康可切入的非标主题。",
            matched_steps=["同分母计算主题供需份额", "剥离单一头部与季节脉冲后优势消失"],
            next_action="转向多链接共同起量且非过季脉冲的主题方向。",
        )
    ratio = round(sales_share / max(supply_share, 0.1), 2)
    if sales_share <= supply_share:
        return _res(
            "XP-24", "falsified",
            f"非标主题「{theme}」销量份额 {sales_share:.1f}% ≤ 供给份额 {supply_share:.1f}%（供需比 {ratio}x），属于供给过剩红海主题。",
            details={"sales_share_pct": sales_share, "supply_share_pct": supply_share, "demand_supply_ratio": ratio},
            next_action="避开供给过剩主题，筛选销量份额高于供给份额的错配主题。",
        )
    return _res(
        "XP-24", "evidence_supported",
        f"非标主题「{theme}」机会成立：销量份额 {sales_share:.1f}% > 供给份额 {supply_share:.1f}%（供需比 {ratio}x），且排除单头部垄断与季节假脉冲。",
        matched_steps=["同窗同分母对比主题供需份额", "剥离单头部独占与季节脉冲"],
        details={"sales_share_pct": sales_share, "supply_share_pct": supply_share, "demand_supply_ratio": ratio},
        next_action="结合 XP-05 拆变体确认主力尺寸/配色后小批测款。",
    )


def eval_xp40(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-40 把配送资格和退货去向列入大件成本。"""
    dims_verified = _bool(ev.get("actual_dims_weight_and_eligibility_verified"))
    forward_profit = _num(ev.get("forward_unit_profit_usd"))
    return_rate = _num(ev.get("return_rate_pct"))
    p_parts = _num(ev.get("pct_parts_reship")) or 0.0
    p_resell = _num(ev.get("pct_resellable_return")) or 0.0
    p_dispose = _num(ev.get("pct_unsellable_dispose")) or 0.0
    c_parts = _num(ev.get("cost_parts_reship_usd"))
    c_resell = _num(ev.get("cost_resellable_return_usd"))
    c_dispose = _num(ev.get("cost_unsellable_dispose_usd"))

    if dims_verified is not True or None in (forward_profit, return_rate, c_parts, c_resell, c_dispose):
        return _res(
            "XP-40", "pending_verification",
            "缺少大件实重三边、配送/理赔资格或退货分去向成本，禁止拿普通小件正向配送费草率放行。",
            next_action="向货代与海外仓核实大件实测配送档位、配件补寄及退件弃置费率。",
        )

    r = return_rate / 100.0 if return_rate > 1 else return_rate
    total_split = p_parts + p_resell + p_dispose
    if total_split <= 0:
        return _res("XP-40", "pending_verification", "请填写退货中配件补寄、可二售退回、不可二售弃置三类去向比例。")
    w_parts, w_resell, w_dispose = p_parts / total_split, p_resell / total_split, p_dispose / total_split
    expected_return_drag = round(r * (w_parts * c_parts + w_resell * c_resell + w_dispose * c_dispose), 2)
    weighted_net = round((1.0 - r) * forward_profit - expected_return_drag, 2)
    details = {
        "forward_unit_profit_usd": forward_profit,
        "return_rate_pct": round(r * 100, 1),
        "expected_reverse_drag_usd": expected_return_drag,
        "weighted_real_net_profit_usd": weighted_net,
    }
    if weighted_net <= 0:
        return _res(
            "XP-40", "falsified",
            f"大件真实成本证伪：正向单件看似盈利 ${forward_profit:.2f}，但计入 {r*100:.1f}% 退货分去向逆向损耗（摊薄 -${expected_return_drag:.2f}/单）后，加权真实净贡献为 ${weighted_net:.2f} ≤ 0！",
            matched_steps=["核验大件配送资格", "按四类签收/退货去向加权核算真实净贡献 ≤ 0"],
            details=details,
            next_action="强化抗摔包装/配件易替换设计把不可二售率压下来，否则放弃该大件。",
        )
    return _res(
        "XP-40", "evidence_supported",
        f"大件全链路成本通过：计入退货四类去向摊薄损耗 ${expected_return_drag:.2f}/单后，加权真实单件净贡献仍为 +${weighted_net:.2f}。",
        matched_steps=["核验实重三边与配送资格", "按四类退货去向加权后仍具正净贡献"],
        details=details,
        next_action="按该加权真实净贡献带入 XP-22 资金周转上限测算。",
    )


def eval_xp44(ev: Dict[str, Any]) -> Dict[str, Any]:
    """XP-44 复用历史工作簿前检查外链和公式结果。"""
    checked = _bool(ev.get("workbook_audited"))
    formula_errors = _list_str(ev.get("formula_error_cells"))
    external_links = _list_str(ev.get("external_link_formulas"))
    uncached_count = _num(ev.get("uncached_formula_count")) or 0.0
    has_source_recalc = _bool(ev.get("has_original_source_to_recalc"))

    # 也支持直接粘贴公式/单元格文本自动扫描
    raw_snippet = _str(ev.get("sample_formula_text"))
    if raw_snippet:
        for tok in _FORMULA_ERR_TOKENS:
            if tok in raw_snippet.upper() and tok not in formula_errors:
                formula_errors.append(tok)
        if _EXTERNAL_LINK_RE.search(raw_snippet) and raw_snippet not in external_links:
            external_links.append(raw_snippet[:120])

    if checked is False:
        return _res(
            "XP-44", "pending_verification",
            "尚未对历史 Excel 工作簿执行外链与公式缓存体检，禁止直接复用其汇总结论。",
            next_action="通过系统导入表格自动体检，或人工检查公式错值与外部工作簿链接。",
        )

    issues = []
    if formula_errors:
        issues.append(f"公式错值（{', '.join(formula_errors[:5])}）")
    if external_links:
        issues.append(f"外部工作簿断链引用 {len(external_links)} 处")
    if uncached_count > 0:
        issues.append(f"公式无缓存值 {int(uncached_count)} 处")

    if issues:
        if has_source_recalc is False:
            return _res(
                "XP-44", "falsified",
                f"历史工作簿污染拦截：检出{'、'.join(issues)}，且缺少原始源表重算，严禁采信该表结论！",
                matched_steps=["扫描公式错值与外部断链", "缺源表重算直接拦截结论"],
                details={"formula_errors": formula_errors, "external_links": external_links, "uncached_count": int(uncached_count)},
                next_action="作废该历史工作簿结果，用最新源数据重新生成计算表。",
            )
        return _res(
            "XP-44", "pending_verification",
            f"历史工作簿检出异常：{'、'.join(issues)}；已拦截直接放行，请基于原始源表修复公式重算后再导入。",
            details={"formula_errors": formula_errors, "external_links": external_links, "uncached_count": int(uncached_count)},
            next_action="断开外部链接、修复错值公式并保存缓存值后重新上传。",
        )
    if checked is None and not raw_snippet:
        return _res("XP-44", "pending_verification", "请确认已完成工作簿体检或粘贴待检公式片段。")
    return _res(
        "XP-44", "evidence_supported",
        "历史工作簿体检通过：未检出外部断链、公式错误值或空缓存单元格，可安全复用。",
        matched_steps=["扫描全部公式与外链引用", "确认零断链零错值"],
        next_action="可正常导入选品加工台或作为算价底表。",
    )


# ==================== C. 静态防雷清单卡（XP-42 / XP-53） ====================

def eval_static_checklist(card_id: str, ev: Dict[str, Any]) -> Dict[str, Any]:
    """支持前端逐项勾选防雷清单并给出清晰进度与放行边界。"""
    items = STATIC_CHECKLISTS.get(card_id, [])
    checked_ids = set(_list_str(ev.get("checked_item_ids")))
    # 也支持直接按 id 传布尔值
    for it in items:
        if _bool(ev.get(it["id"])) is True:
            checked_ids.add(it["id"])
    risk_found = _bool(ev.get("blocking_risk_found"))
    risk_note = _str(ev.get("blocking_risk_note"))

    if risk_found is True:
        return _res(
            card_id, "hard_gate_paused",
            f"防雷核查检出阻断性风险：{risk_note or '存在未化解的本地适配或周边有效专利冲突'}，已触发硬门暂停。",
            matched_steps=["逐项执行静态防雷核查", "发现阻断性风险暂停推进"],
            details={"checked_count": len(checked_ids), "total_count": len(items)},
            next_action="彻底化解阻断风险或转向其他候选，并在台账记录淘汰防坑原因。",
        )
    missing_items = [it["title"] for it in items if it["id"] not in checked_ids]
    if missing_items:
        return _res(
            card_id, "pending_verification",
            f"防雷核查清单已完成 {len(checked_ids)}/{len(items)} 项，仍有 {len(missing_items)} 项未勾选核实。",
            details={"checked_count": len(checked_ids), "total_count": len(items), "missing_items": missing_items},
            next_action="逐条补齐剩余清单项：" + "；".join(missing_items[:3]) + ("…" if len(missing_items) > 3 else ""),
        )
    handoff = "XP-37 同窗需求验证" if card_id == "XP-42" else "XP-51 五维合规尺子人工签字放行"
    return _res(
        card_id, "evidence_supported",
        f"全部 {len(items)} 项防雷清单已核查勾选，未发现阻断性风险；请转入 {handoff}。",
        matched_steps=[f"完成全部 {len(items)} 项防雷核查勾选"],
        details={"checked_count": len(checked_ids), "total_count": len(items)},
        next_action=f"移交 {handoff} 并保留核查留痕。",
    )


# ==================== D. 第 4 批 4 张原卡友好表单适配器 ====================

def _parse_num_list(v: Any) -> List[float]:
    if isinstance(v, list):
        return [float(x) for x in v if _num(x) is not None]
    return [float(x) for x in (_num(p) for p in re.split(r"[,，\s]+", str(v or "")) if p.strip()) if x is not None]


def _eval_batch4_friendly(card_id: str, ev: Dict[str, Any]) -> Dict[str, Any]:
    """把直观中文表单字段转译为 discovery_cards 严格模型并执行，同时兼容直接传原模型字段。"""
    cls = discovery_cards.ENGINES[card_id]
    payload = deepcopy(ev)
    if card_id == "XP-37" and "站点" not in payload:
        weeks = _list_str(ev.get("week_starts"))
        asins = _list_str(ev.get("clicked_forms"))
        click_map: Dict[str, str] = {}
        for i, item in enumerate(asins):
            if ":" in item or "：" in item:
                k, _, val = re.split(r"[:：]", item, maxsplit=1)[0], "", re.split(r"[:：]", item, maxsplit=1)[1]
                click_map[k.strip()] = val.strip()
            else:
                click_map[f"ASIN{i+1}"] = item.strip()
        payload = {
            "站点": _str(ev.get("site") or "US").upper(),
            "任务": _str(ev.get("task") or "目标使用任务"),
            "形态规格": _str(ev.get("target_form") or "目标形态"),
            "采样日": _str(ev.get("sample_date") or date.today().isoformat()),
            "周起始日": weeks,
            "宽词": {"原词": _str(ev.get("wide_term") or "wide term"), "单位": "次", "曲线": _parse_num_list(ev.get("wide_series"))} if ev.get("wide_series") else None,
            "精确": {"原词": _str(ev.get("exact_term") or "exact term"), "单位": "次", "曲线": _parse_num_list(ev.get("exact_series"))} if ev.get("exact_series") else None,
            "同义": [{"原词": _str(ev.get("synonym_term") or "synonym term"), "单位": "次", "曲线": _parse_num_list(ev.get("synonym_series"))}] if ev.get("synonym_series") else [],
            "主要点击ASIN形态": click_map,
            "点击完整": bool(_bool(ev.get("clicks_complete"))),
        }
    elif card_id == "XP-07" and "起量" not in payload:
        def _seg(days_key: str, buf_key: str, doc_key: str):
            d = _num(ev.get(days_key))
            if d is None:
                return None
            return {"天数": int(d), "缓冲": int(_num(ev.get(buf_key)) or 0), "书面依据": _str(ev.get(doc_key) or "书面确认时长")}
        payload = {
            "起量": _str(ev.get("ramp_date") or "2027-05-01"),
            "峰值": _str(ev.get("peak_date") or "2027-05-15"),
            "退潮": _str(ev.get("fade_date") or "2027-06-01"),
            "最迟可售": _str(ev.get("latest_live_date") or "2027-03-15"),
            "最早启动": _str(ev.get("earliest_start_date") or "2027-01-15"),
            "入仓": _seg("inbound_days", "inbound_buf", "inbound_doc"),
            "运输": _seg("shipping_days", "shipping_buf", "shipping_doc"),
            "生产": _seg("prod_days", "prod_buf", "prod_doc"),
            "验样": _seg("sample_days", "sample_buf", "sample_doc"),
            "无更快路径凭证": _str(ev.get("no_faster_path_proof")) or None,
            "旺季库存清货": _str(ev.get("peak_clearance_plan")) or None,
            "全年库存清货": _str(ev.get("annual_clearance_plan")) or None,
        }
    elif card_id == "XP-11" and "词组" not in payload:
        task = _str(ev.get("task") or "目标任务")
        w1_use = _str(ev.get("term1_clicked_use") or task)
        w2_use = _str(ev.get("term2_clicked_use") or task)
        payload = {
            "任务": task,
            "词组": [
                {"原词": _str(ev.get("term1") or "词1"), "点击ASIN用途": {"B0A1": w1_use} if w1_use else {}, "属性": _list_str(ev.get("term1_attrs")), "点击完整": bool(_bool(ev.get("clicks_complete")))},
                {"原词": _str(ev.get("term2") or "词2"), "点击ASIN用途": {"B0A2": w2_use} if w2_use else {}, "属性": _list_str(ev.get("term2_attrs")), "点击完整": bool(_bool(ev.get("clicks_complete")))},
            ],
            "交付": _str(ev.get("delivery_proof")) or None,
            "组合供给": _str(ev.get("combo_supply_proof")) or None,
            "组合属性": _list_str(ev.get("combo_attrs")),
        }
    elif card_id == "XP-29" and "类型" not in payload:
        us_fit = _str(ev.get("us_use_fit"))
        payload = {
            "类型": _str(ev.get("referral_type") or "新品推荐"),
            "站点": _str(ev.get("site") or "US").upper(),
            "日期": _str(ev.get("sample_date") or date.today().isoformat()),
            "预测期": _str(ev.get("forecast_window")) or None,
            "原字段定义": {"field": _str(ev.get("field_definition"))} if _str(ev.get("field_definition")) else {},
            "原字段值": {"field": _str(ev.get("field_value"))} if _str(ev.get("field_value")) else {},
            "US用途": us_fit if us_fit in ("吻合", "不适配") else None,
            "用途凭证": _str(ev.get("use_proof")) or None,
            "US规格吻合凭证": _str(ev.get("spec_proof")) or None,
            "US价带": _str(ev.get("us_price_band")) or None,
            "US直竞": _str(ev.get("us_direct_comp")) or None,
            "US费用": _str(ev.get("us_fee_check")) or None,
            "US准入": _str(ev.get("us_compliance_check")) or None,
        }

    try:
        raw_out = cls.model_validate_json(json.dumps(payload, ensure_ascii=False)).evaluate()
    except Exception as exc:  # noqa: BLE001
        return _res(card_id, "pending_verification", f"表单参数校验未通过：{exc}", next_action="按提示补全必填日期或数值字段。")

    raw_state = str(raw_out.get("state") or "待验证")
    state_map = {
        "本窗支持": "evidence_supported", "排期可行": "evidence_supported", "生成规格": "evidence_supported", "候选": "evidence_supported",
        "本窗证伪": "falsified", "组合证伪": "falsified", "用途证伪": "falsified",
        "推迟": "hard_gate_paused", "分歧": "evidence_conflict", "待验证": "pending_verification",
    }
    norm_state = state_map.get(raw_state, "pending_verification")
    details = {k: v for k, v in raw_out.items() if k not in ("state", "reason")}
    details["raw_card_state"] = raw_state
    return _res(card_id, norm_state, str(raw_out.get("reason") or ""), details=details, matched_steps=[f"调用原卡确定性模型（输出：{raw_state}）"])


# ==================== 统一分派表 ====================

GAP_EVALUATORS: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
    # 17 张必补核心卡
    "XP-01": eval_xp01,
    "XP-02": eval_xp02,
    "XP-04": eval_xp04,
    "XP-05": eval_xp05,
    "XP-06": eval_xp06,
    "XP-09": eval_xp09,
    "XP-10": eval_xp10,
    "XP-18": eval_xp18,
    "XP-22": eval_xp22,
    "XP-28": eval_xp28,
    "XP-35": eval_xp35,
    "XP-39": eval_xp39,
    "XP-41": eval_xp41,
    "XP-43": eval_xp43,
    "XP-46": eval_xp46,
    "XP-51": eval_xp51,
    "XP-52": eval_xp52,
    # 5 张场景/品类自动启用卡
    "XP-12": eval_xp12,
    "XP-23": eval_xp23,
    "XP-24": eval_xp24,
    "XP-40": eval_xp40,
    "XP-44": eval_xp44,
}

BATCH4_CARD_IDS = ("XP-37", "XP-07", "XP-11", "XP-29")
STATIC_GUIDE_IDS = ("XP-42", "XP-53")


def _f(name: str, label: str, kind: str = "text", *, placeholder: str = "", options: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"name": name, "label": label, "type": kind, "placeholder": placeholder}
    if options:
        out["options"] = options
    return out


_YES_NO = [{"value": "", "label": "未核实"}, {"value": "true", "label": "是 / 通过"}, {"value": "false", "label": "否 / 不符"}]
_DIM_STATUS = [{"value": "pending", "label": "待核实"}, {"value": "pass", "label": "官方检索通过"}, {"value": "rectified_pass", "label": "整改复检通过"}, {"value": "conflict", "label": "存在高风险冲突"}]

# 28 张可交互表单定义（22 新卡 + 4 第4批卡 + 2 静态防雷卡），彻底替代原始 JSON 输入！
FORM_SPECS: Dict[str, Dict[str, Any]] = {
    "XP-37": {
        "fields": [
            _f("site", "目标站点", "text", placeholder="US"),
            _f("task", "使用任务", "text", placeholder="如：窄台面整理"),
            _f("target_form", "拟做形态规格", "text", placeholder="如：窄台面托盘"),
            _f("sample_date", "采样日期", "date"),
            _f("week_starts", "同窗周起始日（逗号分隔）", "text", placeholder="2026-11-29,2026-12-06,2026-12-13,2026-12-20"),
            _f("wide_term", "宽词", "text"), _f("wide_series", "宽词逐周曲线（逗号分隔数字）", "text", placeholder="800,900,1000,1300"),
            _f("exact_term", "精确形态词", "text"), _f("exact_series", "精确词逐周曲线", "text", placeholder="60,70,85,100"),
            _f("synonym_term", "同义词", "text"), _f("synonym_series", "同义词逐周曲线", "text", placeholder="20,25,30,43"),
            _f("clicked_forms", "主要点击ASIN形态（ASIN:形态，逗号分隔）", "text", placeholder="B0TEST1:窄台面托盘"),
            _f("clicks_complete", "主要点击形态已核全？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"site": "US", "task": "窄台面整理", "target_form": "窄台面托盘", "sample_date": "2026-12-26", "week_starts": "2026-11-29,2026-12-06,2026-12-13,2026-12-20", "wide_term": "counter tray", "wide_series": "800,900,1000,1300", "exact_term": "narrow counter tray", "exact_series": "60,70,85,100", "synonym_term": "slim counter tray", "synonym_series": "20,25,30,43", "clicked_forms": "B0TEST1:窄台面托盘", "clicks_complete": "true"},
            "falsify": {"site": "US", "task": "窄台面整理", "target_form": "窄台面托盘", "sample_date": "2026-12-26", "week_starts": "2026-11-29,2026-12-06,2026-12-13,2026-12-20", "wide_term": "counter tray", "wide_series": "800,900,1000,1300", "exact_term": "narrow counter tray", "exact_series": "100,85,70,50", "synonym_term": "slim counter tray", "synonym_series": "45,35,28,15", "clicked_forms": "B0ALT1:壁挂置物架,B0ALT2:转角收纳盒", "clicks_complete": "true"},
            "pending": {"site": "US", "task": "窄台面整理", "target_form": "窄台面托盘", "sample_date": "2026-12-26", "week_starts": "2026-11-29,2026-12-06", "wide_term": "counter tray", "wide_series": "800,900", "exact_term": "narrow counter tray", "exact_series": "60,70", "clicks_complete": "false"},
        },
    },
    "XP-07": {
        "fields": [
            _f("ramp_date", "旺季起量日", "date"), _f("peak_date", "峰值日", "date"), _f("fade_date", "退潮日", "date"),
            _f("latest_live_date", "最迟可售日", "date"), _f("earliest_start_date", "团队最早启动日", "date"),
            _f("inbound_days", "入仓上架天数", "number"), _f("shipping_days", "头程运输天数", "number"),
            _f("prod_days", "大货生产天数", "number"), _f("sample_days", "打样验样天数", "number"),
            _f("no_faster_path_proof", "无更快路径凭证（超期时填）", "text"),
            _f("peak_clearance_plan", "旺季清货情景", "text"), _f("annual_clearance_plan", "全年清货情景", "text"),
        ],
        "presets": {
            "support": {"ramp_date": "2027-05-01", "peak_date": "2027-05-15", "fade_date": "2027-06-01", "latest_live_date": "2027-03-15", "earliest_start_date": "2027-01-10", "inbound_days": 14, "shipping_days": 21, "prod_days": 14, "sample_days": 7, "peak_clearance_plan": "促销周打折清尾货", "annual_clearance_plan": "保留常青基础款慢销"},
            "falsify": {"ramp_date": "2027-05-01", "peak_date": "2027-05-15", "fade_date": "2027-06-01", "latest_live_date": "2027-03-15", "earliest_start_date": "2027-02-15", "inbound_days": 14, "shipping_days": 21, "prod_days": 14, "sample_days": 7, "no_faster_path_proof": "空运运费超红线无替代路径", "peak_clearance_plan": "促销清仓", "annual_clearance_plan": "移海外仓"},
            "pending": {"ramp_date": "2027-05-01", "peak_date": "2027-05-15", "fade_date": "2027-06-01", "latest_live_date": "2027-03-15", "earliest_start_date": "2027-01-10", "inbound_days": 14},
        },
    },
    "XP-11": {
        "fields": [
            _f("task", "共同使用任务", "text"), _f("term1", "独立原词 1", "text"), _f("term1_clicked_use", "原词 1 点击用途", "text"), _f("term1_attrs", "原词 1 属性（逗号分隔）", "text"),
            _f("term2", "独立原词 2", "text"), _f("term2_clicked_use", "原词 2 点击用途", "text"), _f("term2_attrs", "原词 2 属性（逗号分隔）", "text"),
            _f("combo_attrs", "目标组合属性（逗号分隔）", "text"), _f("delivery_proof", "组合交付凭证", "text"), _f("combo_supply_proof", "组合供给凭证", "text"),
            _f("clicks_complete", "两组点击用途已核全？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"task": "窄台面整理", "term1": "stackable narrow tray", "term1_clicked_use": "窄台面整理", "term1_attrs": "叠置,窄台面", "term2": "2 tier counter tray", "term2_clicked_use": "窄台面整理", "term2_attrs": "双层,窄台面", "combo_attrs": "叠置,双层,窄台面", "delivery_proof": "模具可一体化交付", "combo_supply_proof": "1688 已有两家可打样", "clicks_complete": "true"},
            "falsify": {"task": "窄台面整理", "term1": "stackable narrow tray", "term1_clicked_use": "窄台面整理", "term1_attrs": "叠置,窄台面", "term2": "bedside phone dock", "term2_clicked_use": "床头充电支架", "term2_attrs": "充电,床头", "combo_attrs": "叠置,充电", "clicks_complete": "true"},
            "pending": {"task": "窄台面整理", "term1": "stackable narrow tray", "term1_clicked_use": "窄台面整理", "term1_attrs": "叠置", "term2": "2 tier counter tray", "term2_clicked_use": "窄台面整理", "term2_attrs": "双层", "clicks_complete": "false"},
        },
    },
    "XP-29": {
        "fields": [
            _f("referral_type", "线索来源类型", "select", options=[{"value": "新品推荐", "label": "新品推荐"}, {"value": "扩站", "label": "扩站推荐"}, {"value": "类目研究", "label": "类目研究（仅作背景）"}]),
            _f("site", "目标站点", "text", placeholder="US"), _f("sample_date", "采样日期", "date"), _f("forecast_window", "预测期", "text", placeholder="2027Q1"),
            _f("field_definition", "原推荐字段定义", "text"), _f("field_value", "原推荐字段值", "text"),
            _f("us_use_fit", "US 真实用途适配", "select", options=[{"value": "", "label": "未核实"}, {"value": "吻合", "label": "吻合"}, {"value": "不适配", "label": "不适配"}]),
            _f("use_proof", "US 用途核实凭证", "text"), _f("spec_proof", "US 规格吻合凭证", "text"),
            _f("us_price_band", "US 主力价带", "text"), _f("us_direct_comp", "US 直竞 ASIN", "text"),
            _f("us_fee_check", "US 实测费用核验", "text"), _f("us_compliance_check", "US 准入合规核验", "text"),
        ],
        "presets": {
            "support": {"referral_type": "新品推荐", "site": "US", "sample_date": "2026-12-26", "forecast_window": "2027Q1", "field_definition": "商机推荐分", "field_value": "高需求低供给", "us_use_fit": "吻合", "use_proof": "美国家庭台面高频刚需", "spec_proof": "实测 15 英寸美标适配", "us_price_band": "$24-$36", "us_direct_comp": "B0TEST0001", "us_fee_check": "FBA $4.95+关税10%", "us_compliance_check": "无专利冲突"},
            "falsify": {"referral_type": "扩站", "site": "US", "sample_date": "2026-12-26", "forecast_window": "2027Q1", "field_definition": "欧洲站热卖", "field_value": "欧标款", "us_use_fit": "不适配", "use_proof": "美国接口标准与电压不适配且本地已有更便宜替代品"},
            "pending": {"referral_type": "类目研究", "site": "US", "sample_date": "2026-12-26"},
        },
    },
    "XP-01": {
        "fields": [
            _f("target_audience", "目标人群", "text"), _f("usage_scene", "具体使用场景", "text"),
            _f("pain_and_loss", "痛点与具体损失", "text"), _f("amazon_keyword", "亚马逊站内核心词", "text"),
            _f("clicked_competitors_match_task", "同词前排点击竞品是否解决同一任务？", "select", options=_YES_NO),
            _f("clicked_competitors_actual_task", "若不一致，实际点击竞品在解决什么任务", "text"),
        ],
        "presets": {
            "support": {"target_audience": "美国家庭厨房高频洗碗人群", "usage_scene": "水龙头台面积水发霉场景", "pain_and_loss": "布垫吸水发臭需频繁拆洗", "amazon_keyword": "silicone faucet splash guard", "clicked_competitors_match_task": "true"},
            "falsify": {"target_audience": "租房小厨房用户", "usage_scene": "水龙头挡水", "pain_and_loss": "台面积水", "amazon_keyword": "kitchen sink rack", "clicked_competitors_match_task": "false", "clicked_competitors_actual_task": "前排全为大型沥水碗架"},
            "pending": {"target_audience": "厨房用户", "usage_scene": "热榜看到很火"},
        },
    },
    "XP-02": {
        "fields": [
            _f("site", "站点", "text", placeholder="US"), _f("raw_sample_count", "原始榜单样本数", "number"),
            _f("wrong_form_removed_count", "剔除错形态数量", "number"), _f("parent_dedup_removed_count", "父体去重剔除数量", "number"),
            _f("valid_direct_competitor_count", "净化后有效直竞数量", "number"), _f("unknown_child_sales_count", "未知子体销量样本数（单列）", "number"),
            _f("same_use_structure_intent_checked", "已按同用途/同结构/同意图三标准过滤？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"site": "US", "raw_sample_count": 50, "wrong_form_removed_count": 14, "parent_dedup_removed_count": 6, "valid_direct_competitor_count": 30, "unknown_child_sales_count": 3, "same_use_structure_intent_checked": "true"},
            "falsify": {"site": "US", "raw_sample_count": 50, "wrong_form_removed_count": 0, "parent_dedup_removed_count": 0, "valid_direct_competitor_count": 50, "same_use_structure_intent_checked": "false"},
            "pending": {"site": "US", "raw_sample_count": 15, "wrong_form_removed_count": 10, "parent_dedup_removed_count": 2, "valid_direct_competitor_count": 3, "same_use_structure_intent_checked": "true"},
        },
    },
    "XP-04": {
        "fields": [
            _f("root_cause_type", "差评真实归因", "select", options=[{"value": "", "label": "未分类"}, {"value": "quality_defect", "label": "本体质量缺陷"}, {"value": "logistics_damage", "label": "运输物流破损"}, {"value": "operation_misuse", "label": "操作误解/说明书不清"}, {"value": "missing_part", "label": "缺件漏发"}]),
            _f("proposed_change_target", "拟改对象", "select", options=[{"value": "product_structure", "label": "产品本体结构"}, {"value": "packaging", "label": "包材与防摔缓冲"}, {"value": "manual_label", "label": "说明书与提示贴"}, {"value": "qc_pack", "label": "出货清单与品控"}]),
            _f("claims_overall_rate_from_low_star_only", "是否仅抽低星却声称全体故障率？", "select", options=_YES_NO),
            _f("target_part", "绑定具体部件/包材", "text"), _f("factory_acceptance_test", "工厂试样验收标准", "text"), _f("delta_quote_cny", "增量报价（¥/件）", "number"),
        ],
        "presets": {
            "support": {"root_cause_type": "quality_defect", "proposed_change_target": "product_structure", "claims_overall_rate_from_low_star_only": "false", "target_part": "底部防滑硅胶加强筋与卡扣", "factory_acceptance_test": "24小时注水承压无渗漏+500次拆装无断裂", "delta_quote_cny": 2.8},
            "falsify": {"root_cause_type": "logistics_damage", "proposed_change_target": "product_structure", "claims_overall_rate_from_low_star_only": "false", "target_part": "改模具壁厚", "factory_acceptance_test": "无", "delta_quote_cny": 6.0},
            "pending": {"root_cause_type": "quality_defect", "proposed_change_target": "product_structure", "claims_overall_rate_from_low_star_only": "false"},
        },
    },
    "XP-05": {
        "fields": [
            _f("child_data_splittable", "子体销量或评论是否可拆分？", "select", options=_YES_NO),
            _f("same_window_or_age_normalized", "是否同窗或按上架时长归一化？", "select", options=_YES_NO),
            _f("target_variant_spec", "拟做目标子规格", "text"), _f("target_variant_share_pct", "目标子规格占比（%）", "number"),
            _f("top_driver_variant_spec", "父体真实第一主力规格", "text"), _f("top_driver_share_pct", "主力规格占比（%）", "number"),
        ],
        "presets": {
            "support": {"child_data_splittable": "true", "same_window_or_age_normalized": "true", "target_variant_spec": "17英寸深灰升级款", "target_variant_share_pct": 58, "top_driver_variant_spec": "17英寸深灰升级款", "top_driver_share_pct": 58},
            "falsify": {"child_data_splittable": "true", "same_window_or_age_normalized": "true", "target_variant_spec": "迷你粉红色", "target_variant_share_pct": 4, "top_driver_variant_spec": "标准黑色大号", "top_driver_share_pct": 76},
            "pending": {"child_data_splittable": "false", "target_variant_spec": "标准大号"},
        },
    },
    "XP-06": {
        "fields": [
            _f("new_release_share_pct", "新品占比（%）", "number"),
            _f("has_multi_period_history", "是否具备跨期销量序列？", "select", options=_YES_NO),
            _f("has_promo_exposure_check", "是否复查了促销周/站外放量？", "select", options=_YES_NO),
            _f("spike_only_in_promo_week", "低评新品是否仅在促销周突增？", "select", options=_YES_NO),
            _f("reverted_to_baseline_after_promo", "促后是否回落原基线？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"new_release_share_pct": 24, "has_multi_period_history": "true", "has_promo_exposure_check": "true", "spike_only_in_promo_week": "false", "reverted_to_baseline_after_promo": "false"},
            "falsify": {"new_release_share_pct": 38, "has_multi_period_history": "true", "has_promo_exposure_check": "true", "spike_only_in_promo_week": "true", "reverted_to_baseline_after_promo": "true"},
            "pending": {"new_release_share_pct": 30, "has_multi_period_history": "false", "has_promo_exposure_check": "false"},
        },
    },
    "XP-09": {
        "fields": [
            _f("hypothesis_to_verify", "待验证核心假设", "text"), _f("factory_hard_moq", "工厂硬 MOQ（件）", "number"),
            _f("unit_zero_recovery_cost_cny", "单件零回收全成本（¥）", "number"), _f("team_max_loss_cny", "团队最大可承受损失上限（¥）", "number"),
            _f("review_date", "复盘日期", "date"), _f("reorder_and_stop_rule", "补货线与止损线规则", "text"),
        ],
        "presets": {
            "support": {"hypothesis_to_verify": "升级防漏结构转化率≥12%且退货率≤5%", "factory_hard_moq": 200, "unit_zero_recovery_cost_cny": 45, "team_max_loss_cny": 15000, "review_date": "2027-03-15", "reorder_and_stop_rule": "30天自然单≥8/天且ACOS≤30%补货；否则清仓止损"},
            "falsify": {"hypothesis_to_verify": "验证大件新品转化", "factory_hard_moq": 500, "unit_zero_recovery_cost_cny": 120, "team_max_loss_cny": 20000, "review_date": "2027-03-15", "reorder_and_stop_rule": "30天复盘"},
            "pending": {"hypothesis_to_verify": "试卖看看", "factory_hard_moq": 200},
        },
    },
    "XP-10": {
        "fields": [
            _f("market_direct_demand_verified", "① 同形态直竞需求证据已核实？", "select", options=_YES_NO),
            _f("supply_quote_sample_leadtime_verified", "② 同规格书面报价/样品/交期已核实？", "select", options=_YES_NO),
            _f("factory_spec_matches_target_asin", "工厂报价规格与目标畅销 ASIN 一致？", "select", options=_YES_NO),
            _f("ip_compliance_status", "③ 目标站 IP 与合规核验", "select", options=[{"value": "pending", "label": "待核验"}, {"value": "pass", "label": "核验通过"}, {"value": "conflict", "label": "存在 IP/合规冲突"}]),
        ],
        "presets": {
            "support": {"market_direct_demand_verified": "true", "supply_quote_sample_leadtime_verified": "true", "factory_spec_matches_target_asin": "true", "ip_compliance_status": "pass"},
            "falsify": {"market_direct_demand_verified": "true", "supply_quote_sample_leadtime_verified": "true", "factory_spec_matches_target_asin": "false", "ip_compliance_status": "pass"},
            "pending": {"market_direct_demand_verified": "true", "supply_quote_sample_leadtime_verified": "false", "factory_spec_matches_target_asin": "true", "ip_compliance_status": "pending"},
        },
    },
    "XP-18": {
        "fields": [
            _f("same_brand_tier_and_pack_count", "是否同品牌梯队、同套装件数对照？", "select", options=_YES_NO),
            _f("base_price_usd", "基准款售价（$）", "number"), _f("upgraded_price_usd", "改款升级价（$）", "number"),
            _f("delta_purchase_usd", "改款增量采购成本（$）", "number"), _f("delta_logistics_usd", "改款增量物流/FBA（$）", "number"),
            _f("referral_fee_rate", "亚马逊佣金率（如 0.15）", "number"),
        ],
        "presets": {
            "support": {"same_brand_tier_and_pack_count": "true", "base_price_usd": 24.99, "upgraded_price_usd": 31.99, "delta_purchase_usd": 1.8, "delta_logistics_usd": 0.4, "referral_fee_rate": 0.15},
            "falsify": {"same_brand_tier_and_pack_count": "true", "base_price_usd": 24.99, "upgraded_price_usd": 26.49, "delta_purchase_usd": 2.2, "delta_logistics_usd": 0.5, "referral_fee_rate": 0.15},
            "pending": {"same_brand_tier_and_pack_count": "false", "base_price_usd": 24.99, "upgraded_price_usd": 39.99, "delta_purchase_usd": 1.5},
        },
    },
    "XP-22": {
        "fields": [
            _f("net_sale_cny", "单件成交净额（¥）", "number"), _f("non_purchase_unit_cost_cny", "除采购外单位全费用（¥）", "number"),
            _f("target_unit_profit_cny", "目标单位利润（¥）", "number"), _f("achievable_monthly_units", "可达月销（件）", "number"),
            _f("inventory_turnover_days", "库存周转天数", "number"), _f("cash_cycle_days", "资金占用/账期周期（天）", "number"),
            _f("cash_budget_cny", "团队现金总预算（¥）", "number"), _f("current_quote_cny", "当前工厂报价（¥，可选）", "number"),
        ],
        "presets": {
            "support": {"net_sale_cny": 210, "non_purchase_unit_cost_cny": 120, "target_unit_profit_cny": 42, "achievable_monthly_units": 300, "inventory_turnover_days": 60, "cash_cycle_days": 60, "cash_budget_cny": 35000, "current_quote_cny": 38},
            "falsify": {"net_sale_cny": 210, "non_purchase_unit_cost_cny": 120, "target_unit_profit_cny": 42, "achievable_monthly_units": 600, "inventory_turnover_days": 75, "cash_cycle_days": 75, "cash_budget_cny": 25000, "current_quote_cny": 40},
            "pending": {"net_sale_cny": 210, "non_purchase_unit_cost_cny": 120},
        },
    },
    "XP-28": {
        "fields": [
            _f("macro_category_size", "宏观大类体量说明（仅作背景）", "text"),
            _f("derived_from_macro_ratio", "是否用宏观体量乘比例推算单款销量？", "select", options=_YES_NO),
            _f("same_form_niche_monthly_units", "同形态细分词簇实证月销（件）", "number"),
            _f("target_rank_achievable_monthly_units", "单款目标位次可达月销（件）", "number"),
            _f("min_viable_monthly_units", "团队最低可行月销底线（件）", "number"),
        ],
        "presets": {
            "support": {"macro_category_size": "厨房收纳大盘月销50万件", "derived_from_macro_ratio": "false", "same_form_niche_monthly_units": 12000, "target_rank_achievable_monthly_units": 450, "min_viable_monthly_units": 200},
            "falsify": {"macro_category_size": "垃圾桶大盘月销100万件", "derived_from_macro_ratio": "true", "same_form_niche_monthly_units": 350, "target_rank_achievable_monthly_units": 45, "min_viable_monthly_units": 200},
            "pending": {"macro_category_size": "大盘很大", "derived_from_macro_ratio": "true"},
        },
    },
    "XP-35": {
        "fields": [
            _f("initial_entry_snapshot", "首判入场快照（原假设）", "text"),
            _f("target_band_head_reviews", "目标价带头部评价门槛（条）", "number"),
            _f("team_reachable_reviews", "团队当前可达评价能力（条）", "number"),
            _f("required_launch_budget_cny", "所需启动推广资金（¥）", "number"),
            _f("team_max_trial_budget_cny", "团队最大可承受试错预算（¥）", "number"),
            _f("stop_loss_line", "停项线约定", "text"),
        ],
        "presets": {
            "support": {"initial_entry_snapshot": "切$29.99细分防漏垫，自然词门槛低", "target_band_head_reviews": 180, "team_reachable_reviews": 300, "required_launch_budget_cny": 35000, "team_max_trial_budget_cny": 50000, "stop_loss_line": "60天广告后净利转负即停项"},
            "falsify": {"initial_entry_snapshot": "冲大盘爆款榜", "target_band_head_reviews": 4500, "team_reachable_reviews": 200, "required_launch_budget_cny": 250000, "team_max_trial_budget_cny": 40000, "stop_loss_line": "亏完4万停"},
            "pending": {"initial_entry_snapshot": "看着不错先试试"},
        },
    },
    "XP-39": {
        "fields": [
            _f("tool_sources", "参与合并的工具来源（逗号分隔）", "text", placeholder="SIF,卖家精灵,西柚"),
            _f("same_site", "站点是否完全一致？", "select", options=_YES_NO),
            _f("same_asin_sample_set", "反查 ASIN 样本集是否一致？", "select", options=_YES_NO),
            _f("same_parent_child_scope", "父子体口径是否一致？", "select", options=_YES_NO),
            _f("same_time_window", "采样时间窗是否一致？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"tool_sources": "SIF,卖家精灵,西柚", "same_site": "true", "same_asin_sample_set": "true", "same_parent_child_scope": "true", "same_time_window": "true"},
            "falsify": {"tool_sources": "SIF,卖家精灵", "same_site": "true", "same_asin_sample_set": "false", "same_parent_child_scope": "true", "same_time_window": "false"},
            "pending": {"tool_sources": "SIF,西柚"},
        },
    },
    "XP-41": {
        "fields": [
            _f("real_test_scene", "真实动作对照测试场景", "text"),
            _f("tested_against_original_competitor", "是否与原版直竞同场实测对照？", "select", options=_YES_NO),
            _f("original_failure_count", "原版失败次数", "number"), _f("revised_failure_count", "改版失败次数", "number"),
            _f("measurable_task_improvement", "操作步数/失败率/兼容性是否可感知改善？", "select", options=_YES_NO),
            _f("delta_cost_cny", "增量采购成本（¥/件）", "number"), _f("delta_lead_time_days", "交期变化（天）", "number"),
        ],
        "presets": {
            "support": {"real_test_scene": "美标窄台面单手安装+24小时冲水", "tested_against_original_competitor": "true", "original_failure_count": 6, "revised_failure_count": 0, "measurable_task_improvement": "true", "delta_cost_cny": 2.5, "delta_lead_time_days": 3},
            "falsify": {"real_test_scene": "台面冲水测试", "tested_against_original_competitor": "true", "original_failure_count": 5, "revised_failure_count": 5, "measurable_task_improvement": "false", "delta_cost_cny": 3.0, "delta_lead_time_days": 5},
            "pending": {"real_test_scene": "尚未收到样品", "tested_against_original_competitor": "false"},
        },
    },
    "XP-43": {
        "fields": [
            _f("api_status", "接口/导入状态", "text", placeholder="SUCCESS"),
            _f("page_rendered_ok", "页面渲染/导表结构正常？", "select", options=_YES_NO),
            _f("valid_product_rows", "有效商品记录数", "number"), _f("core_field_completeness_pct", "核心字段完整率（%）", "number"),
            _f("would_claim_zero_competition_blue_ocean", "是否拟据此判“零竞争蓝海”？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"api_status": "SUCCESS", "page_rendered_ok": "true", "valid_product_rows": 36, "core_field_completeness_pct": 94, "would_claim_zero_competition_blue_ocean": "false"},
            "falsify": {"api_status": "SUCCESS", "page_rendered_ok": "false", "valid_product_rows": 0, "core_field_completeness_pct": 0, "would_claim_zero_competition_blue_ocean": "true"},
            "pending": {"api_status": "SUCCESS", "page_rendered_ok": "true", "valid_product_rows": 0, "core_field_completeness_pct": 10, "would_claim_zero_competition_blue_ocean": "false"},
        },
    },
    "XP-46": {
        "fields": [
            _f("has_variant_and_traffic_fields", "是否已取得变体历史与自然流量结构字段？", "select", options=_YES_NO),
            _f("review_growth_far_exceeds_sales", "评论增速是否异常远超销量增速？", "select", options=_YES_NO),
            _f("cross_category_old_variant_merge_trace", "是否存在跨类老变体异常合并痕迹？", "select", options=_YES_NO),
            _f("brand_terms_dominate_organic_sales", "品牌词是否垄断绝大部分自然销量？", "select", options=_YES_NO),
            _f("independent_organic_demand_sufficient", "剔除异常后独立自然可复制需求是否充足？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"has_variant_and_traffic_fields": "true", "review_growth_far_exceeds_sales": "false", "cross_category_old_variant_merge_trace": "false", "brand_terms_dominate_organic_sales": "false", "independent_organic_demand_sufficient": "true"},
            "falsify": {"has_variant_and_traffic_fields": "true", "review_growth_far_exceeds_sales": "true", "cross_category_old_variant_merge_trace": "true", "brand_terms_dominate_organic_sales": "true", "independent_organic_demand_sufficient": "false"},
            "pending": {"has_variant_and_traffic_fields": "false"},
        },
    },
    "XP-51": {
        "fields": [
            _f("trademark_status", "① 商标词核验状态", "select", options=_DIM_STATUS), _f("trademark_evidence", "商标核验依据", "text"),
            _f("patent_status", "② 外观/发明专利状态", "select", options=_DIM_STATUS), _f("patent_evidence", "专利核验依据", "text"),
            _f("copyright_status", "③ 图片/文案版权状态", "select", options=_DIM_STATUS), _f("copyright_evidence", "版权核验依据", "text"),
            _f("safety_cert_status", "④ 材质与安规认证状态", "select", options=_DIM_STATUS), _f("safety_cert_evidence", "认证核验依据", "text"),
            _f("restricted_policy_status", "⑤ 站点禁限售状态", "select", options=_DIM_STATUS), _f("restricted_policy_evidence", "站点政策核验依据", "text"),
        ],
        "presets": {
            "support": {"trademark_status": "pass", "trademark_evidence": "USPTO 检索无冲突", "patent_status": "pass", "patent_evidence": "美欧外观与实用专利排查无撞款", "copyright_status": "pass", "copyright_evidence": "全部自主拍摄建模出图", "safety_cert_status": "pass", "safety_cert_evidence": "已备食品级硅胶 FDA 检测报告", "restricted_policy_status": "pass", "restricted_policy_evidence": "非美站受限品类"},
            "falsify": {"trademark_status": "pass", "trademark_evidence": "USPTO 无冲突", "patent_status": "conflict", "patent_evidence": "命中美标有效外观专利 D981234", "copyright_status": "pass", "copyright_evidence": "自拍", "safety_cert_status": "pass", "safety_cert_evidence": "常规家居", "restricted_policy_status": "pass", "restricted_policy_evidence": "正常"},
            "pending": {"trademark_status": "pass", "trademark_evidence": "USPTO 无冲突", "patent_status": "pass", "patent_evidence": "1688公模在售大家都卖", "copyright_status": "pass", "copyright_evidence": "直接用供应商详情图", "safety_cert_status": "pass", "safety_cert_evidence": "常规", "restricted_policy_status": "pass", "restricted_policy_evidence": "正常"},
        },
    },
    "XP-52": {
        "fields": [
            _f("has_source_time_and_fingerprint", "全部证据是否具备来源时间与内容指纹？", "select", options=_YES_NO),
            _f("duplicate_fingerprint_double_counted", "是否将同指纹数据重复导入叠加权重？", "select", options=_YES_NO),
            _f("historical_case_mixed_as_current_actual", "是否把历史案例旧估价混充为当期实测放行？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"has_source_time_and_fingerprint": "true", "duplicate_fingerprint_double_counted": "false", "historical_case_mixed_as_current_actual": "false"},
            "falsify": {"has_source_time_and_fingerprint": "true", "duplicate_fingerprint_double_counted": "false", "historical_case_mixed_as_current_actual": "true"},
            "pending": {"has_source_time_and_fingerprint": "false", "duplicate_fingerprint_double_counted": "false", "historical_case_mixed_as_current_actual": "false"},
        },
    },
    "XP-12": {
        "fields": [
            _f("verified_base_product", "已验证老品与复用工厂", "text"),
            _f("new_item_us_demand_status", "新候选品 US 独立需求核验", "select", options=[{"value": "pending", "label": "未核实"}, {"value": "supported", "label": "已核实成立"}, {"value": "falsified", "label": "已证伪"}]),
            _f("new_item_ip_verified", "新候选品已独立核验 IP？", "select", options=_YES_NO),
            _f("new_spec_sample_verified", "新规格已独立打样实测？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"verified_base_product": "老款硅胶沥水垫（东莞优品厂）", "new_item_us_demand_status": "supported", "new_item_ip_verified": "true", "new_spec_sample_verified": "true"},
            "falsify": {"verified_base_product": "老款硅胶沥水垫", "new_item_us_demand_status": "falsified", "new_item_ip_verified": "true", "new_spec_sample_verified": "false"},
            "pending": {"verified_base_product": "老款硅胶沥水垫（工厂推荐现货）", "new_item_us_demand_status": "pending", "new_item_ip_verified": "false", "new_spec_sample_verified": "false"},
        },
    },
    "XP-23": {
        "fields": [
            _f("purely_brand_or_short_pulse", "高价畅销是否 100% 来自强品牌或短脉冲？", "select", options=_YES_NO),
            _f("attributable_structure_or_material_upgrade", "可归因的结构/材质升级点", "text"),
            _f("net_contribution_higher_after_cost", "扣升级成本后单件净贡献是否更高？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"purely_brand_or_short_pulse": "false", "attributable_structure_or_material_upgrade": "加厚304不锈钢+隐藏式防滑底座", "net_contribution_higher_after_cost": "true"},
            "falsify": {"purely_brand_or_short_pulse": "true", "attributable_structure_or_material_upgrade": "纯知名国民大牌溢价", "net_contribution_higher_after_cost": "false"},
            "pending": {"attributable_structure_or_material_upgrade": "看起来更贵"},
        },
    },
    "XP-24": {
        "fields": [
            _f("theme_name", "非标视觉主题名", "text"),
            _f("same_window_full_sample", "是否为同窗完整样本？", "select", options=_YES_NO),
            _f("theme_sales_share_pct", "主题销量份额（%）", "number"), _f("theme_supply_share_pct", "主题链接供给份额（%）", "number"),
            _f("advantage_vanishes_without_single_top_asin", "剔除单一头部 ASIN 后优势是否消失？", "select", options=_YES_NO),
            _f("advantage_vanishes_without_seasonal_pulse", "剔除季节脉冲后优势是否消失？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"theme_name": "奶油法式复古褶皱亚麻窗帘", "same_window_full_sample": "true", "theme_sales_share_pct": 18.5, "theme_supply_share_pct": 7.2, "advantage_vanishes_without_single_top_asin": "false", "advantage_vanishes_without_seasonal_pulse": "false"},
            "falsify": {"theme_name": "某单一爆款独享主题", "same_window_full_sample": "true", "theme_sales_share_pct": 15.0, "theme_supply_share_pct": 6.0, "advantage_vanishes_without_single_top_asin": "true", "advantage_vanishes_without_seasonal_pulse": "false"},
            "pending": {"theme_name": "田园碎花", "same_window_full_sample": "false"},
        },
    },
    "XP-40": {
        "fields": [
            _f("actual_dims_weight_and_eligibility_verified", "已核实实重三边、大件配送与理赔资格？", "select", options=_YES_NO),
            _f("forward_unit_profit_usd", "正向签收单件净利（$）", "number"), _f("return_rate_pct", "预估大件退货率（%）", "number"),
            _f("pct_parts_reship", "退货去向：配件补寄占比（%）", "number"), _f("cost_parts_reship_usd", "配件补寄单次成本（$）", "number"),
            _f("pct_resellable_return", "退货去向：可二售退回占比（%）", "number"), _f("cost_resellable_return_usd", "可二售退回损耗（$）", "number"),
            _f("pct_unsellable_dispose", "退货去向：不可二售弃置占比（%）", "number"), _f("cost_unsellable_dispose_usd", "不可二售弃置全损（$）", "number"),
        ],
        "presets": {
            "support": {"actual_dims_weight_and_eligibility_verified": "true", "forward_unit_profit_usd": 22, "return_rate_pct": 8, "pct_parts_reship": 50, "cost_parts_reship_usd": 12, "pct_resellable_return": 30, "cost_resellable_return_usd": 18, "pct_unsellable_dispose": 20, "cost_unsellable_dispose_usd": 55},
            "falsify": {"actual_dims_weight_and_eligibility_verified": "true", "forward_unit_profit_usd": 9, "return_rate_pct": 15, "pct_parts_reship": 10, "cost_parts_reship_usd": 15, "pct_resellable_return": 20, "cost_resellable_return_usd": 25, "pct_unsellable_dispose": 70, "cost_unsellable_dispose_usd": 85},
            "pending": {"actual_dims_weight_and_eligibility_verified": "false", "forward_unit_profit_usd": 18},
        },
    },
    "XP-44": {
        "fields": [
            _f("workbook_audited", "是否已完成工作簿外链与公式体检？", "select", options=_YES_NO),
            _f("sample_formula_text", "待检公式或单元格内容片段（可选）", "text", placeholder="如 =VLOOKUP(A2,[旧表.xlsx]Sheet1!A:B,2,0) 或 #REF!"),
            _f("formula_error_cells", "检出的错值单元格（逗号分隔）", "text"),
            _f("external_link_formulas", "检出的外部工作簿链接（逗号分隔）", "text"),
            _f("uncached_formula_count", "公式无缓存值数量", "number"),
            _f("has_original_source_to_recalc", "是否具备原始源表可供重算？", "select", options=_YES_NO),
        ],
        "presets": {
            "support": {"workbook_audited": "true", "uncached_formula_count": 0, "has_original_source_to_recalc": "true"},
            "falsify": {"workbook_audited": "true", "sample_formula_text": "=[2024报价.xlsx]Cost!B4 / #REF!", "uncached_formula_count": 3, "has_original_source_to_recalc": "false"},
            "pending": {"workbook_audited": "false"},
        },
    },
    "XP-42": {
        "checklist_mode": True,
        "fields": [
            _f("blocking_risk_found", "是否发现阻断性美标/法规/替代品风险？", "select", options=_YES_NO),
            _f("blocking_risk_note", "风险说明（如有）", "text"),
        ],
        "presets": {
            "support": {"checked_item_ids": [x["id"] for x in STATIC_CHECKLISTS["XP-42"]], "blocking_risk_found": "false"},
            "falsify": {"checked_item_ids": ["us_units"], "blocking_risk_found": "true", "blocking_risk_note": "欧标 220V 电器无 UL 认证且改模成本超预算"},
            "pending": {"checked_item_ids": ["us_units", "us_price_band"], "blocking_risk_found": "false"},
        },
    },
    "XP-53": {
        "checklist_mode": True,
        "fields": [
            _f("blocking_risk_found", "是否发现周边在有效期内的改良/局部外观专利冲突？", "select", options=_YES_NO),
            _f("blocking_risk_note", "专利冲突说明（如有）", "text"),
        ],
        "presets": {
            "support": {"checked_item_ids": [x["id"] for x in STATIC_CHECKLISTS["XP-53"]], "blocking_risk_found": "false"},
            "falsify": {"checked_item_ids": ["patent_legal_status"], "blocking_risk_found": "true", "blocking_risk_note": "主专利虽过期，但核心卡扣存在 2023 年新授权延续案"},
            "pending": {"checked_item_ids": ["patent_legal_status"], "blocking_risk_found": "false"},
        },
    },
}


def list_evaluable_cards() -> List[Dict[str, Any]]:
    """返回全部 28 张支持表单化交互核验的 XP 卡元数据、表单结构与三态预设样例。"""
    order = list(BATCH4_CARD_IDS) + list(GAP_EVALUATORS.keys()) + list(STATIC_GUIDE_IDS)
    out: List[Dict[str, Any]] = []
    for cid in order:
        meta = get_card(cid)
        if not meta:
            continue
        spec = deepcopy(FORM_SPECS.get(cid, {"fields": [], "presets": {}}))
        out.append({
            "card_id": cid,
            "title": meta["title"],
            "stage_module": meta["stage_module"],
            "stage_short": meta["stage_short"],
            "evidence_grade": meta["evidence_grade"],
            "grade_note": meta.get("grade_note", ""),
            "execution_tier": meta["execution_tier"],
            "plain_summary": meta["plain_summary"],
            "source_refs": meta["source_refs"],
            "checklist": meta.get("checklist", []),
            "form_spec": spec,
        })
    return out


def evaluate_card(card_id: str, evidence: Dict[str, Any]) -> Dict[str, Any]:
    """统一执行任意已注册可交互 XP 卡（22 新卡 + 4 第4批原卡 + 2 静态防雷核查清单卡）。"""
    cid = str(card_id or "").strip().upper()
    if cid.startswith("XP") and not cid.startswith("XP-"):
        cid = "XP-" + cid[2:].zfill(2)
    ev = evidence if isinstance(evidence, dict) else {}
    if cid in GAP_EVALUATORS:
        return GAP_EVALUATORS[cid](ev)
    if cid in BATCH4_CARD_IDS:
        return _eval_batch4_friendly(cid, ev)
    if cid in STATIC_GUIDE_IDS:
        return eval_static_checklist(cid, ev)
    raise ValueError(f"暂不支持独立表单测算的卡片：{card_id}（主流程规则卡已在加工台自动执行）")
