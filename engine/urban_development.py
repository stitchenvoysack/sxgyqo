# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Firm-funded urban construction with typed buildings, dynamic parcel expansion, escrow, and valid-time views.

Semantics 13-28 retain the fixed single-template ``workplace`` catalog and 8
seeded parcels per region so historical replays remain exact. Semantics 29+
(``living_civilization_v1``) unlocks typed civic and commercial buildings
(housing, workplace, retail, hospital, university, courthouse, media_house,
transit_hub), concentric street-grid parcel ring expansion, and scarcity land
pricing with full ledger conservation and escrow refunds.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .semantics import LIVING_CIVILIZATION_SEMANTICS_VERSION

CATALOG = [
    {
        "template_key": "workplace",
        "name": "Firm workplace",
        "cost_cents": 50000,
        "capacity": 12,
        "duration_ticks": 3,
        "zone_key": "commercial",
        "cancellation_refund_bps": 10000,
        "demolition_refund_cents": 0,
    }
]

LIVING_CIV_CATALOG = [
    {
        "template_key": "workplace",
        "name": "Firm workplace",
        "cost_cents": 50000,
        "capacity": 12,
        "duration_ticks": 3,
        "zone_key": "commercial",
        "allowed_zones": ("commercial",),
        "place_kind": "firm_workplace",
        "cancellation_refund_bps": 10000,
        "demolition_refund_cents": 0,
    },
    {
        "template_key": "retail",
        "name": "Retail storefront",
        "cost_cents": 45000,
        "capacity": 16,
        "duration_ticks": 3,
        "zone_key": "commercial",
        "allowed_zones": ("commercial",),
        "place_kind": "retail_shop",
        "cancellation_refund_bps": 10000,
        "demolition_refund_cents": 0,
    },
    {
        "template_key": "housing",
        "name": "Residential apartment block",
        "cost_cents": 60000,
        "capacity": 16,
        "duration_ticks": 4,
        "zone_key": "residential",
        "allowed_zones": ("residential",),
        "place_kind": "residential_housing",
        "cancellation_refund_bps": 10000,
        "demolition_refund_cents": 0,
    },
    {
        "template_key": "hospital",
        "name": "Community hospital",
        "cost_cents": 120000,
        "capacity": 20,
        "duration_ticks": 5,
        "zone_key": "civic",
        "allowed_zones": ("civic", "commercial"),
        "place_kind": "hospital",
        "cancellation_refund_bps": 10000,
        "demolition_refund_cents": 0,
    },
    {
        "template_key": "university",
        "name": "University campus",
        "cost_cents": 110000,
        "capacity": 24,
        "duration_ticks": 5,
        "zone_key": "civic",
        "allowed_zones": ("civic", "commercial"),
        "place_kind": "university",
        "cancellation_refund_bps": 10000,
        "demolition_refund_cents": 0,
    },
    {
        "template_key": "courthouse",
        "name": "Municipal courthouse",
        "cost_cents": 100000,
        "capacity": 16,
        "duration_ticks": 4,
        "zone_key": "civic",
        "allowed_zones": ("civic",),
        "place_kind": "courthouse",
        "cancellation_refund_bps": 10000,
        "demolition_refund_cents": 0,
    },
    {
        "template_key": "media_house",
        "name": "Newsroom & broadcast house",
        "cost_cents": 55000,
        "capacity": 12,
        "duration_ticks": 3,
        "zone_key": "commercial",
        "allowed_zones": ("commercial", "civic"),
        "place_kind": "media_house",
        "cancellation_refund_bps": 10000,
        "demolition_refund_cents": 0,
    },
    {
        "template_key": "transit_hub",
        "name": "Regional transit hub",
        "cost_cents": 90000,
        "capacity": 30,
        "duration_ticks": 4,
        "zone_key": "civic",
        "allowed_zones": ("civic", "commercial"),
        "place_kind": "transit_hub",
        "cancellation_refund_bps": 10000,
        "demolition_refund_cents": 0,
    },
]

_LIVING_CIV_BY_KEY = {item["template_key"]: item for item in LIVING_CIV_CATALOG}
_RING_RE = re.compile(r":ring:(\d+):")
MAX_EXPANSION_RINGS = 10
MIN_VACANT_PER_ZONE = 2


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _parcel_ring(parcel_key: str) -> int:
    match = _RING_RE.search(str(parcel_key or ""))
    return int(match.group(1)) if match else 0


