"""Shared contract helpers: Decimal parsing, timezone validation, registry loading, and response envelopes."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import importlib
from io import BytesIO
from pathlib import Path
import tomllib
from typing import Any

VALID_STATUSES = frozenset({"ok", "invalid", "insufficient", "undefined", "not_applicable"})
VALID_ROLES = frozenset({"RD", "RA", "DE", "QR", "QD", "MV", "PM", "RM", "PRA", "shared"})
_BUNDLED_REGISTRY = Path(__file__).resolve().parent.parent / "registry.toml"
DEFAULT_REGISTRY_PATH = _BUNDLED_REGISTRY


class ContractError(ValueError):
    """Raised when input data fails structural or type validation."""

    def __init__(self, code: str, message: str, *, next_owner: str | None = None, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_owner = next_owner
        self.details = details or {}


def to_decimal(value: Any, field: str = "value") -> Decimal:
    """Convert numeric or string input to Decimal, rejecting booleans and non-finite values."""
    if isinstance(value, bool) or value is None:
        raise ContractError("INVALID_DECIMAL", f"Field '{field}' must be a finite number, got {value!r}")
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ContractError("INVALID_DECIMAL", f"Field '{field}' is not a valid decimal: {value!r}") from exc
    if not dec.is_finite():
        raise ContractError("NON_FINITE_NUMBER", f"Field '{field}' must be finite, got {value!r}")
    return dec


def ledger_policy(payload: dict[str, Any], cash: Decimal, holdings: Decimal) -> tuple[bool, bool]:
    """Restrictions for standalone one-equity arithmetic, including the opening state."""
    allow_short = payload.get("allow_short", False)
    allow_negative_cash = payload.get("allow_negative_cash", False)
    for key, flag in (("allow_short", allow_short), ("allow_negative_cash", allow_negative_cash)):
        if type(flag) is not bool:
            raise ContractError("INVALID_LEDGER_POLICY", f"{key} must be a boolean")
    if not allow_short and holdings < 0:
        raise ContractError("SHORT_NOT_PERMITTED", "Negative opening_holdings require allow_short=true")
    if not allow_negative_cash and cash < 0:
        raise ContractError("NEGATIVE_OPENING_CASH", "Negative opening_cash requires allow_negative_cash=true")
    return allow_short, allow_negative_cash


def decimal_to_json(value: Decimal) -> int | float:
    """Encode numeric results at the JSON boundary."""
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def sanitize_for_json(obj: Any) -> Any:
    """Recursively convert Decimal and datetime objects to JSON-safe primitives."""
    if isinstance(obj, Decimal):
        return decimal_to_json(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_for_json(v) for v in obj]
    return obj


def parse_aware_datetime(value: Any, field: str = "timestamp") -> datetime:
    """Parse an ISO-8601 timestamp and require explicit timezone offset."""
    if not isinstance(value, str) or not value.strip():
        raise ContractError("MISSING_TIMESTAMP", f"Field '{field}' must be a non-empty ISO-8601 timestamp")
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ContractError("INVALID_TIMESTAMP", f"Field '{field}' is not valid ISO-8601: {value!r}") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ContractError("NAIVE_TIMESTAMP", f"Field '{field}' must include a timezone offset: {value!r}")
    return dt


def to_utc_micros(dt: datetime) -> int:
    """Convert timezone-aware datetime to integer UTC microseconds for exact SQLite comparisons."""
    utc_dt = dt.astimezone(timezone.utc)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = utc_dt - epoch
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def make_response(
    *,
    status: str,
    operation: str,
    units: dict[str, Any] | None = None,
    counts: dict[str, int] | None = None,
    first_exception: dict[str, Any] | None = None,
    next_owner: str | None = None,
    artifact_locator: str | None = None,
    reason: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Construct a standard contract-compliant JSON response envelope."""
    if status not in VALID_STATUSES:
        raise ValueError(f"Unsupported status {status!r}")
    payload: dict[str, Any] = {
        "status": status,
        "operation": operation,
        "units": units or {},
        "counts": counts or {},
        "first_exception": first_exception,
        "next_owner": next_owner,
        "artifact_locator": artifact_locator,
    }
    if reason is not None:
        payload["reason"] = reason
    payload.update(extra)
    return sanitize_for_json(payload)


