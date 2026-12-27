# -*- coding: utf-8 -*-
"""第 4 批：多平台新品发现编排与持久化服务。

- 复用灵感雷达公开采集器 / 公开 RSS / JSON 技能与现有第三方能力清单；
- 手动一键全量刷新 + 可选自动增量刷新（默认关闭；不安装系统定时任务，只由显式 API / 页面到期检查触发）；
- 明确来源、频率、配额、失败重试退避与上次成功时间；
- 跨轮去重、跨来源证据归集，原样保留定位/时间/冲突，缺证列补采动作；
- 合法导出文件只解析数据，不执行导入代码；
- 候选可按方法筛选并解释推荐，可接通站外证伪、逆向找品与第 3 批候选池。
"""
from __future__ import annotations

import asyncio
import datetime
import hashlib
import inspect
import uuid
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core import evidence_state as ev
from app.core import product_discovery as pd
from app.core.config import settings
from app.core.jsonio import lock_for, read_json, write_json, write_text
from app.core.logger import logger
from app.core import radar_collectors as rc
from app.core.radar_catalog import get_site_catalog, normalize_site
from app.core.report_html import render as render_report_html
from app.service.method_library_service import method_library_service

DISCOVERY_DIR = settings.STORAGE_DIR / "discovery"
STORE_PATH = DISCOVERY_DIR / "store.json"
REPORTS_DIR = DISCOVERY_DIR / "reports"

DEFAULT_PLATFORMS = ["amazon_aba", "tiktok_shop", "temu", "walmart_us", "reddit"]
_SPECIAL_COLLECTORS = {"amazon_aba", "amz123_flash", "reddit"}


def _empty_store() -> Dict[str, Any]:
    return {"schema_version": 1, "tasks": {}, "candidates": {}, "imports": {}, "updated_at": None}