class UrbanDevelopment:
    def __init__(self, economy):
        self.e = economy
        self.store = economy.store
        self.ledger = economy.ledger
        self.living_civ = economy.engine_semantics_version >= LIVING_CIVILIZATION_SEMANTICS_VERSION
        self.enabled = (
            economy.engine_semantics_version >= 13
            and economy.city.enabled
            and bool(economy.config.get("urban_development", {}).get("enabled", False))
        )

    def catalog(self) -> list[dict]:
        if not self.living_civ:
            return list(CATALOG)
        return [
            {
                "template_key": item["template_key"],
                "name": item["name"],
                "cost_cents": item["cost_cents"],
                "capacity": item["capacity"],
                "duration_ticks": item["duration_ticks"],
                "zone_key": item["zone_key"],
                "allowed_zones": list(item["allowed_zones"]),
                "place_kind": item["place_kind"],
                "cancellation_refund_bps": item["cancellation_refund_bps"],
                "demolition_refund_cents": item["demolition_refund_cents"],
            }
            for item in LIVING_CIV_CATALOG
        ]

    def quote_cost_cents(self, template_key: str, parcel_key: str = "") -> int:
        if not self.living_civ:
            return int(CATALOG[0]["cost_cents"])
        spec = _LIVING_CIV_BY_KEY[template_key]
        ring = _parcel_ring(parcel_key)
        return int(spec["cost_cents"]) * (10000 + ring * 1000) // 10000

    def initialize_region_parcels(self, region_id: int, tick: int, *, region_x: float | None = None, region_y: float | None = None) -> int:
        """Seed Ring 0 street-aligned parcels for a single city/region (Semantics 29+)."""
        if not self.enabled or not self.living_civ:
            return 0
        existing = int(self.store.scalar("SELECT COUNT(*) FROM urban_parcels WHERE region_id=?", (region_id,), default=0))
        if existing > 0:
            return 0
        if region_x is None or region_y is None:
            row = self.store.query_one("SELECT x, y FROM regions WHERE id=?", (region_id,))
            if not row:
                return 0
            region_x = float(row["x"] or 0.5)
            region_y = float(row["y"] or 0.5)
        # 12 street-grid parcels on Ring 0: 5 commercial, 4 residential, 3 civic.
        ring0_layout = (
            (-1.5, -0.025, "commercial"),
            (-0.5, -0.025, "commercial"),
            (0.5, -0.025, "commercial"),
            (1.5, -0.025, "commercial"),
            (-1.5, 0.000, "commercial"),
            (-0.5, 0.000, "civic"),
            (0.5, 0.000, "civic"),
            (1.5, 0.000, "civic"),
            (-1.5, 0.028, "residential"),
            (-0.5, 0.028, "residential"),
            (0.5, 0.028, "residential"),
            (1.5, 0.028, "residential"),
        )
        created = 0
        for slot, (dx_col, dy, zone) in enumerate(ring0_layout):
            px = min(0.98, max(0.02, region_x + dx_col * 0.018))
            py = min(0.98, max(0.02, region_y + dy))
            self.store.execute(
                "INSERT OR IGNORE INTO urban_parcels(parcel_key,region_id,x,y,zone_key,blocked,created_tick) VALUES(?,?,?,?,?,?,?)",
                (f"region:{region_id}:ring:0:parcel:{slot}", region_id, px, py, zone, 0, tick),
            )
            created += 1
        return created

    def ensure_parcel_supply(self, region_id: int, tick: int, *, phase: str = "FINALIZE") -> int:
        """Automatically expand concentric street-grid rings when land grows scarce (Semantics 29+)."""
        if not self.enabled or not self.living_civ:
            return 0
        row = self.store.query_one("SELECT x, y FROM regions WHERE id=?", (region_id,))
        if not row:
            return 0
        zones_needing_land = []
        for zone in ("commercial", "residential", "civic"):
            vacant = int(
                self.store.scalar(
                    "SELECT COUNT(*) FROM urban_parcels WHERE region_id=? AND zone_key=? AND blocked=0 AND owner_firm_id IS NULL",
                    (region_id, zone),
                    default=0,
                )
            )
            if vacant <= MIN_VACANT_PER_ZONE:
                zones_needing_land.append(zone)
        if not zones_needing_land:
            return 0
        keys = [
            str(r["parcel_key"])
            for r in self.store.query("SELECT parcel_key FROM urban_parcels WHERE region_id=?", (region_id,))
        ]
        current_max_ring = max((_parcel_ring(k) for k in keys), default=0)
        next_ring = current_max_ring + 1
        if next_ring > MAX_EXPANSION_RINGS:
            return 0
        rx = float(row["x"] or 0.5)
        ry = float(row["y"] or 0.5)
        step = 0.024 * (next_ring + 1)
        # 8 street-aligned parcels around the perimeter of ring `next_ring`.
        perimeter = (
            (-1.5, -1.0, "commercial"),
            (-0.5, -1.0, "commercial"),
            (0.5, -1.0, "civic"),
            (1.5, -1.0, "commercial"),
            (-1.5, 1.0, "residential"),
            (-0.5, 1.0, "residential"),
            (0.5, 1.0, "civic"),
            (1.5, 1.0, "residential"),
        )
        added = 0
        for slot, (dx_u, dy_u, zone) in enumerate(perimeter):
            px = min(0.98, max(0.02, rx + dx_u * step * 0.7))
            py = min(0.98, max(0.02, ry + dy_u * step * 0.7))
            self.store.execute(
                "INSERT OR IGNORE INTO urban_parcels(parcel_key,region_id,x,y,zone_key,blocked,created_tick) VALUES(?,?,?,?,?,?,?)",
                (f"region:{region_id}:ring:{next_ring}:parcel:{slot}", region_id, px, py, zone, 0, tick),
            )
            added += 1
        self.store.log_event(
            tick,
            "urban_ring_expanded",
            {
                "region_id": int(region_id),
                "ring": next_ring,
                "parcels_added": added,
                "trigger_zones": zones_needing_land,
            },
            phase=phase,
            subject_type="region",
            subject_id=int(region_id),
            importance=2.0,
        )
        return added

    def initialize(self, tick):
        if not self.enabled or self.store.scalar("SELECT COUNT(*) FROM urban_parcels"):
            return
        if self.living_civ:
            for region in self.store.query("SELECT id,x,y FROM regions ORDER BY id"):
                self.initialize_region_parcels(
                    int(region["id"]),
                    tick,
                    region_x=float(region["x"] or 0.5),
                    region_y=float(region["y"] or 0.5),
                )
            self.snapshot(tick)
            return
        for region in self.store.query("SELECT id,x,y FROM regions ORDER BY id"):
            for slot in range(8):
                self.store.execute(
                    "INSERT OR IGNORE INTO urban_parcels(parcel_key,region_id,x,y,zone_key,blocked,created_tick) VALUES(?,?,?,?,?,?,?)",
                    (
                        f"region:{region['id']}:parcel:{slot}",
                        region["id"],
                        min(0.98, max(0.02, float(region["x"] or 0.5) + (slot % 4 - 1.5) * 0.018)),
                        min(0.98, max(0.02, float(region["y"] or 0.5) + (0.04 if slot < 4 else 0.065))),
                        "commercial" if slot < 7 else "residential",
                        1 if slot == 6 else 0,
                        tick,
                    ),
                )
        self.snapshot(tick)

    def _firm_authorized(self, actor_id: int, firm) -> bool:
        if not firm or firm["status"] not in ("private", "listed"):
            return False
        if firm["founder_agent_id"] == actor_id:
            return True
        if self.living_civ and self.e.business_control.controls(actor_id, int(firm["id"])):
            return True
        return False

    def command(self, tick, actor_id, kind, action):
        if not self.enabled:
            return {"ok": False, "reason": "construction is unavailable"}
        payload = canonical(
            {
                "type": kind,
                **{
                    k: v
                    for k, v in action.items()
                    if k in {"firm_id", "parcel_id", "template_key", "project_id", "request_key"}
                },
            }
        )
        receipt = self.store.query_one(
            "SELECT * FROM urban_construction_receipts WHERE actor_agent_id=? AND request_key=?",
            (actor_id, action["request_key"]),
        )
        if receipt:
            if receipt["payload_json"] != payload:
                return {"ok": False, "reason": "request key already used with different payload"}
            return {**json.loads(receipt["result_json"]), "idempotent_retry": True}
        actor = self.store.query_one("SELECT * FROM agents WHERE id=?", (actor_id,))
        if not actor or not actor["alive"]:
            return {"ok": False, "reason": "living founder required"}
        project = None
        if kind != "construct_building":
            project = self.store.query_one("SELECT * FROM urban_construction_projects WHERE id=?", (action["project_id"],))
            if not project:
                return {"ok": False, "reason": "project not found"}
        firm_id = action["firm_id"] if project is None else project["firm_id"]
        firm = self.store.query_one("SELECT * FROM firms WHERE id=?", (firm_id,))
        if not self._firm_authorized(actor_id, firm):
            return {"ok": False, "reason": "active firm's founder authority required"}
        if kind == "construct_building":
            parcel = self.store.query_one("SELECT * FROM urban_parcels WHERE id=?", (action["parcel_id"],))
            if not parcel or parcel["region_id"] != firm["region_id"]:
                return {"ok": False, "reason": "parcel must be in firm's region"}
            if self.living_civ:
                quote = _LIVING_CIV_BY_KEY.get(str(action.get("template_key", "")))
                if quote is None:
                    return {"ok": False, "reason": "unknown template"}
                allowed_zones = set(quote["allowed_zones"])
                if parcel["blocked"] or parcel["zone_key"] not in allowed_zones or parcel["owner_firm_id"] is not None:
                    return {"ok": False, "reason": "parcel blocked, occupied or wrong zone"}
            else:
                quote = CATALOG[0]
                if parcel["blocked"] or parcel["zone_key"] != "commercial" or parcel["owner_firm_id"] is not None:
                    return {"ok": False, "reason": "parcel blocked, occupied or wrong zone"}
                if action["template_key"] != quote["template_key"]:
                    return {"ok": False, "reason": "unknown template"}
            if self.store.scalar(
                "SELECT COUNT(*) FROM urban_construction_projects WHERE firm_id=? AND status IN ('building','completed')",
                (firm_id,),
            ):
                return {"ok": False, "reason": "firm already has an active construction claim"}
            requires_permit = True
            if self.living_civ:
                permits_cfg = (self.e.config.get("city") or {}).get("business_permits") or {}
                permits_required = bool(permits_cfg.get("required", True))
                founded_tick = int(firm["founded_tick"] or 0)
                requires_permit = permits_required and founded_tick > 0
            if requires_permit and not self.store.scalar(
                "SELECT COUNT(*) FROM civic_authorizations WHERE consumed_by_firm_id=? AND status='consumed'",
                (firm_id,),
            ):
                return {"ok": False, "reason": "consumed business permit required"}
            cost_cents = self.quote_cost_cents(quote["template_key"], str(parcel["parcel_key"]))
            if self.ledger.balance(firm["account_id"]) < cost_cents:
                return {"ok": False, "reason": "insufficient firm funds"}
            currency = self.store.scalar("SELECT currency_code FROM accounts WHERE id=?", (firm["account_id"],))
            pid = self.store.insert(
                "urban_construction_projects",
                actor_agent_id=actor_id,
                firm_id=firm_id,
                parcel_id=parcel["id"],
                template_key=quote["template_key"],
                status="building",
                requested_tick=tick,
                completion_tick=tick + int(quote["duration_ticks"]),
                cost_cents=cost_cents,
                currency_code=currency,
                capacity=int(quote["capacity"]),
            )
            escrow = self.ledger.create_account(
                "construction", pid, "escrow", label=f"construction:{pid}", currency_code=currency
            )
            txn = self.ledger.transfer(
                tick, firm["account_id"], escrow, cost_cents, kind="construction_escrow", memo=f"project {pid}"
            )
            started_payload: dict[str, Any] = {
                "project_id": pid,
                "firm_id": firm_id,
                "parcel_id": parcel["id"],
                "cost_cents": cost_cents,
                "completion_tick": tick + int(quote["duration_ticks"]),
            }
            if self.living_civ:
                started_payload["template_key"] = quote["template_key"]
            event = self.store.log_event(
                tick,
                "construction_started",
                started_payload,
                subject_type="firm",
                subject_id=firm_id,
            )
            self.store.update(
                "urban_construction_projects",
                pid,
                escrow_account_id=escrow,
                funding_transaction_id=txn,
                created_event_id=event,
            )
            self.store.update("urban_parcels", parcel["id"], owner_firm_id=firm_id)
            if self.living_civ:
                self.ensure_parcel_supply(int(parcel["region_id"]), tick, phase="EXECUTION")
            result = {
                "ok": True,
                "project_id": pid,
                "status": "building",
                "completion_tick": tick + int(quote["duration_ticks"]),
                "event_id": event,
            }
            if self.living_civ:
                result["template_key"] = quote["template_key"]
                result["cost_cents"] = cost_cents
        else:
            required = "building" if kind == "cancel_urban_construction" else "completed"
            if project["status"] != required:
                return {"ok": False, "reason": f"project must be {required}"}
            status = "cancelled" if required == "building" else "demolished"
            result = self.transition(tick, project, status)
        self.store.insert(
            "urban_construction_receipts",
            actor_agent_id=actor_id,
            request_key=action["request_key"],
            payload_json=payload,
            result_json=canonical(result),
        )
        self.snapshot(tick)
        return result

    def transition(self, tick, project, status):
        pid = int(project["id"])
        updates = {"status": status}
        if project["status"] == "building":
            account = self.store.scalar("SELECT account_id FROM firms WHERE id=?", (project["firm_id"],))
            updates["refund_transaction_id"] = self.ledger.transfer(
                tick, project["escrow_account_id"], account, project["cost_cents"], kind="construction_refund", memo=f"project {pid}"
            )
        if project["place_id"] is not None:
            self.store.update("places", project["place_id"], active=0, closed_tick=tick)
            self.store.execute(
                "UPDATE occupancy_leases SET status='cancelled',ended_tick=? WHERE place_id=? AND status='active'",
                (tick, project["place_id"]),
            )
        self.store.update("urban_parcels", project["parcel_id"], owner_firm_id=None)
        event_kind = "construction_cancelled" if status == "cancelled" else "construction_demolished"
        event = self.store.log_event(
            tick,
            event_kind,
            {"project_id": pid, "firm_id": project["firm_id"], "parcel_id": project["parcel_id"]},
            subject_type="firm",
            subject_id=project["firm_id"],
        )
        updates["outcome_event_id"] = event
        self.store.update("urban_construction_projects", pid, **updates)
        return {"ok": True, "project_id": pid, "status": status, "event_id": event}

    def close_firm(self, tick, firm_id):
        if not self.enabled:
            return
        for p in self.store.query(
            "SELECT * FROM urban_construction_projects WHERE firm_id=? AND status IN ('building','completed') ORDER BY id",
            (firm_id,),
        ):
            self.transition(tick, p, "cancelled" if p["status"] == "building" else "closed")
        self.snapshot(tick)

    def founder_death(self, tick, agent_id):
        if not self.enabled:
            return
        for p in self.store.query(
            "SELECT p.* FROM urban_construction_projects p JOIN firms f ON f.id=p.firm_id WHERE f.founder_agent_id=? AND p.status='building' ORDER BY p.id",
            (agent_id,),
        ):
            self.transition(tick, p, "cancelled")
        self.snapshot(tick)

    def finalize(self, tick):
        if not self.enabled:
            return
        for p in self.store.query(
            "SELECT * FROM urban_construction_projects WHERE status='building' ORDER BY completion_tick,id"
        ):
            firm = self.store.query_one("SELECT * FROM firms WHERE id=?", (p["firm_id"],))
            alive = self.store.scalar("SELECT alive FROM agents WHERE id=?", (firm["founder_agent_id"],))
            if firm["status"] not in ("private", "listed") or not alive:
                self.transition(tick, p, "cancelled")
                continue
            if p["completion_tick"] > tick:
                continue
            parcel = self.store.query_one("SELECT * FROM urban_parcels WHERE id=?", (p["parcel_id"],))
            if parcel["blocked"]:
                self.transition(tick, p, "cancelled")
                continue
            sink = self.ledger.ensure_system_account("sys:construction", currency_code=p["currency_code"])
            txn = self.ledger.transfer(
                tick, p["escrow_account_id"], sink, p["cost_cents"], kind="construction_settlement", memo=f"project {p['id']}"
            )
            template_key = str(p["template_key"])
            spec = _LIVING_CIV_BY_KEY.get(template_key) if self.living_civ else None
            building_type = spec["place_kind"] if spec else "firm_workplace"
            # Preserve v017 places.kind CHECK constraint while tagging rich building_type in metadata_json.
            if building_type == "residential_housing":
                place_kind = "residential_district"
            elif building_type in {"courthouse", "transit_hub"}:
                place_kind = "public_commons"
            else:
                place_kind = "firm_workplace"
            place_suffix = spec["name"] if spec and template_key != "workplace" else "Workplace"
            # Replace prior active place of the same kind for this firm (preserves history).
            if template_key == "workplace":
                old = self.store.query(
                    "SELECT id FROM places WHERE owner_type='firm' AND owner_id=? AND kind='firm_workplace' AND active=1",
                    (p["firm_id"],),
                )
                for place in old:
                    self.store.update("places", place["id"], active=0, closed_tick=tick)
                    self.store.execute(
                        "UPDATE occupancy_leases SET status='cancelled',ended_tick=? WHERE place_id=? AND status='active'",
                        (tick, place["id"]),
                    )
            place_meta: dict[str, Any] = {"construction_project_id": p["id"]}
            if self.living_civ:
                place_meta["template_key"] = template_key
                place_meta["building_type"] = building_type
            place_key = f"construction:{p['id']}:{template_key}" if self.living_civ else f"construction:{p['id']}"
            place_id = self.store.insert(
                "places",
                place_key=place_key,
                region_id=parcel["region_id"],
                name=f"{firm['name']} {place_suffix}",
                kind=place_kind,
                owner_type="firm",
                owner_id=p["firm_id"],
                x=parcel["x"],
                y=parcel["y"],
                capacity=p["capacity"],
                active=1,
                created_tick=tick,
                metadata_json=canonical(place_meta),
            )
            completed_payload: dict[str, Any] = {
                "project_id": p["id"],
                "place_id": place_id,
                "firm_id": p["firm_id"],
            }
            if self.living_civ:
                completed_payload["template_key"] = template_key
                completed_payload["place_kind"] = place_kind
                completed_payload["building_type"] = building_type
            event = self.store.log_event(
                tick,
                "construction_completed",
                completed_payload,
                subject_type="firm",
                subject_id=p["firm_id"],
            )
            self.store.update(
                "urban_construction_projects",
                p["id"],
                status="completed",
                place_id=place_id,
                settlement_transaction_id=txn,
                outcome_event_id=event,
            )
            if self.living_civ:
                self.ensure_parcel_supply(int(parcel["region_id"]), tick, phase="EXECUTION")
        self.snapshot(tick)

    def snapshot(self, tick):
        # Public geometry/lifecycle only: never balances, escrow accounts, actor or request identity.
        parcels = [dict(r) for r in self.store.query("SELECT * FROM urban_parcels ORDER BY id")]
        projects = [
            dict(r)
            for r in self.store.query(
                "SELECT id,firm_id,parcel_id,template_key,status,requested_tick,completion_tick,cost_cents,currency_code,capacity,place_id,created_event_id,outcome_event_id FROM urban_construction_projects ORDER BY id"
            )
        ]
        projects = [{k: v for k, v in p.items() if v is not None or not k.endswith("_event_id")} for p in projects]
        data = canonical({"enabled": True, "catalog": self.catalog(), "parcels": parcels, "projects": projects})
        prior = self.store.query_one("SELECT tick,data_json FROM urban_projection_history ORDER BY id DESC LIMIT 1")
        if prior and prior["tick"] == tick and prior["data_json"] == data:
            return
        self.store.insert("urban_projection_history", tick=tick, data_json=data)

    def projection(self, tick):
        if self.enabled:
            row = self.store.query_one(
                "SELECT data_json FROM urban_projection_history WHERE tick<=? ORDER BY tick DESC,id DESC LIMIT 1",
                (tick,),
            )
            if row:
                return json.loads(row["data_json"])
        return {"enabled": False, "catalog": [], "parcels": [], "projects": []}
