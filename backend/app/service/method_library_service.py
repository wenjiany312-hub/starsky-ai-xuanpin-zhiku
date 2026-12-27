# -*- coding: utf-8 -*-
"""可追溯方法库持久化服务：增量导入、预览、审核、冲突待审、启停与回滚。"""
from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from pydantic import ValidationError

from app.core import method_library as ml
from app.core.config import settings
from app.core.jsonio import lock_for, read_json, write_json

LIBRARY_DIR = settings.STORAGE_DIR / "method_library"
LIBRARY_PATH = LIBRARY_DIR / "library.json"
CARD_IDS = ("xp-37", "xp-07", "xp-11", "xp-29")


def _card_enabled(method: Dict[str, Any]) -> bool:
    # 导入的同名方法只提供说明，不能套用内置引擎或替换其来源。
    active = ml.active_entry(method) or {}
    return bool(method.get("enabled") and active.get("origin") == "known_local_card")


class MethodLibraryService:
    def _load(self) -> Dict[str, Any]:
        doc = read_json(LIBRARY_PATH, default=None)
        if not isinstance(doc, dict) or not isinstance(doc.get("methods"), dict):
            doc = ml.seed_state()
        return doc

    def _save(self, state: Dict[str, Any]) -> None:
        LIBRARY_PATH.parent.mkdir(parents=True, exist_ok=True)
        write_json(LIBRARY_PATH, state)

    def raw_state(self) -> Dict[str, Any]:
        """只读内部状态（供发现服务解释推荐时使用）。"""
        return self._load()

    def list_methods(self) -> Dict[str, Any]:
        state = self._load()
        return ml.state_summary(state)

    def get_method(self, method_id: str) -> Dict[str, Any]:
        state = self._load()
        method = state.get("methods", {}).get(str(method_id or "").strip().lower())
        if not method:
            raise FileNotFoundError(f"未找到方法：{method_id}")
        return ml.method_view(method)

    def preview_import(self, text: str, filename: str = "methods.json") -> Dict[str, Any]:
        state = self._load()
        docs = ml.parse_method_import_text(text, filename)
        return ml.preview_cards(state, docs)

    def commit_import(self, text: str, filename: str = "methods.json", actor: str = "local", note: str = "", now: Any = None) -> Dict[str, Any]:
        docs = ml.parse_method_import_text(text, filename)
        with lock_for(LIBRARY_PATH):
            state = self._load()
            import_id = "MLI-" + uuid.uuid4().hex[:8].upper()
            result = ml.commit_cards(state, docs, import_id=import_id, actor=actor or "local", note=note, now=now, filename=filename)
            state["updated_at"] = ml._now(now)
            self._save(state)
            result["summary_state"] = {
                "pending_count": sum(1 for m in state["methods"].values() for v in m.get("versions") or [] if v.get("status") == "pending_review"),
                "conflict_count": sum(1 for m in state["methods"].values() for c in m.get("conflicts") or [] if c.get("status") == "待审"),
            }
            return result

    def review(self, method_id: str, version: str, *, content_hash: Optional[str] = None, decision: str = "approve", actor: str = "local", note: str = "", now: Any = None) -> Dict[str, Any]:
        with lock_for(LIBRARY_PATH):
            state = self._load()
            method = ml.review_version(state, method_id, version, content_hash=content_hash, decision=decision, actor=actor, note=note, now=now)
            self._save(state)
            return ml.method_view(method)

    def resolve_conflict(self, method_id: str, version: str, proposed_hash: str, *, decision: str = "keep_existing", actor: str = "local", note: str = "", now: Any = None) -> Dict[str, Any]:
        with lock_for(LIBRARY_PATH):
            state = self._load()
            method = ml.resolve_conflict(state, method_id, version, proposed_hash, decision=decision, actor=actor, note=note, now=now)
            self._save(state)
            return ml.method_view(method)

    def rollback(self, method_id: str, to_version: str, *, to_hash: Optional[str] = None, actor: str = "local", note: str = "", now: Any = None) -> Dict[str, Any]:
        with lock_for(LIBRARY_PATH):
            state = self._load()
            method = ml.rollback_version(state, method_id, to_version, to_hash=to_hash, actor=actor, note=note, now=now)
            self._save(state)
            return ml.method_view(method)

    def set_enabled(self, method_id: str, enabled: bool, *, actor: str = "local", note: str = "", now: Any = None) -> Dict[str, Any]:
        with lock_for(LIBRARY_PATH):
            state = self._load()
            method = ml.set_enabled(state, method_id, bool(enabled), actor=actor, note=note, now=now)
            self._save(state)
            return ml.method_view(method)

    # ---------------- 四张核心规则卡可执行校验（可选入口，不自动改主判） ----------------

    def card_catalog(self) -> Dict[str, Any]:
        from app.core import discovery_cards as dc
        state = self._load()
        originals = ml.seed_state()["methods"]
        out: List[Dict[str, Any]] = []
        for mid in CARD_IDS:
            method = state.get("methods", {}).get(mid)
            if not method:
                continue
            view = ml.method_view(originals[mid])
            engine = dc.ENGINES.get(mid.upper())
            out.append({
                "method_id": mid,
                "xp_id": mid.upper(),
                "name": view["name"],
                "xp_group": view["xp_group"],
                "grade": view["grade"],
                "version": view["active_version"],
                "origin": view["origin"],
                "verified": view["verified"],
                "enabled": _card_enabled(method),
                "rule": view["rule"],
                "source_refs": view["source_refs"],
                "verification_note": view["verification_note"],
                "fields": list(engine.model_fields.keys()) if engine else [],
                "input_schema": engine.model_json_schema() if engine else None,
            })
        return {
            "cards": out,
            "count": len(out),
            "note": "仅执行 AI 选品智库内置标准选品规则的本地确定性复核；未核实、不自动放行、不改变主流程主判。",
        }

    def evaluate_card(self, method_id: str, evidence: Dict[str, Any], *, persist: bool = True, synthetic: bool = False, now: Any = None) -> Dict[str, Any]:
        mid = str(method_id or "").strip().lower()
        if mid not in CARD_IDS:
            raise FileNotFoundError(f"未找到可执行原卡规则：{method_id}")
        with lock_for(LIBRARY_PATH):
            return self._evaluate_locked(mid, evidence, persist, synthetic, now)

    def _evaluate_locked(self, mid, evidence, persist, synthetic, now):
        from app.core import discovery_cards as dc
        state = self._load()
        method = state.get("methods", {}).get(mid)
        if not method:
            raise FileNotFoundError(f"未找到可执行原卡规则：{mid}")
        engine = dc.ENGINES.get(mid.upper())
        if not engine:
            raise ValueError(f"该方法暂无本地可执行规则：{mid}")
        if not _card_enabled(method):
            raise ValueError("原卡已停用或已切换到导入版本")
        view = ml.method_view(ml.seed_state()["methods"][mid])
        try:
            model = engine.model_validate_json(json.dumps(evidence, ensure_ascii=False))
        except ValidationError as exc:
            details = []
            for err in exc.errors()[:6]:
                loc = ".".join(str(x) for x in (err.get("loc") or []))
                details.append((loc + "：" if loc else "") + str(err.get("msg") or "校验失败"))
            raise ValueError("原卡证据字段校验失败：" + "；".join(details)) from exc
        result = model.evaluate()
        details = {k: v for k, v in result.items() if k not in ("state", "reason")}
        record = {
            "evaluated_at": ml._now(now),
            "synthetic": synthetic,
            "method_id": mid,
            "xp_id": mid.upper(),
            "name": view["name"],
            "version": view.get("active_version"),
            "state": result.get("state"),
            "reason": result.get("reason"),
            "details": details,
            "source_refs": view.get("source_refs") or [],
            "input": model.model_dump(mode="json"),
            "execution_approved": False,
            "changes_main_judgment": False,
        }
        if persist:
            state.setdefault("card_evaluations", []).insert(0, record)
            if len(state["card_evaluations"]) > 200:
                del state["card_evaluations"][200:]
            state["updated_at"] = ml._now(now)
            self._save(state)
        return {
            **record,
            "result": result,
            "verified": bool(view.get("verified")),
            "origin": view.get("origin"),
            "grade": view.get("grade"),
            "verification_note": view.get("verification_note"),
            "note": "原卡规则仅作证据复核；未核实卡不自动改主判，任何结果都不代表执行放行。",
        }

    def card_report(self, method_id: Optional[str] = None, now: Any = None) -> Dict[str, Any]:
        catalog = self.card_catalog()["cards"]
        mid = str(method_id or "").strip().lower() or None
        if mid:
            catalog = [c for c in catalog if c["method_id"] == mid]
            if not catalog:
                raise FileNotFoundError(f"未找到可执行原卡规则：{method_id}")
        state = self._load()
        evaluations = [e for e in (state.get("card_evaluations") or []) if not mid or e.get("method_id") == mid]
        generated_at = ml._now(now)
        lines: List[str] = [
            "# 选品规则卡复核报告",
            f"> 生成时间：{generated_at} ｜ 卡数：{len(catalog)} ｜ 本地复核记录：{len(evaluations)}",
            "> 依据：AI 选品智库 V5.0 标准选品规则库（本地确定性复核口径）；所有结论仅作辅助核验，不自动改主判、不代表执行放行。",
            "",
            "## 原卡来源与边界",
        ]
        for card in catalog:
            refs = "；".join(f"{r.get('locator')}{('（' + r.get('note') + '）') if r.get('note') else ''}" for r in card.get("source_refs") or [])
            lines += [
                f"### {card['xp_id']} {card['name']}（{card['method_id']} · v{card.get('version') or '—'} · 等级 {card.get('grade') or '未标注'}）",
                f"- 来源定位：{refs or '—'}",
                f"- 规则要点：{card.get('rule') or '—'}",
                f"- 核实状态：{'已核实' if card.get('verified') else '未核实（仅参考，不自动改主判）'}",
                f"- 可执行字段：{('、'.join(card.get('fields') or [])) or '—'}",
            ]
        lines += ["", "## 本地复核记录"]
        if not evaluations:
            lines.append("- 暂无本地复核记录。可在方法库增量页或 POST /api/v1/method-library/cards/{method_id}/evaluate 执行原卡规则后重试。")
        else:
            lines += ["| 复核时间 | 卡片 | 结果状态 | 理由 | 关键明细 | 来源定位 |", "|---|---|---|---|---|---|"]
            for ev in evaluations:
                details = ev.get("details") or {}
                detail_text = "；".join(f"{k}={v if v is not None else '—'}" for k, v in details.items()) or "—"
                refs = "；".join(str(r.get("locator") or "") for r in ev.get("source_refs") or [])
                def cell(x: Any) -> str:
                    return str(x if x is not None else "—").replace("|", "/").replace("\n", " ")[:260]
                lines.append("| " + " | ".join(cell(x) for x in [
                    ev.get("evaluated_at"), str(ev.get("xp_id") or ev.get("method_id")) + ("（合成样例）" if ev.get("synthetic") else ""), ev.get("state"), ev.get("reason"), detail_text, refs,
                ]) + " |")
        lines += [
            "",
            "## 边界",
            "- 原卡规则只把显式证据映射为支持/证伪/待验证/分歧等观察结果；缺证列理由，不补猜数字。",
            "- 任何结果 execution_approved=false、changes_main_judgment=false；推荐类结果仅转 XP-37 同窗验证，不合并窗口，不因原卡等级直接放行。",
            "- 四张卡为内置保守复核参考规则；如需扩充团队自定义规则卡，可通过方法库增量导入预览校验后审核启用。",
            "",
        ]
        return {"generated_at": generated_at, "method_id": mid, "markdown": "\n".join(lines), "cards": catalog, "evaluations": evaluations}

    def explain_candidate(self, candidate: Dict[str, Any], task: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """按方法解释推荐：只解释来源与依据，不修改候选或主判。"""
        state = self._load()
        method_ids: List[str] = []
        if task:
            if task.get("method_id"):
                method_ids.append(str(task["method_id"]).lower())
            for tag in task.get("method_tags") or []:
                method_ids.append(str(tag).lower())
        for tag in candidate.get("method_tags") or []:
            method_ids.append(str(tag).lower())
        if candidate.get("method_id"):
            method_ids.append(str(candidate["method_id"]).lower())
        method_ids = [x for x in dict.fromkeys(method_ids) if x]
        recommendations: List[Dict[str, Any]] = []
        explanations: List[Dict[str, Any]] = []
        for mid in method_ids:
            method = state.get("methods", {}).get(mid)
            if not method:
                continue
            entry = ml.active_entry(method)
            if not entry:
                continue
            card = entry.get("card") or {}
            enabled = bool(method.get("enabled"))
            verified = bool(entry.get("verified"))
            item = {
                "method_id": mid,
                "name": card.get("name") or mid,
                "version": entry.get("version"),
                "content_hash": entry.get("content_hash"),
                "xp_group": card.get("xp_group"),
                "xp_ids": card.get("xp_ids") or [],
                "rule": card.get("rule") or "",
                "applicability": card.get("applicability") or "",
                "source_refs": card.get("source_refs") or [],
                "origin": entry.get("origin"),
                "verified": verified,
                "enabled": enabled,
                "changes_main_judgment": False,
                "reason": (
                    f"按{'已核实' if verified else '未核实'}方法「{card.get('name') or mid}」{entry.get('version')} 的检索词/分组作为线索参考，仅解释推荐依据，不改变主判"
                    if verified else
                    f"方法「{card.get('name') or mid}」{entry.get('version')} 尚未核实来源，仅作参考线索标注，不改变主判"
                ),
            }
            explanations.append(item)
            if enabled:
                recommendations.append(item)
        state_rank = {"evidence_supported": 4, "pending_verification": 3, "lead": 2, "evidence_conflict": 1, "window_falsified": 1, "hard_gate_paused": 1}
        return {
            "method_ids": method_ids,
            "recommendations": recommendations,
            "explanations": explanations,
            "recommended": bool(recommendations) and candidate.get("state") not in ("window_falsified", "hard_gate_paused", "evidence_conflict"),
            "state_rank": state_rank.get(candidate.get("state") or "", 0),
            "note": "方法库只解释推荐与筛线索，不自动改主判；未核实方法不构成放行依据。",
        }


method_library_service = MethodLibraryService()
