"""Versioned study scope and receipt matching shared by the CLI and custodian."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .contracts import ContractError, VALID_ROLES, parse_aware_datetime
from scripts.markets.schema import MARKETS

HORIZONS = (
    "tick",
    "subsecond",
    "minute",
    "intraday",
    "daily",
    "weekly",
    "monthly",
    "quarterly",
    "half_yearly",
    "yearly",
    "multi_year",
    "event",
)
LAYERS = {
    "brief": ("study", "hypothesis"),
    "data": ("release", "terms", "calendar"),
    "experiment": ("plan", "build"),
    "portfolio": ("proposal", "book"),
}
PURPOSES = tuple(LAYERS)


def canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 200 or value != value.strip():
        raise ContractError("INVALID_ID", f"Require a nonempty {field} ID of at most 200 characters")
    return value


def check_scope(scope: dict, purpose: str = "portfolio") -> str:
    """Return a fingerprint only after validating every required binding."""
    if not isinstance(scope, dict) or type(scope.get("version")) is not int or scope["version"] != 1:
        raise ContractError("SCOPE_VERSION", "Expected study scope version 1")
    if purpose not in LAYERS:
        raise ContractError("INVALID_PURPOSE", "Use brief, data, experiment or portfolio")
    for level, fields in LAYERS.items():
        for key in fields:
            identifier(scope.get(key), key)
        if level == purpose:
            break
    if purpose == "brief":
        for key in ("signal", "tradable_instrument"):
            identifier(scope.get(key), key)
    markets = scope.get("markets")
    if (
        not isinstance(markets, list)
        or not markets
        or any(not isinstance(m, str) or m not in MARKETS for m in markets)
        or len(markets) != len(set(markets))
    ):
        raise ContractError("INVALID_MARKETS", "Supply distinct supported market codes")
    if scope.get("horizon") not in HORIZONS:
        raise ContractError("INVALID_HORIZON", "Select a supported study horizon")
    parse_aware_datetime(scope.get("as_of"), "scope.as_of")
    return digest(scope)


def check_binding(receipt: dict, expected: dict) -> None:
    """Structural receipt checks, independent of actor authentication."""
    if "scope_record" not in receipt and "scope_record" not in expected:
        return
    purpose = expected.get("purpose")
    if purpose not in PURPOSES or receipt.get("purpose") != purpose:
        raise ContractError(
            "SCOPE_USE", "A versioned handoff needs the same permitted purpose at both ends"
        )
    current = check_scope(expected.get("scope_record"), purpose)
    if check_scope(receipt.get("scope_record"), purpose) != current:
        raise ContractError("STALE_SCOPE", "Study scope changed. Reopen downstream decisions")
    for k in ("owner", "recipient"):
        if receipt.get(k) not in VALID_ROLES - {"shared"}:
            raise ContractError("INVALID_OWNER", f"Unknown handoff {k}")
        if expected.get(k) and receipt[k] != expected[k]:
            raise ContractError("ROUTE_MISMATCH", f"Unexpected handoff {k}")
    if not isinstance(receipt.get("holds"), list):
        raise ContractError("HOLDS_REQUIRED", "List every outstanding hold, including an empty list")
    if any(not isinstance(h, (dict, str)) or not h for h in receipt["holds"]):
        raise ContractError("INVALID_HOLD", "Malformed hold record")
    if purpose != "brief" and (
        not isinstance(expected.get("current_versions"), dict) or not expected.get("current_versions")
    ):
        raise ContractError("PARENTS_REQUIRED", "A downstream handoff needs current parent versions")
    if expected.get("question_id") and receipt.get("question_id") != expected["question_id"]:
        raise ContractError("QUESTION_MISMATCH", "The question changed")
    if receipt.get("owner") == receipt.get("recipient"):
        raise ContractError("SELF_REVIEW", "Require an independent recipient")
    if any(isinstance(h, dict) and h.get("status", "open") != "open" for h in receipt["holds"]):
        raise ContractError(
            "UNVERIFIED_RESOLUTION", "Keep only outstanding holds. Resolutions require custody"
        )
    if purpose != "brief":
        if not isinstance(receipt.get("parents"), dict) or set(receipt["parents"]) - set(
            expected["current_versions"]
        ):
            raise ContractError(
                "UNVERIFIED_PARENT", "Require an independently pinned version for each parent"
            )
        for key, version in expected["current_versions"].items():
            identifier(key, "parent")
            identifier(version, "parent version")
    if receipt.get("intended_use") != expected.get("intended_use") or receipt.get("intended_use") not in (
        "research",
        "replay",
        "paper",
    ):
        raise ContractError("USE_MISMATCH", "Use must be explicitly authorised by the recipient")


def compatible(entry: dict, *, markets=(), horizon=None, version=None) -> bool:
    return (
        all(m in entry["markets"] for m in markets)
        and (horizon is None or horizon in entry["horizons"])
        and (version is None or (type(version) is int and version == entry["input_version"]))
    )


def require_compatible(entry: dict, *, markets=(), horizon=None, version=None) -> None:
    if not compatible(entry, markets=markets, horizon=horizon, version=version):
        raise ContractError(
            "INCOMPATIBLE_SCOPE", f"{entry['name']} does not support that market, clock or input version"
        )
