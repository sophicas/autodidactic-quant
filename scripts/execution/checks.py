"""Quantitative developer execution checks: trace diff, causality, and working state."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_decimal,
)

DEFAULT_KEY_FIELDS = ("account", "instrument", "decision", "stage", "occurrence")
EXACT_FIELDS = frozenset({
    "id", "account", "instrument", "decision", "stage", "occurrence",
    "side", "quantity", "qty", "shares", "amount", "cash", "fee", "fees",
    "currency", "status", "branch",
})
TERMINAL_ORDER_STATES = frozenset({"cancelled", "filled", "rejected", "replaced"})
ACTIVE_ORDER_STATES = frozenset({"new", "acked", "partial", "pending_cancel"})


def _fail_response(operation: str, exc: ContractError, locator: str | None, next_owner: str = "QD", status: str = "invalid") -> dict[str, Any]:
    return make_response(
        status=status,
        operation=operation,
        first_exception=make_exception(exc.code, exc.message, **exc.details),
        next_owner=exc.next_owner or next_owner,
        artifact_locator=locator,
        reason=exc.message,
    )


def _require_dict_list(payload: dict[str, Any], field: str) -> list[dict[str, Any]]:
    val = payload.get(field)
    if not isinstance(val, list) or not all(isinstance(item, dict) for item in val):
        raise ContractError("INVALID_INPUT", f"Field '{field}' must be a list of objects")
    return val


def _index_trace(events: list[dict[str, Any]], key_fields: tuple[str, ...], side_label: str) -> tuple[list[tuple[Any, ...]], dict[tuple[Any, ...], tuple[int, dict[str, Any]]], dict[str, int]]:
    order: list[tuple[Any, ...]] = []
    by_key: dict[tuple[Any, ...], tuple[int, dict[str, Any]]] = {}
    stage_counts: dict[str, int] = {}
    for idx, ev in enumerate(events):
        key = tuple(ev.get(f) for f in key_fields)
        if any(part is None for part in key):
            raise ContractError("MISSING_KEY_FIELD", f"{side_label} event at index {idx} is missing required key fields {key_fields}", details={"index": idx})
        if key in by_key:
            raise ContractError("DUPLICATE_KEY", f"Duplicate business key {key} in {side_label} at index {idx}", details={"key": list(key), "index": idx})
        by_key[key] = (idx, ev)
        order.append(key)
        stage = str(ev.get("stage", "unknown"))
        stage_counts[stage] = stage_counts.get(stage, 0) + 1
    return order, by_key, stage_counts


def _compare_event_fields(
    key: tuple[Any, ...],
    b_idx: int,
    b_ev: dict[str, Any],
    c_idx: int,
    c_ev: dict[str, Any],
    required_fields: list[str],
    exact_fields: frozenset[str],
    abs_tol: Decimal,
    rel_tol: Decimal,
) -> tuple[list[dict[str, Any]], Decimal]:
    divs: list[dict[str, Any]] = []
    max_err = Decimal("0")
    all_fields = sorted(set(b_ev.keys()) | set(c_ev.keys()) | set(required_fields))
    for field in all_fields:
        in_b, in_c = field in b_ev and b_ev[field] is not None, field in c_ev and c_ev[field] is not None
        if field in required_fields and not in_b and not in_c:
            divs.append({"type": "MISSING_REQUIRED_FIELD", "key": list(key), "field": field, "baseline_locator": b_idx, "candidate_locator": c_idx, "expected": None, "observed": None})
            continue
        if in_b != in_c:
            divs.append({"type": "FIELD_PRESENCE_MISMATCH", "key": list(key), "field": field, "baseline_locator": b_idx, "candidate_locator": c_idx, "expected": b_ev.get(field), "observed": c_ev.get(field)})
            continue
        if not in_b:
            continue
        b_val, c_val = b_ev[field], c_ev[field]
        if field in exact_fields or isinstance(b_val, (str, bool)) or isinstance(c_val, (str, bool)):
            if isinstance(b_val, (int, float)) and isinstance(c_val, (int, float)) and not isinstance(b_val, bool) and not isinstance(c_val, bool):
                b_dec, c_dec = to_decimal(b_val, field), to_decimal(c_val, field)
                diff = abs(c_dec - b_dec)
                max_err = max(max_err, diff)
                if b_dec != c_dec:
                    divs.append({"type": "EXACT_FIELD_MISMATCH", "key": list(key), "field": field, "baseline_locator": b_idx, "candidate_locator": c_idx, "expected": b_val, "observed": c_val})
            elif b_val != c_val:
                divs.append({"type": "EXACT_FIELD_MISMATCH", "key": list(key), "field": field, "baseline_locator": b_idx, "candidate_locator": c_idx, "expected": b_val, "observed": c_val})
        elif isinstance(b_val, (int, float)) and isinstance(c_val, (int, float)):
            b_dec, c_dec = to_decimal(b_val, field), to_decimal(c_val, field)
            diff = abs(c_dec - b_dec)
            max_err = max(max_err, diff)
            if diff > abs_tol + rel_tol * abs(b_dec):
                divs.append({"type": "TOLERANCE_EXCEEDED", "key": list(key), "field": field, "baseline_locator": b_idx, "candidate_locator": c_idx, "expected": b_val, "observed": c_val})
        elif b_val != c_val:
            divs.append({"type": "FIELD_MISMATCH", "key": list(key), "field": field, "baseline_locator": b_idx, "candidate_locator": c_idx, "expected": b_val, "observed": c_val})
    return divs, max_err


def qd_trace_diff(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare baseline and candidate execution traces on unique business keys, order, branches, and fields."""
    if not isinstance(payload, dict):
        return _fail_response("qd_trace_diff", ContractError("INVALID_PAYLOAD", "Payload must be a dict"), None)
    locator = payload.get("artifact_locator")
    try:
        baseline = _require_dict_list(payload, "baseline")
        candidate = _require_dict_list(payload, "candidate")
        key_fields = tuple(payload.get("key_fields") or DEFAULT_KEY_FIELDS)
        required_fields = list(payload.get("required_fields") or [])
        exact_fields = frozenset(payload.get("exact_fields") or EXACT_FIELDS)
        abs_tol = to_decimal(payload.get("abs_tol", 0), "abs_tol")
        rel_tol = to_decimal(payload.get("rel_tol", 0), "rel_tol")
        b_order, b_map, b_stages = _index_trace(baseline, key_fields, "baseline")
        c_order, c_map, c_stages = _index_trace(candidate, key_fields, "candidate")
    except ContractError as exc:
        return _fail_response("qd_trace_diff", exc, locator)

    divergences: list[dict[str, Any]] = []
    missing = [k for k in b_order if k not in c_map]
    extra = [k for k in c_order if k not in b_map]
    for k in b_order:
        if k not in c_map:
            b_idx, b_ev = b_map[k]
            divergences.append({"type": "MISSING_EVENT", "key": list(k), "baseline_locator": b_idx, "candidate_locator": None, "expected": b_ev, "observed": None})
    for k in c_order:
        if k not in b_map:
            c_idx, c_ev = c_map[k]
            divergences.append({"type": "EXTRA_EVENT", "key": list(k), "baseline_locator": None, "candidate_locator": c_idx, "expected": None, "observed": c_ev})

    shared_b = [k for k in b_order if k in c_map]
    shared_c = [k for k in c_order if k in b_map]
    reordered = 0
    for pos, (bk, ck) in enumerate(zip(shared_b, shared_c)):
        if bk != ck:
            reordered += 1
            divergences.append({"type": "REORDERED_EVENT", "key": list(bk), "baseline_locator": b_map[bk][0], "candidate_locator": c_map[ck][0], "expected": list(bk), "observed": list(ck)})
            break

    max_err = Decimal("0")
    field_mismatches = 0
    for k in shared_b:
        b_idx, b_ev = b_map[k]
        c_idx, c_ev = c_map[k]
        f_divs, err = _compare_event_fields(k, b_idx, b_ev, c_idx, c_ev, required_fields, exact_fields, abs_tol, rel_tol)
        max_err = max(max_err, err)
        field_mismatches += len(f_divs)
        divergences.extend(f_divs)

    expected_branches = set(payload.get("expected_branches") or [])
    observed_branches = {str(ev["branch"]) for ev in candidate if ev.get("branch") is not None}
    uncovered = sorted(expected_branches - observed_branches)
    for br in uncovered:
        divergences.append({"type": "UNCOVERED_BRANCH", "key": [br], "baseline_locator": None, "candidate_locator": None, "expected": br, "observed": None})

    first_div = divergences[0] if divergences else None
    status = "invalid" if divergences else "ok"
    first_exc = make_exception(first_div["type"], f"Trace divergence at {first_div['key']}", **first_div) if first_div else None
    return make_response(
        status=status,
        operation="qd_trace_diff",
        units={"tolerance": "abs+rel", "numeric_discrepancy": "native"},
        counts={
            "baseline_events": len(baseline),
            "candidate_events": len(candidate),
            "missing": len(missing),
            "extra": len(extra),
            "reordered": reordered,
            "field_mismatches": field_mismatches,
            "divergences": len(divergences),
        },
        first_exception=first_exc,
        next_owner="QD" if divergences else None,
        artifact_locator=locator,
        stages={"baseline": b_stages, "candidate": c_stages},
        first_divergence=first_div,
        largest_numeric_discrepancy=max_err,
        branch_coverage={"expected": sorted(expected_branches), "observed": sorted(observed_branches), "uncovered": uncovered},
        divergences=divergences,
    )


