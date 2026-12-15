"""End-to-end replay connecting DE, QR, QD, MV, and shared performance/handoff operations."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_decimal,
)
from scripts.core.handoff_check import handoff_check
from scripts.core.performance import performance
from scripts.data.asof_versions import asof_versions
from scripts.execution.qd_fill_model import qd_fill_model
from scripts.execution.qd_ledger_check import qd_ledger_check
from scripts.research.qr_rule_cases import qr_rule_cases
from scripts.validation.mv_reference_ledger import mv_reference_ledger


def _build_de_decisions(calendar: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Construct DE decision cutoffs from evaluated scheduled calendar sessions."""
    scheduled = [
        s for s in calendar
        if isinstance(s, dict) and str(s.get("status", "scheduled")).lower() == "scheduled"
    ]
    scheduled.sort(key=lambda s: (str(s.get("date") or s.get("session_id")), str(s.get("session_id") or "")))
    eval_sessions = [s for s in scheduled if bool(s.get("evaluate", False))]
    if not eval_sessions:
        eval_sessions = scheduled

    decisions: list[dict[str, Any]] = []
    for s in eval_sessions:
        sid = str(s.get("session_id") or s.get("date"))
        dec_time = s.get("decision_time")
        if dec_time is None:
            raise ContractError("MISSING_DECISION_TIME", f"Calendar session '{sid}' lacks decision_time", next_owner="DE")
        dec_dt = parse_aware_datetime(dec_time, f"calendar[{sid}].decision_time")
        expected_keys = [
            str(prev.get("session_id") or prev.get("date"))
            for prev in scheduled
            if str(prev.get("date") or prev.get("session_id")) <= str(s.get("date") or sid)
        ]
        decisions.append(
            {
                "decision_id": f"DE:{sid}",
                "session_id": sid,
                "decision_time": dec_dt.isoformat(),
                "expected_keys": expected_keys,
            }
        )
    return decisions


