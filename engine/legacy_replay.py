# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Explicit legacy compatibility boundary for frozen Semantics 1-20 runs.

Kernel v2 runs declare ``kernel_version: 2`` and fail closed on missing
semantics versions, enforce hard non-negative balances, and default to opt-in
Domain Packs. Historical Semantics 1-20 databases (anchored to the
``legacy/semantics-1-20`` contract) remain deterministically replayable through
the helpers isolated in this module without leaking silent fallbacks into
Kernel v2 entrypoints.
"""
from __future__ import annotations

from typing import Any, Mapping

from .semantics import (
    EDUCATION_SEMANTICS_VERSION,
    FROZEN_LEGACY_MAX_SEMANTICS_VERSION,
    LEGACY_ENGINE_SEMANTICS_VERSION,
    LIVING_CIVILIZATION_SEMANTICS_VERSION,
    MIN_ENGINE_SEMANTICS_VERSION,
    UnsupportedEngineSemantics,
    is_kernel_v2,
    validate_engine_semantics_version,
)

LEGACY_SEMANTICS_BOUNDARY = "legacy/semantics-1-20"
FROZEN_PRE_CIV_BOUNDARY = "legacy/semantics-1-28"
LEGACY_MIN_SEMANTICS_VERSION = MIN_ENGINE_SEMANTICS_VERSION
LEGACY_MAX_SEMANTICS_VERSION = LEGACY_ENGINE_SEMANTICS_VERSION
FROZEN_MAX_SEMANTICS_VERSION = FROZEN_LEGACY_MAX_SEMANTICS_VERSION


def is_legacy_semantics_config(config: Mapping[str, Any] | None) -> bool:
    """Return True when ``config`` runs under the legacy Semantics 1-20 boundary."""
    if is_kernel_v2(config):
        return False
    raw = (config or {}).get("engine_semantics_version")
    return raw is None or validate_engine_semantics_version(raw) <= LEGACY_MAX_SEMANTICS_VERSION


def is_frozen_pre_civilization_semantics(config: Mapping[str, Any] | None) -> bool:
    """Return True when ``config`` targets frozen Semantics 1-28 replay contracts."""
    if not isinstance(config, Mapping):
        return True
    raw = config.get("engine_semantics_version")
    if raw is None:
        return True
    return validate_engine_semantics_version(raw) <= FROZEN_MAX_SEMANTICS_VERSION


def resolve_legacy_semantics_version(
    config: Mapping[str, Any],
    *,
    default: int = 1,
) -> int:
    """Resolve a historical Semantics 1-20 version with explicit legacy boundary.

    Rejects Kernel v2 configs that lack an explicit version so callers cannot
    accidentally downgrade a Kernel v2 run into a legacy default.
    """
    if is_kernel_v2(config):
        if "engine_semantics_version" not in config or config["engine_semantics_version"] is None:
            raise UnsupportedEngineSemantics(
                "Kernel v2 configuration cannot use legacy default semantics fallback"
            )
    raw = config.get("engine_semantics_version", default)
    if raw is None:
        raw = default
    version = validate_engine_semantics_version(raw)
    if not LEGACY_MIN_SEMANTICS_VERSION <= version <= LEGACY_MAX_SEMANTICS_VERSION:
        raise UnsupportedEngineSemantics(
            f"version {version} is outside {LEGACY_SEMANTICS_BOUNDARY}"
        )
    return version


def legacy_replay_metadata(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return diagnostic metadata identifying the replay compatibility boundary."""
    v2 = is_kernel_v2(config)
    raw = config.get("engine_semantics_version")
    parsed = validate_engine_semantics_version(raw) if raw is not None else None
    living_civ = parsed is not None and parsed >= LIVING_CIVILIZATION_SEMANTICS_VERSION
    prospective = parsed is not None and parsed >= EDUCATION_SEMANTICS_VERSION
    if living_civ and v2:
        boundary = "living-civilization-v1"
    elif v2:
        boundary = "kernel-v2"
    elif prospective:
        boundary = f"prospective/semantics-{parsed}"
    else:
        boundary = LEGACY_SEMANTICS_BOUNDARY
    return {
        "boundary": boundary,
        "frozen_replay_only": bool(parsed is None or parsed <= FROZEN_MAX_SEMANTICS_VERSION),
        "kernel_version": 2 if v2 else 1,
        "engine_semantics_version": parsed,
    }


def resolve_persisted_semantics_version(config: Mapping[str, Any], *, default: int = 1) -> int:
    """Resolve explicit prospective versions or the markerless legacy default."""
    raw = config.get("engine_semantics_version")
    if raw is not None:
        return validate_engine_semantics_version(raw)
    return resolve_legacy_semantics_version(config, default=default)
