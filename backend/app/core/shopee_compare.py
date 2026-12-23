# -*- coding: utf-8 -*-
"""Shopee 同款跨市场比价（调用已接 Sorftime shopee_product_search_from_name，解析成统一结构）。"""
from __future__ import annotations

import re
from statistics import median
from typing import Any, Dict, List, Optional

SHOPEE_SITES: Dict[str, Dict[str, Any]] = {
    "MY": {"label": "马来西亚 (MY)", "currency": "MYR", "symbol": "RM", "fx_to_usd": 0.23},
    "SG": {"label": "新加坡 (SG)", "currency": "SGD", "symbol": "S$", "fx_to_usd": 0.78},
    "TH": {"label": "泰国 (TH)", "currency": "THB", "symbol": "฿", "fx_to_usd": 0.029},
    "VN": {"label": "越南 (VN)", "currency": "VND", "symbol": "₫", "fx_to_usd": 0.000042},
    "ID": {"label": "印尼 (ID)", "currency": "IDR", "symbol": "Rp", "fx_to_usd": 0.000064},
    "PH": {"label": "菲律宾 (PH)", "currency": "PHP", "symbol": "₱", "fx_to_usd": 0.018},
    "TW": {"label": "台湾 (TW)", "currency": "TWD", "symbol": "NT$", "fx_to_usd": 0.032},
    "BR": {"label": "巴西 (BR)", "currency": "BRL", "symbol": "R$", "fx_to_usd": 0.18},
}
DEFAULT_SHOPEE_SITE = "MY"
_TITLE_KEYS = ("title", "name", "product_name", "item_name", "goods_name")
_PRICE_KEYS = ("price", "price_min", "sale_price", "current_price", "priceDisplay", "price_text", "min_price")
_SALES_KEYS = ("sales", "sold", "monthly_sales", "sales_30d", "historical_sales", "sold_count", "sales_volume")
_URL_KEYS = ("url", "link", "product_url", "item_url", "itemUrl")
_SHOP_KEYS = ("shop_name", "shop", "seller", "store_name", "shopName")
_IMAGE_KEYS = ("image", "img", "image_url", "main_image", "photo")


def normalize_site(site: Any) -> str:
    s = str(site or DEFAULT_SHOPEE_SITE).strip().upper()
    return s if s in SHOPEE_SITES else DEFAULT_SHOPEE_SITE


def _f(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v else None
    s = str(v).strip().replace(",", "")
    m = re.search(r"\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group())
    except ValueError:
        return None


def _walk_dicts(obj: Any, depth: int = 0) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if depth > 6:
        return out
    if isinstance(obj, dict):
        out.append(obj)
        for v in obj.values():
            out.extend(_walk_dicts(v, depth + 1))
    elif isinstance(obj, list):
        for v in obj[:200]:
            out.extend(_walk_dicts(v, depth + 1))
    return out


def _first(d: Dict[str, Any], keys: tuple) -> Any:
    for k in keys:
        if d.get(k) not in (None, "", [], {}):
            return d[k]
    return None


def extract_items(payload: Any, site: str = DEFAULT_SHOPEE_SITE) -> List[Dict[str, Any]]:
    if isinstance(payload, str):
        try:
            import json
            payload = json.loads(payload)
        except Exception:
            return []
    cfg = SHOPEE_SITES[normalize_site(site)]
    out: List[Dict[str, Any]] = []
    seen = set()
    for d in _walk_dicts(payload):
        title = _first(d, _TITLE_KEYS)
        price = _f(_first(d, _PRICE_KEYS))
        if not title or price is None or price <= 0:
            continue
        title_s = str(title).strip()
        url = str(_first(d, _URL_KEYS) or "").strip()
        key = url or f"{title_s[:60]}|{price}"
        if key in seen:
            continue
        seen.add(key)
        shop = _first(d, _SHOP_KEYS)
        sales = _f(_first(d, _SALES_KEYS))
        image = str(_first(d, _IMAGE_KEYS) or "").strip() or None
        out.append({
            "title": title_s[:160],
            "price_local": round(price, 2),
            "currency": cfg["currency"],
            "currency_symbol": cfg["symbol"],
            "price_usd": round(price * cfg["fx_to_usd"], 2),
            "sales": sales,
            "shop_name": str(shop).strip()[:80] if isinstance(shop, str) and shop.strip() else None,
            "url": url or None,
            "image": image,
        })
        if len(out) >= 40:
            break
    return out


def compare(payload: Any, keyword: str = "", shopee_site: str = DEFAULT_SHOPEE_SITE, *,
            target_price_usd: Optional[float] = None, target_price_local: Optional[float] = None,
            target_currency: str = "") -> Dict[str, Any]:
    site = normalize_site(shopee_site)
    cfg = SHOPEE_SITES[site]
    items = extract_items(payload, site)
    usd_prices = [x["price_usd"] for x in items if x.get("price_usd")]
    median_usd = round(median(usd_prices), 2) if usd_prices else None
    median_local = round(median([x["price_local"] for x in items]), 2) if items else None
    gap_pct = None
    if target_price_usd and median_usd and target_price_usd > 0:
        gap_pct = round((median_usd - target_price_usd) / target_price_usd * 100, 1)
    note = ("Shopee 为东南亚/台湾/巴西市场参照，不等于目标站售价；同一 1688 货在不同市场的定价差异可用于评估溢价空间与价格带。"
            if items else "未从 Shopee 返回中识别到可用同款商品")
    return {
        "ok": bool(items),
        "keyword": keyword,
        "shopee_site": site,
        "shopee_site_label": cfg["label"],
        "currency": cfg["currency"],
        "count": len(items),
        "median_price_local": median_local,
        "median_price_usd": median_usd,
        "target_price_usd": target_price_usd,
        "target_currency": target_currency,
        "target_price_local": target_price_local,
        "price_gap_pct": gap_pct,
        "items": items[:20],
        "note": note,
    }


def to_markdown(result: Optional[Dict[str, Any]]) -> List[str]:
    if not result:
        return []
    L = ["## Shopee 同款比价（跨市场参照）", ""]
    if not result.get("ok"):
        L += [f"未取到可用 Shopee 同款：{result.get('error') or result.get('note') or '数据源未返回数据'}", ""]
        return L
    L.append(f"站点：{result.get('shopee_site_label')} ｜ 命中 {result.get('count')} 条同款 ｜ "
             f"中位价 {result.get('currency')} {result.get('median_price_local')}（约 ${result.get('median_price_usd')}）")
    if result.get("price_gap_pct") is not None:
        L.append(f"相对目标站参考售价 ${result.get('target_price_usd')}，Shopee 中位价差异 {result['price_gap_pct']:+.1f}%。")
    L.append("")
    L += ["| 商品 | 价格（本币） | 约合 USD | 销量 | 店铺 |", "|---|---|---|---|---|"]
    for it in (result.get("items") or [])[:8]:
        title = str(it.get("title") or "—").replace("|", "／")[:60]
        L.append(f"| {title} | {it.get('currency_symbol')}{it.get('price_local')} | ${it.get('price_usd')} | "
                 f"{it.get('sales') if it.get('sales') is not None else '—'} | {str(it.get('shop_name') or '—')[:20]} |")
    L += ["", f"> {result.get('note') or ''}", ""]
    return L
