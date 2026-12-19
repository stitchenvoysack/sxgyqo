from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine.event_visibility import (
    PUBLIC_DISCLOSURE_EXTRA_EVENT_KINDS,
    PUBLIC_DISCLOSURE_EXTRA_KEYS,
    PUBLIC_EVENT_PAYLOAD_KEYS,
    PUBLIC_REPORTABLE_EVENT_KINDS,
    is_public_reportable_event,
    public_event_payload,
    public_reportable_event_kinds,
)
from engine.ledger import Ledger
from engine.legal import LegalInstitution
from engine.politics import PoliticalEconomy
from engine.semantics import (
    AGENT_HARNESS_SEMANTICS_VERSION,
    CURRENT_ENGINE_SEMANTICS_VERSION,
    PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION,
    SUPPORTED_ENGINE_SEMANTICS,
)
from engine.store import Store
from llm.gateway import Gateway
from run_config import load_config
from server.replay import ReplayReader
from server.static_export import export_static_replay
from world import event_visibility as world_event_visibility
from world.loop import World
from world.newsroom import Newsroom


def _world_config(
    tmp_path: Path,
    *,
    semantics: int = PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION,
    information: dict | None = None,
    firms: dict | None = None,
) -> dict[str, Any]:
    return {
        "seed": 42,
        "engine_semantics_version": semantics,
        "population": {"size": 10},
        "banks": {"count": 1},
        "firms": {"count": 2, "listed": 1, **(firms or {})},
        "political_model": {"enabled": True, "lobbying_disclosure_delay_ticks": 1},
        "information": dict(information or {}),
        "behavior": {"act_every": 1, "run_threshold": 0.35},
        "budget": {
            "cap_usd": 200.0,
            "oracle_reserve_usd": 10.0,
            "conversation_pairs": 0,
            "thresholds": [0.60, 0.80, 0.95],
        },
        "llm": {
            "provider_retries": 0,
            "default_route": {"provider": "scripted", "model": "scripted"},
            "routes": {},
        },
        "checkpoint_every": 0,
        "checkpoint_dir": str(tmp_path / "checkpoints"),
        "report_dir": str(tmp_path / "reports"),
        "outlets": [
            {"id": 1, "name": "The Ledger", "slant": "pro-market-sensational"},
            {"id": 2, "name": "Commons Dispatch", "slant": "cautious-pro-labor"},
        ],
    }


def _make_world(
    tmp_path: Path,
    name: str,
    *,
    semantics: int = PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION,
    information: dict | None = None,
    firms: dict | None = None,
) -> World:
    cfg = _world_config(
        tmp_path,
        semantics=semantics,
        information=information,
        firms=firms,
    )
    store = Store(str(tmp_path / f"{name}.db"))
    store.init_run_meta(name, 42, cfg)
    world = World(store, cfg)
    world.initialize()
    return world


def _seed_labor_jobs(world: World) -> dict[str, int]:
    economy: Any = world.economy
    labor: Any = economy.labor
    firm = world.store.query_one(
        "SELECT id, founder_agent_id FROM firms WHERE status IN ('private','listed') ORDER BY id LIMIT 1"
    )
    assert firm is not None
    firm_id = int(firm["id"])
    founder_id = int(firm["founder_agent_id"])
    candidates = [
        int(row["id"])
        for row in world.store.query(
            "SELECT id FROM agents WHERE kind='citizen' AND alive=1 AND retired=0 "
            "AND id<>? ORDER BY id LIMIT 5",
            (founder_id,),
        )
    ]
    assert len(candidates) == 5

    # Recently closed job (age 3 at tick 22) with pending & negotiating apps.
    closed_job = labor.post_job(19, firm_id, "Recent Closed", 200_00)
    closed_pending_app = labor.apply_job(19, candidates[0], closed_job)
    closed_neg_app = labor.apply_job(19, candidates[1], closed_job)
    assert closed_pending_app is not None and closed_neg_app is not None
    closed_offer = labor.make_offer(19, closed_neg_app, founder_id, 210_00)
    assert closed_offer is not None
    world.store.update("jobs", closed_job, status="closed")

    # Stale open job (tick 1 < 22 - 20) with pending & negotiating apps.
    stale_open_job = labor.post_job(1, firm_id, "Stale Open", 200_00)
    stale_pending_app = labor.apply_job(1, candidates[2], stale_open_job)
    stale_neg_app = labor.apply_job(1, candidates[3], stale_open_job)
    assert stale_pending_app is not None and stale_neg_app is not None
    stale_offer = labor.make_offer(1, stale_neg_app, founder_id, 210_00)
    assert stale_offer is not None

    # Fresh open job (tick 15 >= 22 - 20) that must stay open & pending.
    fresh_open_job = labor.post_job(15, firm_id, "Fresh Open", 200_00)
    fresh_pending_app = labor.apply_job(15, candidates[4], fresh_open_job)
    assert fresh_pending_app is not None

    return {
        "closed_job": int(closed_job),
        "closed_pending_app": int(closed_pending_app),
        "closed_neg_app": int(closed_neg_app),
        "closed_offer": int(closed_offer),
        "stale_open_job": int(stale_open_job),
        "stale_pending_app": int(stale_pending_app),
        "stale_neg_app": int(stale_neg_app),
        "stale_offer": int(stale_offer),
        "fresh_open_job": int(fresh_open_job),
        "fresh_pending_app": int(fresh_pending_app),
    }


