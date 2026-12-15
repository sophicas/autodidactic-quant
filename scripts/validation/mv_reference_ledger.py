"""MV · mv_reference_ledger: independent ledger verification (no QD dependencies)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from scripts.core.contracts import (
    ContractError,
    ledger_policy,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_decimal,
)


def mv_reference_ledger(payload: dict[str, Any]) -> dict[str, Any]:
    """Independently reconstruct reference balances from raw events and verify any candidate QD ledger."""
    locator = payload.get("artifact_locator") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_INPUT", "Input payload must be a JSON object", next_owner="MV")

        if "opening_cash" not in payload:
            raise ContractError("MISSING_FIELD", "Field 'opening_cash' is required", next_owner="MV")
        executions = payload.get("executions")
        if not isinstance(executions, list):
            raise ContractError("MISSING_FIELD", "Field 'executions' must be a list", next_owner="MV")

        opening_cash = to_decimal(payload["opening_cash"], "opening_cash")
        opening_holdings = to_decimal(payload.get("opening_holdings", 0), "opening_holdings")
        currency = str(payload.get("currency", "USD"))
        has_explicit_fee_rate = "fee_rate" in payload and payload["fee_rate"] is not None
        fee_rate = to_decimal(payload.get("fee_rate", "0.0005"), "fee_rate")
        tolerance = to_decimal(payload.get("tolerance", 0), "tolerance")
        allow_short, allow_negative_cash = ledger_policy(payload, opening_cash, opening_holdings)
        expected_parent = payload.get("expected_parent")

        cash_flows = payload.get("cash_flows") or []
        if not isinstance(cash_flows, list):
            raise ContractError("INVALID_CASH_FLOWS", "Field 'cash_flows' must be a list", next_owner="MV")

        # Chronological merge independent of any QD ledger structure
        timeline: list[tuple[Any, int, int, str, dict[str, Any]]] = []
        for idx, ex in enumerate(executions):
            if not isinstance(ex, dict):
                raise ContractError("INVALID_EXECUTION", f"Execution at index {idx} must be an object", next_owner="MV")
            ts_dt = parse_aware_datetime(ex.get("timestamp"), f"executions[{idx}].timestamp")
            timeline.append((ts_dt, 0, idx, "execution", ex))
        for idx, cf in enumerate(cash_flows):
            if not isinstance(cf, dict):
                raise ContractError("INVALID_CASH_FLOW", f"Cash flow at index {idx} must be an object", next_owner="MV")
            ts_dt = parse_aware_datetime(cf.get("timestamp"), f"cash_flows[{idx}].timestamp")
            timeline.append((ts_dt, 1, idx, "cash_flow", cf))
        timeline.sort(key=lambda x: (x[0], x[1], x[2]))

        ref_cash = opening_cash
        ref_holdings = opening_holdings
        ref_fees = Decimal("0")
        ref_notional = Decimal("0")
        if len({str(e.get("instrument","DEFAULT")) for e in executions}) > 1:
            raise ContractError("MIXED_INSTRUMENTS", "One instrument per ledger is supported")
        seen_execs: dict[str, tuple[Any, ...]] = {}
        seen_flows: set[str] = set()
        expected_events: list[dict[str, Any]] = []

        for ts_dt, _, idx, kind, rec in timeline:
            if kind == "execution":
                exec_id = rec.get("execution_id")
                if not exec_id:
                    raise ContractError("MISSING_EXECUTION_ID", f"Execution at index {idx} lacks execution_id", next_owner="QD")
                exec_id = str(exec_id)

                if rec.get("is_stale_parent", False) or (
                    isinstance(expected_parent, dict)
                    and expected_parent.get("parent_version") is not None
                    and rec.get("parent_version") != expected_parent.get("parent_version")
                ):
                    exc = make_exception("STALE_PARENT", f"Execution '{exec_id}' references stale parent", execution_id=exec_id)
                    return make_response(
                        status="invalid",
                        operation="mv_reference_ledger",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "verified_events": len(expected_events)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )

                if rec.get("decision_time") is not None:
                    dec_dt = parse_aware_datetime(rec["decision_time"], f"executions[{idx}].decision_time")
                    if ts_dt <= dec_dt:
                        exc = make_exception(
                            "SAME_CLOSE_FILL",
                            f"Execution '{exec_id}' at {ts_dt.isoformat()} violates causality vs decision {dec_dt.isoformat()}",
                            execution_id=exec_id,
                        )
                        return make_response(
                            status="invalid",
                            operation="mv_reference_ledger",
                            units={"currency": currency, "quantity": "shares"},
                            counts={"executions": len(executions), "verified_events": len(expected_events)},
                            first_exception=exc,
                            next_owner="QD",
                            artifact_locator=locator,
                            reason=exc["message"],
                        )

                qty = to_decimal(rec.get("signed_quantity"), f"executions[{idx}].signed_quantity")
                price = to_decimal(rec.get("price"), f"executions[{idx}].price")
                if price <= 0:
                    raise ContractError("INVALID_PRICE", f"Execution '{exec_id}' has non-positive price {price}", next_owner="QD")

                notional = abs(qty) * price
                expected_fee = notional * fee_rate
                if rec.get("fee") is not None:
                    rep_fee = to_decimal(rec["fee"], f"executions[{idx}].fee")
                    if has_explicit_fee_rate and abs(rep_fee - expected_fee) > tolerance:
                        exc = make_exception(
                            "FEE_MISMATCH",
                            f"Execution '{exec_id}' fee {rep_fee} disagrees with {fee_rate} rate ({expected_fee})",
                            execution_id=exec_id,
                            expected=expected_fee,
                            observed=rep_fee,
                        )
                        return make_response(
                            status="invalid",
                            operation="mv_reference_ledger",
                            units={"currency": currency, "quantity": "shares"},
                            counts={"executions": len(executions), "verified_events": len(expected_events)},
                            first_exception=exc,
                            next_owner="QD",
                            artifact_locator=locator,
                            reason=exc["message"],
                        )
                    fee = rep_fee
                else:
                    fee = expected_fee

                instrument = str(rec.get("instrument", "DEFAULT"))
                sig = (qty, price, fee, instrument, ts_dt)
                if exec_id in seen_execs:
                    if bool(rec.get("is_retransmission", False)) and seen_execs[exec_id] == sig:
                        continue
                    code = "CONFLICTING_DUPLICATE_EXECUTION" if seen_execs[exec_id] != sig else "DUPLICATE_EXECUTION"
                    exc = make_exception(code, f"Duplicate execution_id '{exec_id}'", execution_id=exec_id)
                    return make_response(
                        status="invalid",
                        operation="mv_reference_ledger",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "verified_events": len(expected_events)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )
                seen_execs[exec_id] = sig

                new_cash = ref_cash - (qty * price) - fee
                new_holdings = ref_holdings + qty

                if not allow_negative_cash and new_cash < 0:
                    exc = make_exception(
                        "UNAFFORDABLE_ENTRY",
                        f"Execution '{exec_id}' drives cash negative ({new_cash} {currency})",
                        execution_id=exec_id,
                        cash_after=new_cash,
                    )
                    return make_response(
                        status="invalid",
                        operation="mv_reference_ledger",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "verified_events": len(expected_events)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )

                if not allow_short and new_holdings < 0:
                    exc = make_exception(
                        "SHORT_NOT_PERMITTED",
                        f"Execution '{exec_id}' drives holdings negative ({new_holdings})",
                        execution_id=exec_id,
                        holdings_after=new_holdings,
                    )
                    return make_response(
                        status="invalid",
                        operation="mv_reference_ledger",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "verified_events": len(expected_events)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )

                ref_cash = new_cash
                ref_holdings = new_holdings
                ref_fees += fee
                ref_notional += notional
                expected_events.append(
                    {
                        "event_type": "execution",
                        "event_id": exec_id,
                        "timestamp": ts_dt.isoformat(),
                        "instrument": instrument,
                        "signed_quantity": qty,
                        "price": price,
                        "fee": fee,
                        "cash_after": ref_cash,
                        "holdings_after": ref_holdings,
                    }
                )
            else:
                flow_id = str(rec.get("flow_id") or f"CF{idx + 1}")
                if flow_id in seen_flows:
                    exc = make_exception("DUPLICATE_CASH_FLOW", f"Duplicate flow_id '{flow_id}'", flow_id=flow_id)
                    return make_response(
                        status="invalid",
                        operation="mv_reference_ledger",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "verified_events": len(expected_events)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )
                seen_flows.add(flow_id)
                amount = to_decimal(rec.get("amount"), f"cash_flows[{idx}].amount")
                ref_cash += amount
                if not allow_negative_cash and ref_cash < 0:
                    raise ContractError("NEGATIVE_CASH_FLOW_BALANCE", f"Cash flow '{flow_id}' drives cash negative",
                                        next_owner="QD", details={"flow_id": flow_id, "cash_after": ref_cash})
                expected_events.append(
                    {
                        "event_type": "cash_flow",
                        "event_id": flow_id,
                        "timestamp": ts_dt.isoformat(),
                        "amount": amount,
                        "cash_after": ref_cash,
                        "holdings_after": ref_holdings,
                    }
                )

        if ref_holdings and payload.get("mark_price") is None:
            return make_response(operation="mv_reference_ledger", status="insufficient",
                                 next_owner="QD", reason="Open positions require a terminal price")
        if payload.get("mark_price") is not None and to_decimal(payload["mark_price"]) <= 0:
            raise ContractError("INVALID_MARK", "The terminal price must be positive")
        ref_equity = ref_cash
        if payload.get("mark_price") is not None:
            mark_p = to_decimal(payload["mark_price"], "mark_price")
            ref_equity = ref_cash + ref_holdings * mark_p

        # Independent comparison against candidate qd_ledger
        qd_ledger = payload.get("qd_ledger")
        divergences: list[dict[str, Any]] = []
        first_divergence: dict[str, Any] | None = None

        required = ("ending_cash", "ending_holdings", "total_fees", "ending_equity")
        if not isinstance(qd_ledger, dict) or not isinstance(qd_ledger.get("events"), list) or any(qd_ledger.get(k) is None for k in required):
            raise ContractError("INCOMPLETE_LEDGER", "Verification requires the candidate event list and all balances")
        if qd_ledger.get("status", "ok") != "ok" or tolerance < 0:
            raise ContractError("INVALID_LEDGER", "Check the submitted ledger and comparison tolerance")
        for key, original in (("opening_cash", opening_cash), ("opening_holdings", opening_holdings)):
            if key in qd_ledger and to_decimal(qd_ledger[key], key) != original:
                raise ContractError("CANDIDATE_OPENING_MISMATCH", f"Submitted {key} differs from the opening record",
                                    next_owner="QD")
        for key, flag in (("allow_short", allow_short), ("allow_negative_cash", allow_negative_cash)):
            if key in qd_ledger and qd_ledger[key] is not flag:
                raise ContractError("CANDIDATE_POLICY_MISMATCH", f"Submitted {key} differs from the declared policy",
                                    next_owner="QD")

        def check_balance(field: str, value: Decimal) -> None:
            # An arithmetic tolerance cannot waive the agreed sign restrictions.
            if value < 0 and ((field in {"cash_after", "ending_cash"} and not allow_negative_cash)
                              or (field in {"holdings_after", "ending_holdings"} and not allow_short)):
                raise ContractError("CANDIDATE_POLICY_BREACH", f"Submitted {field} violates the ledger policy",
                                    next_owner="QD")

        if isinstance(qd_ledger, dict):
            qd_events = qd_ledger.get("events")
            if isinstance(qd_events, list):
                min_len = min(len(expected_events), len(qd_events))
                for i in range(min_len):
                    exp_ev = expected_events[i]
                    obs_ev = qd_events[i] if isinstance(qd_events[i], dict) else {}
                    obs_id = str(obs_ev.get("execution_id") or obs_ev.get("flow_id") or obs_ev.get("event_id") or "")
                    if (obs_ev.get("event_type") != exp_ev["event_type"]
                            or obs_ev.get("instrument") != exp_ev.get("instrument")
                            or parse_aware_datetime(obs_ev.get("timestamp")) != parse_aware_datetime(exp_ev["timestamp"])
                            or any(obs_ev.get(k) is None for k in exp_ev if k != "event_id")):
                        raise ContractError("LEDGER_MISMATCH", "Missing field, changed event type, instrument or time")
                    if obs_id != exp_ev["event_id"]:
                        div = {
                            "index": i,
                            "event_id": exp_ev["event_id"],
                            "field": "event_id",
                            "expected": exp_ev["event_id"],
                            "observed": obs_id,
                        }
                        divergences.append(div)
                        if first_divergence is None:
                            first_divergence = div
                        break

                    for fld in ("signed_quantity", "price", "fee", "amount", "cash_after", "holdings_after"):
                        if fld in exp_ev and obs_ev.get(fld) is not None:
                            obs_val = to_decimal(obs_ev[fld], f"qd_ledger.events[{i}].{fld}")
                            check_balance(fld, obs_val)
                            if abs(obs_val - exp_ev[fld]) > tolerance:
                                div = {
                                    "index": i,
                                    "event_id": exp_ev["event_id"],
                                    "field": fld,
                                    "expected": exp_ev[fld],
                                    "observed": obs_val,
                                }
                                divergences.append(div)
                                if first_divergence is None:
                                    first_divergence = div

                if len(expected_events) != len(qd_events) and first_divergence is None:
                    div = {
                        "index": min_len,
                        "event_id": expected_events[min_len]["event_id"] if len(expected_events) > min_len else None,
                        "field": "event_count",
                        "expected": len(expected_events),
                        "observed": len(qd_events),
                    }
                    divergences.append(div)
                    first_divergence = div

            for field, expected_val in (("ending_cash", ref_cash), ("ending_holdings", ref_holdings),
                                        ("total_fees", ref_fees), ("ending_equity", ref_equity)):
                observed = to_decimal(qd_ledger[field], f"qd_ledger.{field}")
                check_balance(field, observed)
                alias = field.removeprefix("ending_")
                if alias != field and alias in qd_ledger and to_decimal(qd_ledger[alias], alias) != observed:
                    raise ContractError("LEDGER_MISMATCH", f"Conflicting {field} and {alias}", next_owner="QD")
                if abs(observed - expected_val) > tolerance:
                    div = {"event_id": "SUMMARY", "field": field, "expected": expected_val, "observed": observed}
                    divergences.append(div)
                    if first_divergence is None:
                        first_divergence = div

        if first_divergence is not None:
            exc = make_exception(
                "LEDGER_MISMATCH",
                (
                    f"Independent ledger mismatch on {first_divergence.get('event_id')} "
                    f"field '{first_divergence['field']}': expected {first_divergence['expected']}, "
                    f"observed {first_divergence['observed']}"
                ),
                **first_divergence,
            )
            return make_response(
                status="invalid",
                operation="mv_reference_ledger",
                units={"currency": currency, "quantity": "shares", "fee_rate": "decimal"},
                counts={
                    "executions": len(executions),
                    "verified_events": len(expected_events),
                    "divergences": len(divergences),
                },
                first_exception=exc,
                next_owner="QD",
                artifact_locator=locator,
                reason=exc["message"],
                expected_holdings=ref_holdings,
                expected_cash=ref_cash,
                expected_total_fees=ref_fees,
                expected_executed_notional=ref_notional,
                expected_equity=ref_equity,
                first_divergence=first_divergence,
                divergences=divergences,
                expected_events=expected_events,
            )

        return make_response(
            status="ok",
            operation="mv_reference_ledger",
            units={"currency": currency, "quantity": "shares", "fee_rate": "decimal"},
            counts={
                "executions": len(executions),
                "verified_events": len(expected_events),
                "divergences": 0,
            },
            first_exception=None,
            next_owner="MV",
            artifact_locator=locator,
            reason="Independent reference ledger matches candidate state",
            expected_holdings=ref_holdings,
            expected_cash=ref_cash,
            expected_total_fees=ref_fees,
            expected_executed_notional=ref_notional,
            expected_equity=ref_equity,
            expected_events=expected_events,
        )
    except ContractError as exc:
        return make_response(
            status="invalid",
            operation="mv_reference_ledger",
            counts={},
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner or "MV",
            artifact_locator=locator,
            reason=exc.message,
        )
