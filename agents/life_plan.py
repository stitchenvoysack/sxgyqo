# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Backward-compatible re-export of `engine.life_plan` (keeps engine -> agents strictly acyclic)."""
from __future__ import annotations

from engine.life_plan import (
    LifePlanService,
    VALID_CAREER_GOALS,
    VALID_CIVIC_PRIORITIES,
    VALID_MAJORS,
)

__all__ = [
    "LifePlanService",
    "VALID_CAREER_GOALS",
    "VALID_CIVIC_PRIORITIES",
    "VALID_MAJORS",
]
