# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""MW-61 verification: Hosted Living Civilization routes, profiles, spectator env config & onboarding."""

from __future__ import annotations

import asyncio
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
import yaml

from hosted.app import create_hosted_app
from hosted.artifacts import FilesystemArtifactStore
from hosted.config import (
    HostedSpectatorConfig,
    default_hosted_profiles,
    load_hosted_config,
)
from hosted.supervisor import HostedRunSupervisor
from run_config import load_config
from server.app import create_app as create_local_app
from tests.test_hosted_app import (
    ADMIN_ID,
    FakeAuth,
    NOW,
    TENANT_A,
    csrf_headers,
    login,
)
from tests.test_hosted_worker_isolation import UnifiedCatalog

REPO_ROOT = Path(__file__).resolve().parents[1]

CANARY_DM = "CANARY_SEALED_PRIVATE_DM_MW61_DO_NOT_LEAK"
CANARY_MEMORY = "CANARY_PRIVATE_MEMORY_MW61_DO_NOT_LEAK"
CANARY_LIFE_PLAN = "CANARY_SECRET_LIFE_PLAN_MW61_DO_NOT_LEAK"
CANARY_RATIONALE = "CANARY_SECRET_LEGAL_RATIONALE_MW61_DO_NOT_LEAK"
CANARY_TRIAL_ARG = "CANARY_SECRET_TRIAL_ARGUMENT_MW61_DO_NOT_LEAK"
CANARY_API_KEY = "sk-CANARY_AMBIENT_OPENAI_SECRET_MW61_DO_NOT_LEAK"


def _hostinger_base_env() -> dict[str, str]:
    return {
        "AGENT_ECONOMY_PUBLIC_BASE_URL": "https://manyworld.example",
        "AGENT_ECONOMY_HOSTED_DATABASE_URL": (
            "postgresql://agent_economy_app@postgres:5432/agent_economy"
        ),
        "AGENT_ECONOMY_HOSTED_DATABASE_PASSWORD": "app-password",
        "AGENT_ECONOMY_HOSTED_SUPERVISOR_DATABASE_URL": (
            "postgresql://agent_economy_supervisor@postgres:5432/agent_economy"
        ),
        "AGENT_ECONOMY_HOSTED_SUPERVISOR_DATABASE_PASSWORD": "sup-password",
    }


def _small_s30_profile() -> dict[str, Any]:
    cfg = deepcopy(load_config(default_hosted_profiles()["founding-town-s30"]))
    cfg["checkpoint_every"] = 0
    cfg["population"] = {"size": 12, "baseline_citizens_core": True}
    cfg["living_world"]["core_agents"] = 20
    cfg["living_world"]["regions"][0]["population"] = 12
    cfg["firms"]["count"] = 4
    cfg["firms"]["listed"] = 1
    cfg["communications"]["unsealing"] = {"enabled": True, "lag_ticks": 5}
    return cfg