def test_semantics28_constants_registered():
    assert PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION == 28
    assert CURRENT_ENGINE_SEMANTICS_VERSION >= PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION
    assert PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION in SUPPORTED_ENGINE_SEMANTICS


@pytest.mark.parametrize(
    ("semantics", "firms_cfg"),
    [
        (PUBLIC_DISCLOSURE_AND_LABOR_SEMANTICS_VERSION, {}),
        (20, {"terminalize_stale_applications": True}),
    ],
)
def test_phase_market_terminalizes_closed_and_stale_jobs_when_gated(
    tmp_path: Path, semantics: int, firms_cfg: dict
):
    world = _make_world(
        tmp_path,
        f"labor-gated-{semantics}",
        semantics=semantics,
        firms=firms_cfg,
    )
    try:
        ids = _seed_labor_jobs(world)
        world._phase_market(22)

        assert world.store.scalar("SELECT status FROM jobs WHERE id=?", (ids["closed_job"],)) == "closed"
        assert world.store.scalar(
            "SELECT state FROM applications WHERE id=?", (ids["closed_pending_app"],)
        ) == "rejected"
        assert world.store.scalar(
            "SELECT state FROM applications WHERE id=?", (ids["closed_neg_app"],)
        ) == "rejected"
        assert world.store.scalar(
            "SELECT status FROM job_offers WHERE id=?", (ids["closed_offer"],)
        ) == "expired"
        assert world.store.scalar(
            "SELECT decided_tick FROM job_offers WHERE id=?", (ids["closed_offer"],)
        ) == 22

        assert world.store.scalar("SELECT status FROM jobs WHERE id=?", (ids["stale_open_job"],)) == "closed"
        assert world.store.scalar(
            "SELECT state FROM applications WHERE id=?", (ids["stale_pending_app"],)
        ) == "rejected"
        assert world.store.scalar(
            "SELECT state FROM applications WHERE id=?", (ids["stale_neg_app"],)
        ) == "rejected"
        assert world.store.scalar(
            "SELECT status FROM job_offers WHERE id=?", (ids["stale_offer"],)
        ) == "expired"

        assert world.store.scalar("SELECT status FROM jobs WHERE id=?", (ids["fresh_open_job"],)) == "open"
        assert world.store.scalar(
            "SELECT state FROM applications WHERE id=?", (ids["fresh_pending_app"],)
        ) == "pending"
    finally:
        world.close()


