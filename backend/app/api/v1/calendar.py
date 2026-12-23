# -*- coding: utf-8 -*-
"""6 国选品日历与节日礼品头脑风暴 API。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.core import license as license_service
from app.service import calendar_service

router = APIRouter(prefix="/calendar", tags=["选品日历"])


class BrainstormRequest(BaseModel):
    site: str = Field("US", description="国家站点：US/UK/DE/JP/CA/AU")
    event_id: str = Field(..., min_length=2, description="节日/档期节点 ID")
    lead_days: int = Field(85, ge=30, le=180)
    audience: str = Field("", max_length=60, description="可选送礼对象或细分人群")
    price_band: str = Field("", max_length=40, description="可选目标价格带")
    use_radar_signals: bool = Field(True, description="是否融合该站当天的灵感雷达线索")
    verify_with_mcp: bool = Field(False, description="是否调用已接市场 MCP 快验前 5 个候选词收录/搜索量")


@router.get("/events", summary="获取指定国家全年 12 个月选品档期与动态备货窗口（只读免授权拦截）")
async def get_calendar_events(
    site: str = Query("US", description="国家站点码"),
    lead_days: int = Query(85, ge=30, le=180, description="打样+大货+头程+预热总提前天数"),
):
    return calendar_service.list_events_with_windows(site=site, lead_days=lead_days)


@router.get("/brainstorms", summary="获取最近 20 次节日礼品头脑风暴历史记录（只读免授权拦截）")
async def get_brainstorm_history(limit: int = Query(20, ge=1, le=50)):
    return calendar_service.list_brainstorms(limit=limit)


@router.post("/brainstorm", summary="发起「国家×节日档期×雷达热词」礼品头脑风暴（不扣减 3 次试用选品额度）")
async def run_holiday_brainstorm(req: BrainstormRequest):
    license_service.require_active("使用选品日历礼品头脑风暴")
    if not any(ev["id"] == req.event_id for ev in calendar_service.load_calendar(req.site)["events"]):
        raise HTTPException(status_code=422, detail="当前站点没有这个档期，请刷新日历后重选")
    return await calendar_service.brainstorm_holiday_gifts(
        site=req.site,
        event_id=req.event_id,
        lead_days=req.lead_days,
        audience=req.audience,
        price_band=req.price_band,
        use_radar_signals=req.use_radar_signals,
        verify_with_mcp=req.verify_with_mcp,
    )
