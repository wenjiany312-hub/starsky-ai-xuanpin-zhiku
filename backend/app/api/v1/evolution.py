# -*- coding: utf-8 -*-
"""自进化中心 API：投喂选品方法论/礼品打法/推新广告打法 → 自动蒸馏为方法论包与知识卡。"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.core import license as license_service
from app.service.evolution_service import KINDS, evolution_service

router = APIRouter(prefix="/evolution", tags=["自进化中心"])


class FeedRequest(BaseModel):
    kind: str = Field(..., description="类型：selection_method / gift_playbook / ads_launch / note")
    title: str = Field("", max_length=80, description="标题（留空自动取原文开头）")
    source: str = Field("", max_length=80, description="来源：博主/文章/课程名称")
    text: str = Field(..., min_length=20, description="投喂原文（方法论/打法笔记/课程稿）")
    auto_distill: bool = Field(True, description="保存后立即蒸馏成知识卡（选品方法论还会尝试编译成方法论包）")
    install_pack: bool = Field(True, description="选品方法论蒸馏成功后自动安装为可切换方法包")
    overwrite_pack: bool = Field(False, description="同名方法论包是否覆盖")


class DistillRequest(BaseModel):
    install_pack: bool = Field(True)
    overwrite_pack: bool = Field(False)


@router.get("/feeds", summary="投喂历史与自进化统计（只读）")
async def list_feeds(limit: int = Query(100, ge=1, le=500)):
    rows = [economy_feed_safe(x) for x in evolution_service.list_feeds()]
    return {
        "kinds": [{"id": k, "label": v} for k, v in KINDS.items()],
        "stats": evolution_service.stats(),
        "feeds": rows[:limit],
    }


@router.post("/feeds", summary="投喂一段方法论/打法原文（可立即蒸馏）")
async def add_feed(req: FeedRequest):
    license_service.require_active("使用自进化中心投喂/蒸馏方法论与推新打法")
    try:
        feed = evolution_service.add_feed(req.kind, req.title, req.source, req.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if req.auto_distill:
        try:
            feed = await evolution_service.distill_feed(
                feed["id"], install_pack=req.install_pack, overwrite_pack=req.overwrite_pack)
        except Exception as exc:  # noqa: BLE001 蒸馏失败保留投喂原文，可稍后重试
            return {"ok": False, "error": f"投喂已保存，但自动蒸馏失败：{exc}", "feed": economy_feed_safe(feed)}
    return {"ok": True, "feed": feed}


def economy_feed_safe(feed: Dict[str, Any]) -> Dict[str, Any]:
    """列表/接口里不回传超长原文全文（保留预览），避免把 4 万字往返刷屏。"""
    if not isinstance(feed, dict):
        return {}
    out = {k: v for k, v in feed.items() if k != "text"}
    out["excerpt"] = str(feed.get("text") or "").strip()[:180]
    return out


@router.get("/feeds/{feed_id}", summary="单条投喂记录详情（含蒸馏产物）")
async def get_feed(feed_id: str):
    feed = evolution_service.get_feed(feed_id)
    if not feed:
        raise HTTPException(status_code=404, detail="未找到投喂记录")
    return economy_feed_safe(feed)


@router.post("/feeds/{feed_id}/distill", summary="重新蒸馏：生成/更新知识卡、方法论包草稿或推新打法要点")
async def distill_feed(feed_id: str, req: DistillRequest = DistillRequest()):
    license_service.require_active("使用自进化中心蒸馏方法论/推新打法")
    if not evolution_service.get_feed(feed_id):
        raise HTTPException(status_code=404, detail="未找到投喂记录")
    try:
        feed = await evolution_service.distill_feed(
            feed_id, install_pack=req.install_pack, overwrite_pack=req.overwrite_pack)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"ok": True, "feed": feed}


@router.delete("/feeds/{feed_id}", summary="删除投喂记录（同时删除其生成的知识卡与推新打法；已安装方法论包保留）")
async def delete_feed(feed_id: str):
    license_service.require_licensed("编辑或删除自进化记录")
    if not evolution_service.delete_feed(feed_id):
        raise HTTPException(status_code=404, detail="未找到投喂记录")
    return {"deleted": feed_id}


@router.get("/artifacts", summary="查看自进化产物：用户知识卡、已安装用户方法论包、推新打法")
async def list_artifacts():
    return evolution_service.artifacts()
