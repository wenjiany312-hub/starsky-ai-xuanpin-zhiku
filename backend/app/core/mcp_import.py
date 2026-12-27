"""从固定的用户级 Agent 配置导入 MCP。扫描不执行命令，不探测网络，不向 UI 传递配置内容。"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit

from app.core.config import settings
from app.core.mcp_client import _parse_server_spec
from app.core.mcp_stdio import url_host

_SCAN_KEY = secrets.token_bytes(32)
_SAFE_REASONS = {
    "已停用",
    "需在原应用授权或读取环境变量",
    "不支持的地址",
    "缺少启动命令或地址",
    "参数格式不支持",
    "依赖宿主环境变量",
    "变量格式不支持",
    "工作目录需使用绝对路径",
    "格式不支持",
    "包含未解析变量",
}


def _scan_home() -> tuple[Path, bool]:
    raw = (os.environ.get("MCP_SCAN_HOME") or settings.MCP_SCAN_HOME or "").strip()
    if raw:
        return Path(raw).expanduser(), True
    return Path.home(), False


def _locations():
    home, explicit = _scan_home()
    if sys.platform == "darwin":
        desktop = home / "Library/Application Support"
    elif explicit:
        desktop = home / ".config"
    else:
        desktop = Path(os.environ.get("APPDATA") or home / ".config")
    codex_dir = (home / ".codex") if explicit else Path(os.environ.get("CODEX_HOME") or home / ".codex")
    return [
        ("Codex", codex_dir / "config.toml", "mcp_servers"),
        ("Antigravity", home / ".gemini/config/mcp_config.json", "mcpServers"),
        ("Antigravity 兼容目录", home / ".gemini/antigravity/mcp_config.json", "mcpServers"),
        ("Gemini CLI", home / ".gemini/settings.json", "mcpServers"),
        ("Claude Desktop", desktop / "Claude/claude_desktop_config.json", "mcpServers"),
        ("Claude Code", home / ".claude.json", "mcpServers"),
        ("Claude Code (mcp.json)", home / ".claude/mcp.json", "mcpServers"),
        ("Claude Code (settings.json)", home / ".claude/settings.json", "mcpServers"),
        ("Cursor", home / ".cursor/mcp.json", "mcpServers"),
        ("Windsurf", home / ".codeium/windsurf/mcp_config.json", "mcpServers"),
        ("ZCode", home / ".zcode/cli/config.json", "mcp.servers"),
        ("OpenCode", home / ".config/opencode/opencode.json", "mcp"),
        ("Copilot CLI", home / ".copilot/mcp-config.json", "mcpServers"),
        ("Orca", home / ".orca/mcp.json", "mcpServers"),
    ]


def _read(path: Path, section: str):
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("配置文件过大，已跳过")
    raw_text = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".toml":
        try:
            import tomllib
        except ImportError:  # Python 3.10
            import tomli as tomllib
        try:
            data = tomllib.loads(raw_text)
        except ValueError as exc:
            raise ValueError("TOML 格式损坏，已跳过") from exc
    else:
        try:
            data = json.loads(raw_text)
        except ValueError as exc:
            raise ValueError("JSON 格式损坏，已跳过") from exc
    for part in section.split("."):
        if not isinstance(data, dict):
            raise ValueError("配置结构异常，已跳过")
        data = data.get(part)
        if data is None:
            return {}
    if not isinstance(data, dict):
        raise ValueError("MCP 字段结构异常，已跳过")
    return data


def _normalize(raw):
    spec = dict(raw)
    if spec.get("disabled") or spec.get("enabled") is False:
        raise ValueError("已停用")
    if any(spec.get(k) for k in ("bearer_token_env_var", "env_http_headers", "oauth")):
        raise ValueError("需在原应用授权或读取环境变量")
    for alias in ("serverUrl", "httpUrl", "sseUrl", "endpoint"):
        if not spec.get("url") and spec.get(alias):
            spec["url"] = spec[alias]
            break
    if isinstance(spec.get("command"), list) and spec["command"]:
        spec["command"], spec["args"] = spec["command"][0], spec["command"][1:]
    if spec.get("url"):
        spec["headers"] = spec.get("headers") or spec.get("http_headers") or {}
        url = urlsplit(spec["url"])
        if url.scheme not in ("https", "http") or not url.hostname or url.username or url.password:
            raise ValueError("不支持的地址")
    elif not isinstance(spec.get("command"), str) or not spec["command"].strip():
        raise ValueError("缺少启动命令或地址")
    if not isinstance(spec.get("args", []), list) or not all(isinstance(v, str) for v in spec.get("args", [])):
        raise ValueError("参数格式不支持")
    if spec.get("env_vars"):
        raise ValueError("依赖宿主环境变量")
    spec["env"] = spec.get("env") or spec.get("environment") or {}
    for field in ("headers", "env"):
        values = spec.get(field, {})
        if not isinstance(values, dict) or not all(isinstance(v, str) for v in values.values()):
            raise ValueError("变量格式不支持")
    if spec.get("cwd") and (not isinstance(spec["cwd"], str) or not Path(spec["cwd"]).is_absolute()):
        raise ValueError("工作目录需使用绝对路径")
    norm = _parse_server_spec(spec, "local")
    if not norm:
        raise ValueError("格式不支持")
    norm.pop("description", None)
    norm.pop("source", None)
    if any(mark in json.dumps(norm) for mark in ("${", "{env:", "{file:")):
        raise ValueError("包含未解析变量")
    return norm


def _canonical_spec(spec: dict) -> dict:
    """用于对比已同步副本与源配置是否一致（不对外输出）。"""
    if spec.get("transport") == "stdio" or spec.get("command"):
        return {
            "transport": "stdio",
            "command": spec.get("command") or "",
            "args": [str(a) for a in (spec.get("args") or [])],
            "env": {str(k): str(v) for k, v in sorted((spec.get("env") or {}).items())},
            "cwd": spec.get("cwd") or None,
            "connector": spec.get("connector") or None,
        }
    return {
        "transport": "http",
        "url": spec.get("url") or "",
        "headers": {str(k): str(v) for k, v in sorted((spec.get("headers") or {}).items())},
        "connector": spec.get("connector") or None,
    }


def _identity(sid, spec):
    """同一个内置连接器、地址或本地命令即视为已配置，URL 鉴权参数不参与比较。"""
    url = spec.get("url") or ""
    endpoint = (url.split("?")[0].rstrip("/").lower() if url else
                json.dumps([spec.get("command"), spec.get("args", [])]))
    keys = {"id:" + sid.casefold(), "endpoint:" + endpoint}
    alias = (sid + " " + str(urlsplit(url).hostname or "")).lower()
    connector = spec.get("connector") or next((k for k, needle in (
        ("1688_scraper", "1688"), ("sorftime", "sorftime"), ("sif", "sif"),
        ("xydc", "xydc"), ("sellersprite", "sellersprite"), ("xydc", "西柚"),
        ("sellersprite", "卖家精灵")) if needle in alias), None)
    if connector:
        keys.add("connector:" + connector)
    return keys, connector


def scan(registry, custom):
    seen = set()
    custom_by_id = {}
    custom_by_key = {}
    for sid, spec in registry.items():
        seen.update(_identity(sid, spec)[0])
    for item in custom:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        cid = str(item["id"])
        keys, _ = _identity(cid, item)
        seen.update(keys)
        custom_by_id[cid.casefold()] = item
        for k in keys:
            custom_by_key.setdefault(k, item)

    hosts, rows, choices = [], [], {}
    for host, path, section in _locations():
        if not path.is_file():
            continue
        try:
            entries = _read(path, section)
        except ValueError as exc:
            msg = str(exc) if str(exc).endswith("已跳过") else "配置读取失败，已跳过"
            hosts.append({"name": host, "count": 0, "error": msg})
            continue
        except (ImportError, OSError, RecursionError):
            hosts.append({"name": host, "count": 0, "error": "配置读取失败，已跳过"})
            continue
        hosts.append({"name": host, "count": len(entries)})
        for sid, raw in entries.items():
            if not isinstance(raw, dict) or not isinstance(sid, str):
                continue
            # 内容改变后重新扫描才能写入，浏览器无须持有原始地址、参数或密钥。
            token = hmac.digest(_SCAN_KEY, json.dumps([host, sid, raw], sort_keys=True, default=str).encode(), "sha256").hex()
            row = {"token": token, "host": host, "id": sid[:80], "status": "unavailable"}
            rows.append(row)
            if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", sid) and sid not in registry:
                row["reason"] = "服务名不符合智库 ID 格式"
                continue
            try:
                norm = _normalize(raw)
                keys, connector = _identity(sid, norm)
            except ValueError as exc:
                row["reason"] = str(exc) if str(exc) in _SAFE_REASONS else "已停用或配置需手动处理"
                continue
            except (AttributeError, TypeError, OSError):
                row["reason"] = "已停用或配置需手动处理"
                continue
            target = url_host(norm["url"]) if norm["transport"] == "http" else Path(norm["command"]).name
            row.update(transport=norm["transport"], target=target, connector=connector)
            entry = {**norm, "id": sid, "name": sid, "imported_from": host}
            if connector:
                entry["connector"] = connector

            if keys & seen:
                matched = custom_by_id.get(sid.casefold())
                if matched and matched.get("imported_from") == host:
                    if _canonical_spec(matched) != _canonical_spec(entry):
                        row.update(status="updatable", reason="原配置有变更，可更新副本")
                        choices[token] = (keys, entry)
                    else:
                        row.update(status="exists", reason="已同步")
                else:
                    existing = next((custom_by_key[k] for k in keys if k in custom_by_key), None)
                    if existing and existing.get("imported_from"):
                        row.update(status="exists", reason=f"已同步（来自 {existing['imported_from']}）")
                    elif existing:
                        row.update(status="exists", reason="已手动配置")
                    else:
                        row.update(status="exists", reason="智库已有")
                continue

            row["status"] = "ready"
            choices[token] = (keys, entry)
    return {"hosts": hosts, "items": rows}, choices


def select(tokens, choices):
    selected, taken = [], set()
    for token in dict.fromkeys(tokens):
        if token not in choices:
            raise ValueError("配置已变化或已同步，请重新扫描")
        keys, spec = choices[token]
        if keys & taken:
            raise ValueError("同一项服务有多个来源，请只选择一个来源")
        taken.update(keys)
        selected.append(spec)
    return selected
