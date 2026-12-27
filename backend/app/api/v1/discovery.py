# -*- coding: utf-8 -*-
"""第 4 批：多平台新品发现 API（场景/方法生成任务、手动/自动增量刷新、合法导出导入、证据归集与报告）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.core import license as license_service
from app.service.discovery_service import discovery_service

router = APIRouter(prefix="/discovery", tags=["多平台新品发现"])


class TaskCreateRequest(BaseModel):
    site: str = Field("US", max_length=8)
    title: str = Field("", max_length=100)
    scenario_id: Optional[str] = Field(None, max_length=60)
    method_id: Optional[str] = Field(None, max_length=64)
    focus_query: str = Field("", max_length=120)
    seed_keywords: List[str] = Field(default_factory=list)
    source_ids: Optional[List[str]] = None
    platforms: Optional[List[str]] = None
    auto_enabled: StrictBool = False
    schedule: Dict[str, Any] = Field(default_factory=dict)


class TaskAutoRequest(BaseModel):
    auto_enabled: StrictBool
    min_interval_minutes: Optional[int] = Field(None, ge=1, le=10080)
    max_runs_per_day: Optional[int] = Field(None, ge=1, le=96)
    note: str = Field("", max_length=300)


class TaskRunRequest(BaseModel):
    incremental: Optional[bool] = None
    source_ids: Optional[List[str]] = None
    note: str = Field("", max_length=300)


class ImportRequest(BaseModel):
    filename: str = Field(..., max_length=160)
    content: str = Field(..., max_length=1_100_000)
    preset_id: str = Field("amazon_export", max_length=60)
    note: str = Field("", max_length=300)


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    platform: Optional[str] = Field(None, max_length=80)
    title_zh: Optional[str] = Field(None, max_length=100)
    keyword_broad: str = Field("", max_length=100)
    keyword_exact: str = Field("", max_length=100)
    synonyms: List[str] = Field(default_factory=list)
    offsite: Dict[str, Any] = Field(default_factory=dict)
    onsite: Dict[str, Any] = Field(default_factory=dict)
    manual_evidence: Dict[str, Any] = Field(default_factory=dict)
    hints_override: Optional[Dict[str, Any]] = None
    use_mcp: StrictBool = False


class ReverseRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    branch: str = Field("xp19_accessory", max_length=40)
    task: str = Field("", max_length=200)
    exact_term: Optional[str] = Field(None, max_length=200)
    broad_term: Optional[str] = Field(None, max_length=200)
    anchor_asins: List[str] = Field(default_factory=list)
    anchor_reviews: List[Dict[str, Any]] = Field(default_factory=list)
    related_exposures: Dict[str, List[Dict[str, Any]]] = Field(default_factory=dict)
    compatibility_specs: List[Dict[str, Any]] = Field(default_factory=list)
    actions: Dict[str, Any] = Field(default_factory=dict)
    components: List[Dict[str, Any]] = Field(default_factory=list)
    dimension_evidence: List[Dict[str, Any]] = Field(default_factory=list)
    samples: List[Dict[str, Any]] = Field(default_factory=list)
    sales_verified: Optional[bool] = None
    profit_verified: Optional[bool] = None
    hints_override: Optional[Dict[str, Any]] = None
    use_mcp: StrictBool = False


class PoolRequest(BaseModel):
    task_id: str = Field(..., min_length=1, max_length=128)
    member: StrictBool = True
    note: str = Field("", max_length=300)


class ConflictResolveRequest(BaseModel):
    field: str = Field(..., max_length=60)
    accepted_value: Any
    source_id: Optional[str] = Field(None, max_length=120)
    note: str = Field("", max_length=300)


def execute(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/catalog", summary="发现来源目录、美国站场景、合法导出模板与方法清单（不联网）")
def get_catalog(site: str = Query("US", max_length=8)):
    return discovery_service.catalog(site)


@router.get("/tasks", summary="列出新品发现任务（含来源、频率、配额、失败与上次成功时间）")
def list_tasks():
    return discovery_service.list_tasks()


@router.post("/tasks", summary="按美国站场景或方法生成采集任务（自动刷新默认关闭）")
def create_task(body: TaskCreateRequest):
    return execute(discovery_service.create_task, body.model_dump())


@router.get("/tasks/{task_id}", summary="查看任务详情、来源状态与候选线索")
def get_task(task_id: str):
    return execute(discovery_service.get_task, task_id)


@router.patch("/tasks/{task_id}/auto", summary="设置可选的自动增量刷新策略（默认关闭；不安装系统定时任务）")
def update_auto(task_id: str, body: TaskAutoRequest):
    license_service.require_active("设置自动增量刷新")
    return execute(
        discovery_service.update_auto, task_id, body.auto_enabled,
        min_interval_minutes=body.min_interval_minutes,
        max_runs_per_day=body.max_runs_per_day,
        note=body.note,
    )


@router.post("/tasks/{task_id}/run", summary="手动一键刷新，或显式触发一次增量刷新（失败来源按退避重试）")
async def run_task(task_id: str, body: TaskRunRequest):
    license_service.require_active("刷新多平台新品发现")
    try:
        return await discovery_service.run_task(
            task_id, trigger="manual", incremental=body.incremental,
            source_ids=body.source_ids, note=body.note,
        )
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/auto/tick", summary="显式执行一次到期自动增量检查（不安装系统定时任务）")
async def auto_tick():
    license_service.require_active("执行到期自动增量检查")
    return await discovery_service.auto_tick()


@router.post("/tasks/{task_id}/imports", summary="导入短视频/电商平台合法导出文件（CSV/TSV/JSON/XLSX/XLSM，只解析不执行代码）")
def import_file(task_id: str, body: ImportRequest):
    license_service.require_active("导入合法导出文件")
    return execute(discovery_service.import_file, task_id, body.filename, body.content, body.preset_id, body.note)


@router.post("/tasks/{task_id}/imports/upload", summary="二进制上传合法导出文件（支持 .xlsx/.xlsm/.csv/.tsv/.json）")
async def import_file_upload(
    task_id: str,
    file: UploadFile = File(...),
    preset_id: str = Form("amazon_export"),
    note: str = Form(""),
):
    license_service.require_active("导入合法导出文件")
    raw = await file.read()
    import base64
    name = file.filename or "import.xlsx"
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext in (".xlsx", ".xlsm"):
        content = "base64:" + base64.b64encode(raw).decode("ascii")
    else:
        content = raw.decode("utf-8-sig", errors="replace")
    return execute(discovery_service.import_file, task_id, name, content, preset_id, note)


@router.get("/candidates", summary="按任务、方法或状态筛选发现线索并解释推荐")
def list_candidates(
    task_id: Optional[str] = Query(None),
    method_id: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
):
    return execute(discovery_service.list_candidates, task_id=task_id, method_id=method_id, state=state)


@router.get("/candidates/{candidate_id}", summary="查看单个线索的全部证据、原始定位、冲突与缺证动作")
def get_candidate(candidate_id: str):
    return execute(discovery_service.get_candidate, candidate_id)


@router.post("/candidates/{candidate_id}/conflicts/resolve", summary="人工复核证据冲突（保留全部原始值与冲突历史）")
def resolve_conflict(candidate_id: str, body: ConflictResolveRequest):
    license_service.require_active("复核发现线索证据冲突")
    return execute(
        discovery_service.resolve_candidate_conflict, candidate_id, body.field, body.accepted_value,
        source_id=body.source_id, note=body.note,
    )


@router.post("/candidates/{candidate_id}/verify", summary="接通站外热点证伪（默认离线手填证据，可选显式 MCP）")
async def verify_candidate(candidate_id: str, body: VerifyRequest):
    license_service.require_active("提交站外热点证伪")
    try:
        return await discovery_service.verify_candidate(candidate_id, body.model_dump())
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/candidates/{candidate_id}/reverse", summary="接通逆向找品支线（默认离线，可选显式 MCP）")
async def reverse_candidate(candidate_id: str, body: ReverseRequest):
    license_service.require_active("提交逆向找品")
    try:
        return await discovery_service.reverse_candidate(candidate_id, body.model_dump(exclude_none=True))
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/candidates/{candidate_id}/pool", summary="接通第 3 批候选池：加入或移出已有选品运行的候选池")
def pool_candidate(candidate_id: str, body: PoolRequest):
    license_service.require_active("候选池流转")
    return execute(discovery_service.link_candidate_pool, candidate_id, body.task_id, body.member, body.note)


@router.get("/tasks/{task_id}/report", summary="导出可下载的 Markdown/HTML 发现报告并持久化快照")
def export_report(task_id: str):
    return execute(discovery_service.export_report, task_id)
