# -*- coding: utf-8 -*-
"""上架前审核资质 & 海关出口/目的国清关「双清单」初筛引擎（规则命中，不联网）。

不做法律意见，只做上架前排查清单：
1. 根据产品标题/关键词/属性推断命中品类（儿童、带电、食品接触、木竹、化妆品等）；
2. 按目标站返回 Listing 审核/认证清单；
3. 返回中国出口报关单证 + 目的国清关单证；
4. 附目标站官方商标/专利/以图检索入口与通用商标陷阱词提醒。
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Any, Dict, List, Optional

import yaml

from app.core.config import settings

SUPPORTED_MARKETS = ("US", "UK", "DE", "JP", "CA", "AU")
_CACHE: Dict[str, tuple[float, Dict[str, Any]]] = {}


def checklist_path():
    return settings.BASE_DIR / "config" / "compliance" / "checklists.yaml"


def load_checklists() -> Dict[str, Any]:
    path = checklist_path()
    mtime = path.stat().st_mtime if path.is_file() else 0.0
    hit = _CACHE.get("all")
    if hit and hit[0] == mtime:
        return dict(hit[1])
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {} if path.is_file() else {}
    if not isinstance(doc, dict):
        doc = {}
    _CACHE["all"] = (mtime, doc)
    return dict(doc)


def normalize_market(market: Any) -> str:
    m = str(market or "US").strip().upper()
    if m == "GB":
        m = "UK"
    if m in ("GERMANY", "DEU", "EU"):
        m = "DE"
    return m if m in SUPPORTED_MARKETS else "US"


def _hit(text_l: str, keyword: str) -> bool:
    kw = str(keyword or "").strip().lower()
    if not kw:
        return False
    if re.search(r"[a-z0-9]", kw) and not re.search(r"[\u4e00-\u9fff]", kw):
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", text_l))
    return kw in text_l


def infer_attributes(text: str, explicit: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """返回每个属性的命中情况。explicit 可传 {attr: true/false} 覆盖（false 表示用户确认不属于该类）。"""
    rule_doc = load_checklists().get("attributes") or {}
    text_l = str(text or "").lower()
    out: Dict[str, Dict[str, Any]] = {}
    for attr, keywords in rule_doc.items():
        matches = [str(k) for k in (keywords or []) if _hit(text_l, str(k))]
        if isinstance(explicit, dict) and attr in explicit:
            val = explicit.get(attr)
            if val is False:
                out[attr] = {"hit": False, "forced": True, "evidence": []}
                continue
            if val is True:
                out[attr] = {"hit": True, "forced": True, "evidence": matches or ["用户确认"]}
                continue
        out[attr] = {"hit": bool(matches), "evidence": matches[:6]}
    return out


def _match_rules(rules: List[Dict[str, Any]], attrs: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    hits: List[Dict[str, Any]] = []
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        trig = [str(t) for t in (rule.get("triggers") or [])]
        baseline = "general" in trig or not trig
        matched_attrs = [t for t in trig if t != "general" and attrs.get(t, {}).get("hit")]
        if not baseline and not matched_attrs:
            continue
        evidence: List[str] = []
        for a in matched_attrs:
            toks = attrs.get(a, {}).get("evidence") or []
            evidence.append(f"{a}:{'/'.join(toks)}" if toks else a)
        hits.append({
            "id": rule.get("id"), "title": rule.get("title"), "light": rule.get("light") or "yellow",
            "status": "hit" if matched_attrs else "baseline",
            "triggers": trig, "matched_attributes": matched_attrs, "evidence": evidence,
            "documents": list(rule.get("documents") or []),
            "authority": rule.get("authority") or "",
            "action": rule.get("action") or "",
        })
    return hits


def build_links(market: str, keyword: str) -> Dict[str, Any]:
    doc = load_checklists()
    mkt = (doc.get("markets") or {}).get(market) or {}
    q = urllib.parse.quote_plus(str(keyword or "").strip() or "product")
    links: Dict[str, Any] = {"trademark": [], "patent": [], "image": []}
    for item in mkt.get("trademark_links") or []:
        links["trademark"].append({"name": item.get("name"), "url": item.get("url")})
    for item in mkt.get("patent_links") or []:
        links["patent"].append({"name": item.get("name"),
                                "url": str(item.get("url") or "").replace("{q}", q)})
    img = mkt.get("image_search")
    if isinstance(img, dict):
        links["image"].append({"name": img.get("name") or "Google Lens", "url": img.get("url")})
    links["trademark"].insert(0, {"name": "WIPO 全球品牌数据库（多国商标）", "url": "https://branddb.wipo.int/"})
    return links


def _dedupe(items: List[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for x in items:
        s = str(x).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def evaluate(market: str = "US", text: str = "", *, attributes: Optional[Dict[str, Any]] = None,
             keyword: str = "") -> Dict[str, Any]:
    code = normalize_market(market)
    doc = load_checklists()
    mkt = (doc.get("markets") or {}).get(code) or {}
    attrs = infer_attributes(text, attributes)
    hit_attrs = {k: v for k, v in attrs.items() if v.get("hit")}
    listing_all = _match_rules(mkt.get("listing_rules") or [], attrs)
    export_all = _match_rules(doc.get("shared_export") or [], attrs)
    import_all = _match_rules(mkt.get("customs_import") or [], attrs)

    text_l = str(text or "").lower()
    traps: List[Dict[str, Any]] = []
    for trap in doc.get("generic_trademark_traps") or []:
        term = str(trap.get("term") or "").strip()
        if term and _hit(text_l, term):
            traps.append({
                "term": term,
                "use_instead": trap.get("generic") or "",
                "owner": trap.get("owner") or "注册商标（需按类目核查）",
                "note": f"若指代通用品，改用建议通用名「{trap.get('generic') or '描述性名称'}」；若确为品牌正品需备授权书。",
            })

    listing = [x for x in listing_all if x["status"] == "hit"]
    listing_baseline = [x for x in listing_all if x["status"] == "baseline"]
    export_hit = [x for x in export_all if x["status"] == "hit"]
    export_base = [x for x in export_all if x["status"] == "baseline"]
    import_hit = [x for x in import_all if x["status"] == "hit"]
    import_base = [x for x in import_all if x["status"] == "baseline"]

    listing_docs = _dedupe([d for x in listing_all for d in x.get("documents") or []])
    export_docs = _dedupe([d for x in export_all for d in x.get("documents") or []])
    import_docs = _dedupe([d for x in import_all for d in x.get("documents") or []])
    actions = _dedupe([x.get("action") or "" for x in (listing_all + export_all + import_all)][:20])

    risk_level = "high" if any(x.get("light") == "red" for x in listing + export_hit + import_hit) else (
        "medium" if listing + export_hit + import_hit else "low")

    query = keyword or ""
    if not query:
        # 从文本中取最多 40 字作为检索词提示；用户可另行覆盖
        query = " ".join(str(text or "").split())[:40]

    return {
        "ok": True,
        "market": code,
        "market_label": mkt.get("label") or code,
        "query": query,
        "disclaimer": doc.get("disclaimer") or "初筛提示，不构成法律意见。",
        "version": doc.get("version") or "",
        "attributes": {k: {"hit": bool(v.get("hit")), "evidence": v.get("evidence") or []}
                       for k, v in attrs.items()},
        "hit_attributes": sorted(hit_attrs.keys()),
        "listing_items": listing,
        "listing_baseline": listing_baseline,
        "customs_export_items": export_hit,
        "customs_export_baseline": export_base,
        "customs_import_items": import_hit,
        "customs_import_baseline": import_base,
        "documents": {
            "listing": listing_docs,
            "export": export_docs,
            "import": import_docs,
        },
        "trademark_traps": traps,
        "links": build_links(code, query),
        "actions": actions,
        "risk_level": risk_level,
        "summary": {
            "listing_hits": len(listing),
            "export_hits": len(export_hit),
            "import_hits": len(import_hit),
            "doc_count": len(listing_docs) + len(export_docs) + len(import_docs),
            "risk_level": risk_level,
        },
    }


def to_markdown(result: Dict[str, Any]) -> List[str]:
    """把 evaluate() 结果转成报告 Markdown 段（供选品报告直接嵌入）。"""
    if not result or not result.get("ok"):
        return []
    icon = {"red": "🔴", "orange": "🟠", "yellow": "🟡", "green": "🟢"}
    L = [f"## 合规与报关双清单（{result.get('market_label') or result.get('market')}）", "",
         f"> {result.get('disclaimer')}", ""]

    L.append("### 1. 上架前审核 / 认证与检测清单")
    hits = result.get("listing_items") or []
    if hits:
        L += ["| 风险 | 命中项 | 需要的文件/动作 | 主管机构 | 依据 |", "|---|---|---|---|---|"]
        for it in hits:
            L.append(f"| {icon.get(it.get('light'), '🟡')} {it.get('title')} | "
                     f"{'、'.join(it.get('documents') or [])[:140]} | {it.get('action') or '—'} | "
                     f"{it.get('authority') or '—'} | {'；'.join(it.get('evidence') or [])[:100]} |")
        L.append("")
    else:
        L += ["未命中特殊品类审核触发词；仍建议按普通消费品完成基础标签与平台类目审核自查。", ""]

    export_items = result.get("customs_export_items") or []
    L.append("### 2. 中国海关出口报关单证")
    if export_items:
        L += ["| 专项 | 需准备单证 | 说明 |", "|---|---|---|"]
        for it in export_items:
            L += [f"| {it.get('title')} | {'、'.join(it.get('documents') or [])} | {it.get('action') or '—'} |"]
        L.append("")
    else:
        L += ["未命中特殊货物（带电/液体/竹木/食品接触等），按基础报关单证准备。", ""]

    import_items = result.get("customs_import_items") or []
    L.append("### 3. 目的国清关单证")
    if import_items:
        L += ["| 专项 | 需准备单证 | 说明 |", "|---|---|---|"]
        for it in import_items:
            L += [f"| {it.get('title')} | {'、'.join(it.get('documents') or [])} | {it.get('action') or '—'} |"]
        L.append("")
    else:
        L += ["按目的国基础进口清关单证准备。", ""]

    traps = result.get("trademark_traps") or []
    if traps:
        L.append("### 4. 商标通用词陷阱提醒")
        for t in traps[:10]:
            L.append(f"- **{t.get('term')}**：{t.get('note')}（权利人参考：{t.get('owner')}）")
        L.append("")

    links = result.get("links") or {}
    L.append("### 5. 官方免费检索入口（上架前逐词核对）")
    q = urllib.parse.quote_plus(result.get("query") or "")
    for group, label in (("trademark", "商标"), ("patent", "专利"), ("image", "以图查外观")):
        for it in links.get(group) or []:
            L.append(f"- {label}：{it.get('name')} <{it.get('url')}>")
    L.append(f"- 关键词提示：`{result.get('query') or '—'}`（Google Patents: https://patents.google.com/?q={q}）")
    L.append("")
    docs = result.get("documents") or {}
    if docs.get("export") or docs.get("import") or docs.get("listing"):
        L.append("**单证合并清单**")
        if docs.get("listing"):
            L.append("- 上架审核文件：" + "；".join(docs["listing"]))
        if docs.get("export"):
            L.append("- 中国出口报关：" + "；".join(docs["export"]))
        if docs.get("import"):
            L.append("- 目的国清关：" + "；".join(docs["import"]))
        L.append("")
    return L


def evaluate_five_dim_ruler(
    market: str = "US",
    text: str = "",
    *,
    keyword: str = "",
    attributes: Optional[Dict[str, Any]] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """P0-3-8 增量封装：将双清单初筛结果投影为五维四色灯（商标/外观/发明/图片权属/合规声明准入）与 fix_required 门禁。"""
    from app.core import sampling_prd as sp_mod

    base = evaluate(market=market, text=text, attributes=attributes, keyword=keyword)
    traps = base.get("trademark_traps") or []
    listing_hits = base.get("listing_items") or []
    import_hits = base.get("customs_import_items") or []
    export_hits = base.get("customs_export_items") or []
    all_hits = listing_hits + export_hits + import_hits

    has_red_claim = any(x.get("light") == "red" for x in all_hits)
    has_any_claim = bool(all_hits)
    claim_changes = _dedupe([str(x.get("action") or x.get("title") or "") for x in all_hits])
    trap_terms = _dedupe([str(t.get("term") or "") for t in traps])

    dims: Dict[str, Dict[str, Any]] = {
        "trademark": {
            "light": "orange" if traps else "yellow",
            "summary": (
                f"命中 {len(traps)} 个通用商标陷阱词（{'、'.join(trap_terms[:5])}），需替换为通用描述词并完成官方商标库核查"
                if traps else "未命中内置陷阱词，但尚未完成官方商标库核验，留黄灯"
            ),
            "blacklist_terms": trap_terms,
            "required_changes": [f"文案/标题禁用注册商标词：{', '.join(trap_terms[:5])}"] if traps else [],
        },
        "design_patent": {
            "light": "yellow",
            "image_reverse_search_done": False,
            "summary": "尚未完成逐图外观专利反搜，严禁标 0 命中/无风险",
        },
        "utility_patent": {
            "light": "yellow",
            "summary": "尚未完成官方发明专利结构检索，留黄灯待核验",
        },
        "image_ownership": {
            "light": "orange",
            "image_reuse_forbidden": True,
            "summary": "默认禁止复用 1688/竞品图片，须独立实拍或取得书面版权授权",
        },
        "compliance_claims_access": {
            "light": "red" if has_red_claim else ("orange" if has_any_claim else "yellow"),
            "summary": (
                f"命中 {len(all_hits)} 项上架/进出口合规专项（{'、'.join(_dedupe([str(x.get('title') or '') for x in all_hits])[:4])}）"
                if has_any_claim else "未命中特殊品类触发词，仍需完成类目声明与标签自查"
            ),
            "required_changes": claim_changes[:8],
        },
    }

    if isinstance(overrides, dict):
        ov_dims = overrides.get("dimensions") if isinstance(overrides.get("dimensions"), dict) else {}
        for dkey, dval in ov_dims.items():
            if dkey in dims and isinstance(dval, dict):
                dims[dkey] = {**dims[dkey], **dval}

    comp_input: Dict[str, Any] = {
        "dimensions": dims,
        "required_changes": list((overrides or {}).get("required_changes") or []),
        "compliance_blacklist_terms": _dedupe(
            trap_terms + list((overrides or {}).get("compliance_blacklist_terms") or [])
        ),
    }
    res = sp_mod.evaluate_compliance_5d(comp_input)
    res["market"] = base["market"]
    res["hit_attributes"] = base["hit_attributes"]
    res["links"] = base["links"]
    return res
