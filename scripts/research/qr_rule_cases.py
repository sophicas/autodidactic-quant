"""QR · qr_rule_cases: reconstruct rule features, targets, and earliest permitted fills."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_DOWN
from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_decimal,
)


def _iso_week_id(date_str: str) -> str:
    d = date.fromisoformat(date_str)
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


def _resolve_observations(
    raw_obs: Any,
    calendar_decisions: dict[str, str | None],
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Map session_id -> resolved observation dict, keeping late/missing observations explicit."""
    resolved: dict[str, dict[str, Any]] = {}
    unavailable_reasons: dict[str, str] = {}

    if isinstance(raw_obs, dict):
        for sid, val in raw_obs.items():
            sid_str = str(sid)
            if isinstance(val, dict):
                if val.get("value") is None:
                    unavailable_reasons[sid_str] = str(val.get("reason", "missing_observation"))
                    continue
                dec_ts = calendar_decisions.get(sid_str)
                if dec_ts and val.get("ready_time") is not None:
                    ready_dt = parse_aware_datetime(val["ready_time"], f"observations[{sid_str}].ready_time")
                    dec_dt = parse_aware_datetime(dec_ts, f"calendar[{sid_str}].decision_time")
                    if ready_dt >= dec_dt:
                        unavailable_reasons[sid_str] = "late_original"
                        continue
                resolved[sid_str] = {
                    "value": to_decimal(val["value"], f"observations[{sid_str}].value"),
                    "version_id": val.get("version_id", f"{sid_str}#r1"),
                    "revision": val.get("revision", 1),
                }
            elif val is None:
                unavailable_reasons[sid_str] = "missing_observation"
            else:
                resolved[sid_str] = {
                    "value": to_decimal(val, f"observations[{sid_str}]"),
                    "version_id": f"{sid_str}#r1",
                    "revision": 1,
                }
        return resolved, unavailable_reasons

    if isinstance(raw_obs, list):
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in raw_obs:
            if not isinstance(item, dict):
                raise ContractError("INVALID_OBSERVATION", "Observation entry must be an object", next_owner="DE")
            sid = str(item.get("session_id") or item.get("event_key") or item.get("date") or "")
            if not sid:
                raise ContractError("MISSING_SESSION_ID", "Observation lacks session_id/event_key", next_owner="DE")
            grouped.setdefault(sid, []).append(item)

        for sid, items in grouped.items():
            dec_ts = calendar_decisions.get(sid)
            dec_dt = parse_aware_datetime(dec_ts, f"calendar[{sid}].decision_time") if dec_ts else None
            eligible: list[dict[str, Any]] = []
            saw_late = False
            for item in items:
                if not dec_dt or not item.get("ready_time"):
                    raise ContractError("UNVERIFIED_TIME", "Raw records need a cutoff and readiness timestamp")
                if any(parse_aware_datetime(item[k]) >= dec_dt for k in ("ready_time","event_time","arrival_time") if item.get(k)):
                    saw_late = True
                    continue
                eligible.append(item)
            if eligible:
                best = max(eligible, key=lambda x: int(x.get("revision", 1)))
                if best.get("is_cancelled") or str(best.get("status", "ok")).lower() == "cancelled" or best.get("value") is None:
                    unavailable_reasons[sid] = "withdrawn"
                    continue
                resolved[sid] = {
                    "value": to_decimal(best["value"], f"observations[{sid}].value"),
                    "version_id": best.get("version_id", f"{sid}#r{best.get('revision', 1)}"),
                    "revision": best.get("revision", 1),
                }
            else:
                unavailable_reasons[sid] = "late_original" if saw_late else "missing_observation"
        return resolved, unavailable_reasons

    raise ContractError("INVALID_OBSERVATIONS", "Field 'observations' must be a list or mapping", next_owner="DE")


