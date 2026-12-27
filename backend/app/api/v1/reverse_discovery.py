# -*- coding: utf-8 -*-
"""P0-1 美国站逆向找品 API（XP-19/20/21/30，不扣 30 次试用选品额度）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.core import license as license_service
from app.service.reverse_discovery_service import reverse_discovery_service

router = APIRouter(prefix="/reverse-discovery", tags=["逆向找品"])


class ReverseDiscoveryRunRequest(BaseModel):
    branch: str = Field("xp19_accessory", description="支线：xp19_accessory / xp20_action_kit / xp21_spec_upgrade / xp30_attribute_tree")
    site: str = Field("US", description="站点（首批聚焦 US）")
    audience: str = Field("", max_length=200, description="目标人群")
    task: str = Field("", max_length=200, description="核心任务")
    scene: str = Field("", max_length=200, description="使用场景")
    capability: str = Field("", max_length=200, description="团队现有能力/供应链优势")
    anchor_asins: List[str] = Field(default_factory=list, description="主品 ASIN 列表（单次限 ≤3）")
    anchor_reviews: List[Dict[str, Any]] = Field(default_factory=list)
    related_exposures: Dict[str, List[Dict[str, Any]]] = Field(default_factory=dict)
    compatibility_specs: List[Dict[str, Any]] = Field(default_factory=list)
    actions: Dict[str, List[str]] = Field(default_factory=dict)
    components: List[Dict[str, Any]] = Field(default_factory=list)
    bundle_target_price_usd: Optional[float] = None
    bundle_packaging_cost_usd: Optional[float] = None
    single_size_tier: Optional[str] = None
    bundle_size_tier: Optional[str] = None
    fba_fee_delta_usd: Optional[float] = None
    broad_term: Optional[str] = None
    broad_volume: Optional[float] = None
    broad_trend_pct: Optional[float] = None
    exact_term: Optional[str] = None
    exact_volume: Optional[float] = None
    exact_trend_pct: Optional[float] = None
    dimension_evidence: List[Dict[str, Any]] = Field(default_factory=list)
    total_category_sales_growth_pct: Optional[float] = None
    assumes_full_incremental: bool = False
    samples: List[Dict[str, Any]] = Field(default_factory=list)
    enable_sales_prune: bool = False
    monthly_sales_prune_max: Optional[float] = None
    sales_verified: Optional[bool] = None
    profit_verified: Optional[bool] = None
    hints_override: Optional[Dict[str, Any]] = None
    use_mcp: bool = True


class ReverseItemPatchRequest(BaseModel):
    compatibility_specs: Optional[List[Dict[str, Any]]] = None
    sales_verified: Optional[bool] = None
    profit_verified: Optional[bool] = None
    components: Optional[List[Dict[str, Any]]] = None
    dimension_evidence: Optional[List[Dict[str, Any]]] = None
    samples: Optional[List[Dict[str, Any]]] = None
    enable_sales_prune: Optional[bool] = None
    monthly_sales_prune_max: Optional[float] = None
    hints_override: Optional[Dict[str, Any]] = None


@router.post("/run", summary="执行美国站逆向找品发掘（不扣 30 次试用选品额度）")
async def run_reverse_discovery(req: ReverseDiscoveryRunRequest):
    license_service.require_active("执行逆向找品发掘")
    return await reverse_discovery_service.run(req.model_dump())


@router.get("/sessions", summary="逆向找品历史会话列表（只读免授权拦截）")
async def list_reverse_sessions(limit: int = Query(50, ge=1, le=200)):
    return {"items": reverse_discovery_service.list_sessions(limit=limit)}


@router.get("/sessions/{session_id}", summary="逆向找品会话详情（只读）")
async def get_reverse_session(session_id: str):
    doc = reverse_discovery_service.get_session(session_id)
    if not doc:
        raise HTTPException(status_code=404, detail="未找到该逆向找品会话")
    return doc


@router.patch("/sessions/{session_id}/items/{cand_id}", summary="人工补录逆向候选证据并零额度重算")
async def patch_reverse_item(session_id: str, cand_id: str, req: ReverseItemPatchRequest):
    license_service.require_active("补录逆向找品候选证据")
    try:
        return reverse_discovery_service.patch_item(session_id, cand_id, req.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