@pytest.mark.parametrize("semantics", [20, AGENT_HARNESS_SEMANTICS_VERSION])
def test_phase_market_preserves_legacy_application_retention_without_gate(
    tmp_path: Path, semantics: int
):
    world = _make_world(tmp_path, f"labor-legacy-{semantics}", semantics=semantics)
    try:
        ids = _seed_labor_jobs(world)
        world._phase_market(22)

        # Recently closed job applications and offers remain untouched in legacy mode.
        assert world.store.scalar(
            "SELECT state FROM applications WHERE id=?", (ids["closed_pending_app"],)
        ) == "pending"
        assert world.store.scalar(
            "SELECT state FROM applications WHERE id=?", (ids["closed_neg_app"],)
        ) == "negotiating"
        assert world.store.scalar(
            "SELECT status FROM job_offers WHERE id=?", (ids["closed_offer"],)
        ) == "pending"

        # Stale open job closes and rejects negotiating offer, but leaves pending un-negotiated app.
        assert world.store.scalar("SELECT status FROM jobs WHERE id=?", (ids["stale_open_job"],)) == "closed"
        assert world.store.scalar(
            "SELECT state FROM applications WHERE id=?", (ids["stale_pending_app"],)
        ) == "pending"
        assert world.store.scalar(
            "SELECT state FROM applications WHERE id=?", (ids["stale_neg_app"],)
        ) == "rejected"
        assert world.store.scalar(
            "SELECT status FROM job_offers WHERE id=?", (ids["stale_offer"],)
        ) == "expired"
    finally:
        world.close()


def test_event_visibility_gate_and_world_reexport():
    assert world_event_visibility.PUBLIC_DISCLOSURE_EXTRA_EVENT_KINDS == PUBLIC_DISCLOSURE_EXTRA_EVENT_KINDS
    assert world_event_visibility.PUBLIC_DISCLOSURE_EXTRA_KEYS == PUBLIC_DISCLOSURE_EXTRA_KEYS
    assert world_event_visibility.public_reportable_event_kinds is public_reportable_event_kinds
    assert world_event_visibility.is_public_reportable_event is is_public_reportable_event
    assert world_event_visibility.public_event_payload is public_event_payload

    rate_payload = {
        "old_bps": 500,
        "requested_bps": 450,
        "new_bps": 450,
        "via": "central_bank",
        "private_secret": "hidden",
    }
    vote_payload = {
        "bill_id": 7,
        "chamber": "house",
        "yes": 8,
        "seats": 12,
        "electorate": 12,
        "next_status": "floor_senate",
    }
    bill_payload = {
        "bill_id": 7,
        "bill_key": "NS-1-7",
        "title": "Clean Credit Act",
        "summary": "Limits leverage\x00 " + ("x" * 200),
        "origin_chamber": "house",
        "action_type": "signed",
        "effective_tick": 9,
        "version": 2,
        "policy_changes": {"tax_rate_bps": 1500},
    }
    lobby_payload = {
        "activity_id": 4,
        "lobbyist_agent_id": 12,
        "lobbyist_name": "Registered Lobbyist 1",
        "sponsor_type": "firm",
        "sponsor_id": 3,
        "target_agent_id": 8,
        "bill_id": 7,
        "activity_type": "meeting",
        "position": "support",
        "amount_cents": 25_000,
    }

    legacy_cases: list[tuple[int | None, dict[str, Any] | None]] = [
        (None, None),
        (2, None),
        (20, None),
        (27, None),
        (None, {"engine_semantics_version": 27}),
    ]
    for sem, cfg in legacy_cases:
        assert public_reportable_event_kinds(
            semantics_version=sem, config=cfg
        ) == PUBLIC_REPORTABLE_EVENT_KINDS
        assert is_public_reportable_event(
            "bill_vote_passed", semantics_version=sem, config=cfg
        ) is False
        assert is_public_reportable_event(
            "lobbying_activity", semantics_version=sem, config=cfg
        ) is False
        assert public_event_payload(
            "policy_rate_set", rate_payload, semantics_version=sem, config=cfg
        ) == {}
        assert public_event_payload(
            "bill_vote_passed", vote_payload, semantics_version=sem, config=cfg
        ) == {}
        assert public_event_payload(
            "bill_enacted", bill_payload, semantics_version=sem, config=cfg
        ) == {
            "bill_id": 7,
            "summary": str(bill_payload["summary"]).replace("\x00", "")[:160],
        }
        assert public_event_payload(
            "lobbying_disclosed", lobby_payload, semantics_version=sem, config=cfg
        ) == {
            "amount_cents": 25_000,
            "bill_id": 7,
        }

    assert "old_bps" not in PUBLIC_EVENT_PAYLOAD_KEYS
    assert "bill_vote_passed" not in PUBLIC_REPORTABLE_EVENT_KINDS

    active_cases: list[tuple[int | None, dict[str, Any] | None]] = [
        (28, None),
        (None, {"engine_semantics_version": 28}),
        (20, {"information": {"public_event_details": True}}),
    ]
    for sem, cfg in active_cases:
        assert "bill_vote_passed" in public_reportable_event_kinds(
            semantics_version=sem, config=cfg
        )
        assert world_event_visibility.is_public_reportable_event(
            "bill_vote_passed", semantics_version=sem, config=cfg
        ) is True
        assert world_event_visibility.is_public_reportable_event(
            "lobbying_activity", semantics_version=sem, config=cfg
        ) is False
        assert world_event_visibility.public_event_payload(
            "lobbying_activity", lobby_payload, semantics_version=sem, config=cfg
        ) == {}

        assert world_event_visibility.public_event_payload(
            "policy_rate_set", rate_payload, semantics_version=sem, config=cfg
        ) == {
            "new_bps": 450,
            "old_bps": 500,
            "requested_bps": 450,
            "via": "central_bank",
        }
        assert public_event_payload(
            "bill_vote_passed", vote_payload, semantics_version=sem, config=cfg
        ) == vote_payload
        projected_bill = public_event_payload(
            "bill_enacted", bill_payload, semantics_version=sem, config=cfg
        )
        assert projected_bill["bill_id"] == 7
        assert projected_bill["bill_key"] == "NS-1-7"
        assert projected_bill["title"] == "Clean Credit Act"
        assert projected_bill["origin_chamber"] == "house"
        assert projected_bill["action_type"] == "signed"
        assert projected_bill["effective_tick"] == 9
        assert projected_bill["version"] == 2
        assert projected_bill["summary"] == str(bill_payload["summary"]).replace("\x00", "")[:160]
        assert "policy_changes" not in projected_bill
        assert public_event_payload(
            "lobbying_disclosed", lobby_payload, semantics_version=sem, config=cfg
        ) == lobby_payload