def make_exception(code: str, message: str, **details: Any) -> dict[str, Any]:
    """Construct a structured exception entry."""
    exc: dict[str, Any] = {"code": code, "message": message}
    for key, val in details.items():
        if val is not None:
            exc[key] = val
    return exc


@lru_cache(maxsize=8)
def _validated_registry(path: Path, revision: tuple[int, ...] | bytes) -> dict[str, dict[str, Any]]:
    """Keep successful parses private. Never expose cached containers to callers."""
    from .scope import HORIZONS
    from scripts.markets.schema import MARKETS

    def distinct(values, allowed):
        return (isinstance(values, list) and bool(values)
                and all(isinstance(v, str) and v in allowed for v in values)
                and len(values) == len(set(values)))

    with (BytesIO(revision) if isinstance(revision, bytes) else path.open("rb")) as handle:
        data = tomllib.load(handle)
    tools = data.get("tools")
    if not isinstance(tools, dict):
        raise ContractError("INVALID_REGISTRY", "registry.toml must contain a [tools] table")
    for name, spec in tools.items():
        if (not isinstance(spec, dict) or name != spec.get("name") or spec.get("role") not in VALID_ROLES
                or not distinct(spec.get("markets"), MARKETS)
                or not distinct(spec.get("horizons"), HORIZONS)
                or not distinct(spec.get("relevant_roles"), VALID_ROLES)
                or any(type(spec.get(k)) is not int or spec[k] != 1 for k in ("input_version","output_version"))
                or spec.get("required_permissions") != ["compute:" + name]):
            raise ContractError("INVALID_REGISTRY", f"Missing or inconsistent contract for {name}")
    return tools


def _registry(registry_path: Path | None = None) -> dict[str, dict[str, Any]]:
    path = DEFAULT_REGISTRY_PATH if registry_path is None else Path(registry_path).resolve()
    if registry_path is not None or path != _BUNDLED_REGISTRY:
        # Custom registries may be rewritten in place with identical length and timestamps.
        return _validated_registry(path, path.read_bytes())
    stat = path.stat()
    return _validated_registry(path, (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size))


def load_registry(registry_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Return an independent copy of the current validated tool specifications."""
    return deepcopy(_registry(registry_path))


def tool_spec(name: str) -> dict[str, Any] | None:
    """Copy just the selected contract for dispatch."""
    return deepcopy(_registry().get(name))


def normalize_role(role: str) -> str:
    """Normalize a role identifier and validate it against supported roles."""
    cleaned = role.strip()
    upper = cleaned.upper()
    if upper in VALID_ROLES:
        return upper
    if cleaned.lower() == "shared":
        return "shared"
    raise ContractError("UNKNOWN_ROLE", f"Unknown role: {role!r}")


def list_tools_for_role(role: str | None = None, registry_path: Path | None = None) -> list[dict[str, Any]]:
    """Return tool entries filtered by role (owner and registered consumers)."""
    tools = _registry(registry_path)
    if role is None:
        return deepcopy(list(tools.values()))
    norm_role = normalize_role(role)
    matched: list[dict[str, Any]] = []
    for entry in tools.values():
        tool_role = entry.get("role")
        relevant = entry.get("relevant_roles", [])
        if norm_role == "shared":
            if tool_role == "shared":
                matched.append(entry)
        elif tool_role == norm_role or norm_role in relevant:
            matched.append(entry)
    return deepcopy(matched)


def resolve_tool_callable(function_spec: str) -> Any:
    """Safely resolve a registered 'module:callable' specification without eval/exec."""
    if not isinstance(function_spec, str) or ":" not in function_spec:
        raise ContractError("INVALID_FUNCTION_SPEC", f"Invalid function specification: {function_spec!r}")
    module_name, attr_name = function_spec.split(":", 1)
    if not module_name.startswith("scripts.") or not attr_name.isidentifier():
        raise ContractError("INVALID_FUNCTION_SPEC", f"Disallowed function specification: {function_spec!r}")
    module = importlib.import_module(module_name)
    fn = getattr(module, attr_name, None)
    if fn is None or not callable(fn):
        raise ContractError("MISSING_CALLABLE", f"Callable not found: {function_spec!r}")
    return fn
