# -*- coding: utf-8 -*-
"""P0-3 微创新 PRD 与双闸口打样规格 API（不扣 30 次试用选品额度，GET 只读到期可看）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core import license as license_service
from app.service.sampling_prd_service import sampling_prd_service

router = APIRouter(prefix="/runs", tags=["微创新PRD与打样双闸口"])


class SamplingPrdBuildRequest(BaseModel):
    site: Optional[str] = None
    category: Optional[str] = None
    product_name: Optional[str] = None
    ontology: Optional[Dict[str, Any]] = None
    star_counts: Optional[Dict[str, int]] = None
    all_valid_denominator: Optional[int] = None
    neg_denominator: Optional[int] = None
    neg_denominator_scope: Optional[str] = None
    reviews: Optional[List[Dict[str, Any]]] = None
    pain_points: Optional[List[Dict[str, Any]]] = None
    competitors: Optional[List[Dict[str, Any]]] = None
    direct_competitor_count: Optional[int] = None
    total_competitors_scanned: Optional[int] = None
    gap_candidates: Optional[List[Dict[str, Any]]] = None
    sampling_actions: Optional[List[Dict[str, Any]]] = None
    traceability_chain: Optional[List[Dict[str, Any]]] = None
    prd_sections: Optional[Dict[str, Any]] = None
    version_lock: Optional[Dict[str, Any]] = None
    product_ct: Optional[Dict[str, Any]] = None
    suppliers: Optional[List[Dict[str, Any]]] = None
    cost_p75: Optional[Dict[str, Any]] = None
    compliance_5d: Optional[Dict[str, Any]] = None
    gate_a: Optional[Dict[str, Any]] = None
    gate_b: Optional[Dict[str, Any]] = None
    hints_override: Optional[Dict[str, Any]] = None


class SamplingPrdPatchRequest(SamplingPrdBuildRequest):
    """零额度回填与重算请求（允许只传部分需要更新的模块）。"""
    pass


@router.post("/{task_id}/prd-sampling/build", summary="构建或重建微创新 PRD 与打样双闸口（不扣 30 次选品额度）")
async def build_prd_sampling(task_id: str, req: Optional[SamplingPrdBuildRequest] = None):
    license_service.require_active("构建微创新 PRD 与打样规格")
    overrides = req.model_dump(exclude_none=True) if req is not None else {}
    try:
        return sampling_prd_service.build(task_id, overrides=overrides)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{task_id}/prd-sampling", summary="读取微创新 PRD 与打样双闸口（只读开放，到期可看）")
async def get_prd_sampling(task_id: str):
    doc = sampling_prd_service.get(task_id)
    if not doc:
        raise HTTPException(status_code=404, detail="该运行尚未生成微创新 PRD 与打样规格")
    return doc


@router.patch("/{task_id}/prd-sampling", summary="零额度回填样品缺陷台账/厂家回执/实测包规/合规结论并重算双闸口")
async def patch_prd_sampling(task_id: str, req: SamplingPrdPatchRequest):
    license_service.require_active("回填微创新 PRD 与打样核验记录")
    try:
        return sampling_prd_service.patch(task_id, req.model_dump(exclude_none=True))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
