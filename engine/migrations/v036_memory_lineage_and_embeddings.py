# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Additive memory lineage DAG, consolidation cooldown, and quantized embedding tables (Spec 01)."""
from __future__ import annotations

NAME = "memory_lineage_and_embeddings"

AUTHORITATIVE_TABLES = frozenset({
    "memory_consolidation_state",
    "memory_embeddings",
})

EXCLUDED_TABLES = frozenset({
    "embedding_cache",
})

TABLES = AUTHORITATIVE_TABLES | EXCLUDED_TABLES

EXTENSION_COLUMNS = {
    "memories": frozenset({"parent_memory_ids_json", "depth"}),
}

_DDL_STATEMENTS = (
    """
    CREATE INDEX IF NOT EXISTS ix_memories_agent_depth
        ON memories(agent_id, depth, tick DESC, id DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS memory_consolidation_state (
        agent_id                  INTEGER PRIMARY KEY REFERENCES agents(id),
        empty_streak              INTEGER NOT NULL DEFAULT 0 CHECK(empty_streak >= 0),
        cooldown_until_tick       INTEGER NOT NULL DEFAULT 0 CHECK(cooldown_until_tick >= 0),
        last_consolidated_tick    INTEGER NOT NULL DEFAULT 0 CHECK(last_consolidated_tick >= 0),
        last_max_source_mem_id    INTEGER NOT NULL DEFAULT 0 CHECK(last_max_source_mem_id >= 0)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS embedding_cache (
        text_sha256   TEXT PRIMARY KEY CHECK(length(text_sha256) = 64),
        model_id      TEXT NOT NULL,
        dimensions    INTEGER NOT NULL CHECK(dimensions > 0 AND dimensions <= 4096),
        quantization  TEXT NOT NULL CHECK(quantization IN ('q15_int16_le')),
        vec_blob      BLOB NOT NULL CHECK(length(vec_blob) = dimensions * 2),
        created_tick  INTEGER NOT NULL CHECK(created_tick >= 0)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS memory_embeddings (
        memory_id     INTEGER NOT NULL REFERENCES memories(id),
        agent_id      INTEGER NOT NULL REFERENCES agents(id),
        model_id      TEXT NOT NULL,
        text_sha256   TEXT NOT NULL CHECK(length(text_sha256) = 64),
        dimensions    INTEGER NOT NULL CHECK(dimensions > 0 AND dimensions <= 4096),
        quantization  TEXT NOT NULL CHECK(quantization IN ('q15_int16_le')),
        vec_blob      BLOB NOT NULL CHECK(length(vec_blob) = dimensions * 2),
        PRIMARY KEY (memory_id, model_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS ix_memory_embeddings_agent_model
        ON memory_embeddings(agent_id, model_id, memory_id)
    """,
)

SQL = (
    "ALTER TABLE memories ADD COLUMN parent_memory_ids_json TEXT;\n"
    "ALTER TABLE memories ADD COLUMN depth INTEGER NOT NULL DEFAULT 0 CHECK(depth >= 0);\n"
    + "\n".join(stmt.strip() + ";" for stmt in _DDL_STATEMENTS)
    + "\n"
)


def apply(conn) -> None:
    """Apply v036 atomically inside the caller's active transaction."""
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(memories)")}
    if "parent_memory_ids_json" not in columns:
        conn.execute("ALTER TABLE memories ADD COLUMN parent_memory_ids_json TEXT")
    if "depth" not in columns:
        conn.execute(
            "ALTER TABLE memories ADD COLUMN depth INTEGER NOT NULL DEFAULT 0 CHECK(depth >= 0)"
        )
    for stmt in _DDL_STATEMENTS:
        conn.execute(stmt)


def verify(conn) -> None:
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(memories)")}
    missing_cols = sorted(EXTENSION_COLUMNS["memories"] - columns)
    if missing_cols:
        raise RuntimeError("missing memories columns: " + ",".join(missing_cols))
    for table in sorted(TABLES):
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            raise RuntimeError(f"missing {table}")
    for index in ("ix_memories_agent_depth", "ix_memory_embeddings_agent_model"):
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (index,)
        ).fetchone():
            raise RuntimeError(f"missing index {index}")
