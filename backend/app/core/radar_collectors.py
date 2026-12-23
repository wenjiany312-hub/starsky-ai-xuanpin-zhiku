# -*- coding: utf-8 -*-
"""选品灵感雷达第一轨（免费公开采集器 + 声明式 YAML radar_skills 安全执行器）。

红线：
- 只访问公开页面、公开 RSS 与免费存档接口；遇 403/429/CAPTCHA/Turnstile 立即优雅降级为 degraded，绝不绕过。
- 自定义 YAML radar_skills 强制校验 https:// 且每一跳重定向必须通过 _assert_public_host 防内网 SSRF。
"""
from __future__ import annotations

import asyncio
import datetime
import html as _html
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import yaml
from bs4 import BeautifulSoup

from app.core.config import settings
from app.core.jsonio import read_json
from app.core.logger import logger
from app.core.radar_catalog import (
    CN_PRODUCT,
    PRODUCT_WORDS,
    english_gloss_key,
    has_product_noun,
    get_site_catalog,
    is_clean_product_signal,
    make_signal_id,
    normalize_signal_keywords,
    normalize_site,
)
from app.core.voc_source import ArcticShift
from app.service.image_service import _assert_public_host

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_ANTI_BOT_MARKERS = ("captcha", "cf-turnstile", "just a moment", "verify you are human", "hcaptcha")
_SALES_SURGE_RE = re.compile(r"(?:周销|月销|日销|热销|爆卖|GMV|销售额|环比涨|暴涨|飙升|大卖|viral|bestseller|trending)", re.I)
_MAX_SKILL_BYTES = 1_500_000
USER_SKILLS_DIR = settings.LOCAL_CONFIG_DIR / "radar_skills"
SKILL_STATE_PATH = settings.STORAGE_DIR / "radar_skills_state.json"


def _today_str() -> str:
    return datetime.date.today().isoformat()


def _is_bot_gated(status_code: int, body_head: str) -> bool:
    if status_code in (401, 403, 429, 503):
        return True
    low = (body_head or "")[:1600].lower()
    return any(tok in low for tok in _ANTI_BOT_MARKERS)


def _extract_en_phrase_from_headline(headline: str) -> str:
    core = re.split(r"\s+[-|—–]\s+(?:[A-Z][A-Za-z0-9\s.&']{1,35})$", headline or "")[0].strip()
    tokens = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9'-]*", core)
    skip_heads = {"the", "best", "top", "new", "why", "how", "this", "these", "viral", "trending", "amazon", "tiktok", "temu"}
    for idx, tok in enumerate(tokens):
        low = tok.lower()
        if english_gloss_key(low) in PRODUCT_WORDS:
            start = max(0, idx - 2)
            while start < idx and (tokens[start].lower() in skip_heads or tokens[start].isdigit()):
                start += 1
            phrase = " ".join(tokens[start : idx + 1]).strip()
            if len(phrase) >= 4:
                return phrase[:70]
    return core[:70]


