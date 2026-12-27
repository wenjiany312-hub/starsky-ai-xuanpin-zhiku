# -*- coding: utf-8 -*-
"""选品灵感雷达编排服务：双轨拉取（免费采集轨 + 已接 MCP 增强轨）、30 天本地快照落盘与加工台参数直通。"""
from __future__ import annotations

import asyncio
import datetime
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.core.connectors import available_radar_mcp, connector_label, connector_registry
from app.core.jsonio import read_json, write_json
from app.core.logger import logger
from app.core.radar_catalog import (
    FX_TO_USD_HINT,
    SUPPORTED_SITES,
    calc_cost_tier,
    classify_radar_signal_tag,
    get_site_catalog,
    is_clean_product_signal,
    make_signal_id,
    normalize_signal_keywords,
    normalize_site,
)
from app.core.radar_collectors import collect_first_track, load_radar_skills

RADAR_DIR = settings.STORAGE_DIR / "radar"


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def build_workbench_params(item: Dict[str, Any]) -> Dict[str, str]:
    """将一张灵感雷达卡或日历风暴候选卡安全转换为跳往 /new（选品加工台）的查询参数。

    保护规则：
    1. 泛价格带（如 ¥2400-¥5800、$18-$45）绝不填入美元售价框 sale，只写进顶部 source_note 横幅；
       只有存在单品实测价 unit_price_exact 时才按站点汇率折算为 USD 填入 sale。
    2. 保留 JP/DE 本土买家用词 keyword_market 作为主搜索词 kw，同时附带 keyword_en 与 keyword_zh。
    """
    site = normalize_site(str(item.get("site") or "US"))
    cfg = get_site_catalog(site)
    kw_market = str(item.get("keyword_market") or "").strip()
    kw_en = str(item.get("keyword_en") or "").strip()
    kw_zh = str(item.get("keyword_zh") or "").strip()
    title = str(item.get("title_zh") or kw_zh or kw_market or kw_en or "选品候选").strip()
    pack = str(item.get("recommended_pack_id") or "starsky-s1-quick").strip()
    plat = str(item.get("platform_label") or "灵感雷达").strip()

    metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
    price_hint = str(metrics.get("price_hint") or cfg["default_price_band"]).strip()
    note_parts = [f"来源：{cfg['label']} · {plat}"]
    if metrics.get("aba_rank"):
        note_parts.append(f"ABA #{metrics['aba_rank']}")
    if price_hint and not metrics.get("unit_price_exact"):
        note_parts.append(f"站点参考价带 {price_hint}")

    params: Dict[str, str] = {
        "market": site,
        "title": title[:80],
        "pack": pack,
        "source_note": " ｜ ".join(note_parts),
    }
    if kw_market:
        params["kw"] = kw_market
    elif kw_en and site not in ("JP", "DE"):
        params["kw"] = kw_en
    if kw_en:
        params["kw_en"] = kw_en
    if kw_zh:
        params["kw_zh"] = kw_zh

    exact = metrics.get("unit_price_exact")
    if isinstance(exact, (int, float)) and not isinstance(exact, bool) and exact > 0:
        cur = str(metrics.get("currency") or cfg["currency"]).upper()
        if cur in FX_TO_USD_HINT:
            usd = round(float(exact) * FX_TO_USD_HINT[cur], 2)
            params["source_note"] += f" ｜ 单件 {cur} {exact:g}"
            if 1.0 <= usd <= 2000.0:
                params["sale"] = str(usd)
                if cur != "USD":
                    params["source_note"] += f"（参考汇率折合 ${usd:.2f}，请核对）"
    return params


def _extract_mcp_rows(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, str):
        s = data.strip()
        if s.startswith(("{", "[")):
            try:
                data = json.loads(s)
            except ValueError:
                return []
        else:
            return []
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for k in ("items", "products", "list", "results", "records", "candidates", "data"):
            val = data.get(k)
            if isinstance(val, list) and any(isinstance(x, dict) for x in val):
                return [x for x in val if isinstance(x, dict)]
            if isinstance(val, dict):
                nested = _extract_mcp_rows(val)
                if nested:
                    return nested
    return []


def _unit_price(row: Dict[str, Any], default_currency: str) -> tuple[Optional[float], str]:
    """仅识别单一售价。起售价、区间、无法确认的币种均不预填。"""
    raw = str(row.get("price") or row.get("sale_price") or "").strip()
    currency = str(row.get("currency") or row.get("currency_code") or default_currency).upper()
    symbols = {"£": "GBP", "€": "EUR", "¥": "JPY", "C$": "CAD", "A$": "AUD", "US$": "USD",
               "$": currency if currency in ("USD", "CAD", "AUD") else "USD"}
    for symbol, code in symbols.items():
        if raw.startswith(symbol) or raw.endswith(symbol):
            if code != currency:
                return None, currency
            raw = raw.removeprefix(symbol).removesuffix(symbol).strip()
            break
    if currency == "EUR" and re.fullmatch(r"\d+,\d{1,2}", raw):
        raw = raw.replace(",", ".")
    if currency not in FX_TO_USD_HINT or not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?", raw):
        return None, currency
    price = float(raw.replace(",", ""))
    return (price if 0 < price < float("inf") else None), currency