def _seed_private_canaries(world: Any) -> int:
    """Seed private DM (unsealed lag pending), memory, LifePlan, legal rationale & private event."""
    store = world.store
    citizens = store.query(
        "SELECT id FROM agents WHERE kind='citizen' AND alive=1 ORDER BY id LIMIT 2"
    )
    assert len(citizens) >= 2
    a1 = int(citizens[0]["id"])
    a2 = int(citizens[1]["id"])
    tick = int(store.tick)

    # 1. Sealed private direct message (created at current tick, unseal lag = 5 -> strictly sealed)
    dm_event_id = store.insert(
        "events",
        tick=tick,
        phase="communications",
        kind="comm_message_sent",
        subject_type="agent",
        subject_id=a1,
        payload_json=json.dumps({}),
    )
    thread_id = store.insert(
        "comm_threads",
        subject="Private Backchannel",
        created_tick=tick,
        created_by_agent_id=a1,
        status="open",
        root_event_id=dm_event_id,
    )
    msg_id = store.insert(
        "comm_messages",
        thread_id=thread_id,
        sender_agent_id=a1,
        created_tick=max(0, tick - 1),
        deliver_at_tick=max(1, tick),
        visibility="participants",
        body_text=CANARY_DM,
        created_event_id=dm_event_id,
        status="delivered",
    )
    aud_id = store.insert(
        "comm_audiences",
        message_id=msg_id,
        audience_key=f"agent:{a2}",
        audience_kind="agent",
        audience_agent_id=a2,
        resolved_tick=tick,
        resolution_status="delivered",
        resolved_recipient_count=1,
    )
    # 2. Private memory row (also satisfies comm_deliveries.memory_id constraint)
    mem_id = store.insert(
        "memories",
        agent_id=a1,
        tick=tick,
        kind="observation",
        text=CANARY_MEMORY,
        importance=9,
    )
    store.insert(
        "comm_deliveries",
        dedupe_key=hashlib.sha256(f"mw61:{msg_id}:{a2}".encode("utf-8")).hexdigest(),
        message_id=msg_id,
        audience_id=aud_id,
        recipient_agent_id=a2,
        delivery_tick=tick,
        grant_basis="direct_delivery",
        memory_id=mem_id,
        delivery_status="delivered",
    )

    # 3. Private LifePlan (notes holds unique canary; also logs life_plan_updated event)
    lp_res = world.economy.life_plans.upsert(
        tick,
        a1,
        {
            "career_goal": "steady_work",
            "notes": CANARY_LIFE_PLAN,
            "savings_target_bps": 4500,
        },
    )
    assert lp_res["ok"], lp_res

    # 4. Adversarial court trial (populates legal_decisions.rationale_summary,
    #    court_trial_turns.argument_text, AND legal_precedents.holding_summary)
    matter_id = store.insert(
        "legal_matters",
        matter_type="civil",
        claim_type="contract_breach",
        status="filed",
        venue="civil_court",
        filed_tick=tick,
        response_due_tick=tick + 1,
        claimant_type="agent",
        claimant_id=a1,
        respondent_type="agent",
        respondent_id=a2,
    )
    trial_res = world.economy.courts.conduct_trial(
        tick,
        a1,
        {
            "matter_id": matter_id,
            "outcome": "dismissed",
            "plaintiff_argument": CANARY_TRIAL_ARG,
            "defense_argument": CANARY_TRIAL_ARG,
            "judge_opinion": CANARY_RATIONALE,
        },
    )
    assert trial_res["ok"], trial_res

    # 5. Public lifecycle event followed by >20 private financial events (verifies SQL kind
    #    filtering applies before LIMIT 20 so public events are never crowded out).
    store.insert(
        "events",
        tick=tick,
        phase="lifecycle",
        kind="arrival",
        subject_type="agent",
        subject_id=a1,
        payload_json=json.dumps({"secret_note": CANARY_MEMORY}),
    )
    for idx in range(25):
        store.insert(
            "events",
            tick=tick,
            phase="banking",
            kind="bank_deposit",
            subject_type="agent",
            subject_id=a1,
            payload_json=json.dumps({"secret_note": CANARY_MEMORY, "amount_cents": 777777 + idx}),
        )
    store.commit()
    return a1


def _assert_no_canaries(raw_text: str) -> None:
    for canary in (
        CANARY_DM,
        CANARY_MEMORY,
        CANARY_LIFE_PLAN,
        CANARY_RATIONALE,
        CANARY_TRIAL_ARG,
        CANARY_API_KEY,
    ):
        assert canary not in raw_text, f"Leaked private canary: {canary}"


