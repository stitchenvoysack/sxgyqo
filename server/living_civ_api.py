"""Read-only Living Civilization API projections (Semantics 29, MW-56).

Serves unified views for the Living Civilization UI:
- `GET /api/v2/civilization/overview`: cities, corridors, typed buildings & street-grid
  parcels, citizens with coordinates/model-tiers/wealth, Model-IQ leaderboard
  (`local` vs `flash` vs `premium`), stock market, and universities/scholarships.
- `GET /api/v2/civilization/citizen/{agent_id}`: full Citizen Life Biography drawer
  (profile, balance sheet, stock holdings, degrees, LifePlan, court history, promises,
  recent life events, newspaper mentions).
- `GET /api/v2/civilization/pulse`: Newspaper Front Page with grounding/distortion scores,
  adversarial courtroom trial transcripts & precedents, and City Hall bills/promises.
"""
from __future__ import annotations

import os
import re
import statistics
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request

from communications.policy import AccessBasis, CommunicationPolicy, Principal
from communications.projections import public_communication_summary
from engine.event_visibility import public_reportable_event_kinds
from engine.store import load_json
from server.projections.envelope import lineage, ordinary_principal_for_store


_RING_RE = re.compile(r"r(?:ing)?(\d+)", re.IGNORECASE)


def _parcel_ring(parcel_key: str) -> int:
    m = _RING_RE.search(str(parcel_key or ""))
    return int(m.group(1)) if m else 0


def _has_table(store, name: str) -> bool:
    return (
        store.query_one(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        )
        is not None
    )


def _normalize_model_tier(plan_tier: str | None, agent_tier: str | None) -> str:
    raw = str(plan_tier or agent_tier or "local").strip().lower()
    if raw in {"premium", "strong", "frontier"}:
        return "premium"
    if raw in {"flash", "medium", "standard"}:
        return "flash"
    return "local"


def _tier_display_label(config: dict[str, Any] | None, tier_key: str, default_label: str) -> str:
    llm = (config or {}).get("llm") or {}
    cohorts = llm.get("citizen_model_cohorts")
    if isinstance(cohorts, list) and len(cohorts) > 0:
        return f"{tier_key.capitalize()} (mixed cohorts)"
    tier_routes = llm.get("tier_routes") or {}
    route = tier_routes.get(tier_key)
    if isinstance(route, dict) and isinstance(route.get("primary"), dict):
        route = route["primary"]
    model = str(route.get("model") or "").strip() if isinstance(route, dict) else ""
    if model and model.lower() not in {"scripted", "mock"}:
        return f"{tier_key.capitalize()} ({model})"
    return default_label


def _resolve_tier_model(config: dict[str, Any] | None, tier_key: str) -> str:
    llm = (config or {}).get("llm") or {}
    cohorts = llm.get("citizen_model_cohorts")
    if isinstance(cohorts, list) and len(cohorts) > 0:
        return f"{tier_key}-cohort"
    tier_routes = llm.get("tier_routes") or {}
    route = tier_routes.get(tier_key)
    if isinstance(route, dict) and isinstance(route.get("primary"), dict):
        route = route["primary"]
    model = str(route.get("model") or "").strip() if isinstance(route, dict) else ""
    if model:
        return model
    default_route = llm.get("default_route") or {}
    if isinstance(default_route, dict) and default_route.get("model"):
        return str(default_route["model"]).strip()
    return "scripted"


def _build_curated_presets() -> list[dict[str, Any]]:
    has_venice = bool(os.environ.get("VENICE_API_KEY"))
    has_openai = bool(os.environ.get("OPENAI_API_KEY"))
    return [
        {
            "id": "venice-multi-model",
            "name": "Venice 3-Way Model-IQ",
            "summary": "Head-to-head stratified tournament: Qwen 4 vs MiniMax M3.1 vs DeepSeek V4.1 with equalized starting wealth.",
            "models": ["qwen-4-35b-a3b", "minimax-m3-1-flash", "deepseek-v4-1-flash-1214"],
            "required_env": "VENICE_API_KEY",
            "env_configured": has_venice,
            "cli_command": ".venv/bin/python run.py --config runs/venice-multi-model.yaml --ticks 30 --serve --approve-live-inference --host 127.0.0.1 --port 8092",
        },
        {
            "id": "venice-deepseek-uncensored",
            "name": "Venice DeepSeek Uncensored",
            "summary": "All citizens & institutions powered by deepseek-v4-1-flash-uncensored with faster elections and food headroom.",
            "models": ["deepseek-v4-1-flash-uncensored"],
            "required_env": "VENICE_API_KEY",
            "env_configured": has_venice,
            "cli_command": ".venv/bin/python run.py --config runs/venice-deepseek-uncensored.yaml --ticks 30 --serve --approve-live-inference --host 127.0.0.1 --port 8092",
        },
        {
            "id": "local-inkling-360d",
            "name": "Local Ollama (Inkling Mini)",
            "summary": "Zero-API-cost local inference loop on Ollama for long-horizon 360-day civilization runs.",
            "models": ["inklin-mini-latest"],
            "required_env": None,
            "env_configured": True,
            "cli_command": ".venv/bin/python run.py --config runs/local-inkling-360d.yaml --ticks 30 --serve --approve-live-inference --host 127.0.0.1 --port 8092",
        },
        {
            "id": "founding-town",
            "name": "Scripted Free Baseline",
            "summary": "Deterministic provider-free mechanics profile for instant local demos and reproducible regression runs.",
            "models": ["scripted"],
            "required_env": None,
            "env_configured": True,
            "cli_command": ".venv/bin/python run.py --config runs/founding-town.yaml --ticks 30 --serve --host 127.0.0.1 --port 8092",
        },
        {
            "id": "mixed-openai-local-30d",
            "name": "Mixed OpenAI + Local",
            "summary": "Hybrid run pairing local baseline citizens with OpenAI frontier elites.",
            "models": ["local", "openai"],
            "required_env": "OPENAI_API_KEY",
            "env_configured": has_openai,
            "cli_command": ".venv/bin/python run.py --config runs/mixed-openai-local-30d.yaml --ticks 30 --serve --approve-live-inference --host 127.0.0.1 --port 8092",
        },
    ]


def _friendly_place_title(
    raw_name: str,
    btype: str,
    firm_name: str | None,
    *,
    is_university: bool = False,
) -> tuple[str, str]:
    if is_university:
        return ("Foundersburg University", firm_name or "Academic Campus")
    cleaned = re.sub(r"\s+Workplace$", "", str(raw_name or "")).strip()
    cleaned = re.sub(r"^Foundersburg\s+", "", cleaned).strip()
    if btype == "residential_district" or cleaned.startswith("Residential District"):
        return (cleaned or "Residential Block", "Housing Quarter")
    if btype == "public_commons":
        return ("Public Commons", "Civic Park & Plaza")
    if btype == "licensing_office":
        return ("Permit Office", "City Hall & Registry")
    if btype == "hospital":
        return (cleaned or firm_name or "Hospital", "Healthcare District")
    if btype == "courthouse":
        return (cleaned or "City Courthouse", "Judicial District")
    if firm_name:
        return (firm_name, btype.replace("_", " ").title())
    return (cleaned or raw_name or "City Landmark", btype.replace("_", " ").title())


def _trim_quote(text: object, max_len: int = 180) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


_RECIPIENT_ACCESS_BASES = {
    AccessBasis.SENDER,
    AccessBasis.DIRECT_DELIVERY,
    AccessBasis.PUBLIC_UNSEALING,
    AccessBasis.LEGAL_DISCLOSURE,
    AccessBasis.OPERATOR_TRUTH,
}


def _resolve_comm_principal(
    world,
    *,
    principal: Principal | None = None,
    truth_audit=None,
) -> tuple[Principal, Any]:
    if principal is not None:
        return principal, truth_audit
    store = world.store
    return (
        ordinary_principal_for_store(
            store, getattr(world, "config", None), as_of_tick=int(store.tick)
        ),
        None,
    )


