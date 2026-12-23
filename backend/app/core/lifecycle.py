"""桌面端浏览器生命周期守护（仅在 AIXP_AUTO_EXIT=1 时启用）。

目的：解决「只关网页没关后台，下次点图标提示端口占用」的体验问题。
工作方式：
- 前端打开页面时定期发送 heartbeat（带 tab_id），避免后台标签页被浏览器节流时误退；
- 浏览器标签页真正关闭/刷新触发 pagehide 时发送 bye（sendBeacon）；
- 只有当 **最后一个已连接标签页显式发送 bye** 后，才启动 20s 宽限期倒计时：
  - F5 刷新：0.3s 后新页面重新发送 heartbeat，立即取消倒计时；
  - 仍有选品任务在跑：延后检查，绝不中断运行中的任务；
  - 宽限期结束且无活跃标签页、无运行中任务：清理 1688 等 MCP 子进程与 pid 文件后退出。

开发模式、pytest/test_smoke 与 macOS LaunchAgent（未设置 AIXP_AUTO_EXIT=1）下完全不启用。
"""
from __future__ import annotations

import asyncio
import os
import signal
import time
from pathlib import Path
from typing import Dict, Optional

from app.core.config import settings
from app.core.logger import logger

GRACE_SECONDS = float(os.environ.get("AIXP_AUTO_EXIT_GRACE", "20") or 20)
RECHECK_SECONDS = 10.0


def enabled() -> bool:
    return os.environ.get("AIXP_AUTO_EXIT", "").strip() in ("1", "true", "yes", "on")


class BrowserLifecycle:
    def __init__(self, grace_seconds: float = GRACE_SECONDS) -> None:
        self._tabs: Dict[str, float] = {}
        self._grace = max(1.0, float(grace_seconds))
        self._timer_task: Optional[asyncio.Task] = None
        self._shutting_down = False

    def heartbeat(self, tab_id: str) -> Dict[str, object]:
        tid = (tab_id or "").strip()[:80]
        if tid:
            self._tabs[tid] = time.time()
        self._cancel_timer()
        return {"ok": True, "auto_exit": enabled(), "active_tabs": len(self._tabs)}

    def bye(self, tab_id: str) -> Dict[str, object]:
        tid = (tab_id or "").strip()[:80]
        if tid:
            self._tabs.pop(tid, None)
        scheduled = False
        if enabled() and not self._tabs and not self._shutting_down:
            self._schedule_shutdown()
            scheduled = True
        return {"ok": True, "auto_exit": enabled(), "active_tabs": len(self._tabs), "scheduled": scheduled}

    def _cancel_timer(self) -> None:
        if self._timer_task and not self._timer_task.done():
            self._timer_task.cancel()
        self._timer_task = None

    def _schedule_shutdown(self) -> None:
        self._cancel_timer()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._timer_task = loop.create_task(self._wait_and_exit())

    def _has_active_jobs(self) -> bool:
        try:
            from app.service.selection_engine import selection_engine
            return selection_engine.has_running_jobs()
        except Exception:
            return False

    def _cleanup_pid_file(self) -> None:
        pid_file = Path(settings.BASE_DIR) / "data_storage" / "logs" / "launcher.pid"
        try:
            if pid_file.is_file() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink(missing_ok=True)
        except OSError:
            pass

    async def _wait_and_exit(self) -> None:
        try:
            await asyncio.sleep(self._grace)
            while True:
                if self._tabs:
                    return
                if self._has_active_jobs():
                    logger.info("浏览器已关闭，但仍有选品任务在运行，暂缓自动退出")
                    await asyncio.sleep(RECHECK_SECONDS)
                    continue
                break
            self._shutting_down = True
            logger.info("所有浏览器页面已关闭且无运行中任务，后端自动退出并释放 8006 端口")
            try:
                from app.core.mcp_client import mcp_client_pool
                await mcp_client_pool.close_all()
            except Exception as exc:  # noqa: BLE001
                logger.warning("自动退出关闭数据源子进程时出错: %s", exc)
            self._cleanup_pid_file()
            if os.name == "nt":
                os._exit(0)
            else:
                os.kill(os.getpid(), signal.SIGTERM)
        except asyncio.CancelledError:
            return


browser_lifecycle = BrowserLifecycle()
