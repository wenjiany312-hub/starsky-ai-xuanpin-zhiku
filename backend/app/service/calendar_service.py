# -*- coding: utf-8 -*-
"""6 国选品日历、跨年备货窗口倒排计算与「档期 × 当日雷达热词 × 知识库」礼品头脑风暴引擎。"""
from __future__ import annotations

import asyncio
import datetime
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from app.core.config import settings
from app.core.facts import parse_sif_trend, parse_xydc_trend
from app.core.connectors import connector_label, connector_registry
from app.core.jsonio import read_json, write_json
from app.core.llm_gateway import LLMUnavailable, llm_gateway
from app.core.logger import logger
from app.core.radar_catalog import get_site_catalog, is_clean_product_signal, normalize_site
from app.service.knowledge_service import knowledge_service
from app.service.radar_service import build_workbench_params, radar_service

CALENDAR_DIR = settings.BASE_DIR / "config" / "calendars"
HISTORY_PATH = settings.STORAGE_DIR / "calendar_brainstorms.json"

WINDOW_LABELS: Dict[str, str] = {
    "golden_sea": "🔥 黄金海运备货窗",
    "early_dev": "🧭 强节日提前开发窗",
    "air_rush": "⚡ 空运冲刺补单窗",
    "imminent": "⏳ 本轮收尾，可规划明年",
    "upcoming": "📅 远期储备档期",
}


def load_calendar(site: str = "US") -> Dict[str, Any]:
    code = normalize_site(site)
    path = CALENDAR_DIR / f"{code}.yaml"
    if not path.is_file():
        raise ValueError(f"未找到站点 {code} 的选品日历文件")
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    events = doc.get("events") if isinstance(doc.get("events"), list) else []
    return {
        "site": code,
        "label": str(doc.get("label") or get_site_catalog(code)["label"]),
        "currency": str(doc.get("currency") or get_site_catalog(code)["currency"]),
        "price_band_default": str(doc.get("price_band_default") or get_site_catalog(code)["default_price_band"]),
        "events": events,
    }


def _next_occurrence(approx_mmdd: str, today: datetime.date) -> datetime.date:
    parts = (approx_mmdd or "01-15").split("-")
    m = max(1, min(12, int(parts[0])))
    d = max(1, min(28 if m == 2 else 31, int(parts[1]) if len(parts) > 1 else 15))
    try:
        cand = datetime.date(today.year, m, d)
    except ValueError:
        cand = datetime.date(today.year, m, 28)
    if cand < today:
        try:
            cand = datetime.date(today.year + 1, m, d)
        except ValueError:
            cand = datetime.date(today.year + 1, m, 28)
    return cand


def _classify_window(days_until: int, lead_days: int, lead_type: str) -> str:
    sea_lo = max(30, lead_days - 25)
    sea_hi = lead_days + (35 if lead_type == "heavy_holiday" else 20)
    if sea_lo <= days_until <= sea_hi:
        return "golden_sea"
    if lead_type == "heavy_holiday" and sea_hi < days_until <= 210:
        return "early_dev"
    if 30 <= days_until < sea_lo:
        return "air_rush"
    if 0 <= days_until < 30:
        return "imminent"
    return "upcoming"


def list_events_with_windows(
    site: str = "US",
    today: Optional[datetime.date] = None,
    lead_days: int = 85,
) -> Dict[str, Any]:
    """按给定基准日期（默认今天）跨年倒排未来 12 个月每个节点的备货窗口与最晚下单死线。"""
    code = normalize_site(site)
    cal = load_calendar(code)
    ref = today or datetime.date.today()
    lead = max(30, min(180, int(lead_days or 85)))

    enriched: List[Dict[str, Any]] = []
    for raw in cal["events"]:
        nxt = _next_occurrence(str(raw.get("approx_date") or f"{int(raw.get('month', 1)):02d}-15"), ref)
        days_until = (nxt - ref).days
        status = _classify_window(days_until, lead, str(raw.get("lead_type") or "standard"))
        deadline = nxt - datetime.timedelta(days=lead)
        ev = dict(raw)
        ev.update({
            "site": code,
            "next_date": nxt.isoformat(),
            "days_until": days_until,
            "order_deadline_date": deadline.isoformat(),
            "window_status": status,
            "window_label": "已过标准下单日" if status == "golden_sea" and deadline < ref else WINDOW_LABELS[status],
        })
        enriched.append(ev)

    enriched.sort(key=lambda e: e["days_until"])
    golden = [e for e in enriched if e["window_status"] == "golden_sea" and e["days_until"] >= lead]
    return {
        "site": code,
        "label": cal["label"],
        "currency": cal["currency"],
        "price_band_default": cal["price_band_default"],
        "as_of": ref.isoformat(),
        "lead_days": lead,
        "golden_events": golden,
        "events": enriched,
    }


