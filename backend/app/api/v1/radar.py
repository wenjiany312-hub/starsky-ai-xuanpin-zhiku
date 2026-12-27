# -*- coding: utf-8 -*-
"""选品灵感雷达 API：6 国站点平台目录、只读最近快照、按勾选双轨实时拉取（免扣 3 次试用选品额度）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.core import license as license_service
from app.service import radar_skill_service as skill_service
from app.service.hotspot_verify_service import hotspot_verify_service
from app.service.radar_service import radar_service

router = APIRouter(prefix="/radar", tags=["灵感雷达"])


class RadarFetchRequest(BaseModel):
    site: str = Field("US", description="国家站点：US/UK/DE/JP/CA/AU")
    platforms: Optional[List[str]] = Field(None, description="勾选的平台 ID 列表；不传则按站点默认勾选")
    include_mcp: bool = Field(False, description="是否叠加已连接的第二轨 MCP 实测潜力商品")
    mcp_keyword: str = Field("", max_length=80, description="第二轨 MCP 可选细分搜索词")
    focus_query: str = Field("", max_length=80, description="第一轨可选聚焦品类词")


@router.get("/catalog", summary="获取 6 国站点平台清单、自定义采集插件与可用 MCP 增强能力")
async def get_radar_catalog(site: str = Query("US", description="国家站点码")):
    return radar_service.get_catalog(site)


@router.get("/latest", summary="读取指定站点最近一次落盘的灵感雷达快照（只读免授权拦截）")
async def get_latest_radar(site: str = Query("US", description="国家站点码")):
    return radar_service.get_latest(site)


@router.post("/fetch", summary="按勾选平台实时拉取选品灵感雷达（需有效试用/授权，不扣减试用选品运行次数）")
async def fetch_radar(req: RadarFetchRequest):
    license_service.require_active("实时拉取选品灵感雷达")
    return await radar_service.fetch(
        site=req.site,
        platforms=req.platforms,
        include_mcp=req.include_mcp,
        mcp_keyword=req.mcp_keyword,
        focus_query=req.focus_query,
    )


# ---------------- 采集插件插拔台 ----------------


class RadarSkillRequest(BaseModel):
    id: str = Field("", max_length=40, description="插件 ID（小写字母/数字/-/_，留空自动生成）")
    name: str = Field(..., min_length=1, max_length=80, description="插件显示名")
    description: str = Field("", max_length=300)
    mode: str = Field("rss", description="提取模式：rss 或 json_items")
    url: str = Field(..., max_length=500, description="https 公网地址，可含 {site}/{country} 占位符")
    sites: Optional[List[str]] = Field(None, description="适用站点；不传默认全部 6 国")
    items_path: str = Field("items", max_length=80, description="json_items 模式的列表路径")
    title_field: str = Field("title", max_length=40)
    url_field: str = Field("url", max_length=40)
    overwrite: bool = Field(False, description="是否覆盖同名用户插件")


class RadarSkillToggleRequest(BaseModel):
    enabled: bool


class RadarSkillTestRequest(BaseModel):
    site: str = Field("US")


@router.get("/skills", summary="采集插件插拔台：列出内置与用户自定义雷达采集插件")
async def list_radar_skills():
    return {"skills": skill_service.list_skills()}


@router.post("/skills", summary="新增/更新用户声明式采集插件（仅 https 公网地址，不执行脚本）")
async def save_radar_skill(req: RadarSkillRequest):
    try:
        return skill_service.save_skill(req.model_dump(), overwrite=req.overwrite)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/skills/{skill_id}/toggle", summary="启用/停用某个采集插件（内置也可停用）")
async def toggle_radar_skill(skill_id: str, req: RadarSkillToggleRequest):
    try:
        return skill_service.toggle_skill(skill_id, req.enabled)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/skills/{skill_id}", summary="删除用户自定义采集插件（内置只能停用）")
async def delete_radar_skill(skill_id: str):
    try:
        skill_service.delete_skill(skill_id)
        return {"deleted": skill_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/skills/{skill_id}/test", summary="试跑采集插件（只访问公网 https，遇限流/验证码如实降级）")
async def test_radar_skill(skill_id: str, req: RadarSkillTestRequest):
    try:
        return await skill_service.test_skill(skill_id, req.site)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ---------------- P0-2 美国站站外热点证伪 ----------------


class HotspotVerifyRequest(BaseModel):
    site: str = Field("US", description="目标站点（首批聚焦 US）")
    signal_id: Optional[str] = Field(None, description="已有雷达卡片 ID（留空则按手动新建热点核验）")
    platform: str = Field("offsite", description="来源平台：tiktok_shop / temu / crowdfunding / reddit / offsite")
    title_zh: str = Field("", max_length=100, description="热点商品名称")
    keyword_broad: str = Field("", max_length=100, description="父市场宽词（英文）")
    keyword_exact: str = Field("", max_length=100, description="同形态精确词（英文）")
    synonyms: List[str] = Field(default_factory=list, description="英文同义词列表")
    offsite: Dict[str, Any] = Field(default_factory=dict, description="站外帖子、6维标签与空白占比")
    onsite: Dict[str, Any] = Field(default_factory=dict, description="可选预填站内数据（回放/手填）")
    manual_evidence: Dict[str, Any] = Field(default_factory=dict, description="人工留证字段")
    hints_override: Optional[Dict[str, Any]] = Field(None, description="可编辑参数化线索覆盖")
    use_mcp: bool = Field(True, description="是否尝试限流调用在线 MCP 补齐 US 站内证据")


class ManualEvidencePatchRequest(BaseModel):
    manual_evidence: Dict[str, Any] = Field(default_factory=dict, description="人工留证补录字段")
    hints_override: Optional[Dict[str, Any]] = Field(None, description="可选覆盖参数化线索")


@router.post("/verify", summary="P0-2 站外热点证伪核验（不扣 30 次试用选品额度）")
async def verify_hotspot(req: HotspotVerifyRequest):
    license_service.require_active("执行站外热点证伪核验")
    return await hotspot_verify_service.verify(req.model_dump())


@router.get("/verifications", summary="查看站外热点证伪留证台账（只读免授权拦截）")
async def list_hotspot_verifications(site: Optional[str] = Query(None), limit: int = Query(100, ge=1, le=300)):
    return {"items": hotspot_verify_service.list_verifications(site=site, limit=limit)}


@router.get("/verifications/{verification_id}", summary="查看单条热点证伪双链证据详情（只读）")
async def get_hotspot_verification(verification_id: str):
    doc = hotspot_verify_service.get_verification(verification_id)
    if not doc:
        raise HTTPException(status_code=404, detail="未找到该热点证伪记录")
    return doc


@router.patch("/verifications/{verification_id}/manual-evidence", summary="人工补录证伪留证并零额度重算")
async def patch_hotspot_manual_evidence(verification_id: str, req: ManualEvidencePatchRequest):
    license_service.require_active("补录站外热点人工留证")
    try:
        return hotspot_verify_service.update_manual_evidence(
            verification_id, req.manual_evidence, hints_override=req.hints_override,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
