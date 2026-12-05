"""Range-plausibility validation for numeric capability values.

RANGE plausibility ONLY (reject negative/zero/non-numeric/absurd) -- NEVER
family plausibility ('bigger than any model I know'), which would silently
re-introduce the hardcoded ceiling Epic B kills (spec Sec 7 / Helper catch B).
"""
from __future__ import annotations

import math

# Absurdity bound: values at/above this are treated as data errors, not models.
# Deliberately ~3 orders of magnitude above today's largest real value so it
# never clips a plausible future model.
_ABSURD_AT: float = 1e12


def validate_numeric(axis: str, value) -> int | None:
    """Return the value as int if plausible, else None (reject-per-field)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if value <= 0 or value >= _ABSURD_AT:
        return None
    return int(value)
