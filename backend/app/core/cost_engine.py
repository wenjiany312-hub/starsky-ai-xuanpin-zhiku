# -*- coding: utf-8 -*-
"""6 国精细成本、VAT/GST 扣除与保本 CPC / ACoS 压测引擎（纯本地计算，不联网）。

口径透明：
- 售价按站点本币输入；UK/DE/JP/CA/AU 默认按含税售价拆出 VAT/GST/消费税，净收入再算佣金与广告。
- 费率表在 config/fee_tables/<SITE>.yaml，是"可编辑的运营估算口径"；拿到卖家后台实测值时可覆盖。
- 任何估算项（FBA/头程/VAT 税率）都在 line_items.basis 与 assumptions 里标明，不冒充实测。
"""
from __future__ import annotations

from math import floor
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from app.core.config import settings

SUPPORTED_SITES = ("US", "UK", "DE", "JP", "CA", "AU")
_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}


def normalize_site(site: Any) -> str:
    s = str(site or "US").strip().upper()
    if s == "GB":
        s = "UK"
    if s in ("GERMANY", "DEU", "EU"):
        s = "DE"
    return s if s in SUPPORTED_SITES else "US"


def fee_table_dir() -> Path:
    return settings.BASE_DIR / "config" / "fee_tables"


def load_fee_table(site: Any) -> Dict[str, Any]:
    code = normalize_site(site)
    path = fee_table_dir() / f"{code}.yaml"
    mtime = path.stat().st_mtime if path.is_file() else 0.0
    hit = _CACHE.get(code)
    if hit and hit[0] == mtime:
        return dict(hit[1])
    if path.is_file():
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    else:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    table = {
        "site": code, "label": doc.get("label") or code, "currency": doc.get("currency") or "USD",
        "symbol": doc.get("symbol") or "$", "fx_to_usd": float(doc.get("fx_to_usd") or 1.0),
        "cny_per_usd": float(doc.get("cny_per_usd") or 7.15),
        "vat_included": bool(doc.get("vat_included", False)),
        "vat_rate": float(doc.get("vat_rate") or 0.0),
        "referral_rate": float(doc.get("referral_rate") or 0.15),
        "referral_min_local": float(doc.get("referral_min_local") or 0.0),
        "fba_estimate_local": float(doc.get("fba_estimate_local") or 0.0),
        "return_rate": float(doc.get("return_rate") or 0.05),
        "storage_local_default": float(doc.get("storage_local_default") or 0.0),
        "tacos_default": float(doc.get("tacos_default") or 0.10),
        "cvr_default": float(doc.get("cvr_default") or 0.10),
        "sea_freight_cny_per_kg": float(doc.get("sea_freight_cny_per_kg") or 15.0),
        "air_freight_cny_per_kg": float(doc.get("air_freight_cny_per_kg") or 45.0),
        "fba_note": doc.get("fba_note") or "",
        "notes": doc.get("notes") or "",
        "confidence": doc.get("confidence") or "reference_estimate",
        "updated_at": doc.get("updated_at") or "",
    }
    _CACHE[code] = (mtime, table)
    return dict(table)


def _f(value: Any, default: Optional[float] = None) -> Optional[float]:
    if value is None or value == "" or isinstance(value, bool):
        return default
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if v == v else default


def _pct(value: Any, default: float) -> float:
    """接受 15 与 0.15 两种写法，统一返回 0..1 比例。"""
    v = _f(value, None)
    if v is None or v < 0:
        return default
    return v / 100.0 if v > 1.0 else v


def _money_round(v: Optional[float], nd: int = 2) -> Optional[float]:
    return None if v is None else round(float(v), nd)


