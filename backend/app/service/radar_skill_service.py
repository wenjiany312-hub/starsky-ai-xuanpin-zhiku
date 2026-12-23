# -*- coding: utf-8 -*-
"""采集插件插拔台：可视化新增/停用/启用/删除/试跑声明式 YAML radar_skills。

只允许 https 公网地址、不执行任何脚本；真正取数仍走 radar_collectors.execute_yaml_skill
（每一跳重定向都过公网 SSRF 校验）。用户插件存放在 config/local/radar_skills/，
启停状态存 data_storage/radar_skills_state.json，升级不覆盖、不进发布包。
"""
from __future__ import annotations

import datetime
import hashlib
import ipaddress
import re
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from app.core import radar_collectors as rc
from app.core.radar_catalog import SUPPORTED_SITES, normalize_site

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9\-_]{1,39}$")
_MODES = ("rss", "json_items")


def _public(skill: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: skill.get(k) for k in (
        "id", "name", "description", "mode", "url", "sites", "source", "enabled",
        "items_path", "title_field", "url_field",
    )}
    out["platform_id"] = f"skill:{skill.get('id')}"
    out["editable"] = skill.get("source") == "user"
    out["removable"] = skill.get("source") == "user"
    return out


def _validate_url(url: str) -> str:
    u = str(url or "").strip()
    if not u.lower().startswith("https://"):
        raise ValueError("采集插件地址只允许使用公网 https:// 地址（不支持 http / file / 内网）")
    if len(u) > 500 or any(ch.isspace() for ch in u):
        raise ValueError("采集插件地址不合法（不能包含空格或超过 500 字符）")
    parsed = urllib.parse.urlsplit(u)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("采集插件地址缺少域名")
    if parsed.username or parsed.password:
        raise ValueError("采集插件地址不允许内嵌用户名/密码")
    if parsed.port not in (None, 443):
        raise ValueError("采集插件地址只允许默认 443 端口")
    host = parsed.hostname.lower().rstrip(".")
    if host in ("localhost",) or host.endswith((".local", ".internal", ".lan", ".home", ".localhost")):
        raise ValueError("只能填公网域名，不能使用本机或局域网域名")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and (not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local
                           or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
        raise ValueError("只能填公网域名/IP，不能使用本机或内网地址")
    return u


def _normalize_sites(raw: Any) -> List[str]:
    if raw in (None, ""):
        return list(SUPPORTED_SITES)
    vals = raw if isinstance(raw, list) else re.split(r"[,，\s]+", str(raw))
    out = [normalize_site(str(x)) for x in vals if str(x).strip()]
    out = [x for x in dict.fromkeys(out) if x in SUPPORTED_SITES]
    if not out:
        raise ValueError(f"sites 至少选择一个站点（可选：{'、'.join(SUPPORTED_SITES)}）")
    return out


def _slug(raw: str, name: str = "") -> str:
    s = re.sub(r"[^a-z0-9\-_]+", "-", str(raw or "").lower()).strip("-_")
    if s and _ID_RE.match(s):
        return s
    seed = str(name or raw or "skill")
    return "custom-" + hashlib.md5(seed.encode("utf-8")).hexdigest()[:6]


def _find(skill_id: str, include_disabled: bool = True) -> Optional[Dict[str, Any]]:
    rows = rc.load_radar_skills(include_disabled=include_disabled)
    return next((x for x in rows if x.get("id") == skill_id), None)


def _write_state(disabled: set) -> None:
    from app.core.jsonio import write_json
    write_json(rc.SKILL_STATE_PATH, {"disabled": sorted(disabled),
                                     "updated_at": datetime.datetime.now().isoformat(timespec="seconds")})


def list_skills() -> List[Dict[str, Any]]:
    return [_public(s) for s in rc.load_radar_skills(include_disabled=True)]


def save_skill(payload: Dict[str, Any], overwrite: bool = False) -> Dict[str, Any]:
    name = str(payload.get("name") or "").strip()[:80]
    if not name:
        raise ValueError("请填写插件名称")
    sid = _slug(str(payload.get("id") or ""), name=name)
    current = rc.load_radar_skills(include_disabled=True)
    existing = next((s for s in current if s.get("id") == sid), None)
    if existing and existing.get("source") == "builtin":
        raise ValueError("内置采集插件不可覆盖；可在列表中停用，或换一个插件 ID 新增你的来源")
    if existing and existing.get("source") == "user" and not overwrite:
        raise ValueError(f"已存在同名用户插件：{sid}（可覆盖更新）")
    mode = str(payload.get("mode") or "rss").strip().lower()
    if mode not in _MODES:
        raise ValueError(f"不支持的采集模式：{mode}（仅支持 rss / json_items）")
    url = _validate_url(str(payload.get("url") or ""))
    sites = _normalize_sites(payload.get("sites"))
    doc: Dict[str, Any] = {
        "id": sid,
        "name": name,
        "description": str(payload.get("description") or "").strip()[:300],
        "mode": mode,
        "url": url,
        "sites": sites,
    }
    if mode == "json_items":
        doc["items_path"] = str(payload.get("items_path") or "items").strip()[:80] or "items"
        doc["title_field"] = str(payload.get("title_field") or "title").strip()[:40] or "title"
        doc["url_field"] = str(payload.get("url_field") or "url").strip()[:40] or "url"
    user_dir = Path(rc.USER_SKILLS_DIR)
    user_dir.mkdir(parents=True, exist_ok=True)
    path = user_dir / f"{sid}.yaml"
    if path.resolve().parent != user_dir.resolve():
        raise ValueError("插件 ID 不合法")
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    disabled = rc.skill_disabled_ids()
    if sid in disabled:
        disabled.discard(sid)
        _write_state(disabled)
    saved = _find(sid, include_disabled=True)
    if not saved:
        raise ValueError("插件保存后无法读取，请检查 YAML 内容")
    return _public(saved)


def toggle_skill(skill_id: str, enabled: bool) -> Dict[str, Any]:
    item = _find(skill_id, include_disabled=True)
    if not item:
        raise ValueError(f"未找到采集插件：{skill_id}")
    disabled = rc.skill_disabled_ids()
    if enabled:
        disabled.discard(skill_id)
    else:
        disabled.add(skill_id)
    _write_state(disabled)
    updated = _find(skill_id, include_disabled=True)
    return _public(updated or item)


def delete_skill(skill_id: str) -> None:
    item = _find(skill_id, include_disabled=True)
    if not item:
        raise ValueError(f"未找到采集插件：{skill_id}")
    if item.get("source") != "user":
        raise ValueError("内置采集插件不可删除，只能停用")
    user_dir = Path(rc.USER_SKILLS_DIR).resolve()
    fname = str(item.get("file") or f"{skill_id}.yaml")
    path = (user_dir / fname).resolve()
    if user_dir not in path.parents or not path.is_file():
        raise ValueError("插件文件不存在或已被手动删除")
    path.unlink()
    disabled = rc.skill_disabled_ids()
    if skill_id in disabled:
        disabled.discard(skill_id)
        _write_state(disabled)


async def test_skill(skill_id: str, site: str = "US") -> Dict[str, Any]:
    item = _find(skill_id, include_disabled=True)
    if not item:
        raise ValueError(f"未找到采集插件：{skill_id}")
    code = normalize_site(site)
    if code not in item.get("sites", []):
        return {"ok": False, "skill_id": skill_id, "site": code, "status": "skipped", "count": 0,
                "message": f"该插件未启用站点 {code}", "items": []}
    try:
        items = await rc.execute_yaml_skill(item, code)
        return {
            "ok": True, "skill_id": skill_id, "name": item.get("name"), "site": code,
            "status": "ok" if items else "degraded", "count": len(items),
            "message": f"实采 {len(items)} 条线索" if items else "请求成功但未筛得匹配商品线索（可能需要调整 URL 或站点）",
            "items": [{"title_zh": x.get("title_zh"), "keyword_market": x.get("keyword_market"),
                       "keyword_zh": x.get("keyword_zh"), "source_url": x.get("source_url")} for x in items[:5]],
        }
    except Exception as exc:  # noqa: BLE001 源站限流/网络/解析错误如实返回
        return {"ok": False, "skill_id": skill_id, "name": item.get("name"), "site": code,
                "status": "degraded", "count": 0, "message": str(exc)[:200], "items": []}
