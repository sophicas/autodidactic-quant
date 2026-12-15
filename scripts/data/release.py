"""Point-in-time instrument manifests and withdrawal of dependent evidence.

The custodian supplies the current parent and dependency register. Fingerprints
bind data, not permissions. A corrected release never revives an old approval.
"""

from __future__ import annotations

from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
import hashlib
import re

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
)
from scripts.core.scope import check_scope, digest, identifier
from scripts.markets.terms import fields, flag, instrument_table, rows

from .checks import run_op


REQUIRED_FIELDS = ("scope_record", "instruments", "metadata", "available_at")
INPUT_FIELDS = (*REQUIRED_FIELDS, "parent", "dependents", "artifact_locator")
META = {"source_id", "unit", "valid_from", "available_at"}
UNITS = {
    "EQUITIES": "share",
    "INDICES": "point",
    "FUTURES": "contract",
    "OPTIONS": "contract",
    "PERPETUALS": "contract",
    "PREDICTION": "contract",
}
IDENTITY = (
    "market",
    "venue",
    "currency",
    "underlying",
    "right",
    "base_asset",
    "event_family",
    "inverse",
    "expires_at",
)
DEPENDENCIES = {
    "plan",
    "build",
    "result",
    "validation",
    "proposal",
    "approval",
    "book",
    "paper_book",
    "session",
}