def _calc_core(p: Dict[str, Any], table: Dict[str, Any]) -> Dict[str, Any]:
    """单次确定性测算。p 里已解析成比值/本币金额。"""
    fx_to_usd = float(p["fx_to_usd"])
    cny_per_usd = float(p["cny_per_usd"])
    sale = float(p["sale_local"])
    vat_rate = float(p["vat_rate"])
    if p["vat_included"] and vat_rate > 0:
        net_sale = sale / (1.0 + vat_rate)
    else:
        net_sale = sale
    vat_amount = sale - net_sale
    purchase_local = float(p["purchase_cny"]) / (fx_to_usd * cny_per_usd) if fx_to_usd * cny_per_usd > 0 else 0.0
    freight_local = float(p["freight_local"])
    duty_local = (purchase_local + freight_local) * float(p.get("duty_rate") or 0.0)
    landed_local = purchase_local + freight_local + duty_local
    referral = max(net_sale * float(p["referral_pct"]), float(table.get("referral_min_local") or 0.0))
    fba = float(p["fba_local"])
    storage = float(p["storage_local"])
    return_loss = net_sale * float(p["return_rate"])
    other = float(p.get("other_local") or 0.0)
    pre_ad = net_sale - referral - fba - landed_local - storage - return_loss - other

    ad_mode = str(p.get("ad_mode") or "tacos").lower()
    cvr = float(p["cvr"])
    cpc = _f(p.get("cpc_local"))
    if ad_mode == "cpc" and cpc is not None and cvr > 0:
        ad_cost = cpc / cvr
        ad_basis = f"CPC {cpc:g} ÷ 转化率 {cvr:.1%}（每单广告费）"
    else:
        ad_cost = net_sale * float(p["tacos"])
        ad_basis = f"TACoS {float(p['tacos']):.1%} × 净收入"
    profit_after_ad = pre_ad - ad_cost
    net_margin_pre_ad = pre_ad / net_sale if net_sale > 0 else 0.0
    net_margin_after_ad = profit_after_ad / net_sale if net_sale > 0 else 0.0
    roi = profit_after_ad / landed_local if landed_local > 0 else None
    target_margin = float(p["target_margin_pct"]) / 100.0
    # 关税随采购价变化。按整分向下取整，保证展示上限本身可报。
    # 微小容差只用于消除浮点整分边界的运算误差。
    duty_rate = float(p.get("duty_rate") or 0)
    available = net_sale - referral - fba - storage - return_loss - other
    cost_ceiling_local = (available - net_sale * target_margin) / (1 + duty_rate) - freight_local
    cost_ceiling_cny = floor(cost_ceiling_local * fx_to_usd * cny_per_usd * 100 + 1e-8) / 100
    eb_acos = (pre_ad / net_sale) if net_sale > 0 else None
    eb_cpc = max(0.0, pre_ad) * cvr if cvr > 0 else None
    target_cpc = max(0.0, pre_ad - net_sale * target_margin) * cvr if cvr > 0 else None
    if pre_ad <= 0:
        eb_cpc = 0.0
        target_cpc = 0.0
    return {
        "sale_local": sale, "net_sale_local": net_sale, "vat_amount_local": vat_amount,
        "purchase_local": purchase_local, "freight_local": freight_local, "duty_local": duty_local,
        "landed_local": landed_local, "referral_local": referral, "fba_local": fba,
        "storage_local": storage, "return_loss_local": return_loss, "other_local": other,
        "pre_ad_profit_local": pre_ad, "ad_cost_local": ad_cost, "ad_basis": ad_basis,
        "net_profit_local": profit_after_ad,
        "net_margin_pre_ad": net_margin_pre_ad, "net_margin_after_ad": net_margin_after_ad,
        "roi": roi, "breakeven_acos": eb_acos, "breakeven_cpc_local": eb_cpc,
        "target_cpc_local": target_cpc,
        "cost_ceiling_local": cost_ceiling_local, "cost_ceiling_cny": cost_ceiling_cny,
        # USD 口径（兼容旧规则与汇总字段）
        "usd": {
            "sale": sale * fx_to_usd, "net_sale": net_sale * fx_to_usd,
            "vat": vat_amount * fx_to_usd, "purchase": purchase_local * fx_to_usd,
            "freight": freight_local * fx_to_usd, "landed": landed_local * fx_to_usd,
            "referral": referral * fx_to_usd, "fba": fba * fx_to_usd,
            "return_loss": return_loss * fx_to_usd,
            "pre_ad_profit": pre_ad * fx_to_usd, "ad_cost": ad_cost * fx_to_usd,
            "net_profit": profit_after_ad * fx_to_usd,
            "breakeven_cpc": (eb_cpc or 0.0) * fx_to_usd,
            "target_cpc": (target_cpc or 0.0) * fx_to_usd,
            "cost_ceiling": (cost_ceiling_local or 0.0) * fx_to_usd,
        },
    }


