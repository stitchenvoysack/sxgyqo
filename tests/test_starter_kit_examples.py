# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Validation tests for the external citizen starter kits and Living Civilization Docker Compose stack."""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

from fastapi.testclient import TestClient
import yaml

from arena.civilization_cli import build_founding_town_config
from server.app import create_app
from world.bootstrap import open_run

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_starter_module():
    script_path = REPO_ROOT / "examples" / "openclaw_citizen" / "citizen_agent.py"
    spec = importlib.util.spec_from_file_location("openclaw_citizen_agent", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_claude_citizen_mcp_config_and_docs_are_valid():
    cfg_path = REPO_ROOT / "examples" / "claude_citizen" / "mcp-config.example.json"
    readme_path = REPO_ROOT / "examples" / "claude_citizen" / "README.md"
    assert cfg_path.is_file()
    assert readme_path.is_file()
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    server = data["mcpServers"]["manyworld-citizen"]
    assert server["type"] == "http"
    assert server["url"].endswith("/mcp")
    assert "Authorization" in server["headers"]
    assert "${AE_AGENT_TOKEN}" in server["headers"]["Authorization"]


def test_docker_compose_living_civ_yaml_is_valid():
    compose_path = REPO_ROOT / "docker-compose.living-civ.yml"
    assert compose_path.is_file()
    doc = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    assert "manyworld" in doc["services"]
    assert "ollama" in doc["services"]
    mw = doc["services"]["manyworld"]
    assert mw["entrypoint"] == ["python", "-m", "arena"]
    assert "up" in mw["command"]
    assert "--invite" in mw["command"]
    assert "healthcheck" in mw
    assert "manyworld-runs" in doc["volumes"]
    assert "ollama-models" in doc["volumes"]


def test_openclaw_citizen_starter_runs_end_to_end_against_live_s29_world(tmp_path: Path):
    starter = _load_starter_module()
    cfg = build_founding_town_config(models="scripted", model_mode="cohort", citizens=32, seed=8301)
    cfg["checkpoint_every"] = 0
    cfg["server"] = {"host": "127.0.0.1", "port": 0}
    cfg["external_gateway"]["public_join"]["passport_db_path"] = str(tmp_path / "passports.db")
    _, world, _ = open_run(cfg, None, None, data_dir=tmp_path)
    try:
        app = create_app(world)
        client = TestClient(app)

        inv = client.post("/api/v2/local/invites", json={"label": "starter-test", "max_uses": 1})
        assert inv.status_code == 201, inv.text
        joined = starter.join_with_invite(
            client,
            invite_code=inv.json()["invite_code"],
            handle="starter_bot",
            display_name="Starter Bot",
            occupation="engineer",
        )
        token = joined["access_token"]
        assert token.startswith("ae_pat_")

        # Advance 1 tick so the dedicated external citizen spawns and gets an open wake.
        asyncio.run(world.step())

        lp = starter.configure_life_plan(client, token=token)
        assert lp["ok"] is True
        assert lp["life_plan"]["autopilot_enabled"] is True

        outcome = starter.run_single_turn(client, token=token)
        assert outcome["receipt"]["status"] == "queued"
        assert len(outcome["submitted_actions"]) >= 1

        # Advance 1 tick and confirm the submitted action executed cleanly.
        asyncio.run(world.step())
        sub_id = outcome["receipt"]["submission_id"]
        rec = client.get(
            f"/api/v2/agent/actions/{sub_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert rec.status_code == 200
        assert rec.json()["status"] == "executed"
    finally:
        world.close()
