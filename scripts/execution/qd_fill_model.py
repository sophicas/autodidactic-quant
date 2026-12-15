"""QD · qd_fill_model: simulated fills after decision cutoff and latency."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_DOWN
from heapq import heapify, heappop
from operator import itemgetter
from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_decimal,
)


def _round_down_lot(qty: Decimal, lot_size: Decimal) -> Decimal:
    """Round signed quantity toward zero to whole multiples of lot_size."""
    sign = Decimal("1") if qty >= 0 else Decimal("-1")
    abs_qty = abs(qty)
    lots = (abs_qty / lot_size).to_integral_value(rounding=ROUND_DOWN)
    return sign * lots * lot_size


def _event_id(event: dict[str, Any], index: int) -> str:
    return str(event.get("event_id") or f"EV{index + 1}")


def _index_events(
    events: list, decision: datetime, arrival: datetime, target: str | None
) -> tuple[list[tuple[datetime, int, dict[str, Any]]], list[dict[str, Any]], datetime | None]:
    """Index eligible events and initial rejections separately, preserving ties within each."""
    early_target: datetime | None = None
    eligible = []
    rejected = []
    last_timestamp = None
    dt = None
    for idx, event in enumerate(events):
        if not isinstance(event, dict):
            raise ContractError("INVALID_EVENT", f"Event at index {idx} must be an object", next_owner="QD")
        timestamp = event.get("timestamp")
        if dt is None or timestamp != last_timestamp:
            dt = parse_aware_datetime(timestamp, f"events[{idx}].timestamp")
            last_timestamp = timestamp
        if dt <= decision or dt < arrival:
            event_id = _event_id(event, idx)
            if target == event_id and dt <= decision:
                if early_target is None or dt < early_target:
                    early_target = dt
            rejected.append((dt, event_id, "not_after_decision_and_latency"))
        elif event.get("is_tradable", True) is False:
            rejected.append((dt, _event_id(event, idx), "not_tradable"))
        elif target is None or _event_id(event, idx) == target:
            eligible.append((dt, idx, event))

    # A malformed timestamp anywhere in the input takes precedence over an early target.
    if early_target is not None:
        return [], [], early_target
    eligible.sort(key=itemgetter(0))
    rejected.sort(key=itemgetter(0))
    reasons = [
        {"event_id": event_id, "timestamp": dt.isoformat(), "reason": reason}
        for dt, event_id, reason in rejected
    ]
    return eligible, reasons, None


def _book_levels(levels: list, event_id: str, side: str) -> Iterator[tuple[Decimal, Decimal]]:
    """Validate the visited book in source order, then consume only the required depth."""
    price_field = f"{event_id}.{side}.price"
    size_field = f"{event_id}.{side}.size"
    bids = side == "bids"
    depth = []
    for index, level in enumerate(levels):
        if isinstance(level, (list, tuple)) and len(level) >= 2:
            price, size = level[0], level[1]
        elif isinstance(level, dict):
            price, size = level.get("price"), level.get("size")
        else:
            continue
        price = to_decimal(price, price_field)
        size = to_decimal(size, size_field)
        if len(levels) == 1:
            yield price, size
            return
        # Source position breaks price ties. copy_negate avoids Decimal context rounding.
        depth.append((price.copy_negate() if bids else price, index, size))
    heapify(depth)
    while depth:
        price, _, size = heappop(depth)
        yield (price.copy_negate() if bids else price), size


def qd_fill_model(payload: dict[str, Any]) -> dict[str, Any]:
    """Simulate execution fills from a signed parent intent and tradable events."""
    locator = payload.get("artifact_locator") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_INPUT", "Input payload must be a JSON object", next_owner="QD")

        intent = payload.get("intent")
        if not isinstance(intent, dict):
            raise ContractError("MISSING_FIELD", "Field 'intent' must be an object", next_owner="QD")

        events = payload.get("events")
        if not isinstance(events, list):
            raise ContractError("MISSING_FIELD", "Field 'events' must be a list", next_owner="QD")

        parent_id = str(intent.get("parent_id") or intent.get("decision_id") or "P1")
        instrument = str(intent.get("instrument") or payload.get("instrument") or "DEFAULT")
        currency = str(intent.get("currency") or payload.get("currency") or "USD")
        signed_intent = to_decimal(intent.get("signed_quantity"), "intent.signed_quantity")
        decision_dt = parse_aware_datetime(intent.get("decision_time"), "intent.decision_time")

        lot_size = to_decimal(intent.get("lot_size", payload.get("lot_size", 1)), "lot_size")
        if lot_size <= 0:
            raise ContractError("INVALID_LOT_SIZE", "lot_size must be positive", next_owner="QD")

        fee_rate = to_decimal(intent.get("fee_rate", payload.get("fee_rate", "0.0005")), "fee_rate")
        if fee_rate < 0:
            raise ContractError("INVALID_FEE_RATE", "fee_rate cannot be negative", next_owner="QD")

        latency_sec = to_decimal(intent.get("latency_seconds", payload.get("latency_seconds", 0)), "latency_seconds")
        if latency_sec < 0:
            raise ContractError("INVALID_LATENCY", "latency_seconds cannot be negative", next_owner="QD")
        arrival_dt = decision_dt + timedelta(seconds=float(latency_sec))

        # 1. Stale parent check
        expected_parent = payload.get("expected_parent")
        is_stale = bool(intent.get("is_stale_parent", False))
        if expected_parent is not None:
            if not isinstance(expected_parent, dict):
                raise ContractError("INVALID_EXPECTED_PARENT", "expected_parent must be an object", next_owner="QD")
            if expected_parent.get("parent_id") is not None and str(expected_parent["parent_id"]) != parent_id:
                is_stale = True
            if expected_parent.get("parent_version") is not None and intent.get("parent_version") != expected_parent.get("parent_version"):
                is_stale = True
            if expected_parent.get("decision_time") is not None:
                exp_dt = parse_aware_datetime(expected_parent["decision_time"], "expected_parent.decision_time")
                if decision_dt != exp_dt:
                    is_stale = True

        if is_stale:
            exc = make_exception(
                "STALE_PARENT",
                f"Order intent '{parent_id}' references a stale or superseded parent",
                parent_id=parent_id,
                parent_version=intent.get("parent_version"),
            )
            return make_response(
                status="invalid",
                operation="qd_fill_model",
                units={"quantity": "shares", "price": currency, "fee_rate": "decimal"},
                counts={"events_received": len(events), "fills": 0},
                first_exception=exc,
                next_owner="QD",
                artifact_locator=locator,
                reason=exc["message"],
                executed_quantity=Decimal("0"),
                unfilled_quantity=abs(signed_intent),
                fills=[],
            )

        rounded_intent = _round_down_lot(signed_intent, lot_size)
        if rounded_intent == 0:
            return make_response(
                status="ok",
                operation="qd_fill_model",
                units={"quantity": "shares", "price": currency, "fee_rate": "decimal"},
                counts={"events_received": len(events), "fills": 0},
                first_exception=None,
                next_owner="QD",
                artifact_locator=locator,
                reason="Zero order quantity after lot rounding",
                executed_quantity=Decimal("0"),
                unfilled_quantity=Decimal("0"),
                weighted_fill_price=None,
                explicit_fees=Decimal("0"),
                fills=[],
            )

        side_sign = Decimal("1") if rounded_intent > 0 else Decimal("-1")
        is_buy = rounded_intent > 0
        remaining_abs = abs(rounded_intent)

        order_type = str(intent.get("order_type", "market")).lower()
        limit_price = to_decimal(intent["limit_price"], "intent.limit_price") if intent.get("limit_price") is not None else None
        if order_type == "limit" and limit_price is None:
            raise ContractError("MISSING_LIMIT_PRICE", "Limit order requires limit_price", next_owner="QD")

        # 2. Explicit same-close / pre-decision fill request check
        if intent.get("requested_fill_time") is not None:
            req_dt = parse_aware_datetime(intent["requested_fill_time"], "intent.requested_fill_time")
            if req_dt <= decision_dt:
                exc = make_exception(
                    "SAME_CLOSE_FILL",
                    f"Requested fill at {req_dt.isoformat()} is not strictly after decision {decision_dt.isoformat()}",
                    parent_id=parent_id,
                    fill_time=req_dt.isoformat(),
                    decision_time=decision_dt.isoformat(),
                )
                return make_response(
                    status="invalid",
                    operation="qd_fill_model",
                    units={"quantity": "shares", "price": currency},
                    counts={"events_received": len(events), "fills": 0},
                    first_exception=exc,
                    next_owner="QD",
                    artifact_locator=locator,
                    reason=exc["message"],
                    executed_quantity=Decimal("0"),
                    unfilled_quantity=remaining_abs,
                    fills=[],
                )

        target = intent.get("target_event_id")
        target_id = str(target) if target is not None else None
        eligible_events, rejected_events, early_target = _index_events(events, decision_dt, arrival_dt, target_id)
        if early_target is not None:
            exc = make_exception(
                "SAME_CLOSE_FILL",
                f"Target event '{target_id}' at {early_target.isoformat()} is at or before decision cutoff {decision_dt.isoformat()}",
                parent_id=parent_id,
                event_id=target_id,
            )
            return make_response(
                status="invalid",
                operation="qd_fill_model",
                units={"quantity": "shares", "price": currency},
                counts={"events_received": len(events), "fills": 0},
                first_exception=exc,
                next_owner="QD",
                artifact_locator=locator,
                reason=exc["message"],
                executed_quantity=Decimal("0"),
                unfilled_quantity=remaining_abs,
                fills=[],
            )

        if not events:
            return make_response(
                status="insufficient",
                operation="qd_fill_model",
                units={"quantity": "shares", "price": currency},
                counts={"events_received": 0, "fills": 0},
                first_exception=make_exception("NO_TRADABLE_EVENTS", "No tradable events provided"),
                next_owner="QD",
                artifact_locator=locator,
                reason="No tradable events provided",
                executed_quantity=Decimal("0"),
                unfilled_quantity=remaining_abs,
                fills=[],
            )

        if not eligible_events:
            # All supplied events were at or before decision cutoff (e.g. same-close bar only)
            exc = make_exception(
                "SAME_CLOSE_FILL",
                f"No eligible event strictly after decision {decision_dt.isoformat()} (only same-close/pre-cutoff events supplied)",
                parent_id=parent_id,
                decision_time=decision_dt.isoformat(),
            )
            return make_response(
                status="invalid",
                operation="qd_fill_model",
                units={"quantity": "shares", "price": currency},
                counts={"events_received": len(events), "eligible_events": 0, "fills": 0},
                first_exception=exc,
                next_owner="QD",
                artifact_locator=locator,
                reason=exc["message"],
                executed_quantity=Decimal("0"),
                unfilled_quantity=remaining_abs,
                rejected_events=rejected_events,
                fills=[],
            )

        available_cash = (
            to_decimal(payload["available_cash"], "available_cash")
            if payload.get("available_cash") is not None
            else (to_decimal(intent["available_cash"], "intent.available_cash") if intent.get("available_cash") is not None else None)
        )

        fills: list[dict[str, Any]] = []
        total_filled_abs = Decimal("0")
        total_notional = Decimal("0")
        total_fees = Decimal("0")
        cash_remaining = available_cash
        first_eligible_ts = eligible_events[0][0].isoformat()
        levels_key = "asks" if is_buy else "bids"

        for ev_dt, idx, ev in eligible_events:
            if remaining_abs <= 0:
                break
            ev_id = _event_id(ev, idx)
            event_time = None

            # Support either book levels (asks/bids) or single bar/open price
            levels = ev.get(levels_key)
            if isinstance(levels, list):
                if not levels:
                    continue
                book_levels = _book_levels(levels, ev_id, levels_key)
            else:
                raw_price = ev.get("price") if ev.get("price") is not None else ev.get("open")
                if raw_price is None:
                    raw_price = ev.get("ask") if is_buy else ev.get("bid")
                if raw_price is None:
                    rejected_events.append({"event_id": ev_id, "timestamp": ev_dt.isoformat(), "reason": "missing_price"})
                    continue
                p = to_decimal(raw_price, f"{ev_id}.price")
                cap = to_decimal(ev["available_size"], f"{ev_id}.available_size") if ev.get("available_size") is not None else remaining_abs
                book_levels = ((p, cap),)

            for lvl_idx, (lvl_price, lvl_size) in enumerate(book_levels):
                if lvl_price <= 0:
                    raise ContractError("INVALID_PRICE", f"Non-positive price {lvl_price} on {ev_id}", next_owner="DE")
                if order_type == "limit" and limit_price is not None:
                    if is_buy and lvl_price > limit_price:
                        rejected_events.append({"event_id": ev_id, "price": lvl_price, "reason": "above_buy_limit"})
                        continue
                    if not is_buy and lvl_price < limit_price:
                        rejected_events.append({"event_id": ev_id, "price": lvl_price, "reason": "below_sell_limit"})
                        continue

                take_abs = _round_down_lot(min(remaining_abs, lvl_size), lot_size)
                if take_abs <= 0:
                    continue

                notional = take_abs * lvl_price
                fee = notional * fee_rate

                if is_buy and cash_remaining is not None:
                    required_cash = notional + fee
                    if required_cash > cash_remaining:
                        exc = make_exception(
                            "UNAFFORDABLE_ENTRY",
                            f"Buy requires {required_cash} {currency} ({notional} + {fee} fee) but only {cash_remaining} {currency} available",
                            parent_id=parent_id,
                            event_id=ev_id,
                            required_cash=required_cash,
                            available_cash=cash_remaining,
                        )
                        return make_response(
                            status="invalid",
                            operation="qd_fill_model",
                            units={"quantity": "shares", "price": currency, "fee_rate": "decimal"},
                            counts={"events_received": len(events), "eligible_events": len(eligible_events), "fills": len(fills)},
                            first_exception=exc,
                            next_owner="QD",
                            artifact_locator=locator,
                            reason=exc["message"],
                            executed_quantity=side_sign * total_filled_abs,
                            unfilled_quantity=abs(rounded_intent) - total_filled_abs,
                            fills=fills,
                        )
                    cash_remaining -= required_cash

                signed_fill = side_sign * take_abs
                exec_id = f"{parent_id}:{ev_id}" if lvl_idx == 0 else f"{parent_id}:{ev_id}:{lvl_idx}"
                if event_time is None:
                    event_time = ev_dt.isoformat()
                fills.append(
                    {
                        "execution_id": exec_id,
                        "parent_id": parent_id,
                        "parent_version": intent.get("parent_version"),
                        "instrument": instrument,
                        "timestamp": event_time,
                        "session_id": ev.get("session_id"),
                        "signed_quantity": signed_fill,
                        "price": lvl_price,
                        "notional": notional,
                        "fee": fee,
                        "currency": currency,
                    }
                )
                remaining_abs -= take_abs
                total_filled_abs += take_abs
                total_notional += notional
                total_fees += fee
                if remaining_abs <= 0:
                    break

        weighted_price = (total_notional / total_filled_abs) if total_filled_abs > 0 else None

        # Shortfall diagnostics (optional if decision_price / arrival_price supplied)
        shortfall: dict[str, Any] | None = None
        if intent.get("decision_price") is not None:
            dec_price = to_decimal(intent["decision_price"], "intent.decision_price")
            arr_price = (
                to_decimal(intent["arrival_price"], "intent.arrival_price")
                if intent.get("arrival_price") is not None
                else dec_price
            )
            delay_cost = side_sign * total_filled_abs * (arr_price - dec_price)
            exec_cost = sum(side_sign * abs(f["signed_quantity"]) * (f["price"] - arr_price) for f in fills)
            endpoint_raw = payload.get("endpoint_mark", intent.get("endpoint_mark"))
            missed_cost = Decimal("0")
            if remaining_abs > 0 and endpoint_raw is not None:
                ep = to_decimal(endpoint_raw, "endpoint_mark")
                missed_cost = side_sign * remaining_abs * (ep - dec_price)
            total_shortfall = delay_cost + exec_cost + missed_cost + total_fees
            intended_notional = abs(rounded_intent) * dec_price
            shortfall_bps = (total_shortfall / intended_notional * Decimal("10000")) if intended_notional > 0 else None
            shortfall = {
                "delay": delay_cost,
                "execution": exec_cost,
                "missed_exposure": missed_cost,
                "fees": total_fees,
                "total": total_shortfall,
                "bps": shortfall_bps,
            }

        unfilled_reason = None
        if remaining_abs > 0:
            unfilled_reason = "limit_or_liquidity_exhausted"

        return make_response(
            status="ok",
            operation="qd_fill_model",
            units={"quantity": "shares", "price": currency, "fee_rate": "decimal"},
            counts={
                "events_received": len(events),
                "eligible_events": len(eligible_events),
                "rejected_events": len(rejected_events),
                "fills": len(fills),
            },
            first_exception=None,
            next_owner="QD",
            artifact_locator=locator,
            reason="Simulated fill completed" if remaining_abs == 0 else f"Partial fill: {unfilled_reason}",
            parent_id=parent_id,
            instrument=instrument,
            intended_quantity=rounded_intent,
            executed_quantity=side_sign * total_filled_abs,
            unfilled_quantity=remaining_abs,
            unfilled_reason=unfilled_reason,
            weighted_fill_price=weighted_price,
            first_eligible_timestamp=first_eligible_ts,
            explicit_fees=total_fees,
            shortfall=shortfall,
            fills=fills,
            rejected_events=rejected_events,
        )
    except ContractError as exc:
        return make_response(
            status="invalid",
            operation="qd_fill_model",
            counts={},
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner or "QD",
            artifact_locator=locator,
            reason=exc.message,
        )