def _extract_json_array(text: str) -> Optional[List[Dict[str, Any]]]:
    if not text:
        return None
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return None
    try:
        arr = json.loads(m.group(0))
        if isinstance(arr, list) and any(isinstance(x, dict) for x in arr):
            return [x for x in arr if isinstance(x, dict)]
    except ValueError:
        return None
    return None


def _rule_fallback_candidates(
    code: str,
    cal: Dict[str, Any],
    ev: Dict[str, Any],
    audience: str,
    price_band: str,
    radar_terms: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    triplets = ev.get("keyword_triplets") or {}
    p_band = price_band or cal["price_band_default"]
    ip_warn = "；".join(ev.get("ip_cautions") or []) or "上架前核对目标站商标与外观专利"
    off_type = str(ev.get("seasonality_hint") or "偏季常青推荐")

    candidates: List[Dict[str, Any]] = []
    for d in (ev.get("directions") or []):
        if not isinstance(d, dict):
            continue
        zh = str(d.get("zh") or "").strip()
        mkt_kw = str(d.get("market") or "").strip()
        en_kw = str(d.get("en") or mkt_kw).strip()
        if not zh or not mkt_kw:
            continue
        cand: Dict[str, Any] = {
            "title_zh": zh,
            "keyword_market": mkt_kw,
            "keyword_en": en_kw,
            "keyword_zh": zh[:22],
            "gift_angle": str(d.get("gift_angle") or "礼盒丝带化与痛点微改良组合"),
            "why_this_window": f"契合 {ev['name']} 档期（距节点 {ev['days_until']} 天，建议最晚下单 {ev['order_deadline_date']}）",
            "keywords": {
                "holiday_kw": str(triplets.get("holiday_kw") or mkt_kw),
                "gift_kw": str(triplets.get("gift_kw") or mkt_kw),
                "scene_kw": str(triplets.get("scene_kw") or mkt_kw),
            },
            "off_season_type": off_type,
            "ip_warning": ip_warn,
            "price_hint": p_band,
            "mcp_trend": None,
        }
        cand["workbench_query"] = build_workbench_params({
            "site": code,
            "title_zh": zh,
            "keyword_market": mkt_kw,
            "keyword_en": en_kw,
            "keyword_zh": zh[:22],
            "platform_label": f"选品日历 · {ev['name']}",
            "metrics": {"price_hint": p_band, "unit_price_exact": None},
            "recommended_pack_id": "seasonal-window",
        })
        candidates.append(cand)

    # 融合最多 2 条当日雷达实体飙升词作为跨界碰撞方向
    for sig in radar_terms[:2]:
        kw_m = str(sig.get("keyword_market") or "").strip()
        if not kw_m or any(c["keyword_market"] == kw_m for c in candidates):
            continue
        t_zh = str(sig.get("title_zh") or kw_m)
        cand = {
            "title_zh": f"{t_zh} × {ev['name'][:8]}礼盒改良款",
            "keyword_market": kw_m,
            "keyword_en": str(sig.get("keyword_en") or kw_m),
            "keyword_zh": str(sig.get("keyword_zh") or t_zh[:20]),
            "from_radar": True,
            "gift_angle": f"将当日雷达热搜品结合{audience or '节日送礼'}场景做礼盒包装或套装搭售",
            "why_this_window": f"当日雷达实采热词（{sig.get('summary', '')[:60]}）与 {ev['name']} 档期叠加",
            "keywords": {
                "holiday_kw": str(triplets.get("holiday_kw") or kw_m),
                "gift_kw": str(triplets.get("gift_kw") or kw_m),
                "scene_kw": kw_m,
            },
            "off_season_type": "偏季常青推荐",
            "ip_warning": ip_warn,
            "price_hint": p_band,
            "mcp_trend": None,
        }
        cand["workbench_query"] = build_workbench_params({
            "site": code,
            "title_zh": t_zh,
            "keyword_market": kw_m,
            "keyword_en": cand["keyword_en"],
            "keyword_zh": cand["keyword_zh"],
            "platform_label": f"日历×雷达碰撞 · {ev['name']}",
            "metrics": {"price_hint": p_band, "unit_price_exact": None},
            "recommended_pack_id": "seasonal-window",
        })
        candidates.append(cand)
    return candidates[:6]


def _keyword_rows(data: Any):
    if isinstance(data, dict):
        if "keyword" in data or "searchTerm" in data:
            yield data
        for key in ("data", "items", "list", "results", "records"):
            if key in data:
                yield from _keyword_rows(data[key])
    elif isinstance(data, list):
        for row in data:
            yield from _keyword_rows(row)


async def _quick_verify_mcp(site: str, candidates: List[Dict[str, Any]]) -> None:
    """对前 5 个候选词用已接的市场 MCP（西柚/SIF/卖家精灵）做轻量指标核验。"""
    sem = asyncio.Semaphore(3)
    connector_registry.all()
    available = connector_registry.available_capabilities()
    has_trend = bool(available.get("market.keyword_trend"))

    async def _one(cand: Dict[str, Any]) -> None:
        kw = str(cand.get("keyword_market") or "").strip()
        if not kw:
            return
        async with sem:
            args = {"keyword": kw, "country": site}
            if has_trend:
                args["granularity"] = "week"
            res = await connector_registry.call(
                "market.keyword_trend" if has_trend else "market.keyword_info", args, timeout=25,
            )
            if not res.ok:
                cand["mcp_trend"] = {"ok": False, "note": (res.error or "未查到")[:100]}
                return
            # 按来源解析周序列；无确切指标时不得把 HTTP 成功当作收录证据。
            if has_trend:
                stats = parse_sif_trend(res.data) if res.connector == "sif" else parse_xydc_trend(res.data)
                volume = stats.get("search_volume_weekly")
                trend = stats.get("search_volume_trend_pct")
                period, basis = "周", stats.get("trend_basis")
            else:
                # 关键词研究会返回相关词，只有相同词的指标可用。
                volume, trend, period, basis = None, None, "", None
                for row in _keyword_rows(res.data):
                    term = str(row.get("keyword") or row.get("searchTerm") or "")
                    if term.strip().casefold() != kw.casefold():
                        continue
                    for key, label in (("weeklySearchVolume", "周"), ("monthly_searches", "月"),
                                       ("searches", ""), ("search_volume", "")):
                        if str(row.get(key)).isdigit():
                            volume, period = int(row[key]), label
                            break
                    if volume is not None:
                        break
            if volume is None and trend is None:
                cand["mcp_trend"] = {"ok": False, "note": "未返回该词可核验的搜索量或趋势"}
                return
            cand["mcp_trend"] = {
                "ok": True, "source": connector_label(res.connector),
                "volume": volume, "period": period, "trend_pct": trend, "basis": basis,
            }

    await asyncio.gather(*(_one(c) for c in candidates[:5]))


def list_brainstorms(limit: int = 20) -> List[Dict[str, Any]]:
    rows = read_json(HISTORY_PATH, default=[])
    return rows[:limit] if isinstance(rows, list) else []


def _save_brainstorm(record: Dict[str, Any]) -> None:
    rows = list_brainstorms(limit=30)
    rows = [record] + [r for r in rows if isinstance(r, dict) and r.get("id") != record["id"]]
    write_json(HISTORY_PATH, rows[:20])


def _matching_signals(snapshot: dict, event: dict, audience: str) -> list:
    """先匹配档期、人群与商品词，再限量，避免无关新闻占满模型的八条线索。"""
    hints = [event["name"], audience, *(event.get("keyword_triplets") or {}).values()]
    for direction in event.get("directions") or []:
        hints.extend(direction.get(k, "") for k in ("zh", "market", "en"))
    def terms(text):
        words = set(re.findall(r"[a-z]{4,}|[\u3040-\u30ff\u4e00-\u9fff]{2}", text.casefold()))
        return words - {"with", "from", "kids", "gift", "gifts", "women", "that", "this"}
    targets = terms(" ".join(hints))
    matches = {}
    for bucket in ("mcp_items", "aba_keywords", "product_signals"):
        for item in snapshot.get(bucket) or []:
            key = (item.get("keyword_market") or "").casefold()
            text = " ".join(str(item.get(k) or "") for k in ("keyword_market", "keyword_en", "title_zh"))
            score = len(terms(text) & targets)
            if score and key:
                matches.setdefault(key, (score, item))
    return [item for _, item in sorted(matches.values(), key=lambda pair: -pair[0])[:8]]


async def brainstorm_holiday_gifts(
    site: str,
    event_id: str,
    audience: str = "",
    price_band: str = "",
    use_radar_signals: bool = True,
    verify_with_mcp: bool = False,
    allow_llm: bool = True,
    lead_days: int = 85,
) -> Dict[str, Any]:
    """聚合站点节日底表 + 当日灵感雷达热词 + 选品知识库，生成可直通加工台的节日礼品候选方案。"""
    code = normalize_site(site)
    win = list_events_with_windows(code, lead_days=lead_days)
    ev = next((e for e in win["events"] if e["id"] == event_id), None)
    if not ev:
        raise ValueError("当前站点没有这个档期")

    radar_terms: List[Dict[str, Any]] = []
    if use_radar_signals:
        snap = radar_service.get_latest(code)
        if (snap.get("fetched_at") or "")[:10] == win["as_of"]:
            radar_terms = _matching_signals(snap, ev, audience)

    kb_snippets: List[str] = []
    try:
        for card in knowledge_service.list_cards(limit=300):
            if any(k in (card.title or "") for k in ("节日", "季节", "精铺", "礼品", "组合", "差异化")):
                detail = knowledge_service.get_card_detail(card.card_id)
                if detail and detail.conclusion:
                    kb_snippets.append(f"[{card.card_id}] {card.title}：{detail.conclusion[:140]}")
            if len(kb_snippets) >= 3:
                break
    except Exception:
        pass

    p_band = price_band.strip() or win["price_band_default"]
    generated_by = "rule_fallback"
    reason = "模型未返回有效候选" if allow_llm else "未启用模型"
    candidates: List[Dict[str, Any]] = []

    if allow_llm:
        lang_req = (
            "日语（Amazon.co.jp 真实买家搜索词）" if code == "JP"
            else "德语（Amazon.de 真实买家搜索词）" if code == "DE"
            else f"英语（Amazon {code} 真实买家搜索词）"
        )
        radar_ctx = "\n".join(
            f"- {x.get('title_zh')} | 站点词: {x.get('keyword_market')} | {x.get('summary', '')[:80]}"
            for x in radar_terms[:8]
        ) or "（当前尚无本地雷达缓存，按节日底表与知识库推演）"
        kb_ctx = "\n".join(kb_snippets) or "（优先选旺季爆发且淡季仍能卖的偏季品，避开重度IP侵权角色）"

        prompt = (
            f"你是亚马逊 {win['label']} 资深节日与礼品选品专家。请围绕以下档期做头脑风暴，输出 5 个适合中小跨境卖家切入的具体实体选品方案。\n"
            f"【档期】{ev['name']}（节点日期 {ev['next_date']}，距今 {ev['days_until']} 天，最晚下单日 {ev['order_deadline_date']}）\n"
            f"【场景】{'、'.join(ev.get('scenes') or [])}\n"
            f"【目标送礼/使用人群】{audience or '、'.join(ev.get('gift_audiences') or ['主流家庭买家'])}\n"
            f"【目标价格带】{p_band}\n"
            f"【合规与侵权红线】{'；'.join(ev.get('ip_cautions') or [])}\n"
            f"【当日该站灵感雷达捕获的真实热词】\n{radar_ctx}\n"
            f"【选品知识库准则】\n{kb_ctx}\n\n"
            "只输出 JSON 数组（5 个对象），每个候选须符合目标人群及排除条件。采用简短常用的站点商品核心词，规格、促销和改良卖点写在方案里。每个对象字段如下：\n"
            f'[{{"title_zh": "中文具体产品名（含改良点）", "keyword_market": "{lang_req}", '
            '"keyword_en": "对应英文核心词", "keyword_zh": "1688 采购搜索用 2-8 字中文商品词", '
            '"gift_angle": "礼盒组合/痛点微创新打法", "why_this_window": "为什么适合该档期与人群", '
            f'"keywords": {{"holiday_kw": "{lang_req}节日词", "gift_kw": "{lang_req}礼品词", "scene_kw": "{lang_req}场景词"}}, '
            '"off_season_type": "偏季常青推荐 或 纯节日强时效", "ip_warning": "该品需注意的侵权/认证/清关要点"}]'
        )
        try:
            resp = await llm_gateway.chat(
                [{"role": "user", "content": prompt}],
                role="strong",
                temperature=0.4,
                max_tokens=3200,
                timeout=210,
            )
            arr = _extract_json_array(resp.get("content") or "")
            if arr:
                for row in arr[:6]:
                    kw_m = str(row.get("keyword_market") or row.get("keyword_en") or "").strip()
                    t_zh = str(row.get("title_zh") or "").strip()
                    if not kw_m or not t_zh:
                        continue
                    kw_en = str(row.get("keyword_en") or kw_m).strip()
                    kw_zh = str(row.get("keyword_zh") or t_zh[:18]).strip()
                    if not is_clean_product_signal(" ".join((kw_m, kw_en, kw_zh, t_zh)), site=code):
                        continue
                    kws = row.get("keywords") if isinstance(row.get("keywords"), dict) else {}
                    cand = {
                        "title_zh": t_zh,
                        "keyword_market": kw_m,
                        "keyword_en": kw_en,
                        "keyword_zh": kw_zh,
                        "gift_angle": str(row.get("gift_angle") or ""),
                        "why_this_window": str(row.get("why_this_window") or ""),
                        "keywords": {
                            "holiday_kw": str(kws.get("holiday_kw") or kw_m),
                            "gift_kw": str(kws.get("gift_kw") or kw_m),
                            "scene_kw": str(kws.get("scene_kw") or kw_m),
                        },
                        "off_season_type": str(row.get("off_season_type") or "偏季常青推荐"),
                        "ip_warning": str(row.get("ip_warning") or "；".join(ev.get("ip_cautions") or [])),
                        "price_hint": p_band,
                        "mcp_trend": None,
                    }
                    cand["workbench_query"] = build_workbench_params({
                        "site": code,
                        "title_zh": t_zh,
                        "keyword_market": kw_m,
                        "keyword_en": kw_en,
                        "keyword_zh": kw_zh,
                        "platform_label": f"选品日历风暴 · {ev['name']}",
                        "metrics": {"price_hint": p_band, "unit_price_exact": None},
                        "recommended_pack_id": "seasonal-window",
                    })
                    candidates.append(cand)
                if candidates:
                    generated_by = "llm"
        except Exception as exc:
            reason = ("模型响应超时" if "超时" in str(exc) else "模型服务不可用") if isinstance(exc, LLMUnavailable) else "模型返回未通过校验"
            logger.info("日历头脑风暴改用档期底表: %s (%s)", reason, type(exc).__name__)

    if not candidates:
        candidates = _rule_fallback_candidates(code, win, ev, audience, p_band, radar_terms)
        generated_by = "rule_fallback"

    if verify_with_mcp and candidates:
        await _quick_verify_mcp(code, candidates)

    record = {
        "id": "CAL-" + uuid.uuid4().hex[:8].upper(),
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "site": code,
        "site_label": win["label"],
        "event_id": ev["id"],
        "event_name": ev["name"],
        "lead_days": win["lead_days"],
        "next_date": ev["next_date"],
        "days_until": ev["days_until"],
        "order_deadline_date": ev["order_deadline_date"],
        "audience": audience,
        "price_band": p_band,
        "generated_by": generated_by,
        "radar_signals_used": len(radar_terms) if generated_by == "llm" else sum(
            bool(c.get("from_radar")) for c in candidates
        ),
        "disclaimer": (f"{reason}，以下为通用档期建议，尚未核对指定人群和限制。" if generated_by == "rule_fallback"
                       else "头脑风暴方向为档期灵感推演。") + "投产前请点击「送入加工台深验」拉取真实竞争与利润证据。",
        "candidates": candidates,
    }
    _save_brainstorm(record)
    return record
