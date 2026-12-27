# -*- coding: utf-8 -*-
"""第 1 批方法论进化通用底座（P0-1 逆向找品 & P0-2 站外热点证伪共用）。

核心铁律（纯计算、零网络、零外部依赖）：
1. 统一状态枚举（EvidenceState）：
   - 主链：lead（线索）→ pending_verification（待验证）→ evidence_supported（证据支持）→ sampling_review（打样待审）
   - 旁路：evidence_conflict（证据冲突）、window_falsified（当前窗口证伪）、hard_gate_paused（硬门暂停）
   - 「证据支持」仅代表值得进下一道门，绝不等于直接执行通过。
2. 缺证据不判 0 分：缺必填证据、兼容未证、口径/窗口不齐、仅 1 年基线或趋势分歧一律置 pending_verification 并列明 missing_fields；
   明确反证才置 window_falsified，且必须填写 falsified_hypothesis（缺失则自动回落 pending_verification）。
3. 参数化线索（ParameterizedHint）：所有经验参考值必须携带口径与采样元数据且 editable=True，禁止静默硬编码为全局否决阈值。
4. 宽词与同形态精确词双取证（XP-37）：严禁用父市场宽词高热冒充子形态精确词需求。
5. 观察态隔离（ShadowObservation）：observe_only 默认 True，只记录命中与依据，绝不改判主结论。
"""
from __future__ import annotations

import datetime
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

# ---------------- 1. 统一状态枚举 ----------------

LEAD = "lead"
PENDING_VERIFICATION = "pending_verification"
EVIDENCE_SUPPORTED = "evidence_supported"
SAMPLING_REVIEW = "sampling_review"
EVIDENCE_CONFLICT = "evidence_conflict"
WINDOW_FALSIFIED = "window_falsified"
HARD_GATE_PAUSED = "hard_gate_paused"

MAIN_CHAIN_STATES: Tuple[str, ...] = (
    LEAD,
    PENDING_VERIFICATION,
    EVIDENCE_SUPPORTED,
    SAMPLING_REVIEW,
)
BYPASS_STATES: Tuple[str, ...] = (
    EVIDENCE_CONFLICT,
    WINDOW_FALSIFIED,
    HARD_GATE_PAUSED,
)
ALL_STATES: Tuple[str, ...] = MAIN_CHAIN_STATES + BYPASS_STATES

STATE_LABELS: Dict[str, str] = {
    LEAD: "线索",
    PENDING_VERIFICATION: "待验证",
    EVIDENCE_SUPPORTED: "证据支持",
    SAMPLING_REVIEW: "打样待审",
    EVIDENCE_CONFLICT: "证据冲突",
    WINDOW_FALSIFIED: "当前窗口证伪",
    HARD_GATE_PAUSED: "硬门暂停",
}

STATE_DESCRIPTIONS: Dict[str, str] = {
    LEAD: "仅作为初始线索，尚未形成站内或结构化证据闭环",
    PENDING_VERIFICATION: "缺少关键证据、口径未对齐或存在未核实前提，不判 0 分，等待补证",
    EVIDENCE_SUPPORTED: "当前证据支持进入下一道门（不代表直接执行通过）",
    SAMPLING_REVIEW: "已具备打样复核条件，进入样品/供应链与实测验收",
    EVIDENCE_CONFLICT: "多路证据出现明显分歧（如宽词与精确词背离、站外与站内背离）",
    WINDOW_FALSIFIED: "在当前时间窗口内已有明确反证，证伪特定假设并留存复核入口",
    HARD_GATE_PAUSED: "触发结构性硬门暂停项（如强授权壁垒、极端适配窄口、结构吃净利）",
}


def now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def normalize_state(state: str) -> str:
    s = str(state or "").strip().lower()
    return s if s in ALL_STATES else PENDING_VERIFICATION