def calculate(payload: Dict[str, Any]) -> Dict[str, Any]:
    """对外入口：入参全部为 JSON 友好字段，返回可直接给 API / 报告使用的结构。"""
    raw = dict(payload or {})
    table = load_fee_table(raw.get("site"))
    site = table["site"]
    fx_to_usd = _f(raw.get("fx_to_usd"), table["fx_to_usd"]) or table["fx_to_usd"]
    cny_per_usd = _f(raw.get("cny_per_usd"), table["cny_per_usd"]) or table["cny_per_usd"]

    sale_local = _f(raw.get("sale_price_local") if raw.get("sale_price_local") is not None
                    else raw.get("sale_price"))
    if sale_local is None:
        sale_usd = _f(raw.get("sale_price_usd"))
        if sale_usd is not None:
            sale_local = sale_usd / fx_to_usd if fx_to_usd > 0 else None
    purchase_cny = _f(raw.get("purchase_cost_cny"), 0.0)
    if purchase_cny is None or purchase_cny <= 0:
        return {"ok": False, "site": site, "error": "缺有效采购价，无法计算单件贡献"}

    vat_included = raw.get("vat_included")
    if vat_included is None:
        vat_included = table["vat_included"]
    vat_rate = _pct(raw.get("vat_rate"), table["vat_rate"]) if raw.get("vat_rate") is not None else table["vat_rate"]
    if vat_rate == 0:
        vat_included = False

    assumptions: List[str] = []
    estimated: List[str] = []
    if table.get("notes"):
        assumptions.append(table["notes"])

    # 头程：优先采用显式值；否则按重量估算，缺重量则记为 0 并明确提示
    freight_local = _f(raw.get("freight_local"))
    if freight_local is None and raw.get("freight_usd") is not None:
        fu = _f(raw.get("freight_usd"))
        freight_local = fu / fx_to_usd if fu is not None and fx_to_usd > 0 else None
    if freight_local is None and raw.get("freight_cny") is not None:
        fc = _f(raw.get("freight_cny"))
        freight_local = fc / (fx_to_usd * cny_per_usd) if fc is not None and fx_to_usd * cny_per_usd > 0 else None
    if freight_local is None:
        weight = _f(raw.get("weight_kg"), 0.0) or 0.0
        mode = str(raw.get("freight_mode") or "sea").lower()
        rate_cny = table["air_freight_cny_per_kg"] if mode == "air" else table["sea_freight_cny_per_kg"]
        freight_cny = weight * rate_cny
        freight_local = freight_cny / (fx_to_usd * cny_per_usd) if fx_to_usd * cny_per_usd > 0 else 0.0
        estimated.append("头程运费")
        if weight > 0:
            assumptions.append(f"头程按{'空运' if mode == 'air' else '海运'}估算：{weight:g} kg × ¥{rate_cny:g}/kg")
        else:
            assumptions.append("未提供重量/头程金额，头程按 0 计；请补充真实重量或货代报价后复核")

    fba_local = _f(raw.get("fba_fee_local"))
    if fba_local is None and raw.get("fba_fee_usd") is not None:
        fu = _f(raw.get("fba_fee_usd"))
        fba_local = fu / fx_to_usd if fu is not None and fx_to_usd > 0 else None
    if fba_local is None:
        fba_local = table["fba_estimate_local"]
        estimated.append("FBA 配送费")
        assumptions.append(f"FBA 配送费按站点标准小件估算 {table['symbol']}{fba_local:g}（{table.get('fba_note') or '以后台为准'}）")
    elif raw.get("fba_fee_local") is not None or raw.get("fba_fee_usd") is not None:
        assumptions.append(f"FBA 配送费使用输入的实测/指定值 {table['symbol']}{fba_local:g}")

    return_rate = _pct(raw.get("return_rate"), table["return_rate"]) if raw.get("return_rate") is not None else table["return_rate"]
    storage_local = _f(raw.get("storage_local"), table["storage_local_default"]) or 0.0
    referral_pct = _pct(raw.get("referral_pct"), table["referral_rate"]) if raw.get("referral_pct") is not None else table["referral_rate"]
    tacos = _pct(raw.get("tacos_pct") if raw.get("tacos_pct") is not None else raw.get("tacos"),
                 table["tacos_default"]) if (raw.get("tacos_pct") is not None or raw.get("tacos") is not None) else table["tacos_default"]
    cvr = _pct(raw.get("cvr_pct") if raw.get("cvr_pct") is not None else raw.get("cvr"),
               table["cvr_default"]) if (raw.get("cvr_pct") is not None or raw.get("cvr") is not None) else table["cvr_default"]
    cpc_local = _f(raw.get("cpc_local") if raw.get("cpc_local") is not None else raw.get("cpc"),
                   None)
    ad_mode = str(raw.get("ad_mode") or ("cpc" if cpc_local is not None else "tacos")).lower()
    duty_rate = _pct(raw.get("duty_rate"), 0.0) if raw.get("duty_rate") is not None else 0.0
    other_local = _f(raw.get("other_local"), 0.0) or 0.0
    target_margin_pct = _f(raw.get("target_margin_pct"), 35.0)
    if not 0 <= target_margin_pct <= 100:
        return {"ok": False, "site": site, "error": "目标毛利率须在 0 到 100 之间"}

    if min(freight_local, fba_local, storage_local, other_local) < 0 or fx_to_usd <= 0 or cny_per_usd <= 0:
        return {"ok": False, "site": site, "error": "费用不能为负，汇率必须为正"}
    if ad_mode not in ("cpc", "tacos") or (ad_mode == "cpc" and (cpc_local is None or cpc_local < 0 or cvr <= 0)):
        return {"ok": False, "site": site, "error": "请核实广告模式、CPC 和正数 CVR"}
    scope = "广告单" if ad_mode == "cpc" else "混合"
    base_params = {
        "fx_to_usd": fx_to_usd, "cny_per_usd": cny_per_usd, "sale_local": sale_local or 0.0,
        "vat_rate": vat_rate, "vat_included": vat_included, "purchase_cny": purchase_cny,
        "freight_local": freight_local or 0.0, "fba_local": fba_local, "storage_local": storage_local,
        "referral_pct": referral_pct, "return_rate": return_rate, "tacos": tacos, "cvr": cvr,
        "cpc_local": cpc_local, "ad_mode": ad_mode, "duty_rate": duty_rate,
        "other_local": other_local, "target_margin_pct": target_margin_pct,
    }
    if sale_local is None or sale_local <= 0:
        return {
            "ok": False, "site": site, "currency": table["currency"], "symbol": table["symbol"],
            "error": "缺少有效的站点本币售价（sale_price_local）", "assumptions": assumptions,
            "fee_table": table,
        }

    calc = _calc_core(base_params, table)
    usd = calc["usd"]

    # 折算系数：用于把本币金额回显为 USD / CNY
    def local_to_usd(v: Optional[float]) -> Optional[float]:
        return None if v is None else round(v * fx_to_usd, 2)

    def local_to_cny(v: Optional[float]) -> Optional[float]:
        return None if v is None else round(v * fx_to_usd * cny_per_usd, 2)

    line_items = [
        {"key": "sale", "label": "站点含税售价", "amount_local": _money_round(calc["sale_local"]),
         "amount_usd": local_to_usd(calc["sale_local"]), "basis": f"站点本币 {table['currency']}", "estimated": False},
    ]
    if vat_rate > 0 and vat_included:
        line_items.append({"key": "vat", "label": f"减：VAT/GST/消费税（{vat_rate:.0%}）",
                           "amount_local": _money_round(-calc["vat_amount_local"]),
                           "amount_usd": local_to_usd(-calc["vat_amount_local"]),
                           "basis": "含税售价 ÷ (1+税率) 拆出净收入", "estimated": False})
    line_items += [
        {"key": "net_sale", "label": "税后净收入", "amount_local": _money_round(calc["net_sale_local"]),
         "amount_usd": local_to_usd(calc["net_sale_local"]), "basis": "售价扣除 VAT/GST 后", "estimated": False},
        {"key": "referral", "label": "减：平台佣金", "amount_local": _money_round(-calc["referral_local"]),
         "amount_usd": local_to_usd(-calc["referral_local"]),
         "basis": f"{referral_pct:.1%} × 税后净收入（下限 {table['symbol']}{table['referral_min_local']:g}）",
         "estimated": False},
        {"key": "fba", "label": "减：FBA 配送费", "amount_local": _money_round(-calc["fba_local"]),
         "amount_usd": local_to_usd(-calc["fba_local"]),
         "basis": "估算（可在费率表或输入覆盖）" if "FBA 配送费" in estimated else "指定/实测输入",
         "estimated": "FBA 配送费" in estimated},
        {"key": "purchase", "label": "减：1688 采购成本", "amount_local": _money_round(-calc["purchase_local"]),
         "amount_usd": local_to_usd(-calc["purchase_local"]),
         "basis": f"¥{purchase_cny:g} 按 1 USD={cny_per_usd:g} CNY、1 {table['currency']}={fx_to_usd:g} USD 折算",
         "estimated": False},
        {"key": "freight", "label": "减：头程运费", "amount_local": _money_round(-calc["freight_local"]),
         "amount_usd": local_to_usd(-calc["freight_local"]),
         "basis": "估算（可在费率表或输入覆盖）" if "头程运费" in estimated else "输入/物流估算输入",
         "estimated": "头程运费" in estimated},
    ]
    if calc["duty_local"] > 0:
        line_items.append({"key": "duty", "label": "减：进口关税", "amount_local": _money_round(-calc["duty_local"]),
                           "amount_usd": local_to_usd(-calc["duty_local"]), "basis": f"关税率 {duty_rate:.1%}",
                           "estimated": False})
    line_items += [
        {"key": "return_loss", "label": "减：退货损耗", "amount_local": _money_round(-calc["return_loss_local"]),
         "amount_usd": local_to_usd(-calc["return_loss_local"]), "basis": f"退货率 {return_rate:.1%}", "estimated": False},
        {"key": "storage", "label": "减：仓储/其他", "amount_local": _money_round(-(calc["storage_local"] + calc["other_local"])),
         "amount_usd": local_to_usd(-(calc["storage_local"] + calc["other_local"])), "basis": "输入值", "estimated": False},
        {"key": "pre_ad_profit", "label": "广告前单件贡献毛利", "amount_local": _money_round(calc["pre_ad_profit_local"]),
         "amount_usd": local_to_usd(calc["pre_ad_profit_local"]), "basis": "税后净收入 − 佣金 − FBA − 到岸成本 − 退货/仓储",
         "estimated": bool(estimated)},
        {"key": "ad_cost", "label": "减：广告费", "amount_local": _money_round(-calc["ad_cost_local"]),
         "amount_usd": local_to_usd(-calc["ad_cost_local"]), "basis": calc["ad_basis"], "estimated": ad_mode == "tacos"},
        {"key": "net_profit", "label": f"{scope}单件贡献", "amount_local": _money_round(calc["net_profit_local"]),
         "amount_usd": local_to_usd(calc["net_profit_local"]), "basis": "广告前贡献毛利 − 广告费",
         "estimated": bool(estimated)},
    ]

    # 压测场景：基准 + 售价 -10% / 采购 +15% / 头程 +30% / CPC +50%（或 TACoS 15%）/ 退货 8%
    scenarios: List[Dict[str, Any]] = []
    stress_defs = [
        ("base", "基准情景", {}),
        ("price_down", "售价下调 10%", {"sale_local": calc["sale_local"] * 0.9}),
        ("cost_up", "采购价上涨 15%", {"purchase_cny": purchase_cny * 1.15}),
        ("freight_up", "头程上涨 30%", {"freight_local": (freight_local or 0.0) * 1.3}),
    ]
    if ad_mode == "cpc":
        stress_defs.append(("cpc_up", "CPC 上涨 50%", {"ad_mode": "cpc", "cpc_local": cpc_local * 1.5}))
    else:
        stress_defs.append(("tacos_15", "广告 TACoS 升至 15%", {"ad_mode": "tacos", "tacos": 0.15}))
    stress_defs.append(("return_8", "退货率升至 8%", {"return_rate": 0.08}))
    base_profit = calc["net_profit_local"]
    for key, label, patch in stress_defs:
        p2 = {**base_params, **patch}
        r2 = _calc_core(p2, table)
        scenarios.append({
            "key": key, "label": label,
            "net_profit_local": _money_round(r2["net_profit_local"]),
            "net_profit_usd": _money_round(r2["usd"]["net_profit"]),
            "net_margin_after_ad_pct": round(r2["net_margin_after_ad"] * 100, 1),
            "pre_ad_margin_pct": round(r2["net_margin_pre_ad"] * 100, 1),
            "profit_delta_local": _money_round(r2["net_profit_local"] - base_profit),
            "pass_target_margin": r2["net_margin_pre_ad"] * 100 + 1e-10 >= target_margin_pct,
            "still_profitable": r2["net_profit_local"] > 0,
        })

    assumptions.append(f"广告费按 {calc['ad_basis']} 估算；可在算价器里切换 TACoS / CPC 模式")
    assumptions.append(f"平台佣金按 {referral_pct:.1%}、退货率按 {return_rate:.1%} 估算；实际按类目与运营水平调整")
    assumptions.append(f"汇率按 1 {table['currency']}={fx_to_usd:g} USD、1 USD={cny_per_usd:g} CNY 参考折算")
    if "FBA 配送费" in estimated:
        assumptions.append(f"FBA 费用为估算值（{table['confidence']}）；卖家后台实算后请填入实测值覆盖")

    warning = None
    if calc["net_profit_local"] <= 0:
        warning = ("广告单贡献非正，请复核 CPC 与转化率，不能据此推断全店亏损"
                   if ad_mode == "cpc" else "混合贡献非正，请复核 TACoS 与成本")
    elif calc["net_margin_pre_ad"] * 100 + 1e-10 < target_margin_pct:
        warning = f"广告前毛利率未达到 {target_margin_pct:g}% 目标（按未舍入值判断）"
    assumptions.append("采购上限按广告前目标反推，关税随采购与头程联动，向下取整到分。负上限表示零采购也无法达标。达标按未舍入毛利率判断")
    if ad_mode == "cpc":
        assumptions.append("按每笔广告订单一件计算，不叠扣 TACoS，不能代表混合贡献")
    else:
        assumptions.append(f"按 TACoS {tacos:.1%} 估算自然与广告订单的混合贡献")

    is_est_fba = "FBA 配送费" in estimated
    is_est_ship = "头程运费" in estimated
    is_est_log = is_est_fba or is_est_ship

    return {
        "ok": True,
        "site": site, "label": table["label"], "currency": table["currency"], "symbol": table["symbol"],
        "fx_to_usd": fx_to_usd, "cny_per_usd": cny_per_usd,
        "is_estimated_fba": is_est_fba,
        "is_estimated_shipping": is_est_ship,
        "is_estimated_logistics": is_est_log,
        "inputs": {
            "sale_price_local": _money_round(calc["sale_local"]),
            "storage_local": storage_local, "other_local": other_local, "duty_rate": duty_rate,
            "purchase_cost_cny": _money_round(purchase_cny),
            "freight_local": _money_round(calc["freight_local"]),
            "fba_fee_local": _money_round(calc["fba_local"]),
            "vat_rate": vat_rate, "vat_included": vat_included,
            "referral_pct": referral_pct, "return_rate": return_rate, "tacos_pct": tacos,
            "cvr_pct": cvr, "cpc_local": cpc_local, "ad_mode": ad_mode,
            "target_margin_pct": target_margin_pct,
        },
        "summary": {
            "net_sale_local": _money_round(calc["net_sale_local"]),
            "pre_ad_profit_local": _money_round(calc["pre_ad_profit_local"]),
            "net_profit_local": _money_round(calc["net_profit_local"]),
            "net_profit_usd": _money_round(usd["net_profit"]),
            "pre_ad_margin_pct": round(calc["net_margin_pre_ad"] * 100, 1),
            "pre_ad_margin_unrounded_pct": calc["net_margin_pre_ad"] * 100,
            "net_margin_after_ad_pct": round(calc["net_margin_after_ad"] * 100, 1),
            "roi_pct": round(calc["roi"] * 100, 1) if calc["roi"] is not None else None,
            "breakeven_acos_pct": round(calc["breakeven_acos"] * 100, 1) if calc["breakeven_acos"] is not None else None,
            "breakeven_cpc_local": _money_round(calc["breakeven_cpc_local"]),
            "breakeven_cpc_usd": _money_round(usd["breakeven_cpc"]),
            "target_cpc_local": _money_round(calc["target_cpc_local"]),
            "cost_ceiling_cny": _money_round(calc["cost_ceiling_cny"]),
            "is_estimated_fba": is_est_fba,
            "is_estimated_shipping": is_est_ship,
            "is_estimated_logistics": is_est_log,
            "warning": warning, "contribution_scope": scope,
        },
        "line_items": line_items,
        "stress_tests": scenarios,
        "assumptions": assumptions,
        "estimated_items": estimated,
        "confidence": "含估算项，需用卖家后台/货代实测值复核" if estimated else "输入值较完整，按当前口径测算",
        "fee_table": {
            "site": site, "updated_at": table["updated_at"], "confidence": table["confidence"],
            "notes": table["notes"],
        },
    }


