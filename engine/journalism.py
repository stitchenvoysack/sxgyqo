# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Deterministic citizen journalism, beat classification, and grounding/distortion audits (Semantics 29+)."""
from __future__ import annotations

import json
import re
from typing import Any

from .semantics import LIVING_CIVILIZATION_SEMANTICS_VERSION


TRUE_OFFWORLD_BRANDS_RE = re.compile(
    r"\b(linkedin|twitter|facebook|tiktok|instagram|reddit|whatsapp|youtube)\b"
)
_ARTICLE_NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")
_BEAT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("courts", ("court", "trial", "verdict", "lawsuit", "judge", "counsel", "precedent", "claim", "settlement")),
    ("health", ("hospital", "health", "clinic", "doctor", "sick", "medical", "insurance", "mortality")),
    ("education", ("university", "school", "scholarship", "tuition", "graduate", "student", "degree", "major")),
    ("politics", ("bill", "legislat", "senate", "house", "vote", "election", "promise", "tax", "policy", "mayor")),
    ("urban", ("charter", "corridor", "parcel", "building", "construction", "housing", "city", "ring")),
    ("markets", ("stock", "share", "ipo", "exchange", "dividend", "trade", "fx", "bond")),
)


def classify_article_beat(headline: str, body: str, explicit_beat: str | None = None) -> str:
    if explicit_beat and explicit_beat != "general":
        return str(explicit_beat)
    text = f"{headline} {body}".lower()
    for beat, keywords in _BEAT_KEYWORDS:
        if any(word in text for word in keywords):
            return beat
    return "economy"


def audit_article_grounding(
    store,
    tick: int,
    article_id: int,
    headline: str,
    body: str,
    source_event_ids: list[int],
    *,
    outlet_id: int = 1,
    beat: str | None = None,
    author_agent_id: int | None = None,
    phase: str = "EXECUTION",
) -> dict[str, Any]:
    """Compute and persist a deterministic grounding & distortion audit for a news article."""
    clean_ids = sorted({int(eid) for eid in (source_event_ids or []) if int(eid) > 0})
    verified_rows = []
    if clean_ids:
        placeholders = ",".join("?" for _ in clean_ids)
        verified_rows = list(
            store.query(
                f"SELECT id, kind, payload_json FROM events WHERE id IN ({placeholders})",
                tuple(clean_ids),
            )
        )
    verified_count = len(verified_rows)
    evidence_numbers: set[str] = set()
    for row in verified_rows:
        evidence_numbers.update(_ARTICLE_NUMBER_RE.findall(str(row["payload_json"] or "")))
    article_numbers = _ARTICLE_NUMBER_RE.findall(f"{headline} {body}")
    ungrounded_numbers = [
        num for num in article_numbers
        if num not in evidence_numbers and num.rstrip("%") not in evidence_numbers
    ]
    missing_citations = max(0, len(clean_ids) - verified_count)
    penalty = 0.0
    if verified_count == 0:
        penalty += 0.6
    elif missing_citations > 0:
        penalty += min(0.4, 0.2 * missing_citations)
    if article_numbers:
        penalty += min(0.4, 0.4 * (len(ungrounded_numbers) / max(1, len(article_numbers))))
    distortion_score = round(min(1.0, max(0.0, penalty)), 4)
    resolved_beat = classify_article_beat(headline, body, beat)
    summary_payload = {
        "author_agent_id": int(author_agent_id) if author_agent_id is not None else None,
        "verified_event_count": verified_count,
        "missing_citations": missing_citations,
        "ungrounded_numbers": ungrounded_numbers[:20],
    }
    audit_id = store.insert(
        "news_distortion_audits",
        article_id=int(article_id),
        tick=int(tick),
        outlet_id=int(outlet_id),
        beat=resolved_beat,
        cited_event_count=len(clean_ids),
        verified_entity_count=verified_count,
        ungrounded_numeric_count=len(ungrounded_numbers),
        distortion_score=distortion_score,
        summary_json=json.dumps(summary_payload, sort_keys=True),
    )
    store.log_event(
        int(tick),
        "news_article_audited",
        {
            "audit_id": audit_id,
            "article_id": int(article_id),
            "beat": resolved_beat,
            "verified_event_count": verified_count,
            "distortion_score": distortion_score,
        },
        phase=phase,
        subject_type="news_article",
        subject_id=int(article_id),
        importance=1.1,
    )
    return {
        "audit_id": audit_id,
        "beat": resolved_beat,
        "verified_event_count": verified_count,
        "ungrounded_claim_count": len(ungrounded_numbers) + missing_citations,
        "distortion_score": distortion_score,
    }


