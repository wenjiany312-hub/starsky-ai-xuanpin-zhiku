# -*- coding: utf-8 -*-
"""选品落地工具箱 API：精细算价/保本 CPC、合规/上架审核/报关双清单（纯本地规则，不扣试用次数）。"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body

from app.core import compliance_checklist, cost_engine

router = APIRouter(prefix="/tools", tags=["落地工具箱"])


@router.get("/fee-tables", summary="列出 6 国精细算价费率表与币种/税率口径")
async def list_fee_tables():
    rows = []
    for site in cost_engine.SUPPORTED_SITES:
        t = cost_engine.load_fee_table(site)
        rows.append({k: t[k] for k in (
            "site", "label", "currency", "symbol", "fx_to_usd", "cny_per_usd", "vat_included",
            "vat_rate", "referral_rate", "referral_min_local", "fba_estimate_local", "return_rate",
            "tacos_default", "cvr_default", "fba_note", "notes", "confidence", "updated_at")})
    return {"sites": rows, "assumptions": [t.get("notes") for t in rows][:1]}


@router.post("/profit-calc", summary="6 国本币精细利润、VAT/GST、保本 ACoS/CPC 与压力测试")
async def profit_calc(payload: Dict[str, Any] = Body(default_factory=dict)):
    return cost_engine.calculate(payload)


@router.post("/compliance-checklist", summary="上架前审核资质 + 中国出口报关 + 目的国清关双清单初筛")
async def compliance_check(payload: Dict[str, Any] = Body(default_factory=dict)):
    market = payload.get("market") or payload.get("site") or "US"
    text = str(payload.get("text") or payload.get("keyword") or "")
    keyword = str(payload.get("keyword") or "")
    attrs = payload.get("attributes") if isinstance(payload.get("attributes"), dict) else None
    result = compliance_checklist.evaluate(market, text, attributes=attrs, keyword=keyword)
    return result