async def fetch_amz123_aba(site: str, client: httpx.AsyncClient, focus_query: str = "") -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    cfg = get_site_catalog(site)
    url = str(cfg.get("amz123_aba_url") or "").strip()
    if not url:
        return [], {
            "platform_id": "amazon_aba",
            "platform_label": cfg["platforms"][0]["name"],
            "status": "skipped",
            "count": 0,
            "message": f"{cfg['label']} 暂无公开 ABA 榜单源，可勾选本土零售与跨平台趋势源",
        }
    try:
        resp = await client.get(url, headers={"User-Agent": BROWSER_UA})
        text = resp.text or ""
        if _is_bot_gated(resp.status_code, text):
            return [], {
                "platform_id": "amazon_aba",
                "platform_label": cfg["platforms"][0]["name"],
                "status": "degraded",
                "count": 0,
                "message": f"源站限流或需要验证（HTTP {resp.status_code}），已跳过不强抓",
            }
        if resp.status_code != 200:
            return [], {
                "platform_id": "amazon_aba",
                "platform_label": cfg["platforms"][0]["name"],
                "status": "degraded",
                "count": 0,
                "message": f"请求返回 HTTP {resp.status_code}",
            }

        soup = BeautifulSoup(text, "html.parser")
        items: List[Dict[str, Any]] = []
        filtered = 0
        focus_l = (focus_query or "").strip().lower()

        rows = soup.select(".table-body-item")
        for row in rows:
            a_word = row.select_one("a.table-body-item-words-word") or row.select_one("a[href*='amazon.']")
            if not a_word:
                continue
            kw = " ".join(a_word.get_text(" ", strip=True).split())
            if not kw:
                continue
            if not is_clean_product_signal(kw, site=cfg["code"]) or not has_product_noun(kw, cfg["code"]):
                filtered += 1
                continue
            rank_box = row.select_one(".table-body-item-rank")
            ranks = []
            for sp in (rank_box.find_all("span", recursive=False) if rank_box else [])[:2]:
                value = sp.get_text(strip=True).lstrip("#").replace(",", "")
                ranks.append(int(value) if value.isdecimal() and int(value) > 0 else None)
            cur_rank, prev_rank = (ranks + [None, None])[:2]
            delta = prev_rank - cur_rank if cur_rank and prev_rank else None
            norm = normalize_signal_keywords(kw, site=cfg["code"], platform_id="amazon_aba")
            if focus_l and focus_l not in kw.lower() and focus_l not in norm["title_zh"].lower():
                continue
            href = a_word.get("href") or f"https://www.{cfg['amazon_domain']}/s?k={urllib.parse.quote_plus(kw)}"
            summary = f"本周 ABA 排名 #{cur_rank:,}" if cur_rank else "来源未提供可核验的本周排名"
            if delta is not None:
                change = f"上升 {delta:,} 名" if delta > 0 else ("持平" if delta == 0 else f"下降 {abs(delta):,} 名")
                summary += f"（较上周{change}）"
            items.append({
                "id": make_signal_id(cfg["code"], "amazon_aba", kw),
                "site": cfg["code"],
                "track": "free_skill",
                "platform_id": "amazon_aba",
                "platform_label": cfg["platforms"][0]["name"],
                "title_zh": norm["title_zh"],
                "keyword_market": norm["keyword_market"],
                "keyword_en": norm["keyword_en"],
                "keyword_zh": norm["keyword_zh"],
                "summary": summary,
                "metrics": {
                    "aba_rank": cur_rank,
                    "prev_rank": prev_rank,
                    "rank_delta": delta,
                    "price_hint": cfg["default_price_band"],
                    "unit_price_exact": None,
                    "monthly_sales": None,
                },
                "source_url": href,
                "published_at": _today_str(),
                "recommended_pack_id": norm["recommended_pack_id"],
            })

        items.sort(key=lambda x: (0 if (x["metrics"]["rank_delta"] or 0) > 0 else 1, -(x["metrics"]["rank_delta"] or 0), x["metrics"]["aba_rank"] or float("inf")))
        top_items = items[:35]
        return top_items, {
            "platform_id": "amazon_aba",
            "platform_label": cfg["platforms"][0]["name"],
            "status": "ok" if rows else "degraded",
            "count": len(top_items),
            "message": f"筛得 {len(top_items)} 个商品词（过滤 {filtered} 个品牌或非商品词）" if rows else "未识别到榜单结构",
        }
    except Exception as exc:  # noqa: BLE001
        return [], {
            "platform_id": "amazon_aba",
            "platform_label": cfg["platforms"][0]["name"],
            "status": "degraded",
            "count": 0,
            "message": f"网络或解析超时：{str(exc)[:80]}",
        }


