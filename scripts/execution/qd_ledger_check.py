"""QD · qd_ledger_check: exact Decimal ledger reconstruction and verification."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from scripts.core.contracts import (
    ContractError,
    decimal_to_json,
    ledger_policy,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_decimal,
)


def _balance(value: Decimal) -> int | float | str:
    """Keep the exact decimal text if a JSON number would change the balance."""
    encoded = decimal_to_json(value)
    return encoded if Decimal(str(encoded)) == value else str(value)


def qd_ledger_check(payload: dict[str, Any]) -> dict[str, Any]:
    """Replay executions, fees, and cash flows with exact Decimal arithmetic."""
    locator = payload.get("artifact_locator") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_INPUT", "Input payload must be a JSON object", next_owner="QD")

        if "opening_cash" not in payload:
            raise ContractError("MISSING_FIELD", "Field 'opening_cash' is required", next_owner="QD")
        executions = payload.get("executions")
        if not isinstance(executions, list):
            raise ContractError("MISSING_FIELD", "Field 'executions' must be a list", next_owner="QD")

        opening_cash = to_decimal(payload["opening_cash"], "opening_cash")
        opening_holdings = to_decimal(payload.get("opening_holdings", 0), "opening_holdings")
        currency = str(payload.get("currency", "USD"))
        fee_rate = to_decimal(payload.get("fee_rate", "0.0005"), "fee_rate")
        allow_short, allow_negative_cash = ledger_policy(payload, opening_cash, opening_holdings)

        cash_flows = payload.get("cash_flows") or []
        if not isinstance(cash_flows, list):
            raise ContractError("INVALID_CASH_FLOWS", "Field 'cash_flows' must be a list", next_owner="QD")

        expected_parent = payload.get("expected_parent")
        valid_parent_ids = set(str(x) for x in payload["expected_parent_ids"]) if isinstance(payload.get("expected_parent_ids"), list) else None

        # Merge executions and cash flows chronologically (executions first on tie)
        timeline: list[tuple[Any, int, int, str, dict[str, Any]]] = []
        for idx, ex in enumerate(executions):
            if not isinstance(ex, dict):
                raise ContractError("INVALID_EXECUTION", f"Execution at index {idx} must be an object", next_owner="QD")
            ts_dt = parse_aware_datetime(ex.get("timestamp"), f"executions[{idx}].timestamp")
            timeline.append((ts_dt, 0, idx, "execution", ex))
        for idx, cf in enumerate(cash_flows):
            if not isinstance(cf, dict):
                raise ContractError("INVALID_CASH_FLOW", f"Cash flow at index {idx} must be an object", next_owner="QD")
            ts_dt = parse_aware_datetime(cf.get("timestamp"), f"cash_flows[{idx}].timestamp")
            timeline.append((ts_dt, 1, idx, "cash_flow", cf))
        timeline.sort(key=lambda item: (item[0], item[1], item[2]))

        cash = opening_cash
        holdings = opening_holdings
        total_fees = Decimal("0")
        executed_notional = Decimal("0")
        if len({str(e.get("instrument","DEFAULT")) for e in executions}) > 1:
            raise ContractError("MIXED_INSTRUMENTS", "One instrument per ledger is supported")
        seen_execs: dict[str, tuple[Any, ...]] = {}
        seen_flows: set[str] = set()
        events_out: list[dict[str, Any]] = []
        deduplicated_count = 0

        for ts_dt, _, idx, kind, rec in timeline:
            if kind == "execution":
                exec_id = rec.get("execution_id")
                if not exec_id:
                    raise ContractError("MISSING_EXECUTION_ID", f"Execution at index {idx} lacks execution_id", next_owner="QD")
                exec_id = str(exec_id)

                if rec.get("is_stale_parent", False):
                    exc = make_exception("STALE_PARENT", f"Execution '{exec_id}' carries stale parent flag", execution_id=exec_id)
                    return make_response(
                        status="invalid",
                        operation="qd_ledger_check",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "posted": len(events_out)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )

                parent_id = rec.get("parent_id")
                if valid_parent_ids is not None and (parent_id is None or str(parent_id) not in valid_parent_ids):
                    exc = make_exception(
                        "STALE_PARENT",
                        f"Execution '{exec_id}' references unknown or stale parent '{parent_id}'",
                        execution_id=exec_id,
                        parent_id=parent_id,
                    )
                    return make_response(
                        status="invalid",
                        operation="qd_ledger_check",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "posted": len(events_out)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )
                if isinstance(expected_parent, dict):
                    if expected_parent.get("parent_version") is not None and rec.get("parent_version") != expected_parent.get("parent_version"):
                        exc = make_exception(
                            "STALE_PARENT",
                            f"Execution '{exec_id}' has stale parent version '{rec.get('parent_version')}'",
                            execution_id=exec_id,
                            parent_version=rec.get("parent_version"),
                        )
                        return make_response(
                            status="invalid",
                            operation="qd_ledger_check",
                            units={"currency": currency, "quantity": "shares"},
                            counts={"executions": len(executions), "posted": len(events_out)},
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
                            f"Execution '{exec_id}' at {ts_dt.isoformat()} is not strictly after decision {dec_dt.isoformat()}",
                            execution_id=exec_id,
                        )
                        return make_response(
                            status="invalid",
                            operation="qd_ledger_check",
                            units={"currency": currency, "quantity": "shares"},
                            counts={"executions": len(executions), "posted": len(events_out)},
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
                fee = to_decimal(rec["fee"], f"executions[{idx}].fee") if rec.get("fee") is not None else notional * fee_rate
                instrument = str(rec.get("instrument", "DEFAULT"))

                sig = (qty, price, fee, instrument, ts_dt)
                if exec_id in seen_execs:
                    if bool(rec.get("is_retransmission", False)) and seen_execs[exec_id] == sig:
                        deduplicated_count += 1
                        continue
                    code = "CONFLICTING_DUPLICATE_EXECUTION" if seen_execs[exec_id] != sig else "DUPLICATE_EXECUTION"
                    exc = make_exception(
                        code,
                        f"Duplicate execution_id '{exec_id}' detected",
                        execution_id=exec_id,
                    )
                    return make_response(
                        status="invalid",
                        operation="qd_ledger_check",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "posted": len(events_out), "duplicates": 1},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )
                seen_execs[exec_id] = sig

                cash_delta = -(qty * price) - fee
                new_cash = cash + cash_delta
                new_holdings = holdings + qty

                if not allow_negative_cash and new_cash < 0:
                    exc = make_exception(
                        "UNAFFORDABLE_ENTRY",
                        f"Execution '{exec_id}' causes negative cash ({new_cash} {currency})",
                        execution_id=exec_id,
                        cash_before=cash,
                        cash_required=-(cash_delta),
                        cash_after=new_cash,
                    )
                    return make_response(
                        status="invalid",
                        operation="qd_ledger_check",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "posted": len(events_out)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )

                if not allow_short and new_holdings < 0:
                    exc = make_exception(
                        "SHORT_NOT_PERMITTED",
                        f"Execution '{exec_id}' causes short position ({new_holdings} shares)",
                        execution_id=exec_id,
                        holdings_after=new_holdings,
                    )
                    return make_response(
                        status="invalid",
                        operation="qd_ledger_check",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "posted": len(events_out)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )

                cash = new_cash
                holdings = new_holdings
                total_fees += fee
                executed_notional += notional
                events_out.append(
                    {
                        "event_type": "execution",
                        "execution_id": exec_id,
                        "parent_id": parent_id,
                        "instrument": instrument,
                        "timestamp": ts_dt.isoformat(),
                        "signed_quantity": qty,
                        "price": price,
                        "notional": notional,
                        "fee": fee,
                        "cash_delta": cash_delta,
                        "cash_after": cash,
                        "holdings_after": holdings,
                    }
                )
            else:
                flow_id = str(rec.get("flow_id") or f"CF{idx + 1}")
                if flow_id in seen_flows:
                    exc = make_exception("DUPLICATE_CASH_FLOW", f"Duplicate flow_id '{flow_id}'", flow_id=flow_id)
                    return make_response(
                        status="invalid",
                        operation="qd_ledger_check",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "posted": len(events_out)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                    )
                seen_flows.add(flow_id)
                amount = to_decimal(rec.get("amount"), f"cash_flows[{idx}].amount")
                cash += amount
                if not allow_negative_cash and cash < 0:
                    raise ContractError("NEGATIVE_CASH_FLOW_BALANCE", f"Cash flow '{flow_id}' drives cash negative",
                                        details={"flow_id": flow_id, "cash_after": cash})
                events_out.append(
                    {
                        "event_type": "cash_flow",
                        "flow_id": flow_id,
                        "timestamp": ts_dt.isoformat(),
                        "amount": amount,
                        "cash_after": cash,
                        "holdings_after": holdings,
                    }
                )

        # Build mark-to-market valuation grid if marks supplied
        valuations: list[dict[str, Any]] = []
        marks = payload.get("marks")
        if isinstance(marks, list):
            parsed_marks: list[tuple[Any, int, dict[str, Any]]] = []
            for m_idx, mk in enumerate(marks):
                if not isinstance(mk, dict):
                    raise ContractError("INVALID_MARK", f"Mark at index {m_idx} must be an object", next_owner="DE")
                m_dt = parse_aware_datetime(mk.get("timestamp"), f"marks[{m_idx}].timestamp")
                parsed_marks.append((m_dt, m_idx, mk))
            parsed_marks.sort(key=lambda x: (x[0], x[1]))

            ev_idx = 0
            cur_cash = opening_cash
            cur_hold = opening_holdings
            for m_dt, _, mk in parsed_marks:
                while ev_idx < len(events_out):
                    ev_dt = parse_aware_datetime(events_out[ev_idx]["timestamp"], "event.timestamp")
                    if ev_dt <= m_dt:
                        cur_cash = events_out[ev_idx]["cash_after"]
                        cur_hold = events_out[ev_idx]["holdings_after"]
                        ev_idx += 1
                    else:
                        break
                is_missing = bool(mk.get("is_missing", False)) or mk.get("price") is None
                if is_missing:
                    valuations.append(
                        {
                            "timestamp": m_dt.isoformat(),
                            "session_id": mk.get("session_id"),
                            "is_missing": True,
                            "equity": None,
                        }
                    )
                else:
                    m_price = to_decimal(mk["price"], "marks.price")
                    equity = cur_cash + cur_hold * m_price
                    valuations.append(
                        {
                            "timestamp": m_dt.isoformat(),
                            "session_id": mk.get("session_id"),
                            "mark_price": m_price,
                            "cash": cur_cash,
                            "holdings": cur_hold,
                            "equity": equity,
                            "external_flow": to_decimal(mk.get("external_flow", 0), "marks.external_flow"),
                            "flow_timing": str(mk.get("flow_timing", "end")),
                            "is_missing": False,
                            "is_stale": bool(mk.get("is_stale", False)),
                        }
                    )

        # Optional comparison against simulator_balances
        sim_bal = payload.get("simulator_balances")
        if isinstance(sim_bal, dict):
            if sim_bal.get("cash") is not None:
                sim_cash = to_decimal(sim_bal["cash"], "simulator_balances.cash")
                if sim_cash != cash:
                    exc = make_exception(
                        "LEDGER_MISMATCH",
                        f"Cash mismatch vs simulator: expected {cash}, simulator {sim_cash}",
                        field="cash",
                        expected=cash,
                        observed=sim_cash,
                    )
                    return make_response(
                        status="invalid",
                        operation="qd_ledger_check",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "posted": len(events_out)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                        ending_cash=cash,
                        ending_holdings=holdings,
                        total_fees=total_fees,
                        executed_notional=executed_notional,
                        events=events_out,
                    )
            if sim_bal.get("holdings") is not None:
                sim_hold = to_decimal(sim_bal["holdings"], "simulator_balances.holdings")
                if sim_hold != holdings:
                    exc = make_exception(
                        "LEDGER_MISMATCH",
                        f"Holdings mismatch vs simulator: expected {holdings}, simulator {sim_hold}",
                        field="holdings",
                        expected=holdings,
                        observed=sim_hold,
                    )
                    return make_response(
                        status="invalid",
                        operation="qd_ledger_check",
                        units={"currency": currency, "quantity": "shares"},
                        counts={"executions": len(executions), "posted": len(events_out)},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                        ending_cash=cash,
                        ending_holdings=holdings,
                        total_fees=total_fees,
                        executed_notional=executed_notional,
                        events=events_out,
                    )

        if holdings and payload.get("terminal_mark_price") is None:
            return make_response(operation="qd_ledger_check", status="insufficient",
                                 next_owner="QD", reason="Open positions require a terminal price")
        if payload.get("terminal_mark_price") is not None and to_decimal(payload["terminal_mark_price"]) <= 0:
            raise ContractError("INVALID_MARK", "The terminal price must be positive")
        ending_equity = cash
        if payload.get("terminal_mark_price") is not None:
            term_p = to_decimal(payload["terminal_mark_price"], "terminal_mark_price")
            ending_equity = cash + holdings * term_p


        return make_response(
            status="ok",
            operation="qd_ledger_check",
            units={"currency": currency, "quantity": "shares", "fee_rate": "decimal"},
            counts={
                "executions": len(executions),
                "posted": len(events_out),
                "deduplicated": deduplicated_count,
                "valuations": len(valuations),
            },
            first_exception=None,
            next_owner="MV",
            artifact_locator=locator,
            reason="Ledger reconstructed cleanly",
            currency=currency,
            opening_cash=_balance(opening_cash),
            opening_holdings=_balance(opening_holdings),
            ending_cash=_balance(cash),
            ending_holdings=_balance(holdings),
            ending_equity=_balance(ending_equity),
            total_fees=total_fees,
            executed_notional=executed_notional,
            events=events_out,
            valuations=valuations,
        )
    except ContractError as exc:
        return make_response(
            status="invalid",
            operation="qd_ledger_check",
            counts={},
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner or "QD",
            artifact_locator=locator,
            reason=exc.message,
        )
