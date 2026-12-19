# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Shared Commons error contract consumed by ``agents`` and ``world``."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CommonsError(RuntimeError):
    status_code: int
    message: str

    def __str__(self) -> str:
        return self.message
