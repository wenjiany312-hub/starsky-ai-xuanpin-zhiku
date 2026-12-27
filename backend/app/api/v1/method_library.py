# -*- coding: utf-8 -*-
"""第 4 批：可追溯方法库增量导入 API（五组 XP 底座 + 待审/冲突/启停/回滚）。"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.core import license as license_service
from app.service.method_library_service import method_library_service

router = APIRouter(prefix="/method-library", tags=["方法库增量"])


class ImportPayload(BaseModel):
    text: str = Field(..., max_length=500_000, description="方法卡文本（JSON/YAML/CSV），只解析不执行")
    filename: str = Field("methods.json", max_length=160)
    actor: str = Field("local", max_length=80)
    note: str = Field("", max_length=300)


class ReviewPayload(BaseModel):
    version: str = Field(..., max_length=40)
    content_hash: Optional[str] = Field(None, max_length=80)
    decision: str = Field("approve", pattern="^(approve|reject)$")
    actor: str = Field("local", max_length=80)
    note: str = Field("", max_length=300)


class ConflictResolvePayload(BaseModel):
    version: str = Field(..., max_length=40)
    proposed_hash: str = Field(..., max_length=80)
    decision: str = Field("keep_existing", pattern="^(accept_proposed|keep_existing)$")
    actor: str = Field("local", max_length=80)
    note: str = Field("", max_length=300)


class TogglePayload(BaseModel):
    enabled: StrictBool
    actor: str = Field("local", max_length=80)
    note: str = Field("", max_length=300)


class RollbackPayload(BaseModel):
    to_version: str = Field(..., max_length=40)
    to_hash: Optional[str] = Field(None, max_length=80)
    actor: str = Field("local", max_length=80)
    note: str = Field("", max_length=300)


class CardEvaluatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    synthetic: StrictBool = False
    evidence: Dict[str, Any] = Field(default_factory=dict, description="原卡证据对象，字段名按 /cards 返回的 input_schema")


def execute(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/methods", summary="列出方法库（含五组 XP 底座、待审版本、冲突与导入批次）")
def list_methods():
    return method_library_service.list_methods()


@router.get("/methods/{method_id}", summary="查看单个方法版本、来源定位、冲突与操作历史")
def get_method(method_id: str):
    return execute(method_library_service.get_method, method_id)


@router.get("/cards", summary="四张核心规则卡可执行清单（口径依据、字段结构与核验边界，不联网）")
def list_cards():
    return method_library_service.card_catalog()


@router.get("/cards/report", summary="导出四张原卡来源与本地复核记录报告（Markdown）")
def card_report(method_id: Optional[str] = None):
    return execute(method_library_service.card_report, method_id)


@router.post("/cards/{method_id}/evaluate", summary="执行本地规则卡复核（可选入口；不自动放行、不改变主判）")
def evaluate_card(method_id: str, body: CardEvaluatePayload):
    license_service.require_active("原卡规则复核")
    return execute(method_library_service.evaluate_card, method_id, body.evidence, synthetic=body.synthetic)


@router.get("/imports", summary="查看方法库增量导入批次记录")
def list_imports():
    return {"imports": method_library_service.list_methods().get("imports") or []}


@router.post("/import/preview", summary="预览校验方法卡：新方法/新版本/重复/同版本冲突/无效，不落盘")
def preview_import(body: ImportPayload):
    return execute(method_library_service.preview_import, body.text, body.filename)


@router.post("/import/commit", summary="提交方法卡增量导入（新卡/新版本进入待审，不自动启用或改主判）")
def commit_import(body: ImportPayload):
    license_service.require_active("方法库增量导入")
    return execute(method_library_service.commit_import, body.text, body.filename, body.actor, body.note)


@router.post("/methods/{method_id}/review", summary="审核通过或拒绝待审版本（通过后替换启用版本并记录历史）")
def review_method(method_id: str, body: ReviewPayload):
    license_service.require_active("方法库版本审核")
    return execute(
        method_library_service.review, method_id, body.version,
        content_hash=body.content_hash, decision=body.decision, actor=body.actor, note=body.note,
    )


@router.post("/methods/{method_id}/conflicts/resolve", summary="处理同方法同版本内容冲突（采纳新内容或维持原版本）")
def resolve_conflict(method_id: str, body: ConflictResolvePayload):
    license_service.require_active("方法库冲突复核")
    return execute(
        method_library_service.resolve_conflict, method_id, body.version, body.proposed_hash,
        decision=body.decision, actor=body.actor, note=body.note,
    )


@router.post("/methods/{method_id}/toggle", summary="启用/停用某个方法（停用后不再进入推荐解释）")
def toggle_method(method_id: str, body: TogglePayload):
    license_service.require_active("方法库启停")
    return execute(method_library_service.set_enabled, method_id, body.enabled, actor=body.actor, note=body.note)


@router.post("/methods/{method_id}/rollback", summary="回滚到曾经启用过的历史版本（保留全部历史）")
def rollback_method(method_id: str, body: RollbackPayload):
    license_service.require_active("方法库版本回滚")
    return execute(
        method_library_service.rollback, method_id, body.to_version,
        to_hash=body.to_hash, actor=body.actor, note=body.note,
    )
