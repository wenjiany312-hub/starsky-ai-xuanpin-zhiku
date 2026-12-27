# -*- coding: utf-8 -*-
"""全量 56 卡方法论适配目录、智能选法向导与无 JSON 表单化单卡测算 API。"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.core import methodology_recommender as rec
from app.core import xp_catalog_registry as reg
from app.core import xp_gap_evaluators as evs
from app.service.method_library_service import method_library_service
from app.service.method_pack_service import method_pack_service

router = APIRouter(prefix="/methodology", tags=["方法论目录与智能适配"])


class RecommendRequest(BaseModel):
    product_type: str = Field("standard", max_length=60, description="7类产品形态 ID 或中文名")
    entry_scenario: str = Field("zero_trend", max_length=60, description="6类入场线索场景")
    target_price_usd: Optional[float] = Field(None, ge=0, description="预估目标售价（美元，可选）")
    is_bulky: bool = Field(False, description="是否大件重货/轻泡体积敏感")
    site: str = Field("US", max_length=16)
    keyword: str = Field("", max_length=160)


class EvaluateCardRequest(BaseModel):
    card_id: str = Field(..., max_length=20, description="XP 卡号，如 XP-01 / XP-37 / XP-51")
    evidence: Dict[str, Any] = Field(default_factory=dict, description="直观表单字段对象")


@router.get("/catalog", summary="获取全量 56 张 XP 方法卡适配目录（支持按阶段/产品/层级/等级/关键词筛选）")
def get_catalog(
    stage: Optional[str] = Query(None),
    product_type: Optional[str] = Query(None),
    tier: Optional[str] = Query(None),
    grade: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
):
    data = reg.list_catalog(stage=stage, product_type=product_type, tier=tier, grade=grade, q=q)
    # 关联实时方法包清单与方法库状态
    try:
        packs = method_pack_service.list_packs()
    except Exception:  # noqa: BLE001
        packs = []
    pack_map = {p["id"]: p["name"] for p in packs if isinstance(p, dict) and p.get("id")}
    evaluable_set = set(evs.FORM_SPECS.keys())

    # 读取方法库中各 XP 的版本治理态（纯只读映射）
    lib_status_by_xp: Dict[str, Dict[str, Any]] = {}
    try:
        lib_list = method_library_service.list_methods().get("methods") or []
        for m in lib_list:
            for xid in (m.get("xp_ids") or []):
                lib_status_by_xp[str(xid).upper()] = {
                    "method_id": m.get("method_id"),
                    "enabled": bool(m.get("enabled")),
                    "active_version": m.get("active_version"),
                }
    except Exception:  # noqa: BLE001
        pass

    for c in data["cards"]:
        c["recommended_packs"] = [
            {"id": pid, "name": pack_map.get(pid, rec.PACK_NAMES.get(pid, pid))}
            for pid in c.get("recommended_pack_ids", [])
        ]
        c["has_form_evaluator"] = c["card_id"] in evaluable_set
        c["library_link"] = lib_status_by_xp.get(c["card_id"])

    data["wizard_options"] = rec.list_wizard_options()
    data["evaluable_count"] = len(evaluable_set)
    return data


@router.get("/evaluable-cards", summary="获取全部支持表单化交互测算的 XP 卡与三态预设样例（零 JSON）")
def get_evaluable_cards():
    cards = evs.list_evaluable_cards()
    return {"count": len(cards), "cards": cards}


@router.get("/cards/{card_id}", summary="查看单张 XP 方法卡详情、表单定义与三态示范样例")
def get_card_detail(card_id: str):
    c = reg.get_card(card_id)
    if not c:
        raise HTTPException(404, f"未找到方法卡：{card_id}")
    cid = c["card_id"]
    c["has_form_evaluator"] = cid in evs.FORM_SPECS
    c["form_spec"] = evs.FORM_SPECS.get(cid)
    c["recommended_packs"] = [
        {"id": pid, "name": rec.PACK_NAMES.get(pid, pid)}
        for pid in c.get("recommended_pack_ids", [])
    ]
    return c


@router.post("/recommend", summary="智能选法向导：按产品类型与入场线索匹配方法包和 6 阶段必过 XP 链")
def recommend(body: RecommendRequest):
    return rec.recommend_methodology(
        product_type=body.product_type,
        entry_scenario=body.entry_scenario,
        target_price_usd=body.target_price_usd,
        is_bulky=body.is_bulky,
        site=body.site,
        keyword=body.keyword,
    )


@router.post("/evaluate-card", summary="无 JSON 表单化执行单张 XP 卡校验（支持 26 张规则卡 + 2 张防雷清单卡）")
def evaluate_card(body: EvaluateCardRequest):
    try:
        return evs.evaluate_card(body.card_id, body.evidence)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
