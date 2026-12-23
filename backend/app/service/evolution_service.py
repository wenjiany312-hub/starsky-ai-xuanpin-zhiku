# -*- coding: utf-8 -*-
"""选品方法论 & 推新打法自进化中心：投喂原文 → 自动蒸馏为方法论包草稿/知识卡/推新打法参考。

存储全部在 data_storage/evolution/（运行时数据，升级不覆盖、不进发布包）：
- feeds.json        投喂历史与蒸馏状态
- ad_playbooks.json 推新/广告打法要点（供 launch_strategy 骨架引用）
生成的知识卡写入 data_storage/knowledge_user/cards/（由 knowledge_service 统一索引）。
"""
from __future__ import annotations

import datetime
import json
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.jsonio import read_json, write_json
from app.core.llm_gateway import LLMError, LLMUnavailable, llm_gateway
from app.core.logger import logger
from app.service import method_pack_service as mps
from app.service.knowledge_service import knowledge_service

EVOLUTION_DIR = settings.STORAGE_DIR / "evolution"
FEEDS_PATH = EVOLUTION_DIR / "feeds.json"
PLAYBOOKS_PATH = EVOLUTION_DIR / "ad_playbooks.json"

KINDS: Dict[str, str] = {
    "selection_method": "选品方法论",
    "gift_playbook": "节日/礼品打法",
    "ads_launch": "推新广告 / CPC 打法",
    "note": "其他选品笔记",
}
MAX_TEXT = 40000
MIN_TEXT = 20


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _snippet(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s[:n]


def _extract_json(text: str) -> Dict[str, Any]:
    s = (text or "").strip()
    if "```" in s:
        s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s, flags=re.S).strip()
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b <= a:
        return {}
    try:
        data = json.loads(s[a:b + 1])
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _split_points(text: str, limit: int = 8) -> List[str]:
    """无模型兜底：从原文提取要点（列表项优先，其次段落/句子）。"""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in (text or "").splitlines() if ln.strip()]
    bullets = [re.sub(r"^([-*•·]|\d+[.)、]|[一二三四五六七八九十]+[、.])\s*", "", ln).strip() for ln in lines
               if re.match(r"^([-*•·]|\d+[.)、]|[一二三四五六七八九十]+[、.])", ln)]
    bullets = [x for x in bullets if len(x) >= 4]
    if bullets:
        return bullets[:limit]
    body = [ln for ln in lines if not ln.startswith("#")]
    joined = re.sub(r"\s+", " ", " ".join(body)).strip()
    sents = [x.strip() for x in re.split(r"(?<=[。！？!?；;])", joined) if len(x.strip()) >= 6]
    return (sents or body or [joined])[:limit]


def _fallback_card(feed: Dict[str, Any]) -> Dict[str, Any]:
    points = _split_points(feed.get("text") or "", limit=8)
    title = str(feed.get("title") or "").strip() or _snippet(points[0] if points else "用户投喂笔记", 28)
    conclusion = "；".join(points[:3])[:500] if points else _snippet(feed.get("text") or "", 300)
    mechanism = "；".join(points[3:6])[:500] if len(points) > 3 else "来自用户投喂原文的要点摘录，未做外部数据核验。"
    operation = "；".join(points[6:9])[:500] if len(points) > 6 else "按原文方法在自己的品类里先小范围试跑 1–2 周，再决定是否固化为团队标准。"
    return {
        "title": title[:80], "conclusion": conclusion, "mechanism": mechanism,
        "operation": operation, "tags": ["投喂蒸馏"],
        "ad_notes": [x[:160] for x in points[:6]],
        "distilled_by": "rule_fallback",
    }


CARD_PROMPT = """你是亚马逊选品知识库与推新打法的编辑。用户会投喂一段方法论/礼品打法/推新广告打法原文。
请把它蒸馏成一张可检索的知识卡，只输出一个 JSON 对象，不要解释，不要编造原文没有的数字或结论：
{"card_title":"不超过 30 字","conclusion":"原文的核心结论 2-4 条，用中文分号分隔","mechanism":"为什么有效/适用条件，1-3 句","operation":"具体怎么落地，2-4 条可执行动作","tags":["最多 5 个短标签"],"ad_notes":["仅当类型为推新广告打法时填 3-8 条 CPC/预算/节奏/止损要点；否则空数组"]}
原则：原文给数字必须保留数字；原文没提的不补；字面无法确定就写得保守。"""


