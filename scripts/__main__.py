"""Role-filtered CLI entry point: python -m scripts {list,describe,run,replay}."""

from __future__ import annotations

import argparse
import math
import json
from pathlib import Path
import stat
import sys
from typing import Any

from scripts.core.contracts import (
    ContractError,
    list_tools_for_role,
    make_exception,
    make_response,
    normalize_role,
)
from scripts.core.dispatch import compact, execute, lookup
from scripts.core.scope import HORIZONS, compatible
from scripts.markets.schema import MARKETS, market_schema


def _emit_json(data: dict[str, Any], stream: Any = None) -> None:
    target = stream if stream is not None else sys.stdout
    target.write(json.dumps(data, allow_nan=False, separators=(",", ":")) + "\n")


def _invalid_number(value):
    raise ContractError("INVALID_NUMBER", f"Unsupported numeric value {value}")


def _unique_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ContractError("DUPLICATE_KEY", "Repeated JSON key")
    return data


def _check_numbers(value):
    if isinstance(value, float) and not math.isfinite(value):
        _invalid_number(value)
    if isinstance(value, (dict, list)):
        for child in value.values() if isinstance(value, dict) else value:
            _check_numbers(child)


def _report(result, args, memory):
    """Keep large event lists out of the conversation. Write details only on request."""
    _check_numbers(result)
    if result["operation"] == "final_report" and result["status"] == "invalid":
        _emit_json(result, stream=sys.stderr)
        return 1
    if getattr(args, "html", None):
        with Path(args.html).open("x", encoding="utf-8") as target:
            target.write(result["html"])
    if args.output:
        with Path(args.output).open("x", encoding="utf-8") as target:
            _emit_json(result, target)
        result = dict(result, artifact_locator=args.output)
    if getattr(args, "html", None):
        result = dict(result, report_locator=args.html)
    if not args.full:
        result = dict(compact(result), memory=memory)
    _emit_json(result)
    return 2 if result["dispatch"]["outcome"] == "blocked" else 0


def _finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        _invalid_number(token)
    return value


