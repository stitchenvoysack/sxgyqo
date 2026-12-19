# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Verification suite for Spec 06: read-only post-hoc Q&A & AccessBasis enforcement."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from communications.policy import Principal
from engine.store import Store
from research.counterfactual_studio import SpendApprovalRequiredError
from research.qa_assistant import ReadOnlySimQA


def test_qa_assistant_bounds_redaction_and_spend_guard(tmp_path: Path):
    db_path = tmp_path / "qa.db"
    store = Store(str(db_path))
    store.close()

    p = Principal(principal_id="viewer", agent_id=None, operator_truth=False)
    with pytest.raises(ValueError, match="max_turns"):
        ReadOnlySimQA(db_path, principal=p, config={}, max_turns=9)
    with pytest.raises(ValueError, match="max_turns"):
        ReadOnlySimQA(db_path, principal=p, config={}, max_turns=0)

    qa = ReadOnlySimQA(
        db_path,
        principal=p,
        config={
            "llm": {"provider": "mock", "model": "openai/gpt-4o-mini", "api_key": "sk-secret-123"},
            "nested": {"auth_token": "tok-xyz", "custom": "/home/user/private/run.db"},
            "checkpoint_dir": "data/checkpoints",
            "report_dir": "reports/out",
            "replay_source_path": "data/source.db",
        },
        max_turns=4,
    )
    redacted = qa.get_public_config()
    assert redacted["llm"]["api_key"] == "[REDACTED]"
    assert redacted["llm"]["model"] == "openai/gpt-4o-mini"
    assert redacted["nested"]["auth_token"] == "[REDACTED]"
    assert redacted["nested"]["custom"] == "[REDACTED]"
    assert redacted["checkpoint_dir"] == "[REDACTED]"
    assert redacted["report_dir"] == "[REDACTED]"
    assert redacted["replay_source_path"] == "[REDACTED]"

    # Arbitrary SQL write blocked by _assert_read_only_sql.
    with pytest.raises(Exception):
        qa.check_sql("DELETE FROM events")

    # Paid provider rejected.
    qa_paid = ReadOnlySimQA(
        db_path,
        principal=p,
        config={"llm": {"provider": "anthropic", "model": "claude-3"}},
    )
    with pytest.raises(SpendApprovalRequiredError):
        asyncio.run(qa_paid.answer("Who won?"))


def test_qa_assistant_access_basis_deny_by_default(tmp_path: Path):
    db_path = tmp_path / "qa_comm.db"
    store = Store(str(db_path))
    a1 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','Alice',30,'healthy',1)").lastrowid)
    tid = int(store.execute("INSERT INTO comm_threads(subject,created_by_agent_id,created_tick) VALUES('Secret',?,1)", (a1,)).lastrowid)
    ev_id = store.log_event(1, "comm_message_sent", {"sender": a1}, phase="EXECUTION")
    mid = int(store.execute(
        "INSERT INTO comm_messages(thread_id,sender_agent_id,body_text,created_tick,deliver_at_tick,visibility,status,created_event_id) "
        "VALUES(?,?,'top secret plan',1,2,'participants','delivered',?)",
        (tid, a1, ev_id),
    ).lastrowid)
    store.commit()
    store.close()

    # Outsider principal denied before unsealing.
    outsider = Principal(principal_id="outsider", agent_id=999, operator_truth=False)
    qa = ReadOnlySimQA(db_path, principal=outsider, config={"llm": {"provider": "mock"}})
    res = qa.query_authorized_messages([mid], as_of_tick=2)
    assert res == [{"message_id": mid, "authorized": False}]


def test_qa_assistant_clamps_future_as_of_tick_to_committed_tick(tmp_path: Path):
    db_path = tmp_path / "qa_clamp.db"
    store = Store(str(db_path))
    store.init_run_meta("qa-clamp", 1, {"engine_semantics_version": 30})
    store.execute("UPDATE run_meta SET tick=2 WHERE id=1")
    a1 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','Alice',30,'healthy',1)").lastrowid)
    tid = int(store.execute("INSERT INTO comm_threads(subject,created_by_agent_id,created_tick) VALUES('Sealed',?,1)", (a1,)).lastrowid)
    ev_id = store.log_event(1, "comm_message_sent", {"sender": a1}, phase="EXECUTION")
    mid = int(store.execute(
        "INSERT INTO comm_messages(thread_id,sender_agent_id,body_text,created_tick,deliver_at_tick,visibility,status,created_event_id) "
        "VALUES(?,?,'still sealed secret',1,2,'participants','delivered',?)",
        (tid, a1, ev_id),
    ).lastrowid)
    store.execute(
        "INSERT INTO comm_audiences(message_id,audience_key,audience_kind,audience_agent_id,resolved_tick,resolution_status) "
        "VALUES(?,?,'agent',?,2,'delivered')",
        (mid, f"agent:{a1}", a1),
    )
    store.commit()
    store.close()

    # Public viewer with unseal_lag_ticks=10 passes future as_of_tick=100 while run is at committed tick=2.
    # Without clamping to run_meta.tick=2, public_unsealing would prematurely disclose the message; clamping MUST deny!
    viewer = Principal(principal_id="viewer", agent_id=None, operator_truth=False, unseal_lag_ticks=10)
    qa = ReadOnlySimQA(db_path, principal=viewer, config={"llm": {"provider": "mock"}})
    assert qa.query_authorized_messages([mid], as_of_tick=100) == [{"message_id": mid, "authorized": False}]
    assert qa.query_authorized_messages([mid], as_of_tick=20) == [{"message_id": mid, "authorized": False}]

    # Once run actually advances to tick=15 (15 - 1 >= 10), delayed public unsealing legitimately authorizes!
    store2 = Store(str(db_path))
    store2.execute("UPDATE run_meta SET tick=15 WHERE id=1")
    store2.commit()
    store2.close()
    res_unsealed = qa.query_authorized_messages([mid], as_of_tick=100)
    assert len(res_unsealed) == 1 and res_unsealed[0]["authorized"] is True


def test_qa_assistant_get_state_summary_passes_keyword_as_of_tick(tmp_path: Path):
    db_path = tmp_path / "qa_summary.db"
    store = Store(str(db_path))
    store.init_run_meta("qa-summary", 1, {"engine_semantics_version": 30})
    store.execute("UPDATE run_meta SET tick=3 WHERE id=1")
    store.commit()
    store.close()

    viewer = Principal(principal_id="viewer", agent_id=None, operator_truth=False)
    calls = {"n": 0}

    def _responder(turn_ctx: dict) -> dict:
        calls["n"] += 1
        if calls["n"] == 1:
            return {"tool_call": {"name": "get_state_summary", "args": {"as_of_tick": 99}}}
        return {"answer": f"tick={turn_ctx['transcript'][-1]['result'].get('tick')}"}

    qa = ReadOnlySimQA(db_path, principal=viewer, config={"llm": {"provider": "mock"}}, responder=_responder)
    direct = qa.get_state_summary(as_of_tick=99)
    assert isinstance(direct, dict)
    ans = asyncio.run(qa.answer("Summarize state"))
    assert ans["turns_used"] == 2
    assert ans["tool_trace"][0]["tool"] == "get_state_summary"

    # A responder declaring a paid provider must trigger SpendApprovalRequiredError.
    qa_paid_resp = ReadOnlySimQA(
        db_path,
        principal=viewer,
        config={"llm": {"provider": "mock"}},
        responder=lambda _ctx: {"provider": "anthropic", "answer": "paid"},
    )
    with pytest.raises(SpendApprovalRequiredError):
        asyncio.run(qa_paid_resp.answer("Paid responder check"))
