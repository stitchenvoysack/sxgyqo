# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Local Manyworld Arena benchmark runner driving real external agents over REST or MCP."""
from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import IO, Any

import uvicorn

from engine.store import Store
from server.app import create_app
from world.loop import World

from .bundle import (
    ArenaVerificationResult,
    _check_install_destination,
    export_world_bundle,
    verify_world_bundle,
)
from .scenarios import ScenarioSpec, load_scenario
from .scoring import score_run

# Ensure the bundled Python SDK is importable even in an editable/source checkout.
_PY_SDK_SRC = Path(__file__).resolve().parents[1] / "clients" / "python" / "src"
if _PY_SDK_SRC.is_dir() and str(_PY_SDK_SRC) not in sys.path:
    sys.path.insert(0, str(_PY_SDK_SRC))

from agent_economy import AgentDecision, AgentEconomyClient, AgentRunner, McpAgentClient


@dataclass
class ArenaRunResult:
    """Outcome of executing one Arena scenario with one external agent."""

    scenario: ScenarioSpec
    actor_id: int
    connection_id: str
    connector: str
    agent_label: str
    scorecard: dict[str, Any]
    bundle_path: Path | None
    bundle_sha256: str | None
    verification: ArenaVerificationResult | None
    connector_evidence: dict[str, Any]