class EvolutionService:
    def __init__(self):
        self._kinds = KINDS

    # ---------------- 存储 ----------------

    def _feeds(self) -> List[Dict[str, Any]]:
        data = read_json(FEEDS_PATH, default={}) or {}
        rows = data.get("feeds") if isinstance(data, dict) else None
        return [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else []

    def _save_feeds(self, feeds: List[Dict[str, Any]]) -> None:
        write_json(FEEDS_PATH, {"feeds": feeds, "updated_at": _now()})

    def _playbooks_doc(self) -> Dict[str, Any]:
        data = read_json(PLAYBOOKS_PATH, default={}) or {}
        if not isinstance(data, dict):
            return {"playbooks": []}
        if not isinstance(data.get("playbooks"), list):
            data["playbooks"] = []
        return data

    def _save_playbooks(self, doc: Dict[str, Any]) -> None:
        doc["updated_at"] = _now()
        write_json(PLAYBOOKS_PATH, doc)

    def list_feeds(self) -> List[Dict[str, Any]]:
        rows = self._feeds()
        rows.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        return rows

    def get_feed(self, feed_id: str) -> Optional[Dict[str, Any]]:
        return next((x for x in self._feeds() if x.get("id") == feed_id), None)

    def stats(self) -> Dict[str, Any]:
        rows = self._feeds()
        return {
            "total": len(rows),
            "done": sum(1 for x in rows if x.get("status") == "done"),
            "partial": sum(1 for x in rows if x.get("status") == "partial"),
            "pending": sum(1 for x in rows if x.get("status") == "pending"),
            "cards": len(knowledge_service.list_user_card_ids()),
            "playbooks": len(self._playbooks_doc().get("playbooks") or []),
        }

    # ---------------- 投喂 ----------------

    def add_feed(self, kind: str, title: str, source: str = "", text: str = "") -> Dict[str, Any]:
        k = str(kind or "").strip()
        if k not in KINDS:
            raise ValueError(f"不支持的投喂类型：{kind}（可选：{'、'.join(KINDS)}）")
        src = str(text or "").strip()
        if len(src) < MIN_TEXT:
            raise ValueError(f"原文太短，至少 {MIN_TEXT} 字才能蒸馏")
        if len(src) > MAX_TEXT:
            src = src[:MAX_TEXT]
        feed_id = f"EVO-{datetime.datetime.now():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"
        feed = {
            "id": feed_id, "kind": k, "kind_label": KINDS[k],
            "title": _snippet(title or "", 80) or _snippet(src, 30),
            "source": _snippet(source or "", 80),
            "text": src, "char_count": len(src),
            "status": "pending", "created_at": _now(), "processed_at": None,
            "artifacts": {}, "warnings": [], "notes": "",
        }
        rows = self._feeds()
        rows.append(feed)
        self._save_feeds(rows)
        return feed

    def delete_feed(self, feed_id: str) -> bool:
        rows = self._feeds()
        hit = next((x for x in rows if x.get("id") == feed_id), None)
        if not hit:
            return False
        # 清理该投喂生成的知识卡与推新打法；已安装的方法论包保留在方法论库，由用户自行管理
        for cid in (hit.get("artifacts") or {}).get("cards") or []:
            try:
                knowledge_service.delete_user_card(cid)
            except Exception as exc:  # noqa: BLE001
                logger.warning("删除自进化知识卡失败 %s: %s", cid, exc)
        if (hit.get("artifacts") or {}).get("playbook_id"):
            doc = self._playbooks_doc()
            doc["playbooks"] = [p for p in doc["playbooks"] if p.get("feed_id") != feed_id]
            self._save_playbooks(doc)
        self._save_feeds([x for x in rows if x.get("id") != feed_id])
        return True

    # ---------------- 蒸馏 ----------------

    def _next_card_id(self, feed_id: str) -> str:
        tail = re.sub(r"[^A-Za-z0-9]", "", feed_id.split("-")[-1])[:6].upper() or "CARD"
        base = f"KC-EVO-{tail}"
        cid = base
        n = 2
        existing = set(knowledge_service.list_user_card_ids())
        while cid in existing:
            cid = f"{base}-{n}"
            n += 1
        return cid

    async def _distill_content(self, feed: Dict[str, Any]) -> Tuple[Dict[str, Any], str, List[str]]:
        """返回 (card_fields+ad_notes, distilled_by, warnings)。LLM 不可用时用规则提取兜底。"""
        warnings: List[str] = []
        src = feed.get("text") or ""
        prompt = (CARD_PROMPT + f"\n\n投喂类型：{feed.get('kind_label')}\n标题：{feed.get('title')}\n"
                  f"来源：{feed.get('source') or '未填写'}\n\n原文：\n{src[:12000]}")
        try:
            out = await llm_gateway.complete(prompt, role="strong", temperature=0.2,
                                             max_tokens=3000, timeout=180)
            raw = _extract_json(out)
            if raw and (raw.get("card_title") or raw.get("conclusion")):
                card = {
                    "title": _snippet(raw.get("card_title") or feed.get("title") or "投喂蒸馏卡", 60),
                    "conclusion": str(raw.get("conclusion") or "")[:1200],
                    "mechanism": str(raw.get("mechanism") or "")[:1200],
                    "operation": str(raw.get("operation") or "")[:1200],
                    "tags": [str(t)[:20] for t in (raw.get("tags") or []) if str(t).strip()][:5],
                    "ad_notes": [str(x)[:200] for x in (raw.get("ad_notes") or []) if str(x).strip()][:8],
                    "distilled_by": "llm",
                }
                return card, "llm", warnings
            warnings.append("模型输出无法解析为知识卡 JSON，已改用原文要点提取")
        except LLMUnavailable as exc:
            warnings.append(f"模型不可用（{str(exc)[:80]}），已改用原文要点提取")
        except LLMError as exc:
            warnings.append(f"模型调用失败（{str(exc)[:80]}），已改用原文要点提取")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"模型蒸馏异常（{str(exc)[:80]}），已改用原文要点提取")
        return _fallback_card(feed), "rule_fallback", warnings

    async def distill_feed(self, feed_id: str, install_pack: bool = True,
                           overwrite_pack: bool = False) -> Dict[str, Any]:
        rows = self._feeds()
        feed = next((x for x in rows if x.get("id") == feed_id), None)
        if not feed:
            raise ValueError(f"未找到投喂记录：{feed_id}")
        artifacts: Dict[str, Any] = {}
        warnings: List[str] = []

        # 重新蒸馏时先清掉旧产物，避免重复卡片/重复打法
        old = feed.get("artifacts") or {}
        for cid in old.get("cards") or []:
            try:
                knowledge_service.delete_user_card(cid)
            except Exception:
                pass
        if old.get("playbook_id"):
            doc = self._playbooks_doc()
            doc["playbooks"] = [p for p in doc["playbooks"] if p.get("feed_id") != feed_id]
            self._save_playbooks(doc)

        content, distilled_by, w = await self._distill_content(feed)
        warnings.extend(w)

        # 1) 知识卡（所有类型都蒸馏一张，进入知识库可检索）
        cid = self._next_card_id(feed_id)
        card = knowledge_service.save_user_card({
            "card_id": cid, "title": content.get("title") or feed.get("title"),
            "conclusion": content.get("conclusion") or "",
            "mechanism": content.get("mechanism") or "",
            "operation": content.get("operation") or "",
            "source_name": feed.get("source") or "用户投喂",
            "source_feed_id": feed_id, "kind": feed.get("kind"),
            "authority": "C", "confidence": 0.55,
            "knowledge_type": "evolution",
            "tags": {
                "selection_mode": ["自进化", "投喂蒸馏"] + list(content.get("tags") or [])[:3],
                "entry_path": ["方法论与打法投喂"],
                "selection_phase": [feed.get("kind_label") or "通用"],
            },
            "sources": [{"name": feed.get("source") or "用户投喂", "feed_id": feed_id}],
        })
        artifacts["cards"] = [card["card_id"]]
        artifacts["card_titles"] = [card["title"]]
        artifacts["distilled_by"] = distilled_by

        # 2) 选品方法论：尝试编译成方法论包（LLM 源已在 _distill_content 调用过一次；
        #    这里沿用 method_pack_service 的专用编译器，失败只记录告警不拖垮知识卡）
        if feed.get("kind") == "selection_method":
            try:
                gen = await mps.generate_from_text(feed.get("text") or "", name=feed.get("title") or "",
                                                   author=feed.get("source") or "")
                draft = gen.get("draft") or {}
                artifacts["method_draft"] = {"id": draft.get("id"), "name": draft.get("name"),
                                             "yaml": gen.get("yaml") or ""}
                warnings.extend(gen.get("warnings") or [])
                if install_pack:
                    try:
                        pack = mps.install_draft(
                            draft, source_text=feed.get("text") or "", overwrite=overwrite_pack)
                        artifacts["method_pack_id"] = pack.get("id")
                        artifacts["method_pack_name"] = pack.get("name")
                        artifacts["method_pack_installed"] = True
                    except Exception as exc:  # noqa: BLE001 同名/写入失败不丢草稿
                        artifacts["method_pack_installed"] = False
                        warnings.append(f"方法论包未自动安装：{str(exc)[:120]}")
            except Exception as exc:  # noqa: BLE001 模型不可用/原文不足
                warnings.append(f"方法论包自动编译未完成：{str(exc)[:120]}；知识卡与原文已保留，可稍后重试")

        # 3) 推新广告打法：沉淀为参考要点，供选品报告的推新策略骨架引用
        if feed.get("kind") == "ads_launch":
            notes = content.get("ad_notes") or []
            if not notes:
                notes = [x[:200] for x in _split_points(feed.get("text") or "", limit=8)]
            pb_id = "ADS-" + re.sub(r"[^A-Za-z0-9]", "", feed_id.split("-")[-1])[:6].upper()
            doc = self._playbooks_doc()
            doc["playbooks"] = [p for p in doc["playbooks"] if p.get("feed_id") != feed_id]
            doc["playbooks"].append({
                "id": pb_id, "feed_id": feed_id, "title": feed.get("title") or "推新打法",
                "source": feed.get("source") or "用户投喂", "notes": notes[:8],
                "summary": _snippet(feed.get("text") or "", 300),
                "distilled_by": distilled_by, "created_at": _now(),
            })
            self._save_playbooks(doc)
            artifacts["playbook_id"] = pb_id

        feed["artifacts"] = artifacts
        feed["warnings"] = warnings
        feed["processed_at"] = _now()
        feed["status"] = "partial" if warnings else "done"
        feed["distilled_by"] = distilled_by
        self._save_feeds(rows)
        return feed

    def list_playbooks(self) -> List[Dict[str, Any]]:
        rows = self._playbooks_doc().get("playbooks") or []
        return sorted([x for x in rows if isinstance(x, dict)], key=lambda x: str(x.get("created_at") or ""), reverse=True)

    def artifacts(self) -> Dict[str, Any]:
        user_card_ids = knowledge_service.list_user_card_ids()
        cards = []
        for cid in user_card_ids:
            c = knowledge_service.get_card_detail(cid)
            if c:
                cards.append({"card_id": c.card_id, "title": c.title, "authority": c.authority,
                              "confidence": c.confidence, "kind": "/".join(c.selection_phase)})
        packs = [p for p in mps.method_pack_service.list() if p.get("source") == "user"]
        return {"cards": cards, "packs": [{"id": p.get("id"), "name": p.get("name"),
                                           "description": p.get("description")} for p in packs],
                "playbooks": self.list_playbooks()}


evolution_service = EvolutionService()
