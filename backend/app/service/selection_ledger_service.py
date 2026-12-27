# -*- coding: utf-8 -*-
"""选品台账与收藏夹持久化编排服务。

存储位置：data_storage/ledger/store.json
职责：
- 自动同步 runs/* 历史运行目录产物（run.json/facts.json/verdict.json/prd_sampling.json/method_lab.json），
  永不覆写用户已编辑的收藏星标、漏斗阶段、标签、产品类型、淘汰复盘或初始快照；
- 支持从任意入口（历史运行、新品发现候选、灵感雷达证伪、逆向找品候选、选品日历方案、手工录入）一键收藏/入账，
  按 task_id 或「站点 + ASIN/核心词」指纹自动去重归并；
- 提供全维度筛选、单品完整分析档案水合、XP-12 模板复用，以及标准 .xlsx / .csv 导出。
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core import demand_growth_guard as dgg
from app.core import selection_ledger as sl
from app.core.config import settings
from app.core.jsonio import lock_for, read_json, write_json

STORE_PATH = settings.STORAGE_DIR / "ledger" / "store.json"


def _empty_store() -> Dict[str, Any]:
    return {"schema_version": 1, "items": {}, "updated_at": sl.now_iso()}


def _safe_run_dir(task_id: str) -> Optional[Path]:
    tid = str(task_id or "").strip()
    if not tid:
        return None
    root = settings.RUNS_DIR.resolve()
    cand = (root / tid).resolve()
    if root not in cand.parents or not cand.is_dir():
        return None
    return cand


class SelectionLedgerService:
    def _load(self) -> Dict[str, Any]:
        doc = read_json(STORE_PATH, default=None)
        if isinstance(doc, dict) and isinstance(doc.get("items"), dict):
            return doc
        return _empty_store()

    def _save(self, store: Dict[str, Any], now: Any = None) -> None:
        STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
        store["updated_at"] = sl.now_iso(now)
        write_json(STORE_PATH, store, indent=1)

    def _find_match_id(self, items: Dict[str, Dict[str, Any]], *, task_id: str = "", fingerprint: str = "") -> Optional[str]:
        if task_id:
            for lid, it in items.items():
                if it.get("task_id") == task_id:
                    return lid
        if fingerprint:
            for lid, it in items.items():
                if it.get("fingerprint") == fingerprint:
                    return lid
        return None

    def _make_initial_snapshot(self, entry: Dict[str, Any], now_s: str) -> Dict[str, Any]:
        return {
            "recorded_at": now_s,
            "verdict": entry.get("verdict") or "未研判",
            "points": entry.get("points"),
            "sale_price_usd": entry.get("sale_price_usd"),
            "purchase_price_cny": entry.get("purchase_price_cny"),
            "pre_ad_ceiling_cny": entry.get("pre_ad_ceiling_cny"),
            "growth_state": entry.get("growth_state"),
            "method_pack_id": entry.get("method_pack_id"),
        }

    def sync_from_runs(self, *, now: Any = None) -> Dict[str, Any]:
        """扫描 settings.RUNS_DIR/*/run.json，将已有运行同步进统一选品台账（只补/刷系统派生列，保留人工状态）。"""
        now_s = sl.now_iso(now)
        runs_dir = settings.RUNS_DIR
        synced = 0
        created = 0
        if not runs_dir.is_dir():
            return {"synced": 0, "created": 0}

        with lock_for(STORE_PATH):
            store = self._load()
            items = store["items"]
            for run_json_path in sorted(runs_dir.glob("*/run.json")):
                d = run_json_path.parent
                task_id = d.name
                run_doc = read_json(run_json_path, default=None)
                if not isinstance(run_doc, dict):
                    continue
                facts_doc = read_json(d / "facts.json", default=None)
                verdict_doc = read_json(d / "verdict.json", default=None)
                prd_doc = read_json(d / "prd_sampling.json", default=None)
                lab_doc = read_json(d / "method_lab.json", default=None)
                fc_doc = read_json(d / "factory_checklist.json", default=None)

                derived = sl.build_entry_from_run(
                    task_id=task_id,
                    run_doc=run_doc,
                    facts_doc=facts_doc if isinstance(facts_doc, dict) else None,
                    verdict_doc=verdict_doc if isinstance(verdict_doc, dict) else None,
                    prd_doc=prd_doc if isinstance(prd_doc, dict) else None,
                    lab_doc=lab_doc if isinstance(lab_doc, dict) else None,
                    checklist_doc=fc_doc if isinstance(fc_doc, dict) else None,
                )
                hit_id = self._find_match_id(items, task_id=task_id, fingerprint=derived["fingerprint"])
                if hit_id:
                    cur = items[hit_id]
                    user_locks = set(cur.get("user_locked_fields") or [])
                    # 刷新派生数据，但严格保留用户手工编辑过的收藏/漏斗/标签/淘汰/备注/首判快照
                    for k, v in derived.items():
                        if k in ("funnel_stage", "funnel_label", "product_type", "reject_category", "reject_category_label", "reject_reason") and k in user_locks:
                            continue
                        if k in ("purchase_price_cny", "recommended_supplier", "supplier_moq", "launch_window", "latest_start_date", "first_batch_qty") and k in user_locks:
                            continue
                        if v is not None and v != "":
                            cur[k] = v
                    cur["task_id"] = task_id
                    cur.setdefault("links", {})["task_id"] = task_id
                    if not cur.get("initial_snapshot"):
                        cur["initial_snapshot"] = self._make_initial_snapshot(cur, now_s)
                    cur["updated_at"] = cur.get("updated_at") or derived.get("run_created_at") or now_s
                    synced += 1
                else:
                    lid = sl.make_ledger_id(f"task::{task_id}::{derived['fingerprint']}")
                    while lid in items:
                        lid = sl.make_ledger_id(f"{lid}::{now_s}::{len(items)}")
                    rec = {
                        "ledger_id": lid,
                        "starred": False,
                        "tags": [],
                        "notes": "",
                        "user_locked_fields": [],
                        "links": {"task_id": task_id},
                        "version": 1,
                        "created_at": derived.get("run_created_at") or now_s,
                        "updated_at": derived.get("run_created_at") or now_s,
                        **derived,
                    }
                    rec["initial_snapshot"] = self._make_initial_snapshot(rec, rec["created_at"])
                    items[lid] = rec
                    created += 1
                    synced += 1
            if synced > 0 or not STORE_PATH.is_file():
                self._save(store, now=now_s)
        return {"synced": synced, "created": created}

    def upsert_entry(self, payload: Dict[str, Any], *, now: Any = None) -> Dict[str, Any]:
        """从任意入口（Run / Discovery / Radar / Reverse / Calendar / Manual）一键收藏或入账并按指纹去重归并。"""
        raw = dict(payload or {})
        now_s = sl.now_iso(now)
        task_id = str(raw.get("task_id") or "").strip()

        # 若传入了 task_id，先同步该 run 的完整派生字段
        derived: Dict[str, Any] = {}
        if task_id:
            d = _safe_run_dir(task_id)
            if d and (d / "run.json").is_file():
                derived = sl.build_entry_from_run(
                    task_id=task_id,
                    run_doc=read_json(d / "run.json", default={}) or {},
                    facts_doc=read_json(d / "facts.json", default=None),
                    verdict_doc=read_json(d / "verdict.json", default=None),
                    prd_doc=read_json(d / "prd_sampling.json", default=None),
                    lab_doc=read_json(d / "method_lab.json", default=None),
                    checklist_doc=read_json(d / "factory_checklist.json", default=None),
                )

        site = str(raw.get("site") or derived.get("site") or "US").strip().upper() or "US"
        title = str(raw.get("title") or derived.get("title") or raw.get("keyword") or "").strip()
        keyword = str(raw.get("keyword") or derived.get("keyword") or "").strip()
        asin = str(raw.get("asin") or derived.get("asin") or "").strip().upper()
        if not title and not keyword and not asin:
            raise ValueError("入账至少需要提供产品标题、关键词或 ASIN")
        if not title:
            title = keyword or asin

        fp = sl.make_fingerprint(site=site, asin=asin, keyword=keyword, title=title)

        with lock_for(STORE_PATH):
            store = self._load()
            items = store["items"]
            hit_id = self._find_match_id(items, task_id=task_id, fingerprint=fp)

            if hit_id:
                rec = items[hit_id]
                rec["version"] = int(rec.get("version") or 1) + 1
                if task_id:
                    rec["task_id"] = task_id
                if derived:
                    for k, v in derived.items():
                        if v is not None and v != "" and k not in set(rec.get("user_locked_fields") or []):
                            rec[k] = v
                if raw.get("starred") is not None:
                    rec["starred"] = bool(raw["starred"])
                if raw.get("funnel_stage") and raw["funnel_stage"] in sl.FUNNEL_STAGE_MAP:
                    rec["funnel_stage"] = raw["funnel_stage"]
                    rec["funnel_label"] = sl.FUNNEL_STAGE_MAP[raw["funnel_stage"]]
                    self._lock_fields(rec, ["funnel_stage", "funnel_label"])
                if raw.get("product_type") in sl.PRODUCT_TYPES:
                    rec["product_type"] = raw["product_type"]
                    self._lock_fields(rec, ["product_type"])
                if isinstance(raw.get("tags"), list):
                    merged_tags = list(dict.fromkeys([*(rec.get("tags") or []), *(str(t).strip() for t in raw["tags"] if str(t).strip())]))
                    rec["tags"] = merged_tags[:20]
                if raw.get("notes"):
                    rec["notes"] = str(raw["notes"]).strip()[:1000]
                if isinstance(raw.get("links"), dict):
                    rec.setdefault("links", {}).update({k: v for k, v in raw["links"].items() if v})
                if raw.get("source_channel") and not rec.get("source_channel"):
                    rec["source_channel"] = str(raw["source_channel"])[:80]
                if raw.get("core_reason") and not rec.get("core_reason"):
                    rec["core_reason"] = str(raw["core_reason"])[:500]
                if raw.get("sale_price_usd") is not None and rec.get("sale_price_usd") is None:
                    rec["sale_price_usd"] = sl._f(raw.get("sale_price_usd"))
                if raw.get("growth_state") and raw["growth_state"] in dgg.GROWTH_STATES and rec.get("growth_state") in (None, "", "pending_verification"):
                    rec["growth_state"] = raw["growth_state"]
                    rec["growth_state_label"] = dgg.GROWTH_STATES[raw["growth_state"]]
                if raw.get("pseudo_demand_status") and rec.get("pseudo_demand_status") in (None, "", "pending"):
                    rec["pseudo_demand_status"] = raw["pseudo_demand_status"]
                    rec["pseudo_demand_label"] = dgg.PSEUDO_STATUS_LABELS.get(raw["pseudo_demand_status"], raw["pseudo_demand_status"])
                rec["updated_at"] = now_s
                self._save(store, now=now_s)
                return {"created": False, "merged": True, "item": deepcopy(rec)}

            # 新建台账条目
            funnel = str(raw.get("funnel_stage") or derived.get("funnel_stage") or ("deep_verifying" if task_id else "saved_lead"))
            if funnel not in sl.FUNNEL_STAGE_MAP:
                funnel = "saved_lead"
            prod_type = str(raw.get("product_type") or derived.get("product_type") or sl.infer_product_type(title, keyword, str(raw.get("method_pack_id") or ""), sl._f(raw.get("sale_price_usd"))))
            if prod_type not in sl.PRODUCT_TYPES:
                prod_type = "标品"
            growth_st = str(raw.get("growth_state") or derived.get("growth_state") or "pending_verification")
            if growth_st not in dgg.GROWTH_STATES:
                growth_st = "pending_verification"
            pseudo_st = str(raw.get("pseudo_demand_status") or derived.get("pseudo_demand_status") or "pending")
            rej_cat = str(raw.get("reject_category") or derived.get("reject_category") or "")
            if rej_cat and rej_cat not in sl.REJECT_CATEGORY_MAP:
                rej_cat = "other"

            lid = sl.make_ledger_id(f"{fp}::{task_id or now_s}")
            while lid in items:
                lid = sl.make_ledger_id(f"{lid}::{len(items)}")

            rec = {
                "ledger_id": lid,
                "fingerprint": fp,
                "task_id": task_id or None,
                "title": title[:120],
                "keyword": keyword[:120],
                "asin": asin,
                "site": site,
                "source_channel": str(raw.get("source_channel") or derived.get("source_channel") or "手动/线索收藏")[:80],
                "product_type": prod_type,
                "starred": bool(raw.get("starred", True if not task_id else False)),
                "tags": list(dict.fromkeys(str(t).strip() for t in (raw.get("tags") or []) if str(t).strip()))[:20],
                "funnel_stage": funnel,
                "funnel_label": sl.FUNNEL_STAGE_MAP[funnel],
                "verdict": str(raw.get("verdict") or derived.get("verdict") or "待验证"),
                "points": sl._f(raw.get("points") if raw.get("points") is not None else derived.get("points")),
                "core_reason": str(raw.get("core_reason") or derived.get("core_reason") or "已收入选品台账，待进入加工台核验真实需求与利润账")[:500],
                "pain_summary": str(raw.get("pain_summary") or derived.get("pain_summary") or "待补亚马逊 1–5 星评论样本")[:300],
                "must_keep_summary": str(raw.get("must_keep_summary") or derived.get("must_keep_summary") or "—")[:200],
                "pseudo_demand_status": pseudo_st,
                "pseudo_demand_label": dgg.PSEUDO_STATUS_LABELS.get(pseudo_st, pseudo_st),
                "pseudo_demand_summary": str(raw.get("pseudo_demand_summary") or derived.get("pseudo_demand_summary") or "")[:300],
                "method_pack_id": str(raw.get("method_pack_id") or derived.get("method_pack_id") or "starsky-s1-quick"),
                "method_pack_name": str(raw.get("method_pack_name") or derived.get("method_pack_name") or "星空 S1 快速版"),
                "xp_cards": list(dict.fromkeys(raw.get("xp_cards") or derived.get("xp_cards") or [])),
                "growth_state": growth_st,
                "growth_state_label": dgg.GROWTH_STATES[growth_st],
                "sale_price_usd": sl._f(raw.get("sale_price_usd") if raw.get("sale_price_usd") is not None else derived.get("sale_price_usd")),
                "purchase_price_cny": sl._f(raw.get("purchase_price_cny") if raw.get("purchase_price_cny") is not None else derived.get("purchase_price_cny")),
                "pre_ad_ceiling_cny": sl._f(raw.get("pre_ad_ceiling_cny") if raw.get("pre_ad_ceiling_cny") is not None else derived.get("pre_ad_ceiling_cny")),
                "after_ad_ceiling_cny": sl._f(raw.get("after_ad_ceiling_cny") if raw.get("after_ad_ceiling_cny") is not None else derived.get("after_ad_ceiling_cny")),
                "fba_fee_usd": sl._f(raw.get("fba_fee_usd") if raw.get("fba_fee_usd") is not None else derived.get("fba_fee_usd")),
                "freight_usd": sl._f(raw.get("freight_usd") if raw.get("freight_usd") is not None else derived.get("freight_usd")),
                "is_estimated_logistics": bool(raw.get("is_estimated_logistics") if raw.get("is_estimated_logistics") is not None else derived.get("is_estimated_logistics", False)),
                "pre_ad_margin_pct": sl._f(raw.get("pre_ad_margin_pct") if raw.get("pre_ad_margin_pct") is not None else derived.get("pre_ad_margin_pct")),
                "after_ad_margin_pct": sl._f(raw.get("after_ad_margin_pct") if raw.get("after_ad_margin_pct") is not None else derived.get("after_ad_margin_pct")),
                "net_profit_after_ad_usd": sl._f(raw.get("net_profit_after_ad_usd") if raw.get("net_profit_after_ad_usd") is not None else derived.get("net_profit_after_ad_usd")),
                "recommended_supplier": str(raw.get("recommended_supplier") or derived.get("recommended_supplier") or "")[:80],
                "supplier_grade": str(raw.get("supplier_grade") or derived.get("supplier_grade") or "")[:40],
                "supplier_moq": sl._int(raw.get("supplier_moq") if raw.get("supplier_moq") is not None else derived.get("supplier_moq")),
                "gate_a_status": str(raw.get("gate_a_status") or derived.get("gate_a_status") or "未启动"),
                "gate_b_status": str(raw.get("gate_b_status") or derived.get("gate_b_status") or "未启动"),
                "launch_window": str(raw.get("launch_window") or derived.get("launch_window") or "待结合选品日历定档")[:100],
                "latest_start_date": str(raw.get("latest_start_date") or derived.get("latest_start_date") or "")[:20],
                "first_batch_qty": sl._int(raw.get("first_batch_qty") if raw.get("first_batch_qty") is not None else derived.get("first_batch_qty")),
                "first_batch_budget_cny": sl._f(raw.get("first_batch_budget_cny") if raw.get("first_batch_budget_cny") is not None else derived.get("first_batch_budget_cny")),
                "zero_recovery_max_loss_cny": sl._f(raw.get("zero_recovery_max_loss_cny") if raw.get("zero_recovery_max_loss_cny") is not None else derived.get("zero_recovery_max_loss_cny")),
                "reject_category": rej_cat,
                "reject_category_label": sl.REJECT_CATEGORY_MAP.get(rej_cat, ""),
                "reject_reason": str(raw.get("reject_reason") or derived.get("reject_reason") or "")[:500],
                "guardrail_checks": derived.get("guardrail_checks") or [],
                "in_method_lab_pool": bool(derived.get("in_method_lab_pool", False)),
                "notes": str(raw.get("notes") or "")[:1000],
                "user_locked_fields": [],
                "links": {
                    **({"task_id": task_id} if task_id else {}),
                    **(raw.get("links") if isinstance(raw.get("links"), dict) else {}),
                },
                "version": 1,
                "created_at": now_s,
                "updated_at": now_s,
            }
            rec["initial_snapshot"] = self._make_initial_snapshot(rec, now_s)
            items[lid] = rec
            self._save(store, now=now_s)
            return {"created": True, "merged": False, "item": deepcopy(rec)}

    def sync_factory_checklist(
        self,
        *,
        task_id: str,
        checklist_doc: Dict[str, Any],
        advance_stage: bool = True,
        now: Any = None,
    ) -> Dict[str, Any]:
        """将单品报告中的工厂沟通与拿样小改清单进度/备注联动写入选品台账。"""
        from app.core import factory_checklist as fc_mod

        now_s = sl.now_iso(now)
        fc_sum = fc_mod.summarize_checklist(checklist_doc)
        self.sync_from_runs(now=now_s)
        with lock_for(STORE_PATH):
            store = self._load()
            items = store["items"]
            lid = self._find_match_id(items, task_id=task_id)
            if not lid:
                res = self.upsert_entry({"task_id": task_id, "title": checklist_doc.get("title") or task_id, "site": checklist_doc.get("market") or "US"}, now=now_s)
                store = self._load()
                items = store["items"]
                lid = res["item"]["ledger_id"]
            rec = items[lid]
            rec["factory_checklist_done"] = fc_sum["done"]
            rec["factory_checklist_total"] = fc_sum["total"]
            rec["factory_follow_up_note"] = fc_sum["follow_up_note"]
            summary_tag = f"工厂拿样清单 {fc_sum['done']}/{fc_sum['total']}" + (f" · {fc_sum['follow_up_note']}" if fc_sum["follow_up_note"] else "")
            if fc_sum["follow_up_note"] or fc_sum["done"] > 0:
                existing_note = str(rec.get("notes") or "").strip()
                prefix = "[工厂跟进] "
                lines = [ln for ln in existing_note.splitlines() if not ln.startswith(prefix)]
                lines.append(prefix + summary_tag)
                rec["notes"] = "\n".join(lines)[:1000]
            if advance_stage and fc_sum["done"] > 0 and rec.get("funnel_stage") in ("saved_lead", "deep_verifying"):
                rec["funnel_stage"] = "sampling_quoting"
                rec["funnel_label"] = sl.FUNNEL_STAGE_MAP["sampling_quoting"]
                self._lock_fields(rec, ["funnel_stage", "funnel_label"])
            rec["updated_at"] = now_s
            self._save(store, now=now_s)
            return deepcopy(rec)

    @staticmethod
    def _lock_fields(rec: Dict[str, Any], keys: List[str]) -> None:
        locked = list(rec.get("user_locked_fields") or [])
        for k in keys:
            if k not in locked:
                locked.append(k)
        rec["user_locked_fields"] = locked

    def patch_entry(self, ledger_id: str, patch: Dict[str, Any], *, now: Any = None) -> Dict[str, Any]:
        now_s = sl.now_iso(now)
        p = dict(patch or {})
        with lock_for(STORE_PATH):
            store = self._load()
            rec = store["items"].get(ledger_id)
            if not rec:
                raise FileNotFoundError(f"未找到台账条目：{ledger_id}")
            if "starred" in p and p["starred"] is not None:
                rec["starred"] = bool(p["starred"])
            if "funnel_stage" in p and p["funnel_stage"] is not None:
                fs = str(p["funnel_stage"]).strip()
                if fs not in sl.FUNNEL_STAGE_MAP:
                    raise ValueError(f"未知漏斗阶段：{fs}")
                rec["funnel_stage"] = fs
                rec["funnel_label"] = sl.FUNNEL_STAGE_MAP[fs]
                self._lock_fields(rec, ["funnel_stage", "funnel_label"])
            if "product_type" in p and p["product_type"] is not None:
                pt = str(p["product_type"]).strip()
                if pt not in sl.PRODUCT_TYPES:
                    raise ValueError(f"未知产品类型：{pt}")
                rec["product_type"] = pt
                self._lock_fields(rec, ["product_type"])
            if "tags" in p and isinstance(p["tags"], list):
                rec["tags"] = list(dict.fromkeys(str(t).strip() for t in p["tags"] if str(t).strip()))[:20]
            if "reject_category" in p and p["reject_category"] is not None:
                rc = str(p["reject_category"]).strip()
                if rc and rc not in sl.REJECT_CATEGORY_MAP:
                    raise ValueError(f"未知淘汰分类：{rc}")
                rec["reject_category"] = rc
                rec["reject_category_label"] = sl.REJECT_CATEGORY_MAP.get(rc, "")
                self._lock_fields(rec, ["reject_category", "reject_category_label"])
            if "reject_reason" in p and p["reject_reason"] is not None:
                rec["reject_reason"] = str(p["reject_reason"]).strip()[:500]
                self._lock_fields(rec, ["reject_reason"])
            if "notes" in p and p["notes"] is not None:
                rec["notes"] = str(p["notes"]).strip()[:1000]
            for num_k in ("purchase_price_cny", "sale_price_usd", "fba_fee_usd", "freight_usd"):
                if num_k in p and p[num_k] is not None:
                    rec[num_k] = sl._f(p[num_k])
                    self._lock_fields(rec, [num_k])
            for int_k in ("supplier_moq", "first_batch_qty"):
                if int_k in p and p[int_k] is not None:
                    rec[int_k] = sl._int(p[int_k])
                    self._lock_fields(rec, [int_k])
            for str_k in ("recommended_supplier", "launch_window", "latest_start_date"):
                if str_k in p and p[str_k] is not None:
                    rec[str_k] = str(p[str_k]).strip()[:120]
                    self._lock_fields(rec, [str_k])

            rec["version"] = int(rec.get("version") or 1) + 1
            rec["updated_at"] = now_s
            self._save(store, now=now_s)
            return deepcopy(rec)

    def delete_entry(self, ledger_id: str) -> Dict[str, Any]:
        with lock_for(STORE_PATH):
            store = self._load()
            if ledger_id not in store["items"]:
                raise FileNotFoundError(f"未找到台账条目：{ledger_id}")
            store["items"].pop(ledger_id)
            self._save(store)
        return {"deleted": ledger_id}

    def list_entries(
        self,
        *,
        sync: bool = True,
        funnel_stage: Optional[str] = None,
        starred: Optional[bool] = None,
        product_type: Optional[str] = None,
        verdict: Optional[str] = None,
        growth_state: Optional[str] = None,
        site: Optional[str] = None,
        q: Optional[str] = None,
    ) -> Dict[str, Any]:
        if sync:
            self.sync_from_runs()
        store = self._load()
        all_items = list(store["items"].values())
        all_items.sort(key=lambda x: (not bool(x.get("starred")), str(x.get("updated_at") or "")), reverse=False)
        # 按收藏优先 + 更新时间倒序
        all_items.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
        all_items.sort(key=lambda x: 0 if x.get("starred") else 1)

        counts_by_stage = {s["id"]: 0 for s in sl.FUNNEL_STAGES}
        starred_count = 0
        for it in all_items:
            st = it.get("funnel_stage") or "saved_lead"
            counts_by_stage[st] = counts_by_stage.get(st, 0) + 1
            if it.get("starred"):
                starred_count += 1

        kw = str(q or "").strip().lower()
        filtered: List[Dict[str, Any]] = []
        for it in all_items:
            if funnel_stage and it.get("funnel_stage") != funnel_stage:
                continue
            if starred is True and not it.get("starred"):
                continue
            if product_type and it.get("product_type") != product_type:
                continue
            if verdict and it.get("verdict") != verdict:
                continue
            if growth_state and it.get("growth_state") != growth_state:
                continue
            if site and str(it.get("site") or "").upper() != site.strip().upper():
                continue
            if kw:
                hay = " ".join(str(it.get(k) or "") for k in ("title", "keyword", "asin", "ledger_id", "task_id", "pain_summary", "recommended_supplier", "notes", "reject_reason")).lower()
                if kw not in hay and not any(kw in str(t).lower() for t in (it.get("tags") or [])):
                    continue
            filtered.append(deepcopy(it))

        return {
            "items": filtered,
            "total": len(all_items),
            "filtered_count": len(filtered),
            "starred_count": starred_count,
            "counts_by_stage": counts_by_stage,
            "updated_at": store.get("updated_at"),
        }

    def get_entry(self, ledger_id: str) -> Dict[str, Any]:
        store = self._load()
        rec = store["items"].get(ledger_id)
        if not rec:
            raise FileNotFoundError(f"未找到台账条目：{ledger_id}")
        item = deepcopy(rec)
        # 水合单品完整分析档案（从关联运行目录只读拼装四板块）
        facts: Dict[str, Any] = {}
        verdict: Dict[str, Any] = {}
        prd_doc: Optional[Dict[str, Any]] = None
        if item.get("task_id"):
            d = _safe_run_dir(str(item["task_id"]))
            if d:
                fdoc = read_json(d / "facts.json", default={}) or {}
                facts = fdoc.get("facts") if isinstance(fdoc, dict) else {}
                vdoc = read_json(d / "verdict.json", default={}) or {}
                verdict = vdoc.get("verdict") if isinstance(vdoc, dict) else {}
                pdoc = read_json(d / "prd_sampling.json", default=None)
                prd_doc = pdoc if isinstance(pdoc, dict) else None

        reuse_tpl = sl.extract_reusable_template(item, facts=facts, prd_doc=prd_doc)
        return {
            "item": item,
            "archive": {
                "demand_insight": facts.get("customer_demand_insight"),
                "growth_diagnosis": facts.get("demand_growth_diagnosis") or dgg.diagnose_demand_and_growth(facts, prd_doc=prd_doc),
                "three_scenarios": facts.get("three_scenario_economics"),
                "cost_model_summary": (facts.get("cost_model") or {}).get("summary") if isinstance(facts.get("cost_model"), dict) else None,
                "factory_shortlist": ((facts.get("factory_score") or {}).get("shortlist") or [])[:5] if isinstance(facts.get("factory_score"), dict) else [],
                "prd_gates": (prd_doc or {}).get("gates") if isinstance(prd_doc, dict) else None,
                "prd_supplier_7d": (prd_doc or {}).get("supplier_7d") if isinstance(prd_doc, dict) else None,
                "guardrail_checks": verdict.get("guardrail_checks") or item.get("guardrail_checks") or [],
            },
            "reuse_template": reuse_tpl,
        }

    def get_reuse_template(self, ledger_id: str) -> Dict[str, Any]:
        return self.get_entry(ledger_id)["reuse_template"]

    def export_xlsx(self, **filters: Any) -> bytes:
        res = self.list_entries(**filters)
        return sl.build_xlsx_bytes(res["items"])

    def export_csv(self, **filters: Any) -> bytes:
        res = self.list_entries(**filters)
        return sl.build_csv_bytes(res["items"])

    def meta(self) -> Dict[str, Any]:
        return {
            "funnel_stages": sl.FUNNEL_STAGES,
            "product_types": sl.PRODUCT_TYPES,
            "reject_categories": sl.REJECT_CATEGORIES,
            "growth_states": [{"id": k, "label": v} for k, v in dgg.GROWTH_STATES.items()],
        }


selection_ledger_service = SelectionLedgerService()