def qr_rule_cases(payload: dict[str, Any], *, snapshots=None) -> dict[str, Any]:
    """Reconstruct rule targets, order quantities, and earliest fill windows."""
    locator = payload.get("artifact_locator") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_INPUT", "Input payload must be a JSON object", next_owner="QR")

        calendar = payload.get("calendar")
        if not isinstance(calendar, list) or not calendar:
            raise ContractError("MISSING_FIELD", "Field 'calendar' must be a non-empty list", next_owner="DE")

        raw_obs = payload.get("observations")
        if raw_obs is None:
            raise ContractError("MISSING_FIELD", "Field 'observations' is required", next_owner="DE")

        rule = payload.get("rule") or {}
        if not isinstance(rule, dict):
            raise ContractError("INVALID_RULE", "Field 'rule' must be an object", next_owner="QR")

        rule_type = str(rule.get("type", "trailing_mean_gt"))
        if rule_type != "trailing_mean_gt":
            raise ContractError("UNSUPPORTED_RULE", f"Unsupported rule type: {rule_type!r}", next_owner="QR")

        lookback = int(rule.get("lookback", 20))
        if lookback <= 0:
            raise ContractError("INVALID_LOOKBACK", "Rule lookback must be positive", next_owner="QR")

        target_qty = to_decimal(rule.get("target_quantity", 1), "rule.target_quantity")
        flat_qty = to_decimal(rule.get("flat_quantity", 0), "rule.flat_quantity")
        lot_size = to_decimal(rule.get("lot_size", 1), "rule.lot_size")
        if lot_size <= 0:
            raise ContractError("INVALID_LOT_SIZE", "Rule lot_size must be positive", next_owner="QR")

        schedule = str(rule.get("schedule", payload.get("schedule", "daily"))).lower()
        if schedule == "weekly_last_scheduled":
            schedule = "weekly"
        if schedule not in {"daily", "weekly"}:
            raise ContractError("INVALID_SCHEDULE", f"Schedule must be 'daily' or 'weekly', got {schedule!r}", next_owner="QR")

        initial_holdings = to_decimal(payload.get("initial_holdings", 0), "initial_holdings")
        prior_target = to_decimal(payload.get("prior_target", initial_holdings), "prior_target")
        working_qty = to_decimal(payload.get("working_quantity", 0), "working_quantity")
        working_uncertain = bool(payload.get("working_state_uncertain", False))

        # Parse and validate calendar sessions
        parsed_calendar: list[dict[str, Any]] = []
        calendar_decisions: dict[str, str | None] = {}
        for idx, row in enumerate(calendar):
            if not isinstance(row, dict):
                raise ContractError("INVALID_CALENDAR", f"Calendar row {idx} must be an object", next_owner="DE")
            sid = str(row.get("session_id") or row.get("date") or "")
            if not sid:
                raise ContractError("MISSING_SESSION_ID", f"Calendar row {idx} missing session_id/date", next_owner="DE")
            date_str = str(row.get("date") or sid)
            status_str = str(row.get("status", "scheduled")).lower()
            week_id = str(row.get("week_id") or _iso_week_id(date_str))
            dec_time = row.get("decision_time")
            if dec_time is not None:
                parse_aware_datetime(dec_time, f"calendar[{idx}].decision_time")
            open_time = row.get("open_time")
            if open_time is not None:
                parse_aware_datetime(open_time, f"calendar[{idx}].open_time")
            close_time = row.get("close_time")
            if close_time is not None:
                parse_aware_datetime(close_time, f"calendar[{idx}].close_time")

            if sid in calendar_decisions:
                raise ContractError("DUPLICATE_SESSION", "Each session must have a unique ID", next_owner="DE")
            if not dec_time and status_str == "scheduled" and row.get("evaluate", True):
                raise ContractError("MISSING_DECISION_TIME", "Evaluated sessions need a cutoff", next_owner="DE")
            calendar_decisions[sid] = dec_time
            parsed_calendar.append(
                {
                    "session_id": sid,
                    "date": date_str,
                    "week_id": week_id,
                    "status": status_str,
                    "open_time": open_time,
                    "close_time": close_time,
                    "decision_time": dec_time,
                    "evaluate": row.get("evaluate"),
                    "next_tradable_open": row.get("next_tradable_open"),
                }
            )

        parsed_calendar.sort(key=lambda s: (s["date"], s["session_id"]))
        scheduled_sessions = [s for s in parsed_calendar if s["status"] == "scheduled"]
        if not scheduled_sessions:
            return make_response(
                status="insufficient",
                operation="qr_rule_cases",
                units={"quantity": "shares", "price": "USD"},
                counts={"scheduled_sessions": 0, "evaluated": 0, "decisions": 0},
                first_exception=make_exception("NO_SCHEDULED_SESSIONS", "Calendar contains no scheduled sessions"),
                next_owner="DE",
                artifact_locator=locator,
                reason="Calendar contains no scheduled sessions",
                cases=[],
            )

        # Last scheduled session per week depends ONLY on calendar, never on observed rows
        last_scheduled_in_week: dict[str, str] = {}
        for s in scheduled_sessions:
            last_scheduled_in_week[s["week_id"]] = s["session_id"]

        resolved_obs, unavailable_reasons = _resolve_observations(raw_obs, calendar_decisions) if snapshots is None else ({}, {})

        if working_uncertain:
            return make_response(
                status="invalid",
                operation="qr_rule_cases",
                units={"quantity": "shares", "price": "USD"},
                counts={"scheduled_sessions": len(scheduled_sessions), "evaluated": 0, "decisions": 0},
                first_exception=make_exception("UNCERTAIN_WORKING_STATE", "Working quantity state is uncertain; holding orders"),
                next_owner="QD",
                artifact_locator=locator,
                reason="Working state uncertain; order generation halted",
                cases=[],
            )

        eval_filter = payload.get("evaluation_sessions")
        eval_set = set(str(x) for x in eval_filter) if isinstance(eval_filter, list) else None

        proposed_fills = payload.get("proposed_fills") or {}

        cases: list[dict[str, Any]] = []
        first_exception: dict[str, Any] | None = None
        overall_status = "ok"
        current_holdings = initial_holdings
        current_prior_target = prior_target
        decision_count = 0
        gap_count = 0

        for idx, sess in enumerate(scheduled_sessions):
            sid = sess["session_id"]
            should_eval = (
                (sid in eval_set)
                if eval_set is not None
                else (bool(sess["evaluate"]) if sess["evaluate"] is not None else idx >= lookback - 1)
            )
            if not should_eval:
                continue

            if snapshots is not None:
                resolved_obs = snapshots[sid]
            next_sess = scheduled_sessions[idx + 1] if idx + 1 < len(scheduled_sessions) else None
            earliest_fill_time = sess["next_tradable_open"] or (next_sess["open_time"] if next_sess else None)

            # Verify no same-close fill if proposed_fills passed
            prop = proposed_fills.get(sid) if isinstance(proposed_fills, dict) else None
            if isinstance(prop, dict) and prop.get("fill_time") and sess["decision_time"]:
                prop_dt = parse_aware_datetime(prop["fill_time"], f"proposed_fills[{sid}].fill_time")
                dec_dt = parse_aware_datetime(sess["decision_time"], f"calendar[{sid}].decision_time")
                if prop_dt <= dec_dt or not earliest_fill_time or prop_dt < parse_aware_datetime(earliest_fill_time):
                    exc = make_exception(
                        "SAME_CLOSE_FILL",
                        f"Proposed fill at {prop['fill_time']} violates the next-open rule for decision {sess['decision_time']}",
                        session_id=sid,
                        fill_time=prop["fill_time"],
                        decision_time=sess["decision_time"],
                    )
                    return make_response(
                        status="invalid",
                        operation="qr_rule_cases",
                        units={"quantity": "shares", "price": "USD"},
                        counts={"scheduled_sessions": len(scheduled_sessions), "evaluated": len(cases) + 1, "decisions": decision_count},
                        first_exception=exc,
                        next_owner="QD",
                        artifact_locator=locator,
                        reason=exc["message"],
                        cases=cases,
                    )

            is_decision_session = schedule == "daily" or (sid == last_scheduled_in_week[sess["week_id"]])

            if idx + 1 < lookback:
                gap_count += 1
                exc = make_exception(
                    "INSUFFICIENT_LOOKBACK",
                    f"Session {sid} has only {idx + 1} prior scheduled sessions, requires {lookback}",
                    session_id=sid,
                )
                if first_exception is None:
                    first_exception = exc
                overall_status = "insufficient"
                cases.append(
                    {
                        "session_id": sid,
                        "schedule": schedule,
                        "is_decision_session": is_decision_session,
                        "status": "insufficient",
                        "reason": "insufficient_lookback",
                        "target_quantity": current_prior_target,
                        "order_quantity": Decimal("0"),
                    }
                )
                continue

            window_sessions = scheduled_sessions[idx - lookback + 1 : idx + 1]
            missing_in_window: list[dict[str, str]] = []
            closes: list[Decimal] = []
            input_version_ids: list[str] = []
            for ws in window_sessions:
                ws_id = ws["session_id"]
                if ws_id not in resolved_obs:
                    missing_in_window.append(
                        {"session_id": ws_id, "reason": unavailable_reasons.get(ws_id, "missing_observation")}
                    )
                else:
                    closes.append(resolved_obs[ws_id]["value"])
                    input_version_ids.append(str(resolved_obs[ws_id]["version_id"]))

            if missing_in_window:
                gap_count += len(missing_in_window)
                first_miss = missing_in_window[0]
                code = "LATE_ORIGINAL" if first_miss["reason"] == "late_original" else "MISSING_OBSERVATION"
                exc = make_exception(
                    code,
                    f"Session {sid} window incomplete due to {first_miss['session_id']} ({first_miss['reason']})",
                    session_id=sid,
                    missing_session=first_miss["session_id"],
                    missing_reason=first_miss["reason"],
                )
                if first_exception is None:
                    first_exception = exc
                if overall_status == "ok":
                    overall_status = "insufficient"
                cases.append(
                    {
                        "session_id": sid,
                        "week_id": sess["week_id"],
                        "schedule": schedule,
                        "is_decision_session": is_decision_session,
                        "status": "insufficient",
                        "reason": first_miss["reason"],
                        "missing_sessions": missing_in_window,
                        "target_quantity": current_prior_target,
                        "order_quantity": Decimal("0"),
                    }
                )
                continue

            mean_close = sum(closes) / Decimal(lookback)
            today_close = closes[-1]

            if is_decision_session:
                decision_count += 1
                signal_on = today_close > mean_close
                raw_target = target_qty if signal_on else flat_qty
                lots = (raw_target / lot_size).to_integral_value(rounding=ROUND_DOWN)
                target = lots * lot_size
                order_qty = target - current_holdings - working_qty
                reason = f"close({today_close}) > mean({mean_close})" if signal_on else f"close({today_close}) <= mean({mean_close})"
                case_entry = {
                    "decision_id": f"{schedule}:{sid}",
                    "session_id": sid,
                    "week_id": sess["week_id"],
                    "schedule": schedule,
                    "is_decision_session": True,
                    "decision_time": sess["decision_time"],
                    "earliest_fill_time": earliest_fill_time,
                    "today_close": today_close,
                    "trailing_mean": mean_close,
                    "trailing_sum": sum(closes),
                    "signal": "long" if signal_on else "flat",
                    "prior_holdings": current_holdings,
                    "target_quantity": target,
                    "order_quantity": order_qty,
                    "input_version_ids": input_version_ids,
                    "status": "ok",
                    "reason": reason,
                }
                # Next decision occurs after next tradable open fills
                current_holdings = target
                current_prior_target = target
            else:
                case_entry = {
                    "decision_id": f"{schedule}:{sid}",
                    "session_id": sid,
                    "week_id": sess["week_id"],
                    "schedule": schedule,
                    "is_decision_session": False,
                    "decision_time": sess["decision_time"],
                    "earliest_fill_time": earliest_fill_time,
                    "today_close": today_close,
                    "trailing_mean": mean_close,
                    "trailing_sum": sum(closes),
                    "signal": "carry",
                    "prior_holdings": current_holdings,
                    "target_quantity": current_prior_target,
                    "order_quantity": Decimal("0"),
                    "input_version_ids": input_version_ids,
                    "status": "ok",
                    "reason": "not_last_scheduled_session_of_week",
                }
            cases.append(case_entry)

        # Optional comparison against an actual QD branch
        actual_cases = payload.get("actual_cases")
        divergences: list[dict[str, Any]] = []
        if isinstance(actual_cases, list):
            actual_by_sid = {str(c.get("session_id")): c for c in actual_cases if isinstance(c, dict)}
            for exp in cases:
                sid = exp["session_id"]
                act = actual_by_sid.get(sid)
                if act is None:
                    divergences.append({"session_id": sid, "field": "missing_actual", "expected": exp["target_quantity"], "observed": None})
                    continue
                if "target_quantity" in act and to_decimal(act["target_quantity"], "actual.target_quantity") != exp["target_quantity"]:
                    divergences.append(
                        {
                            "session_id": sid,
                            "field": "target_quantity",
                            "expected": exp["target_quantity"],
                            "observed": act["target_quantity"],
                        }
                    )
                elif "order_quantity" in act and to_decimal(act["order_quantity"], "actual.order_quantity") != exp["order_quantity"]:
                    divergences.append(
                        {
                            "session_id": sid,
                            "field": "order_quantity",
                            "expected": exp["order_quantity"],
                            "observed": act["order_quantity"],
                        }
                    )
            if divergences and first_exception is None:
                d0 = divergences[0]
                first_exception = make_exception(
                    "RULE_DIVERGENCE",
                    f"QD branch diverged on {d0['session_id']} field {d0['field']}: expected {d0['expected']}, got {d0['observed']}",
                    **d0,
                )
                overall_status = "invalid"

        return make_response(
            status=overall_status,
            operation="qr_rule_cases",
            units={"quantity": "shares", "price": "USD"},
            counts={
                "scheduled_sessions": len(scheduled_sessions),
                "evaluated": len(cases),
                "decisions": decision_count,
                "gaps": gap_count,
                "divergences": len(divergences),
            },
            first_exception=first_exception,
            next_owner="DE" if overall_status == "insufficient" else ("QD" if overall_status == "ok" else "QR"),
            artifact_locator=locator,
            reason=first_exception["message"] if first_exception else f"Reconstructed {len(cases)} {schedule} rule cases",
            schedule=schedule,
            cases=cases,
            divergences=divergences,
        )
    except ContractError as exc:
        return make_response(
            status="invalid",
            operation="qr_rule_cases",
            counts={},
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner or "QR",
            artifact_locator=locator,
            reason=exc.message,
        )
