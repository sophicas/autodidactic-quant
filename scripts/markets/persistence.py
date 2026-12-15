"""Portable deterministic state. Retain the digest independently. It is not a signature."""

import hashlib
import json
from datetime import datetime
from decimal import Decimal

from scripts.core.contracts import ContractError
from .terms import Wallet, fields, time

FORMAT = "market-replay-1"
TRANSIENT = {"actions", "fills", "postings"}


def wire(value):
    """Detach event snapshots and preserve decimal values across JSON readers."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Wallet):
        return value._asdict()
    if isinstance(value, dict):
        return {k: wire(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [wire(v) for v in value]
    return value


def digest(value):
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(blob.encode("utf8")).hexdigest()


def configuration(payload):
    keys = (
        "version",
        "base_currency",
        "instruments",
        "opening",
        "max_rate_age_seconds",
        "max_mark_age_seconds",
    )
    return digest({key: wire(payload[key]) for key in keys if key in payload})


def _pack(value):
    # Explicit typed keys preserve wallet identity, FIFO and exact Decimal exponents.
    if isinstance(value, Wallet):
        return ["w", *value]
    if isinstance(value, dict):
        return ["m", *[[_pack(k), _pack(v)] for k, v in value.items()]]
    if isinstance(value, list):
        return ["l", *map(_pack, value)]
    if isinstance(value, tuple):
        return ["t", *map(_pack, value)]
    if isinstance(value, set):
        return ["s", *map(_pack, sorted(value))]
    if isinstance(value, Decimal):
        return ["d", str(value)]
    if isinstance(value, datetime):
        return ["z", value.isoformat()]
    return value


def _unpack(value):
    if not isinstance(value, list):
        if value is None or type(value) in (bool, int, str):
            return value
        raise ValueError("Unexpected checkpoint value")
    tag, *parts = value
    if tag == "m":
        return {_unpack(k): _unpack(v) for k, v in parts}
    if tag == "w":
        return Wallet(*parts)
    if tag in ("l", "t", "s"):
        return {"l": list, "t": tuple, "s": set}[tag](map(_unpack, parts))
    if tag == "z" and len(parts) == 1:
        return time(parts[0])
    if tag == "d" and len(parts) == 1:
        x = Decimal(parts[0])
        if x.is_finite() and abs(x.as_tuple().exponent) <= 10000:
            return x
    raise ValueError("Unknown checkpoint tag")


def snapshot(book, config):
    state = {k: _pack(v) for k, v in vars(book).items() if k not in TRANSIENT}
    return {"format": FORMAT, "config_digest": config, "state": state}


def restore(book, payload, config):
    saved = payload.get("checkpoint")
    expected = payload.get("checkpoint_digest")
    if not isinstance(saved, dict) or expected != digest(saved):
        raise ContractError("CHECKPOINT_DIGEST", "Match the independently retained replay digest")
    keys = {"format", "config_digest", "state"}
    fields(saved, keys, keys)
    if saved["format"] != FORMAT or saved["config_digest"] != config:
        raise ContractError("CHECKPOINT_CONFIG", "Replay configuration or checkpoint format changed")
    names = vars(book).keys() - TRANSIENT
    fields(saved["state"], names, names)
    try:
        state = {k: _unpack(v) for k, v in saved["state"].items()}
        if any(type(state[k]) is not type(vars(book)[k]) for k in names - {"last_sequence"}):
            raise ValueError("Inconsistent checkpoint types")
        if state["start"] != book.start or state["now"] < book.start or state["base"] != book.base:
            raise ValueError("Inconsistent account or time")
        if state["version"] != book.version or state["terms"].keys() != book.terms.keys():
            raise ValueError("Changed contract universe")
        vars(book).update(state)
    except (ValueError, ArithmeticError, TypeError, KeyError, AttributeError) as exc:
        raise ContractError("INVALID_CHECKPOINT", "Malformed replay state") from exc