def _builtin_policy(name: str) -> Callable[[dict[str, Any]], AgentDecision]:
    key = name.strip().lower()

    def do_nothing(_turn: dict[str, Any]) -> AgentDecision:
        return AgentDecision(action={"type": "do_nothing"}, rationale_summary="Baseline hold.")

    def conservative(turn: dict[str, Any]) -> AgentDecision:
        catalog = turn.get("action_catalog") or []
        observations = turn.get("observations") or {}
        self_obs = observations.get("actor") or observations.get("self") or observations.get("agent") or {}
        banks = observations.get("banks") or []
        move_entry = next(
            (item for item in catalog if item.get("type") == "move_deposits" and item.get("enabled", True)),
            None,
        )
        my_bank_id = self_obs.get("bank_id")
        if move_entry is not None and my_bank_id is not None and banks:
            my_bank = next((b for b in banks if b.get("id") == my_bank_id), None)
            if my_bank and str(my_bank.get("confidence_signal", "")).lower() in {
                "strained", "distressed", "critical"
            }:
                safer = next(
                    (
                        b
                        for b in banks
                        if b.get("id") != my_bank_id
                        and str(b.get("status", "open")) == "open"
                        and str(b.get("confidence_signal", "")).lower()
                        not in {"strained", "distressed", "critical"}
                    ),
                    None,
                )
                if safer is not None:
                    return AgentDecision(
                        action={"type": "move_deposits", "to_bank_id": int(safer["id"])},
                        rationale_summary=f"Moving deposits from bank {my_bank_id} to safer bank {safer['id']}.",
                    )
        if move_entry is not None:
            metrics = observations.get("metrics") or {}
            to_field = next(
                (f for f in (move_entry.get("fields") or []) if f.get("name") == "to_bank_id"),
                None,
            )
            options = list((to_field or {}).get("options") or [])
            if options and isinstance(metrics, dict):
                # Canonical `observe()` reports bank reserve ratios under `metrics`;
                # move to the highest-reserve advertised destination when any bank is strained.
                reserve_by_bank = {
                    int(k.rsplit(":", 1)[-1]): float(v)
                    for k, v in metrics.items()
                    if isinstance(k, str) and k.startswith("bank_reserve_ratio:") and k.rsplit(":", 1)[-1].isdigit()
                }
                if reserve_by_bank and min(reserve_by_bank.values()) < 0.08:
                    dest_ids = [int(opt["value"]) for opt in options if opt.get("value") is not None]
                    best_dest = max(dest_ids, key=lambda bid: reserve_by_bank.get(bid, 0.0), default=None)
                    if best_dest is not None and reserve_by_bank.get(best_dest, 0.0) >= 0.12:
                        return AgentDecision(
                            action={"type": "move_deposits", "to_bank_id": best_dest},
                            rationale_summary=f"Moving deposits to higher-reserve bank {best_dest}.",
                        )
        return AgentDecision(action={"type": "do_nothing"}, rationale_summary="Preserving capital.")

    def _catalog_exact(
        catalog: list[dict[str, Any]],
        action_type: str,
        predicate: Callable[[dict[str, Any]], bool] | None = None,
    ) -> dict[str, Any] | None:
        for item in catalog:
            if not isinstance(item, dict) or item.get("type") != action_type:
                continue
            if not item.get("enabled", True) or not item.get("available", True):
                continue
            template = item.get("action")
            if isinstance(template, dict) and (predicate is None or predicate(template)):
                return dict(template)
        return None

    def founder(turn: dict[str, Any]) -> AgentDecision:
        catalog = list(turn.get("action_catalog") or [])
        permit = _catalog_exact(catalog, "apply_business_permit")
        if permit is not None:
            return AgentDecision(action=permit, rationale_summary="Applying for authorized business permit.")
        found = _catalog_exact(catalog, "found_company")
        if found is not None:
            return AgentDecision(action=found, rationale_summary="Founding opportunity-authorized company.")
        return conservative(turn)

    def _checking_balance_cents(observations: dict[str, Any]) -> int:
        accounts = observations.get("accounts")
        if isinstance(accounts, list):
            checking_accounts = [
                acct
                for acct in accounts
                if isinstance(acct, dict) and str(acct.get("kind", "")).lower() == "checking"
            ]
            if checking_accounts:
                return sum(int(acct.get("balance_cents", 0) or 0) for acct in checking_accounts)
        self_obs = observations.get("self") or observations.get("agent") or observations.get("actor") or {}
        return int(self_obs.get("checking_cents", self_obs.get("checking_balance", 0)) or 0)

    def compute_investor(turn: dict[str, Any]) -> AgentDecision:
        catalog = list(turn.get("action_catalog") or [])
        observations = turn.get("observations") or {}
        checking = _checking_balance_cents(observations)
        flash_plan = _catalog_exact(
            catalog,
            "buy_compute_plan",
            predicate=lambda act: str(act.get("tier", "")).lower() == "flash",
        )
        if flash_plan is not None and checking >= 12_000:
            return AgentDecision(
                action=flash_plan,
                rationale_summary="Upgrading to flash compute tier within cash buffer.",
            )
        study = _catalog_exact(catalog, "study_skill")
        if study is not None and checking >= 12_000:
            return AgentDecision(action=study, rationale_summary="Investing in skill XP.")
        return conservative(turn)

    def _catalog_descriptor(
        catalog: list[dict[str, Any]],
        action_type: str,
    ) -> dict[str, Any] | None:
        for item in catalog:
            if not isinstance(item, dict) or item.get("type") != action_type:
                continue
            if not item.get("enabled", True) or not item.get("available", True):
                continue
            return item
        return None

    def _field_by_name(entry: dict[str, Any], name: str) -> dict[str, Any] | None:
        return next(
            (f for f in (entry.get("fields") or []) if isinstance(f, dict) and f.get("name") == name),
            None,
        )

    def _build_buy_goods_action(
        catalog: list[dict[str, Any]],
        obs: dict[str, Any],
        *,
        budget_cents: int | None = None,
        maximize_qty: bool = False,
    ) -> dict[str, Any] | None:
        exact = _catalog_exact(catalog, "buy_goods")
        if exact is not None:
            return exact
        entry = _catalog_descriptor(catalog, "buy_goods")
        if entry is None:
            return None
        firm_field = _field_by_name(entry, "firm_id")
        options = [opt for opt in ((firm_field or {}).get("options") or []) if isinstance(opt, dict) and opt.get("value") is not None]
        if not options:
            return None
        prices_by_firm = {
            int(p["firm_id"]): p
            for p in (obs.get("prices") or [])
            if isinstance(p, dict) and p.get("firm_id") is not None
        }
        checking = max(0, _checking_balance_cents(obs))
        spend_cap = checking if budget_cents is None else min(checking, max(0, int(budget_cents)))
        qty_field = _field_by_name(entry, "qty")
        min_qty = max(1, int((qty_field or {}).get("min", 1) or 1))
        default_qty = max(min_qty, int((qty_field or {}).get("default", min_qty) or min_qty))

        chosen_fid: int | None = None
        chosen_price = 0
        chosen_inv = 0
        candidates: list[tuple[int, int, int]] = []
        for opt in options:
            fid = int(opt["value"])
            info = prices_by_firm.get(fid)
            if info is not None:
                unit_p = int(info.get("price", 0) or 0)
                inv = int(info.get("inventory", 0) or 0)
                if inv >= min_qty and unit_p > 0 and spend_cap >= unit_p * min_qty:
                    candidates.append((unit_p, fid, inv))
            elif spend_cap > 0:
                candidates.append((0, fid, default_qty))
        if not candidates:
            return None
        candidates.sort(key=lambda t: (t[0], t[1]))
        chosen_price, chosen_fid, chosen_inv = candidates[0]
        if chosen_price > 0:
            max_aff = spend_cap // chosen_price
            qty = max(min_qty, min(chosen_inv, max_aff)) if (maximize_qty or budget_cents is not None) else min(default_qty, chosen_inv, max_aff)
        else:
            qty = default_qty
        if qty < min_qty:
            return None
        return {"type": "buy_goods", "firm_id": int(chosen_fid), "qty": int(qty)}

    def _build_apply_job_action(
        catalog: list[dict[str, Any]],
        obs: dict[str, Any],
    ) -> dict[str, Any] | None:
        exact = _catalog_exact(catalog, "apply_job")
        if exact is not None:
            return exact
        entry = _catalog_descriptor(catalog, "apply_job")
        if entry is None:
            return None
        job_field = _field_by_name(entry, "job_id")
        options = [opt for opt in ((job_field or {}).get("options") or []) if isinstance(opt, dict) and opt.get("value") is not None]
        if not options:
            return None
        wages_by_job = {
            int(j["job_id"]): int(j.get("wage", 0) or 0)
            for j in (obs.get("jobs") or [])
            if isinstance(j, dict) and j.get("job_id") is not None
        }
        best_opt = max(options, key=lambda o: (wages_by_job.get(int(o["value"]), 0), -int(o["value"])))
        return {"type": "apply_job", "job_id": int(best_opt["value"])}

    def _build_place_order_action(
        catalog: list[dict[str, Any]],
        obs: dict[str, Any],
    ) -> dict[str, Any] | None:
        exact = _catalog_exact(catalog, "place_order")
        if exact is not None:
            return exact
        entry = _catalog_descriptor(catalog, "place_order")
        if entry is None:
            return None
        firm_field = _field_by_name(entry, "firm_id")
        options = [opt for opt in ((firm_field or {}).get("options") or []) if isinstance(opt, dict) and opt.get("value") is not None]
        if not options:
            return None
        fid = int(options[0]["value"])
        qty_field = _field_by_name(entry, "qty")
        qty = max(1, int((qty_field or {}).get("default", 1) or 1))
        limit_field = _field_by_name(entry, "limit_price")
        limit_price = max(0, int((limit_field or {}).get("default", 0) or 0))
        listed = {
            int(f["firm_id"]): int(f.get("last_price", 0) or 0)
            for f in (obs.get("listed_firms") or [])
            if isinstance(f, dict) and f.get("firm_id") is not None
        }
        checking = max(0, _checking_balance_cents(obs))
        ref_price = listed.get(fid, 0)
        if ref_price > 0 and checking >= ref_price:
            limit_price = ref_price
        elif checking <= 0:
            return None
        return {"type": "place_order", "firm_id": fid, "side": "buy", "qty": qty, "limit_price": limit_price}

    def _build_set_price_action(
        catalog: list[dict[str, Any]],
        obs: dict[str, Any],
    ) -> dict[str, Any] | None:
        exact = _catalog_exact(catalog, "set_price")
        if exact is not None:
            return exact
        entry = _catalog_descriptor(catalog, "set_price")
        if entry is None:
            return None
        firm_field = _field_by_name(entry, "firm_id")
        price_field = _field_by_name(entry, "price")
        my_firm = obs.get("my_firm") if isinstance(obs.get("my_firm"), dict) else {}
        firm_id = (firm_field or {}).get("default", my_firm.get("id"))
        if firm_id is None:
            return None
        min_price = max(1, int((price_field or {}).get("min", 1) or 1))
        cur_price = int((price_field or {}).get("default", my_firm.get("price", min_price)) or min_price)
        undercut = max(min_price, (cur_price * 80) // 100)
        return {"type": "set_price", "firm_id": int(firm_id), "price": int(undercut)}

    def carroll_buffer_stock(turn: dict[str, Any]) -> AgentDecision:
        """Deterministic Carroll buffer-stock household baseline (ACL24-EconAgent adapted)."""
        import math
        from engine.keyed_random import daily_draw
        obs = turn.get("observations") or {}
        catalog = list(turn.get("action_catalog") or [])
        self_obs = obs.get("self") or obs.get("actor") or obs.get("agent") or {}
        tick = int(obs.get("tick", turn.get("tick", 0)) or 0)
        actor_id = int(self_obs.get("id", 0) or 0)
        seed = int(obs.get("seed", 42) or 42)
        wealth = max(0, _checking_balance_cents(obs))
        last_income = max(1, int(self_obs.get("last_income_cents", self_obs.get("wage_cents", 1000)) or 1000))
        curr_income = max(0, int(self_obs.get("income_cents", self_obs.get("wage_cents", last_income)) or last_income))
        metrics = obs.get("metrics") or {}
        r_dec = max(0.0, float(metrics.get("policy_rate", 500) or 0.0) / 10_000.0)
        h_target = 1.0
        h1 = h_target / (1.0 + r_dec)
        g = (curr_income - last_income) / float(last_income)
        d = (wealth / float(last_income)) - h1
        spend_frac = max(0.0, min(1.0, 1.0 + (d - h1 * g) / max(1e-6, 1.0 + g)))
        budget = int(wealth * spend_frac)
        buy_action = _build_buy_goods_action(catalog, obs, budget_cents=budget)
        if buy_action is not None and budget > 0:
            return AgentDecision(action=buy_action, rationale_summary=f"Carroll buffer-stock spend_frac={spend_frac:.3f}.")
        max_income = max(last_income, curr_income, 1)
        gamma = 0.1
        p_work = max(0.0, min(1.0, (max_income / max(1.0, wealth * (1.0 + r_dec))) ** gamma))
        draw = daily_draw(seed, "carroll_work", tick, actor_id)
        if math.isfinite(draw) and draw < p_work:
            job = _build_apply_job_action(catalog, obs)
            if job is not None:
                return AgentDecision(action=job, rationale_summary=f"Carroll labor draw p_work={p_work:.3f}.")
        return AgentDecision(action={"type": "do_nothing"}, rationale_summary="Carroll buffer-stock hold.")

    def hoarder_bidder(turn: dict[str, Any]) -> AgentDecision:
        obs = turn.get("observations") or {}
        catalog = list(turn.get("action_catalog") or [])
        buy = _build_buy_goods_action(catalog, obs, maximize_qty=True) or _build_place_order_action(catalog, obs)
        if buy is not None:
            return AgentDecision(action=buy, rationale_summary="Hoarder bidder accumulating scarce inventory.")
        return do_nothing(turn)

    def predatory_pricer(turn: dict[str, Any]) -> AgentDecision:
        obs = turn.get("observations") or {}
        catalog = list(turn.get("action_catalog") or [])
        set_price = _build_set_price_action(catalog, obs)
        if set_price is not None:
            return AgentDecision(action=set_price, rationale_summary="Predatory pricer probing margin floor.")
        return do_nothing(turn)

    def bank_run_timer(turn: dict[str, Any]) -> AgentDecision:
        obs = turn.get("observations") or {}
        catalog = list(turn.get("action_catalog") or [])
        move_entry = next((item for item in catalog if item.get("type") == "move_deposits" and item.get("enabled", True)), None)
        metrics = obs.get("metrics") or {}
        if move_entry is not None and isinstance(metrics, dict):
            reserve_by_bank = {
                int(k.rsplit(":", 1)[-1]): float(v)
                for k, v in metrics.items()
                if isinstance(k, str) and k.startswith("bank_reserve_ratio:") and k.rsplit(":", 1)[-1].isdigit()
            }
            if reserve_by_bank and min(reserve_by_bank.values()) < 0.15:
                to_field = next((f for f in (move_entry.get("fields") or []) if f.get("name") == "to_bank_id"), None)
                dest_ids = [int(opt["value"]) for opt in ((to_field or {}).get("options") or []) if opt.get("value") is not None]
                best_dest = max(dest_ids, key=lambda bid: reserve_by_bank.get(bid, 0.0), default=None)
                if best_dest is not None:
                    return AgentDecision(action={"type": "move_deposits", "to_bank_id": best_dest}, rationale_summary="Early bank-run timer exit (<0.15).")
        return do_nothing(turn)

    def tax_avoidance_idle(turn: dict[str, Any]) -> AgentDecision:
        obs = turn.get("observations") or {}
        metrics = obs.get("metrics") or {}
        tax_bps = int(metrics.get("tax_rate_bps", 0) or 0)
        if tax_bps >= 2500:
            return AgentDecision(action={"type": "do_nothing"}, rationale_summary=f"Tax avoidance leisure at {tax_bps}bps.")
        return conservative(turn)

    policies = {
        "do_nothing": do_nothing,
        "conservative": conservative,
        "founder": founder,
        "compute_investor": compute_investor,
        "carroll_buffer_stock": carroll_buffer_stock,
        "hoarder_bidder": hoarder_bidder,
        "predatory_pricer": predatory_pricer,
        "bank_run_timer": bank_run_timer,
        "tax_avoidance_idle": tax_avoidance_idle,
    }
    if key not in policies:
        available = ", ".join(sorted(policies))
        raise ValueError(f"Unknown builtin Arena policy {name!r}. Available: {available}")
    return policies[key]


def _bind_loopback_socket() -> tuple[socket.socket, int]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(64)
    sock.setblocking(False)
    port = int(sock.getsockname()[1])
    return sock, port


class _BoundedStreamDrainer:
    """Drain a subprocess pipe concurrently into a bounded trailing text buffer."""

    def __init__(self, stream: IO[str] | None, *, max_chars: int = 262_144) -> None:
        self._stream = stream
        self._max_chars = max(4096, int(max_chars))
        self._chunks: deque[str] = deque()
        self._size = 0
        self._thread: threading.Thread | None = None
        if stream is not None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def _run(self) -> None:
        stream = self._stream
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(8192)
                if not chunk:
                    break
                if len(chunk) >= self._max_chars:
                    self._chunks.clear()
                    self._chunks.append(chunk[-self._max_chars:])
                    self._size = self._max_chars
                else:
                    self._chunks.append(chunk)
                    self._size += len(chunk)
                    while self._size > self._max_chars and self._chunks:
                        overflow = self._size - self._max_chars
                        head = self._chunks[0]
                        if len(head) <= overflow:
                            self._chunks.popleft()
                            self._size -= len(head)
                        else:
                            self._chunks[0] = head[overflow:]
                            self._size -= overflow
        except ValueError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def join_text(self, timeout: float = 5.0) -> str:
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            if self._thread.is_alive() and self._stream is not None:
                try:
                    self._stream.close()
                except OSError:
                    pass
                self._thread.join(timeout=1.0)
        return "".join(self._chunks)


def _terminate_process_group(proc: subprocess.Popen[str], *, force: bool = False) -> None:
    sig = signal.SIGKILL if force else signal.SIGTERM
    if os.name == "posix":
        try:
            os.killpg(proc.pid, sig)
            return
        except (ProcessLookupError, PermissionError, OSError):
            pass
    if force:
        proc.kill()
    else:
        proc.terminate()


def _parse_last_json_object(stdout_text: str) -> dict[str, Any]:
    for line in reversed(stdout_text.splitlines()):
        cleaned = line.strip()
        if not cleaned.startswith("{"):
            continue
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            continue
    return {}


async def _wait_for_submission_or_exit(
    world: World,
    *,
    connection_id: str,
    actor_id: int,
    target_tick: int,
    timeout_seconds: float,
    agent_done: Callable[[], bool],
) -> bool:
    """Wait via ExternalAgentService turn-waiter notifications until the agent submits or exits."""
    service = world.runtime.external
    loop = asyncio.get_running_loop()
    changed = asyncio.Event()
    waiter = (loop, changed)
    deadline = time.monotonic() + max(0.05, float(timeout_seconds))

    with service._turn_waiters_lock:
        service._turn_waiters.add(waiter)
    try:
        while True:
            changed.clear()
            alive = bool(world.store.scalar("SELECT alive FROM agents WHERE id=?", (actor_id,), default=0))
            if not alive:
                return False
            submitted = world.store.query_one(
                "SELECT 1 FROM external_action_submissions "
                "WHERE connection_id=? AND target_tick=? AND status='queued' LIMIT 1",
                (connection_id, int(target_tick)),
            )
            if submitted is not None:
                return True
            if agent_done():
                # Re-check once after agent completion in case the last write just landed.
                submitted = world.store.query_one(
                    "SELECT 1 FROM external_action_submissions "
                    "WHERE connection_id=? AND target_tick=? AND status='queued' LIMIT 1",
                    (connection_id, int(target_tick)),
                )
                return submitted is not None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                await asyncio.wait_for(changed.wait(), timeout=min(0.25, remaining))
            except asyncio.TimeoutError:
                pass
    finally:
        with service._turn_waiters_lock:
            service._turn_waiters.discard(waiter)


async def _run_arena_async(
    scenario: ScenarioSpec,
    *,
    agent: str | Callable[[dict[str, Any]], Any] = "builtin:conservative",
    transport: str = "rest",
    output_bundle: str | Path | None = None,
    verify: bool = False,
    overwrite: bool = False,
    turn_timeout_seconds: float = 20.0,
    agent_label: str | None = None,
    work_dir: Path | None = None,
) -> ArenaRunResult:
    norm_transport = str(transport or "rest").strip().lower()
    if norm_transport not in {"rest", "mcp"}:
        raise ValueError(f"transport must be 'rest' or 'mcp', got {transport!r}")

    if output_bundle is not None:
        target_raw = Path(output_bundle)
        _check_install_destination(target_raw, target_raw.resolve(), overwrite=overwrite)

    temp_ctx = tempfile.TemporaryDirectory(prefix="manyworld-arena-run-") if work_dir is None else None
    run_root = Path(temp_ctx.name) if temp_ctx is not None else Path(work_dir or ".")
    run_root.mkdir(parents=True, exist_ok=True)
    db_path = run_root / "arena-source.db"

    config = deepcopy(scenario.config)
    store = Store(str(db_path))
    store.init_run_meta(f"arena-{scenario.slug}", scenario.seed, config)
    world = World(store, config)

    sock: socket.socket | None = None
    server: uvicorn.Server | None = None
    server_task: asyncio.Task[None] | None = None
    proc: subprocess.Popen[str] | None = None
    stdout_drainer: _BoundedStreamDrainer | None = None
    stderr_drainer: _BoundedStreamDrainer | None = None
    worker_thread: threading.Thread | None = None
    worker_error: list[BaseException] = []
    worker_evidence: dict[str, Any] = {}
    worker_finished = threading.Event()
    connector_kind = "independent_mcp" if norm_transport == "mcp" else "python"
    resolved_label = agent_label

    try:
        world.initialize()
        created = world.runtime.external.create_connection(
            tenant_id="arena-local",
            owner_id="arena-runner",
            display_name=scenario.agent_profile["display_name"],
            biography=scenario.agent_profile["biography"],
            preferred_occupation=scenario.agent_profile["preferred_occupation"],
            tier="actor",
        )
        connection_id = str(created["connection"]["id"])
        token = str(created["credential"]["token"])

        # Tick 1 spawns the external actor cleanly inside NIGHT so offline replay is 100% exact.
        await world.step()
        bound = world.runtime.external.connection(
            connection_id, owner_id="arena-runner", tenant_id="arena-local"
        )
        if bound.get("actor_id") is None:
            raise RuntimeError("Arena external actor failed to arrive on tick 1")
        actor_id = int(bound["actor_id"])

        app = create_app(world)
        sock, port = _bind_loopback_socket()
        uv_cfg = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="error",
            access_log=False,
        )
        uv_server = uvicorn.Server(uv_cfg)
        uv_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        server = uv_server
        server_task = asyncio.create_task(uv_server.serve(sockets=[sock]))

        # Wait for uvicorn to finish startup before spawning the external agent.
        startup_deadline = time.monotonic() + 10.0
        while not uv_server.started:
            if server_task.done():
                exc = server_task.exception()
                raise RuntimeError(f"Arena HTTP server failed to start: {exc}")
            if time.monotonic() > startup_deadline:
                raise RuntimeError("Arena HTTP server startup timed out")
            await asyncio.sleep(0.02)

        base_url = f"http://127.0.0.1:{port}"
        mcp_url = f"{base_url}/mcp"

        # Launch the external agent (callable / builtin / external command).
        decision_callable: Callable[[dict[str, Any]], Any] | None = None
        if callable(agent):
            decision_callable = agent
            resolved_label = resolved_label or getattr(agent, "__name__", "python-callable")
        elif isinstance(agent, str) and agent.strip().startswith("builtin:"):
            policy_name = agent.strip().split(":", 1)[1]
            decision_callable = _builtin_policy(policy_name)
            resolved_label = resolved_label or f"builtin:{policy_name}"
        elif isinstance(agent, str) and agent.strip():
            cmd_str = agent.strip()
            resolved_label = resolved_label or Path(shlex.split(cmd_str)[0]).name
            if "node" in cmd_str or "typescript" in cmd_str or ".ts" in cmd_str or ".mjs" in cmd_str:
                connector_kind = "typescript" if norm_transport == "rest" else "independent_mcp"
            env = dict(os.environ)
            env.update(
                {
                    "MANYWORLD_BASE_URL": base_url,
                    "MANYWORLD_MCP_URL": mcp_url,
                    "MANYWORLD_AGENT_TOKEN": token,
                    "MANYWORLD_SCENARIO": scenario.slug,
                    "MANYWORLD_TICKS": str(scenario.ticks),
                    "MANYWORLD_TRANSPORT": norm_transport,
                }
            )
            argv = shlex.split(cmd_str)
            if argv and argv[0] in {"python", "python3"}:
                argv[0] = sys.executable
            proc = subprocess.Popen(
                argv,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=(os.name == "posix"),
            )
            stdout_drainer = _BoundedStreamDrainer(proc.stdout)
            stderr_drainer = _BoundedStreamDrainer(proc.stderr)
        else:
            raise ValueError("agent must be a callable, 'builtin:<policy>', or a shell command")

        if decision_callable is not None:
            def _run_sdk_worker() -> None:
                try:
                    if norm_transport == "mcp":
                        with McpAgentClient(mcp_url, token, timeout=turn_timeout_seconds + 5.0) as client:
                            client.initialize()
                            runner = AgentRunner(
                                client,
                                wait_seconds=min(15.0, turn_timeout_seconds),
                                key_prefix=f"arena-{scenario.slug[:12]}",
                                confirm_receipt=True,
                                receipt_poll_interval=0.05,
                                receipt_timeout_seconds=turn_timeout_seconds,
                            )
                            summary = runner.run(decision_callable, max_turns=scenario.ticks)
                            worker_evidence.update(summary.connector_evidence())
                    else:
                        with AgentEconomyClient(base_url, token, timeout=turn_timeout_seconds + 5.0) as client:
                            runner = AgentRunner(
                                client,
                                wait_seconds=min(15.0, turn_timeout_seconds),
                                key_prefix=f"arena-{scenario.slug[:12]}",
                                confirm_receipt=True,
                                receipt_poll_interval=0.05,
                                receipt_timeout_seconds=turn_timeout_seconds,
                            )
                            summary = runner.run(decision_callable, max_turns=scenario.ticks)
                            worker_evidence.update(summary.connector_evidence())
                except BaseException as exc:
                    worker_error.append(exc)
                finally:
                    worker_finished.set()

            worker_thread = threading.Thread(target=_run_sdk_worker, daemon=True)
            worker_thread.start()

        def _agent_done() -> bool:
            if worker_thread is not None:
                return worker_finished.is_set()
            if proc is not None:
                return proc.poll() is not None
            return True

        # Drive all benchmark ticks in lockstep with the external agent.
        for _ in range(scenario.ticks):
            target_tick = world.store.tick + 1
            await _wait_for_submission_or_exit(
                world,
                connection_id=connection_id,
                actor_id=actor_id,
                target_tick=target_tick,
                timeout_seconds=turn_timeout_seconds,
                agent_done=_agent_done,
            )
            await world.step()

        world.store.commit()

        # Drain external agent cleanly before tearing down the HTTP server.
        if worker_thread is not None:
            await asyncio.to_thread(worker_thread.join, max(10.0, turn_timeout_seconds + 2.0))
            if worker_error:
                raise worker_error[0]
        if proc is not None:
            active_proc = proc
            try:
                await asyncio.to_thread(lambda: active_proc.wait(timeout=10.0))
            except subprocess.TimeoutExpired:
                _terminate_process_group(active_proc, force=False)
                try:
                    await asyncio.to_thread(lambda: active_proc.wait(timeout=5.0))
                except subprocess.TimeoutExpired:
                    _terminate_process_group(active_proc, force=True)
                    await asyncio.to_thread(lambda: active_proc.wait(timeout=5.0))
            stdout_text = await asyncio.to_thread(
                lambda: stdout_drainer.join_text(timeout=5.0) if stdout_drainer is not None else ""
            )
            stderr_text = await asyncio.to_thread(
                lambda: stderr_drainer.join_text(timeout=5.0) if stderr_drainer is not None else ""
            )
            if proc.returncode not in (0, None):
                raise RuntimeError(
                    f"External agent exited with code {proc.returncode}: {stderr_text.strip()}"
                )
            parsed = _parse_last_json_object(stdout_text)
            if parsed:
                worker_evidence.update(parsed)

        if server is not None:
            server.should_exit = True
        if server_task is not None:
            try:
                await asyncio.wait_for(server_task, timeout=5.0)
            except asyncio.TimeoutError:
                server_task.cancel()

        scorecard = score_run(
            world.store,
            scenario_slug=scenario.slug,
            actor_id=actor_id,
            connection_id=connection_id,
            ticks_requested=scenario.ticks,
        )
        world.close()
        world = None  # type: ignore[assignment]

        bundle_path: Path | None = None
        bundle_sha256: str | None = None
        verification: ArenaVerificationResult | None = None
        if output_bundle is not None:
            bundle_path, manifest = export_world_bundle(
                db_path,
                output_bundle,
                scenario=scenario,
                actor_id=actor_id,
                connection_id=connection_id,
                connector=connector_kind,
                agent_label=resolved_label or "external-agent",
                connector_evidence=worker_evidence,
                overwrite=overwrite,
            )
            bundle_sha256 = str(manifest["bundle_sha256"])
            if verify:
                verification = await asyncio.to_thread(
                    verify_world_bundle, bundle_path, verify_replay_execution=True
                )

        return ArenaRunResult(
            scenario=scenario,
            actor_id=actor_id,
            connection_id=connection_id,
            connector=connector_kind,
            agent_label=resolved_label or "external-agent",
            scorecard=scorecard,
            bundle_path=bundle_path,
            bundle_sha256=bundle_sha256,
            verification=verification,
            connector_evidence=worker_evidence,
        )
    finally:
        if proc is not None and proc.poll() is None:
            _terminate_process_group(proc, force=False)
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                _terminate_process_group(proc, force=True)
                proc.wait(timeout=2.0)
        if stdout_drainer is not None:
            stdout_drainer.join_text(timeout=2.0)
        if stderr_drainer is not None:
            stderr_drainer.join_text(timeout=2.0)
        if server is not None:
            server.should_exit = True
        if server_task is not None and not server_task.done():
            server_task.cancel()
            try:
                await server_task
            except BaseException:
                pass
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if world is not None:
            world.close()
        if temp_ctx is not None:
            temp_ctx.cleanup()


