# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Verification suite for Spec 06: non-mutating sidecar INTERVIEW & psychometrics."""
from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

import pytest

from engine.store import Store
from research.counterfactual_studio import SpendApprovalRequiredError
from research.interviews import (
    InterviewPrompt,
    LikertItem,
    cronbach_alpha,
    icc_one_way,
    run_sidecar_interview,
    subscale_alpha,
)


def test_psychometrics_and_nan_guards():
    assert cronbach_alpha([]) is None
    assert cronbach_alpha([[1, 2]]) is None
    assert cronbach_alpha([[3, 3], [3, 3]]) is None  # zero variance -> None, not NaN!
    alpha = cronbach_alpha([[1, 1, 2], [2, 2, 3], [3, 3, 4], [4, 4, 5]])
    assert alpha is not None and alpha > 0.9

    assert icc_one_way([[1, 2]]) is None
    icc = icc_one_way([[1, 1.1], [5, 5.1], [9, 9.1]])
    assert icc is not None and icc > 0.95

    a_sub, n = subscale_alpha(
        [{"q1": 1, "q2": 5}, {"q1": 2, "q2": 4}, {"q1": 4, "q2": 2}, {"q1": 5, "q2": 1}],
        {"q1": (False, 5), "q2": (True, 5)},
    )
    assert n == 4 and a_sub is not None and math.isclose(a_sub, 1.0)


def test_sidecar_interview_readonly_and_role_assistant_and_spend_guard(tmp_path: Path):
    db_path = tmp_path / "sim.db"
    store = Store(str(db_path))
    aid = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','Alice',30,'healthy',1)").lastrowid)
    store.execute("INSERT INTO memories(agent_id,tick,kind,text,importance) VALUES(?,1,'observation','prices rose',2.0)", (aid,))
    store.commit()
    store.close()

    prompts = [
        InterviewPrompt("q1", "Confidence?", likert=LikertItem("q1", "I trust banks", "trust", False, 5)),
        InterviewPrompt("q2", "Panic?", likert=LikertItem("q2", "I fear runs", "trust", True, 5)),
    ]
    out_dir = tmp_path / "out"
    res = asyncio.run(
        run_sidecar_interview(
            db_path, [aid], prompts,
            output_dir=out_dir,
            config={"llm": {"provider": "mock"}},
            responder=lambda req: {"text": f"ok {req['question_id']}", "score": 4 if req["question_id"] == "q1" else 2},
        )
    )
    assert res["db_sha256_before"] == res["db_sha256_after"]
    lines = [json.loads(line) for line in Path(res["jsonl_path"]).read_text().splitlines()]
    assert len(lines) == 2
    assert all(row["role"] == "assistant" for row in lines)
    # Zero writes to run DB memories/events.
    verify_store = Store(str(db_path), read_only=True)
    assert int(verify_store.scalar("SELECT COUNT(*) FROM memories")) == 1
    verify_store.close()

    # Paid provider rejected.
    with pytest.raises(SpendApprovalRequiredError):
        asyncio.run(
            run_sidecar_interview(
                db_path, [aid], prompts,
                output_dir=tmp_path / "paid_out",
                config={"llm": {"provider": "openai", "model": "gpt-4o"}},
            )
        )


def test_sidecar_interview_distinct_inputs_produce_distinct_default_ids(tmp_path: Path):
    db_path = tmp_path / "sim_ids.db"
    store = Store(str(db_path))
    a1 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','Alice',30,'healthy',1)").lastrowid)
    a2 = int(store.execute("INSERT INTO agents(kind,name,age,health,alive) VALUES('citizen','Bob',30,'healthy',1)").lastrowid)
    store.commit()
    store.close()

    out_dir = tmp_path / "shared_out"
    p_a = [InterviewPrompt("q1", "Question A?")]
    p_b = [InterviewPrompt("q2", "Question B?")]
    r1 = asyncio.run(run_sidecar_interview(db_path, [a1], p_a, output_dir=out_dir, config={"llm": {"provider": "mock"}}))
    r2 = asyncio.run(run_sidecar_interview(db_path, [a2], p_a, output_dir=out_dir, config={"llm": {"provider": "mock"}}))
    r3 = asyncio.run(run_sidecar_interview(db_path, [a1], p_b, output_dir=out_dir, config={"llm": {"provider": "mock"}}))
    assert len({r1["run_id"], r2["run_id"], r3["run_id"]}) == 3

    # Re-running the exact same interview into the same output_dir fails fast BEFORE invoking responders.
    calls = {"n": 0}

    def _counting_responder(_req):
        calls["n"] += 1
        return "should not run"

    with pytest.raises(FileExistsError):
        asyncio.run(
            run_sidecar_interview(
                db_path, [a1], p_a, output_dir=out_dir, config={"llm": {"provider": "mock"}},
                responder=_counting_responder,
            )
        )
    assert calls["n"] == 0

    # Non-finite score from responder must normalize to None without breaking allow_nan=False JSONL.
    r_nan = asyncio.run(
        run_sidecar_interview(
            db_path,
            [a1],
            p_a,
            output_dir=tmp_path / "nan_out",
            config={"llm": {"provider": "mock"}},
            responder=lambda _req: {"text": "ambiguous", "score": float("nan")},
        )
    )
    rows = [json.loads(line) for line in Path(r_nan["jsonl_path"]).read_text(encoding="utf-8").splitlines() if line]
    assert len(rows) == 1 and rows[0]["parsed_score"] is None