def calc_from_selection(site: str, sale_usd: Optional[float], purchase_cny: Optional[float], *,
                        freight_usd: Optional[float] = None, fba_fee_usd: Optional[float] = None,
                        referral_pct: Optional[float] = None, cny_usd_rate: Optional[float] = None,
                        target_margin_pct: float = 35.0, **extra: Any) -> Dict[str, Any]:
    """给 selection_engine 用的便捷封装：旧事实层用 USD 售价/头程/FBA，这里安全换成站点本币。"""
    table = load_fee_table(site)
    fx = table["fx_to_usd"] or 1.0
    payload: Dict[str, Any] = {
        "site": table["site"],
        "sale_price_usd": sale_usd,
        "purchase_cost_cny": purchase_cny,
        "freight_usd": freight_usd,
        "fba_fee_usd": fba_fee_usd,
        "cny_per_usd": _f(cny_usd_rate, table["cny_per_usd"]) or table["cny_per_usd"],
        "fx_to_usd": fx,
        "target_margin_pct": target_margin_pct,
    }
    if referral_pct is not None:
        payload["referral_pct"] = referral_pct
    payload.update({k: v for k, v in extra.items() if v is not None})
    result = calculate(payload)
    if result.get("ok"):
        # 保存完整的有效输入，换方法时不再按旧毛利公式推算。
        result["replay_inputs"] = {**payload, **result["inputs"],
                                   "sale_price_local": payload.get("sale_price_local"),
                                   "freight_local": payload.get("freight_local"),
                                   "fba_fee_local": payload.get("fba_fee_local"),
                                   "purchase_cost_cny": purchase_cny}
    return result