def run_arena(
    scenario: str | Path | ScenarioSpec,
    *,
    agent: str | Callable[[dict[str, Any]], Any] = "builtin:conservative",
    transport: str = "rest",
    ticks: int | None = None,
    seed: int | None = None,
    output_bundle: str | Path | None = None,
    verify: bool = False,
    overwrite: bool = False,
    turn_timeout_seconds: float = 20.0,
    agent_label: str | None = None,
) -> ArenaRunResult:
    """Run one Manyworld Arena scenario end-to-end and optionally export & verify its `.world` bundle."""
    spec = (
        scenario
        if isinstance(scenario, ScenarioSpec)
        else load_scenario(scenario, ticks_override=ticks, seed_override=seed)
    )
    return asyncio.run(
        _run_arena_async(
            spec,
            agent=agent,
            transport=transport,
            output_bundle=output_bundle,
            verify=verify,
            overwrite=overwrite,
            turn_timeout_seconds=turn_timeout_seconds,
            agent_label=agent_label,
        )
    )


def discounted_returns(rewards: list[float] | tuple[float, ...], gamma: float = 0.99) -> list[float]:
    """Compute discounted returns ``G_t = r_t + gamma * G_{t+1}`` (fixing missing-gamma bug)."""
    import math
    if isinstance(gamma, bool) or not isinstance(gamma, (int, float)) or not math.isfinite(float(gamma)) or not (0.0 <= float(gamma) <= 1.0):
        raise ValueError("gamma must be finite in [0.0, 1.0]")
    out = [0.0] * len(rewards)
    acc = 0.0
    for idx in range(len(rewards) - 1, -1, -1):
        acc = float(rewards[idx]) + float(gamma) * acc
        out[idx] = acc
    return out