def _load_json_input(path_str: str, seen: set | None = None, *, conflict="INVALID_REPORT") -> dict[str, Any]:
    path = Path(path_str)
    try:
        info = path.stat()
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise ContractError("INPUT_FILE_NOT_FOUND", f"Input file not found: {path_str}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ContractError("INPUT_FILE_NOT_FOUND", f"Input file not found: {path_str}")
    if seen is not None:
        identity = (info.st_dev, info.st_ino) if info.st_ino else path.resolve()
        if identity in seen:
            raise ContractError(conflict, f"Supply each report input file once: {path_str}")
        seen.add(identity)
    try:
        raw = path.read_text(encoding="utf-8-sig")
        data = json.loads(raw, parse_float=_finite_float, parse_constant=_invalid_number,
                          object_pairs_hook=_unique_keys)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        raise ContractError("MALFORMED_JSON", f"Malformed JSON in {path_str}: {exc}") from exc
    if not isinstance(data, dict):
        raise ContractError("INVALID_INPUT_TYPE", f"Top-level JSON in {path_str} must be an object")
    return data


def _load_payload(args, operation: str) -> dict[str, Any]:
    """Read each attachment once. Keep the files and merged state local to this invocation."""
    if args.command != "run" or not (args.html or args.source or args.confidence or args.add_panels):
        return _load_json_input(args.input)
    if operation != "final_report":
        raise ContractError("INVALID_OPTION", "Report options require final_report")
    seen = set()
    payload = _load_json_input(args.input, seen)
    for field in ("source", "confidence"):
        paths = getattr(args, field)
        if paths:
            if len(paths) > 1 or field in payload:
                raise ContractError("DUPLICATE_SOURCE", f"Supply only one {field}")
            payload[field] = _load_json_input(paths[0], seen, conflict="DUPLICATE_SOURCE")
    if args.add_panels:
        panels = payload.setdefault("panels", {})
        additions = payload.setdefault("add_charts", [])
        if (not isinstance(panels, dict) or not isinstance(additions, list)
                or not all(isinstance(key, str) for key in additions)):
            raise ContractError("INVALID_REPORT", "Use a panel map and a list of chart IDs")
        used = set(panels).union(additions)
        for path in args.add_panels:
            extra = _load_json_input(path, seen)
            if not extra or not used.isdisjoint(extra):
                raise ContractError("INVALID_REPORT", "Provide new, distinct panel IDs")
            panels.update(extra)
            additions.extend(extra)
            used.update(extra)
    return payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts", description="Hybrid Quant Team tools")
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_p = subparsers.add_parser("list", help="List available operations, optionally filtered by role")
    list_p.add_argument(
        "--role", type=str, default=None, help="Role filter (RD, RA, DE, QR, QD, MV, PM, RM, PRA, shared)"
    )

    desc_p = subparsers.add_parser("describe", help="Describe a registered operation")
    desc_p.add_argument("name", type=str, help="Operation name (snake_case)")

    run_p = subparsers.add_parser("run", help="Run a registered operation on a JSON input file")
    run_p.add_argument("name", type=str, help="Operation name (snake_case)")
    run_p.add_argument("--input", required=True, type=str, help="Path to JSON input file")
    run_p.add_argument("--html", help="Write final_report to a new offline HTML file")
    run_p.add_argument("--source", action="append", help="Full performance or replay JSON for final_report")
    run_p.add_argument("--confidence", action="append", help="Released paired comparison receipts for final_report")
    run_p.add_argument("--add-panels", action="append", default=[], help="Append a JSON map of extra chart IDs to panels (repeatable)")

    replay_p = subparsers.add_parser(
        "replay", help="Run the end-to-end replay pipeline on a JSON input file"
    )
    replay_p.add_argument("--input", required=True, type=str, help="Path to JSON replay input file")

    for action in (list_p, desc_p, run_p, replay_p):
        action.add_argument("--market", type=str.upper, choices=MARKETS, action="append", default=[])
        action.add_argument("--horizon", type=str.lower, choices=HORIZONS)
        action.add_argument("--input-version", type=int, default=1)
        if action is not list_p:
            action.add_argument("--role", help="Filter by role. This does not grant access")
    for action in (run_p, replay_p):
        action.add_argument("--workflow", help="Private study profile, defaults to AQ_WORKFLOW")
        action.add_argument("--full", action="store_true", help="Print all details including event rows")
        action.add_argument("--output", help="Write full JSON to a new file without overwriting")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        options = dict(markets=args.market, horizon=args.horizon, version=args.input_version)
        if args.command == "list":
            norm_role = normalize_role(args.role) if args.role is not None else None
            tools = [entry for entry in list_tools_for_role(norm_role) if compatible(entry, **options)]
            _emit_json(
                make_response(
                    status="ok",
                    operation="list",
                    counts={"tools": len(tools)},
                    role=norm_role,
                    tools=[
                        {
                            "name": t["name"],
                            "role": t["role"],
                            "trigger": t["trigger"],
                        }
                        for t in tools
                    ],
                )
            )
            return 0

        name = "replay" if args.command == "replay" else args.name
        entry = lookup(name, role=args.role, **options)
        if args.command == "describe":
            extra = {}
            if entry["name"] in {"market_replay", "mv_market_check"}:
                extra["schema"] = market_schema(args.market)
            _emit_json(
                make_response(
                    status="ok",
                    operation="describe",
                    counts={"input_fields": len(entry["input_fields"])},
                    tool=entry,
                    **extra,
                )
            )
            return 0
        if args.command in {"run", "replay"}:
            payload = _load_payload(args, entry["name"])
            memory = {}
            result = execute(name, payload, role=args.role, workflow=args.workflow,
                             memory_receipt=memory, **options)
            return _report(result, args, memory)
        raise ContractError("UNKNOWN_COMMAND", f"Unknown command: {args.command!r}")
    except (OSError, ValueError, TypeError, KeyError, IndexError, ArithmeticError, AttributeError) as exc:
        if not isinstance(exc, ContractError):
            exc = ContractError("INVALID_INPUT", str(exc)[:200])
        err_resp = make_response(
            status="invalid",
            operation=getattr(args, "command", "cli"),
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner,
            reason=exc.message,
            dispatch={
                "outcome": "blocked",
                "blockers": [exc.code],
                "next_owner": exc.next_owner,
                "paper_authority": False,
            },
        )
        _emit_json(err_resp, stream=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
