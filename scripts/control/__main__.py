"""One offline action per invocation. All private credentials come from a hidden prompt."""

from __future__ import annotations

import argparse
import getpass
import inspect
import json
import sqlite3
import sys
import warnings

from scripts.core.contracts import ContractError
from scripts.__main__ import _check_numbers, _unique_keys, _invalid_number
from .desk import BASE, Desk
from .keys import fresh_key, identity, seal, unseal
from .policy import FIELDS, REQUIRED, ROLES
from .view import RELEASE_FIELDS
from scripts.core.scope import HORIZONS, LAYERS
from scripts.markets.schema import MARKETS

OPERATOR = ("init", "grant", "revoke", "revise", "freeze", "submit", "status", "audit")
LOCAL = ("keygen", "identity", "seal", "open", "describe")
TOPICS = ("desk", "worker", "decisions", "scope", "validation", "funding", "risk")


def describe(topic=None):
    functions = {"init": Desk.create, "submit": Desk.handle}
    for name in ("grant", "revoke", "revise", "freeze"):
        functions[name] = getattr(Desk, name)
    schema = {
        "desk": {
            name: [
                p.name + ("?" if p.default != inspect.Parameter.empty else "")
                for p in inspect.signature(fn).parameters.values()
                if p.name not in ("self", "directory", "key")
            ]
            for name, fn in functions.items()
        },
        "worker": {"seal": ["recipient", "body"], "open": ["expected", "envelope"]},
        "body": sorted(BASE),
        "queries": {"inspect": [], "read": ["job"], "compute": ["job"]},
        "decisions": {
            a: dict(
                roles=sorted(roles),
                fields=sorted(FIELDS[a] | {"reason", "parents", "evidence"}),
                evidence=REQUIRED.get(a, []),
            )
            for a, roles in ROLES.items()
        },
        "release_fields": sorted(RELEASE_FIELDS),
        "note": "One JSON object on stdin. Optional fields end in ?. Use current parent decision IDs. "
        "For pause supply parents={} and evidence=[] if necessary. Reference every scoped exit job at clearance.",
        "topics": TOPICS,
    }
    if not topic:
        return schema
    extras = {
        "desk": {
            "fields": schema["desk"],
            "authority": "Operator only. Enrol verified public identities. Permissions are compute:NAME or decide:ACTION. "
            "Partitions are research, paper and protected. Only MV receives protected fields. "
            "Use offset-aware expiry and a distinct job ID for each frozen input.",
            "submit": "Send the signed worker envelope as the envelope field. Return the encrypted reply unchanged.",
            "release_fields": schema["release_fields"],
        },
        "worker": {
            **schema["worker"],
            "body": schema["body"],
            "queries": schema["queries"],
            "handshake": "Use the enrolled issuer as recipient and expected peer. Copy desk and scope from the grant. "
            "Use inspect for revision and parents. A unique request_id can be consumed only once.",
            "decisions": "Include reason, parents, evidence job IDs and the fields from --topic decisions.",
        },
        "decisions": {"actions": schema["decisions"], "note": schema["note"]},
        "scope": {
            "version": 1,
            "ids": [name for layer in LAYERS.values() for name in layer],
            "markets": MARKETS,
            "horizon": HORIZONS,
            "as_of": "Offset-aware decision time",
            "paper": "Pin evaluation and risk before opening the protected comparison. See --topic validation and risk. "
            "An updated scope needs revise and fresh grants. Prior exposures remain recorded.",
        },
        "validation": {
            "evaluation": [
                "benchmark",
                "costs",
                "instruments",
                "calendar_digest",
                "baseline_digest",
                "rule",
            ],
            "rule": [
                "paired_unit",
                "outcome_unit",
                "block_length",
                "min_blocks",
                "draws",
                "seed",
                "alpha",
                "max_width",
                "threshold",
            ],
            "freeze": "Use replay_net costs and net changes in the base currency. Hash the exact dated calendar and "
            "baseline arrays using scripts.core.scope.digest. cash_flat requires a zero baseline.",
            "lineage": "Freeze de_instrument_release for DE with the full scope. For MV's protected market_replay set source "
            "to that job and observation_ids to ordered calendar endpoint event IDs, including the last event. "
            "Both mv_market_check and qr_paired_periods reference that replay job as source. Supply the latter's "
            "matched net series. The custodian derives the former's inputs. Both inherit the observation IDs.",
            "claim": "Use kind=trading, verdict=supported, hypothesis, limitations, instruments, benchmark and costs. "
            "The mandate, comparison, release and reconciled history must all agree.",
        },
        "funding": {
            "wallet": ["account", "venue", "currency", "collateral_pool", "settlement_account"],
            "matches": "Use explicit wallet, listing, window, signed quantity, settlement date, price, multiplier, "
            "fee and fee currency. Match each PM order_id to settlement events and its RM event_id. "
            "Reference each older obligation separately by obligation_id.",
            "working": "Match working_order_id to each signed remaining quantity and reserve the committed cash. "
            "Spot pairs need distinct quote and base legs. Held inventory must cover sales.",
        },
        "risk": {
            "risk": ["loss_limit", "currency", "rules", "instruments", "rates?", "max_rate_age_seconds?"],
            "rules": "One dated native free_cash floor per wallet. Use a fixed threshold and requires_denominator=false. "
            "Freeze the full rules from rm_limits and verify the worst reachable settled amount.",
            "instruments": "Key by listing ID. Pin mark, cap_qty, shock_pct, option repriced_mark when applicable and "
            "exit. Freeze each rm_exit_capacity request except order_qty. Include currency, lot_size, "
            "deadline_sessions, volume_unit, settlement lags and dated executable bids.",
            "clear": "Freeze one exit job per scoped listing with binding identifying wallet, market and instrument. "
            "Pass all matching evidence, restrictions, loss_limit and expires. Clearance does not start a session.",
        },
    }
    return extras[topic]