def _exercise_politics_lifecycle(
    politics: PoliticalEconomy, store: Store, ledger: Ledger, *, tick_base: int = 1
) -> dict[str, Any]:
    sponsor = store.query_one(
        "SELECT l.agent_id, l.chamber FROM legislators l WHERE l.active=1 ORDER BY l.id LIMIT 1"
    )
    assert sponsor is not None
    sponsor_agent_id = int(sponsor["agent_id"])

    sponsored = politics.sponsor_bill(
        tick_base,
        sponsor_agent_id,
        {
            "title": "Capital Disclosure Act",
            "summary": "Initial summary for capital disclosure",
            "topic": "tax",
            "policy_changes": {"tax_rate_bps": 1400},
        },
    )
    assert sponsored["ok"] is True
    bill_id = int(sponsored["bill_id"])

    amended = politics.amend_bill(
        tick_base,
        sponsor_agent_id,
        bill_id,
        {
            "summary": "Amended v2 summary for enactment",
            "policy_changes": {"tax_rate_bps": 1450},
        },
    )
    assert amended["ok"] is True

    bill_row = store.query_one("SELECT * FROM bills WHERE id=?", (bill_id,))
    assert bill_row is not None
    politics._enact_bill(
        tick_base + 1, bill_row, sponsor_agent_id, tick_base + 2, action_type="signed"
    )

    veto_bill_res = politics.sponsor_bill(
        tick_base,
        sponsor_agent_id,
        {
            "title": "Vetoed Tariff Bill",
            "summary": "Summary for vetoed tariff bill",
            "topic": "tax",
            "policy_changes": {"tax_rate_bps": 1350},
        },
    )
    assert veto_bill_res["ok"] is True
    veto_bill_id = int(veto_bill_res["bill_id"])
    store.update("bills", veto_bill_id, status="executive")
    exec_agent = store.query_one("SELECT id FROM agents WHERE role='executive' AND alive=1 LIMIT 1")
    assert exec_agent is not None
    vetoed = politics.executive_action(
        tick_base + 1, int(exec_agent["id"]), veto_bill_id, "veto"
    )
    assert vetoed["ok"] is True

    lobbyist = store.query_one(
        "SELECT id, name FROM agents WHERE role='lobbyist' AND alive=1 ORDER BY id LIMIT 1"
    )
    assert lobbyist is not None
    lobbyist_id = int(lobbyist["id"])
    citizen_acct = ledger.create_account(
        "agent", sponsor_agent_id, "checking", label="test-sponsor", opening_cents=100_000
    )
    store.update("agents", sponsor_agent_id, checking_account_id=citizen_acct)
    lobby_res = politics.lobby(
        tick_base,
        lobbyist_id,
        {
            "sponsor_type": "agent",
            "sponsor_id": sponsor_agent_id,
            "authorized_by_agent_id": sponsor_agent_id,
            "target_agent_id": sponsor_agent_id,
            "bill_id": bill_id,
            "activity_type": "briefing",
            "position": "support",
            "amount_cents": 12_000,
        },
    )
    assert lobby_res["ok"] is True
    politics.run_nightly(tick_base + politics.disclosure_delay)

    def _payload(kind: str) -> dict[str, Any]:
        row = store.query_one(
            "SELECT payload_json FROM events WHERE kind=? ORDER BY id DESC LIMIT 1", (kind,)
        )
        assert row is not None
        return json.loads(row["payload_json"])

    return {
        "introduced": _payload("bill_introduced"),
        "enacted": _payload("bill_enacted"),
        "vetoed": _payload("bill_vetoed"),
        "disclosed": _payload("lobbying_disclosed"),
        "lobbyist_name": str(lobbyist["name"]),
        "lobbyist_id": lobbyist_id,
        "sponsor_agent_id": sponsor_agent_id,
        "bill_id": bill_id,
    }


