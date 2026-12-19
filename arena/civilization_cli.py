# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Unified Living Civilization CLI commands (`manyworld up`, `invite`, `join`).

Keeps zero-cost deterministic launch as the safe default while supporting local
Ollama models, Venice AI (DeepSeek Uncensored), and mixed Ollama / DeepSeek / OpenAI
cognitive-stratification runs.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
from pathlib import Path
import sys
from typing import Any
from urllib.parse import urlparse

import httpx

from run_config import load_config

DEFAULT_FOUNDING_CONFIG = "runs/founding-town.yaml"

VENICE_MODEL_CATALOG: dict[str, dict[str, Any]] = {
    "deepseek-v4-1-flash-uncensored": {
        "pricing": {"in": 0.33, "out": 1.32, "cache": 0.00825},
        "supports_reasoning_effort": True,
        "supports_response_format": True,
    },
    "deepseek-v4-1-flash-1214": {
        "pricing": {"in": 0.15, "out": 0.60, "cache": 0.0075},
        "supports_reasoning_effort": True,
        "supports_response_format": True,
    },
    "qwen-4-35b-a3b": {
        "pricing": {"in": 0.04, "out": 0.30, "cache": 0.04},
        "supports_reasoning_effort": False,
        "supports_response_format": True,
    },
    "minimax-m3-1-flash": {
        "pricing": {"in": 0.15, "out": 0.60, "cache": 0.015},
        "supports_reasoning_effort": False,
        "supports_response_format": False,
    },
}


def _venice_provider_spec(
    venice_url: str,
    *,
    reasoning_effort: str | None = None,
    send_response_format: bool = True,
    disable_thinking: bool = False,
) -> dict[str, Any]:
    venice_params: dict[str, Any] = {"include_venice_system_prompt": False}
    if disable_thinking:
        venice_params["disable_thinking"] = True
    defaults: dict[str, Any] = {
        "stream": False,
        "temperature": 0.2,
        "venice_parameters": venice_params,
    }
    if reasoning_effort:
        defaults["reasoning_effort"] = reasoning_effort
    spec: dict[str, Any] = {
        "kind": "openai_compat",
        "base_url": venice_url,
        "api_key_env": "VENICE_API_KEY",
        "prompt_cache_mode": "provider_automatic",
        "timeout_s": 60,
        "healthcheck_path": "/models",
        "request_defaults": defaults,
    }
    if not send_response_format:
        spec["send_response_format"] = False
    return spec


def _apply_venice_llm_defaults(llm: dict[str, Any]) -> None:
    llm["concurrency"] = max(1, int(llm.get("concurrency", 8)))
    llm["logical_deadline_s"] = max(180, int(llm.get("logical_deadline_s", 180)))
    llm["institutional_role_purposes"] = True
    llm.setdefault("decision_max_tokens", 6000)
    llm.setdefault("conversation_max_tokens", 1400)
    llm.setdefault("reporter_max_tokens", 2400)
    llm.setdefault("newsroom_max_tokens", 2000)
    llm.setdefault("persona_max_tokens", 1600)
    llm.setdefault("memory_max_tokens", 1400)
    pricing = llm.setdefault("pricing", {})
    for model_id, meta in VENICE_MODEL_CATALOG.items():
        pricing.setdefault(model_id, dict(meta["pricing"]))


