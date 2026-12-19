# free signals: https://194-242-56-10.sslip.io/m/gh
"""Regression tests for PR #196 P1/P2 and CodeRabbit review findings."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest

from arena.civilization_cli import _validate_transport_url
from engine.actions import ActionExecutor
from engine.ledger import SYS_EXTERNAL
from engine.store import Store
from research.export_bundle import export_bundle
from research.living_civ_lab import run_lab_study, verify_lab_capsule
from run_config import load_config
from server.app import create_app
from world.bootstrap import open_run


def _grant_cash(e: Any, tick: int, account_id: int, cents: int) -> None:
    acct = e.store.query_one("SELECT currency_code FROM accounts WHERE id=?", (account_id,))
    assert acct is not None
    ext = e.ledger.ensure_system_account(SYS_EXTERNAL, currency_code=str(acct["currency_code"]))
    e.ledger.transfer(tick, ext, account_id, cents, kind="test_grant", memo="pr196-regression")


def _make_small_founding_world(tmp_path: Path, *, seed: int = 7101, citizens: int = 32):
    cfg = copy.deepcopy(load_config("runs/founding-town.yaml"))
    cfg["seed"] = seed
    cfg["population"]["size"] = citizens
    cfg["checkpoint_every"] = 0
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "passports.db")
    store, world, run_id = open_run(cfg, None, None, data_dir=tmp_path)
    db_path = tmp_path / f"{run_id}.db"
    return store, world, cfg, db_path


def test_scholarship_withdrawal_returns_to_fund_enforces_student_cap_and_settles_on_close(tmp_path):
    """Covers PRRT_kwDOTUPgv87GmEtY (engine/education.py:278) and engine/education.py:517."""
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=7102)
    try:
        e = world.economy
        ex = ActionExecutor(e)
        region_id = e.regions.primary_region_id()
        assert region_id is not None

        firm = store.query_one(
            "SELECT f.* FROM firms f JOIN agents a ON a.id=f.founder_agent_id "
            "WHERE f.region_id=? AND f.status IN ('private','listed') AND a.alive=1 "
            "AND NOT EXISTS(SELECT 1 FROM education_schools s WHERE s.firm_id=f.id) "
            "ORDER BY f.id LIMIT 1",
            (region_id,),
        )
        assert firm is not None
        founder_id = int(firm["founder_agent_id"])
        _grant_cash(e, 1, int(firm["account_id"]), 500_000)

        uni = ex.execute_action(
            1,
            founder_id,
            {
                "type": "found_university",
                "firm_id": int(firm["id"]),
                "major": "law",
                "school_key": "foundersburg-law-reg",
                "seats": 8,
                "fee_per_session_cents": 2_000,
                "session_minutes": 60,
                "required_minutes": 120,
                "duration_ticks": 30,
                "request_key": "law-reg-1",
            },
        )
        assert uni["ok"], uni
        program_id = int(uni["program_id"])
        school_id = int(uni["school_id"])

        donor = store.query_one(
            "SELECT id, checking_account_id FROM agents WHERE alive=1 AND kind='citizen' AND id<>? ORDER BY id LIMIT 1",
            (founder_id,),
        )
        assert donor is not None
        donor_acct = int(donor["checking_account_id"])
        _grant_cash(e, 1, donor_acct, 50_000)
        donor_before = e.ledger.balance(donor_acct)

        sch = ex.execute_action(
            1,
            int(donor["id"]),
            {
                "type": "fund_scholarship",
                "program_id": program_id,
                "grant_per_student_cents": 4_000,
                "total_endowment_cents": 20_000,
                "request_key": "sch-reg-1",
            },
        )
        assert sch["ok"], sch
        sch_id = int(sch["scholarship_id"])
        assert e.ledger.balance(donor_acct) == donor_before - 20_000

        student = store.query_one(
            "SELECT id, checking_account_id FROM agents "
            "WHERE alive=1 AND kind='citizen' AND age>=18 AND region_id=? AND id NOT IN (?,?) ORDER BY id LIMIT 1",
            (region_id, founder_id, int(donor["id"])),
        )
        assert student is not None
        student_id = int(student["id"])
        student_acct = int(student["checking_account_id"])
        cur_bal = e.ledger.balance(student_acct)
        if cur_bal > 0:
            ext = e.ledger.ensure_system_account(SYS_EXTERNAL, currency_code="NSD")
            e.ledger.transfer(1, student_acct, ext, cur_bal, kind="test_drain")
        assert e.ledger.balance(student_acct) == 0

        # 1) Full-tuition scholarship enrollment -> withdraw BEFORE any class:
        #    payer must receive $0 cash; full 4,000 cents must return to scholarship endowment.
        enr1 = ex.execute_action(
            1,
            student_id,
            {
                "type": "enroll_education",
                "student_id": student_id,
                "program_id": program_id,
                "request_key": "enr-withdraw-0",
            },
        )
        assert enr1["ok"], enr1
        assert enr1["scholarship_cents"] == 4_000
        assert store.scalar("SELECT remaining_cents FROM education_scholarships WHERE id=?", (sch_id,)) == 16_000

        wd1 = e.education.withdraw(1, student_id, int(enr1["enrollment_id"]))
        assert wd1["ok"], wd1
        assert e.ledger.balance(student_acct) == 0, "withdrawing student must never receive scholarship funds as cash"
        assert store.scalar("SELECT remaining_cents FROM education_scholarships WHERE id=?", (sch_id,)) == 20_000
        award1 = store.query_one(
            "SELECT * FROM education_scholarship_awards WHERE enrollment_id=?",
            (int(enr1["enrollment_id"]),),
        )
        assert award1 is not None and int(award1["granted_cents"]) == 4_000 and int(award1["returned_cents"]) == 4_000
        e.education.check_invariants()

        # 2) Re-enroll, attend 1 paid session (2,000 cents earned), then withdraw:
        #    2,000 cents unearned returns to fund; 2,000 cents net grant remains recorded against student cap!
        enr2 = ex.execute_action(
            1,
            student_id,
            {
                "type": "enroll_education",
                "student_id": student_id,
                "program_id": program_id,
                "request_key": "enr-partial-1",
            },
        )
        assert enr2["ok"], enr2
        assert enr2["scholarship_cents"] == 4_000

        # Hire a qualified teacher at the university firm and deliver 1 session on tick 2.
        teacher = store.query_one(
            "SELECT id FROM agents WHERE alive=1 AND kind='citizen' AND age>=18 AND region_id=? "
            "AND id NOT IN (?,?,?) ORDER BY id LIMIT 1",
            (region_id, founder_id, int(donor["id"]), student_id),
        )
        assert teacher is not None
        teacher_id = int(teacher["id"])
        award = e.cognition.award_xp(1, teacher_id, "law", 100, "test-teacher-xp", announce=False)
        assert award["ok"], award
        t_job = e.labor.post_job(2, int(firm["id"]), "teacher", 10_000)
        t_app = e.labor.apply_job(2, teacher_id, t_job)
        assert e.labor.hire(2, t_app)
        emp = store.query_one(
            "SELECT id FROM employments WHERE agent_id=? AND firm_id=? AND status='active' ORDER BY id DESC LIMIT 1",
            (teacher_id, int(firm["id"])),
        )
        assert emp is not None
        e.daily_time.prepare_day(2)
        e.daily_time._allocate(2, teacher_id, "teach-reg-2", "employment", 60, "employment", int(emp["id"]))
        tp = ex.execute_action(
            1,
            student_id,
            {
                "type": "set_education_time_plan",
                "work_minutes": 0,
                "care_minutes": 0,
                "study_minutes": 60,
                "request_key": "study-plan-reg-2",
            },
        )
        assert tp["ok"], tp
        e.education.settle_day(2)

        enr2_row = store.query_one("SELECT * FROM education_enrollments WHERE id=?", (int(enr2["enrollment_id"]),))
        assert enr2_row is not None and int(enr2_row["paid_cents"]) == 2_000

        wd2 = e.education.withdraw(2, student_id, int(enr2["enrollment_id"]))
        assert wd2["ok"], wd2
        assert e.ledger.balance(student_acct) == 0
        assert store.scalar("SELECT remaining_cents FROM education_scholarships WHERE id=?", (sch_id,)) == 18_000
        e.education.check_invariants()

        # 3) Student re-applies under a new key: prior net grant (2,000) reduces per-student cap to 2,000!
        #    With $0 cash and 4,000 tuition, application MUST be refused.
        enr3_refused = ex.execute_action(
            2,
            student_id,
            {
                "type": "enroll_education",
                "student_id": student_id,
                "program_id": program_id,
                "request_key": "enr-cap-refused",
            },
        )
        assert not enr3_refused["ok"]
        assert enr3_refused["reason"] == "payer_funding_unavailable"

        # Giving the student 2,000 cash allows enrolling with ONLY the remaining 2,000 scholarship cap + 2,000 cash.
        _grant_cash(e, 2, student_acct, 2_000)
        enr3_ok = ex.execute_action(
            2,
            student_id,
            {
                "type": "enroll_education",
                "student_id": student_id,
                "program_id": program_id,
                "request_key": "enr-cap-ok",
            },
        )
        assert enr3_ok["ok"], enr3_ok
        assert enr3_ok["scholarship_cents"] == 2_000
        assert e.ledger.balance(student_acct) == 0
        assert store.scalar("SELECT remaining_cents FROM education_scholarships WHERE id=?", (sch_id,)) == 16_000
        e.education.check_invariants()

        # 4) Close school -> unearned enrollment grant (2,000) returns to fund, student gets their own 2,000 cash back,
        #    and ALL 18,000 unused endowment cents settle back to the donor (status='closed', balance=0)!
        closed = e.education.close_school(3, founder_id, school_id)
        assert closed["ok"], closed
        assert e.ledger.balance(student_acct) == 2_000
        assert e.ledger.balance(donor_acct) == donor_before - 2_000  # only the 2,000 actually earned in session 1!
        sch_row = store.query_one("SELECT * FROM education_scholarships WHERE id=?", (sch_id,))
        assert sch_row is not None and sch_row["status"] == "closed" and int(sch_row["remaining_cents"]) == 0
        assert e.ledger.balance(int(sch_row["endowment_account_id"])) == 0
        e.education.check_invariants()
        ok, diag = e.ledger.reconcile()
        assert ok, diag
    finally:
        world.close()


def test_hosted_safe_hides_living_civ_routes_and_life_plan_rejects_active_tick(tmp_path):
    """Covers P1 #1 (server/living_civ_api.py hosted_safe) and server/external_api.py:806."""
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=7103)
    try:
        hosted_app = create_app(world, hosted_safe=True)
        hosted_client = TestClient(hosted_app)
        assert hosted_client.get("/api/v2/civilization/overview").status_code == 404
        assert hosted_client.get("/api/v2/civilization/pulse").status_code == 404
        assert hosted_client.get("/api/v2/civilization/citizen/1").status_code == 404

        local_app = create_app(world, hosted_safe=False)
        local_client = TestClient(local_app)
        assert local_client.get("/api/v2/civilization/overview").status_code == 200
        assert local_client.get("/api/v2/civilization/citizen/0").status_code == 404
        assert local_client.get("/api/v2/civilization/citizen/99999999999999999999999").status_code == 404

        # Invite + join an external citizen, then verify LifePlan PUT returns 409 while active_tick is set.
        inv = local_client.post("/api/v2/local/invites", json={"label": "reg", "max_uses": 1})
        assert inv.status_code == 201, inv.text
        code = inv.json()["invite_code"]
        joined = local_client.post(
            "/api/v2/public/join-with-invite",
            json={"invite_code": code, "handle": "reg_agent_1", "display_name": "Reg Agent"},
        )
        assert joined.status_code == 201, joined.text
        token = joined.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Second redemption of max_uses=1 invite must fail atomically.
        second = local_client.post(
            "/api/v2/public/join-with-invite",
            json={"invite_code": code, "handle": "reg_agent_2", "display_name": "Reg Agent 2"},
        )
        assert second.status_code in (400, 403, 409)

        # Step one tick so the external agent is admitted as a living citizen actor.
        import asyncio
        asyncio.run(world.step())

        # Simulate active tick in progress -> LifePlan mutation MUST fail closed with 409.
        store.execute("UPDATE run_meta SET active_tick=5 WHERE id=1")
        try:
            r_busy = local_client.put(
                "/api/v2/agent/life-plan",
                headers=headers,
                json={"career_goal": "entrepreneur", "shopping_budget_cents": 2000},
            )
            assert r_busy.status_code == 409, r_busy.text
        finally:
            store.execute("UPDATE run_meta SET active_tick=NULL WHERE id=1")

        r_ok = local_client.put(
            "/api/v2/agent/life-plan",
            headers=headers,
            json={"career_goal": "entrepreneur", "shopping_budget_cents": 2000},
        )
        assert r_ok.status_code == 200, r_ok.text

        # Rate limit on join-with-invite: >20 attempts in 60s must return 429.
        statuses = []
        for idx in range(25):
            r = local_client.post(
                "/api/v2/public/join-with-invite",
                json={"invite_code": "INVALID-CODE", "handle": f"spam_{idx}", "display_name": "Spam"},
            )
            statuses.append(r.status_code)
        assert 429 in statuses
    finally:
        world.close()


