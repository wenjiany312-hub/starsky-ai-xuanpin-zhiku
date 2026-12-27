# -*- coding: utf-8 -*-
"""P0-2 站外热点证伪编排与持久化服务。

- 存储：data_storage/radar/verifications/{id}.json 与 index.json（只读兼容旧雷达快照，不破坏 latest.json）
- 额度保护：单次核验限流 ≤3 长尾精确词、≤3 直接竞品标价历史；无 MCP/离线自动降级为缺失字段并置 pending_verification，绝不编造数字。
- 手动留证补录：零 MCP 额度即时重算，保留完整操作时间与证据溯源。
"""
from __future__ import annotations

import datetime
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core import facts as facts_mod
from app.core import hotspot_verify as hv_mod
from app.core.config import settings
from app.core.connectors import connector_registry
from app.core.jsonio import read_json, write_json
from app.core.logger import logger
from app.service.radar_service import build_workbench_params, radar_service

VERIFY_DIR = settings.STORAGE_DIR / "radar" / "verifications"
INDEX_PATH = VERIFY_DIR / "index.json"
MAX_LONGTAILS = 3
MAX_PRICE_HISTORY_ASINS = 3


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _safe_id(vid: str) -> bool:
    return bool(re.fullmatch(r"VER-[0-9A-Za-z\-]{4,40}", vid or ""))


