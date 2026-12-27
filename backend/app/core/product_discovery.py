# -*- coding: utf-8 -*-
"""第 4 批：多平台新品发现核心（纯计算、零网络、确定性）。

职责：
- 复用现有灵感雷达公开源、公开 RSS / JSON 声明式采集插件与第三方能力清单，声明式生成美国站场景/方法采集任务；
- 合法导出文件（CSV / TSV / JSON）只解析数据，永不执行导入内容；
- 区分直接数据、新闻提及与手工导入；区分站外/其他平台热度与美国站亚马逊实际需求；
- 跨轮次、跨来源去重与证据归集，保留原始定位、时间与冲突，缺证列出补采动作；
- 候选状态只由证据决定，热度不直接放行，证据支持也不等于执行通过。
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote_plus

from app.core import demand_growth_guard as dgg
from app.core import evidence_state as ev
from app.core.radar_catalog import get_site_catalog, normalize_site

EVIDENCE_CLASSES: Dict[str, str] = {
    "direct_data": "直接数据",
    "news_mention": "新闻提及",
    "manual_import": "手工导入",
}

# 美国站场景模板：只定义检索表达式与来源范围，不代表任何实时榜单结论。
SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "us_kitchen_sink",
        "name": "美国站厨房水槽收纳与防溅",
        "site": "US",
        "focus_query": "kitchen sink organizer splash guard",
        "seed_keywords": ["sink splash guard", "dish drying mat", "kitchen sink organizer"],
        "platforms": ["amazon_aba", "tiktok_shop", "temu", "walmart_us", "reddit"],
        "method_tags": ["base-market", "base-design"],
        "description": "围绕美国站厨房水槽防溅、沥水与台面收纳，融合公开榜单、新闻提及与买家讨论找新品线索。",
    },
    {
        "id": "us_pet_travel",
        "name": "美国站宠物出行与喂食",
        "site": "US",
        "focus_query": "dog travel water bottle feeder",
        "seed_keywords": ["dog travel water bottle", "pet feeder organizer", "collapsible pet bowl"],
        "platforms": ["amazon_aba", "tiktok_shop", "temu", "chewy_us", "reddit"],
        "method_tags": ["base-market", "base-design"],
        "description": "宠物出行饮水、车载与喂食收纳，先看公开线索，再补美国站直接需求证据。",
    },
    {
        "id": "us_home_organization",
        "name": "美国站家居收纳与空间利用",
        "site": "US",
        "focus_query": "home storage organizer stackable",
        "seed_keywords": ["stackable storage organizer", "under sink organizer", "closet storage bin"],
        "platforms": ["amazon_aba", "tiktok_shop", "temu", "wayfair_us", "home_depot_us", "reddit"],
        "method_tags": ["base-market", "base-design", "base-supplier"],
        "description": "家居收纳与空间利用类目，关注堆叠规格、材质与组合件套差异。",
    },
    {
        "id": "us_seasonal_gift",
        "name": "美国站季节礼赠与节日氛围",
        "site": "US",
        "focus_query": "holiday gift home decor seasonal",
        "seed_keywords": ["christmas organizer gift", "seasonal home decor", "advent calendar"],
        "platforms": ["amazon_aba", "tiktok_shop", "temu", "etsy", "macys_us", "reddit"],
        "method_tags": ["base-market", "base-trial"],
        "description": "节日礼赠与季节氛围新品线索；季节窗口需补采备货倒排与库存证据。",
    },
    {
        "id": "us_outdoor_camping",
        "name": "美国站户外露营与庭院",
        "site": "US",
        "focus_query": "camping organizer outdoor gadget",
        "seed_keywords": ["camping storage organizer", "portable camping light", "garden hose holder"],
        "platforms": ["amazon_aba", "tiktok_shop", "temu", "lowes_us", "home_depot_us", "reddit"],
        "method_tags": ["base-market", "base-design"],
        "description": "户外露营与庭院收纳，公开新闻只作提及线索，需补美国站需求与合规证据。",
    },
]


def scenario_by_id(sid: str) -> Optional[Dict[str, Any]]:
    return next((dict(x) for x in SCENARIOS if x["id"] == sid), None)


def now_iso(now: Any = None) -> str:
    if now is None:
        return datetime.now().isoformat(timespec="seconds")
    if isinstance(now, datetime):
        return now.isoformat(timespec="seconds")
    return str(now)


def parse_time(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _to_number(v: Any) -> Optional[float]:
    if _is_number(v):
        return float(v)
    if v is None or isinstance(v, bool):
        return None
    s = str(v).strip().replace(",", "").replace("，", "")
    if not s:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group())
    except ValueError:
        return None


def _int_if_whole(v: Optional[float]) -> Any:
    if v is None:
        return None
    return int(v) if float(v).is_integer() else round(float(v), 4)


# ---------------- 来源目录与导入模板 ----------------

def _google_rss_url(cfg: Dict[str, Any], query: str) -> str:
    g = cfg.get("gnews") or {"hl": "en-US", "gl": "US", "ceid": "US:en"}
    return (
        "https://news.google.com/rss/search?q="
        + quote_plus(query)
        + f"&hl={g['hl']}&gl={g['gl']}&ceid={g['ceid']}"
    )


def build_source_catalog(
    site: str = "US",
    skills: Optional[List[Dict[str, Any]]] = None,
    mcp_caps: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """返回可执行来源清单，明确来源地址/机制、证据类别、频率、每次配额与配置状态。"""
    code = normalize_site(site)
    cfg = get_site_catalog(code)
    out: List[Dict[str, Any]] = []
    aba_url = str(cfg.get("amz123_aba_url") or "").strip()
    if aba_url:
        out.append({
            "source_id": "public:amazon_aba",
            "platform_id": "amazon_aba",
            "name": f"{cfg['platforms'][0]['name']}（公开榜单）",
            "kind": "public_ranking",
            "evidence_class": "direct_data",
            "evidence_label": EVIDENCE_CLASSES["direct_data"],
            "market_scope": "amazon_us",
            "platform": "Amazon ABA 公开榜单",
            "mechanism": "复用灵感雷达公开榜单采集器（AMZ123 ABA 热词页），非平台 API 直连",
            "source_url": aba_url,
            "frequency_minutes": 60,
            "quota_per_run": 20,
            "configured": True,
            "auto_eligible": True,
            "note": f"仅覆盖站点 {code} 的公开榜单；未返回排名/销量时如实留空。",
        })
    out.append({
        "source_id": "public:amz123_flash",
        "platform_id": "amz123_flash",
        "name": "AMZ123 跨境爆品快讯（公开新闻）",
        "kind": "public_news",
        "evidence_class": "news_mention",
        "evidence_label": EVIDENCE_CLASSES["news_mention"],
        "market_scope": "news",
        "platform": "AMZ123 快讯",
        "mechanism": "复用灵感雷达公开快讯采集器；仅作新闻提及，不等于美国站需求",
        "source_url": "https://www.amz123.com/kx",
        "frequency_minutes": 60,
        "quota_per_run": 10,
        "configured": True,
        "auto_eligible": True,
        "note": "只筛公开快讯中的商品线索，品牌、财经与政策噪声会被过滤。",
    })
    out.append({
        "source_id": "public:reddit",
        "platform_id": "reddit",
        "name": "Reddit 真实买家讨论（公开存档）",
        "kind": "public_archive",
        "evidence_class": "news_mention",
        "evidence_label": EVIDENCE_CLASSES["news_mention"],
        "market_scope": "news",
        "platform": "Reddit / Arctic Shift 公开存档",
        "mechanism": "复用灵感雷达 Arctic Shift 公开存档接口；讨论与点赞属于传播/意图线索，不是亚马逊销量",
        "source_url": "https://arctic-shift.photon-reddit.com/api",
        "frequency_minutes": 180,
        "quota_per_run": 6,
        "configured": True,
        "auto_eligible": True,
        "note": "按公开帖互动排序，仅作买家痛点/提及来源。",
    })
    for p in cfg.get("platforms") or []:
        pid = str(p.get("id") or "")
        if not pid or pid in ("amazon_aba", "amz123_flash", "reddit"):
            continue
        query = str(p.get("query_tpl") or "").strip()
        out.append({
            "source_id": f"public:rss:{pid}",
            "platform_id": pid,
            "name": f"{p.get('name') or pid} · 公开 RSS",
            "kind": "public_rss",
            "evidence_class": "news_mention",
            "evidence_label": EVIDENCE_CLASSES["news_mention"],
            "market_scope": "news",
            "platform": str(p.get("name") or pid),
            "mechanism": "复用灵感雷达公开 RSS 采集器（Google News RSS，失败时降级 Bing News RSS）",
            "source_url": _google_rss_url(cfg, query) if query else "",
            "frequency_minutes": 120,
            "quota_per_run": 10,
            "configured": True,
            "auto_eligible": True,
            "platform_group": p.get("group"),
            "note": "新闻聚合报道只作为提及线索，不作为平台已接入或销量证据。",
        })
    for s in skills or []:
        sid = str(s.get("id") or "").strip()
        if not sid:
            continue
        mode = str(s.get("mode") or "rss").lower()
        out.append({
            "source_id": f"skill:{sid}",
            "platform_id": f"skill:{sid}",
            "name": f"{s.get('name') or sid}（{'公开 JSON 插件' if mode == 'json_items' else '公开 RSS 插件'}）",
            "kind": f"yaml_skill_{mode}",
            "evidence_class": "news_mention",
            "evidence_label": EVIDENCE_CLASSES["news_mention"],
            "market_scope": "news",
            "platform": f"声明式 YAML 插件（{s.get('source') or 'builtin'}）",
            "mechanism": "复用声明式 radar_skills YAML（rss / json_items）；只解析公开 https 响应，不执行脚本",
            "source_url": str(s.get("url") or ""),
            "frequency_minutes": 240,
            "quota_per_run": 8,
            "configured": bool(s.get("enabled", True)),
            "enabled": bool(s.get("enabled", True)),
            "skill_id": sid,
            "skill_mode": mode,
            "skill_source": s.get("source"),
            "auto_eligible": bool(s.get("enabled", True)),
            "note": "公开 RSS / JSON 刊物与第三方清单，属于新闻提及/外部线索；可在采集插件插拔台停用。",
        })
    for cap in mcp_caps or []:
        cap_id = str(cap.get("capability") or "").strip()
        if not cap_id:
            continue
        online = bool(cap.get("online"))
        out.append({
            "source_id": f"mcp:{cap_id}",
            "platform_id": cap_id,
            "name": f"第三方能力 · {cap.get('label') or cap_id}",
            "kind": "third_party_mcp",
            "evidence_class": "direct_data",
            "evidence_label": EVIDENCE_CLASSES["direct_data"],
            "market_scope": "third_party_platform",
            "platform": "已有雷达 MCP 连接器",
            "mechanism": "复用现有雷达 MCP 能力；需用户已连接并启用，未连接时如实跳过，不虚构接入",
            "source_url": "",
            "frequency_minutes": 60,
            "quota_per_run": 8,
            "configured": online,
            "online_connectors": list(cap.get("online_connectors") or []),
            "connectors": list(cap.get("connectors") or []),
            "auto_eligible": online,
            "note": "第三方平台商品数据属于直接结构化数据，但不自动等同于美国站亚马逊搜索需求。",
        })
    return out


_IMPORT_COMMON_ALIASES: Dict[str, List[str]] = {
    "title": ["title", "product_name", "name", "item_name", "商品名称", "商品标题", "标题", "商品名"],
    "product_id": ["product_id", "goods_id", "item_id", "sku_id", "商品id", "商品ID", "商品编号", "SKU"],
    "asin": ["asin", "ASIN", "父asin", "子asin"],
    "keyword_market": ["keyword", "keyword_market", "关键词", "热搜词", "搜索词"],
    "keyword_en": ["keyword_en", "english_keyword", "英文关键词"],
    "keyword_zh": ["keyword_zh", "中文关键词", "中文品名"],
    "price": ["price", "sale_price", "unit_price", "售价", "价格", "到手价", "单价"],
    "monthly_sales": ["monthly_sales", "sales_30d", "sales", "units", "月销量", "近30天销量", "销量", "成交件数"],
    "search_volume_weekly": ["search_volume_weekly", "weekly_search_volume", "周搜索量", "周搜"],
    "exact_trend_pct": ["exact_trend_pct", "search_trend_pct", "搜索趋势", "同比", "搜索同比"],
    "aba_rank": ["aba_rank", "rank", "排名", "榜单排名"],
    "url": ["url", "product_url", "link", "商品链接", "链接"],
    "published_at": ["published_at", "date", "snapshot_date", "日期", "统计日期", "发布时间"],
    "likes": ["likes", "like_count", "点赞", "点赞数"],
    "views": ["views", "view_count", "play_count", "播放量", "浏览量"],
}


def _preset(
    preset_id: str,
    label: str,
    platform: str,
    evidence_class: str,
    market_scope: str,
    description: str,
    extra_aliases: Optional[Dict[str, List[str]]] = None,
) -> Dict[str, Any]:
    aliases = {k: list(v) for k, v in _IMPORT_COMMON_ALIASES.items()}
    for k, vals in (extra_aliases or {}).items():
        aliases.setdefault(k, [])
        for v in vals:
            if v not in aliases[k]:
                aliases[k].append(v)
    return {
        "id": preset_id,
        "label": label,
        "platform": platform,
        "evidence_class": evidence_class,
        "evidence_label": EVIDENCE_CLASSES[evidence_class],
        "market_scope": market_scope,
        "description": description,
        "aliases": aliases,
        "required_fields": ["title"],
        "max_rows": 500,
        "file_types": [".csv", ".tsv", ".json", ".xlsx", ".xlsm"],
    }


IMPORT_PRESETS: Dict[str, Dict[str, Any]] = {
    "amazon_export": _preset(
        "amazon_export",
        "亚马逊后台/合规导出（直接数据）",
        "Amazon US 导出文件",
        "direct_data",
        "amazon_us",
        "解析卖家后台、品牌分析或第三方合规导出的商品/搜索词表；仅解析数据，不执行任何脚本。",
    ),
    "tiktok_shop_export": _preset(
        "tiktok_shop_export",
        "TikTok Shop 商品导出（合法导出文件）",
        "TikTok Shop",
        "direct_data",
        "other_platform",
        "短视频/内容电商平台合法导出的商品表现表；销量、播放与点赞属于站外/其他平台热度，不能直接当作美国站亚马逊需求。",
        {"monthly_sales": ["period_sales", "gmv_units", "成交件数"], "views": ["video_views", "播放量"], "likes": ["likes", "点赞数"]},
    ),
    "douyin_export": _preset(
        "douyin_export",
        "短视频/抖音电商导出（合法导出文件）",
        "抖音电商 / 短视频",
        "direct_data",
        "other_platform",
        "短视频/直播电商合法导出的商品清单；短视频播放、点赞与成交仅作站外热度参考，不等同美国站需求。",
        {"monthly_sales": ["成交件数", "付款件数", "预估销量"], "views": ["播放次数", "播放量"], "likes": ["点赞次数", "点赞数"]},
    ),
    "temu_export": _preset(
        "temu_export",
        "Temu 商品导出（合法导出文件）",
        "Temu",
        "direct_data",
        "other_platform",
        "Temu 商品/订单合法导出表；价格与销量保留原始口径，仅作其他平台直接数据，不替代亚马逊需求证据。",
    ),
    "manual_csv": _preset(
        "manual_csv",
        "手工整理表（手工导入）",
        "手工整理",
        "manual_import",
        "manual_unknown",
        "人工整理的 CSV/JSON 线索表；标记为手工导入，不冒充平台直接数据或自动补证。",
    ),
}

MAX_IMPORT_BYTES = 1_000_000
MAX_IMPORT_ROWS = 500
ALLOWED_IMPORT_EXTS = (".csv", ".tsv", ".json", ".xlsx", ".xlsm")
CONFLICT_FIELDS = ("price", "monthly_sales", "search_volume_weekly")


def _safe_filename(filename: str) -> str:
    name = str(filename or "").strip().replace("\\", "/").split("/")[-1]
    if not name or name in (".", "..") or "\x00" in name or len(name) > 160:
        raise ValueError("导入文件名不合法")
    return name


def _canonicalize_row(row: Dict[str, Any], aliases: Dict[str, List[str]]) -> Dict[str, Any]:
    lookup: Dict[str, str] = {}
    for canonical, names in aliases.items():
        for alias in names:
            lookup[str(alias).strip().lower()] = canonical
    out: Dict[str, Any] = {}
    raw_fields: Dict[str, Any] = {}
    for k, v in row.items():
        key = str(k).strip().lstrip("\ufeff")
        raw_fields[key] = v
        canonical = lookup.get(key.lower())
        if canonical and out.get(canonical) in (None, ""):
            out[canonical] = v.strip() if isinstance(v, str) else v
    return {"canonical": out, "raw_fields": raw_fields}


def _import_item_from_row(
    canonical: Dict[str, Any],
    raw_fields: Dict[str, Any],
    preset: Dict[str, Any],
    filename: str,
    row_no: int,
) -> Optional[Dict[str, Any]]:
    title = str(canonical.get("title") or "").strip()
    if not title:
        return None
    title = title[:180]
    asin_raw = str(canonical.get("asin") or "").strip().upper()
    asin = asin_raw if re.fullmatch(r"[A-Z0-9]{10}", asin_raw) else None
    price = _to_number(canonical.get("price"))
    sales = _to_number(canonical.get("monthly_sales"))
    search_vol = _to_number(canonical.get("search_volume_weekly"))
    trend = _to_number(canonical.get("exact_trend_pct"))
    aba_rank = _to_number(canonical.get("aba_rank"))
    likes = _to_number(canonical.get("likes"))
    views = _to_number(canonical.get("views"))
    keyword_market = str(canonical.get("keyword_market") or "").strip() or title[:80]
    keyword_en = str(canonical.get("keyword_en") or "").strip()
    keyword_zh = str(canonical.get("keyword_zh") or "").strip()
    published_at = str(canonical.get("published_at") or "").strip() or None
    url = str(canonical.get("url") or "").strip()
    cls = preset["evidence_class"]
    scope = preset["market_scope"]
    claims: Dict[str, Any] = {}
    if price is not None:
        claims["price"] = round(price, 2)
    if sales is not None:
        claims["monthly_sales"] = _int_if_whole(sales)
    if search_vol is not None and cls == "direct_data" and scope == "amazon_us":
        claims["search_volume_weekly"] = _int_if_whole(search_vol)
    if trend is not None and cls == "direct_data" and scope == "amazon_us":
        claims["exact_trend_pct"] = trend
    if aba_rank is not None and cls == "direct_data" and scope == "amazon_us":
        claims["aba_rank"] = _int_if_whole(aba_rank)
    heat_metrics: Dict[str, Any] = {}
    if likes is not None:
        heat_metrics["likes"] = _int_if_whole(likes)
    if views is not None:
        heat_metrics["views"] = _int_if_whole(views)
    if cls == "direct_data" and scope != "amazon_us" and sales is not None:
        heat_metrics["platform_sales"] = _int_if_whole(sales)
    if cls == "manual_import" and sales is not None:
        heat_metrics["manual_reported_sales"] = _int_if_whole(sales)
    return {
        "title": title,
        "title_zh": title,
        "keyword_market": keyword_market,
        "keyword_en": keyword_en or (title if re.fullmatch(r"[A-Za-z0-9\s\-&'/]+", title) else ""),
        "keyword_zh": keyword_zh,
        "asin": asin,
        "product_id": str(canonical.get("product_id") or "").strip() or None,
        "source_url": url,
        "published_at": published_at,
        "raw_title": title,
        "raw_summary": f"导入文件 {filename} 第 {row_no} 行（{preset['platform']} · {EVIDENCE_CLASSES[cls]}）",
        "metrics": {
            "price": round(price, 2) if price is not None else None,
            "monthly_sales": _int_if_whole(sales),
            "search_volume_weekly": _int_if_whole(search_vol),
            "exact_trend_pct": trend,
            "aba_rank": _int_if_whole(aba_rank),
            "likes": _int_if_whole(likes),
            "views": _int_if_whole(views),
        },
        "locator": {"file": filename, "row": row_no, "url": url or None},
        "evidence_class": cls,
        "evidence_label": EVIDENCE_CLASSES[cls],
        "market_scope": scope,
        "platform": preset["platform"],
        "preset_id": preset["id"],
        "claims": claims,
        "heat_metrics": heat_metrics,
        "raw_fields": raw_fields,
    }


def _parse_excel_bytes(raw_bytes: bytes) -> List[Tuple[int, Dict[str, Any]]]:
    """用 openpyxl 只读解析 .xlsx / .xlsm 数据（data_only=True，绝不执行宏或公式）。"""
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Excel 解析失败：{exc}") from exc
    try:
        ws = wb.worksheets[0]
        raw_rows = [list(r) for _, r in zip(range(MAX_IMPORT_ROWS + 20), ws.iter_rows(values_only=True))]
    finally:
        wb.close()
    if len(raw_rows) < 2:
        raise ValueError("Excel 表格为空或缺少数据行")
    header = [str(c).strip() if c is not None else "" for c in raw_rows[0]]
    if not any(header):
        raise ValueError("Excel 缺少表头")
    if len(header) > 60:
        raise ValueError("Excel 列数过多")
    out: List[Tuple[int, Dict[str, Any]]] = []
    for idx, row in enumerate(raw_rows[1:], 2):
        if len(out) >= MAX_IMPORT_ROWS + 1:
            raise ValueError(f"导入数据超过 {MAX_IMPORT_ROWS} 行配额上限")
        if any(c not in (None, "") for c in row):
            rec = {header[i]: (row[i] if i < len(row) else None) for i in range(len(header)) if header[i]}
            out.append((idx, rec))
    return out


def parse_import_bytes(
    filename: str,
    raw_bytes: bytes,
    preset_id: str = "amazon_export",
) -> Dict[str, Any]:
    """解析二进制或文本导出文件（支持 CSV/TSV/JSON/XLSX/XLSM），绝不执行脚本或宏。"""
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise ValueError("导入内容必须是字节流")
    raw_bytes = bytes(raw_bytes)
    name = _safe_filename(filename)
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED_IMPORT_EXTS:
        raise ValueError(f"仅支持合法导出的 {', '.join(ALLOWED_IMPORT_EXTS)} 数据文件，不执行脚本/宏")
    if ext in (".xlsx", ".xlsm"):
        if len(raw_bytes) > 5 * MAX_IMPORT_BYTES:
            raise ValueError("Excel 文件超过 5MB 上限")
        if raw_bytes[:2] != b"PK":
            raise ValueError("Excel 文件头无效（需标准 OOXML .xlsx/.xlsm）")
        preset = IMPORT_PRESETS.get(preset_id)
        if not preset:
            raise ValueError("未知导入模板")
        rows = _parse_excel_bytes(raw_bytes)
        return _finalize_import_rows(name, preset, raw_bytes, rows, rows)
    text = None
    for enc in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("无法识别导入文件文本编码")
    return parse_import_file(name, text, preset_id)


def _finalize_import_rows(
    name: str,
    preset: Dict[str, Any],
    raw_bytes: bytes,
    rows: List[Tuple[int, Dict[str, Any]]],
    source_rows: Any,
) -> Dict[str, Any]:
    if len(rows) > MAX_IMPORT_ROWS or len(source_rows) > MAX_IMPORT_ROWS:
        raise ValueError(f"导入数据超过 {MAX_IMPORT_ROWS} 行配额上限")
    formula_scan = dgg.scan_formula_errors([r for _, r in rows])
    items: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    warnings: List[str] = list(formula_scan["warnings"])
    for row_no, row in rows:
        mapped = _canonicalize_row(row, preset["aliases"])
        item = _import_item_from_row(mapped["canonical"], mapped["raw_fields"], preset, name, row_no)
        if item is None:
            rejected.append({"row": row_no, "reason": "缺少标题/商品名称"})
            continue
        items.append(item)
    row_check = dgg.validate_product_row_count(len(items), len(rows))
    if len(rows) >= 2 and not row_check["sufficient"] and len(items) > 0:
        warnings.extend(row_check["warnings"])
    if rejected:
        warnings.append(f"{len(rejected)} 行因缺少标题未导入")
    if preset["evidence_class"] == "manual_import":
        warnings.append("本模板标记为手工导入，不作为平台直接数据或亚马逊需求证据")
    elif preset["market_scope"] == "other_platform":
        warnings.append("本模板为其他平台合法导出（直接数据），平台销量/播放仅作热度参考，不等同美国站亚马逊需求")
    return {
        "filename": name,
        "preset_id": preset["id"],
        "preset_label": preset["label"],
        "platform": preset["platform"],
        "evidence_class": preset["evidence_class"],
        "evidence_label": EVIDENCE_CLASSES[preset["evidence_class"]],
        "market_scope": preset["market_scope"],
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "row_count": len(rows),
        "rows_accepted": len(items),
        "rows_rejected": len(rejected),
        "formula_error_count": formula_scan["formula_error_count"],
        "formula_error_samples": formula_scan["samples"],
        "valid_product_rows": row_check["valid_product_rows"],
        "rejected": rejected,
        "warnings": list(dict.fromkeys(warnings)),
        "items": items,
    }


def parse_import_file(
    filename: str,
    content: str,
    preset_id: str = "amazon_export",
) -> Dict[str, Any]:
    """解析合法导出文件（CSV/TSV/JSON/XLSX/XLSM），只读数据、不执行任何代码。"""
    if not isinstance(content, str):
        raise ValueError("导入内容必须是文本数据")
    name = _safe_filename(filename)
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED_IMPORT_EXTS:
        raise ValueError(f"仅支持合法导出的 {', '.join(ALLOWED_IMPORT_EXTS)} 数据文件，不执行脚本/宏")
    if ext in (".xlsx", ".xlsm"):
        b64 = content[7:] if content.startswith("base64:") else content
        try:
            raw_excel = base64.b64decode(b64, validate=True)
        except Exception as exc:  # noqa: BLE001
            raise ValueError("Excel 文件需通过二进制上传或 base64 编码提交") from exc
        return parse_import_bytes(name, raw_excel, preset_id)
    raw_bytes = content.encode("utf-8", errors="replace")
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise ValueError(f"导入文件超过 {MAX_IMPORT_BYTES // 1000}KB 上限")
    if "\x00" in content or content.startswith("#!"):
        raise ValueError("导入内容疑似二进制或脚本，已拒绝")
    preset = IMPORT_PRESETS.get(preset_id)
    if not preset:
        raise ValueError("未知导入模板")
    rows: List[Tuple[int, Dict[str, Any]]] = []
    if ext == ".json":
        try:
            payload = json.loads(content.lstrip("\ufeff"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON 解析失败：{exc.msg}") from exc
        if isinstance(payload, dict):
            for key in ("items", "products", "rows", "records", "data"):
                if isinstance(payload.get(key), list):
                    payload = payload[key]
                    break
            else:
                payload = [payload]
        if not isinstance(payload, list):
            raise ValueError("JSON 顶层应为数组或含 items 数组的对象")
        for idx, entry in enumerate(payload, 1):
            if isinstance(entry, dict):
                rows.append((idx, entry))
            elif len(payload) <= MAX_IMPORT_ROWS:
                rows.append((idx, {}))
        source_rows = payload
    else:
        delimiter = "\t" if ext == ".tsv" else ","
        try:
            reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")), delimiter=delimiter)
            header = [str(h).strip().lstrip("\ufeff") for h in (reader.fieldnames or [])]
            if not header:
                raise ValueError("CSV 缺少表头")
            if len(header) > 60:
                raise ValueError("CSV 列数过多")
            for idx, row in enumerate(reader, 2):
                if idx - 1 > MAX_IMPORT_ROWS + 1:
                    raise ValueError(f"导入数据超过 {MAX_IMPORT_ROWS} 行配额上限")
                if any(str(v or "").strip() for v in row.values()):
                    rows.append((idx, {k: v for k, v in row.items() if k is not None}))
            source_rows = rows
        except csv.Error as exc:
            raise ValueError(f"CSV 解析失败：{exc}") from exc
    return _finalize_import_rows(name, preset, raw_bytes, rows, source_rows)


# ---------------- 雷达采集结果归一化 ----------------

def normalize_radar_item(item: Dict[str, Any], source: Dict[str, Any], now: Any = None) -> Dict[str, Any]:
    title = str(
        item.get("title_zh") or item.get("keyword_market") or item.get("keyword_en")
        or item.get("title") or ""
    ).strip()[:180]
    metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
    asin_raw = str(metrics.get("asin") or item.get("asin") or "").strip().upper()
    asin = asin_raw if re.fullmatch(r"[A-Z0-9]{10}", asin_raw) else None
    price = metrics.get("unit_price_exact")
    price = float(price) if _is_number(price) and price > 0 else None
    sales = _to_number(metrics.get("monthly_sales"))
    aba_rank = _to_number(metrics.get("aba_rank"))
    search_vol = _to_number(metrics.get("search_volume_weekly"))
    scope = source.get("market_scope") or "news"
    cls = source.get("evidence_class") or "news_mention"
    claims: Dict[str, Any] = {}
    heat_metrics: Dict[str, Any] = {}
    if price is not None:
        claims["price"] = round(price, 2)
    if cls == "direct_data" and scope == "amazon_us":
        if aba_rank is not None:
            claims["aba_rank"] = _int_if_whole(aba_rank)
        if search_vol is not None:
            claims["search_volume_weekly"] = _int_if_whole(search_vol)
        if sales is not None:
            claims["monthly_sales"] = _int_if_whole(sales)
    elif cls == "direct_data" and sales is not None:
        heat_metrics["platform_sales"] = _int_if_whole(sales)
    for key in ("reddit_score", "likes", "views", "play_count", "monthly_sales"):
        val = _to_number(metrics.get(key))
        if val is not None:
            target_key = key if key != "monthly_sales" else "platform_sales"
            if key == "monthly_sales" and cls == "direct_data" and scope == "amazon_us":
                continue
            heat_metrics[target_key] = _int_if_whole(val)
    if source.get("source_id") == "public:reddit":
        heat_metrics.setdefault("news_mentions", 1)
    elif cls == "news_mention":
        heat_metrics.setdefault("news_mentions", 1)
    return {
        "title": title,
        "title_zh": title,
        "keyword_market": str(item.get("keyword_market") or "").strip(),
        "keyword_en": str(item.get("keyword_en") or "").strip(),
        "keyword_zh": str(item.get("keyword_zh") or "").strip(),
        "asin": asin,
        "product_id": str(item.get("id") or "").strip() or None,
        "source_url": str(item.get("source_url") or "").strip(),
        "published_at": str(item.get("published_at") or "").strip() or None,
        "raw_title": str(item.get("summary") or title)[:260],
        "raw_summary": str(item.get("summary") or "")[:260],
        "metrics": dict(metrics),
        "locator": {
            "url": str(item.get("source_url") or "").strip() or None,
            "item_id": str(item.get("id") or "").strip() or None,
            "row": None,
        },
        "evidence_class": cls,
        "evidence_label": EVIDENCE_CLASSES.get(cls, cls),
        "market_scope": scope,
        "platform": source.get("platform") or source.get("name") or "",
        "claims": claims,
        "heat_metrics": heat_metrics,
        "raw_fields": {},
    }


# ---------------- 去重、证据归集与状态计算 ----------------

def norm_text(text: Any) -> str:
    s = unicodedata.normalize("NFKC", str(text or "")).lower()
    s = re.sub(r"[^\w\u4e00-\u9fff]+", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


def dedup_keys_for(item: Dict[str, Any]) -> List[str]:
    keys: List[str] = []
    asin = str(item.get("asin") or "").strip().upper()
    if asin:
        keys.append("asin:" + asin)
    for raw in (item.get("keyword_market"), item.get("keyword_en"), item.get("keyword_zh"), item.get("title")):
        norm = norm_text(raw)
        if norm:
            k = "kw:" + norm
            if k not in keys:
                keys.append(k)
    if not keys:
        keys.append("kw:" + hashlib.sha1(json.dumps(item, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12])
    return keys


def candidate_id_for(keys: Iterable[str], salt: str = "") -> str:
    first = sorted(keys)[0]
    raw = (str(salt) + "|" if salt else "") + first
    return "DISC-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10].upper()


def _locator_key(item: Dict[str, Any], source_id: Optional[str] = None) -> str:
    loc = item.get("locator") or {}
    parts = [
        str(source_id if source_id is not None else (item.get("source_id") or "")),
        str(loc.get("url") or ""),
        str(loc.get("file") or ""),
        str(loc.get("row") if loc.get("row") is not None else ""),
        str(loc.get("item_id") or ""),
    ]
    return "|".join(parts)


def _evidence_id(round_no: int, locator_key: str, item: Dict[str, Any]) -> str:
    digest = hashlib.sha256(f"{round_no}|{locator_key}|{item.get('title')}".encode("utf-8")).hexdigest()[:12]
    return "EVD-" + digest.upper()


def _conflict_signature(field: str, values: List[Any]) -> str:
    norm_vals = sorted({str(v) for v in values})
    return hashlib.sha256((field + "|" + "|".join(norm_vals)).encode("utf-8")).hexdigest()[:16]


def _value_equal(a: Any, b: Any) -> bool:
    if _is_number(a) or _is_number(b):
        na, nb = _to_number(a), _to_number(b)
        return na is not None and nb is not None and abs(na - nb) < 1e-9
    return str(a) == str(b)


def _compare_scope(scope: Any) -> str:
    """只比较同一口径平台的数值，避免把 TikTok 销量与 Amazon 销量误判为冲突。"""
    s = str(scope or "")
    if s in ("amazon_us", "manual_unknown"):
        return "amazon"
    if s == "other_platform":
        return "other_platform"
    return s or "unknown"


def _build_conflicts(candidate: Dict[str, Any], now: Any) -> List[Dict[str, Any]]:
    resolutions = candidate.get("conflict_resolutions") or []
    active_fields: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for e in candidate.get("evidence") or []:
        scope_group = _compare_scope(e.get("market_scope"))
        for field, val in (e.get("claims") or {}).items():
            if field not in CONFLICT_FIELDS or val is None:
                continue
            active_fields.setdefault((field, scope_group), []).append({
                "value": val,
                "source_id": e.get("source_id"),
                "source_name": e.get("source_name"),
                "evidence_class": e.get("evidence_class"),
                "evidence_label": e.get("evidence_label"),
                "market_scope": e.get("market_scope"),
                "platform": e.get("platform"),
                "locator": e.get("locator"),
                "collected_at": e.get("collected_at"),
                "published_at": e.get("published_at"),
                "evidence_id": e.get("evidence_id"),
            })
    out: List[Dict[str, Any]] = []
    for (field, scope_group), rows in active_fields.items():
        unique_vals: List[Any] = []
        for r in rows:
            if not any(_value_equal(r["value"], u) for u in unique_vals):
                unique_vals.append(r["value"])
        if len(unique_vals) <= 1:
            continue
        sig = _conflict_signature(field, unique_vals)
        resolution = next((x for x in resolutions if x.get("field") == field and x.get("values_signature") == sig), None)
        out.append({
            "id": "CFT-" + sig.upper(),
            "field": field,
            "field_label": {"price": "售价", "monthly_sales": "销量", "search_volume_weekly": "周搜索量"}.get(field, field),
            "scope_group": scope_group,
            "status": "已人工复核" if resolution else "待审",
            "signature": sig,
            "values": rows,
            "unique_values": unique_vals,
            "resolution": resolution,
            "preserved": True,
        })
    return out


def _extract_heat(candidate: Dict[str, Any]) -> Dict[str, Any]:
    evidence = candidate.get("evidence") or []
    observed: List[Dict[str, Any]] = []
    news_mentions = 0
    manual_entries = 0
    direct_entries = 0
    for e in evidence:
        cls = e.get("evidence_class")
        if cls == "news_mention":
            news_mentions += 1
        elif cls == "manual_import":
            manual_entries += 1
        elif cls == "direct_data":
            direct_entries += 1
        hm = e.get("heat_metrics") or {}
        for metric, value in hm.items():
            if value is None:
                continue
            if metric == "news_mentions":
                continue
            observed.append({
                "source_id": e.get("source_id"),
                "source_name": e.get("source_name"),
                "evidence_class": cls,
                "platform": e.get("platform"),
                "metric": metric,
                "value": value,
                "locator": e.get("locator"),
                "collected_at": e.get("collected_at"),
                "published_at": e.get("published_at"),
            })
    return {
        "observed": observed,
        "news_mentions": news_mentions,
        "manual_entries": manual_entries,
        "direct_entries": direct_entries,
        "present": bool(observed or news_mentions or manual_entries),
        "note": "热度/提及/其他平台表现只作线索，不能替代美国站亚马逊实际需求证据。",
    }


def _extract_amazon_demand(candidate: Dict[str, Any], conflicts: List[Dict[str, Any]]) -> Dict[str, Any]:
    evidence = candidate.get("evidence") or []
    metrics: Dict[str, Any] = {}
    sources: List[Dict[str, Any]] = []
    resolved_map: Dict[str, Any] = {}
    for c in conflicts:
        if c.get("status") == "已人工复核" and c.get("resolution"):
            resolved_map[c["field"]] = c["resolution"].get("accepted_value")
    for e in evidence:
        if e.get("evidence_class") != "direct_data" or e.get("market_scope") != "amazon_us":
            continue
        for field in ("search_volume_weekly", "monthly_sales", "aba_rank", "exact_trend_pct"):
            val = (e.get("claims") or {}).get(field)
            if val is None:
                continue
            if field in resolved_map and field in CONFLICT_FIELDS:
                val = resolved_map[field]
            metrics[field] = val
            sources.append({
                "field": field,
                "value": val,
                "source_id": e.get("source_id"),
                "source_name": e.get("source_name"),
                "platform": e.get("platform"),
                "locator": e.get("locator"),
                "evidence_class": e.get("evidence_class"),
            })
    links = candidate.get("links") or {}
    hotspot = links.get("hotspot") or {}
    hotspot_state = hotspot.get("state")
    reverse = links.get("reverse") or {}
    reverse_state = reverse.get("state")
    status = "missing"
    verified = False
    reason = "无美国站亚马逊直接需求证据（新闻提及、手工导入、短视频/其他平台销量都不等于美国站需求）"
    if hotspot_state == "window_falsified":
        status = "falsified"
        reason = "站外热点证伪已判定当前窗口证伪：" + str(hotspot.get("reason") or "")[:160]
    elif hotspot_state == "evidence_conflict":
        status = "hotspot_conflict"
        reason = "站外热点证伪发现证据冲突：" + str(hotspot.get("reason") or "")[:160]
    elif hotspot_state == "evidence_supported":
        status = "hotspot_verified"
        verified = True
        reason = "站外热点证伪双链证据支持（仅代表可进入下一道门）：" + str(hotspot.get("reason") or "")[:160]
    elif hotspot_state in ("pending_verification", "lead", "hard_gate_paused"):
        status = "hotspot_pending"
        reason = "站外热点证伪尚未通过：" + str(hotspot.get("reason") or "")[:160]
    elif metrics.get("search_volume_weekly") is not None and _to_number(metrics.get("search_volume_weekly")) > 0:
        status = "direct_amazon_metric"
        verified = True
        reason = "已有美国站亚马逊直接数据（搜索量/销量口径）"
    elif metrics.get("monthly_sales") is not None and _to_number(metrics.get("monthly_sales")) > 0:
        status = "direct_amazon_metric"
        verified = True
        reason = "已有美国站亚马逊直接销量数据"
    elif metrics.get("aba_rank") is not None:
        status = "ranking_only"
        reason = "仅有公开榜单排名，未证实美国站实际搜索量/销量"
    elif sources:
        status = "direct_metric_pending"
        reason = "有美国站直接字段但数值不足或为 0，仍缺有效需求证据"
    return {
        "status": status,
        "verified": verified,
        "metrics": metrics,
        "sources": sources,
        "reason": reason,
        "hotspot_state": hotspot_state,
        "reverse_state": reverse_state,
        "note": "只承认美国站亚马逊直接需求证据或证伪通过结果；热度单独出现不构成需求。",
    }


def _append_state_history(candidate: Dict[str, Any], state: str, reason: str, round_no: int, now: Any) -> None:
    history = candidate.setdefault("state_history", [])
    if history and history[-1].get("state") == state and history[-1].get("reason") == reason:
        return
    history.append({
        "at": now_iso(now),
        "round": round_no,
        "from": history[-1]["state"] if history else None,
        "to": state,
        "state": state,
        "state_label": ev.STATE_LABELS.get(state, state),
        "reason": reason,
    })
    if len(history) > 80:
        del history[:-80]


def recompute_candidate(candidate: Dict[str, Any], now: Any = None, round_no: Optional[int] = None) -> Dict[str, Any]:
    """按保留的全部证据重算冲突、热度、需求、缺口与状态；不回写原始证据/定位/时间。"""
    rnd = round_no if round_no is not None else int(candidate.get("last_round") or 0)
    conflicts = _build_conflicts(candidate, now)
    candidate["conflicts"] = conflicts
    active_conflicts = [c for c in conflicts if c.get("status") != "已人工复核"]
    heat = _extract_heat(candidate)
    demand = _extract_amazon_demand(candidate, conflicts)
    direct_evidence = [e for e in candidate.get("evidence") or [] if e.get("evidence_class") == "direct_data"]
    classes = []
    for e in candidate.get("evidence") or []:
        label = e.get("evidence_label") or EVIDENCE_CLASSES.get(e.get("evidence_class"), e.get("evidence_class"))
        if label not in classes:
            classes.append(label)
    candidate["provenance_classes"] = classes
    links = candidate.setdefault("links", {})
    hotspot = links.get("hotspot") or {}
    reverse = links.get("reverse") or {}
    gaps: List[Dict[str, str]] = []
    if not direct_evidence:
        gaps.append({
            "code": "direct_data",
            "label": "缺直接数据（仅新闻提及/手工导入）",
            "action": "导入平台合法导出文件（如 Amazon 后台导出）或接入已配置的第三方能力取直接数据",
        })
    if not demand["verified"]:
        if demand["status"] == "falsified":
            gaps.append({
                "code": "amazon_demand_falsified",
                "label": "美国站当前窗口需求已被证伪",
                "action": "更换形态/同义词或放弃当前窗口，保留证伪假设与复核入口",
            })
        elif demand["status"] == "ranking_only":
            gaps.append({
                "code": "amazon_demand",
                "label": "仅有榜单排名，缺美国站实际需求证据",
                "action": "补采美国站精确词周搜/同比与同形态销量，或提交站外热点证伪补齐站内双链证据",
            })
        elif demand["status"] in ("hotspot_pending", "hotspot_conflict"):
            gaps.append({
                "code": "offsite_verification",
                "label": "站外热点证伪尚未通过",
                "action": "补录站内精确词周搜/趋势、Top3 集中度、销量与利润证据后重新核验",
            })
        else:
            gaps.append({
                "code": "amazon_demand",
                "label": "缺美国站亚马逊实际需求证据（热度不等于需求）",
                "action": "补采美国站 ABA 精确词周搜/趋势与同形态销量，或提交站外热点证伪补齐站内证据",
            })
    if active_conflicts:
        fields = "、".join(c.get("field_label") or c.get("field") for c in active_conflicts)
        gaps.append({
            "code": "evidence_conflict",
            "label": f"证据冲突待审：{fields}",
            "action": "人工复核各来源原始定位与时间，选择可信值并保留冲突历史，未复核前不推进",
        })
    next_actions = [g["action"] for g in gaps]
    if not links.get("hotspot"):
        next_actions.append("可选：提交站外热点证伪（离线可用手填站内证据），补齐双链核验")
    if not links.get("reverse"):
        next_actions.append("可选：送逆向找品对应支线核验痛点/套装/规格/属性树")
    if demand["verified"] and not active_conflicts and direct_evidence:
        next_actions = ["证据仅支持进入下一道门：请在选品加工台/第3批候选池人工复核，不代表执行放行"]
    state = ev.PENDING_VERIFICATION
    reason = ""
    falsified_hypothesis = None
    if hotspot.get("state") == "window_falsified":
        state = ev.WINDOW_FALSIFIED
        falsified_hypothesis = hotspot.get("falsified_hypothesis") or f"假设「{candidate.get('keyword_market') or candidate.get('title')}」在美国站当前窗口存在可承接需求"
        reason = demand["reason"]
        if demand["metrics"].get("search_volume_weekly") or demand["metrics"].get("monthly_sales"):
            if demand["status"] != "falsified":
                pass
        # 若同时存在与证伪相反的直接需求指标，保留冲突提示而不是自动放行
        if demand["metrics"].get("search_volume_weekly") and _to_number(demand["metrics"].get("search_volume_weekly")) > 0:
            state = ev.EVIDENCE_CONFLICT
            reason = "站外证伪判定当前窗口证伪，但美国站直接搜索指标为正，两路证据冲突待人工复核；不自动放行"
    elif reverse.get("state") == "hard_gate_paused":
        state = ev.HARD_GATE_PAUSED
        reason = "逆向找品触发硬门暂停：" + str(reverse.get("reason") or "")[:160]
    elif active_conflicts:
        state = ev.EVIDENCE_CONFLICT
        fields = "、".join(c.get("field_label") or c.get("field") for c in active_conflicts)
        reason = f"跨来源证据冲突待审：{fields}；已保留全部原始值与定位，不自动采用任一方"
    elif hotspot.get("state") == "evidence_conflict":
        state = ev.EVIDENCE_CONFLICT
        reason = demand["reason"]
    elif not direct_evidence:
        state = ev.LEAD if heat.get("present") else ev.PENDING_VERIFICATION
        reason = "仅有新闻提及/手工导入等线索，缺直接数据与美国站需求证据；热度不直接放行"
    elif hotspot.get("state") in ("pending_verification", "lead", "hard_gate_paused"):
        state = ev.PENDING_VERIFICATION
        reason = demand["reason"] or "站外证伪待补证"
    elif not demand["verified"]:
        state = ev.PENDING_VERIFICATION
        reason = demand["reason"]
    else:
        state = ev.EVIDENCE_SUPPORTED
        bits = [f"直接数据 {len(direct_evidence)} 条"]
        if demand["metrics"].get("search_volume_weekly") is not None:
            bits.append(f"美国站周搜 {demand['metrics']['search_volume_weekly']}")
        if demand["metrics"].get("monthly_sales") is not None:
            bits.append(f"美国站销量 {demand['metrics']['monthly_sales']}")
        if hotspot.get("state") == "evidence_supported":
            bits.append("站外证伪通过")
        reason = "；".join(bits) + "；证据支持仅代表可进入下一门，不代表执行通过"
    candidate["heat"] = heat
    candidate["amazon_demand"] = demand
    candidate["gaps"] = gaps
    candidate["next_actions"] = list(dict.fromkeys(next_actions))
    candidate["heat_only"] = bool(heat.get("present") and not demand["verified"] and not direct_evidence)
    candidate["state"] = state
    candidate["state_label"] = ev.STATE_LABELS.get(state, state)
    candidate["state_desc"] = ev.STATE_DESCRIPTIONS.get(state, "")
    candidate["reason"] = reason
    candidate["falsified_hypothesis"] = falsified_hypothesis
    candidate["can_enter_next_gate"] = state in (ev.EVIDENCE_SUPPORTED, ev.SAMPLING_REVIEW)
    candidate["execution_approved"] = False
    candidate["updated_at"] = now_iso(now)
    candidate["missing_evidence"] = [g["label"] for g in gaps]
    _append_state_history(candidate, state, reason, rnd, now)
    return candidate


def merge_normalized_item(
    candidates: List[Dict[str, Any]],
    item: Dict[str, Any],
    task: Dict[str, Any],
    source: Dict[str, Any],
    round_no: int,
    now: Any = None,
) -> Tuple[Dict[str, Any], bool, bool, bool]:
    """把一条归一化线索并入候选集合。

    返回 (candidate, is_new_candidate, is_duplicate, evidence_added)。
    - 同轮/跨轮同来源同定位只计重复，不重复追加证据；
    - 跨来源证据全部保留（含原始定位与时间），即使候选去重。
    """
    keys = dedup_keys_for(item)
    existing = None
    for c in candidates:
        if set(c.get("dedup_keys") or []) & set(keys):
            existing = c
            break
    loc_key = _locator_key(item, source.get("source_id"))
    if existing is None:
        cid = candidate_id_for(keys, task.get("id") or "")
        while any(c.get("id") == cid for c in candidates):
            cid = cid + "X"
        candidate = {
            "id": cid,
            "task_id": task["id"],
            "site": task.get("site") or "US",
            "title": item.get("title") or "未命名线索",
            "title_zh": item.get("title_zh") or item.get("title") or "未命名线索",
            "keyword_market": item.get("keyword_market") or "",
            "keyword_en": item.get("keyword_en") or "",
            "keyword_zh": item.get("keyword_zh") or "",
            "asin": item.get("asin"),
            "dedup_keys": keys,
            "provenance_classes": [],
            "evidence": [],
            "evidence_keys": [],
            "conflicts": [],
            "conflict_resolutions": [],
            "review_history": [],
            "links": {},
            "method_id": task.get("method_id"),
            "method_version": task.get("method_version"),
            "method_tags": list(dict.fromkeys(([task["method_id"]] if task.get("method_id") else []) + list(task.get("method_tags") or []))),
            "first_round": round_no,
            "last_round": round_no,
            "rounds_seen": [round_no],
            "first_seen_at": now_iso(now),
            "last_seen_at": now_iso(now),
            "appearances_count": 0,
            "duplicate_hits": 0,
            "state_history": [],
            "execution_approved": False,
        }
        candidates.append(candidate)
        is_new = True
    else:
        candidate = existing
        is_new = False
        candidate["duplicate_hits"] = int(candidate.get("duplicate_hits") or 0) + 1
        for k in keys:
            if k not in candidate.setdefault("dedup_keys", []):
                candidate["dedup_keys"].append(k)
        if item.get("asin") and not candidate.get("asin"):
            candidate["asin"] = item["asin"]
        for field in ("keyword_market", "keyword_en", "keyword_zh"):
            if item.get(field) and not candidate.get(field):
                candidate[field] = item[field]
        if round_no not in candidate.setdefault("rounds_seen", []):
            candidate["rounds_seen"].append(round_no)
        candidate["last_round"] = round_no
        candidate["last_seen_at"] = now_iso(now)
    evidence_keys = candidate.setdefault("evidence_keys", [])
    if loc_key in evidence_keys:
        # 同来源同定位在本轮/跨轮重复出现：只记重复，不重复追加证据
        recompute_candidate(candidate, now, round_no)
        return candidate, is_new, True, False
    evidence = {
        "evidence_id": _evidence_id(round_no, loc_key, item),
        "source_id": source.get("source_id"),
        "source_name": source.get("name") or source.get("platform"),
        "source_kind": source.get("kind"),
        "evidence_class": item.get("evidence_class"),
        "evidence_label": item.get("evidence_label") or EVIDENCE_CLASSES.get(item.get("evidence_class"), ""),
        "market_scope": item.get("market_scope"),
        "platform": item.get("platform") or source.get("platform"),
        "preset_id": item.get("preset_id"),
        "round_no": round_no,
        "locator": item.get("locator") or {},
        "collected_at": now_iso(now),
        "published_at": item.get("published_at"),
        "raw_title": item.get("raw_title") or item.get("title"),
        "raw_summary": item.get("raw_summary") or "",
        "raw_metrics": item.get("metrics") or {},
        "raw_fields": item.get("raw_fields") or {},
        "claims": item.get("claims") or {},
        "heat_metrics": item.get("heat_metrics") or {},
    }
    candidate.setdefault("evidence", []).append(evidence)
    evidence_keys.append(loc_key)
    candidate["appearances_count"] = len(evidence_keys)
    if not candidate.get("asin") and item.get("asin"):
        candidate["asin"] = item["asin"]
    recompute_candidate(candidate, now, round_no)
    return candidate, is_new, not is_new, True


def resolve_candidate_conflict(
    candidate: Dict[str, Any],
    field: str,
    accepted_value: Any,
    source_id: Optional[str] = None,
    note: str = "",
    now: Any = None,
) -> Dict[str, Any]:
    conflict = next((c for c in candidate.get("conflicts") or [] if c.get("field") == field and c.get("status") != "已人工复核"), None)
    if not conflict:
        raise ValueError(f"未找到字段 {field} 的待审冲突")
    matched = None
    for row in conflict.get("values") or []:
        if source_id and row.get("source_id") != source_id:
            continue
        if _value_equal(row.get("value"), accepted_value) or str(row.get("value")) == str(accepted_value):
            matched = row
            break
    if matched is None:
        raise ValueError("采纳值必须来自冲突记录中的任一来源原始值（保留原始证据，不允许凭空写入）")
    resolution = {
        "field": field,
        "values_signature": conflict["signature"],
        "accepted_value": matched["value"],
        "accepted_source_id": matched.get("source_id"),
        "accepted_evidence_id": matched.get("evidence_id"),
        "note": str(note or "").strip()[:300],
        "reviewed_at": now_iso(now),
        "reviewed_by": "local",
    }
    candidate.setdefault("conflict_resolutions", []).append(resolution)
    candidate.setdefault("review_history", []).append({"action": "resolve_conflict", **resolution})
    recompute_candidate(candidate, now, int(candidate.get("last_round") or 0))
    return candidate


def link_candidate(candidate: Dict[str, Any], kind: str, payload: Dict[str, Any], now: Any = None) -> Dict[str, Any]:
    links = candidate.setdefault("links", {})
    entry = dict(payload)
    entry["linked_at"] = now_iso(now)
    links[kind] = entry
    candidate.setdefault("review_history", []).append({"action": f"link_{kind}", "at": now_iso(now), **{k: v for k, v in entry.items() if k in ("id", "state", "member", "task_id", "branch")}})
    recompute_candidate(candidate, now, int(candidate.get("last_round") or 0))
    return candidate