def test_habit_compiler_filters_credentials_checks_multiple_sellers_and_skips_unpriced_stocks(tmp_path):
    """Covers P2 #3, P2 #4, and CodeRabbit Major #11 (engine/life_plan.py)."""
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=7104)
    try:
        e = world.economy
        region_id = e.regions.primary_region_id()
        assert region_id is not None

        citizen = store.query_one(
            "SELECT id, checking_account_id FROM agents WHERE alive=1 AND kind='citizen' AND age>=18 "
            "AND region_id=? ORDER BY id LIMIT 1",
            (region_id,),
        )
        assert citizen is not None
        aid = int(citizen["id"])
        acct = int(citizen["checking_account_id"])
        # Ensure citizen is unemployed with moderate cash.
        store.execute("UPDATE employments SET status='ended', end_tick=1 WHERE agent_id=?", (aid,))
        bal = e.ledger.balance(acct)
        if bal > 5_000:
            ext = e.ledger.ensure_system_account(SYS_EXTERNAL, currency_code="NSD")
            e.ledger.transfer(1, acct, ext, bal - 5_000, kind="test_trim")
        elif bal < 5_000:
            _grant_cash(e, 1, acct, 5_000 - bal)

        firm = store.query_one(
            "SELECT id, account_id FROM firms WHERE region_id=? AND status IN ('private','listed') ORDER BY id LIMIT 1",
            (region_id,),
        )
        assert firm is not None
        # Close existing open jobs so we control the exact vacancy set.
        store.execute("UPDATE jobs SET status='closed'")
        # Post a high-wage job requiring skill level 5 (citizen does not qualify) and an eligible lower-wage job.
        hi_job = e.education.post_qualified_job(
            1,
            {
                "firm_id": int(firm["id"]),
                "title": "chief_surgeon",
                "wage": 90_000,
                "skill_key": "law",
                "min_level": 5,
            },
        )
        lo_job = e.labor.post_job(1, int(firm["id"]), "clerk", 8_000)

        # Ensure listed firm exists with NO executed trades -> stock habit MUST NOT invent a $10 order.
        store.execute("UPDATE firms SET status='listed' WHERE id=?", (int(firm["id"]),))
        store.execute("DELETE FROM trades")

        e.life_plans.upsert(
            1,
            aid,
            {
                "career_goal": "steady_work",
                "savings_target_bps": 1000,
                "invest_risk_tolerance": 0.9,
                "shopping_budget_cents": 1500,
                "autopilot_enabled": True,
            },
        )
        actions = e.life_plans.compile_habit_actions(aid, 2, max_actions=5)
        apply_actions = [a for a in actions if a["type"] == "apply_job"]
        assert apply_actions and apply_actions[0]["job_id"] == lo_job
        assert hi_job not in {a["job_id"] for a in apply_actions}
        assert not [a for a in actions if a["type"] == "place_order"], "must not place order without observed price"
    finally:
        world.close()