class HotspotVerifyService:
    def _index(self) -> List[Dict[str, Any]]:
        data = read_json(INDEX_PATH, default={}) or {}
        rows = data.get("items") if isinstance(data, dict) else None
        return [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else []

    def _save_index(self, items: List[Dict[str, Any]]) -> None:
        VERIFY_DIR.mkdir(parents=True, exist_ok=True)
        write_json(INDEX_PATH, {"items": items[:300], "updated_at": _now()})

    def _record_path(self, verification_id: str) -> Path:
        return VERIFY_DIR / f"{verification_id}.json"

    def _persist(self, record: Dict[str, Any]) -> Dict[str, Any]:
        VERIFY_DIR.mkdir(parents=True, exist_ok=True)
        vid = record["id"]
        write_json(self._record_path(vid), record)
        brief = {
            "id": vid,
            "signal_id": record.get("signal_id"),
            "site": record.get("site"),
            "platform": record.get("platform"),
            "title_zh": record.get("title_zh"),
            "keyword_exact": record.get("keyword_exact"),
            "state": record.get("state"),
            "state_label": record.get("state_label"),
            "reason": record.get("reason"),
            "can_enter_next_gate": record.get("can_enter_next_gate"),
            "falsified_hypothesis": record.get("falsified_hypothesis"),
            "updated_at": record.get("updated_at"),
            "created_at": record.get("created_at"),
        }
        rows = [x for x in self._index() if x.get("id") != vid]
        rows.insert(0, brief)
        self._save_index(rows)
        return record

    def list_verifications(self, site: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._index()
        if site:
            code = site.strip().upper()
            rows = [r for r in rows if str(r.get("site") or "US").upper() == code]
        return rows[: max(1, min(limit, 300))]

    def get_verification(self, verification_id: str) -> Optional[Dict[str, Any]]:
        if not _safe_id(verification_id):
            return None
        doc = read_json(self._record_path(verification_id), default=None)
        return doc if isinstance(doc, dict) else None

    def latest_by_signal(self, site: str = "US") -> Dict[str, Dict[str, Any]]:
        """返回 {signal_id: latest_brief}，供 radar_service.get_latest() 左连接。"""
        out: Dict[str, Dict[str, Any]] = {}
        for row in self.list_verifications(site=site, limit=300):
            sid = str(row.get("signal_id") or "").strip()
            if sid and sid not in out:
                out[sid] = row
        return out

    async def _enrich_onsite_mcp(
        self,
        *,
        site: str,
        kw_broad: str,
        kw_exact: str,
        onsite: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        """限流拉取 US 站核心/长尾词趋势、直接竞品、标价历史与可选 Google Trends。"""
        merged = dict(onsite or {})
        trace: List[Dict[str, Any]] = []
        if site != "US" or not kw_exact:
            return merged, trace

        # 1) 精确词趋势
        if merged.get("exact_volume_weekly") is None and merged.get("exact_volume_monthly") is None:
            res = await connector_registry.call("market.keyword_trend", {"keyword": kw_exact, "country": "US"}, timeout=45)
            trace.append({"capability": "market.keyword_trend", "keyword": kw_exact, "ok": res.ok, "connector": res.connector, "error": res.error})
            if res.ok:
                parsed = facts_mod.parse_xydc_trend(res.data) if res.connector == "xydc" else facts_mod.parse_sif_trend(res.data)
                if parsed.get("search_volume_weekly") is not None:
                    merged["exact_volume_weekly"] = parsed["search_volume_weekly"]
                if parsed.get("search_volume_trend_pct") is not None:
                    merged["exact_trend_pct"] = parsed["search_volume_trend_pct"]

        # 2) 父词宽词趋势（若与精确词不同）
        if kw_broad and kw_broad.lower() != kw_exact.lower() and merged.get("broad_volume_weekly") is None and merged.get("broad_volume_monthly") is None:
            res_b = await connector_registry.call("market.keyword_trend", {"keyword": kw_broad, "country": "US"}, timeout=45)
            trace.append({"capability": "market.keyword_trend", "keyword": kw_broad, "ok": res_b.ok, "connector": res_b.connector, "error": res_b.error})
            if res_b.ok:
                parsed_b = facts_mod.parse_xydc_trend(res_b.data) if res_b.connector == "xydc" else facts_mod.parse_sif_trend(res_b.data)
                if parsed_b.get("search_volume_weekly") is not None:
                    merged["broad_volume_weekly"] = parsed_b["search_volume_weekly"]
                if parsed_b.get("search_volume_trend_pct") is not None:
                    merged["broad_trend_pct"] = parsed_b["search_volume_trend_pct"]

        # 3) 同形态长尾精确词扩展（限≤3词）
        if not merged.get("longtails"):
            res_lt = await connector_registry.call("market.keyword_longtails", {"keyword": kw_exact, "country": "US"}, timeout=40)
            trace.append({"capability": "market.keyword_longtails", "keyword": kw_exact, "ok": res_lt.ok, "connector": res_lt.connector, "error": res_lt.error})
            if res_lt.ok:
                merged["longtails"] = facts_mod.parse_longtail_keywords(res_lt.data, res_lt.connector or "", limit=MAX_LONGTAILS)

        # 4) 竞争格局 + 直接竞品与新品双份额（利用 peer_metrics 零额外调用计算）
        if merged.get("top3_click_share") is None:
            res_c = await connector_registry.call("market.keyword_competition", {"keyword": kw_exact, "country": "US"}, timeout=60)
            trace.append({"capability": "market.keyword_competition", "keyword": kw_exact, "ok": res_c.ok, "connector": res_c.connector, "error": res_c.error})
            if res_c.ok:
                parsed_c = facts_mod.parse_sif_competition(res_c.data) if res_c.connector == "sif" else facts_mod.parse_xydc_competition(res_c.data)
                if parsed_c.get("top3_click_share") is not None:
                    merged["top3_click_share"] = parsed_c["top3_click_share"]

        if not merged.get("direct_competitors") and not merged.get("new_release_summary"):
            res_p = await connector_registry.call("market.product_search", {"keyword": kw_exact, "country": "US", "size": 50}, timeout=60)
            trace.append({"capability": "market.product_search", "keyword": kw_exact, "ok": res_p.ok, "connector": res_p.connector, "error": res_p.error})
            if res_p.ok:
                rows = facts_mod.screen_rows(res_p.data, res_p.connector or "")
                pm = facts_mod.peer_metrics(rows)
                merged["direct_competitors"] = rows[:10]
                if pm.get("new_release_has_age_data"):
                    merged["new_release_summary"] = {
                        "total_listings": pm.get("peer_sample_n"),
                        "new_180d_count": pm.get("new_180d_count"),
                        "new_180d_listing_share": pm.get("new_180d_listing_share"),
                        "new_180d_total_monthly_sales": pm.get("new_180d_sales_total"),
                        "new_180d_sales_share": pm.get("new_180d_sales_share"),
                        "new_90d_count": pm.get("new_90d_count"),
                        "new_90d_listing_share": pm.get("new_90d_listing_share"),
                        "new_90d_sales_share": pm.get("new_90d_sales_share"),
                        "new_180d_unique_brands": pm.get("new_180d_unique_brands"),
                        "amazon_retail_share": pm.get("amazon_retail_share"),
                        "amazon_retail_top_revenue_usd": pm.get("amazon_retail_top_revenue_usd"),
                        "denominator_name": f"{res_p.connector} 精确词头部样本（n={pm.get('peer_sample_n')}）",
                        "has_listed_age_days": True,
                    }
                elif rows:
                    merged["new_release_summary"] = {
                        "total_listings": len(rows),
                        "has_listed_age_days": False,
                        "denominator_name": f"{res_p.connector} 样本（缺上架日期）",
                    }
                # 若搜索样本含类目 node_id_path，单次补充类目 Top100 上架时间分布（避免 20 条头部样本样本量偏小）
                node_paths = [str(r.get("node_id_path") or "").strip() for r in rows if r.get("node_id_path")]
                if node_paths:
                    top_node = max(set(node_paths), key=node_paths.count)
                    res_nr = await connector_registry.call(
                        "market.category_new_releases",
                        {"nodeIdPath": top_node, "country": "US", "newProduct": 6},
                        timeout=35,
                    )
                    trace.append({
                        "capability": "market.category_new_releases",
                        "node_id_path": top_node,
                        "ok": res_nr.ok,
                        "connector": res_nr.connector,
                        "error": res_nr.error,
                    })
                    if res_nr.ok:
                        parsed_nr = facts_mod.parse_category_new_releases(res_nr.data, res_nr.connector or "")
                        if parsed_nr.get("ok"):
                            base_nr = dict(merged.get("new_release_summary") or {})
                            base_nr.update({
                                k: parsed_nr[k] for k in (
                                    "total_listings", "new_90d_count", "new_90d_listing_share",
                                    "new_90d_total_monthly_sales", "new_90d_sales_share",
                                    "new_180d_count", "new_180d_listing_share",
                                    "new_180d_total_monthly_sales", "new_180d_sales_share",
                                    "has_listed_age_days", "denominator_name",
                                ) if parsed_nr.get(k) is not None
                            })
                            merged["new_release_summary"] = base_nr

        # 5) 标价历史（限 ≤3 直接竞品 ASIN）
        comps = [c for c in (merged.get("direct_competitors") or []) if isinstance(c, dict) and c.get("asin")]
        for comp in comps[:MAX_PRICE_HISTORY_ASINS]:
            if comp.get("price_history_stable") is not None:
                continue
            res_ph = await connector_registry.call("market.asin_price_history", {"asin": comp["asin"], "country": "US"}, timeout=35)
            trace.append({"capability": "market.asin_price_history", "asin": comp["asin"], "ok": res_ph.ok, "connector": res_ph.connector, "error": res_ph.error})
            if res_ph.ok:
                ph = facts_mod.parse_price_history(res_ph.data, res_ph.connector or "")
                if ph.get("ok"):
                    comp["price_history_stable"] = ph["price_history_stable"]
                    comp["coupon_pct"] = ph["coupon_pct"]
                    comp["price_drop_pct"] = ph["price_drop_pct"]

        # 6) 可选 Google Trends（无权限/离线自动降级，不阻断）
        curve = dict(merged.get("curve") or {})
        if not curve.get("google_trend_direction"):
            try:
                res_gt = await connector_registry.call("market.google_trend", {"keyword": kw_exact, "country": "US"}, timeout=25)
                trace.append({"capability": "market.google_trend", "keyword": kw_exact, "ok": res_gt.ok, "connector": res_gt.connector, "error": res_gt.error})
                if res_gt.ok:
                    gt = facts_mod.parse_google_trend(res_gt.data)
                    if gt.get("ok"):
                        curve["google_trend_direction"] = gt["direction"]
                        curve["years_covered"] = max(int(curve.get("years_covered") or 0), int(gt.get("years_covered") or 0))
            except Exception as exc:  # noqa: BLE001
                logger.info("Google Trends 可选拉取跳过：%s", exc)
        if merged.get("exact_trend_pct") is not None and not curve.get("amazon_direction"):
            tr = float(merged["exact_trend_pct"])
            curve["amazon_direction"] = "up" if tr >= 5.0 else ("down" if tr <= -5.0 else "flat")
            curve.setdefault("region", "US")
            curve.setdefault("raw_curve_rerun", True)
            curve.setdefault("years_covered", 1)  # 无明确 2 年证据时默认 1 年基线，强制提醒
        if curve:
            merged["curve"] = curve
        return merged, trace

    def _find_radar_signal(self, site: str, signal_id: str) -> Optional[Dict[str, Any]]:
        snap = radar_service.get_latest(site)
        for bucket in ("aba_keywords", "product_signals", "mcp_items"):
            for item in snap.get(bucket) or []:
                if isinstance(item, dict) and item.get("id") == signal_id:
                    return item
        return None

    async def verify(self, req: Dict[str, Any]) -> Dict[str, Any]:
        site = str(req.get("site") or "US").strip().upper()
        signal_id = str(req.get("signal_id") or "").strip() or None
        sig = self._find_radar_signal(site, signal_id) if signal_id else None

        title_zh = str(req.get("title_zh") or (sig or {}).get("title_zh") or "").strip()
        platform = str(req.get("platform") or (sig or {}).get("platform_id") or "offsite").strip()
        kw_exact = str(req.get("keyword_exact") or (sig or {}).get("keyword_market") or (sig or {}).get("keyword_en") or "").strip()
        kw_broad = str(req.get("keyword_broad") or "").strip()
        if not kw_broad and kw_exact:
            parts = kw_exact.split()
            kw_broad = " ".join(parts[:2]) if len(parts) > 2 else kw_exact

        offsite = dict(req.get("offsite") or {})
        if sig and not offsite.get("posts"):
            offsite["posts"] = [{
                "post_id": sig.get("id"),
                "creator_id": sig.get("platform_id") or "radar",
                "url": sig.get("source_url") or "",
                "is_paid": False,
                "likes": int((sig.get("metrics") or {}).get("reddit_score") or 0),
                "views": 0,
                "buyer_intent_comments": 1 if sig.get("platform_id") == "reddit" else 0,
                "text": f"{sig.get('title_zh') or ''} {sig.get('summary') or ''}".strip(),
            }]

        onsite = dict(req.get("onsite") or {})
        mcp_trace: List[Dict[str, Any]] = []
        if req.get("use_mcp", True) and not req.get("skip_live_mcp"):
            onsite, mcp_trace = await self._enrich_onsite_mcp(
                site=site, kw_broad=kw_broad, kw_exact=kw_exact, onsite=onsite,
            )

        payload = {
            "site": site,
            "signal_id": signal_id,
            "platform": platform,
            "title_zh": title_zh or kw_exact or "站外热点候选",
            "keyword_broad": kw_broad,
            "keyword_exact": kw_exact,
            "synonyms": list(req.get("synonyms") or []),
            "offsite": offsite,
            "onsite": onsite,
            "manual_evidence": dict(req.get("manual_evidence") or {}),
            "hints_override": req.get("hints_override"),
        }
        evaluated = hv_mod.evaluate_hotspot(payload, observe_only=True)

        vid = "VER-" + uuid.uuid4().hex[:8].upper()
        wb_query = build_workbench_params({
            "site": site,
            "title_zh": payload["title_zh"],
            "keyword_market": kw_exact,
            "keyword_en": kw_exact,
            "keyword_zh": (sig or {}).get("keyword_zh") or "",
            "platform_label": f"站外热点证伪 · {evaluated['state_label']}",
            "recommended_pack_id": "six-gates",
            "metrics": (sig or {}).get("metrics") or {},
        })
        now = _now()
        record = {
            "id": vid,
            "created_at": now,
            "updated_at": now,
            "input": payload,
            "mcp_trace": mcp_trace,
            "workbench_query": wb_query,
            **evaluated,
        }
        return self._persist(record)

    def update_manual_evidence(
        self,
        verification_id: str,
        manual_evidence: Dict[str, Any],
        hints_override: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """人工留证补录：不调用任何外部 MCP，零额度即时重算。"""
        existing = self.get_verification(verification_id)
        if not existing:
            raise ValueError(f"未找到热点证伪记录：{verification_id}")
        inp = dict(existing.get("input") or {})
        merged_manual = {**(inp.get("manual_evidence") or {}), **(manual_evidence or {})}
        if isinstance((inp.get("manual_evidence") or {}).get("tags"), dict) and isinstance((manual_evidence or {}).get("tags"), dict):
            merged_manual["tags"] = {**inp["manual_evidence"]["tags"], **manual_evidence["tags"]}
        inp["manual_evidence"] = merged_manual
        if hints_override is not None:
            inp["hints_override"] = hints_override
        evaluated = hv_mod.evaluate_hotspot(inp, observe_only=True)
        updated = {
            **existing,
            **evaluated,
            "input": inp,
            "updated_at": _now(),
        }
        return self._persist(updated)


hotspot_verify_service = HotspotVerifyService()
