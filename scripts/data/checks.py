"""Data-engineer checks: coverage, quality, PIT regression, action reconciliation, and release delta."""

from __future__ import annotations

from decimal import Decimal
import json
import sqlite3
from contextlib import closing
from typing import Any, Callable

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
    sanitize_for_json,
    to_decimal,
    to_utc_micros,
)


class OpError(Exception):
    """Structured operation failure mapped to a contract response status."""

    def __init__(self, status: str, code: str, message: str, *, next_owner: str = "DE", counts: dict[str, int] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.next_owner = next_owner
        self.counts = counts or {}


def run_op(operation: str, payload: Any, fn: Callable[[dict[str, Any]], dict[str, Any]], *, default_owner: str = "DE") -> dict[str, Any]:
    """Validate payload dict and convert OpError/ContractError into a contract response."""
    if not isinstance(payload, dict):
        return make_response(
            status="invalid",
            operation=operation,
            first_exception=make_exception("INVALID_PAYLOAD", "Payload must be a JSON object"),
            next_owner=default_owner,
            reason="Payload must be a JSON object",
        )
    locator = payload.get("artifact_locator")
    try:
        res = fn(payload)
        res.setdefault("artifact_locator", locator)
        return make_response(**res)
    except OpError as exc:
        return make_response(
            status=exc.status,
            operation=operation,
            counts=exc.counts,
            first_exception=make_exception(exc.code, exc.message),
            next_owner=exc.next_owner,
            artifact_locator=locator,
            reason=exc.message,
        )
    except ContractError as exc:
        return make_response(
            status="invalid",
            operation=operation,
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner or default_owner,
            artifact_locator=locator,
            reason=exc.message,
        )


def _require_list(payload: dict[str, Any], key: str, *, empty_status: str | None = "invalid") -> list[Any]:
    if key not in payload or not isinstance(payload[key], list):
        raise OpError("invalid", f"MISSING_{key.upper()}", f"Field '{key}' must be a list")
    items = payload[key]
    if not items and empty_status is not None:
        raise OpError(empty_status, f"EMPTY_{key.upper()}", f"Field '{key}' must not be empty")
    return items


def _canon_json(val: Any) -> str | None:
    if val is None:
        return None
    return json.dumps(sanitize_for_json(val), sort_keys=True, separators=(",", ":"))


def _median_dec(sorted_vals: list[Decimal]) -> Decimal:
    n = len(sorted_vals)
    mid = n // 2
    if n % 2 == 1:
        return sorted_vals[mid]
    return (sorted_vals[mid - 1] + sorted_vals[mid]) / Decimal("2")


def _session_coverage_impl(payload: dict[str, Any]) -> dict[str, Any]:
    expected_raw = _require_list(payload, "expected_keys", empty_status="undefined")
    received_raw = _require_list(payload, "received", empty_status=None)
    expected_keys = [str(item["key"] if isinstance(item, dict) else item) for item in expected_raw]
    if len(set(expected_keys)) != len(expected_keys):
        raise OpError("invalid", "DUPLICATE_EXPECTED_KEY", "Expected keys must be unique")

    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE TABLE expected (k TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE received (id INTEGER PRIMARY KEY AUTOINCREMENT, k TEXT NOT NULL, val TEXT)")
        conn.executemany("INSERT INTO expected (k) VALUES (?)", [(k,) for k in expected_keys])
        rec_rows = [
            (str(r["key"] if isinstance(r, dict) else r), _canon_json(r.get("value")) if isinstance(r, dict) else None)
            for r in received_raw
        ]
        conn.executemany("INSERT INTO received (k, val) VALUES (?, ?)", rec_rows)

        matched = [r[0] for r in conn.execute("SELECT e.k FROM expected e INNER JOIN (SELECT DISTINCT k FROM received) r ON e.k = r.k ORDER BY e.k")]
        missing = [r[0] for r in conn.execute("SELECT e.k FROM expected e LEFT JOIN received r ON e.k = r.k WHERE r.k IS NULL ORDER BY e.k")]
        unexpected = [r[0] for r in conn.execute("SELECT DISTINCT r.k FROM received r LEFT JOIN expected e ON r.k = e.k WHERE e.k IS NULL ORDER BY r.k")]
        dup_rows = conn.execute(
            "SELECT k, COUNT(*) AS cnt, COUNT(DISTINCT COALESCE(val, '__NULL__')) AS dvals FROM received GROUP BY k HAVING cnt > 1 ORDER BY k"
        ).fetchall()

    duplicates = [{"key": k, "excess": cnt - 1, "kind": "replay" if dvals == 1 else "conflict"} for k, cnt, dvals in dup_rows]
    excess_dups = sum(d["excess"] for d in duplicates)
    feed_reconciliations: list[dict[str, Any]] = []
    feed_conflicts: list[str] = []
    feed_missing: list[str] = []
    feed_receipts = payload.get("feed_receipts", [])
    if feed_receipts is not None and not isinstance(feed_receipts, list):
        raise OpError("invalid", "INVALID_FEED_RECEIPTS", "feed_receipts must be a list")
    for receipt in feed_receipts:
        if not isinstance(receipt, dict):
            raise OpError("invalid", "INVALID_FEED_RECEIPT", "Each feed receipt must be an object")
        feed_id = receipt.get("feed_id")
        if not isinstance(feed_id, str) or not feed_id.strip():
            raise OpError("invalid", "MISSING_FEED_ID", "Each feed receipt needs feed_id")
        expected_raw = receipt.get("expected_keys")
        received_raw = receipt.get("received_keys")
        if not isinstance(expected_raw, list) or not isinstance(received_raw, list):
            raise OpError("invalid", "INVALID_FEED_KEY_SETS", f"{feed_id} needs expected_keys and received_keys lists")
        expected_feed = [str(row["key"] if isinstance(row, dict) else row) for row in expected_raw]
        received_feed = [str(row["key"] if isinstance(row, dict) else row) for row in received_raw]
        if len(set(expected_feed)) != len(expected_feed) or len(set(received_feed)) != len(received_feed):
            raise OpError("invalid", "DUPLICATE_FEED_KEY", f"{feed_id} has duplicate feed keys")
        exclusions = receipt.get("exclusions", [])
        if not isinstance(exclusions, list):
            raise OpError("invalid", "INVALID_FEED_EXCLUSIONS", f"{feed_id} exclusions must be a list")
        exclusion_map: dict[str, str] = {}
        for exclusion in exclusions:
            if not isinstance(exclusion, dict) or not isinstance(exclusion.get("key"), str):
                raise OpError("invalid", "INVALID_FEED_EXCLUSION", f"{feed_id} exclusions need key and reason")
            reason = exclusion.get("reason")
            key = exclusion["key"]
            if not isinstance(reason, str) or not reason.strip():
                raise OpError("invalid", "MISSING_EXCLUSION_REASON", f"{feed_id}/{key} needs a reason")
            if key in exclusion_map:
                raise OpError("invalid", "DUPLICATE_FEED_EXCLUSION", f"{feed_id}/{key} has duplicate exclusions")
            exclusion_map[key] = reason.strip()

        expected_set = set(expected_feed)
        received_set = set(received_feed)
        missing_feed = sorted(expected_set - received_set - set(exclusion_map))
        unexpected_feed = sorted(received_set - expected_set)
        unreconciled_exclusions = sorted(set(exclusion_map) - expected_set)
        excluded_unreceived = sorted(key for key in exclusion_map if key not in received_set)
        if missing_feed:
            feed_missing.extend([f"{feed_id}:{key}" for key in missing_feed])
        if unexpected_feed or unreconciled_exclusions:
            feed_conflicts.extend([
                *(f"{feed_id}:unexpected:{key}" for key in unexpected_feed),
                *(f"{feed_id}:exclusion-not-expected:{key}" for key in unreconciled_exclusions),
            ])
        feed_reconciliations.append({
            "feed_id": feed_id,
            "counts": {
                "expected": len(expected_feed),
                "received": len(received_feed),
                "matched": len(expected_set & received_set),
                "missing": len(missing_feed),
                "unexpected": len(unexpected_feed),
                "excluded": len(exclusion_map),
            },
            "missing_keys": missing_feed,
            "unexpected_keys": unexpected_feed,
            "exclusions": [
                {"key": key, "reason": reason, "received": key in received_set}
                for key, reason in sorted(exclusion_map.items())
            ],
        })
    withheld_pairs: list[dict[str, Any]] = []
    if "pairs" in payload:
        cutoff_us = to_utc_micros(parse_aware_datetime(payload.get("cutoff_time"), "cutoff_time"))
        for pair in _require_list(payload, "pairs", empty_status=None):
            legs = pair.get("legs", []) if isinstance(pair, dict) else []
            if not legs:
                raise OpError("invalid", "MISSING_LEGS", "At least one leg is required")
            unready = [
                {"leg": lg.get("leg"), "age_seconds": Decimal(to_utc_micros(parse_aware_datetime(lg.get("ready_time"), "ready_time")) - cutoff_us) / Decimal("1000000")}
                for lg in legs
                if to_utc_micros(parse_aware_datetime(lg.get("ready_time"), "ready_time")) >= cutoff_us
            ]
            if unready:
                withheld_pairs.append({"pair_id": pair.get("pair_id"), "unready_legs": unready})

    lookbacks_map = payload.get("lookbacks") or {}
    affected_lookbacks = sorted({lb for k in missing + unexpected + [d["key"] for d in duplicates] for lb in lookbacks_map.get(k, [])})
    has_conflict = any(d["kind"] == "conflict" for d in duplicates) or bool(feed_conflicts)
    status = "invalid" if has_conflict else ("insufficient" if missing or withheld_pairs or feed_missing else "ok")
    first_exc = (
        make_exception("DUPLICATE_CONFLICT", f"Conflicting duplicate key {duplicates[0]['key']}") if any(d["kind"] == "conflict" for d in duplicates)
        else make_exception("FEED_RECONCILIATION_CONFLICT", f"Feed reconciliation conflict: {feed_conflicts[0]}") if feed_conflicts
        else make_exception("MISSING_KEYS", f"{len(missing)} expected key(s) missing") if missing
        else make_exception("FEED_MISSING_KEYS", f"Missing feed key(s): {feed_missing}") if feed_missing
        else make_exception("CROSS_VENUE_WITHHELD", f"{len(withheld_pairs)} pair(s) withheld") if withheld_pairs
        else None
    )
    return {
        "status": status,
        "operation": "session_coverage",
        "units": {"age": "seconds"},
        "counts": {
            "expected": len(expected_keys),
            "received": len(rec_rows),
            "matched": len(matched),
            "missing": len(missing),
            "unexpected": len(unexpected),
            "excess_duplicates": excess_dups,
            "withheld_pairs": len(withheld_pairs),
            "feeds": len(feed_reconciliations),
            "feed_missing": len(feed_missing),
            "feed_conflicts": len(feed_conflicts),
        },
        "first_exception": first_exc,
        "next_owner": "DE" if status != "ok" else "QR",
        "matched_keys": matched,
        "missing_keys": missing,
        "unexpected_keys": unexpected,
        "duplicates": duplicates,
        "withheld_pairs": withheld_pairs,
        "affected_lookbacks": affected_lookbacks,
        "feed_reconciliations": feed_reconciliations,
    }


def session_coverage(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare expected vs received keys in SQLite and enforce cross-venue readiness."""
    return run_op("session_coverage", payload, _session_coverage_impl)


def _de_quality_impl(payload: dict[str, Any]) -> dict[str, Any]:
    expected_req = int(to_decimal(payload.get("expected_required"), "expected_required"))
    missing_req = int(to_decimal(payload.get("missing_required", 0), "missing_required"))
    if expected_req <= 0:
        raise OpError("undefined", "EMPTY_DENOMINATOR", "expected_required must be > 0", counts={"expected_required": expected_req})
    if missing_req < 0 or missing_req > expected_req:
        raise OpError("invalid", "INVALID_MISSING_COUNT", "missing_required must be between 0 and expected_required")
    missing_rate = Decimal(missing_req) / Decimal(expected_req)

    gap_series = payload.get("availability_series", [])
    max_gap = cur_gap = 0
    for item in gap_series:
        cur_gap = cur_gap + 1 if not item else 0
        max_gap = max(max_gap, cur_gap)

    age_sec = lag_sec = None
    stale = False
    if "event_time" in payload and "cutoff_time" in payload:
        ev_us = to_utc_micros(parse_aware_datetime(payload["event_time"], "event_time"))
        cut_us = to_utc_micros(parse_aware_datetime(payload["cutoff_time"], "cutoff_time"))
        if ev_us >= cut_us:
            raise OpError("invalid", "FUTURE_EVENT", "The event must precede the decision")
        age_sec = Decimal(cut_us - ev_us) / Decimal("1000000")
        if "receipt_time" in payload:
            rec_us = to_utc_micros(parse_aware_datetime(payload["receipt_time"], "receipt_time"))
            if rec_us < ev_us or rec_us >= cut_us:
                raise OpError("invalid", "BAD_RECEIPT", "Receipt must follow the event and precede the decision")
            lag_sec = Decimal(rec_us - ev_us) / Decimal("1000000")
        if "max_age_seconds" in payload:
            stale = age_sec > to_decimal(payload["max_age_seconds"], "max_age_seconds")

    mad_score = median = mad = None
    outlier_status = "not_checked"
    flagged = False
    if "prior_values" in payload and "value" in payload:
        priors = sorted(to_decimal(v, "prior_values") for v in _require_list(payload, "prior_values", empty_status="insufficient"))
        val = to_decimal(payload["value"], "value")
        median = _median_dec(priors)
        mad = _median_dec(sorted(abs(x - median) for x in priors))
        abs_move = abs(val - median)
        if mad == 0:
            outlier_status = "undefined"
        else:
            mad_score = Decimal("0.67449") * (val - median) / mad
            outlier_status = "ok"
            if "mad_threshold" in payload and abs(mad_score) > to_decimal(payload["mad_threshold"], "mad_threshold"):
                flagged = True
        if "abs_threshold" in payload and abs_move > to_decimal(payload["abs_threshold"], "abs_threshold"):
            flagged = True

    status = "insufficient" if (missing_req > 0 or stale) else ("undefined" if outlier_status == "undefined" and "abs_threshold" not in payload else "ok")
    first_exc = (
        make_exception("STALE_OBSERVATION", f"Observation age {age_sec}s exceeds limit") if stale
        else make_exception("MISSING_REQUIRED_KEYS", f"{missing_req} of {expected_req} required keys missing") if missing_req > 0
        else make_exception("OUTLIER_FLAGGED", "Observation flagged for verification; preserved pending check") if flagged
        else None
    )
    return {
        "status": status,
        "operation": "de_quality",
        "units": {"missing_rate": "ratio", "age_seconds": "seconds", "delivery_lag_seconds": "seconds"},
        "counts": {"expected_required": expected_req, "missing_required": missing_req, "max_consecutive_gaps": max_gap},
        "first_exception": first_exc,
        "next_owner": "DE" if status != "ok" or flagged else "QR",
        "missing_rate": missing_rate,
        "age_seconds": age_sec,
        "delivery_lag_seconds": lag_sec,
        "stale": stale,
        "median": median,
        "mad": mad,
        "mad_score": mad_score,
        "outlier_status": outlier_status,
        "flagged_for_verification": flagged,
    }


def de_quality(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute availability, freshness, consecutive gaps, and raw MAD outlier scores."""
    return run_op("de_quality", payload, _de_quality_impl)


def _values_match(exp: Any, act: Any, abs_tol: Decimal, rel_tol: Decimal) -> bool:
    if exp is None or act is None:
        return exp is None and act is None
    if isinstance(exp, bool) or isinstance(act, bool) or isinstance(exp, str) or isinstance(act, str):
        return exp == act
    d_exp, d_act = to_decimal(exp, "expected"), to_decimal(act, "actual")
    return abs(d_exp - d_act) <= max(abs_tol, rel_tol * abs(d_exp))


def _pit_regression_impl(payload: dict[str, Any]) -> dict[str, Any]:
    cutoff_us = to_utc_micros(parse_aware_datetime(payload.get("decision_time"), "decision_time"))
    warmup_req = int(to_decimal(payload.get("warmup_count", 0), "warmup_count"))
    obs_list = _require_list(payload, "observations", empty_status="insufficient")
    expected = payload.get("expected")
    if not isinstance(expected, dict):
        raise OpError("invalid", "MISSING_EXPECTED", "Field 'expected' must be a dict")

    tol = payload.get("tolerances") or {}
    abs_tol = to_decimal(tol.get("abs", 0), "tolerances.abs")
    rel_tol = to_decimal(tol.get("rel", 0), "tolerances.rel")

    selected: dict[str, tuple[int, Any]] = {}
    seen_versions = {}
    for row in obs_list:
        if not isinstance(row, dict) or "key" not in row:
            raise OpError("invalid", "INVALID_OBSERVATION", "Each observation must be a dict with 'key'")
        if row.get("is_recoverable", True) is False:
            raise OpError("insufficient", "UNRECOVERABLE_VINTAGE", f"Original vintage unrecoverable for {row['key']}")
        avail_us = to_utc_micros(parse_aware_datetime(row.get("available_time"), "available_time"))
        if avail_us < cutoff_us:
            rev = int(to_decimal(row.get("revision", 1), "revision"))
            key = str(row["key"])
            if (key, rev) in seen_versions and seen_versions[key, rev] != row.get("value"):
                raise OpError("invalid", "CONFLICT", "Conflicting versions at the same revision")
            seen_versions[key, rev] = row.get("value")
            if key not in selected or rev > selected[key][0]:
                selected[key] = (rev, row.get("value"))

    pit_values = {k: v for k, (_, v) in selected.items()}
    if len(pit_values) < warmup_req:
        raise OpError("insufficient", "WARMUP_INSUFFICIENT", f"Eligible {len(pit_values)} < warmup {warmup_req}", counts={"eligible": len(pit_values), "warmup_required": warmup_req})

    mismatches: list[dict[str, Any]] = []
    for key, exp_val in expected.items():
        pit_val = pit_values.get(key)
        if not _values_match(exp_val, pit_val, abs_tol, rel_tol):
            mismatches.append({"key": key, "expected": exp_val, "pit_selected": pit_val, "reason": "PIT_SELECTION_MISMATCH"})
    actual = payload.get("actual")
    if isinstance(actual, dict):
        for key, exp_val in expected.items():
            act_val = actual.get(key)
            if key not in actual or not _values_match(exp_val, act_val, abs_tol, rel_tol):
                mismatches.append({"key": key, "expected": exp_val, "actual": act_val, "reason": "REPLAY_LEAKAGE_OR_MISMATCH"})

    status = "invalid" if mismatches else "ok"
    return {
        "status": status,
        "operation": "pit_regression",
        "units": {"tolerances": "absolute_and_relative"},
        "counts": {"observations": len(obs_list), "eligible": len(pit_values), "mismatches": len(mismatches)},
        "first_exception": make_exception(mismatches[0]["reason"], f"Mismatch on key {mismatches[0]['key']}") if mismatches else None,
        "next_owner": "DE" if mismatches else "QR",
        "selected": pit_values,
        "mismatches": mismatches,
    }


def pit_regression(payload: dict[str, Any]) -> dict[str, Any]:
    """Verify point-in-time vintage selection and replay outputs against hand-labeled expectations."""
    return run_op("pit_regression", payload, _pit_regression_impl)


def _action_reconcile_impl(payload: dict[str, Any]) -> dict[str, Any]:
    shares = to_decimal(payload.get("initial_shares"), "initial_shares")
    price = to_decimal(payload.get("initial_price"), "initial_price")
    cash = to_decimal(payload.get("initial_cash", 0), "initial_cash")
    precision = int(to_decimal(payload.get("precision", 8), "precision"))
    quant = Decimal(1).scaleb(-precision)
    receivable = Decimal("0")
    tax_withheld = Decimal("0")
    actions = _require_list(payload, "actions", empty_status=None)

    prior_action = None
    for act in actions:
        if not isinstance(act, dict) or "type" not in act:
            raise OpError("invalid", "INVALID_ACTION", "Each action must be a dict with 'type'")
        effective = parse_aware_datetime(act.get("effective_time"), "effective_time")
        if prior_action and effective < prior_action:
            raise OpError("invalid", "ACTION_ORDER", "Supply actions in effective order")
        prior_action = effective
        atype = act["type"]
        if atype == "split":
            ratio = to_decimal(act.get("ratio"), "ratio")
            if ratio <= 0:
                raise OpError("invalid", "INVALID_SPLIT_RATIO", "Split ratio must be positive")
            shares = (shares * ratio).quantize(quant)
            price = to_decimal(act["new_price"], "new_price") if "new_price" in act else (price / ratio).quantize(quant)
        elif atype == "distribution":
            amt = to_decimal(act.get("amount_per_share"), "amount_per_share")
            tax_rate = to_decimal(act.get("tax_rate", 0), "tax_rate")
            gross = (shares * amt).quantize(quant)
            tax = (gross * tax_rate).quantize(quant)
            tax_withheld += tax
            receivable += gross - tax
            if "new_price" in act:
                price = to_decimal(act["new_price"], "new_price")
        elif atype == "payment":
            paid = to_decimal(act["payment_amount"], "payment_amount") if "payment_amount" in act else receivable
            if paid < 0 or paid > receivable:
                raise OpError("invalid", "DUPLICATE_INCOME", f"Payment {paid} exceeds receivable {receivable}")
            receivable -= paid
            cash += paid
        elif atype == "delisting":
            if not act.get("terms_matched", False):
                raise OpError("insufficient", "UNMATCHED_DELISTING", "Delisting held pending terms", counts={"actions": len(actions)})
            if act.get("cash_per_share") is None:
                raise OpError("insufficient", "MISSING_TERMS", "A cash delisting requires cash_per_share")
            receivable += shares * to_decimal(act["cash_per_share"])
            shares = price = Decimal(0)
        elif atype != "symbol_change":
            raise OpError("invalid", "UNSUPPORTED_ACTION", f"Unsupported action type: {atype!r}")

    invested = (shares * price).quantize(quant)
    total_value = invested + cash + receivable
    if "reported_total" in payload and payload["reported_total"] is not None:
        reported = to_decimal(payload["reported_total"], "reported_total")
        if reported != total_value:
            raise OpError("invalid", "RECONCILIATION_MISMATCH", f"Reported total {reported} != reconciled {total_value}", counts={"actions": len(actions)})

    return {
        "status": "ok",
        "operation": "action_reconcile",
        "units": {"precision_decimals": precision},
        "counts": {"actions": len(actions)},
        "first_exception": None,
        "next_owner": "QD",
        "shares": shares,
        "price": price,
        "invested": invested,
        "cash": cash,
        "receivable": receivable,
        "tax_withheld": tax_withheld,
        "total_value": total_value,
    }


def action_reconcile(payload: dict[str, Any]) -> dict[str, Any]:
    """Reconcile splits, distributions, payments, and delistings with Decimal arithmetic."""
    return run_op("action_reconcile", payload, _action_reconcile_impl)


def _insert_release(conn: sqlite3.Connection, table: str, rows: list[Any], schema_fields: set[str] | None) -> set[str]:
    seen_keys: set[tuple[str, str]] = set()
    all_fields: set[str] = set()
    sql_rows: list[tuple[str, str, str | None, str | None, int, str | None]] = []
    for row in rows:
        if not isinstance(row, dict) or "obs_key" not in row or "version_id" not in row:
            raise OpError("invalid", "INVALID_RELEASE_ROW", "Each release row requires 'obs_key' and 'version_id'")
        all_fields.update(row.keys())
        if schema_fields is not None and not schema_fields.issubset(row.keys()):
            raise OpError("invalid", "SCHEMA_MISMATCH", f"Row missing required schema fields in {table}")
        key = (str(row["obs_key"]), str(row["version_id"]))
        if key in seen_keys:
            raise OpError("invalid", "DUPLICATE_RELEASE_KEY", f"Duplicate key {key} in {table}")
        seen_keys.add(key)
        ready_us = to_utc_micros(parse_aware_datetime(row.get("readiness_time"), "readiness_time"))
        extras = {k: v for k, v in row.items() if k not in {"obs_key", "version_id", "value", "unit", "readiness_time"}}
        sql_rows.append((key[0], key[1], _canon_json(row.get("value")), row.get("unit"), ready_us, _canon_json(extras) if extras else None))
    conn.executemany(f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?)", sql_rows)
    return all_fields


def _release_delta_impl(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("prior_release") is None:
        raise OpError("insufficient", "MISSING_PRIOR_RELEASE", "Missing prior release prevents comparison")
    prior = _require_list(payload, "prior_release", empty_status=None)
    current = _require_list(payload, "current_release", empty_status=None)
    schema_fields = set(payload["schema_fields"]) if isinstance(payload.get("schema_fields"), list) else None

    with closing(sqlite3.connect(":memory:")) as conn:
        for tbl in ("prior_rel", "curr_rel"):
            conn.execute(f"CREATE TABLE {tbl} (obs_key TEXT, version_id TEXT, val TEXT, unit TEXT, ready_us INTEGER, extra TEXT, PRIMARY KEY(obs_key, version_id))")
        pf = _insert_release(conn, "prior_rel", prior, schema_fields)
        cf = _insert_release(conn, "curr_rel", current, schema_fields)
        if prior and current and pf != cf:
            raise OpError("invalid", "SCHEMA_INCOMPATIBLE", "Prior and current releases have incompatible field sets")

        added = conn.execute("SELECT c.obs_key, c.version_id FROM curr_rel c LEFT JOIN prior_rel p ON c.obs_key=p.obs_key AND c.version_id=p.version_id WHERE p.obs_key IS NULL").fetchall()
        removed = conn.execute("SELECT p.obs_key, p.version_id FROM prior_rel p LEFT JOIN curr_rel c ON p.obs_key=c.obs_key AND p.version_id=c.version_id WHERE c.obs_key IS NULL").fetchall()
        changed = conn.execute(
            "SELECT p.obs_key, p.version_id FROM prior_rel p INNER JOIN curr_rel c ON p.obs_key=c.obs_key AND p.version_id=c.version_id "
            "WHERE p.val IS NOT c.val OR p.unit IS NOT c.unit OR p.ready_us IS NOT c.ready_us OR p.extra IS NOT c.extra"
        ).fetchall()

        affected_decisions: list[str] = []
        for dec in payload.get("decisions", []):
            cut_us = to_utc_micros(parse_aware_datetime(dec.get("cutoff_time"), "cutoff_time"))
            # Compare every version available at the cutoff, including added or withdrawn rows.
            before = conn.execute("SELECT * FROM prior_rel WHERE ready_us < ? ORDER BY obs_key,version_id", (cut_us,)).fetchall()
            after = conn.execute("SELECT * FROM curr_rel WHERE ready_us < ? ORDER BY obs_key,version_id", (cut_us,)).fetchall()
            if before != after:
                affected_decisions.append(str(dec.get("decision_id")))

    return {
        "status": "ok",
        "operation": "release_delta",
        "units": {"readiness": "utc_micros"},
        "counts": {"prior": len(prior), "current": len(current), "added": len(added), "removed": len(removed), "changed": len(changed), "affected_decisions": len(affected_decisions)},
        "first_exception": None,
        "next_owner": "QR" if (changed or added or removed) else "DE",
        "added": [{"obs_key": k, "version_id": v} for k, v in added],
        "removed": [{"obs_key": k, "version_id": v} for k, v in removed],
        "changed": [{"obs_key": k, "version_id": v} for k, v in changed],
        "affected_decisions": affected_decisions,
    }


def release_delta(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare two data releases in SQLite using null-aware equality and decision eligibility checks."""
    return run_op("release_delta", payload, _release_delta_impl)
