"""Shared M17 hybrid stop-loss calculation and validation helpers.

The live F19 preset enables the approved 2.5% actual-entry risk cap for Core
and Early; the uncapped F19 preset remains available for paired research. The
cap preserves a tighter structural stop and never relaxes signal qualification
or the existing structural-risk rejection rule.
"""
from __future__ import annotations

import math


def validate_hybrid_sl_risk_pct(value: float | None) -> float | None:
    """Return a validated fractional risk cap, or ``None`` when disabled."""

    if value is None:
        return None
    try:
        cap = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("hybrid_sl_risk_pct must be a finite fraction strictly between 0 and 1") from exc
    if not math.isfinite(cap) or not 0.0 < cap < 1.0:
        raise ValueError("hybrid_sl_risk_pct must be a finite fraction strictly between 0 and 1")
    return cap


def apply_hybrid_sl_cap(
    entry_price: float,
    structural_stop_price: float,
    risk_cap_pct: float | None,
) -> tuple[float, bool]:
    """Return ``(final_stop, cap_applied)`` for the approved hybrid rule.

    ``final_stop = max(structural_stop, entry * (1 - risk_cap_pct))``.
    Thus an already-tighter structural stop is never loosened.  ``cap_applied``
    is true only when the cap actually raises the structural stop.
    """

    cap = validate_hybrid_sl_risk_pct(risk_cap_pct)
    if cap is None:
        return structural_stop_price, False
    entry = float(entry_price)
    structural = float(structural_stop_price)
    if not math.isfinite(entry) or entry <= 0:
        raise ValueError("hybrid SL requires a finite positive entry price")
    if not math.isfinite(structural):
        raise ValueError("hybrid SL requires a finite structural stop price")
    final_stop = max(structural, entry * (1.0 - cap))
    return final_stop, bool(final_stop > structural)