def build_state_record(
    state: str,
    *,
    reason: str,
    missing_fields: Optional[Iterable[str]] = None,
    falsified_hypothesis: Optional[str] = None,
    next_actions: Optional[Iterable[str]] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """构造带铁律校验的状态对象。

    铁律校验：
    - 置为 window_falsified 时必须提供非空 falsified_hypothesis；未提供则自动退回 pending_verification，
      防止无假设、无依据的误杀。
    - 标明 can_enter_next_gate（仅 evidence_supported / sampling_review 为 True）与
      execution_approved=False（绝不把证据支持写成直接执行通过）。
    """
    norm = normalize_state(state)
    missing = [str(x).strip() for x in (missing_fields or []) if str(x).strip()]
    hyp = str(falsified_hypothesis or "").strip()
    actions = [str(x).strip() for x in (next_actions or []) if str(x).strip()]
    final_reason = str(reason or "").strip()

    if norm == WINDOW_FALSIFIED and not hyp:
        norm = PENDING_VERIFICATION
        if "falsified_hypothesis" not in missing:
            missing.append("falsified_hypothesis")
        final_reason = (final_reason + "；" if final_reason else "") + "未填写被证伪假设，按铁律退回待验证"

    out: Dict[str, Any] = {
        "state": norm,
        "state_label": STATE_LABELS[norm],
        "state_desc": STATE_DESCRIPTIONS[norm],
        "reason": final_reason,
        "missing_fields": list(dict.fromkeys(missing)),
        "falsified_hypothesis": hyp or None,
        "next_actions": list(dict.fromkeys(actions)),
        "can_enter_next_gate": norm in (EVIDENCE_SUPPORTED, SAMPLING_REVIEW),
        "execution_approved": False,
    }
    if extra:
        out.update(extra)
    return out


# ---------------- 2. 参数化线索（ParameterizedHint） ----------------

@dataclass
class ParameterizedHint:
    """所有课程/经验阈值统一封装为可编辑、带口径与来源的参数化线索，禁止静默硬编码为全局否决线。"""
    key: str
    value: Any
    site: str = "US"
    category: str = "general"
    denominator_name: str = ""
    sampled_at: str = ""
    source_ref: str = ""
    editable: bool = True
    label: str = ""
    unit: str = ""
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["editable"] = True  # 强制保留可编辑标记
        return d


def make_hint(
    key: str,
    value: Any,
    *,
    site: str = "US",
    category: str = "general",
    denominator_name: str,
    source_ref: str,
    sampled_at: Optional[str] = None,
    label: str = "",
    unit: str = "",
    note: str = "",
    editable: bool = True,
) -> Dict[str, Any]:
    return ParameterizedHint(
        key=key,
        value=value,
        site=(site or "US").upper(),
        category=category or "general",
        denominator_name=denominator_name,
        sampled_at=sampled_at or datetime.date.today().isoformat(),
        source_ref=source_ref,
        editable=bool(editable),
        label=label or key,
        unit=unit,
        note=note,
    ).to_dict()


def default_parameterized_hints(site: str = "US", category: str = "general",
                                sampled_at: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """内置默认参数化线索集（调用方可按类目/用户配置覆盖 value，不作静默全局硬否决）。"""
    ts = sampled_at or datetime.date.today().isoformat()
    hints = [
        make_hint(
            "monthly_sales_prune_max", 300, site=site, category=category,
            denominator_name="候选属性分层样本单链接近30天月销量",
            sampled_at=ts, source_ref="XP-30/attribute_tree",
            label="低销量剔除参考线", unit="件/月",
            note="仅作属性树去噪开关，开启时必须保留低销量新品校验层，避免误杀新趋势",
        ),
        make_hint(
            "new_180d_listing_share_min", 0.20, site=site, category=category,
            denominator_name="Top样本中近6个月上架链接数 / 样本总链接数",
            sampled_at=ts, source_ref="XP-31/new_release_guard",
            label="6个月新品数量占比参考", unit="占比",
            note="必须与6个月新品销量占比联合看，单看数量占比容易误入伪蓝海",
        ),
        make_hint(
            "new_90d_listing_share_min", 0.10, site=site, category=category,
            denominator_name="Top样本中近3个月上架链接数 / 样本总链接数",
            sampled_at=ts, source_ref="XP-31/new_release_guard",
            label="3个月新品数量占比参考", unit="占比",
            note="需配合3个月新品销量占比与独立品牌数共同判断",
        ),
        make_hint(
            "new_180d_sales_share_min", 0.10, site=site, category=category,
            denominator_name="Top样本中近6个月上架新品月销之和 / 样本总月销",
            sampled_at=ts, source_ref="XP-31/new_release_guard",
            label="6个月新品销量占比参考", unit="占比",
            note="新品数量多但销量占比极低（如<3%）属于伪蓝海/无效铺货",
        ),
        make_hint(
            "amazon_retail_share_max", 0.20, site=site, category=category,
            denominator_name="自营/单强品牌链接销量之和 / 样本总月销",
            sampled_at=ts, source_ref="XP-31/new_release_guard",
            label="亚马逊自营占比参考上限", unit="占比",
            note="高于该值时需核查单条自营体量与价格压制，防止新品无法抢量",
        ),
        make_hint(
            "exact_to_broad_min_ratio", 0.10, site=site, category=category,
            denominator_name="同形态精确词搜索量 / 父市场宽词搜索量",
            sampled_at=ts, source_ref="XP-37/dual_demand",
            label="精确词/宽词体量比参考线", unit="占比",
            note="精确词远小于宽词且下滑时，禁止拿父词需求替代子形态需求",
        ),
    ]
    return {h["key"]: h for h in hints}


def merge_hints(overrides: Optional[Dict[str, Any]] = None, *,
                site: str = "US", category: str = "general") -> Dict[str, Dict[str, Any]]:
    base = default_parameterized_hints(site=site, category=category)
    if not isinstance(overrides, dict):
        return base
    for k, val in overrides.items():
        if k not in base:
            continue
        if isinstance(val, dict) and "value" in val:
            updated = dict(base[k])
            for fld in ("value", "site", "category", "denominator_name", "sampled_at", "source_ref", "note"):
                if val.get(fld) is not None:
                    updated[fld] = val[fld]
            updated["editable"] = True
            base[k] = updated
        elif isinstance(val, (int, float)) and not isinstance(val, bool):
            updated = dict(base[k])
            updated["value"] = val
            base[k] = updated
    return base


# ---------------- 3. 宽词 vs 同形态精确词双取证（XP-37） ----------------

def _to_float(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def check_broad_vs_exact_demand(
    *,
    broad_term: Optional[str] = None,
    broad_volume: Any = None,
    broad_trend_pct: Any = None,
    exact_term: Optional[str] = None,
    exact_volume: Any = None,
    exact_trend_pct: Any = None,
    period: str = "monthly",
    min_ratio_hint: float = 0.10,
    decline_warn_pct: float = -15.0,
) -> Dict[str, Any]:
    """XP-37 双取证校验器：同时校验父市场宽词与同形态精确词。

    判定逻辑：
    - 缺少同形态精确词或精确词搜索量 → pending_verification（缺证据不判 0 分）
    - 宽词高热但精确词体量远小（占比 < min_ratio_hint）且显著下滑（<= decline_warn_pct）
      → evidence_conflict（拦截“拿父词当子形态需求”的经典误判）
    - 宽词高热但精确词显著下滑（<= decline_warn_pct）→ evidence_conflict
    - 宽词体量远大于精确词（占比 < min_ratio_hint）但精确词趋势未知 → pending_verification
    - 精确词本身有独立体量且未显著下滑 → evidence_supported（仍仅代表进入下一道门）
    """
    b_term = str(broad_term or "").strip()
    e_term = str(exact_term or "").strip()
    b_vol = _to_float(broad_volume)
    e_vol = _to_float(exact_volume)
    b_tr = _to_float(broad_trend_pct)
    e_tr = _to_float(exact_trend_pct)

    missing: List[str] = []
    if not e_term:
        missing.append("exact_form_keyword")
    if e_vol is None:
        missing.append("exact_form_search_volume")
    if not b_term:
        missing.append("broad_parent_keyword")
    if b_vol is None:
        missing.append("broad_parent_search_volume")

    ratio: Optional[float] = None
    if b_vol is not None and b_vol > 0 and e_vol is not None and e_vol >= 0:
        ratio = round(e_vol / b_vol, 4)

    base = {
        "rule_ref": "XP-37/dual_demand",
        "period": period,
        "broad": {"term": b_term or None, "volume": b_vol, "trend_pct": b_tr},
        "exact": {"term": e_term or None, "volume": e_vol, "trend_pct": e_tr},
        "exact_to_broad_ratio": ratio,
        "broad_proxy_blocked": False,
    }

    if not e_term or e_vol is None:
        return {
            **base,
            **build_state_record(
                PENDING_VERIFICATION,
                reason="缺少同形态精确词需求证据，禁止仅凭父市场宽词放行",
                missing_fields=missing,
                next_actions=["补充同形态精确词的搜索量与同比趋势，与父市场宽词做双取证"],
            ),
        }

    # 场景 1：父词大盘热，但同形态精确词体量远小且显著萎缩
    tiny_vs_broad = ratio is not None and ratio < float(min_ratio_hint)
    exact_declining = e_tr is not None and e_tr <= float(decline_warn_pct)
    broad_healthy = (b_tr is None or b_tr >= -5.0) and (b_vol is not None and b_vol > 0)

    if exact_declining and (tiny_vs_broad or broad_healthy):
        base["broad_proxy_blocked"] = True
        detail = f"同形态精确词「{e_term}」"
        if ratio is not None:
            detail += f"搜索量仅占父词「{b_term}」的 {ratio:.1%}（{e_vol:g} vs {b_vol:g}）"
        else:
            detail += f"搜索量 {e_vol:g}"
        detail += f" 且同比下滑 {e_tr:+.1f}%，不得拿父市场宽词冒充该子形态需求"
        return {
            **base,
            **build_state_record(
                EVIDENCE_CONFLICT,
                reason=detail,
                missing_fields=missing,
                falsified_hypothesis=f"假设父词「{b_term or '父市场'}」的需求热度可直接等同于子形态「{e_term}」需求",
                next_actions=[
                    "排查是否存在更贴合买家用词的同形态英文同义词",
                    "若多同义精确词均下滑，建议在当前窗口证伪该子形态",
                ],
            ),
        }

    if tiny_vs_broad and e_tr is None:
        base["broad_proxy_blocked"] = True
        return {
            **base,
            **build_state_record(
                PENDING_VERIFICATION,
                reason=(f"同形态精确词「{e_term}」仅占父词「{b_term}」体量的 {ratio:.1%}，"
                        "且缺少精确词趋势数据，暂不能以父词替代验证"),
                missing_fields=missing + ["exact_form_trend_pct"],
                next_actions=["补采同形态精确词近 12–24 个月趋势曲线后再判"],
            ),
        }

    if e_vol <= 0:
        return {
            **base,
            **build_state_record(
                WINDOW_FALSIFIED,
                reason=f"同形态精确词「{e_term}」目标站搜索量为 0，需求未在目标站显性化",
                missing_fields=missing,
                falsified_hypothesis=f"假设「{e_term}」在目标站已有足够显性搜索需求",
                next_actions=["核查词汇迁移或更口语化的英文替代搜索词"],
            ),
        }

    if e_tr is None:
        return {
            **base,
            **build_state_record(
                PENDING_VERIFICATION,
                reason=f"同形态精确词「{e_term}」已有基础搜索量（{e_vol:g}），但缺少趋势数据",
                missing_fields=missing + ["exact_form_trend_pct"],
                next_actions=["补齐同形态精确词同比趋势后再推进"],
            ),
        }

    return {
        **base,
        **build_state_record(
            EVIDENCE_SUPPORTED,
            reason=(f"双取证通过：同形态精确词「{e_term}」搜索量 {e_vol:g}（趋势 {e_tr:+.1f}%）"
                    + (f"，占父词「{b_term}」{ratio:.1%}" if ratio is not None else "")),
            missing_fields=missing,
            next_actions=["继续核验同形态直接竞品、标价历史与新品销量份额"],
        ),
    }


# ---------------- 4. 观察态记录结构（ShadowObservation） ----------------

@dataclass
class ShadowObservation:
    """观察态记录：默认 observe_only=True，写入 verdict.json.shadow_observations，绝不改判主结论。"""
    rule_id: str
    module: str
    title: str
    state: str
    summary: str
    observe_only: bool = True
    metrics: Dict[str, Any] = field(default_factory=dict)
    missing_fields: List[str] = field(default_factory=list)
    falsified_hypothesis: Optional[str] = None
    hints: List[Dict[str, Any]] = field(default_factory=list)
    evidence_refs: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=now_iso)

    def to_dict(self) -> Dict[str, Any]:
        norm = normalize_state(self.state)
        d = asdict(self)
        d["state"] = norm
        d["state_label"] = STATE_LABELS[norm]
        d["observe_only"] = bool(self.observe_only)
        return d


def build_shadow_observation(
    *,
    rule_id: str,
    module: str,
    title: str,
    state: str,
    summary: str,
    observe_only: bool = True,
    metrics: Optional[Dict[str, Any]] = None,
    missing_fields: Optional[Iterable[str]] = None,
    falsified_hypothesis: Optional[str] = None,
    hints: Optional[List[Dict[str, Any]]] = None,
    evidence_refs: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    norm = normalize_state(state)
    missing = [str(x).strip() for x in (missing_fields or []) if str(x).strip()]
    hyp = str(falsified_hypothesis or "").strip() or None
    if norm == WINDOW_FALSIFIED and not hyp:
        norm = PENDING_VERIFICATION
        if "falsified_hypothesis" not in missing:
            missing.append("falsified_hypothesis")
    return ShadowObservation(
        rule_id=rule_id,
        module=module,
        title=title,
        state=norm,
        summary=summary,
        observe_only=bool(observe_only),
        metrics=dict(metrics or {}),
        missing_fields=missing,
        falsified_hypothesis=hyp,
        hints=list(hints or []),
        evidence_refs=[str(x) for x in (evidence_refs or []) if str(x).strip()],
    ).to_dict()