class DiscoveryService:
    # ---------------- 持久化 ----------------

    def _load(self) -> Dict[str, Any]:
        doc = read_json(STORE_PATH, default=None)
        if not isinstance(doc, dict):
            return _empty_store()
        for key, factory in (("tasks", dict), ("candidates", dict), ("imports", dict)):
            if not isinstance(doc.get(key), factory):
                doc[key] = factory()
        return doc

    def _save(self, store: Dict[str, Any], now: Any = None) -> None:
        store["updated_at"] = pd.now_iso(now)
        STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
        write_json(STORE_PATH, store)

    # ---------------- 来源目录、场景与方法 ----------------

    def catalog(self, site: str = "US") -> Dict[str, Any]:
        code = normalize_site(site)
        skills = rc.load_radar_skills(include_disabled=True)
        caps: List[Dict[str, Any]] = []
        try:
            from app.core import connectors
            caps = connectors.available_radar_mcp(code, include_offline=True)
        except Exception as exc:  # noqa: BLE001
            logger.info("读取已有雷达 MCP 能力清单失败，按未连接展示：%s", exc)
        sources = pd.build_source_catalog(code, skills=skills, mcp_caps=caps)
        presets = [
            {k: v for k, v in p.items() if k != "aliases"}
            for p in pd.IMPORT_PRESETS.values()
        ]
        method_state = method_library_service.list_methods()
        methods = [
            {
                "method_id": m["method_id"],
                "name": m["name"],
                "xp_group": m["xp_group"],
                "enabled": m["enabled"],
                "active_version": m["active_version"],
                "verified": m["verified"],
                "terms": m["terms"],
                "origin": m["origin"],
            }
            for m in method_state["methods"]
            if m.get("has_active")
        ]
        return {
            "site": code,
            "sources": sources,
            "scenarios": pd.SCENARIOS,
            "import_presets": presets,
            "methods": methods,
            "notes": [
                "公开榜单/公开 RSS/JSON 技能复用灵感雷达采集器；第三方能力仅在用户已连接并启用时可用，未连接不虚构接入。",
                "短视频/电商合法导出文件仅按本地数据解析，不执行任何脚本或宏；直接数据、新闻提及、手工导入分别标记。",
                "自动刷新默认关闭；打开后仅在显式到期检查或页面打开时增量运行，不安装系统定时任务。",
            ],
        }

    def _resolve_sources(self, selected: List[str], catalog_sources: List[Dict[str, Any]], quota_max: int) -> Dict[str, Dict[str, Any]]:
        by_id = {s["source_id"]: s for s in catalog_sources}
        site = None
        out: Dict[str, Dict[str, Any]] = {}
        for raw in selected:
            sid = str(raw or "").strip()
            if not sid:
                continue
            candidates = [sid]
            if sid == "amazon_aba":
                candidates.insert(0, "public:amazon_aba")
            elif sid == "amz123_flash":
                candidates.insert(0, "public:amz123_flash")
            elif sid == "reddit":
                candidates.insert(0, "public:reddit")
            elif not sid.startswith(("public:", "skill:", "mcp:")):
                candidates.insert(0, f"public:rss:{sid}")
            spec = next((by_id[c] for c in candidates if c in by_id), None)
            if not spec:
                raise ValueError(f"未识别或当前站点未配置的来源：{sid}")
            source_id = spec["source_id"]
            if source_id in out:
                continue
            state = {
                "source_id": source_id,
                "name": spec["name"],
                "kind": spec["kind"],
                "evidence_class": spec["evidence_class"],
                "evidence_label": spec["evidence_label"],
                "market_scope": spec.get("market_scope") or "news",
                "platform": spec.get("platform") or spec["name"],
                "mechanism": spec.get("mechanism") or "",
                "source_url": spec.get("source_url") or "",
                "frequency_minutes": max(1, int(spec.get("frequency_minutes") or 60)),
                "quota_per_run": max(1, min(int(spec.get("quota_per_run") or 10), int(quota_max))),
                "configured": bool(spec.get("configured", True)),
                "auto_eligible": bool(spec.get("auto_eligible", True)),
                "note": spec.get("note") or "",
                "skill_id": spec.get("skill_id"),
                "skill_mode": spec.get("skill_mode"),
                "last_attempt_at": None,
                "last_success_at": None,
                "last_failure_at": None,
                "last_skip_at": None,
                "last_error": None,
                "last_message": "",
                "last_status": "never",
                "last_count": 0,
                "last_raw_count": 0,
                "quota_trimmed": 0,
                "total_items": 0,
                "consecutive_failures": 0,
                "next_retry_at": None,
            }
            out[source_id] = state
        return out

    # ---------------- 任务创建与自动策略 ----------------

    def create_task(self, payload: Dict[str, Any], now: Any = None) -> Dict[str, Any]:
        site = normalize_site(str(payload.get("site") or "US"))
        scenario_id = str(payload.get("scenario_id") or "").strip() or None
        method_id = str(payload.get("method_id") or "").strip().lower() or None
        scenario = pd.scenario_by_id(scenario_id) if scenario_id else None
        if scenario_id and not scenario:
            raise ValueError(f"未找到美国站场景：{scenario_id}")
        method_card = None
        method_entry = None
        if method_id:
            from app.core import method_library as ml
            state = method_library_service.raw_state()
            method = state.get("methods", {}).get(method_id)
            if not method:
                raise ValueError(f"未找到方法：{method_id}")
            method_entry = ml.active_entry(method)
            if not method_entry:
                raise ValueError("该方法没有已审核启用的版本")
            if not method.get("enabled"):
                raise ValueError("该方法已停用，按方法生成任务前请先启用")
            method_card = method_entry.get("card") or {}
        if not scenario and not method_id:
            raise ValueError("请选择美国站场景或方法生成采集任务")
        schedule_in = payload.get("schedule") if isinstance(payload.get("schedule"), dict) else {}
        auto_raw = schedule_in.get("auto_enabled", payload.get("auto_enabled", False))
        if not isinstance(auto_raw, bool):
            raise ValueError("auto_enabled 必须为布尔值，自动刷新默认关闭")
        auto_enabled = auto_raw
        def _int_opt(key: str, default: int, lo: int, hi: int) -> int:
            raw = schedule_in.get(key, payload.get(key, default))
            try:
                val = int(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} 必须为整数") from exc
            if not lo <= val <= hi:
                raise ValueError(f"{key} 需在 {lo}–{hi} 之间")
            return val
        min_interval = _int_opt("min_interval_minutes", 15, 1, 10080)
        max_runs = _int_opt("max_runs_per_day", 12, 1, 96)
        max_items = _int_opt("max_items_per_source", 20, 1, 200)
        focus = str(payload.get("focus_query") or "").strip()
        raw_seeds = payload.get("seed_keywords")
        seeds: List[str] = []
        tags: List[str] = []
        default_platforms: List[str] = []
        if scenario:
            seeds.extend(scenario.get("seed_keywords") or [])
            focus = focus or scenario.get("focus_query") or ""
            default_platforms = list(scenario.get("platforms") or [])
            tags.extend(scenario.get("method_tags") or [])
        method_version = None
        if method_id and method_card is not None:
            method_version = method_entry.get("version") if method_entry else None
            seeds = list(method_card.get("terms") or []) + seeds
            if not focus:
                focus = (method_card.get("terms") or [""])[0]
            if not focus and not seeds:
                raise ValueError("该方法没有内置检索词，请填写聚焦词 focus_query")
            tags.insert(0, method_id)
            if method_card.get("xp_group"):
                tags.append(method_card["xp_group"])
            default_platforms = default_platforms or list(DEFAULT_PLATFORMS)
        if isinstance(raw_seeds, list):
            seeds = [str(x).strip() for x in raw_seeds if str(x).strip()] + seeds
        elif isinstance(raw_seeds, str) and raw_seeds.strip():
            seeds = [x.strip() for x in raw_seeds.replace("，", ",").split(",") if x.strip()] + seeds
        seeds = list(dict.fromkeys(x for x in seeds if x))
        focus = focus or (seeds[0] if seeds else "")
        if not focus:
            raise ValueError("请填写聚焦词 focus_query")
        selected = payload.get("source_ids") or payload.get("platforms") or default_platforms
        if not isinstance(selected, list) or not selected:
            raise ValueError("请至少选择一个采集来源")
        cat = self.catalog(site)
        sources = self._resolve_sources([str(x) for x in selected], cat["sources"], max_items)
        if not sources:
            raise ValueError("没有可用采集来源")
        title = str(payload.get("title") or "").strip()
        if not title:
            title = scenario["name"] if scenario else f"{method_card.get('name')} · {site} 站新品发现"
        method_tags = list(dict.fromkeys(tags))
        task = {
            "id": "DSC-" + uuid.uuid4().hex[:6].upper(),
            "title": title[:100],
            "site": site,
            "scenario_id": scenario_id,
            "scenario_name": scenario.get("name") if scenario else None,
            "method_id": method_id,
            "method_version": method_version,
            "method_tags": method_tags,
            "focus_query": focus[:120],
            "seed_keywords": seeds[:12],
            "source_ids": list(sources.keys()),
            "sources": sources,
            "schedule": {
                "auto_enabled": auto_enabled,
                "min_interval_minutes": min_interval,
                "max_runs_per_day": max_runs,
                "max_items_per_source": max_items,
                "note": "自动刷新默认关闭；仅记录策略并在显式到期检查/页面打开时增量运行，不安装系统定时任务。",
            },
            "quota": {"max_items_per_source": max_items, "import_max_rows": pd.MAX_IMPORT_ROWS},
            "created_at": pd.now_iso(now),
            "updated_at": pd.now_iso(now),
            "round_counter": 0,
            "rounds": [],
            "last_success_at": None,
            "last_attempt_at": None,
            "last_failure_at": None,
            "last_error": None,
            "last_round_status": None,
            "auto_history": [],
            "reports": [],
        }
        store = self._load()
        store["tasks"][task["id"]] = task
        self._save(store, now)
        return self.task_view(task, store, now=now)

    def update_auto(self, task_id: str, auto_enabled: bool, *, min_interval_minutes: Optional[int] = None, max_runs_per_day: Optional[int] = None, note: str = "", now: Any = None) -> Dict[str, Any]:
        if not isinstance(auto_enabled, bool):
            raise ValueError("auto_enabled 必须为布尔值")
        with lock_for(STORE_PATH):
            store = self._load()
            task = self._task(store, task_id)
            sched = task.setdefault("schedule", {})
            updates: Dict[str, Any] = {"auto_enabled": auto_enabled}
            if min_interval_minutes is not None:
                if not 1 <= int(min_interval_minutes) <= 10080:
                    raise ValueError("min_interval_minutes 需在 1–10080 之间")
                updates["min_interval_minutes"] = int(min_interval_minutes)
            if max_runs_per_day is not None:
                if not 1 <= int(max_runs_per_day) <= 96:
                    raise ValueError("max_runs_per_day 需在 1–96 之间")
                updates["max_runs_per_day"] = int(max_runs_per_day)
            before = {k: sched.get(k) for k in updates}
            sched.update(updates)
            task.setdefault("auto_history", []).append({
                "at": pd.now_iso(now),
                "before": before,
                "after": updates,
                "note": str(note or "")[:300],
                "scheduler": "none（不安装系统定时任务，仅到期检查触发）",
            })
            task["updated_at"] = pd.now_iso(now)
            self._save(store, now)
            return self.task_view(task, store, now=now)

    def _task(self, store: Dict[str, Any], task_id: str) -> Dict[str, Any]:
        task = store["tasks"].get(str(task_id or "").strip())
        if not task:
            raise FileNotFoundError(f"未找到发现任务：{task_id}")
        return task

    def _candidate(self, store: Dict[str, Any], candidate_id: str) -> Dict[str, Any]:
        c = store["candidates"].get(str(candidate_id or "").strip())
        if not c:
            raise FileNotFoundError(f"未找到发现候选：{candidate_id}")
        return c

    def list_tasks(self, now: Any = None) -> Dict[str, Any]:
        store = self._load()
        tasks = [self.task_view(t, store, now=now) for t in sorted(store["tasks"].values(), key=lambda x: x.get("created_at") or "", reverse=True)]
        return {"tasks": tasks, "count": len(tasks)}

    def task_view(self, task: Dict[str, Any], store: Optional[Dict[str, Any]] = None, now: Any = None) -> Dict[str, Any]:
        store = store if store is not None else self._load()
        out = {k: v for k, v in task.items() if k not in ("sources", "rounds")}
        out["sources"] = [dict(task["sources"][sid]) for sid in task.get("source_ids") or [] if sid in task.get("sources", {})]
        out["auto_enabled"] = bool((task.get("schedule") or {}).get("auto_enabled"))
        out["rounds"] = list(task.get("rounds") or [])[-50:]
        task_cands = [c for c in store["candidates"].values() if c.get("task_id") == task["id"]]
        out["candidates_count"] = len(task_cands)
        out["candidate_state_counts"] = self._state_counts(task_cands)
        if now is not None:
            due = self._task_due(task, pd.parse_time(pd.now_iso(now)) or datetime.datetime.now())
            out["auto_due"], out["auto_due_reason"] = due
        return out

    def get_task(self, task_id: str, now: Any = None) -> Dict[str, Any]:
        store = self._load()
        task = self._task(store, task_id)
        view = self.task_view(task, store, now=now)
        view["rounds"] = list(task.get("rounds") or [])
        view["candidates"] = self.list_candidates(task_id=task_id)["items"]
        return view

    def _state_counts(self, candidates: List[Dict[str, Any]]) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for c in candidates:
            st = c.get("state") or "pending_verification"
            counts[st] = counts.get(st, 0) + 1
        return counts

    def _source_due(self, source: Dict[str, Any], now_dt: datetime.datetime) -> bool:
        if not source.get("configured", True):
            return False
        if int(source.get("consecutive_failures") or 0) > 0:
            retry = pd.parse_time(source.get("next_retry_at"))
            return retry is None or now_dt >= retry
        last = pd.parse_time(source.get("last_success_at"))
        if not last:
            return True
        return now_dt >= last + datetime.timedelta(minutes=max(1, int(source.get("frequency_minutes") or 60)))

    def _task_due(self, task: Dict[str, Any], now_dt: datetime.datetime) -> Tuple[bool, str]:
        sched = task.get("schedule") or {}
        if not sched.get("auto_enabled"):
            return False, "自动刷新默认关闭"
        last_attempt = pd.parse_time(task.get("last_attempt_at"))
        min_interval = max(1, int(sched.get("min_interval_minutes") or 15))
        if last_attempt and now_dt < last_attempt + datetime.timedelta(minutes=min_interval):
            return False, f"未到最小刷新间隔（{min_interval} 分钟）"
        cutoff = now_dt - datetime.timedelta(days=1)
        auto_runs = 0
        for rnd in task.get("rounds") or []:
            if rnd.get("trigger") != "auto":
                continue
            rt = pd.parse_time(rnd.get("started_at"))
            if rt and rt > cutoff:
                auto_runs += 1
        max_runs = max(1, int(sched.get("max_runs_per_day") or 12))
        if auto_runs >= max_runs:
            return False, f"达到每日自动刷新配额 {max_runs} 次"
        eligible = [task["sources"][sid] for sid in task.get("source_ids") or [] if sid in task.get("sources", {}) and task["sources"][sid].get("configured", True)]
        if not eligible:
            return False, "没有已配置的可自动刷新来源"
        due = [s["source_id"] for s in eligible if self._source_due(s, now_dt)]
        if not due:
            return False, "所有来源未到增量频率或失败重试时间"
        return True, "到期增量来源：" + "、".join(due)

    def is_task_due(self, task_id: str, now: Any = None) -> Dict[str, Any]:
        store = self._load()
        task = self._task(store, task_id)
        now_dt = pd.parse_time(pd.now_iso(now)) or datetime.datetime.now()
        due, reason = self._task_due(task, now_dt)
        return {"task_id": task_id, "auto_enabled": bool((task.get("schedule") or {}).get("auto_enabled")), "due": due, "reason": reason}

    # ---------------- 采集适配（离线可注入替身） ----------------

    async def dispatch_with_client(self, source: Dict[str, Any], site: str, focus_query: str, client: Any, skills: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """复用灵感雷达采集器的单源分发（不新建网络客户端，便于离线注入 httpx MockTransport）。"""
        sid = source["source_id"]
        code = normalize_site(site)
        if sid == "public:amazon_aba":
            items, st = await rc.fetch_amz123_aba(code, client, focus_query=focus_query)
            return self._wrap_radar_result(items, st)
        if sid == "public:amz123_flash":
            items, st = await rc.fetch_amz123_flash(code, client)
            return self._wrap_radar_result(items, st)
        if sid == "public:reddit":
            items, st = await rc.fetch_reddit_arctic(code, focus_query=focus_query)
            return self._wrap_radar_result(items, st)
        if sid.startswith("public:rss:"):
            pid = sid.split(":", 2)[2]
            cfg = get_site_catalog(code)
            plat = next((p for p in cfg.get("platforms") or [] if p.get("id") == pid), None)
            if not plat:
                return {"status": "skipped", "items": [], "message": "当前站点未定义该公开 RSS 平台"}
            items, st = await rc.fetch_public_platform_rss(code, plat, client, focus_query=focus_query)
            return self._wrap_radar_result(items, st)
        if sid.startswith("skill:"):
            skill_id = sid.split(":", 1)[1]
            skill_list = skills if skills is not None else rc.load_radar_skills(include_disabled=True)
            skill = next((s for s in skill_list if s.get("id") == skill_id), None)
            if not skill:
                return {"status": "skipped", "items": [], "message": "采集插件不存在或已移除"}
            if not skill.get("enabled", True):
                return {"status": "skipped", "items": [], "message": "采集插件已在插拔台停用"}
            if code not in (skill.get("sites") or [code]):
                return {"status": "skipped", "items": [], "message": f"采集插件未配置站点 {code}"}
            try:
                items = await rc.execute_yaml_skill(skill, code, client=client)
                return {"status": "ok", "items": items, "message": f"采集插件返回 {len(items)} 条线索"}
            except Exception as exc:  # noqa: BLE001
                return {"status": "degraded", "items": [], "message": f"采集插件受限：{type(exc).__name__}: {str(exc)[:100]}"}
        if sid.startswith("mcp:"):
            cap = sid.split(":", 1)[1]
            if not source.get("configured", False):
                return {"status": "skipped", "items": [], "message": "第三方能力未连接或未启用，已跳过（不虚构接入）"}
            from app.core import connectors
            from app.service import radar_service as radar_svc_mod
            prefer = list(source.get("online_connectors") or [])
            res = await connectors.connector_registry.call(
                cap, {"keyword": focus_query or "organizer", "country": code}, prefer=prefer, timeout=35,
            )
            if not res.ok:
                return {"status": "degraded", "items": [], "message": (res.error or "第三方能力未返回数据")[:140]}
            parsed = radar_svc_mod._parse_mcp_items(code, cap, res.connector or (prefer[0] if prefer else "mcp"), res.data)
            return {"status": "ok", "items": parsed, "message": f"第三方能力返回 {len(parsed)} 条"}
        return {"status": "skipped", "items": [], "message": "未支持的来源类型"}

    @staticmethod
    def _wrap_radar_result(items: List[Dict[str, Any]], st: Dict[str, Any]) -> Dict[str, Any]:
        status = str(st.get("status") or "degraded")
        if status == "ok":
            return {"status": "ok", "items": list(items or []), "message": str(st.get("message") or "")}
        if status == "skipped":
            return {"status": "skipped", "items": [], "message": str(st.get("message") or "已跳过")}
        return {"status": "degraded", "items": list(items or []), "message": str(st.get("message") or "来源受限")}

    async def _default_collect(self, source: Dict[str, Any], task: Dict[str, Any]) -> Dict[str, Any]:
        site = task.get("site") or "US"
        sid = source["source_id"]
        timeout = 9.0
        if sid.startswith("skill:"):
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                return await self.dispatch_with_client(source, site, task.get("focus_query") or "", client)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            return await self.dispatch_with_client(source, site, task.get("focus_query") or "", client)

    async def _fetch_source(self, source: Dict[str, Any], task: Dict[str, Any], fetchers: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if fetchers is not None:
            sid = source["source_id"]
            if sid not in fetchers:
                return {"status": "degraded", "items": [], "message": "离线采集替身缺少该来源"}
            val = fetchers[sid]
            try:
                if callable(val):
                    res = val(task, source)
                    if inspect.isawaitable(res):
                        res = await res
                else:
                    res = val
                if isinstance(res, Exception):
                    raise res
            except Exception as exc:  # noqa: BLE001
                return {"status": "degraded", "items": [], "message": f"{type(exc).__name__}: {str(exc)[:120]}"}
            if isinstance(res, list):
                return {"status": "ok", "items": res, "message": f"返回 {len(res)} 条"}
            if isinstance(res, dict):
                return {
                    "status": str(res.get("status") or "ok"),
                    "items": list(res.get("items") or []),
                    "message": str(res.get("message") or ""),
                }
            return {"status": "degraded", "items": [], "message": "离线采集替身返回格式无效"}
        try:
            return await asyncio.wait_for(self._default_collect(source, task), timeout=25)
        except Exception as exc:  # noqa: BLE001
            return {"status": "degraded", "items": [], "message": f"{type(exc).__name__}: {str(exc)[:120]}"}

    # ---------------- 运行任务（手动 / 自动增量） ----------------

    async def run_task(
        self,
        task_id: str,
        *,
        trigger: str = "manual",
        incremental: Optional[bool] = None,
        fetchers: Optional[Dict[str, Any]] = None,
        now: Any = None,
        source_ids: Optional[List[str]] = None,
        note: str = "",
    ) -> Dict[str, Any]:
        if trigger not in ("manual", "auto"):
            raise ValueError("trigger 仅支持 manual 或 auto")
        incremental = (trigger == "auto") if incremental is None else bool(incremental)
        now_s = pd.now_iso(now)
        now_dt = pd.parse_time(now_s) or datetime.datetime.now()
        store = self._load()
        task = self._task(store, task_id)
        selected = list(source_ids) if source_ids else list(task.get("source_ids") or [])
        for sid in selected:
            if sid not in task.get("sources", {}):
                raise ValueError(f"任务未配置来源：{sid}")
        round_no = int(task.get("round_counter") or 0) + 1
        before_states = {c["id"]: c.get("state") for c in store["candidates"].values() if c.get("task_id") == task_id}
        task_cands = [c for c in store["candidates"].values() if c.get("task_id") == task_id]
        source_results: List[Dict[str, Any]] = []
        round_stats = {"new_candidates": 0, "duplicates": 0, "evidence_added": 0, "new_candidate_ids": [], "new_evidence_count": 0}
        touched: List[str] = []
        for sid in selected:
            source = task["sources"][sid]
            result_entry: Dict[str, Any] = {
                "source_id": sid,
                "name": source.get("name"),
                "evidence_class": source.get("evidence_class"),
                "evidence_label": source.get("evidence_label"),
                "status": "skipped",
                "count": 0,
                "raw_count": 0,
                "quota_trimmed": 0,
                "message": "",
                "retry_after": None,
                "consecutive_failures": int(source.get("consecutive_failures") or 0),
                "last_success_at": source.get("last_success_at"),
            }
            if incremental:
                due = self._source_due(source, now_dt)
                if not due:
                    if int(source.get("consecutive_failures") or 0) > 0 and pd.parse_time(source.get("next_retry_at")) and now_dt < pd.parse_time(source["next_retry_at"]):
                        msg = f"失败重试未到下次重试时间 {source.get('next_retry_at')}"
                    elif not source.get("configured", True):
                        msg = "来源未配置/已停用，跳过"
                    else:
                        msg = "未到增量频率，跳过"
                    result_entry["message"] = msg
                    source_results.append(result_entry)
                    continue
            if not source.get("configured", True):
                source["last_status"] = "skipped"
                source["last_message"] = "来源未连接/已停用"
                source["last_skip_at"] = now_s
                result_entry["message"] = source["last_message"]
                source_results.append(result_entry)
                continue
            raw_res = await self._fetch_source(source, task, fetchers)
            st = raw_res.get("status") or "degraded"
            msg = str(raw_res.get("message") or "")
            if st == "ok":
                items = list(raw_res.get("items") or [])
                quota = max(1, int(source.get("quota_per_run") or 10))
                trimmed = items[:quota]
                quota_trimmed = max(0, len(items) - len(trimmed))
                source["last_attempt_at"] = now_s
                source["last_success_at"] = now_s
                source["last_error"] = None
                source["last_message"] = msg
                source["last_status"] = "ok"
                source["last_count"] = len(trimmed)
                source["last_raw_count"] = len(items)
                source["quota_trimmed"] = quota_trimmed
                source["total_items"] = int(source.get("total_items") or 0) + len(trimmed)
                source["consecutive_failures"] = 0
                source["next_retry_at"] = None
                new_this_source = 0
                dup_this_source = 0
                ev_this_source = 0
                for raw_item in trimmed:
                    if not isinstance(raw_item, dict):
                        continue
                    item = pd.normalize_radar_item(raw_item, source, now_s)
                    cand, is_new, is_dup, ev_added = pd.merge_normalized_item(task_cands, item, task, source, round_no, now_s)
                    store["candidates"][cand["id"]] = cand
                    if cand["id"] not in touched:
                        touched.append(cand["id"])
                    if is_new:
                        round_stats["new_candidates"] += 1
                        new_this_source += 1
                        round_stats["new_candidate_ids"].append(cand["id"])
                    if is_dup:
                        round_stats["duplicates"] += 1
                        dup_this_source += 1
                    if ev_added:
                        round_stats["evidence_added"] += 1
                        ev_this_source += 1
                    if is_new and is_dup:
                        # 同轮同源多条命中同一候选：仅第一条计新增，其余计重复
                        pass
                result_entry.update({
                    "status": "ok",
                    "count": len(trimmed),
                    "raw_count": len(items),
                    "quota_trimmed": quota_trimmed,
                    "message": msg,
                    "new_candidates": new_this_source,
                    "duplicates": dup_this_source,
                    "evidence_added": ev_this_source,
                    "last_success_at": source.get("last_success_at"),
                    "consecutive_failures": 0,
                })
            elif st == "skipped":
                source["last_skip_at"] = now_s
                source["last_status"] = "skipped"
                source["last_message"] = msg
                result_entry.update({"status": "skipped", "message": msg, "consecutive_failures": int(source.get("consecutive_failures") or 0)})
            else:
                failures = int(source.get("consecutive_failures") or 0) + 1
                delay_min = min(60, 5 * (2 ** min(failures - 1, 4)))
                retry_at = (now_dt + datetime.timedelta(minutes=delay_min)).isoformat(timespec="seconds")
                source["last_attempt_at"] = now_s
                source["last_failure_at"] = now_s
                source["last_error"] = msg or "来源失败"
                source["last_message"] = msg
                source["last_status"] = "degraded"
                source["consecutive_failures"] = failures
                source["next_retry_at"] = retry_at
                result_entry.update({
                    "status": "degraded",
                    "message": msg or "来源失败",
                    "consecutive_failures": failures,
                    "retry_after": retry_at,
                    "last_success_at": source.get("last_success_at"),
                })
            source_results.append(result_entry)
        # 汇总本轮统计与状态流转（只保留发生变化的候选）
        transitions: List[Dict[str, Any]] = []
        for cand in store["candidates"].values():
            if cand.get("task_id") != task_id:
                continue
            before = before_states.get(cand["id"])
            if cand["id"] in touched or before != cand.get("state"):
                if before != cand.get("state"):
                    transitions.append({
                        "candidate_id": cand["id"],
                        "title": cand.get("title"),
                        "from": before,
                        "to": cand.get("state"),
                        "to_label": cand.get("state_label"),
                        "reason": cand.get("reason"),
                    })
        ok_count = sum(1 for x in source_results if x["status"] == "ok")
        fail_count = sum(1 for x in source_results if x["status"] == "degraded")
        skip_count = sum(1 for x in source_results if x["status"] == "skipped")
        if ok_count and not fail_count:
            round_status = "success"
        elif ok_count and fail_count:
            round_status = "partial"
        elif fail_count:
            round_status = "failed"
        else:
            round_status = "skipped"
        round_doc = {
            "id": "RND-" + uuid.uuid4().hex[:6].upper(),
            "round_no": round_no,
            "task_id": task_id,
            "trigger": trigger,
            "incremental": incremental,
            "status": round_status,
            "started_at": now_s,
            "finished_at": now_s,
            "source_results": source_results,
            "stats": round_stats,
            "transitions": transitions,
            "note": str(note or "")[:300],
        }
        task["round_counter"] = round_no
        task["rounds"].append(round_doc)
        if len(task["rounds"]) > 100:
            del task["rounds"][:-100]
        task["last_attempt_at"] = now_s
        task["last_round_status"] = round_status
        task["updated_at"] = now_s
        if ok_count:
            task["last_success_at"] = now_s
        if fail_count:
            task["last_failure_at"] = now_s
            task["last_error"] = "；".join(f"{x['name']}: {x['message']}" for x in source_results if x["status"] == "degraded")[:500]
        elif ok_count:
            task["last_error"] = None
        if round_status == "skipped":
            task["last_error"] = "；".join(f"{x['name']}: {x['message']}" for x in source_results if x["status"] == "skipped")[:500] or task.get("last_error")
        self._save(store, now_s)
        return {
            "round": round_doc,
            "task": self.task_view(task, store, now=now_s),
            "transitions": transitions,
            "new_candidate_ids": round_stats["new_candidate_ids"],
        }

    async def auto_tick(self, *, now: Any = None, fetchers: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """到期自动增量检查入口：只运行 auto_enabled 且到期的任务；不创建任何系统定时任务。"""
        store = self._load()
        now_dt = pd.parse_time(pd.now_iso(now)) or datetime.datetime.now()
        executed: List[Dict[str, Any]] = []
        skipped: List[Dict[str, Any]] = []
        for task_id, task in list(store["tasks"].items()):
            due, reason = self._task_due(task, now_dt)
            if not due:
                if (task.get("schedule") or {}).get("auto_enabled"):
                    skipped.append({"task_id": task_id, "reason": reason})
                continue
            res = await self.run_task(task_id, trigger="auto", incremental=True, fetchers=fetchers, now=now, note="到期自动增量检查")
            executed.append({"task_id": task_id, "round": res["round"], "transitions": res["transitions"]})
        return {
            "checked_at": pd.now_iso(now),
            "executed": executed,
            "executed_count": len(executed),
            "skipped": skipped,
            "scheduler": "none（未安装系统定时任务；本次由显式到期检查触发）",
        }

    # ---------------- 合法导出文件导入 ----------------

    def import_file(self, task_id: str, filename: str, content: str, preset_id: str = "amazon_export", note: str = "", now: Any = None) -> Dict[str, Any]:
        parsed = pd.parse_import_file(filename, content, preset_id)
        now_s = pd.now_iso(now)
        with lock_for(STORE_PATH):
            store = self._load()
            task = self._task(store, task_id)
            import_id = "IMP-" + uuid.uuid4().hex[:8].upper()
            round_no = int(task.get("round_counter") or 0) + 1
            before_states = {c["id"]: c.get("state") for c in store["candidates"].values() if c.get("task_id") == task_id}
            task_cands = [c for c in store["candidates"].values() if c.get("task_id") == task_id]
            source_id = f"import:{preset_id}:{import_id}"
            source_meta = {
                "source_id": source_id,
                "name": f"{parsed['preset_label']} · {parsed['filename']}",
                "kind": "export_file_import",
                "platform": parsed["platform"],
                "source_url": "",
            }
            stats = {"new_candidates": 0, "duplicates": 0, "evidence_added": 0, "new_candidate_ids": []}
            touched: List[str] = []
            for item in parsed["items"]:
                cand, is_new, is_dup, ev_added = pd.merge_normalized_item(task_cands, item, task, source_meta, round_no, now_s)
                store["candidates"][cand["id"]] = cand
                if cand["id"] not in touched:
                    touched.append(cand["id"])
                if is_new:
                    stats["new_candidates"] += 1
                    stats["new_candidate_ids"].append(cand["id"])
                if is_dup:
                    stats["duplicates"] += 1
                if ev_added:
                    stats["evidence_added"] += 1
            transitions: List[Dict[str, Any]] = []
            for cand in store["candidates"].values():
                if cand.get("task_id") != task_id:
                    continue
                before = before_states.get(cand["id"])
                if before != cand.get("state"):
                    transitions.append({
                        "candidate_id": cand["id"],
                        "title": cand.get("title"),
                        "from": before,
                        "to": cand.get("state"),
                        "to_label": cand.get("state_label"),
                        "reason": cand.get("reason"),
                    })
            status = "success" if parsed["rows_accepted"] > 0 else "failed"
            message = f"导入 {parsed['filename']}：接收 {parsed['rows_accepted']} 行，拒绝 {parsed['rows_rejected']} 行"
            round_doc = {
                "id": "RND-" + uuid.uuid4().hex[:6].upper(),
                "round_no": round_no,
                "task_id": task_id,
                "trigger": "import",
                "incremental": True,
                "status": status,
                "started_at": now_s,
                "finished_at": now_s,
                "source_results": [{
                    "source_id": source_id,
                    "name": source_meta["name"],
                    "evidence_class": parsed["evidence_class"],
                    "evidence_label": parsed["evidence_label"],
                    "status": status,
                    "count": parsed["rows_accepted"],
                    "raw_count": parsed["row_count"],
                    "quota_trimmed": 0,
                    "message": message,
                    "retry_after": None,
                    "last_success_at": now_s,
                    "import_id": import_id,
                }],
                "stats": stats,
                "transitions": transitions,
                "note": str(note or "")[:300],
            }
            task["round_counter"] = round_no
            task["rounds"].append(round_doc)
            if len(task["rounds"]) > 100:
                del task["rounds"][:-100]
            task["last_attempt_at"] = now_s
            task["last_round_status"] = status
            if status == "success":
                task["last_success_at"] = now_s
                task["last_error"] = None
            else:
                task["last_failure_at"] = now_s
                task["last_error"] = "导入文件没有可接收的数据行"
            task["updated_at"] = now_s
            record = {
                "id": import_id,
                "task_id": task_id,
                "created_at": now_s,
                "filename": parsed["filename"],
                "preset_id": parsed["preset_id"],
                "preset_label": parsed["preset_label"],
                "platform": parsed["platform"],
                "evidence_class": parsed["evidence_class"],
                "evidence_label": parsed["evidence_label"],
                "market_scope": parsed["market_scope"],
                "sha256": parsed["sha256"],
                "row_count": parsed["row_count"],
                "rows_accepted": parsed["rows_accepted"],
                "rows_rejected": parsed["rows_rejected"],
                "rejected": parsed["rejected"],
                "warnings": parsed["warnings"],
                "round_no": round_no,
                "note": str(note or "")[:300],
            }
            store["imports"][import_id] = record
            self._save(store, now_s)
            return {
                "import": record,
                "round": round_doc,
                "task": self.task_view(task, store, now=now_s),
                "transitions": transitions,
            }

    # ---------------- 候选查询、解释推荐与流转 ----------------

    def _candidate_view(self, candidate: Dict[str, Any], store: Dict[str, Any]) -> Dict[str, Any]:
        task = store["tasks"].get(candidate.get("task_id")) or {}
        out = {k: v for k, v in candidate.items() if k != "evidence_keys"}
        out["evidence_count"] = len(candidate.get("evidence") or [])
        out["task_title"] = task.get("title")
        out["task_method_id"] = task.get("method_id")
        out["task_method_tags"] = task.get("method_tags") or []
        out["scenario_id"] = task.get("scenario_id")
        out["scenario_name"] = task.get("scenario_name")
        out["explain"] = method_library_service.explain_candidate(candidate, task)
        out["workbench_query"] = {
            "market": candidate.get("site") or task.get("site") or "US",
            "title": (candidate.get("title_zh") or candidate.get("title") or "新品发现候选")[:80],
            "kw": (candidate.get("keyword_market") or candidate.get("keyword_en") or candidate.get("title") or "")[:80],
            "source_note": f"新品发现 · {task.get('title') or ''} · {candidate.get('state_label') or ''}",
        }
        return out

    def list_candidates(self, *, task_id: Optional[str] = None, method_id: Optional[str] = None, state: Optional[str] = None) -> Dict[str, Any]:
        store = self._load()
        if task_id:
            self._task(store, task_id)
        mid = str(method_id or "").strip().lower() or None
        rows: List[Dict[str, Any]] = []
        for cand in store["candidates"].values():
            if task_id and cand.get("task_id") != task_id:
                continue
            task = store["tasks"].get(cand.get("task_id")) or {}
            if mid:
                tags = {str(x).lower() for x in (cand.get("method_tags") or [])}
                task_tags = {str(x).lower() for x in (task.get("method_tags") or [])}
                if task.get("method_id"):
                    task_tags.add(str(task["method_id"]).lower())
                if cand.get("method_id"):
                    tags.add(str(cand["method_id"]).lower())
                if mid not in tags and mid not in task_tags:
                    continue
            if state and cand.get("state") != state:
                continue
            rows.append(self._candidate_view(cand, store))
        rank = {"evidence_conflict": 0, "window_falsified": 1, "hard_gate_paused": 2, "pending_verification": 3, "lead": 4, "evidence_supported": 5}
        rows.sort(key=lambda x: (rank.get(x.get("state") or "", 9), x.get("first_seen_at") or ""))
        counts: Dict[str, int] = {}
        for r in rows:
            counts[r.get("state") or "pending_verification"] = counts.get(r.get("state") or "pending_verification", 0) + 1
        return {
            "items": rows,
            "total": len(rows),
            "counts": counts,
            "filters": {"task_id": task_id, "method_id": mid, "state": state},
            "note": "热度不等同美国站需求；证据支持仅代表可进入下一道门，不代表执行放行。",
        }

    def get_candidate(self, candidate_id: str) -> Dict[str, Any]:
        store = self._load()
        cand = self._candidate(store, candidate_id)
        return self._candidate_view(cand, store)

    def resolve_candidate_conflict(self, candidate_id: str, field: str, accepted_value: Any, *, source_id: Optional[str] = None, note: str = "", now: Any = None) -> Dict[str, Any]:
        with lock_for(STORE_PATH):
            store = self._load()
            cand = self._candidate(store, candidate_id)
            pd.resolve_candidate_conflict(cand, field, accepted_value, source_id=source_id, note=note, now=now)
            self._save(store, now)
            return self._candidate_view(cand, store)

    async def verify_candidate(self, candidate_id: str, payload: Optional[Dict[str, Any]] = None, now: Any = None) -> Dict[str, Any]:
        """接通第 1 批站外热点证伪；默认不调用实时 MCP，离线可用手填站内证据。"""
        payload = payload or {}
        store = self._load()
        cand = self._candidate(store, candidate_id)
        task = store["tasks"].get(cand.get("task_id")) or {}
        from app.service.hotspot_verify_service import hotspot_verify_service
        platform = str(payload.get("platform") or "").strip()
        if not platform:
            first_ev = next((e for e in cand.get("evidence") or []), {})
            platform = str(first_ev.get("platform") or "offsite")
        kw_exact = str(payload.get("keyword_exact") or cand.get("keyword_market") or cand.get("keyword_en") or cand.get("title") or "").strip()
        kw_broad = str(payload.get("keyword_broad") or "").strip()
        offsite = dict(payload.get("offsite") or {})
        if not offsite.get("posts"):
            posts = []
            for e in cand.get("evidence") or []:
                if e.get("evidence_class") != "news_mention":
                    continue
                hm = e.get("heat_metrics") or {}
                rm = e.get("raw_metrics") or {}
                likes = hm.get("likes") or hm.get("reddit_score") or rm.get("reddit_score") or 0
                views = hm.get("views") or rm.get("views") or 0
                loc = e.get("locator") or {}
                posts.append({
                    "post_id": e.get("evidence_id"),
                    "creator_id": e.get("source_id"),
                    "url": loc.get("url") or "",
                    "is_paid": False,
                    "likes": int(likes or 0),
                    "views": int(views or 0),
                    "buyer_intent_comments": 1 if e.get("source_id") == "public:reddit" else 0,
                    "text": f"{e.get('raw_title') or ''} {e.get('raw_summary') or ''}".strip()[:240],
                })
            if posts:
                offsite["posts"] = posts
        use_mcp = bool(payload.get("use_mcp", False))
        req = {
            "site": task.get("site") or cand.get("site") or "US",
            "signal_id": cand.get("id"),
            "platform": platform,
            "title_zh": str(payload.get("title_zh") or cand.get("title_zh") or cand.get("title") or "")[:100],
            "keyword_broad": kw_broad,
            "keyword_exact": kw_exact,
            "synonyms": list(payload.get("synonyms") or []),
            "offsite": offsite,
            "onsite": dict(payload.get("onsite") or {}),
            "manual_evidence": dict(payload.get("manual_evidence") or {}),
            "hints_override": payload.get("hints_override"),
            "use_mcp": use_mcp,
            "skip_live_mcp": not use_mcp,
        }
        result = await hotspot_verify_service.verify(req)
        pd.link_candidate(cand, "hotspot", {
            "id": result.get("id"),
            "state": result.get("state"),
            "state_label": result.get("state_label"),
            "reason": result.get("reason"),
            "falsified_hypothesis": result.get("falsified_hypothesis"),
            "can_enter_next_gate": result.get("can_enter_next_gate"),
        }, now)
        store = self._load()
        store["candidates"][cand["id"]] = cand
        self._save(store, now)
        return {"candidate": self._candidate_view(cand, store), "verification": result}

    async def reverse_candidate(self, candidate_id: str, payload: Optional[Dict[str, Any]] = None, now: Any = None) -> Dict[str, Any]:
        """接通第 1 批逆向找品支线；默认离线（use_mcp=False），不调用真实接口。"""
        payload = payload or {}
        store = self._load()
        cand = self._candidate(store, candidate_id)
        task = store["tasks"].get(cand.get("task_id")) or {}
        from app.service.reverse_discovery_service import reverse_discovery_service
        use_mcp = bool(payload.get("use_mcp", False))
        branch = str(payload.get("branch") or "xp19_accessory")
        req = {
            "branch": branch,
            "site": task.get("site") or cand.get("site") or "US",
            "task": str(payload.get("task") or cand.get("title") or "")[:200],
            "exact_term": str(payload.get("exact_term") or cand.get("keyword_market") or cand.get("keyword_en") or cand.get("title") or "")[:200],
            "broad_term": payload.get("broad_term"),
            "anchor_asins": list(payload.get("anchor_asins") or []),
            "anchor_reviews": list(payload.get("anchor_reviews") or []),
            "related_exposures": dict(payload.get("related_exposures") or {}),
            "compatibility_specs": list(payload.get("compatibility_specs") or []),
            "actions": dict(payload.get("actions") or {}),
            "components": list(payload.get("components") or []),
            "dimension_evidence": list(payload.get("dimension_evidence") or []),
            "samples": list(payload.get("samples") or []),
            "sales_verified": payload.get("sales_verified"),
            "profit_verified": payload.get("profit_verified"),
            "panel": payload.get("panel"),
            "hints_override": payload.get("hints_override"),
            "use_mcp": use_mcp,
            "skip_live_mcp": not use_mcp,
        }
        result = await reverse_discovery_service.run(req)
        pd.link_candidate(cand, "reverse", {
            "id": result.get("id"),
            "state": result.get("state"),
            "state_label": result.get("state_label"),
            "reason": result.get("reason"),
            "branch": result.get("branch"),
            "branch_label": result.get("branch_label"),
            "can_enter_next_gate": result.get("can_enter_next_gate"),
        }, now)
        store = self._load()
        store["candidates"][cand["id"]] = cand
        self._save(store, now)
        return {"candidate": self._candidate_view(cand, store), "session": result}

    def link_candidate_pool(self, candidate_id: str, task_id: str, member: bool = True, note: str = "", now: Any = None) -> Dict[str, Any]:
        """接通第 3 批候选池：仅切换已有选品运行在候选池中的成员标记，不改变候选证据状态。"""
        if not isinstance(member, bool):
            raise ValueError("member 必须为布尔值")
        store = self._load()
        cand = self._candidate(store, candidate_id)
        from app.service import method_lab as method_lab_service
        method_lab_service.save(str(task_id or "").strip(), None, member)
        pd.link_candidate(cand, "pool", {"task_id": str(task_id).strip(), "member": member, "note": str(note or "")[:300]}, now)
        store = self._load()
        store["candidates"][cand["id"]] = cand
        self._save(store, now)
        return {"candidate": self._candidate_view(cand, store), "task_id": str(task_id).strip(), "member": member}

    # ---------------- 可导出报告 ----------------

    def export_report(self, task_id: str, now: Any = None) -> Dict[str, Any]:
        store = self._load()
        task = self._task(store, task_id)
        views = self.list_candidates(task_id=task_id)["items"]
        generated_at = pd.now_iso(now)
        md = build_report_markdown(task, views, generated_at, method_library_service.raw_state(), store)
        html = render_report_html(md, footer_note="本报告为离线收集与证据归集记录；热度不等于需求，证据支持不等于执行放行。")
        stamp = generated_at.replace(":", "-").replace(" ", "_")
        rid = "RPT-" + hashlib.sha256(f"{task_id}|{generated_at}".encode()).hexdigest()[:8].upper()
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        md_path = REPORTS_DIR / f"{task_id}-latest.md"
        html_path = REPORTS_DIR / f"{task_id}-latest.html"
        snap_md = REPORTS_DIR / f"{task_id}-{stamp}.md"
        snap_html = REPORTS_DIR / f"{task_id}-{stamp}.html"
        write_text(md_path, md)
        write_text(html_path, html)
        write_text(snap_md, md)
        write_text(snap_html, html)
        task.setdefault("reports", []).append({
            "report_id": rid,
            "generated_at": generated_at,
            "markdown_file": str(md_path),
            "html_file": str(html_path),
            "snapshot_markdown_file": str(snap_md),
            "snapshot_html_file": str(snap_html),
            "candidate_count": len(views),
        })
        if len(task["reports"]) > 30:
            del task["reports"][:-30]
        task["updated_at"] = generated_at
        self._save(store, generated_at)
        return {
            "report_id": rid,
            "filename": f"{task_id}-新品发现报告.md",
            "generated_at": generated_at,
            "markdown": md,
            "html": html,
            "saved": {"markdown": str(md_path), "html": str(html_path)},
        }


def _md_cell(value: Any) -> str:
    if value is None or value == "":
        return "—"
    s = str(value).replace("|", "/").replace("\n", " ").replace("\r", " ")
    return s or "—"


def _short_locator(loc: Any) -> str:
    if not isinstance(loc, dict):
        return "—"
    bits = []
    if loc.get("url"):
        bits.append(str(loc["url"]))
    if loc.get("file"):
        bits.append(f"{loc['file']}#{loc.get('row') if loc.get('row') is not None else '?'}")
    if loc.get("item_id"):
        bits.append(f"item={loc['item_id']}")
    return " ".join(bits) or "—"


def build_report_markdown(task: Dict[str, Any], candidates: List[Dict[str, Any]], generated_at: str, method_state: Optional[Dict[str, Any]] = None, store: Optional[Dict[str, Any]] = None) -> str:
    sched = task.get("schedule") or {}
    lines: List[str] = []
    lines.append(f"# 多平台新品发现报告 · {task.get('title') or task.get('id')}")
    method_bits = []
    if task.get("method_id"):
        method_bits.append(f"方法 {task.get('method_id')} v{task.get('method_version') or '—'}")
    if task.get("scenario_name"):
        method_bits.append(f"场景 {task.get('scenario_name')}")
    lines.append(f"> 生成时间：{generated_at} ｜ 站点：{task.get('site') or 'US'} ｜ {' ｜ '.join(method_bits) or '未绑定方法'}")
    lines.append(f"> 自动刷新：{'已开启' if sched.get('auto_enabled') else '默认关闭'} ｜ 最小间隔 {sched.get('min_interval_minutes')} 分钟 ｜ 每日最多 {sched.get('max_runs_per_day')} 次 ｜ 单源每次配额 {sched.get('max_items_per_source')} 条")
    lines.append(f"> 上次成功：{task.get('last_success_at') or '—'} ｜ 上次尝试：{task.get('last_attempt_at') or '—'} ｜ 最近失败：{task.get('last_failure_at') or '—'} ｜ 最近错误：{task.get('last_error') or '—'}")
    lines.append("> 说明：新闻提及、手工导入、其他平台销量与互动均不等同美国站亚马逊实际需求；证据支持仅代表可进入下一道门，不代表执行放行。")
    lines.append("")
    lines.append("## 采集任务与来源")
    lines.append("| 来源ID | 名称 | 证据类别 | 机制与来源地址 | 频率(分钟) | 每次配额 | 上次尝试 | 上次成功 | 连续失败 | 下次重试 | 最近状态/错误 |")
    lines.append("|---|---|---|---|---:|---:|---|---|---:|---|---|")
    for sid in task.get("source_ids") or []:
        s = (task.get("sources") or {}).get(sid) or {}
        lines.append("| " + " | ".join(_md_cell(x) for x in [
            sid, s.get("name"), s.get("evidence_label"), f"{s.get('mechanism') or ''} {s.get('source_url') or ''}".strip(),
            s.get("frequency_minutes"), s.get("quota_per_run"), s.get("last_attempt_at"), s.get("last_success_at"),
            s.get("consecutive_failures"), s.get("next_retry_at"), s.get("last_error") or s.get("last_message") or s.get("last_status"),
        ]) + " |")
    lines.append("")
    lines.append("## 轮次记录")
    lines.append("| 轮次 | 触发 | 增量 | 状态 | 开始 | 来源结果 | 新增候选 | 重复 | 新增证据 | 状态流转 |")
    lines.append("|---:|---|---|---|---|---|---:|---:|---:|---|")
    for rnd in task.get("rounds") or []:
        src_bits = []
        for sr in rnd.get("source_results") or []:
            src_bits.append(f"{sr.get('name') or sr.get('source_id')}:{sr.get('status')}({sr.get('count', 0)})")
            if sr.get("retry_after"):
                src_bits[-1] += f" 重试@{sr['retry_after']}"
            if sr.get("quota_trimmed"):
                src_bits[-1] += f" 配额截断{sr['quota_trimmed']}"
        trans = "；".join(f"{t.get('title')}:{t.get('from') or '无'}→{t.get('to')}" for t in rnd.get("transitions") or [])
        st = rnd.get("stats") or {}
        lines.append("| " + " | ".join(_md_cell(x) for x in [
            rnd.get("round_no"), rnd.get("trigger"), "是" if rnd.get("incremental") else "否", rnd.get("status"),
            rnd.get("started_at"), "；".join(src_bits), st.get("new_candidates", 0), st.get("duplicates", 0),
            st.get("evidence_added", 0), trans,
        ]) + " |")
    if not task.get("rounds"):
        lines.append("| — | — | — | 暂无轮次 | — | — | 0 | 0 | 0 | — |")
    lines.append("")
    lines.append("## 候选概览与分流")
    lines.append("| 候选ID | 标题 | 状态 | 证据类别 | 美国站需求 | 仅热度 | 方法 | 缺证数 | 状态理由 |")
    lines.append("|---|---|---|---|---|---|---|---:|---|")
    for c in candidates:
        demand = c.get("amazon_demand") or {}
        exp = c.get("explain") or {}
        method_names = "、".join(f"{m.get('name')}({m.get('version')}{'' if m.get('verified') else ',未核实'})" for m in exp.get("explanations") or []) or "—"
        lines.append("| " + " | ".join(_md_cell(x) for x in [
            c.get("id"), c.get("title"), f"{c.get('state_label')}({c.get('state')})", "、".join(c.get("provenance_classes") or []),
            f"{demand.get('status')}:{'已证实' if demand.get('verified') else '未证实'}", "是" if c.get("heat_only") else "否",
            method_names, len(c.get("gaps") or []), c.get("reason"),
        ]) + " |")
    if not candidates:
        lines.append("| — | 暂无候选 | — | — | — | — | — | 0 | — |")
    lines.append("")
    lines.append("## 证据明细（原始定位与时间）")
    for c in candidates:
        lines.append(f"### {c.get('title')} · {c.get('id')}")
        lines.append("| 来源 | 证据类别 | 轮次 | 原始定位 | 采集时间 | 发布时间 | 声明/指标 | 热度指标 |")
        lines.append("|---|---|---:|---|---|---|---|---|")
        for e in c.get("evidence") or []:
            lines.append("| " + " | ".join(_md_cell(x) for x in [
                e.get("source_name") or e.get("source_id"), f"{e.get('evidence_label')}({e.get('evidence_class')})", e.get("round_no"),
                _short_locator(e.get("locator")), e.get("collected_at"), e.get("published_at"),
                json_dump_compact(e.get("claims") or {}), json_dump_compact(e.get("heat_metrics") or {}),
            ]) + " |")
        link_bits = []
        links = c.get("links") or {}
        if links.get("hotspot"):
            h = links["hotspot"]
            link_bits.append(f"站外证伪 {h.get('id')} · {h.get('state_label') or h.get('state')} · {h.get('reason') or ''}")
        if links.get("reverse"):
            rv = links["reverse"]
            link_bits.append(f"逆向找品 {rv.get('id')} · {rv.get('branch_label') or rv.get('branch') or ''} · {rv.get('state_label') or rv.get('state')}")
        if links.get("pool"):
            pl = links["pool"]
            link_bits.append(f"第3批候选池 运行 {pl.get('task_id')} · {'已加入' if pl.get('member') else '已移出'} · {pl.get('note') or ''}")
        if link_bits:
            lines.append("**流转记录**：" + "；".join(_md_cell(x) for x in link_bits))
        lines.append("")
    lines.append("## 证据冲突与人工复核")
    if any(c.get("conflicts") for c in candidates):
        lines.append("| 候选 | 字段 | 状态 | 各来源原始值与定位 | 人工复核 |")
        lines.append("|---|---|---|---|---|")
        for c in candidates:
            for cf in c.get("conflicts") or []:
                vals = []
                for v in cf.get("values") or []:
                    vals.append(f"{v.get('source_id')}:{v.get('value')} @{_short_locator(v.get('locator'))} ({v.get('collected_at')}/{v.get('published_at') or '—'})")
                res = cf.get("resolution")
                res_txt = f"采纳 {res.get('accepted_value')} 来源 {res.get('accepted_source_id')}，备注：{res.get('note') or '—'}，时间 {res.get('reviewed_at')}" if res else "待人工复核"
                lines.append("| " + " | ".join(_md_cell(x) for x in [c.get("id"), cf.get("field_label") or cf.get("field"), cf.get("status"), "；".join(vals), res_txt]) + " |")
    else:
        lines.append("暂无跨来源数值冲突。")
    lines.append("")
    lines.append("## 缺证与补采动作")
    missing_any = False
    for c in candidates:
        if c.get("gaps"):
            missing_any = True
            lines.append(f"- **{c.get('id')} {c.get('title')}**：")
            for g in c.get("gaps") or []:
                lines.append(f"  - 缺证：{g.get('label')} → 补采动作：{g.get('action')}")
    if not missing_any:
        lines.append("- 暂无缺证项；仍需人工复核后才可进入下一道门。")
    lines.append("")
    lines.append("## 方法解释与溯源")
    seen_methods: List[str] = []
    for c in candidates:
        for m in (c.get("explain") or {}).get("explanations") or []:
            key = f"{m.get('method_id')}@{m.get('version')}@{m.get('content_hash')}"
            if key in seen_methods:
                continue
            seen_methods.append(key)
            refs = "；".join(f"{r.get('locator')}{('（' + r.get('quote') + '）') if r.get('quote') else ''}" for r in m.get("source_refs") or [])
            lines.append(f"- **{m.get('name')}（{m.get('method_id')} v{m.get('version')}，{'已核实' if m.get('verified') else '未核实'}）**：{m.get('reason')}")
            lines.append(f"  - 规则：{m.get('rule')} ｜ 来源定位：{refs or '—'}")
    if not seen_methods:
        lines.append("- 当前候选未匹配到已登记方法解释。")
    if method_state:
        lines.append("")
        lines.append(f"_方法库当前版本：{method_state.get('updated_at') or '—'}；未核实方法只作参考线索，不自动改主判。_")
    lines.append("")
    lines.append("## 导出边界")
    lines.append("- 本报告由本地离线样例/持久化记录生成，不包含任何真实平台授权或联网抓取结果；实际采集需用户在界面显式触发并遵守来源频率与配额。")
    lines.append("- 自动刷新默认关闭，未安装系统定时任务；打开后只在显式到期检查或页面打开时按到期增量运行。")
    lines.append("- 短视频/电商导出文件仅解析数据，不执行代码；直接数据、新闻提及、手工导入分开保存原始定位与时间。")
    lines.append("- 热度不直接放行；证据冲突未复核或缺证时保持待验证/冲突状态，证据支持也不等于执行放行。")
    lines.append("")
    return "\n".join(lines)


def json_dump_compact(value: Any) -> str:
    import json
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(value)


discovery_service = DiscoveryService()