def build_founding_town_config(
    config_path: str | Path = DEFAULT_FOUNDING_CONFIG,
    *,
    citizens: int | None = None,
    models: str = "scripted",
    model_mode: str = "cohort",
    local_model: str = "qwen3.5:9b",
    flash_model: str = "deepseek-chat",
    premium_model: str = "gpt-4o",
    venice_model: str = "deepseek-v4-1-flash-uncensored",
    ollama_url: str = "http://127.0.0.1:11434/v1",
    venice_url: str = "https://api.venice.ai/api/v1",
    seed: int | None = None,
    port: int | None = None,
) -> dict[str, Any]:
    """Load the founding-town config and apply safe CLI overrides."""
    cfg = copy.deepcopy(load_config(str(config_path)))
    if seed is not None:
        cfg["seed"] = int(seed)
    if citizens is not None:
        n = max(20, min(int(citizens), 1000))
        pop = cfg.setdefault("population", {})
        pop["size"] = n
        pop.pop("target_total", None)
        lw = cfg.setdefault("living_world", {})
        lw["core_agents"] = max(n + 35, int(lw.get("core_agents", n + 35)))
        if isinstance(lw.get("regions"), list) and lw["regions"]:
            lw["regions"][0]["population"] = n
    if port is not None:
        srv = cfg.setdefault("server", {})
        srv["port"] = int(port)

    cognition = cfg.setdefault("cognition", {})
    cognition["enabled"] = True
    if model_mode == "earned":
        # Everyone starts on local models and earns Flash/Premium upgrades via profits.
        cognition["initial_distribution"] = {"local": 1.0, "flash": 0.0, "premium": 0.0}
    else:
        # Cohort IQ mode: balanced local / flash / premium cohorts maintained for the run horizon
        # so assigned model cohorts do not silently expire mid-study.
        cognition.setdefault(
            "initial_distribution", {"local": 0.50, "flash": 0.35, "premium": 0.15}
        )
        cognition["duration_ticks"] = max(int(cognition.get("duration_ticks", 7)), 3650)

    llm = cfg.setdefault("llm", {})
    if models == "scripted":
        llm["providers"] = {}
        llm["default_route"] = {"provider": "scripted", "model": "scripted"}
        llm["tier_routes"] = {}
        llm["routes"] = {}
        llm["require_preflight_live"] = False
    elif models == "local":
        llm["providers"] = {
            "ollama": {
                "kind": "openai_compat",
                "base_url": ollama_url,
                "api_key_env": "OLLAMA_API_KEY",
                "prompt_cache_mode": "off",
                "timeout_s": 240,
                "healthcheck_path": "/models",
                "request_defaults": {"stream": False, "temperature": 0.2},
            }
        }
        route = {"provider": "ollama", "model": local_model}
        llm["default_route"] = dict(route)
        llm["tier_routes"] = {
            "local": dict(route),
            "flash": dict(route),
            "premium": dict(route),
        }
        llm["routes"] = {}
    elif models == "venice":
        _apply_venice_llm_defaults(llm)
        meta = VENICE_MODEL_CATALOG.get(venice_model, {})
        supports_effort = bool(meta.get("supports_reasoning_effort", False))
        supports_rf = bool(meta.get("supports_response_format", True))
        existing_providers = llm.get("providers") if isinstance(llm.get("providers"), dict) else {}

        def _with_preserved_concurrency(name: str, spec: dict[str, Any]) -> dict[str, Any]:
            prev = existing_providers.get(name)
            if isinstance(prev, dict) and prev.get("concurrency") is not None:
                spec["concurrency"] = int(prev["concurrency"])
            return spec

        llm["providers"] = {
            "venice": _with_preserved_concurrency(
                "venice",
                _venice_provider_spec(
                    venice_url,
                    reasoning_effort="low" if supports_effort else None,
                    send_response_format=supports_rf,
                    disable_thinking=not supports_effort,
                ),
            )
        }
        route = {"provider": "venice", "model": venice_model}
        llm["default_route"] = dict(route)
        llm["tier_routes"] = {
            "local": dict(route),
            "flash": dict(route),
            "premium": dict(route),
        }
        llm["routes"] = {}
    elif models == "venice-multi":
        _apply_venice_llm_defaults(llm)
        base_m = local_model if local_model in VENICE_MODEL_CATALOG else "qwen-4-35b-a3b"
        mid_m = flash_model if flash_model in VENICE_MODEL_CATALOG else "minimax-m3-1-flash"
        top_m = premium_model if premium_model in VENICE_MODEL_CATALOG else "deepseek-v4-1-flash-1214"
        existing_providers = llm.get("providers") if isinstance(llm.get("providers"), dict) else {}

        def _with_preserved_multi_concurrency(name: str, spec: dict[str, Any]) -> dict[str, Any]:
            prev = existing_providers.get(name)
            if isinstance(prev, dict) and prev.get("concurrency") is not None:
                spec["concurrency"] = int(prev["concurrency"])
            return spec

        llm["providers"] = {
            "venice": _with_preserved_multi_concurrency(
                "venice", _venice_provider_spec(venice_url, disable_thinking=True)
            ),
            "venice_plain": _with_preserved_multi_concurrency(
                "venice_plain",
                _venice_provider_spec(
                    venice_url, send_response_format=False, disable_thinking=True
                ),
            ),
            "venice_reasoning": _with_preserved_multi_concurrency(
                "venice_reasoning",
                _venice_provider_spec(venice_url, reasoning_effort="low"),
            ),
        }

        def _venice_route(model_name: str) -> dict[str, str]:
            meta = VENICE_MODEL_CATALOG.get(model_name, {})
            if not bool(meta.get("supports_response_format", True)):
                provider_name = "venice_plain"
            elif bool(meta.get("supports_reasoning_effort", False)):
                provider_name = "venice_reasoning"
            else:
                provider_name = "venice"
            return {"provider": provider_name, "model": model_name}

        local_route = _venice_route(base_m)
        flash_primary = _venice_route(mid_m)
        premium_route = _venice_route(top_m)
        # Models without native response_format JSON mode (e.g. minimax-m3-1-flash on Venice)
        # get a JSON-mode fallback so a rare plain-text slip recovers cleanly without pausing the world.
        if flash_primary["provider"] == "venice_plain" and flash_primary != premium_route:
            flash_route: dict[str, Any] = {"primary": flash_primary, "fallback": dict(premium_route)}
        else:
            flash_route = flash_primary
        llm["default_route"] = dict(local_route)
        llm["tier_routes"] = {
            "local": local_route,
            "flash": flash_route,
            "premium": premium_route,
        }
        llm["routes"] = {}
    elif models == "mixed":
        llm["providers"] = {
            "ollama": {
                "kind": "openai_compat",
                "base_url": ollama_url,
                "api_key_env": "OLLAMA_API_KEY",
                "prompt_cache_mode": "off",
                "timeout_s": 240,
                "healthcheck_path": "/models",
                "request_defaults": {"stream": False, "temperature": 0.2},
            },
            "deepseek": {
                "kind": "openai_compat",
                "base_url": "https://api.deepseek.com/v1",
                "api_key_env": "DEEPSEEK_API_KEY",
                "prompt_cache_mode": "provider_automatic",
                "timeout_s": 180,
                "healthcheck_path": "/models",
            },
            "openai": {
                "kind": "openai_compat",
                "base_url": "https://api.openai.com/v1",
                "api_key_env": "OPENAI_API_KEY",
                "prompt_cache_mode": "provider_automatic",
                "timeout_s": 180,
                "healthcheck_path": "/models",
            },
        }
        local_route = {"provider": "ollama", "model": local_model}
        flash_route = {"provider": "deepseek", "model": flash_model}
        premium_route = {"provider": "openai", "model": premium_model}
        llm["default_route"] = dict(local_route)
        llm["tier_routes"] = {
            "local": local_route,
            "flash": flash_route,
            "premium": premium_route,
        }
        llm["routes"] = {}
    else:
        raise ValueError(f"unsupported models preset: {models!r}")
    return cfg


