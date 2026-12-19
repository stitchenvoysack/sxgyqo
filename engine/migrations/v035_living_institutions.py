# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Additive Milestone 2 Living Institutions tables (LifePlans, Court Trials, Precedents, Promises, News Audits)."""
from __future__ import annotations

NAME = "living_institutions_m2"

TABLES = frozenset({
    "agent_life_plans",
    "court_trial_turns",
    "legal_precedents",
    "political_promises",
    "news_distortion_audits",
})

SQL = r"""
CREATE TABLE agent_life_plans (
    agent_id                INTEGER PRIMARY KEY REFERENCES agents(id),
    updated_tick            INTEGER NOT NULL CHECK(updated_tick >= 0),
    career_goal             TEXT NOT NULL DEFAULT 'steady_work',
    savings_target_bps      INTEGER NOT NULL DEFAULT 3000 CHECK(savings_target_bps BETWEEN 0 AND 10000),
    invest_risk_tolerance   REAL NOT NULL DEFAULT 0.35 CHECK(invest_risk_tolerance >= 0.0 AND invest_risk_tolerance <= 1.0),
    education_target_major  TEXT,
    civic_priority          TEXT NOT NULL DEFAULT 'balanced',
    shopping_budget_cents   INTEGER NOT NULL DEFAULT 1500 CHECK(shopping_budget_cents >= 0),
    autopilot_enabled       INTEGER NOT NULL DEFAULT 1 CHECK(autopilot_enabled IN (0, 1)),
    review_interval_ticks   INTEGER NOT NULL DEFAULT 14 CHECK(review_interval_ticks BETWEEN 1 AND 365),
    plan_json               TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE court_trial_turns (
    id                      INTEGER PRIMARY KEY,
    matter_id               INTEGER NOT NULL REFERENCES legal_matters(id),
    turn_index              INTEGER NOT NULL CHECK(turn_index >= 1),
    role                    TEXT NOT NULL CHECK(role IN ('plaintiff_counsel', 'defense_counsel', 'judge')),
    speaker_agent_id        INTEGER NOT NULL REFERENCES agents(id),
    argument_text           TEXT NOT NULL,
    cited_event_ids_json    TEXT NOT NULL DEFAULT '[]',
    precedent_ids_json      TEXT NOT NULL DEFAULT '[]',
    tick                    INTEGER NOT NULL CHECK(tick >= 0),
    created_event_id        INTEGER REFERENCES events(id),
    UNIQUE(matter_id, turn_index)
);
CREATE INDEX ix_court_trial_turns_matter ON court_trial_turns(matter_id, turn_index);

CREATE TABLE legal_precedents (
    id                  INTEGER PRIMARY KEY,
    matter_id           INTEGER NOT NULL UNIQUE REFERENCES legal_matters(id),
    decision_id         INTEGER REFERENCES legal_decisions(id),
    claim_type          TEXT NOT NULL,
    holding_summary     TEXT NOT NULL,
    outcome             TEXT NOT NULL CHECK(outcome IN ('claimant', 'respondent', 'dismissed')),
    remedy_type         TEXT NOT NULL DEFAULT 'none',
    judge_agent_id      INTEGER NOT NULL REFERENCES agents(id),
    decided_tick        INTEGER NOT NULL CHECK(decided_tick >= 0)
);
CREATE INDEX ix_legal_precedents_claim_type ON legal_precedents(claim_type, decided_tick DESC);

CREATE TABLE political_promises (
    id                  INTEGER PRIMARY KEY,
    legislator_id       INTEGER REFERENCES legislators(id),
    agent_id            INTEGER NOT NULL REFERENCES agents(id),
    promise_key         TEXT NOT NULL,
    target_rule         TEXT NOT NULL,
    direction           TEXT NOT NULL CHECK(direction IN ('increase', 'decrease', 'enact', 'oppose', 'enable', 'disable', 'fund')),
    target_value        REAL,
    summary             TEXT NOT NULL DEFAULT '',
    promised_tick       INTEGER NOT NULL CHECK(promised_tick >= 0),
    status              TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'kept', 'broken')),
    evaluated_bill_id   INTEGER REFERENCES bills(id),
    evaluated_tick      INTEGER,
    UNIQUE(agent_id, promise_key)
);
CREATE INDEX ix_political_promises_agent ON political_promises(agent_id, status, id);

CREATE TABLE news_distortion_audits (
    id                          INTEGER PRIMARY KEY,
    article_id                  INTEGER NOT NULL UNIQUE REFERENCES news_articles(id),
    tick                        INTEGER NOT NULL CHECK(tick >= 0),
    outlet_id                   INTEGER NOT NULL,
    beat                        TEXT NOT NULL DEFAULT 'economy',
    cited_event_count           INTEGER NOT NULL DEFAULT 0 CHECK(cited_event_count >= 0),
    verified_entity_count       INTEGER NOT NULL DEFAULT 0 CHECK(verified_entity_count >= 0),
    ungrounded_numeric_count    INTEGER NOT NULL DEFAULT 0 CHECK(ungrounded_numeric_count >= 0),
    distortion_score            REAL NOT NULL DEFAULT 0.0 CHECK(distortion_score >= 0.0 AND distortion_score <= 1.0),
    summary_json                TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX ix_news_distortion_tick ON news_distortion_audits(tick, outlet_id);
"""


def verify(conn) -> None:
    for table in sorted(TABLES):
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            raise RuntimeError(f"missing {table}")
