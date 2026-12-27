# -*- coding: utf-8 -*-
"""P0-3 微创新 PRD 与双闸口打样规格编排持久化服务。

核心约束：
1. 落盘至 data_storage/runs/{task_id}/prd_sampling.json；历史运行不含该文件时完全零影响。
2. 同步写入同目录 verdict.json 的平级只读字段 shadow_observations（只更新 OBS-P03-* 条目，
   严禁污染 rules / verdict / coverage / hard_blockers）。
3. 零额度回填（PATCH）：允许回填样品缺陷台账、厂家核实回执、实测包规、官方合规结论并重算双闸口/P75/大货锁。
"""
from __future__ import annotations

import datetime
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core import compliance_checklist as comp_mod
from app.core import cost_engine as cost_mod
from app.core import sampling_prd as sp_mod
from app.core.config import settings
from app.core.jsonio import read_json, write_json
from app.repository.storage import task_repository

PRD_FILENAME = "prd_sampling.json"


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _safe_task_id(task_id: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_\-]{1,64}", str(task_id or "").strip()))


def _p75(values: List[float]) -> Optional[float]:
    nums = sorted(v for v in values if v is not None and v > 0)
    if not nums:
        return None
    if len(nums) == 1:
        return round(nums[0], 2)
    pos = (len(nums) - 1) * 0.75
    lo = int(pos)
    hi = min(lo + 1, len(nums) - 1)
    return round(nums[lo] + (nums[hi] - nums[lo]) * (pos - lo), 2)