async def fetch_amz123_flash(site: str, client: httpx.AsyncClient) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    cfg = get_site_catalog(site)
    url = "https://www.amz123.com/kx"
    try:
        resp = await client.get(url, headers={"User-Agent": BROWSER_UA})
        text = resp.text or ""
        if _is_bot_gated(resp.status_code, text) or resp.status_code != 200:
            return [], {
                "platform_id": "amz123_flash",
                "platform_label": "AMZ123 跨境爆品快讯",
                "status": "degraded",
                "count": 0,
                "message": f"快讯源受限（HTTP {resp.status_code}）",
            }
        soup = BeautifulSoup(text, "html.parser")
        out: List[Dict[str, Any]] = []
        seen = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "/kx/" not in href:
                continue
            title = " ".join(a.get_text(" ", strip=True).split())
            if len(title) < 8 or title in seen:
                continue
            seen.add(title)
            if not is_clean_product_signal(title, site=cfg["code"]):
                continue
            match = CN_PRODUCT.search(title)
            if not match or not _SALES_SURGE_RE.search(title):
                continue
            seed = re.split(r"(?:TikTok|Temu|亚马逊|美区|英区|日本|德国|这款|一款|热销|爆卖)", match.group())[-1]
            if len(seed) < 2:
                continue
            norm = normalize_signal_keywords(seed, site=cfg["code"], title_zh_hint=seed, platform_id="amz123_flash")
            out.append({
                "id": make_signal_id(cfg["code"], "amz123_flash", title),
                "site": cfg["code"],
                "track": "free_skill",
                "platform_id": "amz123_flash",
                "platform_label": "AMZ123 跨境爆品快讯",
                "title_zh": norm["title_zh"],
                "keyword_market": norm["keyword_market"],
                "keyword_en": norm["keyword_en"],
                "keyword_zh": norm["keyword_zh"] or seed,
                "summary": title[:140],
                "metrics": {"price_hint": cfg["default_price_band"], "unit_price_exact": None, "monthly_sales": None},
                "source_url": urllib.parse.urljoin("https://www.amz123.com", href),
                "published_at": _today_str(),
                "recommended_pack_id": norm["recommended_pack_id"],
            })
            if len(out) >= 10:
                break
        return out, {
            "platform_id": "amz123_flash",
            "platform_label": "AMZ123 跨境爆品快讯",
            "status": "ok" if soup.select_one('a[href*="/kx/"]') else "degraded",
            "count": len(out),
            "message": f"筛得 {len(out)} 条商品快讯" if seen else "未识别到快讯列表",
        }
    except Exception as exc:  # noqa: BLE001
        return [], {
            "platform_id": "amz123_flash",
            "platform_label": "AMZ123 跨境爆品快讯",
            "status": "degraded",
            "count": 0,
            "message": f"快讯读取失败：{str(exc)[:80]}",
        }


def _parse_rss_entries(xml_text: str, limit: int = 8) -> List[Dict[str, str]]:
    root = ET.fromstring(xml_text)
    entries = root.findall(".//item")
    is_atom = False
    if not entries:
        entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
        is_atom = True
    out: List[Dict[str, str]] = []
    for node in entries[:limit]:
        if is_atom:
            title = node.findtext("{http://www.w3.org/2005/Atom}title") or ""
            link_el = node.find("{http://www.w3.org/2005/Atom}link")
            link = link_el.attrib.get("href", "") if link_el is not None else ""
            pub = node.findtext("{http://www.w3.org/2005/Atom}updated") or ""
            desc = node.findtext("{http://www.w3.org/2005/Atom}summary") or ""
        else:
            title = node.findtext("title") or ""
            link = node.findtext("link") or ""
            pub = node.findtext("pubDate") or ""
            desc = node.findtext("description") or ""
        clean_t = _html.unescape(title.strip())
        clean_d = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", desc or ""))).strip()[:180]
        if clean_t:
            out.append({"title": clean_t, "url": link.strip(), "published": pub.strip()[:25], "summary": clean_d})
    return out


