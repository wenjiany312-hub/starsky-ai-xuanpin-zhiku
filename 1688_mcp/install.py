#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 选品智库内置 · 1688 本地抓取 MCP 安装/修复器（macOS / Windows 通用）。

做五件事（可重复执行，登录态和已下载素材保留）：
1. 把随包的 1688_scraper 服务复制到 data_storage/1688_mcp/；
2. 创建独立虚拟环境并安装依赖（mcp + playwright）；
3. 检查 Playwright Chromium，缺失时自动下载（首次约 1–3 分钟，取决于网速）；
4. 跑一次 stdio 冒烟测试确认服务能启动；
5. 把连接器登记到 config/local/settings.json（AI 选品智库「数据源」里即为 1688 本地抓取）。

用法：
    python 1688_mcp/install.py            # 安装/修复并登记 + 冒烟
    python 1688_mcp/install.py --check    # 只检查当前状态（不联网、不下载）
    python 1688_mcp/install.py --no-register --skip-chromium   # 自定义
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
PIP_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"
RUNTIME_SUBDIR = Path("data_storage") / "1688_mcp"
SRC_FILES = ("server.py", "requirements.txt", "smoke_test.py")


def _say(msg: str = "") -> None:
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        print(msg.encode("utf-8", "replace").decode("utf-8", "replace"), flush=True)


def runtime_dir(root: Path = PROJECT_ROOT) -> Path:
    return Path(root) / RUNTIME_SUBDIR


def venv_dir(root: Path = PROJECT_ROOT) -> Path:
    return runtime_dir(root) / ".venv"


def venv_python(root: Path = PROJECT_ROOT) -> Path:
    v = venv_dir(root)
    win = v / "Scripts" / "python.exe"
    posix = v / "bin" / "python"
    return win if win.is_file() else posix


def settings_path(root: Path = PROJECT_ROOT) -> Path:
    return Path(root) / "config" / "local" / "settings.json"


def _req_hash(root: Path) -> str:
    p = Path(root) / "1688_mcp" / "requirements.txt"
    if not p.is_file():
        p = HERE / "requirements.txt"
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16] if p.is_file() else ""


def copy_source(root: Path = PROJECT_ROOT, log=_say) -> Dict[str, Any]:
    """把随包源码复制到运行时目录；不碰 pw_user_data / dumps / .venv。"""
    dest = runtime_dir(root)
    dest.mkdir(parents=True, exist_ok=True)
    copied: List[str] = []
    for name in SRC_FILES:
        src = HERE / name
        if not src.is_file():
            raise FileNotFoundError(f"安装包缺少 1688_mcp/{name}")
        dst = dest / name
        if not dst.is_file() or dst.read_bytes() != src.read_bytes():
            shutil.copy2(src, dst)
            copied.append(name)
    if copied:
        log(f"[1/5] 已复制 1688 MCP 服务文件：{'、'.join(copied)}")
    else:
        log("[1/5] 1688 MCP 服务文件已是最新")
    return {"runtime_dir": str(dest), "copied": copied}


