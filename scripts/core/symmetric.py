"""Shared covariance checks for the isolated, standard-library-only runtime."""

from __future__ import annotations

import math
from decimal import Context, Decimal, localcontext

from scripts.core.contracts import ContractError


_MAX_SWEEPS = 50
_PSD_TOLERANCE = 1e-9
_RESIDUAL = 1e-14


def checked_covariance(matrix: list[list[float]]) -> tuple[list[list[float]], float]:
    """Return a symmetric copy and its smallest eigenvalue, or block the calculation."""
    n = len(matrix)
    if not n or any(len(row) != n for row in matrix):
        raise ContractError("INVALID_COVARIANCE", "Covariance must be non-empty and square")
    cov = [row[:] for row in matrix]
    for i, row in enumerate(cov):
        if not all(map(math.isfinite, row)):
            raise ContractError("NON_FINITE_NUMBER", "Covariance entries must be finite floats")
        for j in range(i + 1, n):
            if abs(row[j] - cov[j][i]) > 1e-10:
                raise ContractError("ASYMMETRIC_COVARIANCE", f"Covariance asymmetric at ({i}, {j})")
            # Averaging equal values can overflow near the largest finite float.
            if row[j] != cov[j][i]:
                row[j] = cov[j][i] = 0.5 * (row[j] + cov[j][i])
    minimum = _jacobi_minimum(cov)
    if minimum < -_PSD_TOLERANCE:
        raise ContractError("NON_PSD_COVARIANCE", f"Materially negative eigenvalue {minimum:.6g}")
    return cov, minimum


def _jacobi_minimum(matrix: list[list[float]]) -> float:
    """Cyclic Jacobi on a finite symmetric matrix. Each sweep costs O(n³)."""
    n = len(matrix)
    if n == 1:
        return matrix[0][0]
    a = [row[:] for row in matrix]
    sweeps = _diagonalize(a)
    minimum = min(row[i] for i, row in enumerate(a))
    scale = max(abs(row[i]) for i, row in enumerate(a))
    # A diagonal can lose significant digits when two large terms cancel.
    # Allow several ulps per rotation affecting each row, plus the residual.
    # This estimates when to recompute, never when to relax the PSD cutoff.
    uncertainty = _RESIDUAL + 8 * n * sweeps * math.ulp(scale)
    if abs(minimum + _PSD_TOLERANCE) > uncertainty:
        return minimum

    # Start from the original binary values, preserving guard digits even
    # when the leading terms are near the largest finite float.
    precision = max(64, Decimal.from_float(scale).adjusted() + 48)
    with localcontext(Context(prec=precision)):
        exact = [[Decimal.from_float(x) for x in row] for row in matrix]
        _diagonalize(exact, precise=True)
        return float(min(row[i] for i, row in enumerate(exact)))


def _diagonalize(a: list[list[float]] | list[list[Decimal]], *, precise: bool = False) -> int:
    """Rotate the upper triangle in place and return the number of active sweeps."""
    n = len(a)
    zero = Decimal(0) if precise else 0.0
    # Bound the residual off-diagonal row sum well below the PSD cutoff.
    # Also require local convergence so a large unrelated diagonal cannot
    # mask a small block close to the cutoff.
    tolerance = (Decimal("1e-35") if precise else _RESIDUAL) / n
    relative = Decimal("1e-18") if precise else 1e-15
    for sweep in range(_MAX_SWEEPS):
        rotated = False
        for p, left in enumerate(a):
            for q in range(p + 1, n):
                pivot = left[q]
                if pivot == zero:
                    continue
                right = a[q]
                if abs(pivot) <= tolerance and abs(pivot) <= relative * min(abs(left[p]), abs(right[q])):
                    continue
                rotated = True
                # Stable tangent of the smaller rotation. The ratios avoid
                # squaring an unbounded diagonal gap divided by a tiny pivot.
                if precise:
                    gap = (right[q] - left[p]) / 2
                    radius = (gap * gap + pivot * pivot).sqrt()
                    t = pivot / (gap + radius.copy_sign(gap))
                    c = 1 / (1 + t * t).sqrt()
                else:
                    gap = 0.5 * right[q] - 0.5 * left[p]
                    radius = math.hypot(gap, pivot)
                    if not math.isfinite(radius):
                        raise ContractError("NON_FINITE_NUMBER", "Covariance rotation overflowed")
                    t = math.copysign(1.0, gap) * (pivot / radius) / (1.0 + abs(gap) / radius)
                    c = 1.0 / math.sqrt(1.0 + t * t)
                s = t * c
                left[p] -= t * pivot
                right[q] += t * pivot
                if not (math.isfinite(left[p]) and math.isfinite(right[q])):
                    raise ContractError("NON_FINITE_NUMBER", "Covariance eigenvalue overflowed")
                # Store only the upper triangle of the rotated matrix. The
                # locations of (k,p) and (k,q) change as k crosses p and q.
                left[q] = zero
                for k in range(p):
                    row = a[k]
                    x, y = row[p], row[q]
                    row[p], row[q] = c * x - s * y, s * x + c * y
                for k in range(p + 1, q):
                    row = a[k]
                    x, y = left[k], row[q]
                    left[k], row[q] = c * x - s * y, s * x + c * y
                for k in range(q + 1, n):
                    x, y = left[k], right[k]
                    left[k], right[k] = c * x - s * y, s * x + c * y
        if not rotated:
            return sweep
    raise ContractError("EIGENVALUE_NOT_CONVERGED", "Covariance Jacobi sweep limit reached")