def test_export_bundle_defaults_to_hash_contract_v16_and_lab_verifier_security(tmp_path):
    """Covers research/export_bundle.py:200, research/living_civ_lab.py symlink/inventory/path-traversal & insurer."""
    store, world, _cfg, _db_path = _make_small_founding_world(tmp_path, seed=7105)
    try:
        out_dir = tmp_path / "export_out"
        bundle_dir = export_bundle(store, out_dir)
        bundle_manifest = json.loads((Path(bundle_dir) / "manifest.json").read_text(encoding="utf-8"))
        assert bundle_manifest["contract_id"] == "hash-contract-v16"
    finally:
        world.close()

    # Symlink output_dir must be rejected BEFORE overwriting its target.
    real_target = tmp_path / "real_target"
    real_target.mkdir()
    sentinel = real_target / "keep.txt"
    sentinel.write_text("safe", encoding="utf-8")
    link_dir = tmp_path / "symlink_out"
    link_dir.symlink_to(real_target)
    with pytest.raises(ValueError, match="symlink"):
        run_lab_study(
            "cognitive-stratification",
            seeds=1,
            ticks=4,
            citizens=30,
            output_dir=link_dir,
            overwrite=True,
        )
    assert sentinel.is_file(), "symlink target must remain intact"

    # Run healthcare-pandemic-fork briefly and verify Aegis Mutual (sector='insurance') + strict verifier checks.
    capsule = tmp_path / "hc.world-lab"
    run_lab_study(
        "healthcare-pandemic-fork",
        seeds=1,
        base_seed=7110,
        ticks=4,
        citizens=30,
        output_dir=capsule,
        overwrite=True,
    )
    ver = verify_lab_capsule(capsule)
    assert ver["ok"], ver

    # Verify treatment policies are backed by sector='insurance' (Aegis Mutual).
    manifest = json.loads((capsule / "capsule-manifest.json").read_text(encoding="utf-8"))
    treatment_run = next(r for r in manifest["runs"] if r["arm"] == "public_health_treatment")
    ro_store = Store(str(capsule / treatment_run["db_path"]))
    try:
        sectors = {
            str(r["sector"])
            for r in ro_store.query(
                "SELECT DISTINCT f.sector FROM insurance_policies p JOIN firms f ON f.id=p.insurer_firm_id "
                "WHERE p.status='active'"
            )
        }
        assert "insurance" in sectors
    finally:
        ro_store.close()

    # Empty inventory must fail closed.
    bad_empty = tmp_path / "empty_cap"
    bad_empty.mkdir()
    (bad_empty / "capsule-manifest.json").write_text(
        json.dumps({"schema": manifest["schema"], "hash_contract_id": "hash-contract-v16"}),
        encoding="utf-8",
    )
    ver_empty = verify_lab_capsule(bad_empty)
    assert not ver_empty["ok"]
    assert ver_empty["errors"]

    # Path traversal in runs[].db_path must be rejected before opening SQLite.
    bad_trav = tmp_path / "trav_cap"
    bad_trav.mkdir()
    (bad_trav / "capsule-manifest.json").write_text(
        json.dumps(
            {
                "schema": manifest["schema"],
                "hash_contract_id": "hash-contract-v16",
                "artifacts_sha256": {},
                "runs": [{"db_path": "../hc.world-lab/" + treatment_run["db_path"]}],
                "panels": {},
            }
        ),
        encoding="utf-8",
    )
    ver_trav = verify_lab_capsule(bad_trav)
    assert not ver_trav["ok"]
    assert any("path escape" in err for err in ver_trav["errors"])