def _fingerprint(value):
    try:
        return digest(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ContractError("INVALID_RECORD", "Require finite JSON records") from exc


def _dated_terms(payload, scope):
    cutoff = parse_aware_datetime(scope["as_of"], "scope_record.as_of")
    released = parse_aware_datetime(payload["available_at"], "available_at")
    if released >= cutoff:
        raise ContractError("LATE_RELEASE", "The release must be available before the decision")
    table = instrument_table(payload)
    if {t["market"] for t in table.values()} != set(scope["markets"]):
        raise ContractError("MARKET_MISMATCH", "Require the exact set of markets in the release")
    meta = payload["metadata"]
    if not isinstance(meta, dict) or meta.keys() != table.keys():
        raise ContractError("METADATA_KEYS", "Supply metadata for each instrument exactly once")
    raw = {r["instrument"]: r for r in payload["instruments"]}
    identities, terms, historical = {}, {}, []
    for key, t in table.items():
        identifier(key, "instrument")
        m = meta[key]
        fields(m, required=META, allowed=META | {"valid_to", "historical_only"})
        identifier(m["source_id"], "source_id")
        unit = UNITS.get(t["market"], t.get("base_asset"))
        if not unit or m["unit"] != unit:
            raise ContractError("UNIT_MISMATCH", f"{key} requires quantity unit {unit}")
        known = parse_aware_datetime(m["available_at"], "metadata.available_at")
        if known > released:
            raise ContractError("LATE_TERMS", f"{key} was unavailable when the release was built")
        start = parse_aware_datetime(m["valid_from"], "valid_from")
        end = parse_aware_datetime(m["valid_to"], "valid_to") if "valid_to" in m else None
        if flag(m, "historical_only"):
            bounds = [dt for dt in (end, t.get("expires_at")) if dt is not None]
            if not bounds or min(bounds) > cutoff:
                raise ContractError("HISTORICAL_WINDOW", f"{key} requires an ended validity interval")
            if max(start, known) >= min(bounds):
                raise ContractError("NO_KNOWN_WINDOW", f"{key} had no knowable interval before expiry")
            historical.append(key)
        else:
            if start > cutoff or (end is not None and cutoff >= end):
                raise ContractError("STALE_TERMS", f"{key} terms must cover the decision")
            if "expires_at" in t and cutoff >= t["expires_at"]:
                raise ContractError("EXPIRED_CONTRACT", f"{key} expired before or at the decision")
            if t["market"] == "PREDICTION" and cutoff >= t["close_at"]:
                raise ContractError("CLOSED_OUTCOME", f"{key} closed before or at the decision")
        identities[key] = digest({k: str(t[k]) for k in IDENTITY if k in t})
        terms[key] = digest({"source": m, "terms": raw[key]})
    return identities, terms, sorted(historical)


def _withdraw(payload, current):
    """Validate lineage before releasing a replacement and name all known descendants."""
    parent = payload["parent"]
    expected = {
        "version",
        "scope_record",
        "available_at",
        "instruments_digest",
        "identities",
        "terms",
        "lineage",
        "digest",
    }
    fields(parent, required=expected, allowed=expected | {"historical_only"})
    body = {k: v for k, v in parent.items() if k != "digest"}
    if (
        type(parent["version"]) is not int
        or parent["version"] != 1
        or _fingerprint(body) != parent["digest"]
    ):
        raise ContractError("STALE_PARENT", "Require an intact version 1 parent manifest")
    old, new = parent["scope_record"], current["scope_record"]
    check_scope(old, "data")
    if any(old[k] != new[k] for k in ("study", "hypothesis")):
        raise ContractError("PARENT_SCOPE", "Cannot revise another study or hypothesis")
    if parse_aware_datetime(old["as_of"]) > parse_aware_datetime(new["as_of"]) or parse_aware_datetime(
        parent["available_at"]
    ) >= parse_aware_datetime(current["available_at"]):
        raise ContractError("REVISION_ORDER", "A correction cannot predate or tie its parent release")
    lineage = parent["lineage"]
    if not isinstance(lineage, list):
        raise ContractError("BAD_LINEAGE", "Expected the ordered list of parent release IDs")
    ancestors = [identifier(k, "release") for k in lineage] + [old["release"]]
    if len(set(ancestors)) != len(ancestors) or new["release"] in ancestors:
        raise ContractError("REUSED_RELEASE", "Each revision needs a new release ID")
    if (
        not isinstance(parent["identities"], dict)
        or not isinstance(parent["terms"], dict)
        or not parent["terms"]
        or not parent["terms"].keys() <= parent["identities"].keys()
    ):
        raise ContractError("BAD_PARENT", "Parent must bind every active instrument to a stable identity")
    for key in parent["identities"].keys() & current["identities"].keys():
        if parent["identities"][key] != current["identities"][key]:
            raise ContractError("REUSED_INSTRUMENT", f"Assign a distinct listing or contract ID for {key}")
    if parent["terms"] != current["terms"] and old["terms"] == new["terms"]:
        raise ContractError("REUSED_TERMS", "Changed terms or sources require a new terms version")
    # A removed contract ID remains reserved if it is later reintroduced.
    current["identities"] = parent["identities"] | current["identities"]
    current["lineage"] = ancestors
    graph = {old["release"]: []}
    books = []
    for row in rows(payload, "dependents"):
        fields(row, required={"id", "kind", "parents"}, allowed={"id", "kind", "parents"})
        ref = identifier(row["id"], "dependent")
        kind = identifier(row["kind"], "kind")
        if ref in graph or ref in ancestors or ref == new["release"] or kind not in DEPENDENCIES:
            raise ContractError("BAD_DEPENDENT", "Require a distinct dependent ID and recognised kind")
        if not isinstance(row["parents"], list) or not row["parents"]:
            raise ContractError("BAD_DEPENDENCY", "Every dependent must link to its parents")
        links = [identifier(k, "parent") for k in row["parents"]]
        if len(links) != len(set(links)):
            raise ContractError("BAD_DEPENDENCY", "Duplicate parent link")
        graph[ref] = links
        if kind in {"book", "paper_book", "session"}:
            books.append(ref)
    if any(p not in graph for parents in graph.values() for p in parents):
        raise ContractError("UNKNOWN_PARENT", "Missing parent in the dependency register")
    try:
        ordered = list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ContractError("DEPENDENCY_CYCLE", "Circular dependency in the register") from exc
    return ordered, sorted(books)


def _release(payload):
    fields(payload, required=REQUIRED_FIELDS, allowed=(*INPUT_FIELDS, "input_version"))
    version = payload.get("input_version", 1)
    if type(version) is not int or version != 1:
        raise ContractError("INCOMPATIBLE_SCHEMA", "Require input version 1")
    scope = payload["scope_record"]
    _fingerprint(scope)
    try:
        scope_hash = check_scope(scope, "data")
        identities, terms, historical = _dated_terms(payload, scope)
    except (KeyError, TypeError, OverflowError) as exc:
        raise ContractError("INVALID_TERMS", "Malformed market fields or dates") from exc
    instrument_hash = _fingerprint(payload["instruments"])
    manifest = {
        "version": 1,
        "scope_record": deepcopy(scope),
        "available_at": payload["available_at"],
        "instruments_digest": instrument_hash,
        "identities": identities,
        "terms": terms,
        "lineage": [],
        "historical_only": historical,
    }
    if "parent" in payload:
        invalidated, books = _withdraw(payload, manifest)
    elif "dependents" in payload:
        raise ContractError("PARENT_REQUIRED", "Supply the prior manifest before tracing dependents")
    else:
        invalidated, books = [], []
    manifest["digest"] = _fingerprint(manifest)
    return {
        "operation": "de_instrument_release",
        "status": "ok",
        "counts": {
            "instruments": len(terms),
            "markets": len(scope["markets"]),
            "invalidated": len(invalidated),
            "books": len(books),
        },
        "manifest": manifest,
        "release_id": scope["release"],
        "scope_digest": scope_hash,
        "historical_only": list(historical),
        "instruments_digest": instrument_hash,
        "invalidated": invalidated,
        "pause_books": books,
        "review_required_for": ["QR", "QD", "MV", "PM", "RM"] if invalidated else ["QR"],
        "pause_all_dependents": bool(invalidated),
        "blocked": bool(invalidated),
        "next_owner": "QD" if invalidated else "QR",
        "reason": (
            f"Withdraw {invalidated[0]} and all descendants. Reconcile affected books before reuse."
            if invalidated
            else None
        ),
    }


def de_instrument_release(payload):
    """Bind replay inputs to a dated data scope. No access, clearance or restart authority."""
    return run_op("de_instrument_release", payload, _release)


def de_release_receipt(payload):
    """Freeze one release timestamp and bind a separately predeclared decision cutoff."""
    locator = payload.get("artifact_locator") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_PAYLOAD", "Payload must be a JSON object", next_owner="DE")
        release_id = payload.get("release_id")
        if not isinstance(release_id, str) or not release_id.strip():
            raise ContractError("MISSING_RELEASE_ID", "release_id is required", next_owner="DE")
        available_at = parse_aware_datetime(payload.get("available_at"), "available_at")
        decision_cutoff = parse_aware_datetime(payload.get("decision_cutoff"), "decision_cutoff")
        if available_at >= decision_cutoff:
            raise ContractError("INVALID_RELEASE_CLOCK", "Release must precede the decision cutoff", next_owner="DE")
        available_at_text = available_at.isoformat().replace("+00:00", "Z")
        decision_cutoff_text = decision_cutoff.isoformat().replace("+00:00", "Z")

        receipts = payload.get("source_receipts", [])
        if not isinstance(receipts, list):
            raise ContractError("INVALID_SOURCE_RECEIPTS", "source_receipts must be a list", next_owner="DE")
        source_receipts = []
        for receipt in receipts:
            if not isinstance(receipt, dict):
                raise ContractError("INVALID_SOURCE_RECEIPT", "Each source receipt must be an object", next_owner="DE")
            source_id = receipt.get("source_id")
            receipt_time = receipt.get("receipt_time")
            digest = receipt.get("sha256")
            if not isinstance(source_id, str) or not source_id.strip():
                raise ContractError("MISSING_SOURCE_ID", "Each receipt needs source_id", next_owner="DE")
            receipt_dt = parse_aware_datetime(receipt_time, f"source_receipts[{source_id}].receipt_time")
            if not isinstance(digest, str) or re.fullmatch(r"[0-9a-fA-F]{64}", digest) is None:
                raise ContractError("INVALID_SOURCE_DIGEST", f"{source_id} needs a 64-character sha256", next_owner="DE")
            if receipt_dt > available_at:
                raise ContractError("LATE_SOURCE_RECEIPT", f"{source_id} receipt postdates the release", next_owner="DE")
            source_receipts.append({
                "source_id": source_id,
                "receipt_time": receipt_dt.isoformat(),
                "sha256": digest.lower(),
            })

        body = {
            "release_id": release_id,
            "available_at": available_at_text,
            "decision_cutoff": decision_cutoff_text,
            "source_receipts": source_receipts,
        }
        release_digest = hashlib.sha256(
            __import__("json").dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return make_response(
            operation="de_release_receipt",
            status="ok",
            units={"time": "timezone-aware ISO-8601", "digest": "sha256_hex"},
            counts={"source_receipts": len(source_receipts)},
            first_exception=None,
            next_owner="QR",
            artifact_locator=locator,
            release_id=release_id,
            available_at=available_at_text,
            decision_cutoff=decision_cutoff_text,
            source_receipts=source_receipts,
            release_digest=release_digest,
            historical_vintage_certified=False,
        )
    except ContractError as exc:
        return make_response(
            operation="de_release_receipt",
            status="invalid",
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner or "DE",
            artifact_locator=locator,
            reason=exc.message,
            historical_vintage_certified=False,
        )