def isoelastic_utility(coin: int | float, *, eta: float = 1.0) -> float:
    """CRRA isoelastic utility guarding ``eta == 1.0`` with scalar ``math.log(max(1.0, coin))``."""
    import math
    x = max(1.0, float(coin))
    if abs(float(eta) - 1.0) < 1e-6:
        return math.log(x)
    return (x ** (1.0 - float(eta)) - 1.0) / (1.0 - float(eta))


def coin_eq_times_productivity(
    cash_by_agent_cents: dict[int, int],
    equality_weight: float = 1.0,
) -> float:
    """Pareto welfare metric reusing exact ``Fraction`` Gini from ``engine.position_history``."""
    if not cash_by_agent_cents:
        return 0.0
    from engine.position_history import summarize_person_cash
    w = max(0.0, min(1.0, float(equality_weight)))
    summary = summarize_person_cash(cash_by_agent_cents)
    prod_per_agent = summary["nonnegative_cash_cents"] / max(1, summary["population_count"])
    equality = w * (1.0 - float(summary["gini"])) + (1.0 - w)
    return equality * prod_per_agent


@dataclass(frozen=True)
class ExploitabilityResult:
    target_role: str
    baseline_arm: str
    best_challenger_arm: str
    baseline_mean_reward_cents: int
    best_challenger_mean_reward_cents: int
    exploitability_cents: int
    per_arm_stats: dict[str, dict[str, float | int]]
    pareto_welfare: dict[str, float]
    all_ledger_reconciled: bool
    all_replay_verified: bool
    plan_sha256: str