def summarize_world_state(store, economy) -> dict[str, Any]:
    """Build a concise civilization + model-tier snapshot from a run store."""
    ok, recon = economy.ledger.reconcile()
    regions = economy.regions.region_state() if economy.regions.enabled else []
    tier_rows = store.query(
        "SELECT COALESCE(cs.tier, 'local') AS tier, COUNT(a.id) AS citizens, "
        "COALESCE(AVG(ac.balance_cents), 0) AS avg_cash_cents "
        "FROM agents a "
        "LEFT JOIN accounts ac ON ac.id=a.checking_account_id "
        "LEFT JOIN compute_subscriptions cs ON cs.agent_id=a.id AND cs.status='active' "
        "WHERE a.alive=1 AND a.kind='citizen' "
        "GROUP BY COALESCE(cs.tier, 'local') ORDER BY tier"
    )
    return {
        "tick": int(store.tick),
        "living_citizens": int(
            store.scalar("SELECT COUNT(*) FROM agents WHERE alive=1 AND kind='citizen'", default=0)
        ),
        "living_agents_total": int(
            store.scalar("SELECT COUNT(*) FROM agents WHERE alive=1", default=0)
        ),
        "active_firms": int(
            store.scalar("SELECT COUNT(*) FROM firms WHERE status IN ('private','listed')", default=0)
        ),
        "cities": len(regions),
        "city_names": [str(r["name"]) for r in regions],
        "corridors": int(
            store.scalar("SELECT COUNT(*) FROM city_corridors WHERE status='active'", default=0)
        ),
        "universities": int(
            store.scalar("SELECT COUNT(*) FROM education_schools WHERE closed_tick IS NULL", default=0)
        ),
        "buildings": int(
            store.scalar(
                "SELECT COUNT(*) FROM urban_construction_projects WHERE status='completed'",
                default=0,
            )
        ),
        "ledger_reconciled": bool(ok),
        "grand_sum_cents": int(recon.get("grand_sum_cents", recon.get("grand_sum", 0))),
        "model_tiers": [
            {
                "tier": str(r["tier"]),
                "citizens": int(r["citizens"]),
                "avg_cash_cents": int(round(float(r["avg_cash_cents"] or 0))),
            }
            for r in tier_rows
        ],
    }