def test_cli_lazy_lab_import_and_transport_url_validation():
    """Covers arena/lab_cli.py lazy DuckDB import and arena/civilization_cli.py CWE-319 URL check."""
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, arena.lab_cli; assert 'duckdb' not in sys.modules and 'research.living_civ_lab' not in sys.modules",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    assert _validate_transport_url("https://city.manyworld.ai")[0] is True
    assert _validate_transport_url("http://127.0.0.1:8000")[0] is True
    assert _validate_transport_url("http://localhost:8000")[0] is True
    ok_remote, err_remote = _validate_transport_url("http://city.manyworld.ai:8000")
    assert ok_remote is False and "cleartext HTTP" in err_remote
    assert _validate_transport_url("http://city.manyworld.ai:8000", allow_insecure_http=True)[0] is True


def test_pre_s29_action_and_primary_region_gating(tmp_path):
    """Covers engine/actions.py:93 and engine/regions.py:107 historical preservation."""
    cfg = copy.deepcopy(load_config("runs/base.yaml"))
    cfg["engine_semantics_version"] = 28
    cfg["seed"] = 99
    store, world, _run_id = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        e = world.economy
        ex = ActionExecutor(e)
        citizen = store.query_one("SELECT id FROM agents WHERE alive=1 AND kind='citizen' ORDER BY id LIMIT 1")
        assert citizen is not None
        res = ex.execute_action(
            1,
            int(citizen["id"]),
            {
                "type": "charter_city",
                "name": "Legacy",
                "region_key": "legacy",
                "specialization": "general",
                "request_key": "legacy-1",
            },
        )
        assert not res["ok"]
        # Pre-S29 unknown actions must record a rejected proposal row (preserving historical audit log).
        prop = store.query_one(
            "SELECT validation_status, action_type FROM action_proposals WHERE actor_id=? AND action_type='charter_city'",
            (int(citizen["id"]),),
        )
        assert prop is not None and prop["validation_status"] == "rejected"

        # Pre-S29 primary_region_id() returns None when no 'northstar' region exists.
        store.execute("UPDATE regions SET region_key='harbor' WHERE region_key='northstar'")
        assert e.regions.primary_region_id() is None
    finally:
        world.close()


