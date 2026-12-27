# -*- coding: utf-8 -*-
"""选品台账与收藏夹 API（总表、5 态漏斗、收藏、淘汰复盘、模板复用、Excel/CSV 导出）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from app.service.selection_ledger_service import selection_ledger_service

router = APIRouter(prefix="/ledger", tags=["选品台账与收藏夹"])


class LedgerUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    task_id: Optional[str] = Field(None, max_length=128)
    title: Optional[str] = Field(None, max_length=160)
    keyword: Optional[str] = Field(None, max_length=160)
    asin: Optional[str] = Field(None, max_length=32)
    site: str = Field("US", max_length=8)
    source_channel: Optional[str] = Field(None, max_length=100)
    product_type: Optional[str] = Field(None, max_length=40)
    starred: Optional[bool] = None
    funnel_stage: Optional[str] = Field(None, max_length=40)
    tags: Optional[List[str]] = None
    notes: Optional[str] = Field(None, max_length=1000)
    links: Optional[Dict[str, Any]] = None


class LedgerPatchRequest(BaseModel):
    starred: Optional[bool] = None
    funnel_stage: Optional[str] = Field(None, max_length=40)
    product_type: Optional[str] = Field(None, max_length=40)
    tags: Optional[List[str]] = None
    reject_category: Optional[str] = Field(None, max_length=40)
    reject_reason: Optional[str] = Field(None, max_length=500)
    notes: Optional[str] = Field(None, max_length=1000)
    sale_price_usd: Optional[float] = None
    purchase_price_cny: Optional[float] = None
    fba_fee_usd: Optional[float] = None
    freight_usd: Optional[float] = None
    recommended_supplier: Optional[str] = Field(None, max_length=120)
    supplier_moq: Optional[int] = None
    launch_window: Optional[str] = Field(None, max_length=120)
    latest_start_date: Optional[str] = Field(None, max_length=20)
    first_batch_qty: Optional[int] = None


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/meta", summary="台账枚举元数据（漏斗阶段、产品类型、淘汰分类、成长状态）")
def get_meta():
    return selection_ledger_service.meta()


@router.post("/sync", summary="从历史运行目录同步最新选品数据进台账")
def sync_runs():
    return selection_ledger_service.sync_from_runs()


@router.get("/items", summary="查询全维度选品台账总表")
def list_items(
    sync: bool = Query(True),
    funnel_stage: Optional[str] = Query(None),
    starred: Optional[bool] = Query(None),
    product_type: Optional[str] = Query(None),
    verdict: Optional[str] = Query(None),
    growth_state: Optional[str] = Query(None),
    site: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
):
    return selection_ledger_service.list_entries(
        sync=sync,
        funnel_stage=funnel_stage,
        starred=starred,
        product_type=product_type,
        verdict=verdict,
        growth_state=growth_state,
        site=site,
        q=q,
    )


@router.post("/items", summary="一键收藏或入账（按 task_id 或 站点+ASIN/词 指纹去重归并）")
def upsert_item(body: LedgerUpsertRequest):
    return _run(selection_ledger_service.upsert_entry, body.model_dump(exclude_none=True))


@router.get("/items/{ledger_id}", summary="获取单品完整分析档案与可复用模板")
def get_item(ledger_id: str):
    return _run(selection_ledger_service.get_entry, ledger_id)


@router.patch("/items/{ledger_id}", summary="更新台账漏斗阶段、收藏、标签、淘汰复盘或手填参数")
def patch_item(ledger_id: str, body: LedgerPatchRequest):
    return _run(selection_ledger_service.patch_entry, ledger_id, body.model_dump(exclude_unset=True))


@router.delete("/items/{ledger_id}", summary="删除台账条目（不影响原始运行目录）")
def delete_item(ledger_id: str):
    return _run(selection_ledger_service.delete_entry, ledger_id)


@router.get("/items/{ledger_id}/reuse-template", summary="提取历史资产复用模板与 /new 预填参数（XP-12）")
def get_reuse_template(ledger_id: str):
    return _run(selection_ledger_service.get_reuse_template, ledger_id)


@router.get("/export.xlsx", summary="导出标准 Excel 选品台账（含总台账 + 淘汰防坑复盘库双 Sheet）")
def export_xlsx(
    sync: bool = Query(True),
    funnel_stage: Optional[str] = Query(None),
    starred: Optional[bool] = Query(None),
    product_type: Optional[str] = Query(None),
    verdict: Optional[str] = Query(None),
    growth_state: Optional[str] = Query(None),
    site: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
):
    data = selection_ledger_service.export_xlsx(
        sync=sync, funnel_stage=funnel_stage, starred=starred, product_type=product_type,
        verdict=verdict, growth_state=growth_state, site=site, q=q,
    )
    fname = quote("AI选品智库_选品决策总台账.xlsx")
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )


@router.get("/export.csv", summary="导出 UTF-8 BOM CSV 选品台账")
def export_csv(
    sync: bool = Query(True),
    funnel_stage: Optional[str] = Query(None),
    starred: Optional[bool] = Query(None),
    product_type: Optional[str] = Query(None),
    verdict: Optional[str] = Query(None),
    growth_state: Optional[str] = Query(None),
    site: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
):
    data = selection_ledger_service.export_csv(
        sync=sync, funnel_stage=funnel_stage, starred=starred, product_type=product_type,
        verdict=verdict, growth_state=growth_state, site=site, q=q,
    )
    fname = quote("AI选品智库_选品决策总台账.csv")
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
    )
