# -*- coding: utf-8 -*-
"""推新与广告策略骨架：用本次选品测算出的保本 CPC / ACoS 与竞争数据，生成三阶段投放骨架。

说明：
- 只给"选品口径的推新骨架"，不是上线后的广告投放后台；
- 价格/预算规则里的点击次数、CTR 等是通用运营经验起点，不是平台规则，按自己类目实测调整；
- 用户在「进化中心」投喂的推新/CPC 打法会作为参考要点附在骨架后面，不覆盖本次测算的硬护栏。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.core.jsonio import read_json


def _num(v: Any) -> Optional[float]:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


def _fmt(v: Optional[float], digits: int = 2) -> str:
    if v is None:
        return "—"
    return f"{v:,.{digits}f}".rstrip("0").rstrip(".")


def load_user_ad_playbooks() -> List[Dict[str, Any]]:
    """读取进化中心沉淀的推新/广告打法（运行时数据，无文件时返回空列表）。"""
    path = settings.STORAGE_DIR / "evolution" / "ad_playbooks.json"
    data = read_json(path, default={}) or {}
    if not isinstance(data, dict):
        return []
    rows = data.get("playbooks")
    return [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else []


def build_strategy(facts: Optional[Dict[str, Any]] = None, verdict: Optional[Dict[str, Any]] = None,
                   cost_model: Optional[Dict[str, Any]] = None,
                   playbooks: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    facts = facts or {}
    verdict = verdict or {}
    cm = cost_model if isinstance(cost_model, dict) else (facts.get("cost_model") or {})
    sm = cm.get("summary") if isinstance(cm.get("summary"), dict) else {}
    scope = sm.get("contribution_scope", "广告后")
    sym = cm.get("symbol") or "$"
    currency = cm.get("currency") or facts.get("currency") or "USD"

    breakeven_cpc = _num(facts.get("breakeven_cpc_local"))
    if breakeven_cpc is None:
        breakeven_cpc = _num(sm.get("breakeven_cpc_local"))
    target_cpc = _num(facts.get("target_cpc_local"))
    if target_cpc is None:
        target_cpc = _num(sm.get("target_cpc_local"))
    breakeven_acos = _num(facts.get("breakeven_acos_pct"))
    if breakeven_acos is None:
        breakeven_acos = _num(sm.get("breakeven_acos_pct"))
    net_margin = _num(facts.get("net_margin_after_ad_pct"))
    if net_margin is None:
        net_margin = _num(sm.get("net_margin_after_ad_pct"))
    pre_margin = _num(facts.get("gross_margin_pct"))
    if pre_margin is None:
        pre_margin = _num(sm.get("pre_ad_margin_pct"))
    sale_local = _num((cm.get("inputs") or {}).get("sale_price_local"))
    if sale_local is None:
        sale_local = _num(facts.get("sale_price_local"))

    warnings: List[str] = []
    guardrails: Dict[str, Any] = {
        "currency": currency, "symbol": sym, "breakeven_cpc_local": breakeven_cpc,
        "target_cpc_local": target_cpc, "breakeven_acos_pct": breakeven_acos,
        "contribution_scope": scope, "pre_ad_margin_pct": pre_margin, "net_margin_after_ad_pct": net_margin,
        "bid_ceiling_local": None, "acos_target_pct": None,
    }
    if breakeven_cpc is None:
        warnings.append("缺保本 CPC：先完成成本测算（补售价/采购价/头程/FBA 或运行一次选品），否则不给预算和出价数字")
    elif breakeven_cpc <= 0:
        warnings.append("保本 CPC ≤ 0：当前广告前毛利为负，先修价格/成本，不建议直接投广告")
    else:
        candidates = [x for x in (target_cpc, breakeven_cpc * 0.8) if x is not None and x > 0]
        guardrails["bid_ceiling_local"] = round(min(candidates), 2) if candidates else round(breakeven_cpc * 0.8, 2)
    if breakeven_acos is not None and breakeven_acos > 0:
        guardrails["acos_target_pct"] = round(breakeven_acos * 0.6, 1)
        guardrails["breakeven_acos_pct"] = round(breakeven_acos, 1)

    bid = guardrails["bid_ceiling_local"]
    bid_txt = f"{sym}{_fmt(bid)}" if bid is not None else "待补成本后再定"
    tgt_txt = f"{sym}{_fmt(target_cpc)}" if target_cpc is not None else "待补"
    be_txt = f"{sym}{_fmt(breakeven_cpc)}" if breakeven_cpc is not None else "待补"
    acos_target = guardrails["acos_target_pct"]
    acos_txt = f"{acos_target:g}%" if acos_target is not None else "待补"
    be_acos_txt = f"{breakeven_acos:g}%" if breakeven_acos is not None else "待补"
    budget_lo = round(bid * 30, 2) if bid and bid > 0 else None
    budget_hi = round(bid * 50, 2) if bid and bid > 0 else None
    budget_txt = (f"日预算示例 {sym}{_fmt(budget_lo)}–{sym}{_fmt(budget_hi)}（起始出价 × 30–50 次点击；先小预算跑 3–5 天再调）"
                  if budget_lo is not None else "先补齐保本 CPC 再定日预算")

    stages = [
        {
            "phase": "冷启动期", "days": "第 1–14 天",
            "goal": "验证主图、价格与转化：用精准长尾词跑出首批出单词，不抢大词",
            "budget_rule": budget_txt,
            "bid_rule": f"起始出价上限 {bid_txt}（min(目标 CPC, 保本 CPC × 0.8)）；自动广告用低预算 20–30% 试探",
            "keyword_rule": "1 个核心精准词 + 3–5 个长尾场景词 + 自动广告（低预算）；上架即加品牌词、无关属性词否词",
            "checkpoints": ["7 天看点击率与转化率", "单词累计 10 次点击无单：先查主图/价格/词相关性，不急着加价"],
        },
        {
            "phase": "放量期", "days": "第 15–45 天",
            "goal": "只给有转化的搜索词/ASIN 加价，放大出单，压掉无效花费",
            "budget_rule": "对出单词/高转化 ASIN 每次加价 10–20%，每 3 天调一次；单次预算增幅不超过 30%",
            "bid_rule": f"CPC 控制在目标 CPC {tgt_txt} 以内；ACoS 目标 ≤ {acos_txt}（保本 ACoS {be_acos_txt} × 60%）",
            "keyword_rule": "加精准匹配出单词、同义变体与长尾场景词；自动广告每周否词；老词降价控 ACoS",
            "checkpoints": ["满 7 天用实际 ACoS 对比保本 ACoS", "ACoS 连续 7 天超过保本 ACoS 的词先降价或暂停"],
        },
        {
            "phase": "稳定期", "days": "第 46–90 天",
            "goal": "稳住自然排名与利润率，逐步降低广告依赖",
            "budget_rule": "按 7 天滚动净利率与 ACoS 调整预算，每次不超过 20%；预算移向稳定出单 ASIN",
            "bid_rule": f"利润老词防守出价控制在 {tgt_txt} 附近，必要时降到保本 CPC {be_txt} 的一半以下",
            "keyword_rule": "守住头部出单词，铺长尾与关联 ASIN；清理持续亏损词与低效自动组",
            "checkpoints": ["每周复盘 ACoS / 广告后净利率 / 自然排名", "30 天无增长且 ACoS 超线的活动降档"],
        },
    ]

    listing_actions: List[str] = []
    diff = _num(facts.get("review_band_difficulty_pct"))
    median_reviews = _num(facts.get("median_reviews"))
    young_share = _num(facts.get("young_listing_share"))
    natural_share = _num(facts.get("natural_share"))
    if diff is not None and diff > 60:
        listing_actions.append(f"评论区间难度偏高（{diff:g}%）：用长尾场景词绕开头部，先准备差异化主图与优惠券")
    if median_reviews is not None and median_reviews >= 300:
        listing_actions.append(f"头部评论中位 {int(median_reviews)} 条：正面硬打大词成本高，先用微改良卖点做对比图")
    if young_share is not None and young_share >= 0.15:
        listing_actions.append(f"头部新链接占比 {young_share:.0%}：仍有新品窗口，但上架节奏要快，避免错过趋势")
    if natural_share is not None and natural_share < 0.35:
        listing_actions.append(f"头部自然流量占比仅 {natural_share:.0%}：广告依赖度高，日预算必须按保本 CPC 倒推")
    if net_margin is not None and net_margin < 10:
        listing_actions.append(f"{scope}贡献率仅 {net_margin:g}%，放量前复核广告效率和成本")
    if not listing_actions:
        listing_actions.append("主图首屏突出 1 个可感知改良点；标题前 80 字符放核心词与场景词，五点只写有证据的卖点")

    first_batch = _num(facts.get("first_batch_qty")) or _num(facts.get("first_batch"))
    kill_rules = [
        "单词累计 ≥20 次点击 0 单：暂停该词，检查相关性、价格与主图",
        "连续 7 天实际 ACoS > 保本 ACoS：先降价 20% 或暂停，修转化后再开",
        "实际 CPC 连续 3 天 > 保本 CPC：降 bid 或换更长的长尾词",
        "广告单贡献 < 0：复核转化与出价，回「精细算价」重算成本与售价",
        "30 天自然单占比无提升且广告持续亏损：重新评估选品结论，不追加首批库存",
    ]
    if first_batch:
        listing_actions.append(f"首批备货参考 {int(first_batch)} 件：先小批量试单，跑出稳定出单词后再补货")

    used_playbooks: List[Dict[str, Any]] = []
    source_playbooks = playbooks if isinstance(playbooks, list) else load_user_ad_playbooks()
    for pb in source_playbooks[:3]:
        if not isinstance(pb, dict):
            continue
        notes = [str(x).strip() for x in (pb.get("notes") or pb.get("key_points") or []) if str(x).strip()][:5]
        if not notes and pb.get("summary"):
            notes = [str(pb["summary"])[:300]]
        if notes:
            used_playbooks.append({"id": pb.get("id"), "title": str(pb.get("title") or "投喂打法")[:60],
                                   "source": str(pb.get("source") or "用户投喂")[:60], "notes": notes})

    inputs_used = []
    if sale_local is not None:
        inputs_used.append(f"站点售价 {sym}{_fmt(sale_local)} {currency}")
    if breakeven_cpc is not None:
        inputs_used.append(f"保本 CPC {sym}{_fmt(breakeven_cpc)}")
    if target_cpc is not None:
        inputs_used.append(f"目标 CPC {sym}{_fmt(target_cpc)}")
    if breakeven_acos is not None:
        inputs_used.append(f"保本 ACoS {_fmt(breakeven_acos)}%")
    if net_margin is not None:
        inputs_used.append(f"{scope}贡献率 {_fmt(net_margin)}%")
    if median_reviews is not None:
        inputs_used.append(f"头部评论中位 {int(median_reviews)}")
    if young_share is not None:
        inputs_used.append(f"新链接占比 {young_share:.0%}")

    assumptions = [
        "CTR / 点击次数 / 加价幅度等为通用运营经验起点，不是平台规则；按自己的类目转化率与竞争度调整",
        "策略骨架只服务「选品阶段判断推新性价比」，不替代上线后的广告后台投放与日常优化",
    ]
    if verdict.get("verdict"):
        assumptions.append(f"本次选品结论：{verdict.get('verdict')}（{verdict.get('reason') or ''}）".strip())

    return {
        "ok": True,
        "title": "推新与广告策略骨架",
        "verdict": verdict.get("verdict"),
        "guardrails": guardrails,
        "stages": stages,
        "listing_actions": listing_actions,
        "kill_rules": kill_rules,
        "playbooks_used": used_playbooks,
        "inputs_used": inputs_used,
        "warnings": warnings,
        "assumptions": assumptions,
        "source_note": ("内置推新骨架" + (f" + {len(used_playbooks)} 条投喂打法参考" if used_playbooks else "（尚未投喂推新打法）")),
    }


def to_markdown(strategy: Optional[Dict[str, Any]]) -> List[str]:
    if not strategy or not strategy.get("ok"):
        return []
    g = strategy.get("guardrails") or {}
    sym = g.get("symbol") or "$"
    cur = g.get("currency") or "USD"
    L = ["## 推新与广告策略骨架", "",
         f"> {strategy.get('source_note')} ｜ 按本次成本与竞争数据生成，只作选品阶段的推新性价比判断，不是上线后广告投放后台。", ""]
    if strategy.get("warnings"):
        L += [f"- ⚠️ {w}" for w in strategy["warnings"]] + [""]
    L += ["**硬护栏（来自本次测算）：**", "",
          f"- 保本 CPC：{sym}{_fmt(g.get('breakeven_cpc_local'))} ｜ 目标 CPC：{sym}{_fmt(g.get('target_cpc_local'))} ｜ "
          f"起始出价上限：{sym}{_fmt(g.get('bid_ceiling_local'))}",
          f"- 保本 ACoS：{_fmt(g.get('breakeven_acos_pct'))}% ｜ 目标 ACoS（保本 × 60%）：{_fmt(g.get('acos_target_pct'))}% ｜ "
          f"广告前毛利率 {_fmt(g.get('pre_ad_margin_pct'))}% ｜ {g.get('contribution_scope', '广告后')}贡献率 {_fmt(g.get('net_margin_after_ad_pct'))}%", ""]
    L += ["| 阶段 | 周期 | 目标 | 预算 / 加价规则 | 出价与 ACoS 规则 | 关键词结构 | 检查点 |",
          "|---|---|---|---|---|---|---|"]
    for st in strategy.get("stages") or []:
        L.append(f"| **{st.get('phase')}** | {st.get('days')} | {st.get('goal')} | {st.get('budget_rule')} | "
                 f"{st.get('bid_rule')} | {st.get('keyword_rule')} | {'；'.join(st.get('checkpoints') or [])} |")
    L.append("")
    if strategy.get("listing_actions"):
        L += ["**上架前与 Listing 动作：**"] + [f"- {x}" for x in strategy["listing_actions"]] + [""]
    if strategy.get("kill_rules"):
        L += ["**停投 / 止损线：**"] + [f"- {x}" for x in strategy["kill_rules"]] + [""]
    if strategy.get("playbooks_used"):
        L += ["**已投喂推新打法参考（来自进化中心）：**"]
        for pb in strategy["playbooks_used"]:
            L.append(f"- **{pb.get('title')}**（{pb.get('source') or '用户投喂'}）：" + "；".join(pb.get("notes") or []))
        L.append("")
    if strategy.get("inputs_used"):
        L += ["**本骨架使用的输入：** " + " ｜ ".join(strategy["inputs_used"]), ""]
    if strategy.get("assumptions"):
        L += ["**口径说明：**"] + [f"- {a}" for a in strategy["assumptions"]] + [""]
    return L