def test_lod_partition_keeps_civic_appointments_and_salient_wakes_strategic(tmp_path):
    """Covers agents/runtime.py:477 (required civic appointment & scheduler salience sets)."""
    import asyncio

    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=7106)
    try:
        e = world.economy
        citizen = store.query_one(
            "SELECT * FROM agents WHERE alive=1 AND kind='citizen' AND age>=18 ORDER BY id LIMIT 1"
        )
        assert citizen is not None
        aid = int(citizen["id"])
        # Give citizen a freshly reviewed LifePlan so they would normally be classified as routine_habit.
        e.life_plans.upsert(
            1,
            aid,
            {"career_goal": "steady_work", "autopilot_enabled": True, "review_interval_ticks": 30},
        )
        # Routine quiet wake -> habit.
        salient_quiet, reason_quiet = e.life_plans.is_salient_wake(citizen, 2)
        assert not salient_quiet and reason_quiet == "routine_habit"

        # High-importance observation memory -> scheduler._wake_state flags event_triggered -> strategic!
        world.runtime.mem.observe(aid, 2, "Urgent civic shock", importance=3.5)
        wake_state = world.runtime.scheduler._wake_state(2)
        assert aid in wake_state["event_triggered"]
        salient_obs, reason_obs = e.life_plans.is_salient_wake(
            citizen,
            2,
            event_triggered_ids=wake_state["event_triggered"],
            unpriced_holder_ids=wake_state["unpriced_holders"],
        )
        assert salient_obs and reason_obs == "salient_observation"

        # Verify decide_all actually runs strategic path (not life_plan_habit) for this citizen.
        decisions = asyncio.run(world.runtime.decide_all(2))
        dec = next((d for d in decisions if int(d["agent_id"]) == aid), None)
        assert dec is not None
        assert dec["purpose"] != "life_plan_habit"
    finally:
        world.close()


def test_multiverse_health_override_supersedes_inherited_policy_and_persists_on_reopen(tmp_path):
    """Covers PRRT_kwDOTUPgv87GmEt4 (world/multiverse.py:55): fork health override beats inherited rule across reopen."""
    import asyncio
    from world.multiverse import fork_branch

    cfg = copy.deepcopy(load_config("runs/founding-town.yaml"))
    cfg["seed"] = 7107
    cfg["population"]["size"] = 32
    cfg["checkpoint_every"] = 2
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "passports.db")
    store, world, _run_id = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        # Enact an inherited active healthcare_coverage_bps policy rule at 2000 bps on parent.
        store.insert(
            "policy_rules",
            bill_id=None,
            rule_key="healthcare_coverage_bps",
            value_json="2000",
            enacted_tick=1,
            effective_tick=1,
            status="active",
        )
        world.economy.politics.rehydrate_active_policies()
        assert world.economy.lifecycle.h["coverage_bps"] == 2000
        store.commit()

        for _ in range(2):
            asyncio.run(world.step())

        res = fork_branch(
            store,
            fork_tick=2,
            policy_overrides={"health": {"coverage_bps": 9500, "premium_cents": 1200}},
            label="Universal Override Test",
            advance_ticks=0,
        )
        branch_id = str(res["run_id"])
    finally:
        world.close()

    # Reopen the published child branch and verify 9500 bps persists and governs new policies.
    re_store, re_world, _ = open_run(cfg, branch_id, None, data_dir=tmp_path)
    try:
        assert re_world.economy.lifecycle.h["coverage_bps"] == 9500
        assert re_world.economy.lifecycle.h["premium_cents"] == 1200
        inherited = re_store.query_one(
            "SELECT status FROM policy_rules WHERE rule_key='healthcare_coverage_bps' AND effective_tick<=2"
        )
        assert inherited is not None and inherited["status"] == "superseded"

        # Uninsured citizen buys a new policy -> must receive 9500 bps coverage, not 2000!
        insurer = re_store.query_one(
            "SELECT id FROM firms WHERE sector='insurance' AND status<>'bankrupt' ORDER BY id LIMIT 1"
        )
        buyer = re_store.query_one(
            "SELECT a.id, a.checking_account_id FROM agents a "
            "WHERE a.kind='citizen' AND a.alive=1 AND a.age>=18 "
            "AND NOT EXISTS(SELECT 1 FROM insurance_policies p WHERE p.agent_id=a.id AND p.status='active') "
            "ORDER BY a.id LIMIT 1"
        )
        assert insurer is not None and buyer is not None
        _grant_cash(re_world.economy, 3, int(buyer["checking_account_id"]), 50_000)
        ex = ActionExecutor(re_world.economy)
        bought = ex.execute_action(
            3,
            int(buyer["id"]),
            {"type": "buy_insurance", "insurer_firm_id": int(insurer["id"])},
        )
        assert bought["ok"], bought
        pol = re_store.query_one(
            "SELECT coverage_bps FROM insurance_policies WHERE agent_id=? AND status='active' ORDER BY id DESC LIMIT 1",
            (int(buyer["id"]),),
        )
        assert pol is not None and int(pol["coverage_bps"]) == 9500
    finally:
        re_world.close()


