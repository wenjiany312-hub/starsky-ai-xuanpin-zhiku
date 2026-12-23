"""GitHub 公开仓更新：检查最新 Release → 下载对应平台安装包 → 校验 SHA-256 → 白名单无损覆盖。

更新只替换程序/界面/内置文档等白名单文件：
- 保留 data_storage/、config/local/、method_packs/user/、backend/.venv/ 与用户本机授权/试用状态；
- 覆盖前把将被替换的旧文件备份到 data_storage/update_backup/from-v当前_to-v新版_时间/；
- 任何 SHA-256 校验失败或写入异常都会中止并尽量回滚，不触碰本地数据。

更新完成后运行中的后端仍加载着旧代码，需要刷新页面 / 关闭重开软件让新版生效。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.logger import logger

UPDATE_REPO = "wenjiany312-hub/starsky-ai-xuanpin-zhiku"
LATEST_RELEASE_URL = f"https://github.com/{UPDATE_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{UPDATE_REPO}/releases"
UPDATE_TIMEOUT = 12
DOWNLOAD_TIMEOUT = 120
MAX_ZIP_BYTES = 80 * 1024 * 1024
PACKAGE_ROOT = "AI选品智库"
USER_AGENT = "AIXuanPinZhiKu-Updater"

# 允许被更新覆盖的包内路径（root 相对路径）。注意：用户数据目录永远不在白名单里。
SAFE_UPDATE_PREFIXES = (
    "backend/",
    "frontend/dist/",
    "method_packs/builtin/",
    "knowledge_hub/",
    "assets/",
    "config/voc_categories/",
    "config/radar_skills/",
    "config/calendars/",
    "config/fee_tables/",
    "config/compliance/",
    "1688_mcp/",
    "docs/",
)
SAFE_UPDATE_EXACT = {
    "README.md", "LICENSE", "desktop_launcher.py", "make_mac_app.py", "make_icon.py", "make_mac_icon.py",
    "启动AI选品智库.bat", "一键启动终端.bat", "停止AI选品智库.bat", "创建桌面启动快捷方式.bat",
    "安装1688本地MCP.bat", "安装1688本地MCP.command", "BUILD_INFO.txt",
}
PROTECTED_PARTS = {"__pycache__", ".venv", "venv", ".git", "node_modules"}
PROTECTED_PREFIXES = ("data_storage/", "config/local/", "method_packs/user/")
MAX_BACKUPS = 2


class UpdateError(Exception):
    """更新失败（消息可直接展示给用户）。"""


def _parse_version(ver: str) -> Tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(ver or "0.0.0"))[:4]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def _asset_platform() -> str:
    if os.name == "nt":
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    return ""


def _fetch_latest_release() -> Tuple[str, str, str]:
    """返回 (raw_tag, version, release_html_url)。优先网页重定向，不消耗 GitHub API 配额。"""
    req = urllib.request.Request(
        LATEST_RELEASE_URL,
        headers={"User-Agent": f"{USER_AGENT}/{settings.APP_VERSION}", "Accept": "text/html,application/xhtml+xml"},
    )
    try:
        with urllib.request.urlopen(req, timeout=UPDATE_TIMEOUT) as resp:
            final_url = str(resp.geturl() or "")
        m = re.search(r"/releases/tag/([^/?#]+)", final_url)
        if not m:
            raise UpdateError("未能解析 GitHub 最新 Release 版本号")
        raw_tag = urllib.parse.unquote(m.group(1)).strip()
        ver = raw_tag.lstrip("vV")
        if not re.match(r"^\d+(?:\.\d+)+", ver):
            raise UpdateError(f"GitHub 最新 Release 标签看起来不像版本号：{raw_tag}")
        html = f"https://github.com/{UPDATE_REPO}/releases/tag/{raw_tag}"
        return raw_tag, ver, html
    except Exception as redirect_exc:  # noqa: BLE001  回退 GitHub REST API
        api_url = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
        api_req = urllib.request.Request(
            api_url,
            headers={"User-Agent": f"{USER_AGENT}/{settings.APP_VERSION}", "Accept": "application/vnd.github+json"},
        )
        try:
            with urllib.request.urlopen(api_req, timeout=UPDATE_TIMEOUT) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            raw_tag = str(payload.get("tag_name") or "").strip()
            ver = raw_tag.lstrip("vV")
            if not raw_tag or not re.match(r"^\d+(?:\.\d+)+", ver):
                raise UpdateError("GitHub 最新 Release 缺少有效版本标签")
            html = str(payload.get("html_url") or f"https://github.com/{UPDATE_REPO}/releases/tag/{raw_tag}")
            return raw_tag, ver, html
        except UpdateError:
            raise
        except Exception as api_exc:  # noqa: BLE001
            raise UpdateError(f"连接 GitHub 更新源失败：{str(api_exc)[:120]}（网页重定向：{str(redirect_exc)[:80]}）") from api_exc


def check_update(latest_fetcher: Optional[Callable[[], Tuple[str, str, str]]] = None) -> Dict[str, Any]:
    """检查 GitHub 公开仓最新 Release。这个函数本身不抛网络异常，返回可展示状态。"""
    current = str(settings.APP_VERSION)
    result: Dict[str, Any] = {
        "checked": True,
        "repo": UPDATE_REPO,
        "current_version": current,
        "latest_version": current,
        "latest_tag": "",
        "has_update": False,
        "status": "up_to_date",
        "platform": _asset_platform() or sys.platform,
        "release_url": RELEASES_PAGE_URL,
        "message": f"当前已是最新版本 v{current}。",
    }
    fetcher = latest_fetcher or _fetch_latest_release
    try:
        raw_tag, latest, html = fetcher()
    except Exception as exc:  # noqa: BLE001
        result.update({
            "status": "offline",
            "message": f"暂未连上 GitHub 更新源：{str(exc)[:120]}。可稍后重试，或点「打开 GitHub Releases」手动下载最新版。",
        })
        return result

    has_new = _parse_version(latest) > _parse_version(current)
    result.update({
        "latest_version": latest,
        "latest_tag": raw_tag,
        "has_update": has_new,
        "status": "update_available" if has_new else "up_to_date",
        "release_url": html,
        "message": (
            f"发现新版本 v{latest}（当前 v{current}）。点击「一键更新」会从 GitHub 公开仓下载并校验安装包，自动保留本地记录、密钥、配置与授权。"
            if has_new else f"当前已是最新版本 v{current}。"
        ),
    })
    return result


def _download_bytes(url: str, limit: int = MAX_ZIP_BYTES) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"{USER_AGENT}/{settings.APP_VERSION}", "Accept": "*/*"},
    )
    with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT) as resp:
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("下载的更新包超过大小限制，已中止")
    return data


def _parse_sha_text(text: str) -> str:
    m = re.search(r"\b([a-fA-F0-9]{64})\b", text or "")
    if not m:
        raise UpdateError("更新包的 .sha256 校验文件格式不正确")
    return m.group(1).lower()


def _is_allowed_rel(rel: str) -> bool:
    if not rel or rel.startswith("/") or "\\" in rel:
        return False
    parts = Path(rel).parts
    if not parts or any(p in ("", ".", "..") for p in parts):
        return False
    if any(p in PROTECTED_PARTS for p in parts):
        return False
    if rel.startswith(PROTECTED_PREFIXES):
        return False
    if rel in SAFE_UPDATE_EXACT:
        return True
    return any(rel.startswith(prefix) for prefix in SAFE_UPDATE_PREFIXES)


def _plan_zip_members(zf: zipfile.ZipFile) -> List[Tuple[str, zipfile.ZipInfo]]:
    """从安装包 zip 中筛选白名单内、且不含路径穿越的成员。"""
    planned: List[Tuple[str, zipfile.ZipInfo]] = []
    for member in zf.infolist():
        if member.is_dir():
            continue
        name = member.filename.replace("\\", "/")
        if name.startswith("/") or ".." in Path(name).parts:
            continue
        parts = name.split("/")
        if len(parts) < 2 or parts[0] != PACKAGE_ROOT:
            continue
        rel = "/".join(parts[1:])
        if _is_allowed_rel(rel):
            planned.append((rel, member))
    return planned


def _prune_backups(backups_root: Path) -> None:
    try:
        dirs = sorted([p for p in backups_root.iterdir() if p.is_dir()], key=lambda p: p.name)
        for old in dirs[:-MAX_BACKUPS]:
            shutil.rmtree(old, ignore_errors=True)
    except OSError:
        pass


def _apply_zip_bytes(zip_bytes: bytes, sha_text: str, latest_version: str, base_dir: Optional[Path] = None,
                     current_version: Optional[str] = None) -> Dict[str, Any]:
    """校验并应用更新 zip（纯本地操作，便于自检与回滚测试）。返回 {updated_files, backup_dir}。"""
    expected = _parse_sha_text(sha_text)
    actual = hashlib.sha256(zip_bytes).hexdigest()
    if not hmac_compare(actual, expected):
        raise UpdateError("更新包 SHA-256 校验失败，已中止更新（未改动本地文件）")

    root = Path(base_dir or settings.BASE_DIR).resolve()
    cur = str(current_version or settings.APP_VERSION)
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise UpdateError("下载的更新包不是有效的 zip 文件") from exc

    with zf:
        planned = _plan_zip_members(zf)
        rels = {rel for rel, _m in planned}
        if "backend/app/core/config.py" not in rels or "frontend/dist/index.html" not in rels:
            raise UpdateError("更新包内容不完整（缺少后端配置或前端界面文件）")
        if len(planned) > 5000:
            raise UpdateError("更新包内文件数量异常，已中止")

        backup_name = f"from-v{cur}_to-v{latest_version}_{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        backups_root = root / "data_storage" / "update_backup"
        backup_dir = backups_root / backup_name
        existing: List[str] = []
        for rel, _member in planned:
            target = (root / rel).resolve()
            if root not in target.parents and target != root:
                continue
            if target.is_file():
                existing.append(rel)
        if existing:
            try:
                for rel in existing:
                    src = root / rel
                    dst = backup_dir / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                (backup_dir / "manifest.json").write_text(json.dumps({
                    "from_version": cur,
                    "to_version": latest_version,
                    "created_at": datetime.now().isoformat(timespec="seconds"),
                    "files": existing,
                }, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError as exc:
                raise UpdateError(f"备份当前程序文件失败，已中止更新（未改动程序）：{exc}") from exc
        else:
            backup_dir = Path("")

        written: List[Tuple[str, bool]] = []  # (rel, existed_before)
        try:
            for rel, member in planned:
                target = (root / rel).resolve()
                if root not in target.parents and target != root:
                    continue
                existed = target.is_file()
                old_mode = stat.S_IMODE(target.stat().st_mode) if existed else None
                data = zf.read(member)
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(data)
                    if old_mode is not None:
                        os.chmod(tmp, old_mode)
                    elif rel.endswith((".command", ".sh")):
                        os.chmod(tmp, 0o755)
                    os.replace(tmp, target)
                except BaseException:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                    raise
                written.append((rel, existed))
        except Exception as exc:  # noqa: BLE001  回滚已写入的文件
            for rel, existed in reversed(written):
                target = root / rel
                try:
                    if existed and backup_dir:
                        src = backup_dir / rel
                        if src.is_file():
                            target.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(src, target)
                    elif not existed and target.is_file():
                        target.unlink()
                except OSError:
                    pass
            raise UpdateError(f"写入更新文件失败，已回滚到更新前状态：{exc}") from exc

    if existing:
        _prune_backups(backups_root)
    return {
        "updated_files": len(written),
        "backup_dir": str(backup_dir) if existing else "",
    }


def hmac_compare(a: str, b: str) -> bool:
    import hmac
    return hmac.compare_digest(a, b)


def apply_update(base_dir: Optional[Path] = None,
                 latest_fetcher: Optional[Callable[[], Tuple[str, str, str]]] = None,
                 downloader: Optional[Callable[[str], bytes]] = None) -> Dict[str, Any]:
    """从 GitHub Release 下载当前系统安装包并执行白名单无损覆盖更新。"""
    check = check_update(latest_fetcher)
    current = check["current_version"]
    if check["status"] == "offline":
        raise UpdateError(check["message"])
    if not check.get("has_update"):
        return {
            "ok": True,
            "updated": False,
            "current_version": current,
            "updated_to": current,
            "updated_files": 0,
            "backup_dir": "",
            "release_url": check.get("release_url") or RELEASES_PAGE_URL,
            "restart_required": False,
            "message": check["message"],
        }

    platform_tag = _asset_platform()
    if not platform_tag:
        raise UpdateError("当前系统不在自动更新支持范围（仅支持 macOS / Windows），请打开 GitHub Releases 手动下载")
    latest = str(check["latest_version"]).lstrip("vV")
    raw_tag = str(check.get("latest_tag") or f"v{latest}")
    asset_name = f"starsky-ai-xuanpin-zhiku-v{latest}-{platform_tag}.zip"
    base = f"https://github.com/{UPDATE_REPO}/releases/download/{urllib.parse.quote(raw_tag)}/{asset_name}"
    fetch = downloader or _download_bytes
    try:
        sha_bytes = fetch(base + ".sha256")
        zip_bytes = fetch(base)
    except UpdateError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"下载 v{latest} 更新包失败（请检查网络，或打开 GitHub Releases 手动下载）：{str(exc)[:140]}") from exc

    result = _apply_zip_bytes(zip_bytes, sha_bytes.decode("utf-8", errors="replace"), latest,
                              base_dir=base_dir, current_version=current)
    logger.info("已从 GitHub 更新到 v%s：%s 个文件，备份目录 %s", latest, result["updated_files"], result["backup_dir"])
    return {
        "ok": True,
        "updated": True,
        "current_version": current,
        "updated_to": latest,
        "updated_files": result["updated_files"],
        "backup_dir": result["backup_dir"],
        "release_url": check.get("release_url") or RELEASES_PAGE_URL,
        "restart_required": True,
        "message": (
            f"已无损更新到 v{latest}（共更新 {result['updated_files']} 个程序 / 界面 / 文档文件，"
            f"本地记录、密钥、配置与授权全部保留，旧文件已备份到 data_storage/update_backup/）。"
            "请点击「刷新页面」；如页面仍显示旧版本或行为不一致，请关闭软件后重新打开（Windows 重新双击桌面快捷方式 / macOS 重新打开应用）。"
        ),
    }