def _build_communications(
    store,
    agent_info: dict[int, dict[str, Any]],
    *,
    world_config: dict[str, Any] | None = None,
    principal: Principal | None = None,
    truth_audit=None,
    conv_limit: int = 20,
    dm_limit: int = 28,
    total_limit: int = 40,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    current_tick = int(store.tick)

    if _has_table(store, "conversations") and _has_table(store, "messages"):
        convs = store.query(
            "SELECT id, tick, participant_ids, topic FROM conversations "
            "ORDER BY tick DESC, id DESC LIMIT ?",
            (int(conv_limit),),
        )
        conv_ids = [int(c["id"]) for c in convs]
        turns_by_conv: dict[int, list[dict[str, Any]]] = {}
        if conv_ids:
            placeholders = ",".join("?" for _ in conv_ids)
            for m in store.query(
                f"SELECT id, conv_id, tick, agent_id, text, seq FROM messages "
                f"WHERE conv_id IN ({placeholders}) ORDER BY conv_id, seq, id",
                tuple(conv_ids),
            ):
                aid = int(m["agent_id"])
                info = agent_info.get(aid, {})
                turns_by_conv.setdefault(int(m["conv_id"]), []).append({
                    "id": int(m["id"]),
                    "agent_id": aid,
                    "name": str(info.get("name") or f"Citizen #{aid}"),
                    "tier": str(info.get("model_tier") or "local"),
                    "occupation": str(info.get("occupation") or "citizen"),
                    "text": str(m["text"] or ""),
                    "excerpt": _trim_quote(m["text"], 170),
                    "tick": int(m["tick"]),
                    "seq": int(m["seq"] or 0),
                })
        for c in convs:
            cid = int(c["id"])
            raw_pids = load_json(c["participant_ids"], [])
            pids = [int(p) for p in raw_pids if isinstance(p, (int, float)) or str(p).isdigit()]
            participants = [
                {
                    "id": pid,
                    "name": str(agent_info.get(pid, {}).get("name") or f"Citizen #{pid}"),
                    "tier": str(agent_info.get(pid, {}).get("model_tier") or "local"),
                    "occupation": str(agent_info.get(pid, {}).get("occupation") or "citizen"),
                }
                for pid in pids
            ]
            turns = turns_by_conv.get(cid, [])
            if not turns:
                continue
            items.append({
                "id": f"conv:{cid}",
                "sort_id": cid,
                "source": "conversation",
                "tick": int(c["tick"]),
                "topic": str(c["topic"] or "City Conversation"),
                "visibility": "public",
                "participants": participants,
                "turns": turns,
                "excerpt": turns[-1]["excerpt"],
            })

    if _has_table(store, "comm_messages") and _has_table(store, "comm_threads"):
        effective_principal = (
            principal
            if principal is not None
            else ordinary_principal_for_store(store, world_config, as_of_tick=current_tick)
        )
        comm_policy = CommunicationPolicy(store, truth_audit=truth_audit)
        scan_limit = max(int(dm_limit) * 8, 200)
        candidate_rows = store.query(
            "SELECT id FROM comm_messages WHERE created_tick<=? "
            "ORDER BY created_tick DESC, id DESC LIMIT ?",
            (current_tick, scan_limit),
        )
        dm_rows: list[dict[str, Any]] = []
        for crow in candidate_rows:
            auth_msg = comm_policy.authorized_message(
                effective_principal,
                int(crow["id"]),
                as_of_tick=current_tick,
                include_body=True,
            )
            if auth_msg is None:
                continue
            dm_rows.append(auth_msg)
            if len(dm_rows) >= int(dm_limit):
                break
        recipient_allowed_ids = [
            int(r["id"])
            for r in dm_rows
            if r.get("access_basis")
            and AccessBasis(str(r["access_basis"])) in _RECIPIENT_ACCESS_BASES
        ]
        operator_truth_ids = {
            int(r["id"])
            for r in dm_rows
            if r.get("access_basis") == AccessBasis.OPERATOR_TRUTH.value
        }
        recipients_by_msg: dict[int, list[int]] = {}
        if recipient_allowed_ids and _has_table(store, "comm_deliveries"):
            placeholders = ",".join("?" for _ in recipient_allowed_ids)
            for dr in store.query(
                f"SELECT message_id, recipient_agent_id, delivery_tick FROM comm_deliveries "
                f"WHERE message_id IN ({placeholders}) AND delivery_tick<=? ORDER BY id",
                (*recipient_allowed_ids, current_tick),
            ):
                recipients_by_msg.setdefault(int(dr["message_id"]), []).append(
                    int(dr["recipient_agent_id"])
                )
        if recipient_allowed_ids and _has_table(store, "comm_audiences"):
            placeholders = ",".join("?" for _ in recipient_allowed_ids)
            for ar in store.query(
                f"SELECT message_id, audience_agent_id, resolved_tick FROM comm_audiences "
                f"WHERE message_id IN ({placeholders}) AND audience_agent_id IS NOT NULL ORDER BY id",
                tuple(recipient_allowed_ids),
            ):
                mid = int(ar["message_id"])
                resolved_tick = ar["resolved_tick"]
                if mid not in operator_truth_ids and (
                    resolved_tick is None or int(resolved_tick) > current_tick
                ):
                    continue
                aid = int(ar["audience_agent_id"])
                existing = recipients_by_msg.setdefault(mid, [])
                if aid not in existing:
                    existing.append(aid)

        for r in dm_rows:
            mid = int(r["id"])
            sid = int(r["sender_agent_id"])
            recs = recipients_by_msg.get(mid, [])
            part_ids = [sid] + [rid for rid in recs if rid != sid][:3]
            participants = [
                {
                    "id": pid,
                    "name": str(agent_info.get(pid, {}).get("name") or f"Citizen #{pid}"),
                    "tier": str(agent_info.get(pid, {}).get("model_tier") or "local"),
                    "occupation": str(agent_info.get(pid, {}).get("occupation") or "citizen"),
                }
                for pid in part_ids
            ]
            s_info = agent_info.get(sid, {})
            body = str(r["body_text"] or "")
            items.append({
                "id": f"dm:{mid}",
                "sort_id": mid,
                "source": "direct_message",
                "tick": int(r["created_tick"]),
                "topic": str(r["subject"] or "Direct Message"),
                "visibility": str(r["visibility"] or "participants"),
                "access_basis": r.get("access_basis"),
                "participants": participants,
                "turns": [{
                    "id": mid,
                    "agent_id": sid,
                    "name": str(s_info.get("name") or f"Citizen #{sid}"),
                    "tier": str(s_info.get("model_tier") or "local"),
                    "occupation": str(s_info.get("occupation") or "citizen"),
                    "text": body,
                    "excerpt": _trim_quote(body, 170),
                    "tick": int(r["created_tick"]),
                    "seq": 0,
                }],
                "excerpt": _trim_quote(body, 170),
            })

    items.sort(key=lambda it: (int(it["tick"]), int(it["source"] == "conversation"), int(it["sort_id"])), reverse=True)
    for it in items:
        it.pop("sort_id", None)
    return items[: int(total_limit)]


def _active_model_tiers(store) -> dict[int, str]:
    out: dict[int, str] = {}
    if _has_table(store, "compute_subscriptions"):
        for row in store.query(
            "SELECT agent_id, tier FROM compute_subscriptions WHERE status='active' ORDER BY id DESC"
        ):
            aid = int(row["agent_id"])
            if aid not in out:
                out[aid] = _normalize_model_tier(str(row["tier"]), None)
    return out


def _latest_firm_prices(store) -> dict[int, int]:
    """Return observed share prices ONLY from executed stock trades or cleared IPOs.

    Unlisted or untraded firms remain explicitly unpriced rather than conflating
    goods unit prices (`product_json`) with equity valuations.
    """
    prices: dict[int, int] = {}
    if _has_table(store, "trades"):
        for row in store.query(
            "SELECT t.firm_id, t.price_cents FROM trades t "
            "JOIN (SELECT firm_id, MAX(id) AS max_id FROM trades GROUP BY firm_id) latest "
            "ON latest.max_id=t.id"
        ):
            p = int(row["price_cents"] or 0)
            if p > 0:
                prices[int(row["firm_id"])] = p
    if _has_table(store, "ipo_offerings"):
        for row in store.query(
            "SELECT firm_id, clearing_price_cents FROM ipo_offerings "
            "WHERE status='closed' AND clearing_price_cents IS NOT NULL AND clearing_price_cents > 0 "
            "ORDER BY id DESC"
        ):
            fid = int(row["firm_id"])
            if fid not in prices:
                prices[fid] = int(row["clearing_price_cents"])
    return prices


def _share_values_by_agent(store) -> dict[int, int]:
    out: dict[int, int] = {}
    if not _has_table(store, "shares"):
        return out
    prices = _latest_firm_prices(store)
    for row in store.query(
        "SELECT holder_id, firm_id, qty FROM shares WHERE holder_type='agent' AND qty > 0"
    ):
        aid = int(row["holder_id"])
        out[aid] = out.get(aid, 0) + int(row["qty"]) * prices.get(int(row["firm_id"]), 0)
    return out


def _account_balances_by_agent(store) -> tuple[dict[int, int], dict[int, int]]:
    checking: dict[int, int] = {}
    savings: dict[int, int] = {}
    for row in store.query(
        "SELECT owner_id, kind, balance_cents FROM accounts WHERE owner_type='agent' AND owner_id IS NOT NULL"
    ):
        aid = int(row["owner_id"])
        bal = int(row["balance_cents"] or 0)
        if str(row["kind"]) == "savings":
            savings[aid] = savings.get(aid, 0) + bal
        else:
            checking[aid] = checking.get(aid, 0) + bal
    return checking, savings


def _cached_reconcile(world) -> tuple[bool, int]:
    """Cache ledger reconciliation per (tick, max_event_id) to avoid repeated full scans on 4s UI polls."""
    store = world.store
    tick = int(store.tick)
    max_ev = int(store.scalar("SELECT COALESCE(MAX(id), 0) FROM events", default=0))
    cache_key = (tick, max_ev)
    cached = getattr(world, "_living_civ_reconcile_cache", None)
    if isinstance(cached, tuple) and len(cached) == 3 and cached[0] == cache_key:
        return bool(cached[1]), int(cached[2])
    reconciled_ok, rec_report = world.economy.ledger.reconcile()
    grand_sum_cents = int(rec_report.get("grand_sum_cents", 0))
    try:
        world._living_civ_reconcile_cache = (cache_key, bool(reconciled_ok), grand_sum_cents)
    except AttributeError:
        pass
    return bool(reconciled_ok), grand_sum_cents


def build_civilization_overview(
    world,
    *,
    firm_limit: int | None = 30,
    include_deceased: bool = False,
    principal: Principal | None = None,
    truth_audit=None,
) -> dict[str, Any]:
    store = world.store
    e = world.economy
    tick = int(store.tick)
    meta_row = store.get_meta()
    run_id = str(meta_row["run_id"] if meta_row else "")

    reconciled_ok, grand_sum_cents = _cached_reconcile(world)

    # 1. Regions / Cities
    regions_rows = [dict(r) for r in store.query("SELECT * FROM regions ORDER BY id")]
    region_names = {int(r["id"]): str(r["name"]) for r in regions_rows}

    corridors: list[dict[str, Any]] = []
    if _has_table(store, "city_corridors"):
        for row in store.query("SELECT * FROM city_corridors ORDER BY id"):
            item = dict(row)
            item["origin_name"] = region_names.get(int(item["origin_region_id"]), f"City #{item['origin_region_id']}")
            item["destination_name"] = region_names.get(int(item["destination_region_id"]), f"City #{item['destination_region_id']}")
            corridors.append(item)

    # 2. Urban Parcels & Typed Buildings
    parcels: list[dict[str, Any]] = []
    buildings: list[dict[str, Any]] = []
    firm_names = {int(r["id"]): str(r["name"]) for r in store.query("SELECT id, name FROM firms")}
    if _has_table(store, "urban_parcels"):
        for idx, row in enumerate(store.query("SELECT * FROM urban_parcels ORDER BY region_id, id")):
            p = dict(row)
            p["ring"] = _parcel_ring(str(p.get("parcel_key") or ""))
            p["slot_index"] = idx % 12
            p["owner_firm_name"] = firm_names.get(int(p["owner_firm_id"])) if p.get("owner_firm_id") else None
            parcels.append(p)

    # Merge completed/building urban projects + active places for full typed building inventory.
    world_cfg = getattr(world, "config", None) or {}
    edu_school_firm_ids: set[int] = set()
    for sc in ((world_cfg.get("education") or {}).get("schools") or []):
        if isinstance(sc, dict) and sc.get("firm_id") is not None:
            edu_school_firm_ids.add(int(sc["firm_id"]))
    if _has_table(store, "education_schools"):
        for sc in store.query("SELECT firm_id FROM education_schools WHERE firm_id IS NOT NULL AND closed_tick IS NULL"):
            edu_school_firm_ids.add(int(sc["firm_id"]))

    firm_meta_by_id: dict[int, dict[str, Any]] = {}
    for frow in store.query("SELECT id, name, sector, status, inventory, region_id FROM firms"):
        firm_meta_by_id[int(frow["id"])] = {
            "name": str(frow["name"]),
            "sector": str(frow["sector"] or "services"),
            "status": str(frow["status"] or "private"),
            "inventory": int(frow["inventory"] or 0),
            "region_id": int(frow["region_id"]) if frow["region_id"] is not None else None,
        }
    firm_prices_early = _latest_firm_prices(store)

    seen_place_ids: set[int] = set()
    if _has_table(store, "urban_construction_projects"):
        for idx, row in enumerate(store.query(
            "SELECT u.*, p.parcel_key, p.region_id, p.zone_key, p.x, p.y "
            "FROM urban_construction_projects u "
            "JOIN urban_parcels p ON p.id=u.parcel_id "
            "WHERE u.status IN ('building','completed') ORDER BY u.id"
        )):
            b = dict(row)
            if b.get("place_id") is not None:
                seen_place_ids.add(int(b["place_id"]))
            fid = int(b["firm_id"])
            finfo = firm_meta_by_id.get(fid, {})
            is_univ = fid in edu_school_firm_ids
            btype = "university" if is_univ else str(b["template_key"])
            fname = finfo.get("name") or firm_names.get(fid)
            display_name, subtitle = _friendly_place_title(fname or btype, btype, fname, is_university=is_univ)
            status_val = str(b["status"])
            req_tick = int(b["requested_tick"]) if b.get("requested_tick") is not None else None
            comp_tick = int(b["completion_tick"]) if b.get("completion_tick") is not None else None
            if status_val == "completed":
                construction_progress = 1.0
            elif req_tick is not None and comp_tick is not None:
                construction_progress = round(
                    max(0.08, min(0.95, (tick - req_tick) / max(1, comp_tick - req_tick))),
                    2,
                )
            else:
                construction_progress = 0.35
            buildings.append({
                "id": f"project:{b['id']}",
                "project_id": int(b["id"]),
                "place_id": int(b["place_id"]) if b.get("place_id") is not None else None,
                "parcel_id": int(b["parcel_id"]),
                "region_id": int(b["region_id"]),
                "building_type": btype,
                "name": fname or str(b["template_key"]).replace("_", " ").title(),
                "display_name": display_name,
                "subtitle": subtitle,
                "firm_id": fid,
                "firm_name": fname,
                "firm_status": finfo.get("status"),
                "firm_sector": finfo.get("sector"),
                "firm_inventory": finfo.get("inventory"),
                "last_price_cents": firm_prices_early.get(fid),
                "is_university": is_univ,
                "status": status_val,
                "requested_tick": req_tick,
                "completion_tick": comp_tick,
                "construction_progress": construction_progress,
                "zone_key": str(b["zone_key"]),
                "ring": _parcel_ring(str(b.get("parcel_key") or "")),
                "slot_index": idx % 12,
                "x": float(b["x"]),
                "y": float(b["y"]),
                "occupant_count": 0,
                "occupant_ids": [],
            })

    if _has_table(store, "places"):
        for row in store.query("SELECT * FROM places WHERE active=1 ORDER BY id"):
            rdict = dict(row)
            pid = int(rdict["id"])
            if pid in seen_place_ids:
                continue
            raw_pmeta = load_json(rdict.get("metadata_json"), {})
            pmeta = raw_pmeta if isinstance(raw_pmeta, dict) else {}
            btype = str(pmeta.get("building_type") or rdict.get("kind") or "workplace")
            firm_id = (
                int(rdict["owner_id"])
                if str(rdict.get("owner_type") or "") == "firm" and rdict.get("owner_id") is not None
                else None
            )
            finfo = firm_meta_by_id.get(firm_id, {}) if firm_id is not None else {}
            is_univ = bool(firm_id is not None and firm_id in edu_school_firm_ids)
            if firm_id is not None:
                sec = str(finfo.get("sector") or "").lower()
                if is_univ:
                    btype = "university"
                elif sec == "health":
                    btype = "hospital"
                elif sec == "education":
                    btype = "university"
                elif sec == "media":
                    btype = "media_house"
                elif sec in {"retail", "consumer", "food", "grocery"}:
                    btype = "retail"
            fname = finfo.get("name") if firm_id is not None else None
            raw_name = str(rdict.get("name") or btype.replace("_", " ").title())
            display_name, subtitle = _friendly_place_title(raw_name, btype, fname, is_university=is_univ)
            buildings.append({
                "id": f"place:{pid}",
                "project_id": None,
                "place_id": pid,
                "parcel_id": None,
                "region_id": int(rdict["region_id"]) if rdict.get("region_id") is not None else (int(regions_rows[0]["id"]) if regions_rows else 1),
                "building_type": btype,
                "name": raw_name,
                "display_name": display_name,
                "subtitle": subtitle,
                "firm_id": firm_id,
                "firm_name": fname,
                "firm_status": finfo.get("status") if firm_id is not None else None,
                "firm_sector": finfo.get("sector") if firm_id is not None else None,
                "firm_inventory": finfo.get("inventory") if firm_id is not None else None,
                "last_price_cents": firm_prices_early.get(firm_id) if firm_id is not None else None,
                "is_university": is_univ,
                "status": "completed",
                "zone_key": "civic" if btype in {"civic_hall", "courthouse", "hospital", "university", "public_commons", "licensing_office"} else ("residential" if btype in {"housing", "residential_district"} else "commercial"),
                "ring": 0,
                "slot_index": pid % 12,
                "x": float(rdict["x"]) if rdict.get("x") is not None else 0.5,
                "y": float(rdict["y"]) if rdict.get("y") is not None else 0.5,
                "occupant_count": 0,
                "occupant_ids": [],
            })

    # Include bankrupt firm buildings as visible landmarks so crises show on the city map!
    existing_firm_ids = {int(b["firm_id"]) for b in buildings if b.get("firm_id") is not None}
    for fid, finfo in firm_meta_by_id.items():
        if finfo["status"] == "bankrupt" and fid not in existing_firm_ids:
            display_name, subtitle = _friendly_place_title(finfo["name"], "retail", finfo["name"])
            buildings.append({
                "id": f"bankrupt:{fid}",
                "project_id": None,
                "place_id": None,
                "parcel_id": None,
                "region_id": (
                    int(finfo["region_id"])
                    if finfo.get("region_id") is not None
                    else (int(regions_rows[0]["id"]) if regions_rows else 1)
                ),
                "building_type": "retail" if finfo["sector"] in {"retail", "food", "grocery"} else "office",
                "name": f"{finfo['name']} (Bankrupt)",
                "display_name": display_name,
                "subtitle": "Closed · Bankrupt",
                "firm_id": fid,
                "firm_name": finfo["name"],
                "firm_status": "bankrupt",
                "firm_sector": finfo["sector"],
                "firm_inventory": 0,
                "last_price_cents": firm_prices_early.get(fid),
                "is_university": False,
                "status": "bankrupt",
                "zone_key": "commercial",
                "ring": 0,
                "slot_index": fid % 12,
                "x": 0.35,
                "y": 0.45,
                "occupant_count": 0,
                "occupant_ids": [],
            })

    # 3. Citizens & Model-IQ Leaderboard
    plan_tiers = _active_model_tiers(store)
    checking_map, savings_map = _account_balances_by_agent(store)
    share_map = _share_values_by_agent(store)

    degrees_by_agent: dict[int, list[str]] = {}
    if _has_table(store, "education_credentials") and _has_table(store, "education_curricula"):
        for row in store.query(
            "SELECT ec.student_id, c.curriculum_key FROM education_credentials ec "
            "JOIN education_curricula c ON c.id=ec.curriculum_id"
        ):
            degrees_by_agent.setdefault(int(row["student_id"]), []).append(str(row["curriculum_key"]))

    legislator_ids: set[int] = set()
    if _has_table(store, "legislators"):
        legislator_ids = {
            int(r["agent_id"]) for r in store.query("SELECT agent_id FROM legislators WHERE active=1")
        }

    external_ids: set[int] = set()
    if _has_table(store, "external_agent_connections"):
        external_ids = {
            int(r["actor_id"])
            for r in store.query(
                "SELECT actor_id FROM external_agent_connections WHERE actor_id IS NOT NULL"
            )
        }

    life_plans_by_agent: dict[int, dict[str, Any]] = {}
    if _has_table(store, "agent_life_plans"):
        for row in store.query("SELECT agent_id, career_goal, education_target_major, civic_priority, autopilot_enabled FROM agent_life_plans"):
            life_plans_by_agent[int(row["agent_id"])] = dict(row)

    firms_founded_by_agent: dict[int, int] = {}
    for row in store.query("SELECT founder_agent_id FROM firms WHERE founder_agent_id IS NOT NULL"):
        fid = int(row["founder_agent_id"])
        firms_founded_by_agent[fid] = firms_founded_by_agent.get(fid, 0) + 1

    court_stats_by_agent: dict[int, list[int]] = {}  # [wins, total]
    if _has_table(store, "legal_decisions") and _has_table(store, "legal_matters"):
        for row in store.query(
            "SELECT m.claimant_type, m.claimant_id, m.respondent_type, m.respondent_id, d.outcome "
            "FROM legal_decisions d JOIN legal_matters m ON m.id=d.matter_id"
        ):
            outcome = str(row["outcome"])
            if str(row["claimant_type"]) == "agent":
                aid = int(row["claimant_id"])
                st = court_stats_by_agent.setdefault(aid, [0, 0])
                st[1] += 1
                if outcome == "claimant":
                    st[0] += 1
            if str(row["respondent_type"]) == "agent":
                aid = int(row["respondent_id"])
                st = court_stats_by_agent.setdefault(aid, [0, 0])
                st[1] += 1
                if outcome == "respondent":
                    st[0] += 1

    home_place_by_agent: dict[int, int] = {}
    biz_place_by_agent: dict[int, tuple[int, str]] = {}
    if _has_table(store, "effective_presence"):
        latest_ep_tick = store.scalar("SELECT MAX(tick) FROM effective_presence", default=None)
        if latest_ep_tick is not None:
            for epr in store.query(
                "SELECT agent_id, slot, place_id, source_type FROM effective_presence WHERE tick=?",
                (int(latest_ep_tick),),
            ):
                ep_aid = int(epr["agent_id"])
                ep_slot = str(epr["slot"] or "")
                ep_pid = int(epr["place_id"])
                if ep_slot in {"morning", "evening"} and ep_aid not in home_place_by_agent:
                    home_place_by_agent[ep_aid] = ep_pid
                elif ep_slot == "business":
                    biz_place_by_agent[ep_aid] = (ep_pid, str(epr["source_type"] or "public_commons"))

    work_place_by_firm: dict[int, int] = {}
    for b in buildings:
        if b.get("firm_id") is not None and b.get("place_id") is not None:
            work_place_by_firm.setdefault(int(b["firm_id"]), int(b["place_id"]))

    active_enrollment_agents: set[int] = set()
    if _has_table(store, "education_enrollments"):
        for er in store.query("SELECT DISTINCT student_id FROM education_enrollments WHERE status='active'"):
            active_enrollment_agents.add(int(er["student_id"]))

    open_litigant_ids: set[int] = set()
    if _has_table(store, "legal_matters"):
        for lr in store.query(
            "SELECT claimant_type, claimant_id, respondent_type, respondent_id FROM legal_matters "
            "WHERE status IN ('filed','pleading','hearing','settlement_offered')"
        ):
            if str(lr["claimant_type"]) == "agent" and lr["claimant_id"] is not None:
                open_litigant_ids.add(int(lr["claimant_id"]))
            if str(lr["respondent_type"]) == "agent" and lr["respondent_id"] is not None:
                open_litigant_ids.add(int(lr["respondent_id"]))

    all_citizens_rows = store.query(
        "SELECT id, name, kind, occupation, role, age, health, retired, alive, region_id, "
        "employer_id, model_tier, arrived_tick, died_tick "
        "FROM agents WHERE kind='citizen' ORDER BY id"
    )
    agent_info_map: dict[int, dict[str, Any]] = {}
    for row in all_citizens_rows:
        aid = int(row["id"])
        agent_info_map[aid] = {
            "name": str(row["name"]),
            "occupation": str(row["occupation"] or "citizen"),
            "model_tier": plan_tiers.get(aid) or _normalize_model_tier(None, row["model_tier"]),
        }
    for row in store.query("SELECT id, name, occupation, model_tier FROM agents WHERE kind<>'citizen'"):
        aid = int(row["id"])
        agent_info_map[aid] = {
            "name": str(row["name"]),
            "occupation": str(row["occupation"] or "staff"),
            "model_tier": plan_tiers.get(aid) or _normalize_model_tier(None, row["model_tier"]),
        }

    comm_principal, comm_audit = _resolve_comm_principal(
        world, principal=principal, truth_audit=truth_audit
    )
    active_conversations = _build_communications(
        store,
        agent_info_map,
        world_config=getattr(world, "config", None),
        principal=comm_principal,
        truth_audit=comm_audit,
        conv_limit=10,
        dm_limit=10,
        total_limit=16,
    )
    recent_speaker_ids: set[int] = set()
    last_quote_by_agent: dict[int, dict[str, Any]] = {}
    for conv in active_conversations:
        is_fresh = int(conv["tick"]) >= max(0, tick - 2)
        parts = conv["participants"]
        for turn in reversed(conv["turns"]):
            tid = int(turn["agent_id"])
            if is_fresh:
                recent_speaker_ids.add(tid)
                for p in parts:
                    recent_speaker_ids.add(int(p["id"]))
            if tid not in last_quote_by_agent:
                partner = next((p for p in parts if int(p["id"]) != tid), None)
                last_quote_by_agent[tid] = {
                    "text": turn["excerpt"],
                    "tick": int(turn["tick"]),
                    "partner_id": int(partner["id"]) if partner else None,
                    "partner_name": str(partner["name"]) if partner else None,
                    "source": conv["source"],
                }

    citizens: list[dict[str, Any]] = []
    tier_buckets: dict[str, list[dict[str, Any]]] = {"local": [], "flash": [], "premium": []}
    place_occupants: dict[int, list[int]] = {}

    for row in all_citizens_rows:
        aid = int(row["id"])
        tier = plan_tiers.get(aid) or _normalize_model_tier(None, row["model_tier"])
        cash_cents = checking_map.get(aid, 0)
        sav_cents = savings_map.get(aid, 0)
        stock_cents = share_map.get(aid, 0)
        net_worth = cash_cents + sav_cents + stock_cents
        rid = int(row["region_id"]) if row["region_id"] is not None else (int(regions_rows[0]["id"]) if regions_rows else 1)
        emp_id = int(row["employer_id"]) if row["employer_id"] is not None else None
        lp = life_plans_by_agent.get(aid)
        wins, cases = court_stats_by_agent.get(aid, [0, 0])
        degs = degrees_by_agent.get(aid, [])
        health_str = str(row["health"] or "healthy")
        emp_status = firm_meta_by_id.get(emp_id, {}).get("status") if emp_id is not None else None

        home_pid = home_place_by_agent.get(aid)
        biz_entry = biz_place_by_agent.get(aid)
        work_pid = (
            biz_entry[0]
            if biz_entry and biz_entry[1] in {"routine_work", "agency_assignment"}
            else (work_place_by_firm.get(emp_id) if emp_id is not None else None)
        )
        current_pid = biz_entry[0] if biz_entry else (work_pid or home_pid)
        presence_src = biz_entry[1] if biz_entry else ("routine_work" if work_pid else "routine_home")

        if aid in recent_speaker_ids:
            activity = "conversing"
        elif aid in open_litigant_ids:
            activity = "litigating"
        elif health_str != "healthy" or emp_status == "bankrupt" or cash_cents < 5000:
            activity = "distressed"
        elif aid in active_enrollment_agents:
            activity = "studying"
        elif aid in legislator_ids:
            activity = "governing"
        elif firms_founded_by_agent.get(aid, 0) > 0:
            activity = "founder"
        elif emp_id is not None and emp_status != "bankrupt":
            activity = "working"
        else:
            activity = "commons"

        if bool(row["alive"]) and current_pid is not None:
            place_occupants.setdefault(current_pid, []).append(aid)

        entry = {
            "id": aid,
            "name": str(row["name"]),
            "occupation": str(row["occupation"] or "citizen"),
            "role": str(row["role"] or "citizen"),
            "age": int(row["age"] or 0),
            "health": health_str,
            "retired": bool(row["retired"]),
            "alive": bool(row["alive"]),
            "arrived_tick": int(row["arrived_tick"] or 0),
            "region_id": rid,
            "city_name": region_names.get(rid, f"City #{rid}"),
            "model_tier": tier,
            "cash_cents": cash_cents,
            "savings_cents": sav_cents,
            "stock_value_cents": stock_cents,
            "net_worth_cents": net_worth,
            "employer_id": emp_id,
            "employer_name": firm_names.get(emp_id) if emp_id is not None else None,
            "degrees": degs,
            "degree_count": len(degs),
            "firms_founded": firms_founded_by_agent.get(aid, 0),
            "court_wins": wins,
            "court_cases": cases,
            "is_legislator": aid in legislator_ids,
            "is_external": aid in external_ids,
            "has_life_plan": lp is not None,
            "career_goal": str(lp["career_goal"]) if lp else None,
            "home_place_id": home_pid,
            "work_place_id": work_pid,
            "current_place_id": current_pid,
            "presence_source": presence_src,
            "activity_state": activity,
            "last_quote": last_quote_by_agent.get(aid),
        }
        tier_buckets[tier].append(entry)
        if entry["alive"] or include_deceased:
            citizens.append(entry)

    for b in buildings:
        pid = b.get("place_id")
        if pid is not None:
            occ = place_occupants.get(int(pid), [])
            b["occupant_count"] = len(occ)
            b["occupant_ids"] = occ[:16]

    # Model-IQ Leaderboard summary
    leaderboard: list[dict[str, Any]] = []
    for tier_key, default_label in (
        ("local", "Local (Ollama)"),
        ("flash", "Flash (DeepSeek)"),
        ("premium", "Premium (OpenAI / Frontier)"),
    ):
        label = _tier_display_label(world_cfg, tier_key, default_label)
        group = tier_buckets[tier_key]
        living = [c for c in group if c["alive"]]
        n_total = len(group)
        n_living = len(living)
        nw_list = [c["net_worth_cents"] for c in living]
        cash_list = [c["cash_cents"] for c in living]
        total_cases = sum(c["court_cases"] for c in group)
        total_wins = sum(c["court_wins"] for c in group)
        leaderboard.append({
            "tier": tier_key,
            "label": label,
            "citizens_total": n_total,
            "citizens_living": n_living,
            "survival_rate": round(n_living / n_total, 4) if n_total else 0.0,
            "avg_cash_cents": int(round(sum(cash_list) / n_living)) if n_living else 0,
            "avg_net_worth_cents": int(round(sum(nw_list) / n_living)) if n_living else 0,
            "median_net_worth_cents": int(round(statistics.median(nw_list))) if nw_list else 0,
            "firms_founded": sum(c["firms_founded"] for c in group),
            "degrees_earned": sum(len(c["degrees"]) for c in group),
            "court_wins": total_wins,
            "court_cases": total_cases,
            "court_win_rate": round(total_wins / total_cases, 4) if total_cases else 0.0,
            "legislator_seats": sum(1 for c in living if c["is_legislator"]),
        })

    # 4. City aggregates
    cities: list[dict[str, Any]] = []
    for r in regions_rows:
        rid = int(r["id"])
        r_citizens = [c for c in citizens if c["region_id"] == rid and c["alive"]]
        r_buildings = [b for b in buildings if b["region_id"] == rid]
        r_parcels = [p for p in parcels if int(p["region_id"]) == rid]
        r_firms = int(store.scalar("SELECT COUNT(*) FROM firms WHERE region_id=? AND status<>'bankrupt'", (rid,), default=0))
        cities.append({
            "id": rid,
            "region_key": str(r["region_key"]),
            "name": str(r["name"]),
            "currency_code": str(r["currency_code"]),
            "x": float(r["x"] or 0.5),
            "y": float(r["y"] or 0.5),
            "specialization": load_json(r["specialization_json"], []),
            "population": len(r_citizens),
            "firms_count": r_firms,
            "hospitals_count": sum(1 for b in r_buildings if b["building_type"] == "hospital"),
            "universities_count": sum(1 for b in r_buildings if b["building_type"] == "university"),
            "buildings_count": len(r_buildings),
            "parcels_total": len(r_parcels),
            "parcels_occupied": sum(1 for p in r_parcels if p.get("owner_firm_id") is not None),
            "max_ring": max((int(p["ring"]) for p in r_parcels), default=0),
        })

    # 5. Stock Market
    firm_prices = _latest_firm_prices(store)
    stock_market: list[dict[str, Any]] = []
    firm_sql = (
        "SELECT f.id, f.name, f.sector, f.status, f.shares_outstanding, "
        "f.region_id, COALESCE(a.balance_cents, 0) AS cash_cents "
        "FROM firms f LEFT JOIN accounts a ON a.id=f.account_id "
        "WHERE f.status IN ('listed','private') ORDER BY (f.status='listed') DESC, f.id"
    )
    firm_params: tuple[Any, ...] = ()
    if firm_limit is not None:
        firm_sql += " LIMIT ?"
        firm_params = (int(firm_limit),)
    for row in store.query(firm_sql, firm_params):
        fid = int(row["id"])
        emps = int(store.scalar("SELECT COUNT(*) FROM employments WHERE firm_id=? AND status='active'", (fid,), default=0))
        price = firm_prices.get(fid)
        shares = int(row["shares_outstanding"] or 0)
        stock_market.append({
            "id": fid,
            "name": str(row["name"]),
            "sector": str(row["sector"] or "services"),
            "status": str(row["status"]),
            "region_id": int(row["region_id"]) if row["region_id"] is not None else None,
            "city_name": region_names.get(int(row["region_id"]), "") if row["region_id"] is not None else "",
            "last_price_cents": price,
            "priced": price is not None,
            "shares_outstanding": shares,
            "market_cap_cents": (price * shares) if price is not None else None,
            "cash_cents": int(row["cash_cents"] or 0),
            "employees": emps,
        })

    # 6. Universities & Scholarships
    universities: list[dict[str, Any]] = []
    if _has_table(store, "education_programs") and _has_table(store, "education_schools"):
        for row in store.query(
            "SELECT p.id AS program_id, s.id AS school_id, s.school_key, f.name AS firm_name, f.region_id, "
            "c.curriculum_key, p.seats, p.fee_per_session_cents, c.required_minutes, c.session_minutes "
            "FROM education_programs p "
            "JOIN education_schools s ON s.id=p.school_id "
            "JOIN education_curricula c ON c.id=p.curriculum_id "
            "JOIN firms f ON f.id=s.firm_id "
            "WHERE s.closed_tick IS NULL ORDER BY p.id"
        ):
            pid = int(row["program_id"])
            enrolled = int(store.scalar("SELECT COUNT(*) FROM education_enrollments WHERE program_id=? AND status='active'", (pid,), default=0))
            grads = int(store.scalar(
                "SELECT COUNT(*) FROM education_credentials ec "
                "JOIN education_enrollments ee ON ee.id=ec.enrollment_id WHERE ee.program_id=?",
                (pid,), default=0,
            ))
            sch_rem = 0
            if _has_table(store, "education_scholarships"):
                sch_rem = int(store.scalar(
                    "SELECT COALESCE(SUM(remaining_cents), 0) FROM education_scholarships WHERE program_id=? AND status='active'",
                    (pid,), default=0,
                ))
            tuition = (int(row["required_minutes"]) // max(1, int(row["session_minutes"]))) * int(row["fee_per_session_cents"])
            universities.append({
                "program_id": pid,
                "school_id": int(row["school_id"]),
                "school_key": str(row["school_key"]),
                "name": str(row["firm_name"]),
                "region_id": int(row["region_id"]) if row["region_id"] is not None else None,
                "major": str(row["curriculum_key"]).removeprefix("major_"),
                "seats": int(row["seats"]),
                "enrolled": enrolled,
                "graduates": grads,
                "tuition_cents": tuition,
                "scholarship_remaining_cents": sch_rem,
            })

    open_court_cases = (
        int(store.scalar("SELECT COUNT(*) FROM legal_matters WHERE status IN ('filed','pleading','hearing','settlement_offered')", default=0))
        if _has_table(store, "legal_matters")
        else 0
    )
    enacted_bills = (
        int(store.scalar("SELECT COUNT(*) FROM bills WHERE status='enacted'", default=0))
        if _has_table(store, "bills")
        else 0
    )
    total_firms = int(store.scalar("SELECT COUNT(*) FROM firms WHERE status<>'bankrupt'", default=0))
    total_spend_usd = (
        round(float(store.scalar("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls", default=0.0)), 4)
        if _has_table(store, "llm_calls")
        else 0.0
    )
    total_conversations = (
        int(store.scalar("SELECT COUNT(*) FROM conversations", default=0))
        if _has_table(store, "conversations")
        else 0
    )
    if _has_table(store, "comm_messages") and _has_table(store, "comm_audiences"):
        comm_summary = public_communication_summary(
            store,
            as_of_tick=tick,
            unseal_lag_ticks=comm_principal.unseal_lag_ticks,
        )
        public_dm_count = int(comm_summary["published"]) + int(
            comm_summary.get("unsealed_total", 0)
        )
        authorized_dm_count = sum(
            1 for item in active_conversations if item["source"] == "direct_message"
        )
        total_direct_messages = max(public_dm_count, authorized_dm_count)
    else:
        total_direct_messages = 0
    routed_models = {
        tier_key: _resolve_tier_model(world_cfg, tier_key)
        for tier_key in ("local", "flash", "premium")
    }

    return {
        "meta": {
            "run_id": run_id,
            "tick": tick,
            "status": str(getattr(world, "status", "idle")),
            "pause_reason": getattr(world, "last_pause_reason", None),
            "semantics_version": int(e.engine_semantics_version),
            "living_citizens": sum(1 for c in citizens if c["alive"]),
            "cities_count": len(cities),
            "corridors_count": len(corridors),
            "firms_count": total_firms,
            "hospitals_count": sum(c["hospitals_count"] for c in cities),
            "universities_count": len(universities),
            "open_court_cases": open_court_cases,
            "enacted_bills": enacted_bills,
            "total_conversations": total_conversations,
            "total_direct_messages": total_direct_messages,
            "total_spend_usd": total_spend_usd,
            "routed_models": routed_models,
            "presets": _build_curated_presets(),
            "ledger_conserved": bool(reconciled_ok and grand_sum_cents == 0),
            "grand_sum_cents": grand_sum_cents,
        },
        "cities": cities,
        "corridors": corridors,
        "parcels": parcels,
        "buildings": buildings,
        "citizens": citizens,
        "active_conversations": active_conversations,
        "model_iq_leaderboard": leaderboard,
        "stock_market": stock_market,
        "universities": universities,
    }


def build_citizen_biography(
    world,
    agent_id: int,
    *,
    principal: Principal | None = None,
    truth_audit=None,
    allowed_event_kinds: frozenset[str] | None = None,
) -> dict[str, Any]:
    store = world.store
    if agent_id < 1 or agent_id > 9_223_372_036_854_775_807:
        raise HTTPException(status_code=404, detail=f"Citizen #{agent_id} not found")
    agent = store.query_one("SELECT * FROM agents WHERE id=?", (int(agent_id),))
    if agent is None:
        raise HTTPException(status_code=404, detail=f"Citizen #{agent_id} not found")

    aid = int(agent["id"])
    region_name = ""
    if agent["region_id"] is not None:
        r = store.query_one("SELECT name FROM regions WHERE id=?", (int(agent["region_id"]),))
        if r:
            region_name = str(r["name"])

    plan_tiers = _active_model_tiers(store)
    tier = plan_tiers.get(aid) or _normalize_model_tier(None, agent["model_tier"])
    checking_map, savings_map = _account_balances_by_agent(store)
    cash_cents = checking_map.get(aid, 0)
    savings_cents = savings_map.get(aid, 0)

    firm_prices = _latest_firm_prices(store)
    portfolio: list[dict[str, Any]] = []
    stock_value_cents = 0
    if _has_table(store, "shares"):
        for row in store.query(
            "SELECT s.firm_id, s.qty, f.name, f.sector "
            "FROM shares s JOIN firms f ON f.id=s.firm_id "
            "WHERE s.holder_type='agent' AND s.holder_id=? AND s.qty > 0 ORDER BY s.qty DESC",
            (aid,),
        ):
            price = firm_prices.get(int(row["firm_id"]))
            val = (int(row["qty"]) * price) if price is not None else None
            if val is not None:
                stock_value_cents += val
            portfolio.append({
                "firm_id": int(row["firm_id"]),
                "firm_name": str(row["name"]),
                "sector": str(row["sector"] or ""),
                "qty": int(row["qty"]),
                "price_cents": price,
                "priced": price is not None,
                "value_cents": val,
            })

    employment = None
    emp_row = store.query_one(
        "SELECT e.firm_id, e.wage_cents, e.start_tick, f.name AS firm_name, f.sector "
        "FROM employments e JOIN firms f ON f.id=e.firm_id "
        "WHERE e.agent_id=? AND e.status='active' ORDER BY e.id DESC LIMIT 1",
        (aid,),
    )
    if emp_row is not None:
        employment = dict(emp_row)

    founded_firms = [
        dict(r)
        for r in store.query(
            "SELECT id, name, sector, status FROM firms WHERE founder_agent_id=? ORDER BY id",
            (aid,),
        )
    ]

    degrees: list[dict[str, Any]] = []
    enrollments: list[dict[str, Any]] = []
    if _has_table(store, "education_credentials") and _has_table(store, "education_enrollments"):
        degrees = [
            dict(r)
            for r in store.query(
                "SELECT c.curriculum_key, ec.awarded_tick, s.school_key "
                "FROM education_credentials ec "
                "JOIN education_curricula c ON c.id=ec.curriculum_id "
                "JOIN education_enrollments ee ON ee.id=ec.enrollment_id "
                "JOIN education_programs p ON p.id=ee.program_id "
                "JOIN education_schools s ON s.id=p.school_id "
                "WHERE ec.student_id=? ORDER BY ec.awarded_tick DESC",
                (aid,),
            )
        ]
    if _has_table(store, "education_enrollments"):
        enrollments = [
            dict(r)
            for r in store.query(
                "SELECT c.curriculum_key, ee.status, ee.delivered_minutes AS completed_minutes, c.required_minutes "
                "FROM education_enrollments ee "
                "JOIN education_programs p ON p.id=ee.program_id "
                "JOIN education_curricula c ON c.id=p.curriculum_id "
                "WHERE ee.student_id=? ORDER BY ee.id DESC LIMIT 10",
                (aid,),
            )
        ]

    household_members: list[dict[str, Any]] = []
    if _has_table(store, "household_memberships"):
        hh_row = store.query_one(
            "SELECT household_id FROM household_memberships WHERE agent_id=? AND left_tick IS NULL LIMIT 1",
            (aid,),
        )
        if hh_row is not None:
            household_members = [
                dict(r)
                for r in store.query(
                    "SELECT hm.agent_id, a.name, a.age, hm.role "
                    "FROM household_memberships hm JOIN agents a ON a.id=hm.agent_id "
                    "WHERE hm.household_id=? AND hm.left_tick IS NULL ORDER BY hm.agent_id",
                    (int(hh_row["household_id"]),),
                )
            ]

    life_plan = world.economy.life_plans.get(aid) if _has_table(store, "agent_life_plans") else None

    court_matters: list[dict[str, Any]] = []
    if _has_table(store, "legal_matters"):
        court_matters = [
            dict(r)
            for r in store.query(
                "SELECT m.id, m.claim_type, m.status, m.filed_tick, m.resolved_tick, "
                "d.outcome, d.rationale_summary "
                "FROM legal_matters m LEFT JOIN legal_decisions d ON d.matter_id=m.id "
                "WHERE (m.claimant_type='agent' AND m.claimant_id=?) "
                "   OR (m.respondent_type='agent' AND m.respondent_id=?) "
                "ORDER BY m.id DESC LIMIT 15",
                (aid, aid),
            )
        ]

    legislator = None
    if _has_table(store, "legislators"):
        leg_row = store.query_one(
            "SELECT l.id, l.chamber, l.seat_number, l.term_start_tick, l.term_end_tick, p.name AS party_name "
            "FROM legislators l JOIN political_parties p ON p.id=l.party_id "
            "WHERE l.agent_id=? AND l.active=1 LIMIT 1",
            (aid,),
        )
        if leg_row is not None:
            legislator = dict(leg_row)

    promises: list[dict[str, Any]] = []
    if _has_table(store, "political_promises"):
        promises = [
            dict(r)
            for r in store.query(
                "SELECT id, target_rule, direction, target_value, summary, status, promised_tick, evaluated_tick, evaluated_bill_id "
                "FROM political_promises WHERE agent_id=? ORDER BY id DESC LIMIT 15",
                (aid,),
            )
        ]

    is_external = False
    if _has_table(store, "external_agent_connections"):
        is_external = (
            store.query_one("SELECT 1 FROM external_agent_connections WHERE actor_id=? LIMIT 1", (aid,))
            is not None
        )

    if allowed_event_kinds is None:
        event_rows = store.query(
            "SELECT id, tick, phase, kind, payload_json FROM events "
            "WHERE subject_type='agent' AND subject_id=? ORDER BY id DESC LIMIT 20",
            (aid,),
        )
    elif allowed_event_kinds:
        sorted_kinds = sorted(allowed_event_kinds)
        placeholders = ",".join("?" for _ in sorted_kinds)
        event_rows = store.query(
            "SELECT id, tick, phase, kind, payload_json FROM events "
            f"WHERE subject_type='agent' AND subject_id=? AND kind IN ({placeholders}) "
            "ORDER BY id DESC LIMIT 20",
            (aid, *sorted_kinds),
        )
    else:
        event_rows = []
    recent_events = [
        {
            "id": int(r["id"]),
            "tick": int(r["tick"]),
            "phase": str(r["phase"]),
            "kind": str(r["kind"]),
            "payload": load_json(r["payload_json"], {}),
        }
        for r in event_rows
    ]

    news_mentions: list[dict[str, Any]] = []
    agent_name = str(agent["name"])
    if _has_table(store, "news_articles"):
        escaped_name = agent_name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like_pat = f"%{escaped_name}%"
        news_mentions = [
            dict(r)
            for r in store.query(
                "SELECT id, tick, outlet_name, headline FROM news_articles "
                "WHERE headline LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT 8",
                (like_pat, like_pat),
            )
        ]

    current_place_name: str | None = None
    if _has_table(store, "effective_presence") and _has_table(store, "places"):
        p_row = store.query_one(
            "SELECT p.name FROM effective_presence ep JOIN places p ON p.id=ep.place_id "
            "WHERE ep.agent_id=? ORDER BY ep.tick DESC, (ep.slot='business') DESC LIMIT 1",
            (aid,),
        )
        if p_row is not None:
            current_place_name = re.sub(r"\s+Workplace$", "", str(p_row["name"] or "")).strip() or None

    bio_agent_names = {
        int(r["id"]): str(r["name"])
        for r in store.query("SELECT id, name FROM agents")
    }
    recent_conversations: list[dict[str, Any]] = []
    if _has_table(store, "messages") and _has_table(store, "conversations"):
        for mr in store.query(
            "SELECT m.id, m.conv_id, m.tick, m.agent_id, m.text, c.topic, c.participant_ids "
            "FROM messages m JOIN conversations c ON c.id=m.conv_id "
            "WHERE m.agent_id=? OR ("
            "  json_valid(c.participant_ids) AND EXISTS ("
            "    SELECT 1 FROM json_each(c.participant_ids) je WHERE CAST(je.value AS INTEGER)=?"
            "  )"
            ") "
            "ORDER BY m.tick DESC, m.id DESC LIMIT 10",
            (aid, aid),
        ):
            raw_pids = load_json(mr["participant_ids"], [])
            pids = [int(p) for p in raw_pids if isinstance(p, (int, float)) or str(p).isdigit()]
            if aid not in pids and int(mr["agent_id"]) != aid:
                continue
            speaker_id = int(mr["agent_id"])
            partner_id = next((p for p in pids if p != aid), None)
            recent_conversations.append({
                "id": f"conv:{mr['conv_id']}:m:{mr['id']}",
                "source": "conversation",
                "tick": int(mr["tick"]),
                "topic": str(mr["topic"] or "Conversation"),
                "speaker_id": speaker_id,
                "speaker_name": bio_agent_names.get(speaker_id, f"Citizen #{speaker_id}"),
                "partner_id": partner_id,
                "partner_name": bio_agent_names.get(partner_id, f"Citizen #{partner_id}") if partner_id else None,
                "text": str(mr["text"] or ""),
            })
    if _has_table(store, "comm_messages") and _has_table(store, "comm_threads"):
        current_tick = int(store.tick)
        comm_principal, comm_audit = _resolve_comm_principal(
            world, principal=principal, truth_audit=truth_audit
        )
        comm_policy = CommunicationPolicy(store, truth_audit=comm_audit)
        dm_added = 0
        for dm in store.query(
            "SELECT id FROM comm_messages "
            "WHERE sender_agent_id=? AND created_tick<=? "
            "ORDER BY created_tick DESC, id DESC LIMIT 48",
            (aid, current_tick),
        ):
            auth_msg = comm_policy.authorized_message(
                comm_principal,
                int(dm["id"]),
                as_of_tick=current_tick,
                include_body=True,
            )
            if auth_msg is None:
                continue
            recent_conversations.append({
                "id": f"dm:{auth_msg['id']}",
                "source": "direct_message",
                "tick": int(auth_msg["created_tick"]),
                "topic": str(auth_msg["subject"] or "Direct Message"),
                "visibility": str(auth_msg["visibility"] or "participants"),
                "access_basis": auth_msg.get("access_basis"),
                "speaker_id": aid,
                "speaker_name": agent_name,
                "partner_id": None,
                "partner_name": None,
                "text": str(auth_msg["body_text"] or ""),
            })
            dm_added += 1
            if dm_added >= 6:
                break
    recent_conversations.sort(key=lambda it: int(it["tick"]), reverse=True)
    recent_conversations = recent_conversations[:10]

    return {
        "profile": {
            "id": aid,
            "name": agent_name,
            "occupation": str(agent["occupation"] or "citizen"),
            "role": str(agent["role"] or "citizen"),
            "age": int(agent["age"] or 0),
            "health": str(agent["health"] or "healthy"),
            "alive": bool(agent["alive"]),
            "retired": bool(agent["retired"]),
            "region_id": int(agent["region_id"]) if agent["region_id"] is not None else None,
            "city_name": region_name,
            "model_tier": tier,
            "is_external": is_external,
            "arrived_tick": int(agent["arrived_tick"] or 0),
            "died_tick": int(agent["died_tick"]) if agent["died_tick"] is not None else None,
            "current_place_name": current_place_name,
        },
        "finances": {
            "cash_cents": cash_cents,
            "savings_cents": savings_cents,
            "stock_value_cents": stock_value_cents,
            "net_worth_cents": cash_cents + savings_cents + stock_value_cents,
        },
        "portfolio": portfolio,
        "employment": employment,
        "founded_firms": founded_firms,
        "education": {
            "degrees": degrees,
            "enrollments": enrollments,
        },
        "household": household_members,
        "life_plan": life_plan,
        "court_matters": court_matters,
        "legislator": legislator,
        "promises": promises,
        "recent_events": recent_events,
        "recent_conversations": recent_conversations,
        "news_mentions": news_mentions,
    }


def build_civilization_pulse(
    world,
    *,
    article_limit: int | None = 25,
    trial_limit: int | None = 20,
    principal: Principal | None = None,
    truth_audit=None,
) -> dict[str, Any]:
    store = world.store

    # 1. Newspaper Front Page + Grounding/Distortion Audits
    articles: list[dict[str, Any]] = []
    if _has_table(store, "news_articles"):
        has_audits = _has_table(store, "news_distortion_audits")
        if has_audits:
            art_sql = (
                "SELECT a.id, a.tick, a.outlet_name, a.headline, a.body, a.tone, "
                "a.source_event_ids, a.slant_tags, "
                "au.beat, au.distortion_score, au.cited_event_count, "
                "au.verified_entity_count, au.ungrounded_numeric_count "
                "FROM news_articles a "
                "LEFT JOIN news_distortion_audits au ON au.article_id=a.id "
                "ORDER BY a.id DESC"
            )
        else:
            art_sql = (
                "SELECT id, tick, outlet_name, headline, body, tone, source_event_ids, slant_tags "
                "FROM news_articles ORDER BY id DESC"
            )
        art_params: tuple[Any, ...] = ()
        if article_limit is not None:
            art_sql += " LIMIT ?"
            art_params = (int(article_limit),)
        rows = store.query(art_sql, art_params)
        for row in rows:
            item = dict(row)
            item["source_event_ids"] = load_json(item.get("source_event_ids"), [])
            item["slant_tags"] = load_json(item.get("slant_tags"), [])
            item["beat"] = str(item.get("beat") or "economy")
            item["distortion_score"] = (
                float(item["distortion_score"])
                if item.get("distortion_score") is not None
                else 0.0
            )
            articles.append(item)

    # 2. Adversarial Court Trials & Precedents
    trials: list[dict[str, Any]] = []
    if _has_table(store, "legal_matters"):
        has_turns = _has_table(store, "court_trial_turns")
        trial_sql = (
            "SELECT m.id, m.claim_type, m.status, m.venue, m.filed_tick, m.resolved_tick, "
            "m.claimant_type, m.claimant_id, m.respondent_type, m.respondent_id, "
            "d.outcome, d.rationale_summary, d.remedy_json "
            "FROM legal_matters m LEFT JOIN legal_decisions d ON d.matter_id=m.id "
            "ORDER BY m.id DESC"
        )
        trial_params: tuple[Any, ...] = ()
        if trial_limit is not None:
            trial_sql += " LIMIT ?"
            trial_params = (int(trial_limit),)
        matters = store.query(trial_sql, trial_params)
        for m in matters:
            item = dict(m)
            item["remedy"] = load_json(item.pop("remedy_json", "{}"), {})
            item["transcript"] = (
                world.economy.courts.trial_transcript(int(m["id"])) if has_turns else []
            )
            trials.append(item)

    precedents: list[dict[str, Any]] = []
    if _has_table(store, "legal_precedents"):
        precedents = [
            dict(r)
            for r in store.query(
                "SELECT p.*, a.name AS judge_name "
                "FROM legal_precedents p LEFT JOIN agents a ON a.id=p.judge_agent_id "
                "ORDER BY p.decided_tick DESC, p.id DESC LIMIT 20"
            )
        ]

    # 3. City Hall: Legislators, Bills & Verifiable Promises
    legislators: list[dict[str, Any]] = []
    if _has_table(store, "legislators"):
        legislators = [
            dict(r)
            for r in store.query(
                "SELECT l.id, l.agent_id, a.name, a.kind, l.chamber, l.seat_number, "
                "p.name AS party_name, l.term_start_tick, l.term_end_tick "
                "FROM legislators l "
                "JOIN agents a ON a.id=l.agent_id "
                "JOIN political_parties p ON p.id=l.party_id "
                "WHERE l.active=1 ORDER BY (a.kind='citizen') DESC, l.chamber, l.seat_number"
            )
        ]

    bills: list[dict[str, Any]] = []
    if _has_table(store, "bills"):
        for r in store.query("SELECT * FROM bills ORDER BY id DESC LIMIT 20"):
            b = dict(r)
            b["policy_changes"] = load_json(b.pop("policy_changes_json", "{}"), {})
            bills.append(b)

    promises: list[dict[str, Any]] = []
    if _has_table(store, "political_promises"):
        promises = [
            dict(r)
            for r in store.query(
                "SELECT pp.*, a.name AS agent_name "
                "FROM political_promises pp JOIN agents a ON a.id=pp.agent_id "
                "ORDER BY pp.id DESC LIMIT 30"
            )
        ]

    pulse_plan_tiers = _active_model_tiers(store)
    pulse_agent_info = {
        int(r["id"]): {
            "name": str(r["name"]),
            "occupation": str(r["occupation"] or "citizen"),
            "model_tier": pulse_plan_tiers.get(int(r["id"])) or _normalize_model_tier(None, r["model_tier"]),
        }
        for r in store.query("SELECT id, name, occupation, model_tier FROM agents")
    }
    comm_principal, comm_audit = _resolve_comm_principal(
        world, principal=principal, truth_audit=truth_audit
    )
    communications = _build_communications(
        store,
        pulse_agent_info,
        world_config=getattr(world, "config", None),
        principal=comm_principal,
        truth_audit=comm_audit,
        conv_limit=24,
        dm_limit=24,
        total_limit=44,
    )

    return {
        "tick": int(store.tick),
        "articles": articles,
        "trials": trials,
        "precedents": precedents,
        "legislators": legislators,
        "bills": bills,
        "promises": promises,
        "communications": communications,
    }


def install_living_civ_routes(app, world, *, hosted_safe: bool = False) -> None:
    """Install local Living Civilization observatory endpoints.

    Fails closed in hosted_safe mode because overview and citizen biography
    projections expose private account balances, portfolios, and LifePlans.
    Communication fields always pass through CommunicationPolicy; private
    communications require an explicit truth=true request with a recorded
    operator_workspace inspection audit.
    """
    if hosted_safe:
        return

    router = APIRouter(prefix="/api/v2/civilization", tags=["living-civilization"])

    def _route_comm_principal(
        *, truth: bool = False, owner_id: str = "local-operator"
    ) -> tuple[Principal, Any]:
        store = world.store
        if not truth:
            return (
                ordinary_principal_for_store(
                    store, getattr(world, "config", None), as_of_tick=int(store.tick)
                ),
                None,
            )
        workspace = getattr(app.state, "operator_workspace", None)
        if workspace is None:
            raise HTTPException(
                status_code=403,
                detail="operator truth inspection requires an active audit workspace",
            )
        run_lineage = lineage(store)
        audit = workspace.truth_audit(
            owner_id=owner_id,
            run_id=run_lineage["run_id"],
            fork_id=run_lineage["fork_id"],
        )
        return Principal(f"operator:{owner_id}", operator_truth=True), audit

    @router.get("/overview")
    async def civilization_overview(
        truth: bool = Query(default=False),
        x_operator_id: str = Header(default="local-operator"),
    ):
        comm_principal, comm_audit = _route_comm_principal(
            truth=truth, owner_id=x_operator_id
        )
        return build_civilization_overview(
            world, principal=comm_principal, truth_audit=comm_audit
        )

    @router.get("/citizen/{agent_id}")
    async def civilization_citizen_biography(
        agent_id: int,
        truth: bool = Query(default=False),
        x_operator_id: str = Header(default="local-operator"),
    ):
        comm_principal, comm_audit = _route_comm_principal(
            truth=truth, owner_id=x_operator_id
        )
        return build_citizen_biography(
            world, agent_id, principal=comm_principal, truth_audit=comm_audit
        )

    @router.get("/pulse")
    async def civilization_pulse(
        truth: bool = Query(default=False),
        x_operator_id: str = Header(default="local-operator"),
    ):
        comm_principal, comm_audit = _route_comm_principal(
            truth=truth, owner_id=x_operator_id
        )
        return build_civilization_pulse(
            world, principal=comm_principal, truth_audit=comm_audit
        )

    app.include_router(router)


_PRIVATE_HOSTED_OVERVIEW_META_KEYS = frozenset({
    "pause_reason",
    "presets",
    "total_spend_usd",
})

_PRIVATE_HOSTED_CITIZEN_KEYS = frozenset({
    "career_goal",
    "cash_cents",
    "has_life_plan",
    "net_worth_cents",
    "savings_cents",
    "stock_value_cents",
})


def _sanitize_hosted_overview(
    payload: dict[str, Any],
    *,
    bankrupt_firm_ids: frozenset[int] = frozenset(),
    active_enrollment_agents: frozenset[int] = frozenset(),
) -> dict[str, Any]:
    """Strip private citizen/firm balances, LifePlans, and operator metadata for hosted readers."""
    clean = dict(payload)
    meta = dict(clean.get("meta") or {})
    for key in _PRIVATE_HOSTED_OVERVIEW_META_KEYS:
        meta.pop(key, None)
    clean["meta"] = meta

    sanitized_citizens: list[dict[str, Any]] = []
    for raw_citizen in clean.get("citizens") or []:
        if not isinstance(raw_citizen, dict):
            continue
        citizen = {
            k: v
            for k, v in raw_citizen.items()
            if k not in _PRIVATE_HOSTED_CITIZEN_KEYS
        }
        # Re-derive activity from public predicates without the private cash_cents < 5000
        # threshold when a healthy citizen is not employed by a bankrupt firm.
        if citizen.get("activity_state") == "distressed" and citizen.get("health") == "healthy":
            emp_id = citizen.get("employer_id")
            if emp_id is None or int(emp_id) not in bankrupt_firm_ids:
                if int(citizen["id"]) in active_enrollment_agents:
                    citizen["activity_state"] = "studying"
                elif citizen.get("is_legislator"):
                    citizen["activity_state"] = "governing"
                elif int(citizen.get("firms_founded") or 0) > 0:
                    citizen["activity_state"] = "founder"
                elif emp_id is not None:
                    citizen["activity_state"] = "working"
                else:
                    citizen["activity_state"] = "commons"
        sanitized_citizens.append(citizen)
    clean["citizens"] = sanitized_citizens

    sanitized_stock_market: list[dict[str, Any]] = []
    for raw_firm in clean.get("stock_market") or []:
        if not isinstance(raw_firm, dict):
            continue
        firm = dict(raw_firm)
        # Firm cash accounts remain behind the issuer disclosure boundary in hosted mode.
        firm.pop("cash_cents", None)
        sanitized_stock_market.append(firm)
    clean["stock_market"] = sanitized_stock_market

    sanitized_leaderboard: list[dict[str, Any]] = []
    for raw_tier in clean.get("model_iq_leaderboard") or []:
        if not isinstance(raw_tier, dict):
            continue
        tier_row = dict(raw_tier)
        # Enforce k-anonymity (k >= 3) on per-tier wealth aggregates so a small
        # tier cannot reveal an individual citizen's private balance.
        if int(tier_row.get("citizens_living") or 0) < 3:
            tier_row["avg_cash_cents"] = None
            tier_row["avg_net_worth_cents"] = None
            tier_row["median_net_worth_cents"] = None
        sanitized_leaderboard.append(tier_row)
    clean["model_iq_leaderboard"] = sanitized_leaderboard
    return clean


def _sanitize_hosted_pulse(payload: dict[str, Any]) -> dict[str, Any]:
    """Strip operator-only court rationales and duplicate holding/transcript projections."""
    clean = dict(payload)
    sanitized_trials: list[dict[str, Any]] = []
    for raw_trial in clean.get("trials") or []:
        if not isinstance(raw_trial, dict):
            continue
        trial = dict(raw_trial)
        trial.pop("rationale_summary", None)
        trial["transcript"] = []
        sanitized_trials.append(trial)
    clean["trials"] = sanitized_trials

    sanitized_precedents: list[dict[str, Any]] = []
    for raw_precedent in clean.get("precedents") or []:
        if not isinstance(raw_precedent, dict):
            continue
        precedent = dict(raw_precedent)
        precedent.pop("holding_summary", None)
        sanitized_precedents.append(precedent)
    clean["precedents"] = sanitized_precedents
    return clean


def _sanitize_hosted_citizen_biography(
    payload: dict[str, Any], *, allowed_event_kinds: frozenset[str]
) -> dict[str, Any]:
    """Strip private finances, portfolios, LifePlans, wages, and raw event payloads."""
    clean = dict(payload)
    for key in ("finances", "portfolio", "life_plan"):
        clean.pop(key, None)

    employment = clean.get("employment")
    if isinstance(employment, dict):
        sanitized_emp = dict(employment)
        sanitized_emp.pop("wage_cents", None)
        clean["employment"] = sanitized_emp

    sanitized_matters: list[dict[str, Any]] = []
    for raw_matter in clean.get("court_matters") or []:
        if not isinstance(raw_matter, dict):
            continue
        matter = dict(raw_matter)
        matter.pop("rationale_summary", None)
        sanitized_matters.append(matter)
    clean["court_matters"] = sanitized_matters

    sanitized_events: list[dict[str, Any]] = []
    for raw_event in clean.get("recent_events") or []:
        if not isinstance(raw_event, dict):
            continue
        kind = str(raw_event.get("kind") or "")
        if kind not in allowed_event_kinds:
            continue
        sanitized_events.append({
            "id": int(raw_event["id"]),
            "tick": int(raw_event["tick"]),
            "phase": str(raw_event.get("phase") or ""),
            "kind": kind,
        })
    clean["recent_events"] = sanitized_events
    return clean


def install_hosted_living_civ_routes(app, world) -> None:
    """Install privacy-filtered Living Civilization endpoints for hosted workers.

    Installed explicitly by the hosted worker and supervisor wrappers rather than
    raw ``create_app(..., hosted_safe=True)`` so standalone hosted-safe apps
    continue to fail closed. All endpoints reject ``truth`` queries, enforce
    ordinary ``CommunicationPolicy`` access (never ``operator_truth``), never
    query ``memories``, and strip private finances, portfolios, and LifePlans.
    """
    router = APIRouter(prefix="/api/v2/civilization", tags=["living-civilization-hosted"])

    def _ordinary_comm_principal(request: Request) -> Principal:
        for key in request.query_params.keys():
            if key.lower() == "truth":
                raise HTTPException(
                    status_code=403,
                    detail={"code": "hosted_truth_forbidden"},
                )
        store = world.store
        return ordinary_principal_for_store(
            store, getattr(world, "config", None), as_of_tick=int(store.tick)
        )

    @router.get("/overview")
    async def hosted_civilization_overview(request: Request):
        comm_principal = _ordinary_comm_principal(request)
        raw = build_civilization_overview(
            world, principal=comm_principal, truth_audit=None
        )
        bankrupt_firm_ids = frozenset(
            int(row["id"])
            for row in world.store.query("SELECT id FROM firms WHERE status='bankrupt'")
        )
        active_enrollment_agents = (
            frozenset(
                int(row["student_id"])
                for row in world.store.query(
                    "SELECT DISTINCT student_id FROM education_enrollments WHERE status='active'"
                )
            )
            if _has_table(world.store, "education_enrollments")
            else frozenset()
        )
        return _sanitize_hosted_overview(
            raw,
            bankrupt_firm_ids=bankrupt_firm_ids,
            active_enrollment_agents=active_enrollment_agents,
        )

    @router.get("/pulse")
    async def hosted_civilization_pulse(request: Request):
        comm_principal = _ordinary_comm_principal(request)
        raw = build_civilization_pulse(
            world, principal=comm_principal, truth_audit=None
        )
        return _sanitize_hosted_pulse(raw)

    @router.get("/citizen/{agent_id}")
    async def hosted_civilization_citizen_biography(agent_id: int, request: Request):
        comm_principal = _ordinary_comm_principal(request)
        allowed_event_kinds = public_reportable_event_kinds(
            semantics_version=int(world.economy.engine_semantics_version),
            config=getattr(world, "config", None),
        )
        raw = build_citizen_biography(
            world,
            agent_id,
            principal=comm_principal,
            truth_audit=None,
            allowed_event_kinds=allowed_event_kinds,
        )
        return _sanitize_hosted_citizen_biography(
            raw, allowed_event_kinds=allowed_event_kinds
        )

    app.include_router(router)
