# -*- coding: utf-8 -*-
"""P0-1 美国站逆向找品编排与持久化服务。

- 落盘：data_storage/reverse_discovery/{session_id}.json 与 index.json
- 额度护栏：单次运行主品 ASIN 限流 ≤3 个；无 MCP 或离线优雅降级，不编造数字。
- 零额度补录：支持更新单个候选的兼容矩阵/实测尺寸/移除测试/属性矩阵并即时重算。
"""
from __future__ import annotations

import datetime
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core import facts as facts_mod
from app.core import reverse_discovery as rd_mod
from app.core.config import settings
from app.core.connectors import connector_registry
from app.core.jsonio import read_json, write_json

REVERSE_DIR = settings.STORAGE_DIR / "reverse_discovery"
INDEX_PATH = REVERSE_DIR / "index.json"
MAX_ANCHOR_ASINS = 3


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _safe_id(sid: str) -> bool:
    return bool(re.fullmatch(r"REV-[0-9A-Za-z\-]{4,40}", sid or ""))


class ReverseDiscoveryService:
    def _index(self) -> List[Dict[str, Any]]:
        data = read_json(INDEX_PATH, default={}) or {}
        rows = data.get("items") if isinstance(data, dict) else None
        return [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else []

    def _save_index(self, items: List[Dict[str, Any]]) -> None:
        REVERSE_DIR.mkdir(parents=True, exist_ok=True)
        write_json(INDEX_PATH, {"items": items[:200], "updated_at": _now()})

    def _session_path(self, session_id: str) -> Path:
        return REVERSE_DIR / f"{session_id}.json"

    def _persist(self, doc: Dict[str, Any]) -> Dict[str, Any]:
        REVERSE_DIR.mkdir(parents=True, exist_ok=True)
        sid = doc["id"]
        write_json(self._session_path(sid), doc)
        brief = {
            "id": sid,
            "site": doc.get("site"),
            "branch": doc.get("branch"),
            "branch_label": doc.get("branch_label"),
            "task": (doc.get("input") or {}).get("task") or "",
            "state": doc.get("state"),
            "state_label": doc.get("state_label"),
            "reason": doc.get("reason"),
            "candidates_count": len(doc.get("candidates") or []),
            "created_at": doc.get("created_at"),
            "updated_at": doc.get("updated_at"),
        }
        rows = [x for x in self._index() if x.get("id") != sid]
        rows.insert(0, brief)
        self._save_index(rows)
        return doc

    def list_sessions(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self._index()[: max(1, min(limit, 200))]

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        if not _safe_id(session_id):
            return None
        doc = read_json(self._session_path(session_id), default=None)
        return doc if isinstance(doc, dict) else None

    async def _enrich_mcp(self, inp: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        merged = dict(inp)
        trace: List[Dict[str, Any]] = []
        site = str(merged.get("site") or "US").upper()
        branch = str(merged.get("branch") or "xp19_accessory").lower()
        anchors = [str(a).strip().upper() for a in (merged.get("anchor_asins") or []) if str(a).strip()][:MAX_ANCHOR_ASINS]
        merged["anchor_asins"] = anchors

        if site != "US":
            return merged, trace

        if branch == "xp19_accessory" and anchors:
            reviews = list(merged.get("anchor_reviews") or [])
            related = dict(merged.get("related_exposures") or {})
            for asin in anchors:
                if not any(r.get("anchor_asin") == asin or r.get("asin") == asin for r in reviews):
                    res_r = await connector_registry.call("market.asin_reviews", {"asin": asin, "country": "US"}, timeout=40)
                    trace.append({"capability": "market.asin_reviews", "asin": asin, "ok": res_r.ok, "connector": res_r.connector, "error": res_r.error})
                    if res_r.ok:
                        reviews.extend(facts_mod.parse_asin_reviews(res_r.data, res_r.connector or "", max_items=15, fallback_asin=asin))
                if asin not in related:
                    res_rel = await connector_registry.call("market.related_exposure", {"asin": asin, "country": "US"}, timeout=40)
                    trace.append({"capability": "market.related_exposure", "asin": asin, "ok": res_rel.ok, "connector": res_rel.connector, "error": res_rel.error})
                    if res_rel.ok:
                        related[asin] = facts_mod.parse_related_exposure(res_rel.data, res_rel.connector or "", max_items=15)
            merged["anchor_reviews"] = reviews
            merged["related_exposures"] = related

        elif branch == "xp21_spec_upgrade":
            # 若给了宽词/精确词但缺搜索量，尝试限流补采
            for term_key, vol_key, tr_key in (("broad_term", "broad_volume", "broad_trend_pct"),
                                              ("exact_term", "exact_volume", "exact_trend_pct")):
                term = str(merged.get(term_key) or "").strip()
                if term and merged.get(vol_key) is None:
                    res_t = await connector_registry.call("market.keyword_trend", {"keyword": term, "country": "US"}, timeout=40)
                    trace.append({"capability": "market.keyword_trend", "keyword": term, "ok": res_t.ok, "connector": res_t.connector, "error": res_t.error})
                    if res_t.ok:
                        parsed = facts_mod.parse_xydc_trend(res_t.data) if res_t.connector == "xydc" else facts_mod.parse_sif_trend(res_t.data)
                        if parsed.get("search_volume_weekly") is not None:
                            merged[vol_key] = parsed["search_volume_weekly"]
                        if parsed.get("search_volume_trend_pct") is not None:
                            merged[tr_key] = parsed["search_volume_trend_pct"]
            # 若给了主品 ASIN 但缺标注尺寸，尝试拉详情规格
            if anchors and not merged.get("dimension_evidence"):
                res_c = await connector_registry.call("market.asin_content", {"asin": anchors[0], "country": "US"}, timeout=35)
                trace.append({"capability": "market.asin_content", "asin": anchors[0], "ok": res_c.ok, "connector": res_c.connector, "error": res_c.error})
                if res_c.ok:
                    parsed_c = facts_mod.parse_asin_content(res_c.data, res_c.connector or "")
                    if parsed_c.get("labeled_dimensions"):
                        merged["dimension_evidence"] = [{
                            "item": f"{anchors[0]} 标注规格",
                            "labeled_size": parsed_c["labeled_dimensions"],
                            "measured_inner_size": "",
                            "unit": "",
                            "target_object_size": "",
                            "interference_note": "",
                        }]

        return merged, trace

    def _attach_workbench_queries(self, session_id: str, evaluated: Dict[str, Any], inp: Dict[str, Any]) -> Dict[str, Any]:
        anchors = ",".join(inp.get("anchor_asins") or [])
        branch = str(evaluated.get("branch") or "")
        for c in evaluated.get("candidates") or []:
            kw = str(inp.get("exact_term") or c.get("title") or "").strip()
            c["workbench_query"] = {
                "market": str(evaluated.get("site") or "US"),
                "pack": "six-gates",
                "title": str(c.get("title") or inp.get("task") or "逆向找品候选")[:80],
                "kw": kw[:80],
                "anchor_asins": anchors,
                "reverse_branch": branch,
                "compat_pending": "1" if c.get("compat_pending") else "0",
                "reverse_session_id": session_id,
                "source_note": f"逆向找品 · {evaluated.get('branch_label')} · {c.get('state_label')}",
            }
        return evaluated

    async def run(self, req: Dict[str, Any]) -> Dict[str, Any]:
        inp = dict(req or {})
        use_mcp = bool(inp.pop("use_mcp", True))
        skip_live = bool(inp.pop("skip_live_mcp", False))
        mcp_trace: List[Dict[str, Any]] = []
        if use_mcp and not skip_live:
            inp, mcp_trace = await self._enrich_mcp(inp)
        else:
            inp["anchor_asins"] = [str(a).strip().upper() for a in (inp.get("anchor_asins") or []) if str(a).strip()][:MAX_ANCHOR_ASINS]

        sid = "REV-" + uuid.uuid4().hex[:8].upper()
        evaluated = rd_mod.evaluate_reverse_branch(inp, observe_only=True)
        evaluated = self._attach_workbench_queries(sid, evaluated, inp)
        now = _now()
        doc = {
            "id": sid,
            "created_at": now,
            "updated_at": now,
            "input": inp,
            "mcp_trace": mcp_trace,
            **evaluated,
        }
        return self._persist(doc)

    def patch_item(self, session_id: str, cand_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
        """零额度人工补录（兼容矩阵/双列尺寸/移除测试/属性矩阵/参数化线索）并即时重算。"""
        doc = self.get_session(session_id)
        if not doc:
            raise ValueError(f"未找到逆向找品会话：{session_id}")
        inp = dict(doc.get("input") or {})
        for key in (
            "compatibility_specs", "sales_verified", "profit_verified",
            "components", "dimension_evidence", "samples",
            "enable_sales_prune", "monthly_sales_prune_max", "hints_override",
        ):
            if key in patch and patch[key] is not None:
                inp[key] = patch[key]
        evaluated = rd_mod.evaluate_reverse_branch(inp, observe_only=True)
        evaluated = self._attach_workbench_queries(session_id, evaluated, inp)
        updated = {
            **doc,
            **evaluated,
            "input": inp,
            "last_patched_cand_id": cand_id,
            "updated_at": _now(),
        }
        return self._persist(updated)


reverse_discovery_service = ReverseDiscoveryService()
