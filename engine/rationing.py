# free signals: https://194-242-56-10.sslip.io/m/gh
"""Exact integer largest-remainder stockout rationing (Spec 05 / AI Economist adapted)."""
from __future__ import annotations

from typing import Any

from engine.semantics import UnsupportedEngineSemantics, is_external_research_semantics

SUPPORTED_SUPPLY_RATIONING_MODES = frozenset({"sequential", "proportional_largest_remainder"})


def validate_supply_rationing_config(
    raw: dict[str, Any] | None,
    *,
    engine_semantics_version: int = 30,
) -> dict[str, Any]:
    cfg = raw or {}
    if not isinstance(cfg, dict):
        raise ValueError("supply_rationing must be a mapping")
    mode = str(cfg.get("mode", "sequential") or "sequential").strip()
    if mode not in SUPPORTED_SUPPLY_RATIONING_MODES:
        raise ValueError(f"unsupported supply_rationing.mode: {mode!r}")
    if mode != "sequential" and not is_external_research_semantics(engine_semantics_version):
        raise UnsupportedEngineSemantics(
            f"supply_rationing.mode={mode!r} requires engine_semantics_version >= 30"
        )
    return {"mode": mode}


def allocate_largest_remainder(
    available_units: int,
    demands_by_id: dict[int, int],
) -> dict[int, int]:
    """Allocate integer units proportionally with exact conservation.

    Guarantees:
      - ``0 <= alloc[k] <= max(0, demands[k])``
      - ``sum(alloc.values()) == min(max(0, available_units), sum(pos_demands))``
      - Deterministic remainder tie-break: descending remainder numerator, then ascending id.
    """
    stock = max(0, int(available_units))
    clean = {int(k): int(v) for k, v in demands_by_id.items() if int(v) > 0}
    total_demand = sum(clean.values())
    if stock == 0 or total_demand == 0:
        return {int(k): 0 for k in demands_by_id}
    if stock >= total_demand:
        return {int(k): max(0, int(v)) for k, v in demands_by_id.items()}

    quotients: dict[int, int] = {}
    remainders: list[tuple[int, int]] = []
    for k, d in sorted(clean.items()):
        num = d * stock
        q, rem = divmod(num, total_demand)
        quotients[k] = q
        remainders.append((rem, k))

    leftover = stock - sum(quotients.values())
    remainders.sort(key=lambda item: (-item[0], item[1]))
    for _, k in remainders[:leftover]:
        quotients[k] += 1
    return {int(k): quotients.get(int(k), 0) for k in demands_by_id}
