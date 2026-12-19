# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Additive immutable fiscal policy schedules and online Saez elasticity state (Spec 04)."""
from __future__ import annotations

NAME = "fiscal_policy_state"

TABLES = frozenset({
    "fiscal_saez_state",
    "fiscal_tax_schedules",
})

SQL = r"""
CREATE TABLE IF NOT EXISTS fiscal_saez_state (
    id                  INTEGER PRIMARY KEY,
    tick                INTEGER NOT NULL CHECK(tick >= 0),
    sample_count        INTEGER NOT NULL CHECK(sample_count >= 0),
    tau_std             REAL NOT NULL CHECK(tau_std >= 0.0),
    instant_elasticity  REAL CHECK(instant_elasticity IS NULL OR instant_elasticity >= 0.0),
    ema_elasticity      REAL NOT NULL CHECK(ema_elasticity >= 0.0),
    log_z0              REAL NOT NULL DEFAULT 0.0,
    estimation_status   TEXT NOT NULL CHECK(estimation_status IN (
                            'warmup_insufficient_samples',
                            'degenerate_tau_std',
                            'estimated'
                        )),
    observations_json   TEXT NOT NULL DEFAULT '[]',
    derived_rates_json  TEXT NOT NULL DEFAULT '[]',
    state_sha256        TEXT NOT NULL CHECK(length(state_sha256) = 64)
);
CREATE INDEX IF NOT EXISTS ix_fiscal_saez_state_tick
    ON fiscal_saez_state(tick DESC, id DESC);

CREATE TABLE IF NOT EXISTS fiscal_tax_schedules (
    id                  INTEGER PRIMARY KEY,
    effective_tick      INTEGER NOT NULL CHECK(effective_tick >= 0),
    regime              TEXT NOT NULL CHECK(regime IN (
                            'flat',
                            'us_federal_2018_scaled',
                            'fixed_brackets',
                            'saez'
                        )),
    cutoffs_cents_json  TEXT NOT NULL,
    rates_bps_json      TEXT NOT NULL,
    scale_factor        REAL NOT NULL DEFAULT 1.0 CHECK(scale_factor > 0.0),
    rebate_mode         TEXT NOT NULL DEFAULT 'none' CHECK(rebate_mode IN (
                            'none',
                            'equal_floor_gov_retains',
                            'largest_remainder'
                        )),
    schedule_sha256     TEXT NOT NULL CHECK(length(schedule_sha256) = 64),
    source_saez_id      INTEGER REFERENCES fiscal_saez_state(id),
    created_event_id    INTEGER REFERENCES events(id)
);
CREATE INDEX IF NOT EXISTS ix_fiscal_tax_schedules_tick
    ON fiscal_tax_schedules(effective_tick DESC, id DESC);

CREATE TRIGGER IF NOT EXISTS fiscal_tax_schedules_immutable BEFORE UPDATE ON fiscal_tax_schedules
BEGIN SELECT RAISE(ABORT, 'fiscal_tax_schedules is immutable'); END;
CREATE TRIGGER IF NOT EXISTS fiscal_tax_schedules_no_delete BEFORE DELETE ON fiscal_tax_schedules
BEGIN SELECT RAISE(ABORT, 'fiscal_tax_schedules is permanent'); END;
CREATE TRIGGER IF NOT EXISTS fiscal_saez_state_immutable BEFORE UPDATE ON fiscal_saez_state
BEGIN SELECT RAISE(ABORT, 'fiscal_saez_state is immutable'); END;
CREATE TRIGGER IF NOT EXISTS fiscal_saez_state_no_delete BEFORE DELETE ON fiscal_saez_state
BEGIN SELECT RAISE(ABORT, 'fiscal_saez_state is permanent'); END;
"""


def verify(conn) -> None:
    for table in sorted(TABLES):
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            raise RuntimeError(f"missing {table}")
    for index in ("ix_fiscal_saez_state_tick", "ix_fiscal_tax_schedules_tick"):
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (index,)
        ).fetchone():
            raise RuntimeError(f"missing index {index}")
    triggers = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' "
            "AND name IN ("
            "'fiscal_tax_schedules_immutable','fiscal_tax_schedules_no_delete',"
            "'fiscal_saez_state_immutable','fiscal_saez_state_no_delete')"
        )
    }
    expected = {
        "fiscal_tax_schedules_immutable",
        "fiscal_tax_schedules_no_delete",
        "fiscal_saez_state_immutable",
        "fiscal_saez_state_no_delete",
    }
    missing = sorted(expected - triggers)
    if missing:
        raise RuntimeError("missing fiscal triggers: " + ",".join(missing))
