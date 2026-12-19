# free signals: https://194-242-56-10.sslip.io/m/gh
"""Additive declarative ReflexSpec rules, state, and interrupt wake masks (Spec 03)."""
from __future__ import annotations

NAME = "reflexes_and_interrupt_masks"

TABLES = frozenset({
    "agent_reflex_rules",
    "agent_reflex_state",
    "agent_interrupt_subscriptions",
})

SQL = r"""
CREATE TABLE IF NOT EXISTS agent_reflex_rules (
    id                INTEGER PRIMARY KEY,
    agent_id          INTEGER NOT NULL REFERENCES agents(id),
    name              TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 64),
    input_topic       TEXT NOT NULL CHECK(length(input_topic) BETWEEN 1 AND 64),
    pipeline_json     TEXT NOT NULL,
    emit_kind         TEXT NOT NULL CHECK(emit_kind IN ('escalate_wake', 'action_template')),
    emit_json         TEXT NOT NULL,
    cooldown_ticks    INTEGER NOT NULL DEFAULT 0 CHECK(cooldown_ticks BETWEEN 0 AND 365),
    enabled           INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
    created_tick      INTEGER NOT NULL CHECK(created_tick >= 0),
    updated_tick      INTEGER NOT NULL CHECK(updated_tick >= 0),
    UNIQUE (agent_id, name)
);
CREATE INDEX IF NOT EXISTS ix_reflex_rules_agent_enabled
    ON agent_reflex_rules(agent_id, enabled, id);

CREATE TABLE IF NOT EXISTS agent_reflex_state (
    rule_id             INTEGER PRIMARY KEY REFERENCES agent_reflex_rules(id),
    operator_state_json TEXT NOT NULL DEFAULT '[]',
    last_value_num      REAL,
    last_fired_tick     INTEGER CHECK(last_fired_tick IS NULL OR last_fired_tick >= 0),
    fire_count          INTEGER NOT NULL DEFAULT 0 CHECK(fire_count >= 0),
    updated_tick        INTEGER NOT NULL CHECK(updated_tick >= 0)
);

CREATE TABLE IF NOT EXISTS agent_interrupt_subscriptions (
    agent_id             INTEGER PRIMARY KEY REFERENCES agents(id),
    mask_prefixes_json   TEXT NOT NULL DEFAULT '[""]',
    tags_json            TEXT NOT NULL DEFAULT '[]',
    timer_tick           INTEGER NOT NULL CHECK(timer_tick >= 0),
    timer_reason         TEXT NOT NULL DEFAULT 'periodic_check' CHECK(length(timer_reason) <= 120),
    buffered_events_json TEXT NOT NULL DEFAULT '[]',
    updated_tick         INTEGER NOT NULL CHECK(updated_tick >= 0)
);
CREATE INDEX IF NOT EXISTS ix_interrupt_subs_timer
    ON agent_interrupt_subscriptions(timer_tick, agent_id);
"""


def verify(conn) -> None:
    for table in sorted(TABLES):
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            raise RuntimeError(f"missing {table}")
    for index in ("ix_reflex_rules_agent_enabled", "ix_interrupt_subs_timer"):
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (index,)
        ).fetchone():
            raise RuntimeError(f"missing index {index}")