def ensure_venv(root: Path = PROJECT_ROOT, force_deps: bool = False, log=_say) -> Path:
    if sys.version_info < (3, 10):
        raise RuntimeError(f"需要 Python 3.10 或更新版本，当前是 {sys.version.split()[0]}")
    v = venv_dir(root)
    py = venv_python(root)
    if not py.is_file():
        log("[2/5] 正在创建 1688 MCP 运行环境（首次约 1 分钟）…")
        v.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([sys.executable, "-m", "venv", str(v)])
        if r.returncode != 0:
            raise RuntimeError("创建 1688 MCP 虚拟环境失败；Linux 可先安装 python3-venv")
        py = venv_python(root)
        if not py.is_file():
            raise RuntimeError(f"找不到虚拟环境 Python：{py}")
    else:
        log("[2/5] 1688 MCP 运行环境已存在")
    stamp = venv_dir(root) / ".requirements.sha"
    want = _req_hash(root)
    if not force_deps and stamp.is_file() and py.is_file() and stamp.read_text(encoding="utf-8").strip() == want:
        return py
    req = runtime_dir(root) / "requirements.txt"
    log(f"[3/5] 安装 1688 MCP 依赖（mcp + playwright）…")
    base = [str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", str(req)]
    for extra, label in (([], "默认源"), (["-i", PIP_MIRROR], "清华镜像")):
        r = subprocess.run(base + extra)
        if r.returncode == 0:
            stamp.write_text(want, encoding="utf-8")
            log("[3/5] 依赖安装完成")
            return py
        log(f"[WARN] 依赖安装失败（{label}），稍后重试…")
    raise RuntimeError("1688 MCP 依赖没装上，请检查网络后重新运行本安装器")


def _chromium_ok(py: Path, timeout: int = 90) -> bool:
    code = (
        "from playwright.sync_api import sync_playwright\n"
        "p=sync_playwright().start()\n"
        "b=p.chromium.launch(headless=True)\n"
        "b.close(); p.stop()\n"
        "print('CHROMIUM_OK')\n"
    )
    try:
        r = subprocess.run([str(py), "-c", code], capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0 and "CHROMIUM_OK" in (r.stdout or "")
    except Exception:
        return False


def ensure_chromium(root: Path = PROJECT_ROOT, py: Path | None = None, skip: bool = False, log=_say) -> bool:
    if skip:
        log("[4/5] 跳过 Chromium 检查（--skip-chromium）")
        return False
    py = py or venv_python(root)
    if _chromium_ok(py):
        log("[4/5] 1688 抓取用 Chromium 已就绪")
        return True
    log("[4/5] 首次需要下载 1688 抓取用 Chromium（约 150MB，视网速 1–3 分钟）…")
    try:
        r = subprocess.run([str(py), "-m", "playwright", "install", "chromium"], timeout=900)
        if r.returncode != 0:
            log("[WARN] Chromium 下载失败，1688 抓取会在首次使用时再尝试；可重新运行本安装器")
            return False
    except Exception as exc:  # noqa: BLE001
        log(f"[WARN] Chromium 下载异常：{exc}")
        return False
    ok = _chromium_ok(py)
    log("[4/5] Chromium 下载完成" if ok else "[WARN] Chromium 已下载但仍无法启动，请检查系统依赖")
    return ok


def run_smoke(root: Path = PROJECT_ROOT, py: Path | None = None, timeout: int = 90) -> Dict[str, Any]:
    py = py or venv_python(root)
    rt = runtime_dir(root)
    try:
        r = subprocess.run([str(py), str(rt / "smoke_test.py")], cwd=str(rt), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout)
        ok = r.returncode == 0 and "PASS" in (r.stdout or "")
        return {"ok": ok, "output": ((r.stdout or "") + (r.stderr or ""))[-1200:]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "output": f"{type(exc).__name__}: {exc}"}


def register_connector(root: Path = PROJECT_ROOT) -> Dict[str, Any]:
    """把 1688_scraper 连接器写入 config/local/settings.json（保留其他配置与自定义 MCP）。"""
    path = settings_path(root)
    data: Dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
    connectors = data.setdefault("connectors", {})
    if not isinstance(connectors, dict):
        connectors = data["connectors"] = {}
    custom = connectors.get("custom")
    if not isinstance(custom, list):
        custom = []
    py = venv_python(root)
    rt = runtime_dir(root)
    entry = {
        "id": "1688_scraper",
        "name": "1688 本地抓取（随软件内置）",
        "transport": "stdio",
        "command": str(py),
        "args": [str(rt / "server.py")],
        "env": {"PYTHONUTF8": "1"},
        "connector": "1688_scraper",
    }
    new_custom = [c for c in custom
                  if not (isinstance(c, dict) and (c.get("id") == "1688_scraper" or c.get("connector") == "1688_scraper"))]
    new_custom.append(entry)
    connectors["custom"] = new_custom
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        try:
            shutil.copy2(path, path.with_name(path.name + ".bak"))
        except OSError:
            pass
    fd, tmp = tempfile.mkstemp(prefix=".settings.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return entry


def status(root: Path = PROJECT_ROOT) -> Dict[str, Any]:
    rt = runtime_dir(root)
    py = venv_python(root)
    stamp = venv_dir(root) / ".requirements.sha"
    server = rt / "server.py"
    return {
        "root": str(root),
        "runtime_dir": str(rt),
        "source_present": server.is_file(),
        "venv_python": str(py) if py.is_file() else None,
        "deps_installed": bool(py.is_file() and stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == _req_hash(root)),
        "smoke_test": (rt / "smoke_test.py").is_file(),
        "registered": _is_registered(root),
        "chromium_installed": _chromium_ok(py) if py.is_file() else False,
    }


def _is_registered(root: Path) -> bool:
    p = settings_path(root)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        cs = ((d.get("connectors") or {}).get("custom") or [])
        return any(isinstance(c, dict) and c.get("id") == "1688_scraper" and c.get("connector") == "1688_scraper" for c in cs)
    except Exception:
        return False


def install(root: Path = PROJECT_ROOT, *, register: bool = True, skip_chromium: bool = False,
            skip_smoke: bool = False, force_deps: bool = False, log=_say) -> Dict[str, Any]:
    root = Path(root)
    copy_source(root, log=log)
    py = ensure_venv(root, force_deps=force_deps, log=log)
    chromium = ensure_chromium(root, py=py, skip=skip_chromium, log=log)
    smoke = {"ok": True, "output": "跳过"} if skip_smoke else run_smoke(root, py=py)
    log(f"[5/5] 1688 MCP 冒烟测试：{'通过' if smoke['ok'] else '失败'}")
    if not smoke["ok"]:
        log(smoke["output"][-600:])
    entry = register_connector(root) if register else None
    marker = {
        "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source_hash": hashlib.sha256((HERE / "server.py").read_bytes()).hexdigest(),
        "python": str(py), "runtime_dir": str(runtime_dir(root)),
        "chromium": chromium, "smoke_ok": bool(smoke["ok"]), "registered": bool(entry),
    }
    try:
        (runtime_dir(root) / ".installed.json").write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    if entry:
        log("[OK] 已在 AI 选品智库登记连接器：1688_scraper（数据源页即可看到 1688 本地抓取）")
    log("[提示] 第一次抓 1688 会弹出登录窗口；登录态只保存在本机 data_storage/1688_mcp/pw_user_data/，不会随安装包或备份外发。")
    if not chromium:
        log("[提示] Chromium 尚未就绪：首次使用 1688 抓取前，请重新运行本安装器（或联网后自动补下载）。")
    return {"ok": bool(smoke["ok"]) and (chromium or skip_chromium), **marker}


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="安装/检查 AI 选品智库内置的 1688 本地抓取 MCP")
    ap.add_argument("--check", action="store_true", help="只检查状态，不安装")
    ap.add_argument("--root", default=str(PROJECT_ROOT), help=argparse.SUPPRESS)
    ap.add_argument("--register", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-register", action="store_true", help="不写入数据源连接器配置")
    ap.add_argument("--skip-chromium", action="store_true", help="跳过 Chromium 检查/下载")
    ap.add_argument("--skip-smoke", action="store_true", help="跳过冒烟测试")
    ap.add_argument("--force-deps", action="store_true", help="强制重装 Python 依赖")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    if args.check:
        st = status(root)
        _say(json.dumps(st, ensure_ascii=False, indent=2))
        return 0 if (st["source_present"] and st["venv_python"] and st["deps_installed"]) else 1
    try:
        result = install(root, register=not args.no_register, skip_chromium=args.skip_chromium,
                         skip_smoke=args.skip_smoke, force_deps=args.force_deps)
    except Exception as exc:  # noqa: BLE001
        _say(f"[ERR] {exc}")
        return 1
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
