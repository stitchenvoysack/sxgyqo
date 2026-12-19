# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Bounded read-only post-hoc Q&A over a simulation DB (Spec 06 / DoxaChatbot adapted).

Guarantees:
- Strictly read-only via ``NarrativeDirector`` / ``_open_dedicated_ro_file``.
- ``CommunicationPolicy`` (``AccessBasis`` deny-by-default) gates every message body.
- Redacts API keys, tokens, secrets, and private paths in ``get_public_config()``.
- Bounds turn count to ``1 <= max_turns <= 8``.
- Enforces ``SpendApprovalRequiredError`` on configured simulation LLM routes and
  declared responder providers (caller-injected Python ``responder`` callbacks remain
  caller-owned and must route any paid LLM calls through ``Gateway``).
- Zero ``eval()``, zero arbitrary SQL exposed to LLMs.
"""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Callable, Sequence

from communications.policy import CommunicationPolicy, MessageField, Principal
from research.counterfactual_studio import (
    ArmSpec,
    CounterfactualStudySpec,
    enforce_spend_boundary,
)
from world.narrative_director import NarrativeDirector, _assert_read_only_sql, _open_dedicated_ro_file

_REDACTED_KEYS = frozenset({
    "api_key", "apikey", "secret", "token", "password", "auth", "authorization",
    "credential", "credentials", "private_key", "access_key", "openai_api_key",
    "anthropic_api_key", "base_url",
    "db", "database", "db_path", "sqlite_path", "checkpoint_dir", "report_dir",
    "data_dir", "storage_dir", "passport_db_path", "replay_source_path",
})
_REDACTED_PATH_SUFFIXES = ("_dir", "_path", "_file", "_root")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _looks_like_private_path(value: str) -> bool:
    s = value.strip()
    if not s:
        return False
    if s.startswith(("/", "~/", "./", "../", "\\\\", "file://")):
        return True
    if _WINDOWS_DRIVE_RE.match(s):
        return True
    low = s.lower()
    return low.endswith((".db", ".sqlite", ".sqlite3", ".pem", ".key"))


def _redact_config(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if (
                lk in _REDACTED_KEYS
                or any(tok in lk for tok in ("secret", "token", "api_key", "password"))
                or lk.endswith(_REDACTED_PATH_SUFFIXES)
            ):
                out[k] = "[REDACTED]"
            else:
                out[k] = _redact_config(v)
        return out
    if isinstance(obj, list):
        return [_redact_config(x) for x in obj]
    if isinstance(obj, str) and _looks_like_private_path(obj):
        return "[REDACTED]"
    return obj


class _ROQueryAdapter:
    def __init__(self, conn: Any):
        self._conn = conn

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        return self._conn.execute(sql, params).fetchone()

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        return list(self._conn.execute(sql, params).fetchall())


class ReadOnlySimQA:
    """Bounded multi-turn read-only Q&A loop over a simulation SQLite DB."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        principal: Principal,
        config: dict[str, Any],
        responder: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        max_turns: int = 8,
    ):
        if isinstance(max_turns, bool) or not isinstance(max_turns, int) or not (1 <= max_turns <= 8):
            raise ValueError("max_turns must be an integer in [1, 8]")
        self.db_path = Path(db_path)
        self.principal = principal
        self.config = config
        self.responder = responder
        self.max_turns = max_turns

    def get_public_config(self) -> dict[str, Any]:
        return _redact_config(self.config)

    def _committed_tick(self, ro) -> int:
        meta = ro.query_one("SELECT tick FROM run_meta WHERE id=1")
        if meta is not None and meta["tick"] is not None:
            return max(0, int(meta["tick"]))
        return max(0, int(ro.scalar("SELECT COALESCE(MAX(tick), 0) FROM events") or 0))

    def get_state_summary(self, as_of_tick: int | None = None) -> dict[str, Any]:
        ro = _open_dedicated_ro_file(self.db_path)
        try:
            committed = self._committed_tick(ro)
        finally:
            ro.close()
        tick = committed if as_of_tick is None else min(max(0, int(as_of_tick)), committed)
        director = NarrativeDirector(str(self.db_path))
        try:
            return director.daily_dossier(as_of_tick=tick)
        finally:
            if hasattr(director, "close"):
                director.close()

    def query_authorized_messages(
        self,
        message_ids: Sequence[int],
        *,
        as_of_tick: int | None = None,
    ) -> list[dict[str, Any]]:
        ro = _open_dedicated_ro_file(self.db_path)
        try:
            has_table = ro.query_one(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='comm_messages'"
            )
            if has_table is None:
                return []
            committed = self._committed_tick(ro)
            tick = committed if as_of_tick is None else min(max(0, int(as_of_tick)), committed)
            policy = CommunicationPolicy(ro)
            results: list[dict[str, Any]] = []
            for mid_raw in message_ids:
                mid = int(mid_raw)
                decision = policy.authorized_message(self.principal, mid, as_of_tick=tick)
                if not decision:
                    results.append({"message_id": mid, "authorized": False})
                else:
                    results.append({"message_id": mid, "authorized": True, "data": decision})
            return results
        finally:
            ro.close()

    def check_sql(self, sql: str) -> None:
        """Expose read-only SQL gate for verification (never executes arbitrary LLM SQL)."""
        _assert_read_only_sql(sql)

    async def answer(self, question: str, *, as_of_tick: int | None = None) -> dict[str, Any]:
        spec = CounterfactualStudySpec(
            study_id="readonly_qa",
            title="Read-Only Q&A",
            seeds=(0,),
            ticks=1,
            arms=(ArmSpec(name="qa", is_baseline=True),),
        )
        enforce_spend_boundary(spec, [self.config])

        tool_handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "get_state_summary": lambda args: self.get_state_summary(args.get("as_of_tick", as_of_tick)),
            "query_authorized_messages": lambda args: self.query_authorized_messages(
                args.get("message_ids") or [], as_of_tick=args.get("as_of_tick", as_of_tick)
            ),
            "get_public_config": lambda _args: self.get_public_config(),
        }
        transcript: list[dict[str, Any]] = []
        turns = 0
        final_answer = ""
        while turns < self.max_turns:
            turns += 1
            if self.responder is None:
                summary = self.get_public_config()
                final_answer = f"Read-only Q&A acknowledged: {question[:160]} (config keys: {sorted(summary.keys())})"
                break
            reply = self.responder({
                "question": question,
                "turn": turns,
                "max_turns": self.max_turns,
                "transcript": transcript,
                "tools": sorted(tool_handlers.keys()),
            })
            if isinstance(reply, dict) and reply.get("provider"):
                enforce_spend_boundary(spec, [{"llm": {"provider": str(reply["provider"])}}])
            tool_call = reply.get("tool_call")
            if tool_call:
                name = str(tool_call.get("name", ""))
                if name not in tool_handlers:
                    raise ValueError(f"unauthorized Q&A tool: {name!r}")
                result = tool_handlers[name](tool_call.get("args") or {})
                transcript.append({"turn": turns, "tool": name, "result": result})
                continue
            final_answer = str(reply.get("answer", ""))
            break
        return {
            "question": question,
            "answer": final_answer,
            "turns_used": turns,
            "tool_trace": transcript,
            "read_only": True,
        }