def _deep_merge(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in (patch or {}).items():
        if v is None:
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class SamplingPrdService:
    def _run_dir(self, task_id: str) -> Path:
        if not _safe_task_id(task_id):
            raise ValueError(f"非法 task_id：{task_id}")
        task = task_repository.get_task(task_id)
        if task and task.run_dir:
            p = Path(task.run_dir).expanduser()
            if p.is_dir():
                return p
        base = settings.RUNS_DIR.resolve()
        candidate = (base / task_id).resolve()
        if base not in candidate.parents:
            raise ValueError(f"非法运行路径：{task_id}")
        return candidate

    def _prd_path(self, task_id: str) -> Path:
        return self._run_dir(task_id) / PRD_FILENAME

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        """只读获取 prd_sampling.json（不存在返回 None，不影响历史运行）。"""
        try:
            path = self._prd_path(task_id)
        except ValueError:
            return None
        if not path.is_file():
            return None
        doc = read_json(path, default=None)
        return doc if isinstance(doc, dict) else None

    def _seed_input_from_run(self, task_id: str, run_dir: Path) -> Dict[str, Any]:
        """从运行目录 facts.json 与 task 元数据提取初始 P0-3 输入骨架（只搬事实，绝不编造）。"""
        task = task_repository.get_task(task_id)
        facts_doc = read_json(run_dir / "facts.json", default={}) or {}
        facts = facts_doc.get("facts") if isinstance(facts_doc, dict) else {}
        if not isinstance(facts, dict):
            facts = {}

        site = str((task.target_market if task else None) or facts.get("site") or "US").upper()
        title = str((task.title if task else None) or facts.get("keyword_zh") or facts.get("keyword") or task_id).strip()
        keyword = str(facts.get("keyword") or title).strip()

        # 竞品价带 P75 与直竞样本
        comp_rows = [c for c in (facts.get("top_competitors_sample") or []) if isinstance(c, dict)]
        comp_prices = [float(c["price"]) for c in comp_rows if isinstance(c.get("price"), (int, float)) and float(c["price"]) > 0]
        p75_price = _p75(comp_prices)
        if p75_price is None and isinstance(facts.get("avg_price_usd"), (int, float)):
            p75_price = round(float(facts["avg_price_usd"]), 2)

        competitors = [
            {
                "asin": str(c.get("asin") or f"COMP-{i:02d}"),
                "title": str(c.get("title") or c.get("asin") or f"竞品 {i}"),
                "price_usd": c.get("price"),
                "form_match": True,
                "task_match": True,
                "price_band_match": True,
                "purchase_reason_match": True,
            }
            for i, c in enumerate(comp_rows[:20], 1)
        ]

        # 1688 供应商短名单 → 7 维缺证护栏初态（scores_complete=False）
        fs = facts.get("factory_score") if isinstance(facts.get("factory_score"), dict) else {}
        shortlist = [s for s in (fs.get("shortlist") or []) if isinstance(s, dict)]
        suppliers: List[Dict[str, Any]] = []
        for idx, s in enumerate(shortlist[:10], 1):
            dim_scores = {
                str(d.get("key")): d.get("score")
                for d in (s.get("dimensions") or [])
                if isinstance(d, dict) and d.get("key")
            }
            suppliers.append({
                "supplier_id": str(s.get("offer_id") or f"SUP-{idx:02d}"),
                "name": str(s.get("supplier") or s.get("company") or s.get("title") or f"1688工厂 {idx}")[:60],
                "proofs": {
                    "business_license": False,
                    "target_sku_tax_quote": False,
                    "sample_qc": False,
                    "lead_time_confirmed": False,
                    "ip_image_ownership": False,
                },
                "dimension_scores": dim_scores,
            })

        # 成本初始值（显式标注来源层级，绝不冒充 actual）
        cost_model = facts.get("cost_model") if isinstance(facts.get("cost_model"), dict) else {}
        cm_inputs = cost_model.get("inputs") if isinstance(cost_model.get("inputs"), dict) else {}
        ex_cny = facts.get("supply_price_cny_median") or cm_inputs.get("purchase_cost_cny")
        fba_usd = facts.get("fba_fee_usd")
        freight_usd = facts.get("freight_usd")
        cpc_sources: List[Dict[str, Any]] = []
        if cm_inputs.get("cpc_local"):
            cpc_sources.append({"source": "cost_model", "cpc_usd": cm_inputs.get("cpc_local")})

        cost_seed: Dict[str, Any] = {
            "site": site,
            "target_margin_pct": cm_inputs.get("target_margin_pct") or 35.0,
            "same_form_p75_price_usd": p75_price,
            "ex_factory_cny": ex_cny,
            "fba_fee_usd": fba_usd,
            "freight_usd": freight_usd,
            "cpc_sources": cpc_sources,
            "input_sources": {
                "ex_factory_cny": "page" if ex_cny is not None else "missing",
                "fba_fee_usd": "scenario" if fba_usd is not None else "missing",
                "freight_usd": "scenario" if freight_usd is not None else "missing",
            },
        }
        if facts.get("sale_price_usd"):
            cost_seed["target_price_usd"] = facts.get("sale_price_usd")

        # 合规五维尺子种子（基于 compliance_checklist 增量 helper）
        comp_seed = comp_mod.evaluate_five_dim_ruler(
            market=site,
            text=f"{title} {keyword}",
            keyword=keyword,
        )

        # 产品 CT 初始骨架
        ct_attrs: List[Dict[str, Any]] = []
        if facts.get("keyword"):
            ct_attrs.append({"field": "核心英文词", "value": facts.get("keyword"), "source_tier": "page_text"})
        if facts.get("image_category"):
            ct_attrs.append({"field": "识图品类", "value": facts.get("image_category"), "source_tier": "image_inferred"})

        # 自动承接主流程拉取并分层的 1–5 星亚马逊评论与双分母痛点（XP-14/32/04）
        demand_ins = facts.get("customer_demand_insight") if isinstance(facts.get("customer_demand_insight"), dict) else {}
        seeded_reviews = [r for r in (demand_ins.get("review_rows_for_prd") or []) if isinstance(r, dict)]
        seeded_pains = [p for p in (demand_ins.get("pain_points_for_prd") or []) if isinstance(p, dict)]
        seeded_must_keep = list(demand_ins.get("must_keep_values") or [])
        seeded_core_task = str(demand_ins.get("core_buying_job") or "")

        return {
            "site": site,
            "product_name": title,
            "ontology": {
                "product_identity": title,
                "core_task": seeded_core_task,
                "target_user": "",
                "usage_scene": "",
                "structure_slots": [],
                "failure_boundaries": [],
                "must_keep_values": seeded_must_keep,
            },
            "reviews": seeded_reviews,
            "competitors": competitors,
            "direct_competitor_count": len(competitors) if competitors else None,
            "total_competitors_scanned": facts.get("visible_asin_count") or (len(competitors) if competitors else None),
            "pain_points": seeded_pains,
            "gap_candidates": [],
            "sampling_actions": [],
            "traceability_chain": [],
            "product_ct": {
                "is_what": [title] if title else [],
                "is_not_what": [],
                "attributes": ct_attrs,
                "page_mixed_price_cny": facts.get("supply_price_cny_median"),
                "target_sku_tiered_quotes": [],
            },
            "suppliers": suppliers,
            "cost_p75": cost_seed,
            "compliance_5d": {
                "dimensions": comp_seed.get("dimensions") or {},
                "required_changes": comp_seed.get("required_changes") or [],
                "compliance_blacklist_terms": comp_seed.get("compliance_blacklist_terms") or [],
            },
            "gate_a": {"sample_received": False, "defects": [], "pain_ab_tests": [], "high_star_retention_checks": [], "key_claim_test_reports": []},
            "gate_b": {},
        }

    def _sync_shadow_observations(self, run_dir: Path, p03_obs: List[Dict[str, Any]]) -> None:
        """同步写入 verdict.json 平级只读 shadow_observations，绝不改写主结论/规则/覆盖率。"""
        vpath = run_dir / "verdict.json"
        if not vpath.is_file():
            return
        vdoc = read_json(vpath, default=None)
        if not isinstance(vdoc, dict):
            return
        existing = [
            x for x in (vdoc.get("shadow_observations") or [])
            if isinstance(x, dict) and not str(x.get("rule_id") or "").startswith("OBS-P03-")
        ]
        # 确保每条观察态均严格 observe_only=True
        clean_p03 = [{**x, "observe_only": True} for x in (p03_obs or []) if isinstance(x, dict)]
        vdoc["shadow_observations"] = existing + clean_p03
        write_json(vpath, vdoc, indent=1)

    def build(self, task_id: str, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """基于运行 facts.json + 可选覆盖参数构建并落盘 prd_sampling.json（零选品额度消耗）。"""
        run_dir = self._run_dir(task_id)
        if not run_dir.is_dir():
            raise FileNotFoundError(f"运行目录不存在：{task_id}")
        if not (run_dir / "facts.json").is_file() and not (run_dir / "verdict.json").is_file():
            raise FileNotFoundError(f"运行缺少 facts.json/verdict.json：{task_id}")

        seed = self._seed_input_from_run(task_id, run_dir)
        merged_input = _deep_merge(seed, overrides or {})
        # 若 cost_p75 带站点费率口径，先走 cost_engine 增量封装补齐默认税率/佣金
        if isinstance(merged_input.get("cost_p75"), dict):
            table = cost_mod.load_fee_table(merged_input["cost_p75"].get("site") or merged_input.get("site"))
            merged_input["cost_p75"].setdefault("cny_per_usd", table["cny_per_usd"])
            merged_input["cost_p75"].setdefault("referral_rate", table["referral_rate"])
            merged_input["cost_p75"].setdefault("return_rate", table["return_rate"])

        evaluated = sp_mod.evaluate_sampling_prd(merged_input)
        now = _now()
        prev = self.get(task_id) or {}
        doc = {
            "task_id": task_id,
            "created_at": prev.get("created_at") or now,
            "updated_at": now,
            "input": merged_input,
            **evaluated,
        }
        write_json(run_dir / PRD_FILENAME, doc, indent=1)
        self._sync_shadow_observations(run_dir, doc.get("shadow_observations") or [])
        return doc

    def patch(self, task_id: str, patch_data: Dict[str, Any]) -> Dict[str, Any]:
        """零额度人工回填（样品缺陷台账/厂家核实/实测包规/官方合规结论等）并即时重算。"""
        run_dir = self._run_dir(task_id)
        if not run_dir.is_dir():
            raise FileNotFoundError(f"运行目录不存在：{task_id}")
        existing = self.get(task_id)
        if not existing:
            base_input = self._seed_input_from_run(task_id, run_dir)
            created_at = _now()
        else:
            base_input = dict(existing.get("input") or {})
            created_at = existing.get("created_at") or _now()

        merged_input = _deep_merge(base_input, patch_data or {})
        # 若回填了产品 CT 实测外包装三边 (cm) 与毛重 (kg)，自动重算 US FBA 尺寸档位并同步更新 cost_p75
        ct_in = merged_input.get("product_ct") if isinstance(merged_input.get("product_ct"), dict) else {}
        pkg_dims = ct_in.get("folded_package_dims_cm") if isinstance(ct_in.get("folded_package_dims_cm"), dict) else {}
        pkg_wt = ct_in.get("package_weight_kg")
        if all(pkg_dims.get(k) not in (None, "") for k in ("length", "width", "height")) and pkg_wt not in (None, ""):
            fba_est = cost_mod.estimate_us_fba_from_package(
                pkg_dims.get("length"), pkg_dims.get("width"), pkg_dims.get("height"), pkg_wt,
            )
            if fba_est.get("ok"):
                cp = dict(merged_input.get("cost_p75") or {})
                cp["fba_fee_usd"] = fba_est["fba_fee_usd"]
                if cp.get("freight_usd") in (None, "", 0, 0.0):
                    cp["freight_usd"] = fba_est["sea_freight_usd"]
                cp["package_dims_cm"] = dict(pkg_dims)
                cp["package_weight_kg"] = float(pkg_wt)
                cp["measured_size_tier"] = fba_est["size_tier"]
                cp["measured_fba_note"] = fba_est["note"]
                src_map = dict(cp.get("input_sources") or {})
                src_map["fba_fee_usd"] = "actual"
                src_map["freight_usd"] = "actual" if src_map.get("freight_usd") == "actual" else "scenario"
                cp["input_sources"] = src_map
                # 生成当前包规与厚度压缩 -2cm 对比情景，直接展示在 P75 面板
                h_cm = float(pkg_dims["height"])
                l_cm = float(pkg_dims["length"])
                w_cm = float(pkg_dims["width"])
                scenarios_in = [
                    {
                        "name": f"实测当前包规（{l_cm:g}×{w_cm:g}×{h_cm:g}cm · {fba_est['size_tier']}）",
                        "length_cm": l_cm, "width_cm": w_cm, "height_cm": h_cm,
                        "weight_kg": float(pkg_wt),
                        "fba_fee_usd": fba_est["fba_fee_usd"],
                        "freight_usd": cp.get("freight_usd") or fba_est["sea_freight_usd"],
                    }
                ]
                if h_cm > 3.0:
                    comp_h = round(max(1.5, h_cm - 2.0), 1)
                    fba_comp = cost_mod.estimate_us_fba_from_package(l_cm, w_cm, comp_h, pkg_wt)
                    if fba_comp.get("ok"):
                        scenarios_in.append({
                            "name": f"压缩厚度方案（高 {comp_h:g}cm · {fba_comp['size_tier']}）",
                            "length_cm": l_cm, "width_cm": w_cm, "height_cm": comp_h,
                            "weight_kg": float(pkg_wt),
                            "fba_fee_usd": fba_comp["fba_fee_usd"],
                            "freight_usd": fba_comp["sea_freight_usd"],
                        })
                cp["packaging_scenarios"] = scenarios_in
                merged_input["cost_p75"] = cp

        evaluated = sp_mod.evaluate_sampling_prd(merged_input)
        doc = {
            "task_id": task_id,
            "created_at": created_at,
            "updated_at": _now(),
            "input": merged_input,
            **evaluated,
        }
        write_json(run_dir / PRD_FILENAME, doc, indent=1)
        self._sync_shadow_observations(run_dir, doc.get("shadow_observations") or [])
        return doc


sampling_prd_service = SamplingPrdService()
