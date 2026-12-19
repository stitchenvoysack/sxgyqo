# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Directed asymmetric integer-bps trust edges (Spec 06 / v041).

Replaces unconserved contagion formulas with strictly non-monetary directed trust:
- Lazy neutral default (``neutral_bps = 5000``) without allocating empty rows.
- Every write (including ``decay_all``) routes through ``classify_rel_type``.
- Self-edges are forbidden.
- Schema ``<= 40`` DBs degrade cleanly to neutral defaults via ``sqlite_master``.
"""
from __future__ import annotations

from typing import Any

from engine.semantics import UnsupportedEngineSemantics, is_external_research_semantics

REL_TYPES = ("ally", "neutral", "rival", "enemy")


def _strict_int(value: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if not (lo <= value <= hi):
        raise ValueError(f"{name} must be in [{lo}, {hi}]")
    return value


def validate_directed_trust_config(
    raw: dict[str, Any] | None,
    *,
    engine_semantics_version: int = 30,
) -> dict[str, Any]:
    cfg = raw or {}
    if not isinstance(cfg, dict):
        raise ValueError("social.directed_trust must be a mapping")
    enabled = bool(cfg.get("enabled", False))
    neutral_bps = _strict_int(cfg.get("neutral_bps", 5000), "social.directed_trust.neutral_bps", 0, 10_000)
    ally_bps = _strict_int(cfg.get("ally_bps", 7500), "social.directed_trust.ally_bps", 0, 10_000)
    wary_bps = _strict_int(cfg.get("wary_bps", 4000), "social.directed_trust.wary_bps", 0, 10_000)
    hostile_bps = _strict_int(cfg.get("hostile_bps", 2500), "social.directed_trust.hostile_bps", 0, 10_000)
    decay_bps_per_tick = _strict_int(cfg.get("decay_bps_per_tick", 50), "social.directed_trust.decay_bps_per_tick", 0, 1000)
    contagion_rate_bps = _strict_int(cfg.get("contagion_rate_bps", 0), "social.directed_trust.contagion_rate_bps", 0, 10_000)
    if not (0 <= hostile_bps < wary_bps < neutral_bps < ally_bps <= 10_000):
        raise ValueError("directed_trust thresholds must satisfy 0 <= hostile < wary < neutral < ally <= 10000")
    if enabled and not is_external_research_semantics(engine_semantics_version):
        raise UnsupportedEngineSemantics("social.directed_trust.enabled requires engine_semantics_version >= 30")
    return {
        "enabled": enabled,
        "neutral_bps": neutral_bps,
        "ally_bps": ally_bps,
        "wary_bps": wary_bps,
        "hostile_bps": hostile_bps,
        "decay_bps_per_tick": decay_bps_per_tick,
        "contagion_rate_bps": contagion_rate_bps,
    }


def classify_rel_type(
    trust_bps: int,
    *,
    ally_bps: int = 7500,
    wary_bps: int = 4000,
    hostile_bps: int = 2500,
) -> str:
    if trust_bps >= ally_bps:
        return "ally"
    if trust_bps <= hostile_bps:
        return "enemy"
    if trust_bps <= wary_bps:
        return "rival"
    return "neutral"


class DirectedTrustService:
    """Asymmetric directed trust ledger in integer basis points (zero monetary effect)."""

    def __init__(self, store: Any, config: dict[str, Any] | None = None):
        self.store = store
        root = config or {}
        sem_ver = int(root.get("engine_semantics_version", 30) or 30)
        social_cfg = (root.get("social") or {}).get("directed_trust") if "social" in root else root.get("directed_trust")
        self.cfg = validate_directed_trust_config(social_cfg, engine_semantics_version=sem_ver)
        self.engine_semantics_version = sem_ver
        self._has_table_cache: bool | None = None

    def has_table(self) -> bool:
        if self._has_table_cache is None:
            self._has_table_cache = self.store.query_one(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='social_trust_edges'"
            ) is not None
        return self._has_table_cache

    def _classify(self, trust_bps: int) -> str:
        return classify_rel_type(
            trust_bps,
            ally_bps=self.cfg["ally_bps"],
            wary_bps=self.cfg["wary_bps"],
            hostile_bps=self.cfg["hostile_bps"],
        )

    def get_trust_bps(self, source_id: int, target_id: int) -> int:
        if int(source_id) == int(target_id) or not self.has_table():
            return int(self.cfg["neutral_bps"])
        row = self.store.query_one(
            "SELECT trust_bps FROM social_trust_edges WHERE source_agent_id=? AND target_agent_id=?",
            (int(source_id), int(target_id)),
        )
        return int(row["trust_bps"]) if row is not None else int(self.cfg["neutral_bps"])

    def get_rel_type(self, source_id: int, target_id: int) -> str:
        return self._classify(self.get_trust_bps(source_id, target_id))

    def update_trust(
        self,
        source_id: int,
        target_id: int,
        delta_bps: int,
        *,
        tick: int,
        event_id: int | None = None,
    ) -> dict[str, Any]:
        src = int(source_id)
        dst = int(target_id)
        if src == dst:
            raise ValueError("self trust edge is forbidden")
        if isinstance(delta_bps, bool) or not isinstance(delta_bps, int):
            raise ValueError("delta_bps must be an integer")
        if not self.has_table():
            raise RuntimeError("social_trust_edges table missing (requires migration v041)")
        cur_bps = self.get_trust_bps(src, dst)
        new_bps = max(0, min(10_000, cur_bps + delta_bps))
        rel = self._classify(new_bps)
        self.store.execute(
            "INSERT INTO social_trust_edges("
            "source_agent_id, target_agent_id, trust_bps, rel_type, updated_tick, last_event_id"
            ") VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(source_agent_id, target_agent_id) DO UPDATE SET "
            "trust_bps=excluded.trust_bps, rel_type=excluded.rel_type, "
            "updated_tick=excluded.updated_tick, last_event_id=COALESCE(excluded.last_event_id, last_event_id)",
            (src, dst, new_bps, rel, int(tick), event_id),
        )
        return {
            "source_agent_id": src,
            "target_agent_id": dst,
            "trust_bps": new_bps,
            "rel_type": rel,
            "updated_tick": int(tick),
        }

    def decay_all(self, *, tick: int, rate_bps: int | None = None) -> int:
        """Decay every edge toward ``neutral_bps`` and ALWAYS reclassify ``rel_type``."""
        if not self.has_table():
            return 0
        step = int(self.cfg["decay_bps_per_tick"] if rate_bps is None else rate_bps)
        if step <= 0:
            return 0
        neutral = int(self.cfg["neutral_bps"])
        rows = self.store.query(
            "SELECT source_agent_id, target_agent_id, trust_bps, rel_type FROM social_trust_edges"
        )
        updated = 0
        for row in rows:
            cur = int(row["trust_bps"])
            if cur == neutral:
                continue
            if cur > neutral:
                nxt = max(neutral, cur - step)
            else:
                nxt = min(neutral, cur + step)
            rel = self._classify(nxt)
            self.store.execute(
                "UPDATE social_trust_edges SET trust_bps=?, rel_type=?, updated_tick=? "
                "WHERE source_agent_id=? AND target_agent_id=?",
                (nxt, rel, int(tick), int(row["source_agent_id"]), int(row["target_agent_id"])),
            )
            updated += 1
        return updated

    def outgoing(self, source_id: int, *, min_trust_bps: int = 0) -> list[dict[str, Any]]:
        if not self.has_table():
            return []
        rows = self.store.query(
            "SELECT source_agent_id, target_agent_id, trust_bps, rel_type, updated_tick "
            "FROM social_trust_edges WHERE source_agent_id=? AND trust_bps>=? "
            "ORDER BY trust_bps DESC, target_agent_id ASC",
            (int(source_id), int(min_trust_bps)),
        )
        return [dict(r) for r in rows]

    def belief_contagion_weight_bps(
        self,
        source_id: int,
        target_id: int,
        *,
        contagion_rate_bps: int | None = None,
    ) -> int:
        """Non-monetary rumor/belief weight: ``(contagion_rate_bps * trust_bps) // 10000``."""
        rate = int(self.cfg["contagion_rate_bps"] if contagion_rate_bps is None else contagion_rate_bps)
        if rate <= 0:
            return 0
        trust = self.get_trust_bps(source_id, target_id)
        return max(0, min(10_000, (rate * trust) // 10_000))
