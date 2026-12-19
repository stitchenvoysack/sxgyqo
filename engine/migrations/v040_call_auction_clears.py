# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Additive immutable uniform-price call auction clearing audit log (Spec 05)."""
from __future__ import annotations

NAME = "call_auction_clears"

TABLES = frozenset({
    "call_auction_clears",
})

SQL = r"""
CREATE TABLE IF NOT EXISTS call_auction_clears (
    id                      INTEGER PRIMARY KEY,
    tick                    INTEGER NOT NULL CHECK(tick >= 0),
    firm_id                 INTEGER NOT NULL REFERENCES firms(id),
    clearing_price_cents    INTEGER CHECK(clearing_price_cents IS NULL OR clearing_price_cents > 0),
    cleared_qty             INTEGER NOT NULL CHECK(cleared_qty >= 0),
    buy_depth_qty           INTEGER NOT NULL CHECK(buy_depth_qty >= 0),
    sell_depth_qty          INTEGER NOT NULL CHECK(sell_depth_qty >= 0),
    imbalance_qty           INTEGER NOT NULL CHECK(imbalance_qty >= 0),
    eligible_orders_count   INTEGER NOT NULL CHECK(eligible_orders_count >= 0),
    fill_count              INTEGER NOT NULL CHECK(fill_count >= 0),
    skipped_self_trades     INTEGER NOT NULL DEFAULT 0 CHECK(skipped_self_trades >= 0),
    status                  TEXT NOT NULL CHECK(status IN (
                                'cleared',
                                'no_cross',
                                'below_min_batch',
                                'halted_circuit_breaker',
                                'no_reference_price'
                            )),
    clearing_sha256         TEXT NOT NULL CHECK(length(clearing_sha256) = 64),
    created_event_id        INTEGER REFERENCES events(id),
    UNIQUE(tick, firm_id)
);
CREATE INDEX IF NOT EXISTS ix_call_auction_clears_firm_tick
    ON call_auction_clears(firm_id, tick DESC);

CREATE TRIGGER IF NOT EXISTS call_auction_clears_immutable BEFORE UPDATE ON call_auction_clears
BEGIN SELECT RAISE(ABORT, 'call_auction_clears is immutable'); END;
CREATE TRIGGER IF NOT EXISTS call_auction_clears_no_delete BEFORE DELETE ON call_auction_clears
BEGIN SELECT RAISE(ABORT, 'call_auction_clears is permanent'); END;
"""


def verify(conn) -> None:
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='call_auction_clears'"
    ).fetchone():
        raise RuntimeError("missing call_auction_clears")
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name='ix_call_auction_clears_firm_tick'"
    ).fetchone():
        raise RuntimeError("missing index ix_call_auction_clears_firm_tick")
    triggers = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' "
            "AND name IN ('call_auction_clears_immutable','call_auction_clears_no_delete')"
        )
    }
    missing = sorted({"call_auction_clears_immutable", "call_auction_clears_no_delete"} - triggers)
    if missing:
        raise RuntimeError("missing call_auction_clears triggers: " + ",".join(missing))