def solve_packaging_p75_envelope(payload: Dict[str, Any]) -> Dict[str, Any]:
    """P0-3-7 增量封装：复用站点费率表参数，调用包装厚度反向寻优与 P75 红灯校验。"""
    from app.core import sampling_prd as sp_mod

    raw = dict(payload or {})
    table = load_fee_table(raw.get("site"))
    merged = {
        "cny_per_usd": _f(raw.get("cny_per_usd"), table["cny_per_usd"]) or table["cny_per_usd"],
        "referral_rate": _pct(raw.get("referral_rate"), table["referral_rate"]) if raw.get("referral_rate") is not None else table["referral_rate"],
        "return_rate": _pct(raw.get("return_rate"), table["return_rate"]) if raw.get("return_rate") is not None else table["return_rate"],
        **raw,
    }
    return sp_mod.evaluate_cost_p75_envelope(merged)


def estimate_us_fba_from_package(
    length_cm: Optional[float],
    width_cm: Optional[float],
    height_cm: Optional[float],
    weight_kg: Optional[float],
) -> Dict[str, Any]:
    """按实测外包装三边 (cm) 与毛重 (kg) 估算美国站 FBA 尺寸段与参考配送费（2026 参考档位）。"""
    dims_cm = [v for v in (_f(length_cm), _f(width_cm), _f(height_cm)) if v is not None and v > 0]
    wt_kg = _f(weight_kg)
    if len(dims_cm) != 3 or wt_kg is None or wt_kg <= 0:
        return {"ok": False, "error": "缺少完整实测外包装三边 (cm) 或毛重 (kg)"}

    s_cm = sorted(dims_cm, reverse=True)
    L_in, W_in, H_in = (x / 2.54 for x in s_cm)
    wt_lb = wt_kg * 2.20462
    dim_wt_lb = (L_in * W_in * H_in) / 139.0
    girth = L_in + 2.0 * (W_in + H_in)

    # 判断标准小件 / 大号标准件 / 大件（参考 US 2026 FBA 尺寸段）
    if L_in <= 15.0 and W_in <= 12.0 and H_in <= 0.75 and wt_lb <= 1.0:
        tier = "小号标准件 (Small Standard)"
        bill_lb = wt_lb
        oz = bill_lb * 16.0
        fee = 3.22 if oz <= 4 else 3.40 if oz <= 8 else 3.58 if oz <= 12 else 3.77
    elif L_in <= 18.0 and W_in <= 14.0 and H_in <= 8.0 and max(wt_lb, dim_wt_lb) <= 20.0:
        tier = "大号标准件 (Large Standard)"
        bill_lb = max(wt_lb, dim_wt_lb)
        if bill_lb <= 0.25:
            fee = 3.68
        elif bill_lb <= 0.5:
            fee = 3.90
        elif bill_lb <= 0.75:
            fee = 4.15
        elif bill_lb <= 1.0:
            fee = 4.55
        elif bill_lb <= 1.5:
            fee = 5.33
        elif bill_lb <= 2.0:
            fee = 5.77
        elif bill_lb <= 3.0:
            fee = 6.32
        else:
            fee = 6.32 + max(0, int((bill_lb - 3.0) * 4 + 0.9999)) * 0.16
    elif L_in <= 59.0 and W_in <= 33.0 and H_in <= 33.0 and girth <= 130.0 and max(wt_lb, dim_wt_lb) <= 50.0:
        tier = "大号大件 (Large Bulky)"
        bill_lb = max(wt_lb, dim_wt_lb)
        fee = 9.61 + max(0.0, bill_lb - 1.0) * 0.38
    else:
        tier = "超大件 (Extra-Large)"
        bill_lb = max(wt_lb, dim_wt_lb)
        fee = 26.33 + max(0.0, bill_lb - 1.0) * 0.38

    cbm = (s_cm[0] * s_cm[1] * s_cm[2]) / 1e6
    sea_freight_usd = round(max(cbm * 180.0, wt_kg * 1.2), 2)
    return {
        "ok": True,
        "size_tier": tier,
        "dims_in": {"length_in": round(L_in, 2), "width_in": round(W_in, 2), "height_in": round(H_in, 2)},
        "actual_weight_lb": round(wt_lb, 2),
        "dim_weight_lb": round(dim_wt_lb, 2),
        "billable_weight_lb": round(bill_lb, 2),
        "fba_fee_usd": round(fee, 2),
        "sea_freight_usd": sea_freight_usd,
        "note": f"按实测包规 {s_cm[0]:g}×{s_cm[1]:g}×{s_cm[2]:g}cm / {wt_kg:g}kg 估算：{tier}，计费重 {bill_lb:.2f}lb",
    }