def test_politics_logs_enriched_events_standalone_and_gated_vs_legacy(tmp_path: Path):
    # 1. Standalone PoliticalEconomy (self.economy is None) with Semantics 28.
    store = Store(str(tmp_path / "standalone-politics.db"))
    store.init_run_meta("standalone", 42, {"engine_semantics_version": 28})
    ledger = Ledger(store)
    legal = LegalInstitution(store, ledger)
    politics = PoliticalEconomy(
        store,
        ledger,
        legal,
        {"enabled": True, "lobbying_disclosure_delay_ticks": 1},
        engine_semantics_version=28,
    )
    assert politics.economy is None
    politics.initialize(0)
    out28 = _exercise_politics_lifecycle(politics, store, ledger)
    assert out28["introduced"]["summary"] == "Summary for vetoed tariff bill"
    assert out28["enacted"]["title"] == "Capital Disclosure Act"
    assert out28["enacted"]["summary"] == "Amended v2 summary for enactment"
    assert out28["vetoed"]["title"] == "Vetoed Tariff Bill"
    assert out28["vetoed"]["summary"] == "Summary for vetoed tariff bill"
    assert out28["disclosed"]["lobbyist_agent_id"] == out28["lobbyist_id"]
    assert out28["disclosed"]["lobbyist_name"] == out28["lobbyist_name"]
    assert out28["disclosed"]["sponsor_type"] == "agent"
    assert out28["disclosed"]["sponsor_id"] == out28["sponsor_agent_id"]
    assert out28["disclosed"]["target_agent_id"] == out28["sponsor_agent_id"]
    assert out28["disclosed"]["bill_id"] == out28["bill_id"]
    assert out28["disclosed"]["activity_type"] == "briefing"
    assert out28["disclosed"]["position"] == "support"
    assert out28["disclosed"]["amount_cents"] == 12_000
    store.close()

    # 2. World with Semantics 20 + information.public_event_details=True.
    world_optin = _make_world(
        tmp_path,
        "politics-optin",
        semantics=20,
        information={"public_event_details": True},
    )
    try:
        eco_optin: Any = world_optin.economy
        out_optin = _exercise_politics_lifecycle(
            eco_optin.politics, world_optin.store, eco_optin.ledger
        )
        assert out_optin["enacted"]["title"] == "Capital Disclosure Act"
        assert out_optin["enacted"]["summary"] == "Amended v2 summary for enactment"
        assert out_optin["disclosed"]["lobbyist_name"] == out_optin["lobbyist_name"]
    finally:
        world_optin.close()

    # 3. World with Semantics 27 (no opt-in) preserves legacy payloads.
    world27 = _make_world(tmp_path, "politics-v27", semantics=AGENT_HARNESS_SEMANTICS_VERSION)
    try:
        eco27: Any = world27.economy
        out27 = _exercise_politics_lifecycle(
            eco27.politics, world27.store, eco27.ledger
        )
        assert "summary" not in out27["introduced"]
        assert "title" not in out27["enacted"]
        assert "summary" not in out27["enacted"]
        assert "title" not in out27["vetoed"]
        assert "summary" not in out27["vetoed"]
        assert set(out27["disclosed"]) == {"activity_id"}
    finally:
        world27.close()


