"""Uniform compatibility checks and compact decision receipts for public calculators."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .contracts import ContractError, normalize_role, resolve_tool_callable, to_decimal, tool_spec
from .scope import digest, require_compatible


def lookup(name: str, *, role=None, markets=(), horizon=None, version=None) -> dict:
    operation = name.removesuffix(".py").removesuffix(".sql")
    entry = tool_spec(operation)
    if entry is None:
        raise ContractError("UNKNOWN_OPERATION", f"Unknown operation {name!r}")
    if role is not None:
        owner = normalize_role(role)
        if not (owner == entry["role"] or (owner != "shared" and owner in entry["relevant_roles"])):
            raise ContractError("ROLE_MISMATCH", "This operation is outside the selected role")
    require_compatible(entry, markets=markets, horizon=horizon, version=version)
    return entry


def check_payload(entry: dict, data: dict, markets=(), horizon=None, version=None):
    """Perform the same checks before public execution and before a custodian freezes a job."""
    try:
        return _check_payload(entry, data, markets, horizon, version)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ContractError("INVALID_SCOPE", "Invalid instrument, clock or nested scope") from exc


def _check_payload(entry, data, markets, horizon, version):
    if not isinstance(data, dict):
        raise ContractError("INVALID_INPUT", "Expected an input object")
    missing = [k for k in entry["required_fields"] if data.get(k) is None]
    if missing:
        raise ContractError("MISSING_FIELD", "Missing input fields " + ", ".join(missing))
    if "injected_executions" in data:
        raise ContractError(
            "FORBIDDEN_INJECTION", "Only executions produced by a fill model can enter replay"
        )
    op = entry["name"]
    declared = set(markets)
    embedded = set()
    if "market" in data:
        embedded.add(data["market"].upper())
    if op == "final_report" and set(data) - set(entry["input_fields"]) - {"input_version"}:
        raise ContractError("INVALID_REPORT", "Unknown report field. See describe final_report")
    if op == "final_report" and "source" in data:
        source_scope = data["source"].get("scope", {})
        embedded.update(source_scope.get("markets", []))
        clock = source_scope.get("horizon") or data.get("schedule")
        if clock and horizon and clock != horizon:
            raise ContractError("HORIZON_MISMATCH", "Report source differs from requested horizon")
        horizon = horizon or clock
    if op in {"ra_scope_diff", "rd_scope_diff"}:
        target = data["brief"] if op == "ra_scope_diff" else data["current"]
        if target.get("market"):
            embedded.add(target["market"].upper())
        if target.get("horizon"):
            clock = target["horizon"].lower()
            if horizon and clock != horizon:
                raise ContractError("HORIZON_MISMATCH", "Target and requested horizon disagree")
            horizon = clock
    if op in {"replay", "qr_rule_cases"}:
        if op == "replay":
            schedules = data.get("schedules", ["daily", "weekly"])
        else:
            schedules = [data["rule"].get("schedule", data.get("schedule", "daily"))]
        if not isinstance(schedules, list) or not schedules:
            raise ContractError("INVALID_SCHEDULE", "The calculation requires at least one schedule")
        clocks = {
            "weekly" if s == "weekly_last_scheduled" and op == "qr_rule_cases" else s.lower()
            for s in schedules
        }
        if not clocks <= set(entry["horizons"]) or len(clocks) != len(schedules):
            raise ContractError("INVALID_SCHEDULE", "Use distinct supported schedules")
        if (horizon and clocks != {horizon}) or ("horizon" in data and clocks != {data["horizon"]}):
            raise ContractError("HORIZON_MISMATCH", "Execution schedules exceed the selected horizon")
        if len(clocks) == 1:
            horizon = next(iter(clocks))
    if op in {"market_replay", "mv_market_check"}:
        request = data if op == "market_replay" else data["request"]
        embedded.update(row["market"] for row in request["instruments"])
    if op == "handoff_check":
        bound = data["receipt"].get("scope_record") if isinstance(data["receipt"], dict) else None
        if isinstance(bound, dict) and "markets" in bound:
            embedded.update(bound["markets"])
            if horizon and horizon != bound.get("horizon"):
                raise ContractError("HORIZON_MISMATCH", "Handoff and requested horizon disagree")
            horizon = bound.get("horizon")
    if op == "qd_reconcile_book":
        for source in ("local", "simulator"):
            for table in ("orders", "positions", "fills", "dispositions"):
                embedded.update(row["market"] for row in data[source][table])
        for table in ("orders", "positions", "fills", "dispositions"):
            embedded.update(row["market"] for row in data.get("opening", {}).get(table, []))
        embedded.update(row["market"] for row in data.get("instruments", []))
    if op == "de_instrument_release":
        embedded.update(data["scope_record"]["markets"])
        embedded.update(row["market"] for row in data["instruments"])
        if horizon and data["scope_record"]["horizon"] != horizon:
            raise ContractError("HORIZON_MISMATCH", "Release and requested horizon disagree")
        horizon = data["scope_record"]["horizon"]
    if op in {"pm_capacity", "pm_funding", "rm_paths"}:
        for key in ("positions", "orders", "fills", "settlement_events"):
            for item in data.get(key, []):
                values = {item[k].upper() for k in ("asset_class", "market") if k in item}
                if len(values) > 1:
                    raise ContractError("MARKET_MISMATCH", "Conflicting instrument market labels")
                if values or item.get("instrument"):
                    embedded.update(values or {"EQUITIES"})
    if declared and not embedded <= declared:
        raise ContractError("MARKET_MISMATCH", "Inputs include a market outside the request")
    clock = data.get("horizon") if isinstance(data.get("horizon"), str) else None
    if "horizon" in data and clock is None and "horizon" not in entry["input_fields"]:
        raise ContractError("INVALID_HORIZON", "Declare a supported clock")
    if horizon and clock and clock != horizon:
        raise ContractError("HORIZON_MISMATCH", "Input and requested horizon disagree")
    require_compatible(entry, markets=declared | embedded, horizon=horizon or clock, version=version)
    if "input_version" in data:
        if type(data["input_version"]) is not int or data["input_version"] != entry["input_version"]:
            raise ContractError("INCOMPATIBLE_SCHEMA", "Input schema version mismatch")
    active_markets = declared or embedded or (entry["markets"] if len(entry["markets"]) == 1 else [])
    scope = {"markets": sorted(active_markets), "horizon": horizon or clock}
    if op == "replay" and len(clocks) > 1:
        scope["horizons"] = sorted(clocks)
    return scope


def outcome(result: dict) -> dict:
    """A calculation is never an authorisation. Preserve negative and unresolved findings."""
    blocked = []
    if result.get("status") != "ok":
        blocked.append(result.get("status") or "missing_status")
    for key in (
        "blocked",
        "paused",
        "breaches",
        "active_holds",
        "first_failure",
        "failed_case_ids",
        "freeze_blocked",
        "allowance_exceeded",
        "deadline_exceeded",
        "state_gap",
        "alerts",
        "unresolved_ids",
        "ambiguous_replacements",
    ):
        if result.get(key):
            blocked.append(key)
    for key in ("limits_met", "funding_ok", "capacity_ok", "eligible", "verified", "kkt_verified"):
        if key in result and result[key] is not True:
            blocked.append(key)
    if to_decimal(result.get("remaining_at_deadline", 0)) != 0:
        blocked.append("exit_deadline")
    if result.get("first_exception"):
        blocked.append(result["first_exception"].get("code", "exception"))
    if result.get("verdict") and str(result["verdict"]).lower() in (
        "inconclusive",
        "rejected",
        "reject",
        "invalid",
    ):
        blocked.append("verdict")
    if result.get("operation") == "market_replay" and result.get("complete") is False:
        blocked.append("unfinished_replay")
    return {
        "outcome": "blocked" if blocked else "review_required",
        "blockers": list(dict.fromkeys(blocked)),
        "next_owner": result.get("next_owner"),
        "paper_authority": False,
    }


def execute(
    name: str, payload: dict, *, role=None, markets=(), horizon=None, version=None,
    workflow=None, memory_receipt=None,
) -> dict[str, Any]:
    """Public dispatch must retrieve context and persist before releasing evidence."""
    from scripts.workflow import Workflow

    options = dict(role=role, markets=markets, horizon=horizon, version=version)
    entry = lookup(name, **options)
    try:
        return Workflow(workflow).calculate(
            entry["name"], lambda: _calculate(name, payload, **options), memory_receipt,
        )
    except ContractError:
        raise
    except (ValueError, TypeError, OSError, sqlite3.Error) as exc:
        raise ContractError("WORKFLOW_BLOCKED", str(exc)[:200]) from exc


def _calculate(
    name: str, payload: dict, *, role=None, markets=(), horizon=None, version=None
) -> dict[str, Any]:
    """Pure operation. The isolated custodian must never open the research store."""
    entry = lookup(name, role=role, markets=markets, horizon=horizon, version=version)
    scope = check_payload(entry, payload, markets, horizon, version)
    fn = resolve_tool_callable(entry["function"])
    result = fn({k: v for k, v in payload.items() if k != "input_version"})
    if not isinstance(result, dict) or result.get("operation") != entry["name"]:
        raise ContractError("OPERATION_MISMATCH", "Wrong operation in response")
    if not result.get("next_owner"):
        result["next_owner"] = role.upper() if role and entry["role"] == "shared" else entry["role"]
    result["output_version"] = entry["output_version"]
    result.setdefault("scope", scope)
    result["dispatch"] = dict(outcome(result), evidence_digest=digest(result))
    return result


def compact(result: dict) -> dict:
    """Keep decision fields in view while suppressing long event traces."""
    mandatory = {
        "verified",
        "units",
        "counts",
        "first_exception",
        "status",
        "operation",
        "next_owner",
        "scope",
        "artifact_locator",
        "report_locator",
        "reason",
        "comparison",
        "dispatch",
        "output_version",
        "first_failure",
        "activation_allowed",
        "paused",
        "blocked",
        "limits_met",
        "funding_ok",
        "capacity_ok",
        "verdict",
    }
    short, omitted = {}, []
    for key, value in result.items():
        if key in {"trace", "opening_state", "ending_state", "checkpoint", "html"}:
            omitted.append(key)
            continue
        if (
            key in mandatory
            or (not isinstance(value, (list, dict)) or len(value) <= 12)
            and len(json.dumps(value)) <= 300
        ):
            short[key] = value
        else:
            omitted.append(key)
    if omitted:
        short["detail_fields"] = omitted
    return short