def calculate_three_scenarios(
    cost_model: Dict[str, Any],
    *,
    p25_local: Optional[float] = None,
    p50_local: Optional[float] = None,
    p75_local: Optional[float] = None,
    after_ad_target_pct: float = 5.0,
    first_batch_qty: int = 300,
    extra_loss_cny: float = 0.0,
) -> Dict[str, Any]:
    """主流程原生输出 P25/P50/P75 三情景广告前/后采购双上限 + XP-22/XP-09 首批测款资金与止损敞口。"""
    if not isinstance(cost_model, dict) or not cost_model.get("ok"):
        return {"ok": False, "error": "缺少有效基础精算模型"}

    inp = cost_model.get("inputs") or {}
    site = cost_model.get("site") or "US"
    table = load_fee_table(site)
    fx_to_usd = float(cost_model.get("fx_to_usd") or table["fx_to_usd"] or 1.0)
    cny_per_usd = float(cost_model.get("cny_per_usd") or table["cny_per_usd"] or 7.15)
    base_sale = float(inp.get("sale_price_local") or 0.0)
    purchase_cny = float(inp.get("purchase_cost_cny") or 0.0)
    if base_sale <= 0 or purchase_cny <= 0:
        return {"ok": False, "error": "缺少有效售价或采购价"}

    has_peer_quantiles = (
        _f(p25_local) is not None and _f(p50_local) is not None and _f(p75_local) is not None
        and float(p25_local) > 0 and float(p50_local) > 0 and float(p75_local) > 0
    )
    if has_peer_quantiles:
        prices = [round(float(p25_local), 2), round(float(p50_local), 2), round(float(p75_local), 2)]
        price_basis = "同形态直竞 P25 / P50 / P75 价带"
    else:
        prices = [round(base_sale * 0.90, 2), round(base_sale, 2), round(base_sale * 1.10, 2)]
        price_basis = "基准售价 -10% / 基准 / +10%（缺竞品分位）"

    duty_rate = float(inp.get("duty_rate") or 0.0)
    before_target = float(inp.get("target_margin_pct") or 35.0)
    after_target = float(_f(after_ad_target_pct, 5.0) or 5.0)
    base_p = {
        "fx_to_usd": fx_to_usd,
        "cny_per_usd": cny_per_usd,
        "vat_rate": float(inp.get("vat_rate") or 0.0),
        "vat_included": bool(inp.get("vat_included", False)),
        "purchase_cny": purchase_cny,
        "freight_local": float(inp.get("freight_local") or 0.0),
        "fba_local": float(inp.get("fba_fee_local") or 0.0),
        "storage_local": float(inp.get("storage_local") or 0.0),
        "other_local": float(inp.get("other_local") or 0.0),
        "referral_pct": float(inp.get("referral_pct") or table["referral_rate"]),
        "return_rate": float(inp.get("return_rate") or table["return_rate"]),
        "duty_rate": duty_rate,
        "target_margin_pct": before_target,
        "ad_mode": str(inp.get("ad_mode") or "tacos").lower(),
        "cpc_local": _f(inp.get("cpc_local")),
        "cvr": float(inp.get("cvr_pct") or table["cvr_default"]),
        "tacos": float(inp.get("tacos_pct") or table["tacos_default"]),
    }

    rows: List[Dict[str, Any]] = []
    for key, label, sale_val in zip(
        ("conservative_p25", "base_p50", "optimistic_p75"),
        ("保守 P25", "基准 P50", "乐观 P75"),
        prices,
    ):
        r = _calc_core({**base_p, "sale_local": sale_val}, table)
        net_sale = r["net_sale_local"]
        pre_p = r["pre_ad_profit_local"]
        post_p = r["net_profit_local"]
        pre_cap = r["cost_ceiling_cny"]
        # 广告后采购上限（同关税联动、向下取整到分）
        post_cap_raw = purchase_cny + (post_p - net_sale * after_target / 100.0) * fx_to_usd * cny_per_usd / (1.0 + duty_rate)
        post_cap = floor(post_cap_raw * 100 + 1e-8) / 100
        pass_pre = pre_p + 1e-9 >= net_sale * before_target / 100.0
        pass_post = post_p + 1e-9 >= net_sale * after_target / 100.0
        rows.append({
            "key": key,
            "label": label,
            "sale_local": sale_val,
            "sale_usd": round(sale_val * fx_to_usd, 2),
            "pre_ad_profit_usd": round(r["usd"]["pre_ad_profit"], 2),
            "after_ad_profit_usd": round(r["usd"]["net_profit"], 2),
            "pre_ad_margin_pct": round(r["net_margin_pre_ad"] * 100, 1),
            "after_ad_margin_pct": round(r["net_margin_after_ad"] * 100, 1),
            "pre_ad_target_pct": before_target,
            "after_ad_target_pct": after_target,
            "pre_ad_ceiling_cny": pre_cap,
            "after_ad_ceiling_cny": post_cap,
            "pass_pre_ad": pass_pre,
            "pass_after_ad": pass_post,
            "dual_pass": pass_pre and pass_post,
        })

    qty = max(1, int(first_batch_qty or 300))
    freight_cny_unit = float(base_p["freight_local"]) * fx_to_usd * cny_per_usd
    landed_unit_cny = (purchase_cny + freight_cny_unit) * (1.0 + duty_rate)
    fulfillment_unit_cny = (float(base_p["fba_local"]) + float(base_p["storage_local"]) + float(base_p["other_local"])) * fx_to_usd * cny_per_usd
    goods_cny = round(purchase_cny * qty, 2)
    freight_total_cny = round(freight_cny_unit * qty, 2)
    working_capital_cny = round(landed_unit_cny * qty, 2)
    working_capital_usd = round(working_capital_cny / cny_per_usd, 2) if cny_per_usd > 0 else None
    zero_recovery_max_loss_cny = round(
        qty * (landed_unit_cny + fulfillment_unit_cny * 0.25) + float(extra_loss_cny or 0.0), 2
    )

    base_row = rows[1]
    cons_row = rows[0]
    all_exceed = all(purchase_cny > row["pre_ad_ceiling_cny"] + 1e-9 for row in rows)
    return {
        "ok": True,
        "site": site,
        "currency": cost_model.get("currency") or "USD",
        "symbol": cost_model.get("symbol") or "$",
        "price_basis": price_basis,
        "purchase_cost_cny": round(purchase_cny, 2),
        "before_target_pct": before_target,
        "after_target_pct": after_target,
        "scenarios": rows,
        "base_pre_ad_ceiling_cny": base_row["pre_ad_ceiling_cny"],
        "base_after_ad_ceiling_cny": base_row["after_ad_ceiling_cny"],
        "conservative_pre_ad_ceiling_cny": cons_row["pre_ad_ceiling_cny"],
        "conservative_after_ad_ceiling_cny": cons_row["after_ad_ceiling_cny"],
        "conservative_dual_pass": cons_row["dual_pass"],
        "all_scenarios_exceed_pre_ad_ceiling": all_exceed,
        "first_batch": {
            "qty": qty,
            "goods_cny": goods_cny,
            "freight_cny": freight_total_cny,
            "working_capital_cny": working_capital_cny,
            "working_capital_usd": working_capital_usd,
            "zero_recovery_max_loss_cny": zero_recovery_max_loss_cny,
            "note": "XP-22 首批货款+头程+关税周转资金；XP-09 零回收最大损失含货值、到岸税费及约 25% 弃置/履约敞口",
        },
    }