def test_default_hosted_profiles_include_founding_town_s29_and_s30_provider_free(
    tmp_path: Path,
) -> None:
    profiles = default_hosted_profiles()
    assert "founding-town" in profiles
    assert "founding-town-s30" in profiles

    for slug, expected_sem in (("founding-town", 29), ("founding-town-s30", 30)):
        cfg = load_config(profiles[slug])
        assert int(cfg["engine_semantics_version"]) == expected_sem
        assert cfg["external_gateway"]["enabled"] is True
        assert cfg["llm"]["default_route"] == {"provider": "scripted", "model": "scripted"}
        assert cfg["llm"]["providers"] == {}
        assert cfg["llm"]["require_preflight_live"] is False

    # Prove HostedRunSupervisor boots both allowlisted profiles cleanly with $0 LLM spend.
    catalog = UnifiedCatalog()
    supervisor = HostedRunSupervisor(
        catalog,
        FilesystemArtifactStore(tmp_path / "artifacts"),
        work_root=tmp_path / "runs",
        profiles={
            "founding-town": profiles["founding-town"],
            "founding-town-s30": profiles["founding-town-s30"],
        },
        worker_mode="inprocess",
    )
    try:
        h29 = asyncio.run(
            supervisor.create_run(TENANT_A, ADMIN_ID, "founding-town", "Foundersburg S29")
        )
        h30 = asyncio.run(
            supervisor.create_run(TENANT_A, ADMIN_ID, "founding-town-s30", "Foundersburg S30")
        )
        assert int(h29.world.economy.engine_semantics_version) == 29
        assert int(h30.world.economy.engine_semantics_version) == 30
        assert h29.world.runtime.external is not None
        assert h30.world.runtime.external is not None
        assert h29.world.store.scalar("SELECT COUNT(*) FROM llm_calls", default=0) == 0
        assert h30.world.store.scalar("SELECT COUNT(*) FROM llm_calls", default=0) == 0
    finally:
        asyncio.run(supervisor.shutdown())