def _resolve_cutoff(
    cutoff_dt: datetime,
    parsed_obs: list[tuple[datetime, int, dict[str, Any]]],
    staleness_sec: float | None,
) -> tuple[dict[str, Any], list[Any], datetime | None]:
    grouped: dict[tuple[str, str], tuple[tuple[int, datetime], dict[str, Any]]] = {}
    excluded: list[Any] = []
    last_usable: datetime | None = None
    for avail_dt, rev, obs in parsed_obs:
        obs_id = obs.get("id")
        if avail_dt > cutoff_dt or obs.get("is_cancelled", False):
            excluded.append(obs_id)
            continue
        if staleness_sec is not None and (cutoff_dt - avail_dt).total_seconds() > staleness_sec:
            excluded.append(obs_id)
            continue
        if last_usable is None or avail_dt > last_usable:
            last_usable = avail_dt
        gkey = (str(obs["instrument"]), str(obs["key"]))
        rank = (rev, avail_dt)
        if gkey not in grouped or rank > grouped[gkey][0]:
            grouped[gkey] = (rank, obs)
    resolved = {f"{inst}:{key}": val["value"] for (inst, key), (_, val) in sorted(grouped.items())}
    return resolved, excluded, last_usable


def qd_causality(payload: dict[str, Any]) -> dict[str, Any]:
    """Verify point-in-time causal isolation across cutoffs, revisions, training labels, and traces."""
    if not isinstance(payload, dict):
        return _fail_response("qd_causality", ContractError("INVALID_PAYLOAD", "Payload must be a dict"), None)
    locator = payload.get("artifact_locator")
    if payload.get("vintage_coverage_known") is False:
        return _fail_response("qd_causality", ContractError("UNKNOWN_VINTAGE_COVERAGE", "Vintage coverage is unknown; causality test is insufficient"), locator, next_owner="DE", status="insufficient")
    try:
        observations = _require_dict_list(payload, "observations")
        raw_cutoffs = payload.get("cutoffs")
        if not isinstance(raw_cutoffs, list) or not raw_cutoffs:
            raise ContractError("INVALID_CUTOFFS", "Field 'cutoffs' must be a non-empty list of aware timestamps")
        cutoffs = sorted(parse_aware_datetime(c, "cutoffs") for c in raw_cutoffs)
        staleness = payload.get("staleness_seconds")
        staleness_sec = float(to_decimal(staleness, "staleness_seconds")) if staleness is not None else None
        parsed_obs: list[tuple[datetime, int, dict[str, Any]]] = []
        seen_obs_ids: set[str] = set()
        for idx, obs in enumerate(observations):
            obs_id = obs.get("id")
            if not obs_id or obs.get("instrument") is None or obs.get("key") is None:
                raise ContractError("INVALID_OBSERVATION", f"Observation at {idx} requires 'id', 'instrument', 'key'")
            if str(obs_id) in seen_obs_ids:
                raise ContractError("DUPLICATE_OBSERVATION_ID", f"Duplicate observation id {obs_id!r}")
            seen_obs_ids.add(str(obs_id))
            avail_dt = parse_aware_datetime(obs.get("available_at"), f"observations[{idx}].available_at")
            rev = int(obs.get("revision", 0))
            parsed_obs.append((avail_dt, rev, obs))

        labels = _require_dict_list(payload, "training_labels") if "training_labels" in payload else []
        parsed_labels = [
            (
                str(lbl.get("id", i)),
                parse_aware_datetime(lbl.get("feature_time"), f"training_labels[{i}].feature_time"),
                parse_aware_datetime(lbl.get("label_available_at"), f"training_labels[{i}].label_available_at"),
                bool(lbl.get("used", True)),
            )
            for i, lbl in enumerate(labels)
        ]
    except (ContractError, ValueError, TypeError) as exc:
        err = exc if isinstance(exc, ContractError) else ContractError("INVALID_INPUT", str(exc))
        return _fail_response("qd_causality", err, locator)

    resolved_trace: list[dict[str, Any]] = []
    all_excluded: set[Any] = set()
    last_usable_input: datetime | None = None
    last_usable_label: datetime | None = None
    leak_violation: dict[str, Any] | None = None

    for c_dt in cutoffs:
        resolved, excluded, lu = _resolve_cutoff(c_dt, parsed_obs, staleness_sec)
        all_excluded.update(excluded)
        if lu is not None and (last_usable_input is None or lu > last_usable_input):
            last_usable_input = lu
        for lbl_id, feat_dt, lbl_avail_dt, used in parsed_labels:
            if feat_dt <= c_dt:
                if lbl_avail_dt <= c_dt:
                    if last_usable_label is None or lbl_avail_dt > last_usable_label:
                        last_usable_label = lbl_avail_dt
                elif used and leak_violation is None:
                    leak_violation = {"cutoff": c_dt.isoformat(), "label_id": lbl_id, "label_available_at": lbl_avail_dt.isoformat()}
        resolved_trace.append({"cutoff": c_dt.isoformat(), "values": resolved, "excluded_count": len(excluded)})

    baseline_trace = payload.get("baseline_trace")
    perturbed_trace = payload.get("perturbed_trace")
    first_earlier_change: dict[str, Any] | None = None
    if isinstance(baseline_trace, list) and isinstance(perturbed_trace, list):
        for b_row, p_row in zip(baseline_trace, perturbed_trace):
            if b_row != p_row:
                first_earlier_change = {"cutoff": b_row.get("cutoff"), "baseline": b_row, "perturbed": p_row}
                break

    first_exc = None
    status = "ok"
    if first_earlier_change is not None:
        status = "invalid"
        first_exc = make_exception("CAUSALITY_LEAK", "Perturbing future or late-revised inputs changed an earlier decision", **first_earlier_change)
    elif leak_violation is not None:
        status = "invalid"
        first_exc = make_exception("LABEL_LEAK", "Training label used before its availability timestamp", **leak_violation)

    return make_response(
        status=status,
        operation="qd_causality",
        units={"timestamps": "ISO-8601 aware"},
        counts={
            "cutoffs_examined": len(cutoffs),
            "observations": len(observations),
            "excluded_ids": len(all_excluded),
        },
        first_exception=first_exc,
        next_owner="QD" if status != "ok" else None,
        artifact_locator=locator,
        first_earlier_change=first_earlier_change,
        last_usable_input=last_usable_input,
        last_usable_training_label=last_usable_label,
        excluded_ids=sorted(all_excluded, key=str),
        resolved_trace=resolved_trace,
        baseline_trace=baseline_trace,
        perturbed_trace=perturbed_trace,
    )