def _parse_mcp_items(site: str, cap: str, connector_id: str, raw_data: Any) -> List[Dict[str, Any]]:
    cfg = get_site_catalog(site)
    rows = _extract_mcp_rows(raw_data)
    out: List[Dict[str, Any]] = []
    label_prefix = f"{connector_label(connector_id)} · " + {
        "radar.potential_products": "近期爆发潜力款",
        "radar.tiktok_trending": "TikTok 热销实测",
        "radar.temu_trending": "Temu 热卖实测",
        "radar.walmart_trending": "Walmart 热卖实测",
    }.get(cap, cap)

    for row in rows[:12]:
        title = str(
            row.get("title") or row.get("product_name") or row.get("name")
            or row.get("goods_name") or row.get("asin_title") or ""
        ).strip()
        if not title or not is_clean_product_signal(title, site=site):
            continue
        asin = str(row.get("asin") or row.get("product_id") or row.get("goods_id") or "").strip()
        price_num, currency = _unit_price(row, cfg["currency"])
        sales_val = next((row[k] for k in ("monthly_sales", "month_sales", "sales_30d") if row.get(k) is not None), None)
        if sales_val is None and isinstance(row.get("sales"), dict):
            sales_val = row["sales"].get("units30d")
        norm = normalize_signal_keywords(title[:65], site=site, platform_id=cap)
        summary_bits = []
        if asin:
            summary_bits.append(f"ID/ASIN: {asin}")
        if price_num:
            summary_bits.append(f"售价 {currency} {price_num:g}")
        if sales_val is not None:
            summary_bits.append(f"近30天销量 {sales_val}")
        item = {
            "id": make_signal_id(site, f"{connector_id}:{cap}", asin or title),
            "site": site,
            "track": "mcp",
            "platform_id": cap,
            "platform_label": label_prefix,
            "title_zh": norm["title_zh"],
            "keyword_market": norm["keyword_market"],
            "keyword_en": norm["keyword_en"],
            "keyword_zh": norm["keyword_zh"],
            "summary": " ｜ ".join(summary_bits) if summary_bits else title[:120],
            "metrics": {
                "asin": asin or None,
                "currency": currency,
                "unit_price_exact": price_num,
                "price_hint": f"{currency} {price_num:g}" if price_num else cfg["default_price_band"],
                "monthly_sales": sales_val,
            },
            "source_url": str(row.get("url") or row.get("product_url") or (f"https://www.{cfg['amazon_domain']}/dp/{asin}" if asin.startswith("B0") else "")),
            "published_at": datetime.date.today().isoformat(),
            "recommended_pack_id": norm["recommended_pack_id"],
        }
        item["workbench_query"] = build_workbench_params(item)
        out.append(item)
        if len(out) >= 8:
            break
    return out