def test_hostinger_config_spectator_env_defaults_off_validates_and_fails_closed(
    tmp_path: Path,
) -> None:
    hostinger_cfg_path = REPO_ROOT / "config" / "hosted.hostinger.yaml"
    base_env = _hostinger_base_env()

    # 1. Unset env vars -> spectator defaults OFF cleanly.
    cfg_unset = load_hosted_config(hostinger_cfg_path, environ=base_env)
    assert cfg_unset.spectator.enabled is False
    assert cfg_unset.spectator.tenant_id is None
    assert cfg_unset.spectator.run_id is None
    assert cfg_unset.spectator.season_title == "AgentsCity Live Season"
    assert cfg_unset.spectator.rate_limit_per_minute == 120
    assert cfg_unset.spectator.global_rate_limit_per_minute == 1_200
    assert cfg_unset.spectator.cache_max_age_seconds == 10
    assert cfg_unset.spectator.max_external_agents_per_season is None

    # 2. Empty-string env vars (as forwarded by compose ${VAR:-}) -> still defaults OFF.
    blank_env = {
        **base_env,
        "AGENT_ECONOMY_SPECTATOR_ENABLED": "",
        "AGENT_ECONOMY_SPECTATOR_TENANT_ID": "",
        "AGENT_ECONOMY_SPECTATOR_RUN_ID": "",
        "AGENT_ECONOMY_SPECTATOR_SEASON_TITLE": "   ",
        "AGENT_ECONOMY_SPECTATOR_RATE_LIMIT_PER_MINUTE": "",
        "AGENT_ECONOMY_SPECTATOR_GLOBAL_RATE_LIMIT_PER_MINUTE": "",
        "AGENT_ECONOMY_SPECTATOR_CACHE_MAX_AGE_SECONDS": "",
        "AGENT_ECONOMY_SPECTATOR_MAX_EXTERNAL_AGENTS_PER_SEASON": "",
    }
    cfg_blank = load_hosted_config(hostinger_cfg_path, environ=blank_env)
    assert cfg_blank.spectator.enabled is False
    assert cfg_blank.spectator.tenant_id is None
    assert cfg_blank.spectator.run_id is None

    # 3. Valid enabled env vars -> resolves cleanly.
    tid = str(uuid4())
    rid = str(uuid4())
    enabled_env = {
        **base_env,
        "AGENT_ECONOMY_SPECTATOR_ENABLED": "true",
        "AGENT_ECONOMY_SPECTATOR_TENANT_ID": tid,
        "AGENT_ECONOMY_SPECTATOR_RUN_ID": rid,
        "AGENT_ECONOMY_SPECTATOR_SEASON_TITLE": "Foundersburg Live Season 1",
        "AGENT_ECONOMY_SPECTATOR_RATE_LIMIT_PER_MINUTE": "90",
        "AGENT_ECONOMY_SPECTATOR_GLOBAL_RATE_LIMIT_PER_MINUTE": "900",
        "AGENT_ECONOMY_SPECTATOR_CACHE_MAX_AGE_SECONDS": "15",
        "AGENT_ECONOMY_SPECTATOR_MAX_EXTERNAL_AGENTS_PER_SEASON": "25",
    }
    cfg_enabled = load_hosted_config(hostinger_cfg_path, environ=enabled_env)
    assert cfg_enabled.spectator.enabled is True
    assert cfg_enabled.spectator.tenant_id == tid
    assert cfg_enabled.spectator.run_id == rid
    assert cfg_enabled.spectator.season_title == "Foundersburg Live Season 1"
    assert cfg_enabled.spectator.rate_limit_per_minute == 90
    assert cfg_enabled.spectator.global_rate_limit_per_minute == 900
    assert cfg_enabled.spectator.cache_max_age_seconds == 15
    assert cfg_enabled.spectator.max_external_agents_per_season == 25

    # 4. Fail closed on incomplete or malformed spectator env values.
    with pytest.raises(ValueError, match="tenant_id and run_id"):
        load_hosted_config(
            hostinger_cfg_path,
            environ={**base_env, "AGENT_ECONOMY_SPECTATOR_ENABLED": "true"},
        )
    with pytest.raises(ValueError, match="valid UUIDs"):
        load_hosted_config(
            hostinger_cfg_path,
            environ={
                **base_env,
                "AGENT_ECONOMY_SPECTATOR_ENABLED": "true",
                "AGENT_ECONOMY_SPECTATOR_TENANT_ID": "not-a-uuid",
                "AGENT_ECONOMY_SPECTATOR_RUN_ID": rid,
            },
        )
    with pytest.raises(ValueError, match="boolean"):
        load_hosted_config(
            hostinger_cfg_path,
            environ={**base_env, "AGENT_ECONOMY_SPECTATOR_ENABLED": "maybe"},
        )
    with pytest.raises(ValueError, match="integer"):
        load_hosted_config(
            hostinger_cfg_path,
            environ={
                **base_env,
                "AGENT_ECONOMY_SPECTATOR_RATE_LIMIT_PER_MINUTE": "fast",
            },
        )

    # 5. Reject mixing a literal key and its *_env companion in YAML.
    mixed_cfg = tmp_path / "mixed.yaml"
    mixed_cfg.write_text(
        f"""enabled: true
public_base_url: http://127.0.0.1:8000
database:
  dsn_env: TEST_HOSTED_DSN
artifacts:
  backend: filesystem
  root: {tmp_path / "artifacts"}
runtime:
  run_directory: {tmp_path / "runs"}
  snapshot_directory: {tmp_path / "snapshots"}
spectator:
  enabled: false
  enabled_env: AGENT_ECONOMY_SPECTATOR_ENABLED
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="cannot specify both enabled and enabled_env"):
        load_hosted_config(mixed_cfg, environ={"TEST_HOSTED_DSN": "postgresql://u@localhost/db"})

    # 6. Verify compose.yaml and .env.example wire all 8 optional spectator vars safely.
    compose_raw = (REPO_ROOT / "deploy" / "hostinger" / "compose.yaml").read_text(encoding="utf-8")
    compose = yaml.safe_load(compose_raw)
    app_env = compose["services"]["app"]["environment"]
    env_example = (REPO_ROOT / "deploy" / "hostinger" / ".env.example").read_text(encoding="utf-8")
    for var_name in (
        "AGENT_ECONOMY_SPECTATOR_ENABLED",
        "AGENT_ECONOMY_SPECTATOR_TENANT_ID",
        "AGENT_ECONOMY_SPECTATOR_RUN_ID",
        "AGENT_ECONOMY_SPECTATOR_SEASON_TITLE",
        "AGENT_ECONOMY_SPECTATOR_RATE_LIMIT_PER_MINUTE",
        "AGENT_ECONOMY_SPECTATOR_GLOBAL_RATE_LIMIT_PER_MINUTE",
        "AGENT_ECONOMY_SPECTATOR_CACHE_MAX_AGE_SECONDS",
        "AGENT_ECONOMY_SPECTATOR_MAX_EXTERNAL_AGENTS_PER_SEASON",
    ):
        assert app_env[var_name] == f"${{{var_name}:-}}"
        assert f"{var_name}=\n" in env_example


def test_hosted_world_and_spectator_living_civ_privacy_inprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", CANARY_API_KEY)
    catalog = UnifiedCatalog()
    auth = FakeAuth(catalog)
    supervisor = HostedRunSupervisor(
        catalog,
        FilesystemArtifactStore(tmp_path / "artifacts"),
        work_root=tmp_path / "runs",
        profiles={"founding-town-s30": _small_s30_profile()},
        worker_mode="inprocess",
    )
    try:
        handle = asyncio.run(
            supervisor.create_run(
                TENANT_A, ADMIN_ID, "founding-town-s30", "Foundersburg Privacy Test"
            )
        )

        async def _step() -> None:
            await handle.world.step()
            handle.world.store.commit()

        asyncio.run(_step())
        citizen_id = _seed_private_canaries(handle.world)

        # Standalone create_app(world, hosted_safe=True) MUST continue returning 404.
        raw_hosted_safe = TestClient(create_local_app(handle.world, hosted_safe=True))
        assert raw_hosted_safe.get("/api/v2/civilization/overview").status_code == 404
        assert raw_hosted_safe.get("/api/v2/civilization/pulse").status_code == 404
        assert raw_hosted_safe.get(f"/api/v2/civilization/citizen/{citizen_id}").status_code == 404

        app = create_hosted_app(
            catalog=catalog,
            auth=auth,
            supervisor=supervisor,
            clock=lambda: NOW,
            public_base_url="https://hosted.example",
            spectator=HostedSpectatorConfig(
                enabled=True,
                tenant_id=str(TENANT_A),
                run_id=str(handle.public_run_id),
                season_title="Foundersburg Public Season",
                cache_max_age_seconds=10,
            ),
        )

        with TestClient(app, base_url="https://hosted.example") as client:
            # --- A. Unauthenticated Public Spectator Checks (cookie-free) ---
            for sub in ("overview", "pulse"):
                resp = client.get(f"/api/v2/public/season/world/v2/civilization/{sub}")
                assert resp.status_code == 200, resp.text
                assert "set-cookie" not in {k.lower() for k in resp.headers}
                assert resp.headers.get("cache-control", "").startswith("public, max-age=10")
                _assert_no_canaries(resp.text)

                # Forbidden query keys fail closed with 403.
                for forbidden_qs in ("truth=true", "truth=1", "agent_id=1", "disclosure_case_id=1"):
                    bad = client.get(
                        f"/api/v2/public/season/world/v2/civilization/{sub}?{forbidden_qs}"
                    )
                    assert bad.status_code == 403, (sub, forbidden_qs, bad.text)

                # All mutations rejected with 405 spectator_read_only.
                for method in ("POST", "PUT", "PATCH", "DELETE"):
                    mut = client.request(
                        method, f"/api/v2/public/season/world/v2/civilization/{sub}"
                    )
                    assert mut.status_code == 405, (sub, method, mut.text)
                    assert mut.json() == {"detail": {"code": "spectator_read_only"}}

            # Citizen biography is excluded from _SAFE_SPECTATOR_PATHS -> 404.
            spec_bio = client.get(
                f"/api/v2/public/season/world/v2/civilization/citizen/{citizen_id}"
            )
            assert spec_bio.status_code == 404

            spec_overview = client.get(
                "/api/v2/public/season/world/v2/civilization/overview"
            ).json()
            assert "presets" not in spec_overview["meta"]
            assert "pause_reason" not in spec_overview["meta"]
            assert "total_spend_usd" not in spec_overview["meta"]
            assert spec_overview["stock_market"]
            for firm in spec_overview["stock_market"]:
                assert "cash_cents" not in firm, firm
            assert spec_overview["citizens"]
            for cit in spec_overview["citizens"]:
                for forbidden_key in (
                    "cash_cents",
                    "savings_cents",
                    "stock_value_cents",
                    "net_worth_cents",
                    "has_life_plan",
                    "career_goal",
                ):
                    assert forbidden_key not in cit, (forbidden_key, cit)

            spec_pulse = client.get(
                "/api/v2/public/season/world/v2/civilization/pulse"
            ).json()
            assert spec_pulse["trials"]
            for trial in spec_pulse["trials"]:
                assert "rationale_summary" not in trial
                assert trial["transcript"] == []
            assert spec_pulse["precedents"]
            for precedent in spec_pulse["precedents"]:
                assert "holding_summary" not in precedent

            # --- B. Authenticated Tenant Member World Proxy Checks ---
            login(client, tenant_id=TENANT_A)
            world_prefix = f"/api/v2/tenants/{TENANT_A}/runs/{handle.public_run_id}/world"

            for path in (
                "v2/civilization/overview",
                "v2/civilization/pulse",
                f"v2/civilization/citizen/{citizen_id}",
            ):
                resp = client.get(f"{world_prefix}/{path}")
                assert resp.status_code == 200, (path, resp.text)
                _assert_no_canaries(resp.text)

                truth_resp = client.get(f"{world_prefix}/{path}?truth=true")
                assert truth_resp.status_code == 403, (path, truth_resp.text)
                assert truth_resp.json() == {"detail": {"code": "hosted_truth_forbidden"}}

            bio = client.get(f"{world_prefix}/v2/civilization/citizen/{citizen_id}").json()
            assert "finances" not in bio
            assert "portfolio" not in bio
            assert "life_plan" not in bio
            if isinstance(bio.get("employment"), dict):
                assert "wage_cents" not in bio["employment"]
            for matter in bio.get("court_matters") or []:
                assert "rationale_summary" not in matter
            ev_kinds = [ev["kind"] for ev in (bio.get("recent_events") or [])]
            assert "arrival" in ev_kinds
            assert "bank_deposit" not in ev_kinds
            assert "life_plan_updated" not in ev_kinds
            for ev in bio.get("recent_events") or []:
                assert "payload" not in ev

            # Verify hosted activity sanitizer preserves "studying" for low-cash healthy students
            # without revealing private cash threshold (< 5000 cents).
            from server.living_civ_api import _sanitize_hosted_overview

            student_sanitized = _sanitize_hosted_overview(
                {
                    "meta": {"presets": ["x"], "pause_reason": "err", "total_spend_usd": 1.0},
                    "citizens": [
                        {
                            "id": 99,
                            "health": "healthy",
                            "employer_id": 1,
                            "is_legislator": False,
                            "firms_founded": 0,
                            "activity_state": "distressed",
                            "cash_cents": 100,
                            "net_worth_cents": 100,
                        }
                    ],
                    "stock_market": [{"id": 1, "name": "Firm 1", "cash_cents": 500_000}],
                    "model_iq_leaderboard": [],
                },
                bankrupt_firm_ids=frozenset(),
                active_enrollment_agents=frozenset({99}),
            )
            assert student_sanitized["citizens"][0]["activity_state"] == "studying"
            assert "cash_cents" not in student_sanitized["stock_market"][0]
    finally:
        asyncio.run(supervisor.shutdown())


def test_hosted_living_civ_routes_work_through_process_isolated_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", CANARY_API_KEY)
    catalog = UnifiedCatalog()
    auth = FakeAuth(catalog)
    supervisor = HostedRunSupervisor(
        catalog,
        FilesystemArtifactStore(tmp_path / "artifacts"),
        work_root=tmp_path / "work",
        profiles={"founding-town-s30": _small_s30_profile()},
        worker_mode="process",
        snapshot_interval_ticks=5,
        lease_ttl_seconds=30,
    )
    try:
        handle = asyncio.run(
            supervisor.create_run(
                TENANT_A, ADMIN_ID, "founding-town-s30", "Foundersburg Process Worker"
            )
        )
        app = create_hosted_app(
            catalog=catalog,
            auth=auth,
            supervisor=supervisor,
            clock=lambda: NOW,
            public_base_url="https://hosted.example",
            spectator=HostedSpectatorConfig(
                enabled=True,
                tenant_id=str(TENANT_A),
                run_id=str(handle.public_run_id),
                season_title="Process Worker Public Season",
            ),
        )
        with TestClient(app, base_url="https://hosted.example") as client:
            spec_ov = client.get("/api/v2/public/season/world/v2/civilization/overview")
            assert spec_ov.status_code == 200, spec_ov.text
            assert CANARY_API_KEY not in spec_ov.text
            ov_json = spec_ov.json()
            assert ov_json["meta"]["semantics_version"] == 30
            assert "presets" not in ov_json["meta"]
            assert ov_json["citizens"]
            first_cid = int(ov_json["citizens"][0]["id"])
            assert "net_worth_cents" not in ov_json["citizens"][0]

            spec_pulse = client.get("/api/v2/public/season/world/v2/civilization/pulse")
            assert spec_pulse.status_code == 200, spec_pulse.text
            assert client.get(
                f"/api/v2/public/season/world/v2/civilization/citizen/{first_cid}"
            ).status_code == 404

            login(client, tenant_id=TENANT_A)
            world_prefix = f"/api/v2/tenants/{TENANT_A}/runs/{handle.public_run_id}/world"
            bio_resp = client.get(f"{world_prefix}/v2/civilization/citizen/{first_cid}")
            assert bio_resp.status_code == 200, bio_resp.text
            assert CANARY_API_KEY not in bio_resp.text
            bio_json = bio_resp.json()
            assert bio_json["profile"]["id"] == first_cid
            assert "finances" not in bio_json
            assert "life_plan" not in bio_json
            assert client.get(
                f"{world_prefix}/v2/civilization/overview?truth=true"
            ).status_code == 403
    finally:
        asyncio.run(supervisor.shutdown())


def test_invite_only_external_agent_oauth_pkce_onboarding_on_founding_town_s30(
    tmp_path: Path,
) -> None:
    """End-to-end 2A onboarding: invite -> register -> login -> agent connection -> OAuth 2.1 PKCE -> /mcp & /api/v2/agent/*."""
    catalog = UnifiedCatalog()
    auth = FakeAuth(catalog)
    supervisor = HostedRunSupervisor(
        catalog,
        FilesystemArtifactStore(tmp_path / "artifacts"),
        work_root=tmp_path / "runs",
        profiles={"founding-town-s30": _small_s30_profile()},
        worker_mode="inprocess",
    )
    app = create_hosted_app(
        catalog=catalog,
        auth=auth,
        supervisor=supervisor,
        clock=lambda: NOW,
        public_base_url="https://hosted.example",
    )
    try:
        with TestClient(app, base_url="https://hosted.example") as client:
            # 1. Mode confirms invite-only registration and founding-town-s30 allowlist.
            mode = client.get("/api/v2/mode").json()
            assert mode["registration"] == "invite_only"
            assert "founding-town-s30" in mode["profiles"]

            # 2. Admin logs in, creates a founding-town-s30 run, and invites an external agent owner.
            login(client, tenant_id=TENANT_A)
            admin_headers = csrf_headers(client)
            created_run = client.post(
                f"/api/v2/tenants/{TENANT_A}/runs",
                headers=admin_headers,
                json={"profile_slug": "founding-town-s30", "display_name": "Public Town S30"},
            )
            assert created_run.status_code == 201, created_run.text
            run_body = created_run.json()
            run_id = run_body["run_id"]
            run_detail = client.get(f"/api/v2/tenants/{TENANT_A}/runs/{run_id}")
            assert run_detail.status_code == 200, run_detail.text
            assert run_detail.json()["engine_semantics_version"] == 30
            assert run_detail.json()["external_gateway_enabled"] is True

            invite_resp = client.post(
                f"/api/v2/tenants/{TENANT_A}/invitations",
                headers=admin_headers,
                json={"email": "byo-agent@example.com", "role": "agent_owner"},
            )
            assert invite_resp.status_code == 201, invite_resp.text
            invite_token = invite_resp.json()["invite_token"]
            assert invite_token

            # 3. External participant redeems invite and logs in with their own browser session.
            with TestClient(app, base_url="https://hosted.example") as user_client:
                reg = user_client.post(
                    "/auth/register",
                    json={
                        "invite_token": invite_token,
                        "email": "byo-agent@example.com",
                        "display_name": "External Builder",
                        "password": "very strong passphrase for mw61",
                    },
                )
                assert reg.status_code == 201, reg.text
                reg_body = reg.json()
                assert reg_body["tenant_id"] == str(TENANT_A)
                assert reg_body["role"] == "agent_owner"

                logged_in = user_client.post(
                    "/auth/login",
                    json={
                        "tenant_id": str(TENANT_A),
                        "email": "byo-agent@example.com",
                        "password": "very strong passphrase for mw61",
                    },
                )
                assert logged_in.status_code == 200, logged_in.text
                user_headers = csrf_headers(user_client)
                user_csrf = user_headers["X-AE-CSRF"]

                # 4. Participant creates an external agent connection on the founding-town-s30 run.
                conn_resp = user_client.post(
                    f"/api/v2/tenants/{TENANT_A}/agent-connections",
                    headers=user_headers,
                    json={
                        "run_id": run_id,
                        "display_name": "BYO Citizen Alpha",
                        "biography": "Independent trader connecting via MCP.",
                        "tier": "actor",
                    },
                )
                assert conn_resp.status_code == 201, conn_resp.text
                conn_id = conn_resp.json()["connection"]["id"]

                # 5. OAuth 2.1 dynamic client registration + PKCE (S256) authorization flow.
                redirect_uri = "https://client.example/oauth/callback"
                oauth_reg = user_client.post(
                    "/oauth/register",
                    json={
                        "client_name": "BYO Agent Client",
                        "redirect_uris": [redirect_uri],
                        "grant_types": ["authorization_code", "refresh_token"],
                        "response_types": ["code"],
                        "token_endpoint_auth_method": "none",
                    },
                )
                assert oauth_reg.status_code == 201, oauth_reg.text
                client_id = oauth_reg.json()["client_id"]

                code_verifier = "mw61-pkce-verifier-string-with-sufficient-entropy-0123456789"
                code_challenge = (
                    base64.urlsafe_b64encode(
                        hashlib.sha256(code_verifier.encode("ascii")).digest()
                    )
                    .rstrip(b"=")
                    .decode("ascii")
                )
                auth_fields = {
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "code_challenge": code_challenge,
                    "code_challenge_method": "S256",
                    "scope": "world.read world.act",
                    "state": "mw61-state",
                    "resource": "https://hosted.example/mcp",
                }
                consent = user_client.get("/oauth/authorize", params=auth_fields)
                assert consent.status_code == 200, consent.text
                assert "BYO Citizen Alpha" in consent.text

                approved = user_client.post(
                    "/oauth/authorize/complete",
                    data={
                        **auth_fields,
                        "csrf_token": user_csrf,
                        "tenant_id": str(TENANT_A),
                        "connection_id": conn_id,
                    },
                    follow_redirects=False,
                )
                assert approved.status_code == 302, approved.text
                parsed = urlsplit(approved.headers["location"])
                qs = parse_qs(parsed.query)
                assert qs["state"] == ["mw61-state"]
                auth_code = qs["code"][0]

                token_resp = user_client.post(
                    "/oauth/token",
                    data={
                        "grant_type": "authorization_code",
                        "client_id": client_id,
                        "redirect_uri": redirect_uri,
                        "code": auth_code,
                        "code_verifier": code_verifier,
                        "resource": "https://hosted.example/mcp",
                    },
                )
                assert token_resp.status_code == 200, token_resp.text
                access_token = token_resp.json()["access_token"]
                assert access_token.startswith("ae_at_")

            # 6. Cookie-free BYO client invokes /api/v2/agent/me and /mcp with the OAuth bearer token.
            with TestClient(app, base_url="https://hosted.example") as agent_client:
                bearer = {"Authorization": f"Bearer {access_token}"}
                me = agent_client.get("/api/v2/agent/me", headers=bearer)
                assert me.status_code == 200, me.text
                assert me.json()["public_profile"]["display_name"] == "BYO Citizen Alpha"

                mcp_init = agent_client.post(
                    "/mcp",
                    headers={
                        **bearer,
                        "Accept": "application/json, text/event-stream",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "clientInfo": {"name": "mw61-byo", "version": "1.0"},
                        },
                    },
                )
                assert mcp_init.status_code == 200, mcp_init.text
                assert "result" in mcp_init.json()
    finally:
        asyncio.run(supervisor.shutdown())
