from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core import factory_score as factory_mod
from app.core import license as license_service
from app.core import shopee_compare
from app.core.connectors import connector_registry
from app.service.ali1688_archiver_service import ali1688_archiver_service

router = APIRouter(prefix="/supply", tags=["1688 供应链归档"])


class ArchiveRequest(BaseModel):
    url: str  # 1688 商品详情页链接


class FactoryScoreRequest(BaseModel):
    keyword: str = Field(..., min_length=1, max_length=80, description="中文商品词或 1688 搜索词")
    limit: int = Field(5, ge=1, le=20)
    target_batch: int = Field(300, ge=1, le=100000)
    enrich_top: bool = Field(True, description="是否对榜首 offer 调 1688_scraper 详情补全公司/起订/销量")


class ShopeeCompareRequest(BaseModel):
    keyword: str = Field(..., min_length=1, max_length=100, description="英文商品词")
    shopee_site: str = Field("MY", description="Shopee 站点：MY/SG/TH/VN/ID/PH/TW/BR")
    target_price_usd: float | None = Field(None, description="可选：目标站参考售价 USD，用于计算价差")


@router.post("/archive", summary="整品归档：抓取 1688 商品页，下载主图/详情长图/视频，生成中文报告 MD")
async def archive_product(req: ArchiveRequest):
    license_service.require_active("使用 1688 整品归档")
    result = await ali1688_archiver_service.archive_product(req.url)
    return result


@router.post("/login", summary="打开浏览器到 1688 登录页（人工登录，登录态持久保存）")
async def start_login():
    return await ali1688_archiver_service.start_login()


@router.get("/login-state", summary="检测当前 1688 登录态与风控状态")
async def login_state():
    return await ali1688_archiver_service.login_state()


@router.get("/archives", summary="列出已归档的 1688 商品档案")
async def list_archives():
    return ali1688_archiver_service.list_archives()


@router.get("/archives/{folder}/report", summary="读取指定归档的中文商品报告 MD 全文")
async def get_archive_report(folder: str):
    content = ali1688_archiver_service.get_report(folder)
    if content is None:
        raise HTTPException(status_code=404, detail="归档不存在或报告未生成")
    return {"folder": folder, "content": content}


@router.post("/factory-score", summary="1688 货源搜索 + 工厂配合度七维评分（页面信号初评，待厂家确认）")
async def factory_score(req: FactoryScoreRequest):
    license_service.require_active("使用 1688 工厂配合度评分")
    res = await connector_registry.call("supply.1688_search", {"keyword": req.keyword}, timeout=150)
    if not res.ok:
        return {"ok": False, "keyword": req.keyword, "error": res.error or "1688 货源搜索失败",
                "source": res.connector, "shortlist": []}
    result = factory_mod.score_shortlist(res.data, query=req.keyword, limit=req.limit,
                                        target_batch=req.target_batch)
    result["source"] = res.connector
    result["eid"] = None
    top = (result.get("shortlist") or [{}])[0] if result.get("shortlist") else {}
    oid = str(top.get("offer_id") or "").strip()
    if req.enrich_top and oid.isdigit() and connector_registry.available_capabilities().get("supply.1688_offer"):
        detail_res = await connector_registry.call("supply.1688_offer", {"offer_id": oid}, timeout=60)
        if detail_res.ok and isinstance(detail_res.data, dict):
            d = detail_res.data
            merged = {
                "title": top.get("title") or d.get("title") or req.keyword,
                "price_cny": factory_mod._f(d.get("min_price")) or top.get("price_cny"),
                "moq": factory_mod._f(d.get("begin_amount")) or top.get("moq"),
                "supplier": d.get("company") or top.get("supplier"),
                "company": d.get("company") or top.get("company"),
                "sales_30d": factory_mod._f(d.get("sale_num")) or top.get("sales_30d"),
                "url": top.get("url"), "offer_id": oid,
                "text": " ".join(str(x) for x in [top.get("title"), d.get("company"), d.get("title")] if x),
            }
            refined = factory_mod.score_offer(merged, median_price=result.get("median_price_cny"),
                                              target_batch=req.target_batch)
            top.update({**refined, "supplier": merged["supplier"] or top.get("supplier"),
                        "company": merged["company"] or top.get("company"), "price_cny": merged["price_cny"],
                        "moq": merged["moq"], "sales_30d": merged["sales_30d"]})
            result["shortlist"] = sorted(result.get("shortlist") or [], key=lambda x: -x.get("overall", 0))
            for i, item in enumerate(result["shortlist"], 1):
                item["rank"] = i
            result["detail_top"] = {"offer_id": oid, "company": d.get("company"),
                                    "min_price": d.get("min_price"), "begin_amount": d.get("begin_amount"),
                                    "sale_num": d.get("sale_num")}
    result["improvement_suggestions"] = factory_mod.improvement_suggestions(
        None, offers=factory_mod.extract_offers(res.data), category_hint=req.keyword)
    return result


@router.post("/shopee-compare", summary="Shopee 同款跨市场比价（Sorftime shopee_product_search_from_name）")
async def shopee_compare_api(req: ShopeeCompareRequest):
    license_service.require_active("使用 Shopee 跨市场比价")
    res = await connector_registry.call(
        "supply.shopee_search", {"keyword": req.keyword, "site": req.shopee_site.upper()}, timeout=60)
    if not res.ok:
        return {"ok": False, "keyword": req.keyword, "shopee_site": shopee_compare.normalize_site(req.shopee_site),
                "error": res.error or "Shopee 比价未返回数据", "items": [],
                "note": "请确认「数据源」页 Sorftime 已接入并在线"}
    out = shopee_compare.compare(res.data, keyword=req.keyword, shopee_site=req.shopee_site,
                                 target_price_usd=req.target_price_usd)
    out["source"] = res.connector
    return out