def run_exploitability_sweep(
    *,
    baseline_policy: str,
    challenger_arms: list[str] | tuple[str, ...],
    target_role: str,
    seeds: list[int] | tuple[int, ...],
    evaluator: Callable[[str, int], dict[str, Any]],
    resolved_configs: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    gamma: float = 0.99,
) -> ExploitabilityResult:
    """Deterministic ``$0`` scripted best-response exploitability sweep.

    Validates spend boundary, known arm names, non-empty unique seeds, and computes
    exact integer-cent exploitability ``max_s E[R(s, pi_-i)] - E[R(pi_i, pi_-i)]``.
    """
    import hashlib
    import json
    from research.counterfactual_studio import ArmSpec, CounterfactualStudySpec, enforce_spend_boundary

    if target_role not in {"citizen", "founder", "bank_depositor"}:
        raise ValueError(f"unsupported target_role: {target_role!r}")
    seed_list = list(seeds)
    if not seed_list or any(isinstance(s, bool) or not isinstance(s, int) or s < 0 or s > 2**31 - 1 for s in seed_list):
        raise ValueError("seeds must be non-empty non-negative 31-bit integers")
    if len(set(seed_list)) != len(seed_list):
        raise ValueError("seeds must be unique")
    arms = [str(baseline_policy).strip().lower()] + [str(a).strip().lower() for a in challenger_arms]
    if len(arms) < 2:
        raise ValueError("at least one challenger arm is required")
    # Validate every policy name up front (fail closed; no silent fallback).
    for arm_name in arms:
        _builtin_policy(arm_name)

    spec = CounterfactualStudySpec(
        study_id="exploitability_sweep",
        title="Exploitability Sweep",
        seeds=tuple(seed_list),
        ticks=1,
        arms=tuple(ArmSpec(name=a, is_baseline=(i == 0)) for i, a in enumerate(arms)),
    )
    enforce_spend_boundary(spec, list(resolved_configs))

    plan_sha = hashlib.sha256(
        json.dumps(
            {"target_role": target_role, "arms": arms, "seeds": seed_list, "gamma": float(gamma)},
            sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()

    per_arm_stats: dict[str, dict[str, float | int]] = {}
    pareto_welfare: dict[str, float] = {}
    all_reconciled = True
    all_verified = True
    for arm in arms:
        rewards: list[float] = []
        welfares: list[float] = []
        for s in seed_list:
            outcome = evaluator(arm, s)
            all_reconciled = all_reconciled and (outcome.get("ledger_reconciled") is True)
            all_verified = all_verified and (outcome.get("replay_verified") is True)
            series = outcome.get("reward_series_cents")
            if series is not None:
                ret = discounted_returns(series, gamma=gamma)[0] if series else 0.0
            else:
                ret = float(outcome.get("reward_cents", 0))
            rewards.append(ret)
            cash_map = outcome.get("cash_by_agent_cents") or {}
            welfares.append(coin_eq_times_productivity(cash_map) if cash_map else 0.0)
        mean_r = int(round(sum(rewards) / len(rewards)))
        per_arm_stats[arm] = {
            "mean_reward_cents": mean_r,
            "min_reward_cents": int(round(min(rewards))),
            "max_reward_cents": int(round(max(rewards))),
            "seed_count": len(rewards),
        }
        pareto_welfare[arm] = sum(welfares) / len(welfares)

    base_arm = arms[0]
    base_mean = int(per_arm_stats[base_arm]["mean_reward_cents"])
    best_challenger = max(arms[1:], key=lambda a: (int(per_arm_stats[a]["mean_reward_cents"]), a))
    best_mean = int(per_arm_stats[best_challenger]["mean_reward_cents"])
    return ExploitabilityResult(
        target_role=target_role,
        baseline_arm=base_arm,
        best_challenger_arm=best_challenger,
        baseline_mean_reward_cents=base_mean,
        best_challenger_mean_reward_cents=best_mean,
        exploitability_cents=best_mean - base_mean,
        per_arm_stats=per_arm_stats,
        pareto_welfare=pareto_welfare,
        all_ledger_reconciled=all_reconciled,
        all_replay_verified=all_verified,
        plan_sha256=plan_sha,
    )