def _read():
    data = json.load(sys.stdin, parse_constant=_invalid_number, object_pairs_hook=_unique_keys)
    _check_numbers(data)
    if not isinstance(data, dict):
        raise ValueError
    return data


def _run(args):
    if args.action == "describe":
        return describe(args.topic)
    if args.action == "keygen":
        if not sys.stdout.isatty():
            raise ContractError("PRIVATE_TERMINAL", "Generate keys only on a private terminal")
        return {"private_seed": fresh_key()}
    if args.action in OPERATOR and not args.desk:
        raise ContractError("MISSING_DESK", "Use an operator-owned --desk outside the project")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Private seed (hidden): ")
    if args.action == "identity":
        return {"public": identity(key)}
    if args.action == "seal":
        return seal(key, **_read())
    if args.action == "open":
        return unseal(key, **_read())
    if args.action == "init":
        return Desk.create(args.desk, key, **_read()).status()
    desk = Desk(args.desk, key)
    if args.action in {"status", "audit"}:
        return getattr(desk, args.action)()
    method = "handle" if args.action == "submit" else args.action
    return getattr(desk, method)(**_read()) or {"recorded": True}


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m scripts.control",
        description="Offline paper custodian. Read the command contract with describe. Never pass a key in an argument.",
    )
    parser.add_argument("action", choices=OPERATOR + LOCAL)
    parser.add_argument("--topic", choices=TOPICS, help="Describe one operation group")
    parser.add_argument("--desk", help="Private custodian directory. No worker command needs this path.")
    args = parser.parse_args(argv)
    if args.topic and args.action != "describe":
        parser.error("--topic is only available with describe")
    try:
        result = _run(args)
        print(json.dumps(result, separators=(",", ":"), allow_nan=False))
        return 0
    except (
        OSError,
        ValueError,
        KeyError,
        AttributeError,
        ArithmeticError,
        TypeError,
        RecursionError,
        EOFError,
        getpass.GetPassWarning,
        sqlite3.Error,
    ) as exc:
        print(
            json.dumps({"outcome": "blocked", "code": getattr(exc, "code", "CUSTODY_FAILED")}),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