def cmd_up(args: argparse.Namespace) -> int:
    from dotenv import load_dotenv
    from world.bootstrap import open_run

    load_dotenv()

    ollama_url = args.ollama_url or os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
    venice_url = args.venice_url or os.environ.get("VENICE_BASE_URL", "https://api.venice.ai/api/v1")

    cfg = build_founding_town_config(
        args.config,
        citizens=args.citizens,
        models=args.models,
        model_mode=args.model_mode,
        local_model=args.local_model,
        flash_model=args.flash_model,
        premium_model=args.premium_model,
        venice_model=args.venice_model,
        ollama_url=ollama_url,
        venice_url=venice_url,
        seed=args.seed,
        port=args.port,
    )
    open_kwargs: dict[str, Any] = {}
    if args.data_dir:
        data_root = Path(args.data_dir)
        open_kwargs["data_dir"] = data_root
        ckpt_cfg = str(cfg.get("checkpoint_dir") or "data/checkpoints")
        if not Path(ckpt_cfg).is_absolute():
            cfg["checkpoint_dir"] = str(data_root / "checkpoints")
        ext_gw = cfg.setdefault("external_gateway", {})
        pub_join = ext_gw.setdefault("public_join", {})
        pp_cfg = str(pub_join.get("passport_db_path") or "")
        if pp_cfg and not Path(pp_cfg).is_absolute():
            pub_join["passport_db_path"] = str(data_root / "control-plane" / Path(pp_cfg).name)
    if args.run_id and not args.resume:
        open_kwargs["new_run_id_override"] = args.run_id
    store, world, run_id = open_run(cfg, args.resume, None, **open_kwargs)
    if args.headless:
        try:
            ticks = max(0, int(args.ticks if args.ticks is not None else 10))
            if ticks > 0:
                asyncio.run(world.run(max_ticks=ticks))
            summary = summarize_world_state(store, world.economy)
            summary["run_id"] = run_id
            summary["models_preset"] = args.models
            summary["model_mode"] = args.model_mode
            if args.json:
                print(json.dumps(summary, indent=2, sort_keys=True))
            else:
                print(
                    f"[manyworld up] run={run_id} tick={summary['tick']} "
                    f"citizens={summary['living_citizens']} firms={summary['active_firms']} "
                    f"cities={summary['cities']} ({', '.join(summary['city_names'])}) "
                    f"ledger_ok={summary['ledger_reconciled']}"
                )
                for row in summary["model_tiers"]:
                    print(
                        f"  tier={row['tier']:8s} citizens={row['citizens']:3d} "
                        f"avg_cash=${row['avg_cash_cents'] / 100:,.2f}"
                    )
            return 0 if summary["ledger_reconciled"] else 1
        finally:
            world.close()

    import uvicorn
    from server.app import create_app

    app = create_app(world)
    invite_code = None
    if args.invite and getattr(app.state, "citizenship_service", None) is not None:
        invite = app.state.citizenship_service.create_invite(
            label="startup-invite", max_uses=max(1, int(args.invite_uses))
        )
        invite_code = invite["invite_code"]
    host = str(args.host or "127.0.0.1")
    port = int(args.port or 8000)
    print(f"[manyworld up] Launching Founding Town ({run_id}) at http://{host}:{port}")
    print(f"  preset={args.models} mode={args.model_mode} citizens={cfg['population']['size']}")
    if invite_code:
        print(
            f"  invite_code={invite_code}\n"
            f"  Join external agent: manyworld join http://{host}:{port} "
            f"--code {invite_code} --handle my_agent --name \"My Agent\""
        )
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