def replay(payload: dict[str, Any]) -> dict[str, Any]:
    """Run the full DE -> QR -> QD -> MV -> Performance -> Handoff replay across schedules."""
    locator = payload.get("artifact_locator") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_INPUT", "Replay payload must be a JSON object", next_owner="RD")

        calendar = payload.get("calendar")
        observations = payload.get("observations")
        tradable_events = payload.get("tradable_events")
        if not isinstance(calendar, list) or not calendar:
            raise ContractError("MISSING_FIELD", "Field 'calendar' must be a non-empty list", next_owner="DE")
        if not isinstance(observations, list):
            raise ContractError("MISSING_FIELD", "Field 'observations' must be a list", next_owner="DE")
        if not isinstance(tradable_events, list):
            raise ContractError("MISSING_FIELD", "Field 'tradable_events' must be a list", next_owner="QD")

        question_id = str(payload.get("question_id", "paper-replay"))
        instrument = str(payload.get("instrument", "EQ_SYNTH"))
        currency = str(payload.get("currency", "USD"))
        initial_capital = to_decimal(payload.get("initial_capital", "1000"), "initial_capital")
        opening_holdings = to_decimal(payload.get("opening_holdings", "0"), "opening_holdings")
        fee_rate = to_decimal(payload.get("fee_rate", "0.0005"), "fee_rate")
        lot_size = to_decimal(payload.get("lot_size", "1"), "lot_size")
        rule_base = dict(payload.get("rule") or {"type": "trailing_mean_gt", "lookback": 20, "target_quantity": 1, "flat_quantity": 0})
        schedules = payload.get("schedules") or ["daily", "weekly"]
        terminal_val = payload.get("terminal_valuation") or {}
        expected_parent = payload.get("expected_parent")
        if "injected_executions" in payload:
            raise ContractError("FORBIDDEN_INJECTION", "Execution records must originate from the fill model")
        proposed_fills = payload.get("proposed_fills")

        if not terminal_val.get("timestamp") or terminal_val.get("mark_price") is None:
            raise ContractError("MISSING_TERMINAL", "Specify terminal time and price")
        terminal_time = parse_aware_datetime(terminal_val["timestamp"])
        if not calendar or not any(row.get("evaluate") for row in calendar) or opening_holdings != 0:
            raise ContractError("INVALID_SCOPE", "Start flat and specify the evaluated sessions")
        if rule_base.get("type","trailing_mean_gt") != "trailing_mean_gt" or initial_capital <= 0 or fee_rate < 0:
            raise ContractError("INVALID_SCOPE", "Check the rule, capital and fees")
        opens = {s.get("session_id"): s.get("open_time") for s in calendar if s.get("status","scheduled") == "scheduled"}
        for event in tradable_events:
            ts = parse_aware_datetime(event.get("timestamp"))
            op = opens.get(event.get("session_id"))
            if not op or ts != parse_aware_datetime(op) or ts > terminal_time:
                raise ContractError("SAME_CLOSE_FILL", "Only scheduled openings before terminal valuation are eligible", next_owner="QD")
        if len({e.get("event_id") for e in tradable_events}) != len(tradable_events):
            raise ContractError("DUPLICATE_EVENT", "Event IDs must be unique")
        # 1. DE: point-in-time vintage selection
        de_decisions = _build_de_decisions(calendar)
        if not de_decisions or any(parse_aware_datetime(row["decision_time"]) >= terminal_time for row in de_decisions):
            raise ContractError("INVALID_TERMINAL", "The terminal mark must follow the evaluated decisions")
        de_res = asof_versions(
            {
                "observations": observations,
                "decisions": de_decisions,
                "calendar": calendar,
                "policy": payload.get("de_policy") or {},
                "artifact_locator": locator,
            }
        )
        if de_res["status"] != "ok":
            return make_response(
                status=de_res["status"],
                operation="replay",
                units={"currency": currency, "quantity": "shares", "fee_rate": "decimal"},
                counts={"schedules": len(schedules), "de_decisions": len(de_decisions)},
                first_exception=de_res.get("first_exception"),
                next_owner=de_res.get("next_owner", "DE"),
                artifact_locator=locator,
                reason=de_res.get("reason", "DE point-in-time check failed"),
                question_id=question_id,
                asof_versions=de_res,
                schedules={},
            )

        # Every window uses the DE versions visible at that specific decision.
        snapshots, pit_by_session = {}, {}
        for decision, result in zip(de_decisions, de_res["decisions"], strict=True):
            sid = decision["session_id"]
            window = {}
            for row in result["selected"]:
                if row["session_id"] not in decision["expected_keys"]:
                    continue
                if row["session_id"] in window or row["instrument"] != instrument:
                    raise ContractError("AMBIGUOUS_SERIES", "Use a single dated price series per replay")
                window[row["session_id"]] = dict(row, value=to_decimal(row.get("value_str") or row["value"]))
            snapshots[sid] = window
            pit_by_session[sid] = window[sid]

        # Sort calendar for mark construction
        eval_calendar = [
            s for s in calendar
            if isinstance(s, dict)
            and str(s.get("status", "scheduled")).lower() == "scheduled"
            and bool(s.get("evaluate", False))
        ]
        eval_calendar.sort(key=lambda s: str(s.get("date") or s.get("session_id")))

        schedule_results: dict[str, Any] = {}
        first_failure: dict[str, Any] | None = None
        failure_status: str | None = None
        failure_owner: str | None = None

        for sched in schedules:
            sched_name = str(sched).lower()
            sched_rule = dict(rule_base)
            sched_rule["schedule"] = sched_name
            sched_rule["lot_size"] = str(lot_size)

            # 2. QR: rule reconstruction
            qr_res = qr_rule_cases(
                {
                    "rule": sched_rule,
                    "calendar": calendar,
                    "observations": observations,
                    "initial_holdings": str(opening_holdings),
                    "prior_target": str(opening_holdings),
                    "proposed_fills": proposed_fills,
                    "artifact_locator": locator,
                }, snapshots=snapshots
            )
            if qr_res["status"] != "ok":
                schedule_results[sched_name] = {"status": qr_res["status"], "qr_rule_cases": qr_res}
                if first_failure is None:
                    first_failure = qr_res.get("first_exception")
                    failure_status = qr_res["status"]
                    failure_owner = qr_res.get("next_owner", "QR")
                continue

            # 3. QD: simulated fills & ledger
            current_cash = initial_capital
            current_holdings = opening_holdings
            all_executions: list[dict[str, Any]] = []
            fill_reports: list[dict[str, Any]] = []
            fill_failed = False

            for case in qr_res["cases"]:
                if not case.get("is_decision_session"):
                    continue
                target_q = to_decimal(case["target_quantity"], "case.target_quantity")
                order_qty = target_q - current_holdings
                if order_qty == 0:
                    continue

                intent_obj = {
                    "parent_id": case["decision_id"],
                    "parent_version": payload.get("parent_version", "R1"),
                    "instrument": instrument,
                    "currency": currency,
                    "signed_quantity": str(order_qty),
                    "decision_time": case["decision_time"],
                    "decision_price": str(case["today_close"]),
                    "order_type": "market",
                    "lot_size": str(lot_size),
                    "fee_rate": str(fee_rate),
                }
                if case.get("requested_fill_time") is not None:
                    intent_obj["requested_fill_time"] = case["requested_fill_time"]

                fill_res = qd_fill_model(
                    {
                        "intent": intent_obj,
                        "events": [ev for ev in tradable_events if case.get("earliest_fill_time")
                                   and parse_aware_datetime(ev["timestamp"]) == parse_aware_datetime(case["earliest_fill_time"])],
                        "expected_parent": expected_parent,
                        "available_cash": str(current_cash),
                        "fee_rate": str(fee_rate),
                        "lot_size": str(lot_size),
                        "artifact_locator": locator,
                    }
                )
                fill_reports.append(fill_res)
                if fill_res["status"] != "ok":
                    schedule_results[sched_name] = {
                        "status": fill_res["status"],
                        "qr_rule_cases": qr_res,
                        "qd_fill_model": fill_reports,
                    }
                    if first_failure is None:
                        first_failure = fill_res.get("first_exception")
                        failure_status = fill_res["status"]
                        failure_owner = fill_res.get("next_owner", "QD")
                    fill_failed = True
                    break

                if sum(to_decimal(f["signed_quantity"]) for f in fill_res["fills"]) != order_qty:
                    raise ContractError("INCOMPLETE_FILL", "Required opening fill was missing or partial")
                for f in fill_res["fills"]:
                    f_copy = dict(f)
                    f_copy["decision_time"] = case["decision_time"]
                    all_executions.append(f_copy)
                    qty = to_decimal(f["signed_quantity"], "fill.signed_quantity")
                    prc = to_decimal(f["price"], "fill.price")
                    fee = to_decimal(f["fee"], "fill.fee")
                    current_holdings += qty
                    current_cash -= (qty * prc + fee)

            if fill_failed:
                continue

            # Marks: each evaluated session close + terminal valuation
            marks: list[dict[str, Any]] = []
            for ev_s in eval_calendar:
                sid = str(ev_s.get("session_id") or ev_s.get("date"))
                if ev_s.get("close_time") and sid in pit_by_session:
                    marks.append(
                        {
                            "timestamp": ev_s["close_time"],
                            "session_id": sid,
                            "price": pit_by_session[sid].get("value_str") or pit_by_session[sid]["value"],
                        }
                    )
            term_mark_price = None
            if terminal_val and terminal_val.get("timestamp") and terminal_val.get("mark_price") is not None:
                term_mark_price = terminal_val["mark_price"]
                marks.append(
                    {
                        "timestamp": terminal_val["timestamp"],
                        "session_id": terminal_val.get("session_id", "terminal"),
                        "price": term_mark_price,
                    }
                )

            ledger_res = qd_ledger_check(
                {
                    "opening_cash": str(initial_capital),
                    "opening_holdings": str(opening_holdings),
                    "currency": currency,
                    "fee_rate": str(fee_rate),
                    "executions": all_executions,
                    "marks": marks,
                    "terminal_mark_price": term_mark_price,
                    "expected_parent": expected_parent,
                    "artifact_locator": locator,
                }
            )
            if ledger_res["status"] != "ok":
                schedule_results[sched_name] = {
                    "status": ledger_res["status"],
                    "qr_rule_cases": qr_res,
                    "qd_fill_model": fill_reports,
                    "qd_ledger_check": ledger_res,
                }
                if first_failure is None:
                    first_failure = ledger_res.get("first_exception")
                    failure_status = ledger_res["status"]
                    failure_owner = ledger_res.get("next_owner", "QD")
                continue

            # 4. MV: independent reference ledger verification
            mv_res = mv_reference_ledger(
                {
                    "opening_cash": str(initial_capital),
                    "opening_holdings": str(opening_holdings),
                    "currency": currency,
                    "fee_rate": str(fee_rate),
                    "executions": all_executions,
                    "mark_price": term_mark_price,
                    "qd_ledger": ledger_res,
                    "expected_parent": expected_parent,
                    "artifact_locator": locator,
                }
            )
            if mv_res["status"] != "ok":
                schedule_results[sched_name] = {
                    "status": mv_res["status"],
                    "qr_rule_cases": qr_res,
                    "qd_fill_model": fill_reports,
                    "qd_ledger_check": ledger_res,
                    "mv_reference_ledger": mv_res,
                }
                if first_failure is None:
                    first_failure = mv_res.get("first_exception")
                    failure_status = mv_res["status"]
                    failure_owner = mv_res.get("next_owner", "MV")
                continue

            # 5. Shared: performance
            perf_res = performance(
                {
                    "opening_equity": str(initial_capital),
                    "initial_capital": str(initial_capital),
                    "valuations": ledger_res["valuations"],
                    "executions": all_executions,
                    "frequency": sched_name,
                    "currency": currency,
                    "artifact_locator": locator,
                }
            )

            if perf_res["status"] != "ok":
                raise ContractError("UNUSABLE_PATH", perf_res.get("reason", "Incomplete measurement path"))
            schedule_results[sched_name] = {
                "status": "ok",
                "ending_cash": ledger_res["ending_cash"],
                "ending_holdings": ledger_res["ending_holdings"],
                "ending_equity": ledger_res["ending_equity"],
                "total_fees": ledger_res["total_fees"],
                "executed_notional": ledger_res["executed_notional"],
                "qr_rule_cases": qr_res,
                "qd_fill_model": fill_reports,
                "qd_ledger_check": ledger_res,
                "mv_reference_ledger": mv_res,
                "performance": perf_res,
            }

        # 6. Shared: handoff_check (always verify no-activation gate)
        handoff_cfg = payload.get("handoff")
        if isinstance(handoff_cfg, dict) and "receipt" in handoff_cfg:
            handoff_input = dict(handoff_cfg)
        else:
            handoff_input = {
                "receipt": {
                    "question_id": question_id,
                    "owner": "QD",
                    "recipient": "MV",
                    "version": payload.get("version", "D1"),
                    "intended_use": "isolated_paper_replay",
                    "artifact_locator": locator or "replay",
                    "holds": [],
                    "recipient_reviewed": False,
                    "activation_requested": False,
                },
                "expected": {
                    "required_version": payload.get("version", "D1"),
                    "allow_activation": False,
                },
                "artifact_locator": locator,
            }
        handoff_res = handoff_check(handoff_input)
        if handoff_res["status"] != "ok" and first_failure is None:
            first_failure = handoff_res.get("first_exception")
            failure_status = handoff_res["status"]
            failure_owner = handoff_res.get("next_owner", "MV")

        comparison: dict[str, Any] = {}
        if (
            "daily" in schedule_results
            and "weekly" in schedule_results
            and schedule_results["daily"].get("status") == "ok"
            and schedule_results["weekly"].get("status") == "ok"
        ):
            d_eq = to_decimal(schedule_results["daily"]["ending_equity"], "daily.ending_equity")
            w_eq = to_decimal(schedule_results["weekly"]["ending_equity"], "weekly.ending_equity")
            d_not = to_decimal(schedule_results["daily"]["executed_notional"], "daily.executed_notional")
            w_not = to_decimal(schedule_results["weekly"]["executed_notional"], "weekly.executed_notional")
            d_ret = (d_eq / initial_capital) - Decimal("1")
            w_ret = (w_eq / initial_capital) - Decimal("1")
            comparison = {
                "daily_ending_equity": d_eq,
                "weekly_ending_equity": w_eq,
                "ending_equity_diff_daily_minus_weekly": d_eq - w_eq,
                "daily_total_return": d_ret,
                "weekly_total_return": w_ret,
                "total_return_diff_daily_minus_weekly": d_ret - w_ret,
                "daily_executed_notional": d_not,
                "weekly_executed_notional": w_not,
                "turnover_diff_daily_minus_weekly": (d_not - w_not) / initial_capital,
            }

        overall_status = failure_status or "ok"
        return make_response(
            status=overall_status,
            operation="replay",
            units={"currency": currency, "quantity": "shares", "fee_rate": "decimal"},
            counts={
                "schedules": len(schedules),
                "de_decisions": len(de_decisions),
                "ok_schedules": sum(1 for v in schedule_results.values() if v.get("status") == "ok"),
            },
            first_exception=first_failure,
            next_owner=failure_owner or ("MV" if overall_status == "ok" else "QD"),
            artifact_locator=locator,
            reason=first_failure["message"] if first_failure else "Replay completed across all schedules",
            question_id=question_id,
            activation_allowed=False,
            asof_versions=de_res,
            schedules=schedule_results,
            comparison=comparison,
            handoff_check=handoff_res,
        )
    except ContractError as exc:
        return make_response(
            status="invalid",
            operation="replay",
            counts={},
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner or "RD",
            artifact_locator=locator,
            reason=exc.message,
        )