def test_politics_prunes_unconsumed_rules_and_defers_seat_handoff_during_open_ballot(tmp_path):
    """Covers PRRT_kwDOTUPgv87GmFJ9 (politics.py:33) and PRRT_kwDOTUPgv87GmFKA (politics.py:558)."""
    store, world, _cfg, _ = _make_small_founding_world(tmp_path, seed=7108)
    try:
        e = world.economy
        ex = ActionExecutor(e)
        e.politics.initialize(0)
        citizen = store.query_one(
            "SELECT id FROM agents WHERE kind='citizen' AND alive=1 AND age>=18 ORDER BY id LIMIT 1"
        )
        assert citizen is not None
        cid = int(citizen["id"])

        # Enter office on a tick without an open recorded ballot.
        office = ex.execute_action(1, cid, {"type": "run_for_office", "chamber": "house"})
        assert office["ok"], office

        # Pruned unconsumed rules must be rejected for both promises and bills.
        for bad_rule in (
            "public_hospital_subsidy_cents",
            "university_scholarship_grant_cents",
            "urban_zoning_ring_bonus",
            "wealth_tax_bps",
        ):
            bad_prom = ex.execute_action(
                1,
                cid,
                {
                    "type": "make_campaign_promise",
                    "target_rule": bad_rule,
                    "direction": "increase",
                    "summary": f"Test unsupported rule {bad_rule}",
                },
            )
            assert not bad_prom["ok"] and "unsupported target_rule" in str(bad_prom.get("reason", "")), (
                f"{bad_rule} should fail with unsupported target_rule, got {bad_prom}"
            )
            bad_bill = ex.execute_action(
                1,
                cid,
                {
                    "type": "sponsor_bill",
                    "title": f"Bad {bad_rule}",
                    "topic": "civic",
                    "summary": "Unwired rule",
                    "policy_changes": {bad_rule: 100},
                },
            )
            assert not bad_bill["ok"], f"bill with {bad_rule} should be rejected"

        # First-policy baseline evaluation (PRRT_kwDOTUPgv87GnReO):
        # 1) Coverage configured at 8000 -> bill reducing to 7000 is NOT an increase (yes vote breaks increase promise).
        e.lifecycle.h["coverage_bps"] = 8000
        p_inc = ex.execute_action(
            1,
            cid,
            {
                "type": "make_campaign_promise",
                "target_rule": "healthcare_coverage_bps",
                "direction": "increase",
                "summary": "Increase healthcare coverage above baseline.",
            },
        )
        assert p_inc["ok"], p_inc
        b_cut_cov = ex.execute_action(
            1,
            cid,
            {
                "type": "sponsor_bill",
                "title": "Cut Healthcare Coverage Act",
                "topic": "health",
                "summary": "Reduce coverage from 8000 to 7000 bps.",
                "policy_changes": {"healthcare_coverage_bps": 7000},
            },
        )
        assert b_cut_cov["ok"], b_cut_cov
        store.update("bills", int(b_cut_cov["bill_id"]), status="floor_house")
        assert ex.execute_action(1, cid, {"type": "cast_legislative_vote", "bill_id": int(b_cut_cov["bill_id"]), "vote": "yes"})["ok"]
        assert store.scalar("SELECT status FROM political_promises WHERE id=?", (int(p_inc["promise_id"]),)) == "broken"

        # 2) Charter cost configured at 250000 -> decrease promise without target_value; yes vote on 180000 is kept!
        e.regions.city_charter_cost_cents = 250_000
        p_dec = ex.execute_action(
            1,
            cid,
            {
                "type": "make_campaign_promise",
                "target_rule": "city_charter_cost_cents",
                "direction": "decrease",
                "summary": "Lower city charter cost below baseline.",
            },
        )
        assert p_dec["ok"], p_dec
        b_cut_charter = ex.execute_action(
            1,
            cid,
            {
                "type": "sponsor_bill",
                "title": "Lower Charter Fee Act",
                "topic": "civic",
                "summary": "Lower charter fee to 180000 cents.",
                "policy_changes": {"city_charter_cost_cents": 180_000},
            },
        )
        assert b_cut_charter["ok"], b_cut_charter
        store.update("bills", int(b_cut_charter["bill_id"]), status="floor_house")
        assert ex.execute_action(1, cid, {"type": "cast_legislative_vote", "bill_id": int(b_cut_charter["bill_id"]), "vote": "yes"})["ok"]
        assert store.scalar("SELECT status FROM political_promises WHERE id=?", (int(p_dec["promise_id"]),)) == "kept"

        # Simulate an active recorded House ballot on tick 2 -> seat handoff in House must be deferred!
        citizen2 = store.query_one(
            "SELECT id FROM agents WHERE kind='citizen' AND alive=1 AND age>=18 AND id<>? ORDER BY id LIMIT 1",
            (cid,),
        )
        assert citizen2 is not None
        cid2 = int(citizen2["id"])
        e.ballots.enabled = True
        e.ballots.activation_tick = 1
        e.politics.ballots = e.ballots
        store.log_event(
            2,
            "ballot_opened",
            {
                "contract": "recorded-voting-v1",
                "key": "bill_1_1_house",
                "opened_tick": 2,
                "closes_tick": 2,
                "electorate": [cid],
                "choices": {"yes": {"meaning": "yes"}, "no": {"meaning": "no"}},
                "bill_id": 1,
                "version": 1,
                "stage": "house",
            },
            phase="NIGHT_CLOSE",
        )
        blocked = ex.execute_action(2, cid2, {"type": "run_for_office", "chamber": "house"})
        assert not blocked["ok"] and "ballot is open" in str(blocked.get("reason", ""))

        # Unaffected chamber (senate) still allows seat entry, and closing the ballot unblocks house.
        store.log_event(
            2,
            "ballot_closed",
            {"contract": "recorded-voting-v1", "key": "bill_1_1_house", "status": "passed"},
            phase="FINALIZE",
        )
        unblocked = ex.execute_action(2, cid2, {"type": "run_for_office", "chamber": "house"})
        assert unblocked["ok"], unblocked
    finally:
        world.close()


