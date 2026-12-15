"""Shared validation, interval, and statistical helpers for research operations."""

from __future__ import annotations

import math
from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_decimal,
    to_utc_micros,
)


def fail_response(
    operation: str,
    status: str,
    code: str,
    message: str,
    *,
    next_owner: str | None = None,
    artifact_locator: str | None = None,
    units: dict[str, Any] | None = None,
    counts: dict[str, int] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Build a fail-closed contract response."""
    return make_response(
        status=status,
        operation=operation,
        units=units,
        counts=counts,
        first_exception=make_exception(code, message),
        next_owner=next_owner,
        artifact_locator=artifact_locator,
        reason=message,
        **extra,
    )


def check_payload(payload: Any, required: tuple[str, ...]) -> dict[str, Any]:
    """Validate top-level payload dict and required keys."""
    if not isinstance(payload, dict):
        raise ContractError("INVALID_PAYLOAD", "Payload must be a JSON object")
    for key in required:
        if key not in payload or payload[key] is None:
            raise ContractError("MISSING_FIELD", f"Missing required field '{key}'")
    return payload


def require_list(obj: dict[str, Any], key: str, *, allow_empty: bool = False) -> list[Any]:
    """Extract a list field and enforce non-empty when required."""
    val = obj.get(key)
    if not isinstance(val, list) or (not allow_empty and not val):
        raise ContractError("INVALID_LIST", f"Field '{key}' must be a {'non-empty ' if not allow_empty else ''}list")
    return val


def require_str(obj: dict[str, Any], key: str) -> str:
    """Extract a non-empty string field."""
    val = obj.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ContractError("MISSING_STRING", f"Field '{key}' must be a non-empty string")
    return val.strip()


def require_int(val: Any, field: str, *, min_val: int | None = None) -> int:
    """Validate an integer (excluding booleans) with optional lower bound."""
    if isinstance(val, bool) or not isinstance(val, int):
        raise ContractError("INVALID_INT", f"Field '{field}' must be an integer, got {val!r}")
    if min_val is not None and val < min_val:
        raise ContractError("OUT_OF_RANGE", f"Field '{field}' must be >= {min_val}, got {val}")
    return val


def parse_half_open(start_raw: Any, end_raw: Any, prefix: str) -> tuple[int, int]:
    """Parse aware start/end timestamps into UTC microsecond half-open interval [start, end)."""
    start_dt = parse_aware_datetime(start_raw, f"{prefix}_start")
    end_dt = parse_aware_datetime(end_raw, f"{prefix}_end")
    start_us = to_utc_micros(start_dt)
    end_us = to_utc_micros(end_dt)
    if start_us >= end_us:
        raise ContractError("INVALID_INTERVAL", f"{prefix} start must precede end")
    return start_us, end_us


def intervals_overlap(a: tuple[int, int], b: tuple[int, int]) -> tuple[int, int] | None:
    """Return overlapping half-open interval [max_start, min_end) or None."""
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    return (lo, hi) if lo < hi else None


def to_float_list(values: Any, field: str) -> list[float]:
    """Validate a non-empty sequence of finite real numbers."""
    if not isinstance(values, list) or not values:
        raise ContractError("INVALID_SERIES", f"Field '{field}' must be a non-empty list of numbers")
    out: list[float] = []
    for i, v in enumerate(values):
        out.append(float(to_decimal(v, f"{field}[{i}]")))
    return out


def norm_cdf(z: float) -> float:
    """Standard normal cumulative distribution function."""
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """Acklam's rational approximation for standard normal inverse CDF (0 < p < 1)."""
    if not (0.0 < p < 1.0):
        raise ContractError("INVALID_PROBABILITY", f"Probability must be in (0, 1), got {p}")
    a = (-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00)
    b = (-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01, -1.328068155288572e01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00)
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)


def average_ranks(values: list[float]) -> list[float]:
    """Compute 1-based average ranks (matching scipy.stats.rankdata(method='average'))."""
    n = len(values)
    indexed = sorted(enumerate(values), key=lambda item: item[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def linear_quantile(sorted_vals: list[float], q: float) -> float:
    """NumPy-compatible linear interpolation quantile on pre-sorted values."""
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    pos = q * (n - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (pos - lo) * (sorted_vals[hi] - sorted_vals[lo])


def solve_linear_system(matrix: list[list[float]], rhs: list[float]) -> list[float] | None:
    """Solve Ax = b via Gaussian elimination with partial pivoting; return None if singular."""
    n = len(rhs)
    aug = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            return None
        aug[col], aug[pivot] = aug[pivot], aug[col]
        div = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= div
        for r in range(n):
            if r != col and aug[r][col] != 0.0:
                factor = aug[r][col]
                for j in range(col, n + 1):
                    aug[r][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]