def qd_working_state(payload: dict[str, Any]) -> dict[str, Any]:
    """Reconcile target, holdings, order chain leaves, and simulator snapshot at a single cutoff."""
    if not isinstance(payload, dict):
        return _fail_response("qd_working_state", ContractError("INVALID_PAYLOAD", "Payload must be a dict"), None)
    locator = payload.get("artifact_locator")
    try:
        cutoff_dt = parse_aware_datetime(payload.get("cutoff"), "cutoff")
        target = to_decimal(payload.get("target"), "target")
        holdings = to_decimal(payload.get("holdings"), "holdings")
        orders = _require_dict_list(payload, "orders")
        sim_filled = to_decimal(payload["simulator_filled"], "simulator_filled") if "simulator_filled" in payload and payload["simulator_filled"] is not None else None
        local_filled = to_decimal(payload["local_filled"], "local_filled") if "local_filled" in payload and payload["local_filled"] is not None else None
        sim_working = to_decimal(payload["simulator_working"], "simulator_working") if "simulator_working" in payload and payload["simulator_working"] is not None else None
    except ContractError as exc:
        return _fail_response("qd_working_state", exc, locator)

    seen_orders: dict[str, dict[str, Any]] = {}
    for idx, order in enumerate(orders):
        oid = order.get("order_id")
        if not isinstance(oid, str) or not oid:
            return _fail_response("qd_working_state", ContractError("INVALID_ORDER_ID", f"Order at {idx} missing 'order_id'"), locator)
        if oid in seen_orders:
            return _fail_response("qd_working_state", ContractError("DUPLICATE_ORDER_ID", f"Duplicate order_id {oid!r}"), locator)
        try:
            ts = parse_aware_datetime(order.get("timestamp"), f"orders[{idx}].timestamp")
            if ts > cutoff_dt:
                return _fail_response("qd_working_state", ContractError("FUTURE_ORDER_EVENT", f"Order {oid!r} timestamp {ts.isoformat()} exceeds cutoff"), locator)
            qty = to_decimal(order.get("quantity"), f"orders[{idx}].quantity")
            filled = to_decimal(order.get("filled_qty", 0), f"orders[{idx}].filled_qty")
        except ContractError as exc:
            return _fail_response("qd_working_state", exc, locator)
        if qty < 0 or filled < 0 or filled > qty:
            return _fail_response("qd_working_state", ContractError("INVALID_ORDER_QTY", f"Order {oid!r} has invalid quantity/filled_qty"), locator)
        seen_orders[oid] = order

    buy_leaves = Decimal("0")
    sell_leaves = Decimal("0")
    unresolved_ids: list[str] = []
    ambiguous_replacements: list[str] = []
    for oid, order in seen_orders.items():
        status_str = str(order.get("status", "")).lower()
        side = str(order.get("side", "")).lower()
        if side not in {"buy", "sell"}:
            return _fail_response("qd_working_state", ContractError("INVALID_SIDE", f"Order {oid!r} has invalid side {side!r}"), locator)
        if status_str not in TERMINAL_ORDER_STATES and status_str not in ACTIVE_ORDER_STATES:
            return _fail_response("qd_working_state", ContractError("UNKNOWN_ORDER_STATE", f"Order {oid!r} has unknown status {status_str!r}"), locator)
        rep = order.get("replaced_by")
        if rep is not None and (str(rep) not in seen_orders or str(rep) == oid):
            ambiguous_replacements.append(oid)
        if status_str in ACTIVE_ORDER_STATES:
            leaves = to_decimal(order["quantity"], "quantity") - to_decimal(order.get("filled_qty", 0), "filled_qty")
            if side == "buy":
                buy_leaves += leaves
            else:
                sell_leaves += leaves
            if status_str in {"new", "pending_cancel"}:
                unresolved_ids.append(oid)

    signed_working = buy_leaves - sell_leaves
    residual = target - holdings - signed_working
    state_gap = bool(payload.get("state_gap", False))
    fill_mismatch = sim_filled is not None and local_filled is not None and sim_filled != local_filled
    working_mismatch = sim_working is not None and sim_working != signed_working

    first_exc = None
    out_status = "ok"
    if state_gap:
        out_status = "invalid"
        first_exc = make_exception("STATE_GAP", "State gap blocks actionable working-state verification")
    elif ambiguous_replacements:
        out_status = "invalid"
        first_exc = make_exception("AMBIGUOUS_REPLACEMENT", "Ambiguous order replacement chain", order_ids=ambiguous_replacements)
    elif fill_mismatch:
        out_status = "invalid"
        first_exc = make_exception("FILL_COUNT_MISMATCH", f"Local filled {local_filled} != simulator filled {sim_filled}", missing_fills=abs(sim_filled - local_filled))
    elif working_mismatch:
        out_status = "invalid"
        first_exc = make_exception("WORKING_QTY_MISMATCH", f"Order chain working {signed_working} != simulator working {sim_working}")

    return make_response(
        status=out_status,
        operation="qd_working_state",
        units={"quantities": "signed_shares"},
        counts={"orders": len(orders), "unresolved": len(unresolved_ids)},
        first_exception=first_exc,
        next_owner="QD" if out_status != "ok" else None,
        artifact_locator=locator,
        buy_leaves=buy_leaves,
        sell_leaves=sell_leaves,
        signed_working=signed_working,
        residual=residual,
        unresolved_ids=unresolved_ids,
        possible_exposure={
            "net_with_working": holdings + signed_working,
            "max_long": holdings + buy_leaves,
            "max_short": holdings - sell_leaves,
        },
        authorizes_action=False,
    )
