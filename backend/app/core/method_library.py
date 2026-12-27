# -*- coding: utf-8 -*-
"""第 4 批：可追溯方法库增量导入核心（纯计算，不执行任何导入代码）。

- 以现有五组 XP（method_lab.CARDS，VERSION 3.1）为底座；
- 内置可选复核规则卡以 local-1 登记为“待人工复核的参考规则”，
  口径清晰透明，后续自定义规则卡可通过增量导入补传；
- 导入只解析 JSON / YAML / CSV 数据，预览校验、版本去重、同版本内容冲突待审；
- 任何导入版本先进入待审，不自动替换当前启用版本，不自动改变主判；
- 支持审核通过/拒绝、启停、回滚到历史版本，所有动作与来源定位留痕。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from copy import deepcopy
from typing import Any, Dict, List, Optional, Tuple

import yaml

from app.core import method_lab

MAX_IMPORT_BYTES = 400_000
MAX_IMPORT_CARDS = 200
ALLOWED_IMPORT_EXTS = (".json", ".yaml", ".yml", ".csv")
_FORBIDDEN_KEYS = {"code", "script", "exec", "eval", "command", "shell", "entrypoint", "run", "hook"}
_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.\-]{1,63}$")
_VERSION_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.\-]{0,31}$")
_CORE_KEYS = {
    "method_id", "name", "version", "xp_group", "xp_ids", "rule", "applicability",
    "source_refs", "terms", "tags", "notes", "author", "grade", "verification_note",
    "extra",
}
_ALIASES = {"id": "method_id", "content": "rule", "condition": "applicability", "sources": "source_refs", "task_seeds": "terms"}


def _now(now: Any = None) -> str:
    from app.core.product_discovery import now_iso
    return now_iso(now)


def _listify(value: Any, *, split_commas: bool = True) -> List[str]:
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        out = [str(x).strip() for x in value if str(x).strip()]
    else:
        text = str(value).strip()
        if not text:
            return []
        if "|" in text:
            out = [x.strip() for x in text.split("|") if x.strip()]
        elif not split_commas:
            out = [text]
        else:
            out = [x.strip() for x in re.split(r"[,;，；\n\r]+", text) if x.strip()]
    return list(dict.fromkeys(out))


def _parse_source_refs(value: Any) -> Tuple[List[Dict[str, str]], List[str]]:
    errors: List[str] = []
    out: List[Dict[str, str]] = []
    if isinstance(value, str):
        parts = [p.strip() for p in re.split(r";+|\n+", value) if p.strip()]
        for part in parts:
            loc, _, quote = part.partition("|")
            if loc.strip():
                out.append({"locator": loc.strip()[:500], "quote": quote.strip()[:500], "date": "", "note": ""})
    elif isinstance(value, list):
        for entry in value:
            if isinstance(entry, str) and entry.strip():
                out.append({"locator": entry.strip()[:500], "quote": "", "date": "", "note": ""})
            elif isinstance(entry, dict):
                loc = str(entry.get("locator") or entry.get("source") or entry.get("ref") or "").strip()
                if loc:
                    out.append({
                        "locator": loc[:500],
                        "quote": str(entry.get("quote") or "")[:500],
                        "date": str(entry.get("date") or "")[:40],
                        "note": str(entry.get("note") or "")[:300],
                    })
    if not out:
        errors.append("缺少可追溯来源定位 source_refs")
    return out, errors


def normalize_card(raw: Dict[str, Any], *, origin: str = "import", verified: bool = False) -> Tuple[Optional[Dict[str, Any]], List[str], List[str]]:
    """规范化单张方法卡。返回 (card, errors, warnings)，永不执行任何字段内容。"""
    if not isinstance(raw, dict):
        return None, ["方法卡应为对象"], []
    errors: List[str] = []
    warnings: List[str] = []
    if any(str(k).strip().lower() in _FORBIDDEN_KEYS for k in raw):
        return None, ["方法卡包含脚本/可执行类字段，已拒绝导入"], []
    mapped: Dict[str, Any] = {}
    extra: Dict[str, Any] = {}
    for k, v in raw.items():
        key = _ALIASES.get(str(k).strip(), str(k).strip())
        if key in _CORE_KEYS:
            if key == "extra" and isinstance(v, dict):
                for ek, ev in v.items():
                    if str(ek).strip().lower() in _FORBIDDEN_KEYS:
                        return None, ["方法卡包含脚本/可执行类字段，已拒绝导入"], []
                extra.update(v)
            elif key != "extra":
                mapped[key] = v
        else:
            extra[key] = v
            warnings.append(f"未识别字段 {key} 已原样保存在 extra（不参与规则执行）")
    method_id = str(mapped.get("method_id") or "").strip().lower()
    if not _ID_RE.match(method_id):
        errors.append("method_id 需为 2–64 位字母/数字/下划线/点/连字符")
    name = str(mapped.get("name") or "").strip()
    if not name:
        errors.append("缺少方法名称 name")
    elif len(name) > 120:
        errors.append("name 超过 120 字")
    version = str(mapped.get("version") if mapped.get("version") is not None else "").strip()
    if not _VERSION_RE.match(version):
        errors.append("version 需为非空版本号（字母/数字/点/连字符，≤32 位）")
    xp_group = str(mapped.get("xp_group") or "").strip()
    if not xp_group:
        errors.append("缺少 xp_group（所属 XP 方法组）")
    elif len(xp_group) > 40:
        errors.append("xp_group 超过 40 字")
    rule = str(mapped.get("rule") or "").strip()
    if not rule:
        errors.append("缺少方法规则/要点 rule")
    elif len(rule) > 2000:
        errors.append("rule 超过 2000 字")
    source_refs, ref_errors = _parse_source_refs(mapped.get("source_refs"))
    errors.extend(ref_errors)
    if errors:
        return None, errors, warnings
    card: Dict[str, Any] = {
        "method_id": method_id,
        "name": name,
        "version": version,
        "xp_group": xp_group,
        "xp_ids": [x.upper() for x in _listify(mapped.get("xp_ids"), split_commas=True)],
        "rule": rule,
        "applicability": str(mapped.get("applicability") or "").strip()[:500],
        "source_refs": source_refs,
        "terms": _listify(mapped.get("terms"), split_commas=True),
        "tags": _listify(mapped.get("tags"), split_commas=True),
        "notes": str(mapped.get("notes") or "").strip()[:1000],
        "author": str(mapped.get("author") or "").strip()[:80],
        "grade": str(mapped.get("grade") or "").strip()[:20],
        "verification_note": str(mapped.get("verification_note") or "").strip()[:500],
    }
    if extra:
        card["extra"] = extra
    card["origin"] = origin
    card["verified"] = bool(verified)
    return card, [], warnings


def card_hash(card: Dict[str, Any]) -> str:
    payload = {k: v for k, v in card.items() if k not in ("origin", "verified")}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _version_key(version: str) -> Tuple[Any, ...]:
    parts = re.split(r"([0-9]+)", str(version or "").lower())
    return tuple(int(p) if p.isdigit() else p for p in parts)


def _new_method_entry(card: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "method_id": card["method_id"],
        "name": card["name"],
        "xp_group": card["xp_group"],
        "enabled": False,
        "active_version": None,
        "active_hash": None,
        "versions": [],
        "conflicts": [],
        "history": [],
    }


def _version_entry(card: Dict[str, Any], *, status: str, actor: str, now: Any, import_id: str = "", note: str = "") -> Dict[str, Any]:
    h = card_hash(card)
    return {
        "version": card["version"],
        "content_hash": h,
        "status": status,
        "ever_active": status == "active",
        "card": deepcopy(card),
        "origin": card.get("origin") or "import",
        "verified": bool(card.get("verified")),
        "imported_at": _now(now),
        "imported_by": actor,
        "import_id": import_id or None,
        "note": note,
    }


def _add_history(method: Dict[str, Any], action: str, actor: str, now: Any, *, version: str = "", content_hash: str = "", note: str = "", from_version: Optional[str] = None, to_version: Optional[str] = None, **extra: Any) -> None:
    method.setdefault("history", []).append({
        "at": _now(now),
        "action": action,
        "actor": actor or "local",
        "version": version,
        "content_hash": content_hash,
        "from_version": from_version,
        "to_version": to_version,
        "note": str(note or "")[:500],
        **extra,
    })
    if len(method["history"]) > 200:
        del method["history"][:-200]


def _known_cards() -> List[Dict[str, Any]]:
    """系统内置的 4 张可选规则复核卡，默认登记为待核实参考规则，不自动改判主结论。"""
    try:
        from app.core import discovery_cards
    except Exception:  # noqa: BLE001
        return []
    groups = {"XP-37": "offsite_evidence", "XP-07": "season", "XP-11": "design", "XP-29": "market"}
    out: List[Dict[str, Any]] = []
    for item in discovery_cards.BUILTINS:
        if item.get("id") in ("market", "cost", "design", "supplier", "trial"):
            continue
        xid = str(item.get("id") or "")
        out.append({
            "method_id": xid.lower(),
            "name": item.get("name") or xid,
            "version": item.get("version") or "local-1",
            "xp_group": groups.get(xid, "offsite_evidence"),
            "xp_ids": [xid],
            "rule": item.get("rule") or "",
            "applicability": "按已知卡原始说明与已知方法复核",
            "source_refs": [{
                "locator": str(item.get("source") or ""),
                "quote": "",
                "date": "2026-12-26",
                "note": "系统内置标准选品复核口径（保守参考规则，不自动改判主结论）",
            }],
            "terms": list(item.get("terms") or []),
            "grade": item.get("grade") or "",
            "tags": ["known_local_card"],
            "notes": "内置参考规则卡（未核实）；仅作参考与线索筛选，不自动改变主判",
            "verification_note": "口径为系统内置标准复核参考规则（未核实，需结合实盘样本复核，不自动改主判）",
        })
    return out


def _base_terms() -> Dict[str, List[str]]:
    try:
        from app.core import discovery_cards
        return {str(x.get("id")): list(x.get("terms") or []) for x in discovery_cards.BUILTINS if x.get("id") in ("market", "cost", "design", "supplier", "trial")}
    except Exception:  # noqa: BLE001
        return {}


def seed_state(now: Any = None) -> Dict[str, Any]:
    state: Dict[str, Any] = {"schema_version": 1, "methods": {}, "imports": [], "updated_at": _now(now)}
    terms = _base_terms()
    for key, name, xp, source, condition in method_lab.CARDS:
        raw = {
            "method_id": f"base-{key}",
            "name": name,
            "version": method_lab.VERSION,
            "xp_group": key,
            "xp_ids": [x if x.upper().startswith("XP-") else "XP-" + x for x in (part.strip() for part in xp.split("/")) if x],
            "rule": f"{name}：{condition}",
            "applicability": condition,
            "source_refs": [
                {"locator": source, "note": f"第三批内置方法 VERSION {method_lab.VERSION}"},
                {"locator": "backend/app/core/method_lab.py::CARDS", "note": "现有五组 XP 底座"},
            ],
            "terms": terms.get(key, []),
            "notes": "本地检索词仅作任务建议，不是资料原文或放行阈值" if terms.get(key) else "现有五组 XP 底座",
            "grade": "内置",
            "tags": ["builtin", "base-five-xp"],
        }
        card, errors, _ = normalize_card(raw, origin="builtin", verified=True)
        if errors or not card:
            continue
        entry = _new_method_entry(card)
        ver = _version_entry(card, status="active", actor="system", now=now, note="内置底座初始化")
        entry["versions"].append(ver)
        entry["active_version"] = card["version"]
        entry["active_hash"] = ver["content_hash"]
        entry["enabled"] = True
        _add_history(entry, "seed", "system", now, version=card["version"], content_hash=ver["content_hash"], note="内置底座初始化")
        state["methods"][card["method_id"]] = entry
    for raw in _known_cards():
        card, errors, _ = normalize_card(raw, origin="known_local_card", verified=False)
        if errors or not card:
            continue
        entry = _new_method_entry(card)
        ver = _version_entry(card, status="active", actor="system", now=now, note="工作区已知卡登记（未核实）")
        entry["versions"].append(ver)
        entry["active_version"] = card["version"]
        entry["active_hash"] = ver["content_hash"]
        entry["enabled"] = True
        _add_history(entry, "seed_known", "system", now, version=card["version"], content_hash=ver["content_hash"], note="内置可选复核规则卡初始化（未核实，不自动改主判）")
        state["methods"][card["method_id"]] = entry
    return state


def parse_method_import_text(text: str, filename: str = "methods.json") -> List[Dict[str, Any]]:
    """安全解析方法卡数据文件；不执行脚本/宏，仅支持 JSON / YAML / CSV。"""
    if not isinstance(text, str):
        raise ValueError("导入内容必须是文本")
    raw_bytes = text.encode("utf-8", errors="replace")
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise ValueError(f"方法卡导入超过 {MAX_IMPORT_BYTES // 1000}KB 上限")
    if "\x00" in text or text.startswith("#!"):
        raise ValueError("方法卡内容疑似二进制或脚本，已拒绝")
    name = str(filename or "methods.json").strip().replace("\\", "/").split("/")[-1]
    if not name or name in (".", ".."):
        raise ValueError("文件名不合法")
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED_IMPORT_EXTS:
        raise ValueError(f"方法卡仅支持 {', '.join(ALLOWED_IMPORT_EXTS)} 数据文件，不执行脚本/宏")
    if ext == ".json":
        try:
            payload = json.loads(text.lstrip("\ufeff"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON 解析失败：{exc.msg}") from exc
    elif ext in (".yaml", ".yml"):
        try:
            payload = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ValueError(f"YAML 解析失败：{str(exc)[:80]}") from exc
    else:
        try:
            reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
            if not reader.fieldnames:
                raise ValueError("CSV 缺少表头")
            payload = []
            for row in reader:
                if not any(str(v or "").strip() for v in row.values()):
                    continue
                item = {str(k).strip(): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k is not None}
                if item.get("xp_ids"):
                    item["xp_ids"] = [x for x in re.split(r"[/;；,，]+", item["xp_ids"]) if x.strip()]
                if item.get("terms"):
                    item["terms"] = _listify(item["terms"], split_commas=True)
                if item.get("tags"):
                    item["tags"] = _listify(item["tags"], split_commas=True)
                payload.append(item)
        except csv.Error as exc:
            raise ValueError(f"CSV 解析失败：{exc}") from exc
    if isinstance(payload, dict):
        for key in ("methods", "cards", "methods_incremental", "items"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
        else:
            payload = [payload]
    if not isinstance(payload, list):
        raise ValueError("方法卡导入顶层应为数组或含 methods/cards 数组的对象")
    if len(payload) > MAX_IMPORT_CARDS:
        raise ValueError(f"单次方法卡导入超过 {MAX_IMPORT_CARDS} 张上限")
    if not payload:
        raise ValueError("未找到可导入的方法卡")
    return [x for x in payload if isinstance(x, dict)]


def _preview_item(state: Dict[str, Any], idx: int, raw: Dict[str, Any]) -> Dict[str, Any]:
    card, errors, warnings = normalize_card(raw, origin="import", verified=False)
    item: Dict[str, Any] = {"index": idx, "classification": "invalid", "errors": errors, "warnings": warnings, "raw_keys": sorted(raw.keys()) if isinstance(raw, dict) else []}
    if errors or not card:
        return item
    h = card_hash(card)
    mid = card["method_id"]
    method = state["methods"].get(mid)
    item.update({
        "method_id": mid,
        "name": card["name"],
        "version": card["version"],
        "xp_group": card["xp_group"],
        "content_hash": h,
        "source_refs": card["source_refs"],
        "card": card,
    })
    if not method:
        item["classification"] = "new_method"
        item["reason"] = "新方法，导入后进入待审，不自动启用"
        return item
    versions = method.get("versions") or []
    same_version = [v for v in versions if v.get("version") == card["version"]]
    if any(v.get("content_hash") == h for v in same_version):
        item["classification"] = "duplicate"
        item["reason"] = "同方法同版本同内容，版本去重跳过"
        item["existing_status"] = same_version[0].get("status") if same_version else None
        return item
    if any(v.get("content_hash") == h for v in versions):
        same_content = next(v for v in versions if v.get("content_hash") == h)
        item["classification"] = "duplicate"
        item["reason"] = f"与已有版本 {same_content.get('version')} 内容相同，版本去重跳过"
        item["existing_status"] = same_content.get("status")
        return item
    if same_version:
        existing = same_version[0]
        item["classification"] = "conflict"
        item["reason"] = "同方法同版本但内容/来源不一致，进入冲突待审，不改当前版本"
        item["conflict"] = {
            "version": card["version"],
            "existing_hash": existing.get("content_hash"),
            "proposed_hash": h,
            "existing_status": existing.get("status"),
            "existing_source_refs": (existing.get("card") or {}).get("source_refs") or [],
            "proposed_source_refs": card.get("source_refs") or [],
        }
        return item
    item["classification"] = "version_update"
    active_ver = method.get("active_version")
    if active_ver and _version_key(card["version"]) < _version_key(active_ver):
        item["warnings"].append(f"版本号 {card['version']} 低于当前启用版本 {active_ver}，批准前需人工确认")
        item["reason"] = "同方法新版本（低于当前启用版本，需人工审核），导入后待审"
    elif active_ver:
        item["reason"] = f"同方法新版本（当前启用 {active_ver}），导入后待审，不自动替换"
    else:
        item["reason"] = "同方法新版本（当前无启用版本），导入后待审"
    return item


def preview_cards(state: Dict[str, Any], raw_docs: List[Dict[str, Any]]) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    seen_version: Dict[Tuple[str, str], str] = {}
    for i, raw in enumerate(raw_docs, 1):
        item = _preview_item(state, i, raw)
        if item["classification"] not in ("invalid",):
            key = (str(item.get("method_id")), str(item.get("version")))
            h = str(item.get("content_hash"))
            if key in seen_version:
                if seen_version[key] == h:
                    item["classification"] = "duplicate"
                    item["reason"] = "本批次内同方法同版本同内容重复，版本去重跳过"
                    item.pop("conflict", None)
                else:
                    item["classification"] = "conflict"
                    item["reason"] = "本批次内同方法同版本但内容不一致，进入冲突待审"
                    item["conflict"] = {
                        "version": item.get("version"),
                        "existing_hash": seen_version[key],
                        "proposed_hash": h,
                        "existing_status": "batch_proposed",
                        "existing_source_refs": [],
                        "proposed_source_refs": item.get("source_refs") or [],
                    }
            else:
                seen_version[key] = h
        items.append(item)
    counts = {k: 0 for k in ("new_method", "version_update", "duplicate", "conflict", "invalid")}
    for it in items:
        counts[it["classification"]] = counts.get(it["classification"], 0) + 1
    return {
        "items": items,
        "summary": {"total": len(items), **counts},
        "can_commit": counts["new_method"] + counts["version_update"] + counts["conflict"] > 0,
        "note": "预览只校验不落盘；提交后新增/新版本均进入待审，冲突进入冲突待审，均不自动启用或改主判。",
    }


def commit_cards(
    state: Dict[str, Any],
    raw_docs: List[Dict[str, Any]],
    *,
    import_id: str,
    actor: str = "local",
    note: str = "",
    now: Any = None,
    filename: str = "",
) -> Dict[str, Any]:
    preview = preview_cards(state, raw_docs)
    applied: List[Dict[str, Any]] = []
    counts = {"imported_pending_review": 0, "conflict_pending": 0, "duplicate_skipped": 0, "invalid_skipped": 0}
    for item in preview["items"]:
        # 逐张按当前状态重新判定，保证同批次同方法的后续卡识别为新版本而不是覆盖前一张。
        raw_idx = int(item.get("index") or 0) - 1
        if 0 <= raw_idx < len(raw_docs):
            item = _preview_item(state, item["index"], raw_docs[raw_idx])
        cls = item["classification"]
        if cls == "invalid":
            counts["invalid_skipped"] += 1
            applied.append({"index": item["index"], "classification": cls, "status": "rejected_invalid", "errors": item.get("errors") or []})
            continue
        if cls == "duplicate":
            counts["duplicate_skipped"] += 1
            applied.append({"index": item["index"], "classification": cls, "status": "skipped_duplicate", "method_id": item.get("method_id"), "version": item.get("version"), "content_hash": item.get("content_hash")})
            continue
        card = item["card"]
        mid = card["method_id"]
        h = item["content_hash"]
        if cls == "conflict":
            method = state["methods"][mid]
            key = (card["version"], h)
            existing_conflict = next((c for c in method.get("conflicts") or [] if c.get("version") == card["version"] and c.get("proposed_hash") == h and c.get("status") == "待审"), None)
            if not existing_conflict:
                method.setdefault("conflicts", []).append({
                    "id": "MCF-" + hashlib.sha256(f"{mid}|{card['version']}|{h}".encode()).hexdigest()[:10].upper(),
                    "method_id": mid,
                    "version": card["version"],
                    "existing_hash": (item.get("conflict") or {}).get("existing_hash"),
                    "proposed_hash": h,
                    "existing_source_refs": (item.get("conflict") or {}).get("existing_source_refs") or [],
                    "proposed_source_refs": card.get("source_refs") or [],
                    "proposed_card": deepcopy(card),
                    "reason": item.get("reason"),
                    "status": "待审",
                    "created_at": _now(now),
                    "created_by": actor,
                    "import_id": import_id,
                })
                _add_history(method, "conflict_imported", actor, now, version=card["version"], content_hash=h, note=note or "同版本内容冲突待审")
            counts["conflict_pending"] += 1
            applied.append({"index": item["index"], "classification": cls, "status": "conflict_pending", "method_id": mid, "version": card["version"], "content_hash": h})
            continue
        if cls == "new_method":
            method = _new_method_entry(card)
            state["methods"][mid] = method
            entry = _version_entry(card, status="pending_review", actor=actor, now=now, import_id=import_id, note=note)
            method["versions"].append(entry)
            _add_history(method, "import_new_method", actor, now, version=card["version"], content_hash=h, note=note or "增量导入新方法，待审")
            counts["imported_pending_review"] += 1
            applied.append({"index": item["index"], "classification": cls, "status": "imported_pending_review", "method_id": mid, "version": card["version"], "content_hash": h})
            continue
        if cls == "version_update":
            method = state["methods"][mid]
            entry = _version_entry(card, status="pending_review", actor=actor, now=now, import_id=import_id, note=note)
            method["versions"].append(entry)
            _add_history(method, "import_new_version", actor, now, version=card["version"], content_hash=h, note=note or "增量导入新版本，待审")
            counts["imported_pending_review"] += 1
            applied.append({"index": item["index"], "classification": cls, "status": "imported_pending_review", "method_id": mid, "version": card["version"], "content_hash": h})
    batch = {
        "import_id": import_id,
        "created_at": _now(now),
        "actor": actor or "local",
        "note": str(note or "")[:300],
        "filename": filename,
        "counts": counts,
        "preview_summary": preview["summary"],
        "items": applied,
    }
    state.setdefault("imports", []).insert(0, batch)
    if len(state["imports"]) > 100:
        del state["imports"][100:]
    state["updated_at"] = _now(now)
    return {"import": batch, "applied": applied, "summary": {**preview["summary"], **counts}}


def _find_method(state: Dict[str, Any], method_id: str) -> Dict[str, Any]:
    mid = str(method_id or "").strip().lower()
    method = state.get("methods", {}).get(mid)
    if not method:
        raise ValueError(f"未找到方法：{method_id}")
    return method


def review_version(
    state: Dict[str, Any],
    method_id: str,
    version: str,
    *,
    content_hash: Optional[str] = None,
    decision: str = "approve",
    actor: str = "local",
    note: str = "",
    now: Any = None,
) -> Dict[str, Any]:
    method = _find_method(state, method_id)
    if decision not in ("approve", "reject"):
        raise ValueError("decision 仅支持 approve 或 reject")
    entries = [v for v in method.get("versions") or [] if v.get("version") == version]
    if content_hash:
        entries = [v for v in entries if v.get("content_hash") == content_hash]
    pending = [v for v in entries if v.get("status") == "pending_review"]
    if not pending:
        raise ValueError("未找到该版本的待审记录（同版本内容冲突请在冲突待审中处理）")
    entry = pending[0]
    if decision == "approve":
        prev = next((v for v in method.get("versions") or [] if v.get("status") == "active"), None)
        prev_ver = method.get("active_version")
        if prev:
            prev["status"] = "superseded"
        entry["status"] = "active"
        entry["ever_active"] = True
        method["active_version"] = entry["version"]
        method["active_hash"] = entry["content_hash"]
        method["enabled"] = True
        _add_history(method, "approve_version", actor, now, version=entry["version"], content_hash=entry["content_hash"], from_version=prev_ver, to_version=entry["version"], note=note or "人工审核通过并启用")
    else:
        entry["status"] = "rejected"
        _add_history(method, "reject_version", actor, now, version=entry["version"], content_hash=entry["content_hash"], note=note or "人工审核拒绝")
    state["updated_at"] = _now(now)
    return method


def resolve_conflict(
    state: Dict[str, Any],
    method_id: str,
    version: str,
    proposed_hash: str,
    *,
    decision: str = "keep_existing",
    actor: str = "local",
    note: str = "",
    now: Any = None,
) -> Dict[str, Any]:
    method = _find_method(state, method_id)
    if decision not in ("accept_proposed", "keep_existing"):
        raise ValueError("decision 仅支持 accept_proposed 或 keep_existing")
    conflict = next((c for c in method.get("conflicts") or [] if c.get("version") == version and c.get("proposed_hash") == proposed_hash), None)
    if not conflict:
        raise ValueError("未找到该待审冲突")
    if conflict.get("status") != "待审":
        raise ValueError("该冲突已处理")
    now_s = _now(now)
    if decision == "accept_proposed":
        active = next((v for v in method.get("versions") or [] if v.get("status") == "active"), None)
        prev_ver = method.get("active_version")
        if active and active.get("version") == version:
            active["status"] = "superseded_conflict_review"
        card = conflict["proposed_card"]
        card["origin"] = card.get("origin") or "import"
        card["verified"] = False
        entry = _version_entry(card, status="active", actor=actor, now=now, import_id=conflict.get("import_id") or "", note=note or "冲突复核采纳新内容")
        entry["ever_active"] = True
        method["versions"].append(entry)
        method["active_version"] = entry["version"]
        method["active_hash"] = entry["content_hash"]
        method["enabled"] = True
        conflict["status"] = "已采纳新版本"
        _add_history(method, "resolve_conflict_accept_proposed", actor, now, version=version, content_hash=entry["content_hash"], from_version=prev_ver, to_version=version, note=note or "同版本冲突复核采纳新内容，旧版留档")
    else:
        conflict["status"] = "维持原版本"
        _add_history(method, "resolve_conflict_keep_existing", actor, now, version=version, content_hash=conflict.get("existing_hash") or "", note=note or "同版本冲突复核维持原版本")
    conflict["resolution"] = {"decision": decision, "actor": actor or "local", "note": str(note or "")[:500], "resolved_at": now_s}
    state["updated_at"] = now_s
    return method


def rollback_version(
    state: Dict[str, Any],
    method_id: str,
    to_version: str,
    *,
    to_hash: Optional[str] = None,
    actor: str = "local",
    note: str = "",
    now: Any = None,
) -> Dict[str, Any]:
    method = _find_method(state, method_id)
    target = None
    for v in method.get("versions") or []:
        if v.get("version") != to_version:
            continue
        if to_hash and v.get("content_hash") != to_hash:
            continue
        if not v.get("ever_active") or v.get("status") not in ("superseded", "superseded_conflict_review", "rolled_back", "active"):
            continue
        target = v
    if not target:
        raise ValueError("只能回滚到曾经启用过的历史版本")
    if target.get("status") == "active" and target.get("content_hash") == method.get("active_hash"):
        raise ValueError("目标版本已是当前启用版本")
    current = next((v for v in method.get("versions") or [] if v.get("status") == "active"), None)
    from_ver = method.get("active_version")
    if current:
        current["status"] = "rolled_back"
    target["status"] = "active"
    target["ever_active"] = True
    method["active_version"] = target["version"]
    method["active_hash"] = target["content_hash"]
    method["enabled"] = True
    _add_history(method, "rollback_version", actor, now, version=target["version"], content_hash=target["content_hash"], from_version=from_ver, to_version=target["version"], note=note or "回滚到历史启用版本")
    state["updated_at"] = _now(now)
    return method


def set_enabled(
    state: Dict[str, Any],
    method_id: str,
    enabled: bool,
    *,
    actor: str = "local",
    note: str = "",
    now: Any = None,
) -> Dict[str, Any]:
    method = _find_method(state, method_id)
    if enabled and not method.get("active_version"):
        raise ValueError("该方法没有已审核启用的版本，先在待审版本中审核通过")
    method["enabled"] = bool(enabled)
    _add_history(method, "enable" if enabled else "disable", actor, now, version=method.get("active_version") or "", content_hash=method.get("active_hash") or "", note=note or ("启用方法" if enabled else "停用方法"))
    state["updated_at"] = _now(now)
    return method


def active_entry(method: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not method or not method.get("active_hash"):
        return None
    return next((v for v in method.get("versions") or [] if v.get("content_hash") == method.get("active_hash") and v.get("status") == "active"), None)


def method_view(method: Dict[str, Any]) -> Dict[str, Any]:
    entry = active_entry(method)
    card = (entry or {}).get("card") or {}
    versions = []
    for v in method.get("versions") or []:
        c = v.get("card") or {}
        versions.append({
            "version": v.get("version"),
            "content_hash": v.get("content_hash"),
            "status": v.get("status"),
            "ever_active": bool(v.get("ever_active")),
            "origin": v.get("origin"),
            "verified": bool(v.get("verified")),
            "name": c.get("name"),
            "xp_group": c.get("xp_group"),
            "rule": c.get("rule"),
            "applicability": c.get("applicability"),
            "xp_ids": c.get("xp_ids") or [],
            "terms": c.get("terms") or [],
            "source_refs": c.get("source_refs") or [],
            "notes": c.get("notes") or "",
            "grade": c.get("grade") or "",
            "verification_note": c.get("verification_note") or "",
            "imported_at": v.get("imported_at"),
            "imported_by": v.get("imported_by"),
            "import_id": v.get("import_id"),
            "note": v.get("note") or "",
        })
    pending = [v for v in versions if v.get("status") == "pending_review"]
    return {
        "method_id": method.get("method_id"),
        "name": card.get("name") or method.get("name"),
        "xp_group": card.get("xp_group") or method.get("xp_group"),
        "xp_ids": card.get("xp_ids") or [],
        "enabled": bool(method.get("enabled")),
        "active_version": method.get("active_version"),
        "active_hash": method.get("active_hash"),
        "rule": card.get("rule") or "",
        "applicability": card.get("applicability") or "",
        "terms": card.get("terms") or [],
        "source_refs": card.get("source_refs") or [],
        "origin": entry.get("origin") if entry else None,
        "verified": bool(entry.get("verified")) if entry else False,
        "notes": card.get("notes") or "",
        "grade": card.get("grade") or "",
        "verification_note": card.get("verification_note") or "",
        "has_active": entry is not None,
        "pending_versions": pending,
        "pending_conflicts": [c for c in method.get("conflicts") or [] if c.get("status") == "待审"],
        "versions": versions,
        "conflicts": method.get("conflicts") or [],
        "history": method.get("history") or [],
    }


def state_summary(state: Dict[str, Any]) -> Dict[str, Any]:
    methods = [method_view(m) for m in state.get("methods", {}).values()]
    return {
        "methods": methods,
        "count": len(methods),
        "active_count": sum(1 for m in methods if m["has_active"] and m["enabled"]),
        "pending_count": sum(len(m["pending_versions"]) for m in methods),
        "conflict_count": sum(len(m["pending_conflicts"]) for m in methods),
        "imports": state.get("imports") or [],
        "updated_at": state.get("updated_at"),
        "rules_note": "方法库增量仅作线索筛选与解释推荐；未核实卡不自动改主判，证据支持也不等于执行放行。",
    }