class RadarService:
    def get_catalog(self, site: str = "US") -> Dict[str, Any]:
        code = normalize_site(site)
        cfg = get_site_catalog(code)
        custom_skills = [s for s in load_radar_skills() if code in s.get("sites", [code])]
        skill_platforms = [
            {
                "id": f"skill:{s['id']}",
                "name": s["name"],
                "group": "social",
                "default_checked": False,
                "desc": s.get("description") or f"声明式采集插件 ({s['mode']})",
                "source": s["source"],
            }
            for s in custom_skills
        ]
        site_obj = dict(cfg)
        site_obj["platforms"] = list(cfg["platforms"]) + skill_platforms
        all_sites = [
            {
                "code": s,
                "label": get_site_catalog(s)["label"],
                "currency": get_site_catalog(s)["currency"],
                "symbol": get_site_catalog(s)["symbol"],
                "default_price_band": get_site_catalog(s)["default_price_band"],
            }
            for s in SUPPORTED_SITES
        ]
        default_checked = [p["id"] for p in site_obj["platforms"] if p.get("default_checked")]
        return {
            "sites": all_sites,
            "site": site_obj,
            "mcp_capabilities": available_radar_mcp(code, include_offline=True),
            "default_cost_tier": calc_cost_tier(len(default_checked), False),
        }

    def _site_dir(self, site: str) -> Path:
        return RADAR_DIR / normalize_site(site)

    def _attach_verifications(self, code: str, snap: Dict[str, Any]) -> Dict[str, Any]:
        """向后兼容地把本地已存在的证伪记录与轻量传播/意图标签左连接到快照卡片，不改写旧文件。"""
        from app.service.hotspot_verify_service import hotspot_verify_service
        by_sig = hotspot_verify_service.latest_by_signal(code)
        out = dict(snap)
        for bucket in ("aba_keywords", "product_signals", "mcp_items"):
            rows = []
            for raw in (snap.get(bucket) or []):
                if not isinstance(raw, dict):
                    continue
                item = dict(raw)
                if not item.get("signal_tag"):
                    item["signal_tag"] = classify_radar_signal_tag(
                        f"{item.get('title_zh') or ''} {item.get('summary') or ''}",
                        platform_id=str(item.get("platform_id") or ""),
                        track=str(item.get("track") or "free_skill"),
                    )
                ver = by_sig.get(str(item.get("id") or ""))
                if ver:
                    item["verification"] = ver
                rows.append(item)
            out[bucket] = rows
        return out

    def get_latest(self, site: str = "US") -> Dict[str, Any]:
        code = normalize_site(site)
        p = self._site_dir(code) / "latest.json"
        snap = read_json(p, default=None)
        if isinstance(snap, dict) and snap.get("site") == code:
            return self._attach_verifications(code, snap)
        return {
            "snapshot_id": None,
            "site": code,
            "fetched_at": None,
            "cost_tier": calc_cost_tier(0, False),
            "channel_statuses": [],
            "aba_keywords": [],
            "product_signals": [],
            "mcp_items": [],
        }

    def _prune_old_snapshots(self, site_dir: Path, keep_days: int = 30) -> None:
        cutoff = (datetime.date.today() - datetime.timedelta(days=keep_days)).isoformat()
        for f in site_dir.glob("20??-??-??.json"):
            if f.stem < cutoff:
                try:
                    f.unlink()
                except OSError:
                    pass

    async def fetch(
        self,
        site: str = "US",
        platforms: Optional[List[str]] = None,
        include_mcp: bool = False,
        mcp_keyword: str = "",
        focus_query: str = "",
    ) -> Dict[str, Any]:
        code = normalize_site(site)
        cfg = get_site_catalog(code)
        chosen = platforms if platforms is not None else [p["id"] for p in cfg["platforms"] if p.get("default_checked")]
        tier = calc_cost_tier(len(chosen), include_mcp=include_mcp)

        aba_keywords, product_signals, statuses = await collect_first_track(
            code, chosen, focus_query=focus_query
        )
        for item in aba_keywords:
            item["workbench_query"] = build_workbench_params(item)
        for item in product_signals:
            item["workbench_query"] = build_workbench_params(item)

        mcp_items: List[Dict[str, Any]] = []
        if include_mcp:
            online_caps = available_radar_mcp(code, include_offline=False)
            if not online_caps:
                statuses.append({"platform_id": "radar.offline", "platform_label": "MCP",
                                 "status": "offline", "count": 0, "message": "该站点没有可用的 MCP 增强来源"})
            seed_kw = (mcp_keyword or focus_query or "").strip()
            if not seed_kw:
                first_aba = next((x for x in aba_keywords if x.get("keyword_market")), None)
                seed_kw = (first_aba["keyword_market"] if first_aba else "organizer")

            async def _call_mcp_cap(cap_entry: Dict[str, Any]) -> None:
                cap = cap_entry["capability"]
                prefer = cap_entry["online_connectors"]
                res = await connector_registry.call(
                    cap,
                    {"keyword": seed_kw, "country": code},
                    prefer=prefer,
                    timeout=35,
                )
                if res.ok:
                    parsed = _parse_mcp_items(code, cap, res.connector or prefer[0], res.data)
                    # 西柚爆发榜为全站抽样，不接收类目关键词。仅在用户明确聚焦时过滤。
                    focus = (mcp_keyword or focus_query or "").casefold().split()
                    if focus and res.connector == "xydc" and cap == "radar.potential_products":
                        parsed = [item for item in parsed if any(
                            word in item["keyword_market"].casefold() for word in focus)]
                    mcp_items.extend(parsed)
                    statuses.append({
                        "platform_id": cap,
                        "platform_label": f"MCP · {cap_entry['label']}",
                        "status": "ok",
                        "count": len(parsed),
                        "message": (f"经 {connector_label(res.connector)} 拉取 {len(parsed)} 条实测商品"
                                    if parsed else f"{connector_label(res.connector)} 未筛得匹配的商品"),
                    })
                else:
                    statuses.append({
                        "platform_id": cap,
                        "platform_label": f"MCP · {cap_entry['label']}",
                        "status": "degraded",
                        "count": 0,
                        "message": (res.error or "调用未返回数据")[:120],
                    })

            await asyncio.gather(*(_call_mcp_cap(c) for c in online_caps))

        snapshot = {
            "snapshot_id": "RAD-" + uuid.uuid4().hex[:8].upper(),
            "site": code,
            "site_label": cfg["label"],
            "fetched_at": _now_iso(),
            "cost_tier": tier,
            "channel_statuses": statuses,
            "aba_keywords": aba_keywords,
            "product_signals": product_signals,
            "mcp_items": mcp_items,
        }
        sdir = self._site_dir(code)
        sdir.mkdir(parents=True, exist_ok=True)
        write_json(sdir / "latest.json", snapshot)
        write_json(sdir / f"{datetime.date.today().isoformat()}.json", snapshot)
        self._prune_old_snapshots(sdir)
        logger.info("灵感雷达刷新完成: site=%s aba=%s signals=%s mcp=%s", code, len(aba_keywords), len(product_signals), len(mcp_items))
        return snapshot


radar_service = RadarService()