def publish_citizen_article(economy: Any, tick: int, actor_id: int, action: dict[str, Any]) -> dict[str, Any]:
    """Allow a living citizen/reporter (Semantics 29+) to publish a citation-backed news article."""
    if int(economy.engine_semantics_version) < LIVING_CIVILIZATION_SEMANTICS_VERSION:
        return {"ok": False, "reason": "publish_article requires Semantics 29"}
    store = economy.store
    actor = store.query_one("SELECT id, name, alive, occupation FROM agents WHERE id=?", (int(actor_id),))
    if not actor or not actor["alive"]:
        return {"ok": False, "reason": "living author required"}
    headline = " ".join(str(action.get("headline", "")).split())[:200]
    body = str(action.get("body", "")).strip()[:2000]
    if len(headline) < 4 or len(body) < 12:
        return {"ok": False, "reason": "headline and body are required"}
    if TRUE_OFFWORLD_BRANDS_RE.search(f"{headline} {body}".lower()):
        return {"ok": False, "reason": "article references off-world platform"}
    raw_ids = [int(x) for x in (action.get("source_event_ids") or []) if int(x) > 0]
    if not raw_ids:
        return {"ok": False, "reason": "at least one source_event_id is required"}
    placeholders = ",".join("?" for _ in raw_ids)
    found_ids = {
        int(r["id"])
        for r in store.query(f"SELECT id FROM events WHERE id IN ({placeholders})", tuple(raw_ids))
    }
    if found_ids != set(raw_ids):
        return {"ok": False, "reason": "article cites missing source_event_ids"}
    configured_outlets = list(
        economy.config.get("outlets") or [
            {"id": 1, "name": "The Ledger", "slant": "pro-market-sensational"},
            {"id": 2, "name": "Commons Dispatch", "slant": "cautious-pro-labor"},
        ]
    )
    outlet_id = action.get("outlet_id")
    outlet = None
    if outlet_id is not None:
        outlet = next((o for o in configured_outlets if int(o["id"]) == int(outlet_id)), None)
    if outlet is None and configured_outlets:
        outlet = configured_outlets[0]
    resolved_outlet_id = int(outlet["id"]) if outlet is not None else 1
    outlet_name = str(outlet["name"]) if outlet is not None else f"{actor['name']} Dispatch"
    slant = str(outlet.get("slant", "independent")) if outlet is not None else "independent"
    beat = classify_article_beat(headline, body, action.get("beat"))
    tone = max(-1.0, min(1.0, float(action.get("tone", 0.0))))
    article_id = store.insert(
        "news_articles",
        tick=int(tick),
        outlet_id=resolved_outlet_id,
        outlet_name=outlet_name,
        headline=headline,
        body=body,
        slant_tags=json.dumps([slant, beat]),
        source_event_ids=json.dumps(sorted(found_ids)),
        tone=tone,
        truthful=1,
        numeric_claims_redacted=0,
        numeric_claims_redaction_reason=None,
    )
    economy.information.register_news_article(
        int(tick),
        article_id,
        resolved_outlet_id,
        headline,
        body,
        sorted(found_ids),
        tone,
        author_agent_id=int(actor_id),
        slant=0.0,
    )
    store.log_event(
        int(tick),
        "news_published",
        {
            "article_id": article_id,
            "outlet_id": resolved_outlet_id,
            "outlet": outlet_name,
            "headline": headline,
            "beat": beat,
            "author_agent_id": int(actor_id),
            "tone": tone,
        },
        phase="EXECUTION",
        subject_type="news_article",
        subject_id=article_id,
        importance=1.8,
    )
    audit = audit_article_grounding(
        store,
        int(tick),
        article_id,
        headline,
        body,
        sorted(found_ids),
        outlet_id=resolved_outlet_id,
        beat=beat,
        author_agent_id=int(actor_id),
        phase="EXECUTION",
    )
    return {
        "ok": True,
        "article_id": article_id,
        "outlet_name": outlet_name,
        "beat": audit["beat"],
        "distortion_score": audit["distortion_score"],
        "audit_id": audit["audit_id"],
    }
