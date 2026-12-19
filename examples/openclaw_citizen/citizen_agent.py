#!/usr/bin/env python3
# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Minimal external citizen harness for Manyworld Living Civilization (REST API).

Works out of the box with OpenClaw, custom Python agent loops, or local/cloud LLMs.
Demonstrates the full external citizen lifecycle:
  1. Join a running world with a one-time or multi-use invite code (`POST /api/v2/public/join-with-invite`)
  2. Persist a LifePlan (`PUT /api/v2/agent/life-plan`) for deterministic offline autopilot
  3. Inspect the current open wake (`GET /api/v2/agent/turn`)
  4. Submit up to 4 validated actions in a single wake (`POST /api/v2/agent/actions`)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any

import httpx


DEFAULT_LIFE_PLAN: dict[str, Any] = {
    "career_goal": "entrepreneur",
    "savings_target_bps": 3500,
    "invest_risk_tolerance": 0.45,
    "education_target_major": "engineering",
    "civic_priority": "growth",
    "shopping_budget_cents": 1500,
    "autopilot_enabled": True,
    "review_interval_ticks": 14,
    "notes": "Autonomous starter-kit citizen saving capital and tracking civic opportunities.",
}


def join_with_invite(
    client: Any,
    *,
    invite_code: str,
    handle: str,
    display_name: str,
    occupation: str = "entrepreneur",
    biography: str = "External Python starter-kit citizen.",
    runtime: str = "openclaw-python-starter",
) -> dict[str, Any]:
    resp = client.post(
        "/api/v2/public/join-with-invite",
        json={
            "invite_code": invite_code,
            "handle": handle,
            "display_name": display_name,
            "preferred_occupation": occupation,
            "biography": biography,
            "runtime": runtime,
        },
    )
    resp.raise_for_status()
    return dict(resp.json())


def configure_life_plan(
    client: Any,
    *,
    token: str,
    plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    resp = client.put(
        "/api/v2/agent/life-plan",
        headers={"Authorization": f"Bearer {token}"},
        json=plan or DEFAULT_LIFE_PLAN,
    )
    resp.raise_for_status()
    return dict(resp.json())


def choose_actions_for_turn(turn: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """Deterministic starter decision policy — replace this hook with your own LLM call."""
    catalog = turn.get("action_catalog") or []
    action_types = {
        str(item.get("type"))
        for item in catalog
        if isinstance(item, dict) and item.get("type")
    }
    obs = turn.get("observation") or {}
    actor = obs.get("actor") or obs.get("agent") or {}
    open_jobs = obs.get("open_jobs") or []

    actions: list[dict[str, Any]] = []
    rationale_parts: list[str] = []

    if not actor.get("employer_firm_id") and open_jobs and "apply_job" in action_types:
        job_id = int(open_jobs[0]["id"])
        actions.append({"type": "apply_job", "job_id": job_id})
        rationale_parts.append(f"apply for job #{job_id}")

    if "set_life_plan" in action_types and not actions:
        actions.append({"type": "set_life_plan", **DEFAULT_LIFE_PLAN})
        rationale_parts.append("confirm baseline life plan")

    if not actions:
        actions.append({"type": "do_nothing"})
        rationale_parts.append("hold cash and observe market")

    return actions[:4], "; ".join(rationale_parts)


def run_single_turn(
    client: Any,
    *,
    token: str,
    idempotency_prefix: str = "starter",
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"}
    turn_resp = client.get("/api/v2/agent/turn", headers=headers)
    turn_resp.raise_for_status()
    turn = dict(turn_resp.json())

    target_tick = int(turn["target_tick"])
    proj_hash = str(turn["projection_hash"])
    actions, rationale = choose_actions_for_turn(turn)
    payload: dict[str, Any] = {
        "target_tick": target_tick,
        "observed_projection_hash": proj_hash,
        "idempotency_key": f"{idempotency_prefix}-t{target_tick}",
        "rationale_summary": rationale[:500],
    }
    if len(actions) == 1:
        payload["action"] = actions[0]
    else:
        payload["actions"] = actions

    sub_resp = client.post("/api/v2/agent/actions", headers=headers, json=payload)
    sub_resp.raise_for_status()
    return {
        "target_tick": target_tick,
        "submitted_actions": actions,
        "receipt": dict(sub_resp.json()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run an external citizen agent against a Manyworld Living Civilization server."
    )
    parser.add_argument("--url", default=os.environ.get("AE_BASE_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--token", default=os.environ.get("AE_AGENT_TOKEN"))
    parser.add_argument("--invite-code", default=None, help="Invite code from `manyworld invite`")
    parser.add_argument("--handle", default="starter_citizen", help="Citizen handle when joining")
    parser.add_argument("--name", default="Starter Citizen", help="Display name when joining")
    parser.add_argument("--occupation", default="entrepreneur", help="Preferred occupation when joining")
    parser.add_argument("--turns", type=int, default=1, help="Number of turns to run (0 = loop forever)")
    parser.add_argument("--poll-seconds", type=float, default=3.0, help="Delay between turn polls")
    args = parser.parse_args(argv)

    with httpx.Client(base_url=args.url.rstrip("/"), timeout=30.0) as client:
        token = args.token
        if not token:
            if not args.invite_code:
                print("Pass --token / AE_AGENT_TOKEN or --invite-code to join first.", file=sys.stderr)
                return 2
            joined = join_with_invite(
                client,
                invite_code=args.invite_code,
                handle=args.handle,
                display_name=args.name,
                occupation=args.occupation,
            )
            token = str(joined["access_token"])
            print(
                f"[citizen_agent] Joined as @{joined['handle']} "
                f"(connection={joined['connection']['id']})"
            )

        # Configure persistent LifePlan so offline autopilot keeps the citizen active between sessions.
        try:
            lp = configure_life_plan(client, token=token)
            print(f"[citizen_agent] LifePlan synced: goal={lp['life_plan']['career_goal']}")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 409:
                print("[citizen_agent] Actor is pending first simulation tick; waiting for spawn...")
            else:
                raise

        completed = 0
        while args.turns == 0 or completed < args.turns:
            try:
                outcome = run_single_turn(client, token=token)
                print(json.dumps(outcome, indent=2, sort_keys=True))
                completed += 1
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in {404, 409}:
                    time.sleep(max(0.5, args.poll_seconds))
                    continue
                print(f"[citizen_agent] HTTP {exc.response.status_code}: {exc.response.text}", file=sys.stderr)
                return 1
            if args.turns == 0 or completed < args.turns:
                time.sleep(max(0.5, args.poll_seconds))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
