"""Additive content-addressed prompt blob dedup and cached_in_tokens telemetry (Spec 02)."""
from __future__ import annotations

import json

NAME = "prompt_dedup_and_cache_telemetry"

EXCLUDED_TABLES = frozenset({
    "prompt_blobs",
    "prompt_blob_refs",
})

TABLES = EXCLUDED_TABLES

EXTENSION_COLUMNS = {
    "llm_calls": frozenset({"cached_in_tokens"}),
}

_DDL_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS prompt_blobs (
        sha256       TEXT PRIMARY KEY CHECK(length(sha256) = 64),
        byte_len     INTEGER NOT NULL CHECK(byte_len >= 0),
        content      TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS prompt_blob_refs (
        llm_call_id  INTEGER NOT NULL REFERENCES llm_calls(id),
        field_path   TEXT NOT NULL CHECK(field_path IN ('system', 'user')),
        sha256       TEXT NOT NULL REFERENCES prompt_blobs(sha256),
        PRIMARY KEY (llm_call_id, field_path)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_prompt_blob_refs_sha256
        ON prompt_blob_refs(sha256)
    """,
)

SQL = (
    "ALTER TABLE llm_calls ADD COLUMN cached_in_tokens INTEGER NOT NULL DEFAULT 0 CHECK(cached_in_tokens >= 0);\n"
    + "\n".join(stmt.strip() + ";" for stmt in _DDL_STATEMENTS)
    + "\n"
)


def _backfill_cached_in_tokens(conn) -> None:
    rows = conn.execute(
        "SELECT id, response_json FROM llm_calls "
        "WHERE cached_in_tokens = 0 AND response_json IS NOT NULL"
    ).fetchall()
    updates: list[tuple[int, int]] = []
    for row_id, raw in rows:
        try:
            doc = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        val = doc.get("cached_in_tokens", 0)
        if isinstance(val, bool):
            continue
        try:
            parsed = max(0, int(val or 0))
        except (TypeError, ValueError, OverflowError):
            continue
        if parsed > 0:
            updates.append((parsed, int(row_id)))
    if updates:
        conn.executemany(
            "UPDATE llm_calls SET cached_in_tokens=? WHERE id=?",
            updates,
        )


def apply(conn) -> None:
    """Apply v037 atomically inside the caller's active transaction."""
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(llm_calls)")}
    if "cached_in_tokens" not in columns:
        conn.execute(
            "ALTER TABLE llm_calls "
            "ADD COLUMN cached_in_tokens INTEGER NOT NULL DEFAULT 0 "
            "CHECK(cached_in_tokens >= 0)"
        )
    _backfill_cached_in_tokens(conn)
    for stmt in _DDL_STATEMENTS:
        conn.execute(stmt)


def verify(conn) -> None:
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(llm_calls)")}
    if "cached_in_tokens" not in columns:
        raise RuntimeError("missing llm_calls.cached_in_tokens column")
    for table in sorted(TABLES):
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            raise RuntimeError(f"missing {table}")
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name='ix_prompt_blob_refs_sha256'"
    ).fetchone():
        raise RuntimeError("missing index ix_prompt_blob_refs_sha256")