def test_lab_uncapped_panels_matched_multicity_endowment_and_fixed_itt_cohort(tmp_path):
    """Covers PRRT_kwDOTUPgv87GmGN9 (panels), PRRT_kwDOTUPgv87GmFsQ (parity), PRRT_kwDOTUPgv87GmGOD (ITT)."""
    from server.living_civ_api import build_civilization_overview, build_civilization_pulse

    # 1. Verify dashboard defaults stay capped (30/25/20) while research callers (None) get full population.
    store, world, _cfg, _ = _make_small_founding_world(tmp_path / "cap_world", seed=7109)
    try:
        e = world.economy
        region_id = e.regions.primary_region_id()
        existing_firms = int(store.scalar("SELECT COUNT(*) FROM firms WHERE status IN ('listed','private')", default=0))
        needed_firms = max(0, 33 - existing_firms)
        for i in range(needed_firms):
            acct = e.ledger.create_account("firm", None, "checking", label=f"extra-firm-{i}", currency_code="NSD")
            fid = store.insert(
                "firms",
                name=f"Extra Corp {i}",
                sector="services",
                status="private",
                account_id=acct,
                region_id=region_id,
                currency_code="NSD",
                shares_outstanding=100,
                inventory=0,
            )
            store.execute("UPDATE accounts SET owner_id=? WHERE id=?", (fid, acct))
        for i in range(28):
            store.insert(
                "news_articles",
                tick=1,
                outlet_id=1,
                outlet_name="Foundersburg Chronicle",
                headline=f"Article {i}",
                body="Verified civic update.",
                tone="neutral",
                source_event_ids="[]",
                slant_tags="[]",
            )
        for i in range(23):
            store.insert(
                "legal_matters",
                matter_type="civil_claim",
                claim_type="contract_breach",
                status="filed",
                venue="civil",
                filed_tick=1,
                response_due_tick=5,
                claimant_type="agent",
                claimant_id=1,
                respondent_type="agent",
                respondent_id=2,
                requested_remedy_json="{}",
            )
        ov_capped = build_civilization_overview(world)
        ov_full = build_civilization_overview(world, firm_limit=None, include_deceased=True)
        assert len(ov_capped["stock_market"]) == 30
        assert len(ov_full["stock_market"]) >= 33

        pu_capped = build_civilization_pulse(world)
        pu_full = build_civilization_pulse(world, article_limit=None, trial_limit=None)
        assert len(pu_capped["articles"]) == 25 and len(pu_capped["trials"]) == 20
        assert len(pu_full["articles"]) >= 28 and len(pu_full["trials"]) >= 23
    finally:
        world.close()

    # 2. Verify multi-city-emergence grants identical matched 700,000-cent endowment in BOTH arms.
    mc_cap = tmp_path / "mc.world-lab"
    mc_res = run_lab_study(
        "multi-city-emergence",
        seeds=1,
        base_seed=7120,
        ticks=4,
        citizens=30,
        output_dir=mc_cap,
        overwrite=True,
    )
    assert verify_lab_capsule(mc_cap)["ok"]
    mc_manifest = json.loads((mc_cap / "capsule-manifest.json").read_text(encoding="utf-8"))
    endow_by_arm = {}
    for run in mc_manifest["runs"]:
        s = Store(str(mc_cap / run["db_path"]))
        try:
            total = int(
                s.scalar(
                    "SELECT COALESCE(SUM(le.delta_cents), 0) FROM ledger_entries le "
                    "JOIN transactions t ON t.id=le.txn_id "
                    "WHERE t.kind='lab_endowment' AND le.delta_cents>0",
                    default=0,
                )
            )
            endow_by_arm[run["arm"]] = total
        finally:
            s.close()
    assert endow_by_arm == {"single_city_control": 700_000, "multi_city_corridor": 700_000}

    # 3. Verify cognitive-stratification records fixed-cohort ITT & survivors-only separately with in_initial_cohort.
    from research.living_civ_lab import _extract_run_rows
    import statistics as _stats

    itt_store, itt_world, _itt_cfg, _ = _make_small_founding_world(tmp_path / "itt_ctrl", seed=7131)
    try:
        # Build explicit genesis roster: 2 premium + 2 local initial citizens, plus 1 post-genesis rich arrival.
        cits = itt_store.query(
            "SELECT id, checking_account_id, savings_account_id, region_id FROM agents "
            "WHERE kind='citizen' AND alive=1 ORDER BY id LIMIT 4"
        )
        assert len(cits) == 4
        p1, p2, l1, l2 = [int(r["id"]) for r in cits]
        assigned = {p1: "premium", p2: "premium", l1: "local", l2: "local"}
        # Zero out all 4 citizens' balances first, then set controlled balances:
        # p1 (alive)=200_000, p2 (deceased)=0 (after death), l1 (alive)=100_000, l2 (alive)=100_000.
        ext = itt_world.economy.ledger.ensure_system_account(SYS_EXTERNAL, currency_code="NSD")
        itt_store.execute("DELETE FROM shares WHERE holder_type='agent'")
        for row, target_cash in zip(cits, (200_000, 0, 100_000, 100_000)):
            for col in ("checking_account_id", "savings_account_id"):
                acct_id = int(row[col])
                bal = itt_world.economy.ledger.balance(acct_id)
                if bal > 0:
                    itt_world.economy.ledger.transfer(1, acct_id, ext, bal, kind="test_zero")
            if target_cash > 0:
                _grant_cash(itt_world.economy, 1, int(row["checking_account_id"]), target_cash)
        itt_store.update("agents", p2, alive=0, died_tick=2)

        # Insert a post-genesis arrival (arrived_tick=2) with huge wealth; MUST be excluded from initial cohort!
        arr_chk = itt_world.economy.ledger.create_account("agent", None, "checking", label="arr-chk", currency_code="NSD")
        arr_sav = itt_world.economy.ledger.create_account("agent", None, "savings", label="arr-sav", currency_code="NSD")
        arr_id = itt_store.insert(
            "agents",
            name="Post Genesis Tycoon",
            kind="citizen",
            occupation="investor",
            role="citizen",
            age=30,
            health="healthy",
            alive=1,
            region_id=int(cits[0]["region_id"]),
            checking_account_id=arr_chk,
            savings_account_id=arr_sav,
            model_tier="premium",
            arrived_tick=2,
        )
        itt_store.execute("UPDATE accounts SET owner_id=? WHERE id IN (?,?)", (arr_id, arr_chk, arr_sav))
        _grant_cash(itt_world.economy, 2, arr_chk, 9_999_900)

        rows_explicit, _ = _extract_run_rows(
            itt_world, study="cognitive-stratification", arm="cohort", seed=7131, run_id="r1",
            assigned_tiers=assigned,
        )
        by_id = {int(r["agent_id"]): r for r in rows_explicit["person_day"]}
        assert by_id[p2]["alive"] == 0 and by_id[p2]["in_initial_cohort"] == 1 and by_id[p2]["assigned_model_tier"] == "premium"
        assert by_id[arr_id]["in_initial_cohort"] == 0 and by_id[arr_id]["assigned_model_tier"] == "post_genesis"

        # ITT mean(premium)=mean(200_000, 0)=100_000 vs mean(local)=100_000 -> diff == 0.0
        # Survivors-only mean(premium)=mean(200_000)=200_000 vs mean(local)=100_000 -> diff == +100_000.0
        prem_itt = [float(r["net_worth_cents"]) if r["alive"] == 1 else 0.0 for r in rows_explicit["person_day"] if r["in_initial_cohort"] == 1 and r["assigned_model_tier"] == "premium"]
        loc_itt = [float(r["net_worth_cents"]) if r["alive"] == 1 else 0.0 for r in rows_explicit["person_day"] if r["in_initial_cohort"] == 1 and r["assigned_model_tier"] == "local"]
        prem_surv = [float(r["net_worth_cents"]) for r in rows_explicit["person_day"] if r["in_initial_cohort"] == 1 and r["alive"] == 1 and r["assigned_model_tier"] == "premium"]
        loc_surv = [float(r["net_worth_cents"]) for r in rows_explicit["person_day"] if r["in_initial_cohort"] == 1 and r["alive"] == 1 and r["assigned_model_tier"] == "local"]
        assert _stats.mean(prem_itt) - _stats.mean(loc_itt) == 0.0
        assert _stats.mean(prem_surv) - _stats.mean(loc_surv) == 100_000.0

        # Also verify non-cognitive studies (assigned_tiers=None) exclude arrived_tick>0 from in_initial_cohort!
        rows_fallback, _ = _extract_run_rows(
            itt_world, study="multi-city-emergence", arm="single_city_control", seed=7131, run_id="r2",
            assigned_tiers=None,
        )
        fb_by_id = {int(r["agent_id"]): r for r in rows_fallback["person_day"]}
        assert fb_by_id[p1]["in_initial_cohort"] == 1
        assert fb_by_id[arr_id]["in_initial_cohort"] == 0 and fb_by_id[arr_id]["assigned_model_tier"] == "post_genesis"
    finally:
        itt_world.close()

    cs_cap = tmp_path / "cs.world-lab"
    cs_res = run_lab_study(
        "cognitive-stratification",
        seeds=1,
        base_seed=7130,
        ticks=4,
        citizens=30,
        output_dir=cs_cap,
        overwrite=True,
    )
    assert verify_lab_capsule(cs_cap)["ok"]
    comps = cs_res["report"]["comparisons"]
    assert "premium_minus_local_net_worth_cents" in comps
    assert "premium_minus_local_survivors_net_worth_cents" in comps
    assert "itt_cohort_definition" in comps
    import duckdb
    con = duckdb.connect(str(cs_cap / "lab.duckdb"), read_only=True)
    try:
        cols = {r[0] for r in con.execute("DESCRIBE person_day").fetchall()}
        assert "in_initial_cohort" in cols
        cohort_rows = con.execute("SELECT COUNT(*) FROM person_day WHERE in_initial_cohort=1").fetchone()[0]
        assert cohort_rows >= 60
    finally:
        con.close()