def _seed_visibility_world(
    tmp_path: Path,
    name: str,
    *,
    semantics: int,
    information: dict | None = None,
) -> tuple[World, int]:
    config = load_config("runs/world-os-external.yaml")
    config["engine_semantics_version"] = semantics
    config["information"] = dict(config.get("information") or {})
    if information:
        config["information"].update(information)
    config["population"]["size"] = 6
    config["firms"]["count"] = 2
    config["firms"]["listed"] = 1
    config["banks"]["count"] = 1
    config["checkpoint_every"] = 0
    config["checkpoint_dir"] = str(tmp_path / f"ckpt-{name}")
    store = Store(str(tmp_path / f"{name}.db"))
    store.init_run_meta(name, 42, config)
    world = World(store, config)
    world.initialize()

    rate_eid = store.log_event(
        1,
        "policy_rate_set",
        {"old_bps": 500, "requested_bps": 450, "new_bps": 450},
        phase="EXECUTION",
        importance=3.0,
    )
    store.log_event(
        1,
        "bill_vote_passed",
        {
            "bill_id": 11,
            "chamber": "house",
            "yes": 8,
            "seats": 12,
            "next_status": "floor_senate",
        },
        phase="EXECUTION",
        importance=3.2,
    )
    store.log_event(
        1,
        "bill_enacted",
        {
            "bill_id": 11,
            "title": "Liquidity Act",
            "summary": "Clarifies bank capital buffers",
            "effective_tick": 3,
            "action_type": "signed",
        },
        phase="EXECUTION",
        importance=4.5,
    )
    store.log_event(
        1,
        "lobbying_disclosed",
        {
            "activity_id": 9,
            "lobbyist_agent_id": 4,
            "lobbyist_name": "Registered Lobbyist 1",
            "sponsor_type": "firm",
            "sponsor_id": 1,
            "target_agent_id": 2,
            "bill_id": 11,
            "activity_type": "meeting",
            "position": "support",
            "amount_cents": 15_000,
        },
        phase="NIGHT_CLOSE",
        importance=2.0,
    )
    store.log_event(
        1,
        "lobbying_activity",
        {
            "activity_id": 10,
            "bill_id": 11,
            "position": "oppose",
            "amount_cents": 99_000,
            "disclosure_tick": 9,
        },
        phase="EXECUTION",
        importance=2.0,
    )
    store.insert(
        "news_articles",
        tick=1,
        outlet_id=1,
        outlet_name="The Ledger",
        headline="Central bank cuts rate from 500 to 450 bps",
        body="Policy rate moved from 500 to 450 bps.",
        slant_tags='["market"]',
        source_event_ids=json.dumps([rate_eid]),
        tone=0.1,
        truthful=1,
    )
    store.set_meta(status="paused", tick=1)
    store.commit()
    return world, rate_eid