async def fetch_public_platform_rss(
    site: str,
    plat: Dict[str, Any],
    client: httpx.AsyncClient,
    focus_query: str = "",
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    cfg = get_site_catalog(site)
    g = cfg.get("gnews") or {"hl": "en-US", "gl": "US", "ceid": "US:en"}
    q = f"{focus_query.strip()} {plat['query_tpl']}".strip() if focus_query.strip() else plat["query_tpl"]
    enc_q = urllib.parse.quote_plus(q)
    rss_urls = [
        ("Google News RSS", f"https://news.google.com/rss/search?q={enc_q}&hl={g['hl']}&gl={g['gl']}&ceid={g['ceid']}"),
        ("Bing News RSS", f"https://www.bing.com/news/search?q={enc_q}&format=rss"),
    ]
    last_err = "无可用响应"
    for src_name, url in rss_urls:
        try:
            resp = await client.get(url, headers={"User-Agent": BROWSER_UA})
            body = resp.text or ""
            if _is_bot_gated(resp.status_code, body):
                last_err = f"{src_name} 限流（HTTP {resp.status_code}）"
                continue
            low = body[:1000].lower()
            if resp.status_code != 200 or ("<rss" not in low and "<feed" not in low):
                last_err = f"{src_name} HTTP {resp.status_code}"
                continue
            rows = _parse_rss_entries(body, limit=40)
            items: List[Dict[str, Any]] = []
            for row in rows:
                if plat["id"] == "wayfair_uk" and not re.search(r"\bwayfair\b", row["title"], re.I):
                    continue
                if focus_query.strip() and not any(
                    token in row["title"].casefold() for token in focus_query.casefold().split()
                ):
                    continue
                if not is_clean_product_signal(f"{row['title']} {row['summary']}", site=cfg["code"]):
                    continue
                if not has_product_noun(row["title"], cfg["code"]):
                    continue
                seed = _extract_en_phrase_from_headline(row["title"])
                if plat["id"] == "wayfair_uk":
                    # 报道里经常同时出现原价、折后价和降幅，不能据此推算单件售价。
                    match = re.search(
                        r"\b(?:(?:outdoor|garden|corner|dining|storage|velvet|leather|coffee|bedside) )?"
                        r"(?:sofa bed|sofa|armchair|chair|sideboard|ottoman|wardrobe|bookcase|mattress|"
                        r"recliner|cabinet|stool|planter|rug|lamp|shelf|rack|table|desk|blanket|pillow)s?\b",
                        row["title"], re.I)
                    if not match:
                        continue
                    seed = match.group().lower()
                    if any(i["keyword_market"].lower() == seed for i in items):
                        continue
                norm = normalize_signal_keywords(seed, site=cfg["code"], platform_id=plat["id"])
                items.append({
                    "id": make_signal_id(cfg["code"], plat["id"], row["title"]),
                    "site": cfg["code"],
                    "track": "free_skill",
                    "platform_id": plat["id"],
                    "platform_label": f"{plat['name']} · {src_name}",
                    "title_zh": norm["title_zh"],
                    "keyword_market": norm["keyword_market"],
                    "keyword_en": norm["keyword_en"],
                    "keyword_zh": norm["keyword_zh"],
                    "summary": row["title"][:140],
                    "metrics": {"price_hint": cfg["default_price_band"], "unit_price_exact": None, "monthly_sales": None},
                    "source_url": row["url"],
                    "published_at": row["published"] or _today_str(),
                    "recommended_pack_id": norm["recommended_pack_id"],
                })
                if len(items) >= 5:
                    break
            if not items and src_name == "Google News RSS":
                last_err = "Google News RSS 未找到匹配的商品报道"
                continue
            return items, {
                "platform_id": plat["id"],
                "platform_label": plat["name"],
                "status": "ok",
                "count": len(items),
                "message": f"{src_name} 实采 {len(items)} 条线索",
            }
        except Exception as exc:  # noqa: BLE001
            last_err = f"{src_name}: {str(exc)[:60]}"
    return [], {
        "platform_id": plat["id"],
        "platform_label": plat["name"],
        "status": "degraded",
        "count": 0,
        "message": last_err,
    }


async def fetch_reddit_arctic(site: str, focus_query: str = "") -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    cfg = get_site_catalog(site)
    src = ArcticShift(retries=0)
    after = int((datetime.datetime.now() - datetime.timedelta(days=7)).timestamp())
    try:
        posts = []
        for sub in ("BuyItForLife", "AmazonFinds"):
            rows = await asyncio.wait_for(
                src.search("posts", sub, text=focus_query.strip() or None, after=after, cap=12),
                timeout=12,
            )
            posts.extend(rows)
        posts.sort(key=lambda row: row.get("score") or 0, reverse=True)
        items: List[Dict[str, Any]] = []
        for p in posts:
            title = str(p.get("title") or p.get("text") or "").partition("\n")[0].strip()
            if not title or not is_clean_product_signal(title, site=cfg["code"]):
                continue
            if not has_product_noun(title, "US"):
                continue
            seed = _extract_en_phrase_from_headline(title)
            norm = normalize_signal_keywords(seed, site="US", platform_id="reddit")
            score = p.get("score")
            score_hint = f" ↑{score}" if score is not None else ""
            sub = str(p.get("subreddit") or p.get("sub") or "BuyItForLife")
            items.append({
                "id": make_signal_id(cfg["code"], "reddit", title),
                "site": cfg["code"],
                "track": "free_skill",
                "platform_id": "reddit",
                "platform_label": "Reddit 真实买家痛点与好物",
                "title_zh": norm["title_zh"],
                "keyword_market": norm["keyword_market"] if cfg["code"] not in ("JP", "DE") else "",
                "keyword_en": norm["keyword_en"],
                "keyword_zh": norm["keyword_zh"],
                "summary": f"[r/{sub}{score_hint}] {title[:130]}",
                "metrics": {"reddit_score": score, "price_hint": cfg["default_price_band"], "unit_price_exact": None},
                "source_url": f"https://www.reddit.com/r/{sub}/comments/{p['id']}/" if p.get("id") else f"https://www.reddit.com/r/{sub}/",
                "published_at": _today_str(),
                "recommended_pack_id": "voc-reddit-lead",
            })
            if len(items) >= 6:
                break
        return items, {
            "platform_id": "reddit",
            "platform_label": "Reddit 真实买家痛点与好物",
            "status": "ok",
            "count": len(items),
            "message": f"Arctic Shift 公开存档实采 {len(items)} 条讨论",
        }
    except Exception as exc:  # noqa: BLE001
        return [], {
            "platform_id": "reddit",
            "platform_label": "Reddit 真实买家痛点与好物",
            "status": "degraded",
            "count": 0,
            "message": f"Reddit 公开存档暂不可达：{str(exc)[:80] or type(exc).__name__}",
        }
    finally:
        await src.aclose()


def skill_disabled_ids() -> set:
    """插拔台停用的插件 id 集合（运行时状态文件，缺省全部启用）。"""
    data = read_json(SKILL_STATE_PATH, default={}) or {}
    rows = data.get("disabled") if isinstance(data, dict) else []
    return {str(x) for x in rows} if isinstance(rows, list) else set()


def load_radar_skills(include_disabled: bool = False) -> List[Dict[str, Any]]:
    """加载随包 config/radar_skills/*.yaml 与用户自定义 config/local/radar_skills/*.yaml。

    默认只返回启用的插件；插拔状态由 data_storage/radar_skills_state.json 统一管理。
    include_disabled=True 供「采集插件插拔台」列出全部插件（含已停用）。
    """
    dirs = [
        ("builtin", settings.BASE_DIR / "config" / "radar_skills"),
        ("user", USER_SKILLS_DIR),
    ]
    disabled = skill_disabled_ids()
    by_id: Dict[str, Dict[str, Any]] = {}
    for source, d in dirs:
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.y*ml")):
            try:
                doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            except Exception as exc:  # noqa: BLE001
                logger.warning("解析雷达采集插件 %s 失败: %s", f.name, exc)
                continue
            if not isinstance(doc, dict) or not doc.get("id") or not doc.get("url"):
                continue
            sid = str(doc["id"]).strip()
            item = {
                "id": sid,
                "name": str(doc.get("name") or sid),
                "description": str(doc.get("description") or ""),
                "mode": str(doc.get("mode") or "rss").lower(),
                "url": str(doc["url"]).strip(),
                "sites": [str(x).upper() for x in (doc.get("sites") or ["US", "UK", "DE", "JP", "CA", "AU"])],
                "items_path": str(doc.get("items_path") or "items"),
                "title_field": str(doc.get("title_field") or "title"),
                "url_field": str(doc.get("url_field") or "url"),
                "source": source,
                "enabled": sid not in disabled,
                "file": f.name,
            }
            if include_disabled:
                by_id[sid] = item
            elif item["enabled"]:
                by_id[sid] = item
    return list(by_id.values())


async def _safe_get_text(url: str, client: Optional[httpx.AsyncClient] = None, timeout: float = 8.0) -> Tuple[int, str]:
    """仅允许 https 公网地址，每一跳重定向均过 _assert_public_host 防 SSRF。"""
    u = (url or "").strip()
    if not u.lower().startswith("https://"):
        raise ValueError("自定义采集 Skill 只允许使用公网 https:// 地址")

    owns = client is None
    http = client or httpx.AsyncClient(timeout=timeout, follow_redirects=False)
    try:
        target = u
        for _ in range(4):
            await _assert_public_host(target)
            resp = await http.get(target, headers={"User-Agent": BROWSER_UA}, follow_redirects=False)
            if resp.is_redirect and resp.headers.get("location"):
                target = str(resp.url.join(resp.headers["location"]))
                if not target.lower().startswith("https://"):
                    raise ValueError("重定向目标不是安全的 https:// 公网地址")
                continue
            raw = resp.content[:_MAX_SKILL_BYTES]
            return resp.status_code, raw.decode(resp.encoding or "utf-8", errors="replace")
        raise ValueError("重定向次数过多")
    finally:
        if owns:
            await http.aclose()


async def execute_yaml_skill(
    skill: Dict[str, Any],
    site: str,
    client: Optional[httpx.AsyncClient] = None,
) -> List[Dict[str, Any]]:
    """执行声明式雷达采集 YAML（支持 rss 与 json_items，严禁脚本执行与内网请求）。"""
    code = normalize_site(site)
    cfg = get_site_catalog(code)
    url = str(skill.get("url") or "").replace("{site}", code).replace("{country}", cfg["country_en"])
    status_code, text = await _safe_get_text(url, client=client)
    if _is_bot_gated(status_code, text) or status_code != 200:
        raise ValueError(f"源站受限或需验证（HTTP {status_code}）")

    mode = str(skill.get("mode") or "rss").lower()
    raw_rows: List[Tuple[str, str]] = []
    if mode == "rss":
        for row in _parse_rss_entries(text, limit=8):
            raw_rows.append((row["title"], row["url"]))
    elif mode == "json_items":
        payload = json.loads(text)
        node: Any = payload
        for part in str(skill.get("items_path") or "").split("."):
            if part and isinstance(node, dict):
                node = node.get(part)
        if isinstance(node, list):
            tf = str(skill.get("title_field") or "title")
            uf = str(skill.get("url_field") or "url")
            for entry in node[:8]:
                if isinstance(entry, dict) and entry.get(tf):
                    raw_rows.append((str(entry[tf]), str(entry.get(uf) or "")))
    else:
        raise ValueError(f"不支持的采集插件模式: {mode}")

    pid = f"skill:{skill['id']}"
    out: List[Dict[str, Any]] = []
    for title, link in raw_rows:
        if not is_clean_product_signal(title, site=code) or (mode == "rss" and not has_product_noun(title, code)):
            continue
        seed = _extract_en_phrase_from_headline(title)
        norm = normalize_signal_keywords(seed, site=code, platform_id=pid)
        out.append({
            "id": make_signal_id(code, pid, title),
            "site": code,
            "track": "free_skill",
            "platform_id": pid,
            "platform_label": str(skill.get("name") or skill["id"]),
            "title_zh": norm["title_zh"],
            "keyword_market": norm["keyword_market"],
            "keyword_en": norm["keyword_en"],
            "keyword_zh": norm["keyword_zh"],
            "summary": title[:140],
            "metrics": {"price_hint": cfg["default_price_band"], "unit_price_exact": None},
            "source_url": link,
            "published_at": _today_str(),
            "recommended_pack_id": norm["recommended_pack_id"],
        })
        if len(out) >= 5:
            break
    return out


async def collect_first_track(
    site: str,
    platform_ids: List[str],
    focus_query: str = "",
    timeout: float = 9.0,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """并发执行勾选的第一轨免费公开渠道，返回 (aba_keywords, product_signals, channel_statuses)。"""
    code = normalize_site(site)
    cfg = get_site_catalog(code)
    plat_map = {p["id"]: p for p in cfg["platforms"]}
    skill_map = {f"skill:{s['id']}": s for s in load_radar_skills() if code in s.get("sites", [code])}

    # 未传 platforms 时由服务层填默认值。显式空列表代表只运行 MCP。
    selected = list(dict.fromkeys(platform_ids))
    if not selected:
        return [], [], []
    sem = asyncio.Semaphore(5)

    aba_keywords: List[Dict[str, Any]] = []
    product_signals: List[Dict[str, Any]] = []
    statuses: List[Dict[str, Any]] = []

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        async def _run_one(pid: str) -> Tuple[str, List[Dict[str, Any]], Dict[str, Any]]:
            async with sem:
                if pid == "amazon_aba":
                    items, st = await fetch_amz123_aba(code, client, focus_query=focus_query)
                    return ("aba" if cfg.get("amz123_aba_url") else "signal"), items, st
                if pid == "amz123_flash":
                    items, st = await fetch_amz123_flash(code, client)
                    return "signal", items, st
                if pid == "reddit":
                    items, st = await fetch_reddit_arctic(code, focus_query=focus_query)
                    return "signal", items, st
                if pid in skill_map:
                    sk = skill_map[pid]
                    try:
                        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as safe_client:
                            items = await execute_yaml_skill(sk, code, client=safe_client)
                        return "signal", items, {
                            "platform_id": pid,
                            "platform_label": sk["name"],
                            "status": "ok",
                            "count": len(items),
                            "message": f"采集插件返回 {len(items)} 条线索",
                        }
                    except Exception as exc:  # noqa: BLE001
                        return "signal", [], {
                            "platform_id": pid,
                            "platform_label": sk["name"],
                            "status": "degraded",
                            "count": 0,
                            "message": f"采集插件受限：{str(exc)[:80]}",
                        }
                plat = plat_map.get(pid)
                if not plat:
                    return "signal", [], {
                        "platform_id": pid,
                        "platform_label": pid,
                        "status": "skipped",
                        "count": 0,
                        "message": "当前站点未定义该平台",
                    }
                items, st = await fetch_public_platform_rss(code, plat, client, focus_query=focus_query)
                return "signal", items, st

        results = await asyncio.gather(*(_run_one(pid) for pid in selected))

    for bucket, items, st in results:
        statuses.append(st)
        if bucket == "aba":
            aba_keywords.extend(items)
        else:
            product_signals.extend(items)

    return aba_keywords, product_signals, statuses
