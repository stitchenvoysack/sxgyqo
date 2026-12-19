# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Additive directed trust edges and inactive Commons hot v2 policy row (Spec 06)."""
from __future__ import annotations

import json

NAME = "social_trust_and_hot_v2"

TABLES = frozenset({
    "social_trust_edges",
})

HOT_V2_WEIGHTS = {
    "like": 1000,
    "agree": 1200,
    "disagree": -600,
    "insightful": 1500,
    "reply": 500,
    "repost": 800,
    "quote": 900,
    "decay_ticks": 45,
}
HOT_V2_WEIGHTS_JSON = json.dumps(HOT_V2_WEIGHTS, separators=(",", ":"))

_DDL_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS social_trust_edges (
        source_agent_id  INTEGER NOT NULL REFERENCES agents(id),
        target_agent_id  INTEGER NOT NULL REFERENCES agents(id),
        trust_bps        INTEGER NOT NULL DEFAULT 5000
                         CHECK(trust_bps BETWEEN 0 AND 10000),
        rel_type         TEXT NOT NULL DEFAULT 'neutral'
                         CHECK(rel_type IN ('ally', 'neutral', 'rival', 'enemy')),
        updated_tick     INTEGER NOT NULL CHECK(updated_tick >= 0),
        last_event_id    INTEGER REFERENCES events(id),
        PRIMARY KEY(source_agent_id, target_agent_id),
        CHECK(source_agent_id <> target_agent_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_social_trust_target
        ON social_trust_edges(target_agent_id, rel_type, source_agent_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_social_trust_updated
        ON social_trust_edges(updated_tick, source_agent_id, target_agent_id)
    """,
)

_SEED_SQL = (
    "INSERT OR IGNORE INTO commons_feed_policies("
    "policy_key, version, algorithm, weights_json, created_tick, active"
    f") VALUES ('hot', 2, 'hot', '{HOT_V2_WEIGHTS_JSON}', 0, 0)"
)

SQL = "\n".join(stmt.strip() + ";" for stmt in _DDL_STATEMENTS) + "\n" + _SEED_SQL + ";\n"


def apply(conn) -> None:
    """Apply v041 atomically inside the caller's active transaction."""
    for stmt in _DDL_STATEMENTS:
        conn.execute(stmt)
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='commons_feed_policies'"
    ).fetchone():
        conn.execute(_SEED_SQL)


def verify(conn) -> None:
    cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(social_trust_edges)")}
    expected_cols = {
        "source_agent_id",
        "target_agent_id",
        "trust_bps",
        "rel_type",
        "updated_tick",
        "last_event_id",
    }
    missing_cols = sorted(expected_cols - cols)
    if missing_cols:
        raise RuntimeError("missing social_trust_edges columns: " + ",".join(missing_cols))
    for index in ("ix_social_trust_target", "ix_social_trust_updated"):
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (index,)
        ).fetchone():
            raise RuntimeError(f"missing index {index}")
    row = conn.execute(
        "SELECT weights_json, active FROM commons_feed_policies WHERE policy_key='hot' AND version=2"
    ).fetchone()
    if row is None:
        raise RuntimeError("missing commons_feed_policies ('hot', 2) row")
    weights = json.loads(str(row[0]))
    if not isinstance(weights, dict) or set(weights) != set(HOT_V2_WEIGHTS):
        raise RuntimeError("invalid commons_feed_policies ('hot', 2) weights_json")