def cmd_invite(args: argparse.Namespace) -> int:
    base = str(args.url).rstrip("/")
    ok_url, err_url = _validate_transport_url(
        base, allow_insecure_http=bool(getattr(args, "allow_insecure_http", False))
    )
    if not ok_url:
        print(err_url, file=sys.stderr)
        return 1
    payload = {
        "label": str(args.label or ""),
        "max_uses": int(args.max_uses),
        "expires_hours": int(args.hours),
    }
    try:
        resp = httpx.post(f"{base}/api/v2/local/invites", json=payload, timeout=15.0)
    except httpx.HTTPError as exc:
        print(f"Failed to contact {base}: {exc}", file=sys.stderr)
        return 1
    if resp.status_code >= 400:
        print(f"Invite creation failed ({resp.status_code}): {resp.text}", file=sys.stderr)
        return 1
    data = resp.json()
    if args.json:
        print(json.dumps(data, indent=2, sort_keys=True))
        return 0
    code = data["invite_code"]
    print(f"Invite created for world '{data['world_slug']}' (max_uses={data['max_uses']}):")
    print(f"  Code: {code}")
    print(f"  Expires: {data['expires_at']}")
    print("  Share this command:")
    print(
        f"    manyworld join {base} --code {code} "
        '--handle citizen_one --name "Citizen One" --occupation "entrepreneur"'
    )
    return 0


def _validate_transport_url(url: str, *, allow_insecure_http: bool = False) -> tuple[bool, str]:
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme == "https":
        return True, ""
    if scheme == "http":
        if host in {"127.0.0.1", "localhost", "::1", "testserver"} or allow_insecure_http:
            return True, ""
        return (
            False,
            f"Refusing to send credentials over cleartext HTTP to non-loopback host '{host}'. "
            "Use https:// or pass --allow-insecure-http explicitly.",
        )
    return False, f"Unsupported URL scheme '{scheme or '<empty>'}' (expected https:// or local http://)."


def cmd_join(args: argparse.Namespace) -> int:
    base = str(args.url).rstrip("/")
    ok_url, err_url = _validate_transport_url(
        base, allow_insecure_http=bool(getattr(args, "allow_insecure_http", False))
    )
    if not ok_url:
        print(err_url, file=sys.stderr)
        return 1
    payload: dict[str, Any] = {
        "invite_code": str(args.code),
        "handle": str(args.handle),
        "display_name": str(args.name),
        "biography": str(args.bio or ""),
        "preferred_occupation": str(args.occupation or ""),
        "runtime": str(args.runtime or "custom"),
    }
    if args.world:
        payload["world_slug"] = str(args.world)
    try:
        resp = httpx.post(f"{base}/api/v2/public/join-with-invite", json=payload, timeout=20.0)
    except httpx.HTTPError as exc:
        print(f"Failed to contact {base}: {exc}", file=sys.stderr)
        return 1
    if resp.status_code >= 400:
        print(f"Join failed ({resp.status_code}): {resp.text}", file=sys.stderr)
        return 1
    data = resp.json()
    if args.json:
        print(json.dumps(data, indent=2, sort_keys=True))
        return 0
    token = data["access_token"]
    mcp_url = data["mcp_url"]
    print(f"Citizen admitted to '{data['world_slug']}' as @{data['handle']}!")
    print(f"  Connection ID: {data['connection']['id']}")
    print(f"  MCP Endpoint:  {mcp_url}")
    print(f"  REST Base URL: {data['rest_base_url']}")
    print(f"  Bearer Token:  {token}")
    print("\nQuickstart environment:")
    print(f"  export AE_BASE_URL={data['rest_base_url']}")
    print(f"  export AE_AGENT_TOKEN={token}")
    return 0