@pytest.mark.parametrize(
    ("name", "semantics", "information", "expect_exposed"),
    [
        ("vis-v28", 28, {}, True),
        ("vis-optin", 20, {"public_event_details": True}, True),
        ("vis-v27", 27, {}, False),
    ],
)
def test_newsroom_replay_static_export_and_external_gateway_visibility(
    tmp_path: Path,
    name: str,
    semantics: int,
    information: dict,
    expect_exposed: bool,
):
    world, _ = _seed_visibility_world(
        tmp_path, name, semantics=semantics, information=information
    )
    reader = ReplayReader(runs_dir=str(tmp_path))
    try:
        # 1. Newsroom
        gw = Gateway(world.store, world.config)
        newsroom = Newsroom(world.economy, gw, world.config, shocks=None)
        salient = {e["kind"]: e["payload"] for e in newsroom._salient_events(1)}
        daily = {e["kind"]: e["payload"] for e in newsroom._daily_events(1)}
        assert "lobbying_activity" not in salient
        assert "lobbying_activity" not in daily
        if expect_exposed:
            assert salient["policy_rate_set"] == {"new_bps": 450, "old_bps": 500, "requested_bps": 450}
            assert salient["bill_vote_passed"]["chamber"] == "house"
            assert salient["bill_enacted"]["title"] == "Liquidity Act"
            assert salient["lobbying_disclosed"]["lobbyist_name"] == "Registered Lobbyist 1"
            assert "bill_vote_passed" in daily
        else:
            assert salient["policy_rate_set"] == {}
            assert "bill_vote_passed" not in salient
            assert "bill_vote_passed" not in daily
            assert "title" not in salient["bill_enacted"]
            assert "lobbyist_name" not in salient["lobbying_disclosed"]

        # 2. ReplayReader.tick_view()
        view = reader.tick_view(name, 1)
        assert view is not None
        by_kind = {e["kind"]: e["payload"] for e in view["events"]}
        if expect_exposed:
            assert by_kind["policy_rate_set"] == {"new_bps": 450, "old_bps": 500, "requested_bps": 450}
            assert by_kind["bill_vote_passed"]["yes"] == 8
            assert by_kind["bill_enacted"]["title"] == "Liquidity Act"
            assert by_kind["lobbying_disclosed"]["lobbyist_name"] == "Registered Lobbyist 1"
            assert view["news"][0]["numeric_claims_redacted"] is False
            assert "450" in view["news"][0]["headline"]
        else:
            assert by_kind["policy_rate_set"] == {}
            assert "title" not in by_kind["bill_enacted"]
            assert "lobbyist_name" not in by_kind["lobbying_disclosed"]

        # 3. export_static_replay()
        html_path = export_static_replay(world.store, tmp_path / f"{name}.html")
        doc = html_path.read_text(encoding="utf-8")
        marker = '<script id=\'replay-data\' type=\'application/json\'>'
        start = doc.index(marker) + len(marker)
        end = doc.index("</script>", start)
        exported = json.loads(doc[start:end].replace("<\\/", "</"))
        exported_by_kind = {e["kind"]: e["payload"] for e in exported["events"]}
        assert "lobbying_activity" not in exported_by_kind
        if expect_exposed:
            assert exported_by_kind["policy_rate_set"]["new_bps"] == 450
            assert "bill_vote_passed" in exported_by_kind
            assert exported_by_kind["bill_enacted"]["title"] == "Liquidity Act"
            assert exported_by_kind["lobbying_disclosed"]["lobbyist_name"] == "Registered Lobbyist 1"
        else:
            assert exported_by_kind["policy_rate_set"] == {}
            assert "bill_vote_passed" not in exported_by_kind
            assert "title" not in exported_by_kind["bill_enacted"]
            assert "lobbyist_name" not in exported_by_kind["lobbying_disclosed"]

        # 4. ExternalAgentService.events() & observe()
        created = world.runtime.external.create_connection(
            tenant_id="tenant-a",
            owner_id="owner-a",
            display_name="Observer",
            tier="observer",
        )
        auth = world.runtime.external.authenticate(
            created["credential"]["token"], rate_limit=False
        )
        ext_events = {e["kind"]: e["payload"] for e in world.runtime.external.events(auth)["events"]}
        assert "lobbying_activity" not in ext_events
        observed_kinds = {
            e["kind"] for e in world.runtime.external.observe(auth)["recent_public_events"]
        }
        assert "lobbying_activity" not in observed_kinds
        if expect_exposed:
            assert ext_events["policy_rate_set"]["old_bps"] == 500
            assert "bill_vote_passed" in ext_events
            assert "bill_vote_passed" in observed_kinds
            assert ext_events["bill_enacted"]["title"] == "Liquidity Act"
            assert ext_events["lobbying_disclosed"]["lobbyist_name"] == "Registered Lobbyist 1"
        else:
            assert ext_events["policy_rate_set"] == {}
            assert "bill_vote_passed" not in ext_events
            assert "bill_vote_passed" not in observed_kinds
            assert "title" not in ext_events["bill_enacted"]
            assert "lobbyist_name" not in ext_events["lobbying_disclosed"]
    finally:
        reader.close()
        world.close()