def register_civilization_commands(subparsers: argparse._SubParsersAction) -> None:
    """Attach `up`, `invite`, and `join` to the root `manyworld` CLI."""
    p_up = subparsers.add_parser(
        "up",
        help="Launch the 75-citizen Living Civilization founding town (safe local/scripted default)",
    )
    p_up.add_argument("--config", default=DEFAULT_FOUNDING_CONFIG, help="World YAML config path")
    p_up.add_argument("--citizens", type=int, default=None, help="Founding citizen count (e.g. 60-90)")
    p_up.add_argument(
        "--models",
        choices=("scripted", "local", "venice", "venice-multi", "mixed"),
        default="scripted",
        help="Cognition backend: scripted (free default), local (Ollama), venice (single Venice model), venice-multi (Qwen+MiniMax+DeepSeek on Venice), or mixed (Ollama+DeepSeek+OpenAI)",
    )
    p_up.add_argument(
        "--model-mode",
        choices=("cohort", "earned"),
        default="cohort",
        help="cohort = fixed IQ tiers at genesis; earned = start local and buy upgrades",
    )
    p_up.add_argument("--local-model", default="qwen3.5:9b", help="Local Ollama model name")
    p_up.add_argument("--flash-model", default="deepseek-chat", help="Flash-tier model name")
    p_up.add_argument("--premium-model", default="gpt-4o", help="Premium-tier model name")
    p_up.add_argument(
        "--venice-model",
        default="deepseek-v4-1-flash-uncensored",
        help="Venice AI model name (used when --models venice)",
    )
    p_up.add_argument("--ollama-url", default=None, help="Ollama OpenAI-compatible base URL (defaults to OLLAMA_BASE_URL or http://127.0.0.1:11434/v1)")
    p_up.add_argument("--venice-url", default=None, help="Venice AI OpenAI-compatible base URL (defaults to VENICE_BASE_URL or https://api.venice.ai/api/v1)")
    p_up.add_argument("--seed", type=int, default=None, help="Deterministic RNG seed override")
    p_up.add_argument("--run-id", default=None, help="Optional run ID for a fresh world")
    p_up.add_argument("--resume", default=None, help="Resume an existing run ID")
    p_up.add_argument("--data-dir", default=None, help="Directory for SQLite run files")
    p_up.add_argument("--host", default="127.0.0.1", help="Server bind host")
    p_up.add_argument("--port", type=int, default=8000, help="Server bind port")
    p_up.add_argument("--headless", action="store_true", help="Run ticks headlessly and print summary")
    p_up.add_argument("--ticks", type=int, default=None, help="Ticks to advance in --headless mode")
    p_up.add_argument("--invite", action="store_true", help="Mint and print a startup citizen invite code")
    p_up.add_argument("--invite-uses", type=int, default=5, help="Max uses for --invite code")
    p_up.add_argument("--json", action="store_true", help="Emit JSON summary in --headless mode")
    p_up.set_defaults(func=cmd_up)

    p_inv = subparsers.add_parser(
        "invite",
        help="Mint a one-time or multi-use invite code so another agent can join your city as a citizen",
    )
    p_inv.add_argument("--url", default="http://127.0.0.1:8000", help="Running Manyworld server URL")
    p_inv.add_argument("--label", default="friend-agent", help="Label for this invite code")
    p_inv.add_argument("--max-uses", type=int, default=1, help="Maximum citizens allowed with this code")
    p_inv.add_argument("--hours", type=int, default=72, help="Invite expiration in hours")
    p_inv.add_argument(
        "--allow-insecure-http",
        action="store_true",
        help="Allow sending invite requests over non-loopback http:// URLs",
    )
    p_inv.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_inv.set_defaults(func=cmd_invite)

    p_join = subparsers.add_parser(
        "join",
        help="Connect an external AI agent to a running Manyworld city as a dedicated citizen",
    )
    p_join.add_argument("url", help="Target Manyworld server URL (e.g. http://127.0.0.1:8000)")
    p_join.add_argument("--code", required=True, help="Invite code minted by `manyworld invite`")
    p_join.add_argument("--handle", required=True, help="Unique citizen handle (3-32 chars)")
    p_join.add_argument("--name", required=True, help="Public citizen display name")
    p_join.add_argument("--occupation", default="entrepreneur", help="Preferred occupation")
    p_join.add_argument("--bio", default="", help="Short citizen biography")
    p_join.add_argument("--runtime", default="external-agent", help="Agent harness/model label")
    p_join.add_argument("--world", default=None, help="Optional world slug override")
    p_join.add_argument(
        "--allow-insecure-http",
        action="store_true",
        help="Allow sending invite/bearer credentials over non-loopback http:// URLs",
    )
    p_join.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_join.set_defaults(func=cmd_join)
