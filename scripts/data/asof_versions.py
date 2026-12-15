"""DE · asof_versions: point-in-time observation selection via parameterized SQLite queries."""

from __future__ import annotations

from datetime import datetime
import sqlite3
from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_utc_micros,
)


_SCHEMA_SQL = """
CREATE TABLE observations (
    seq_id INTEGER PRIMARY KEY,
    version_id TEXT,
    instrument TEXT NOT NULL,
    venue TEXT NOT NULL,
    field TEXT NOT NULL,
    event_key TEXT NOT NULL,
    session_id TEXT,
    revision REAL NOT NULL,
    value_repr TEXT,
    is_numeric INTEGER NOT NULL,
    unit TEXT,
    obs_status TEXT NOT NULL,
    is_cancelled INTEGER NOT NULL,
    cancel_scope TEXT NOT NULL,
    event_utc_us INTEGER NOT NULL,
    ready_utc_us INTEGER NOT NULL,
    arrival_utc_us INTEGER,
    effective_start_us INTEGER,
    effective_end_us INTEGER,
    order_seq INTEGER,
    assumed_delay INTEGER NOT NULL
);
"""


def _parse_numeric_repr(val_repr: str | None, is_numeric: int) -> Any:
    """Convert stored string representation back to int/float when numeric."""
    if not is_numeric or val_repr is None:
        return val_repr
    try:
        return int(val_repr)
    except ValueError:
        return float(val_repr)


def _expected_keys_for_decision(
    decision: dict[str, Any],
    calendar: list[dict[str, Any]],
    decision_dt: datetime,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Resolve expected event keys and explicitly closed sessions up to the decision."""
    if "expected_keys" in decision and decision["expected_keys"] is not None:
        return [str(k) for k in decision["expected_keys"]], []

    expected: list[str] = []
    closed: list[dict[str, Any]] = []
    for session in calendar:
        session_id = str(session.get("session_id") or session.get("date") or "")
        if not session_id:
            continue
        close_ts = session.get("close_time")
        if close_ts is not None:
            close_dt = parse_aware_datetime(close_ts, "calendar.close_time")
            if close_dt > decision_dt:
                continue
        else:
            date_str = str(session.get("date") or session_id)
            if date_str > decision_dt.date().isoformat():
                continue

        status = str(session.get("status", "scheduled")).lower()
        if status == "scheduled":
            expected.append(session_id)
        else:
            closed.append({"session_id": session_id, "status": status})
    return expected, closed


def asof_versions(payload: dict[str, Any]) -> dict[str, Any]:
    """Select eligible point-in-time vintages for one or more decisions using parameterized SQL."""
    locator = payload.get("artifact_locator")
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_INPUT", "Input payload must be a JSON object", next_owner="DE")

        observations = payload.get("observations")
        if not isinstance(observations, list):
            raise ContractError("MISSING_FIELD", "Field 'observations' must be a list", next_owner="DE")

        decisions_raw = payload.get("decisions")
        if decisions_raw is None:
            if "decision_time" not in payload:
                raise ContractError(
                    "MISSING_FIELD",
                    "Provide either 'decisions' or 'decision_time'",
                    next_owner="DE",
                )
            decisions_raw = [
                {
                    "decision_id": payload.get("decision_id", "D1"),
                    "decision_time": payload["decision_time"],
                    "expected_keys": payload.get("expected_keys"),
                    "allow_tie_order": payload.get("allow_tie_order", False), "decision_seq": payload.get("decision_seq"),
                }
            ]
        if not isinstance(decisions_raw, list) or not decisions_raw:
            raise ContractError("INVALID_DECISIONS", "Field 'decisions' must be a non-empty list", next_owner="DE")

        calendar = payload.get("calendar") or []
        if not isinstance(calendar, list):
            raise ContractError("INVALID_CALENDAR", "Field 'calendar' must be a list", next_owner="DE")

        policy = payload.get("policy") or {}
        equality_rule = str(policy.get("equality_rule", "strict_before"))
        allow_ordered_tie_global = equality_rule == "allow_ordered_tie"

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            conn.execute(_SCHEMA_SQL)

            insert_sql = """
                INSERT INTO observations (
                    seq_id, version_id, instrument, venue, field, event_key, session_id,
                    revision, value_repr, is_numeric, unit, obs_status, is_cancelled,
                    cancel_scope, event_utc_us, ready_utc_us, arrival_utc_us,
                    effective_start_us, effective_end_us, order_seq, assumed_delay
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """

            rows_to_insert: list[tuple[Any, ...]] = []
            units_seen: set[str] = set()
            assumed_delay_count = 0

            for idx, obs in enumerate(observations):
                if not isinstance(obs, dict):
                    raise ContractError("INVALID_OBSERVATION", f"Observation at index {idx} must be an object", next_owner="DE")
                instrument = str(obs.get("instrument", "DEFAULT"))
                venue = str(obs.get("venue", "DEFAULT"))
                field = str(obs.get("field", "close"))
                event_key = obs.get("event_key") or obs.get("session_id") or obs.get("date")
                if not event_key:
                    raise ContractError("MISSING_EVENT_KEY", f"Observation at index {idx} lacks event_key/session_id", next_owner="DE")
                event_key = str(event_key)

                if "revision" not in obs or obs["revision"] is None:
                    revision = 1.0
                else:
                    revision = float(obs["revision"])

                if "ready_time" not in obs or obs["ready_time"] is None:
                    raise ContractError(
                        "MISSING_TIMESTAMP",
                        f"Observation '{event_key}' revision {revision} is missing ready_time",
                        next_owner="DE",
                        details={"event_key": event_key},
                    )
                ready_dt = parse_aware_datetime(obs["ready_time"], f"observations[{idx}].ready_time")
                ready_us = to_utc_micros(ready_dt)

                event_time_raw = obs.get("event_time") or obs["ready_time"]
                event_dt = parse_aware_datetime(event_time_raw, f"observations[{idx}].event_time")
                event_us = to_utc_micros(event_dt)

                arrival_us = None
                if obs.get("arrival_time") is not None:
                    arrival_us = to_utc_micros(parse_aware_datetime(obs["arrival_time"], f"observations[{idx}].arrival_time"))

                ready_us = max(ready_us, event_us, arrival_us if arrival_us is not None else ready_us)
                eff_start_us = None
                if obs.get("effective_start") is not None:
                    eff_start_us = to_utc_micros(parse_aware_datetime(obs["effective_start"], f"observations[{idx}].effective_start"))

                eff_end_us = None
                if obs.get("effective_end") is not None:
                    eff_end_us = to_utc_micros(parse_aware_datetime(obs["effective_end"], f"observations[{idx}].effective_end"))

                raw_val = obs.get("value")
                is_numeric = 0
                value_repr: str | None = None
                if raw_val is not None:
                    value_repr = str(raw_val)
                    if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
                        is_numeric = 1
                    elif isinstance(raw_val, str):
                        try:
                            float(raw_val)
                            is_numeric = 1
                        except ValueError:
                            is_numeric = 0

                obs_status = str(obs.get("status", "ok")).lower()
                is_cancelled = 1 if (bool(obs.get("is_cancelled", False)) or obs_status == "cancelled") else 0
                cancel_scope = str(obs.get("cancel_scope", "event" if is_cancelled else "none")).lower()
                order_seq = obs.get("order_seq")
                if order_seq is not None:
                    order_seq = int(order_seq)
                assumed_delay = 1 if bool(obs.get("assumed_delay", False)) else 0
                if assumed_delay:
                    assumed_delay_count += 1

                unit = obs.get("unit")
                if unit:
                    units_seen.add(str(unit))

                version_id = str(obs.get("version_id") or obs.get("record_id") or f"{event_key}#r{obs.get('revision', 1)}#{idx}")
                session_id = str(obs.get("session_id") or event_key)

                rows_to_insert.append(
                    (
                        idx,
                        version_id,
                        instrument,
                        venue,
                        field,
                        event_key,
                        session_id,
                        revision,
                        value_repr,
                        is_numeric,
                        unit,
                        obs_status,
                        is_cancelled,
                        cancel_scope,
                        event_us,
                        ready_us,
                        arrival_us,
                        eff_start_us,
                        eff_end_us,
                        order_seq,
                        assumed_delay,
                    )
                )

            conn.executemany(insert_sql, rows_to_insert)

            decision_results: list[dict[str, Any]] = []
            total_selected = 0
            total_rejected = 0
            total_gaps = 0
            first_exception: dict[str, Any] | None = None
            overall_status = "ok"

            conflict_sql = """
                SELECT instrument, venue, field, event_key, revision,
                       COUNT(DISTINCT COALESCE(value_repr, '<NULL>')) AS distinct_vals,
                       COUNT(DISTINCT is_cancelled) AS distinct_cancels
                FROM observations
                WHERE (
                    ready_utc_us < ?
                    OR (ready_utc_us = ? AND (order_seq < ?))
                )
                AND (effective_start_us IS NULL OR effective_start_us <= ?)
                AND (effective_end_us IS NULL OR effective_end_us > ?)
                GROUP BY instrument, venue, field, event_key, revision
                HAVING distinct_vals > 1 OR distinct_cancels > 1
                ORDER BY event_key ASC, revision DESC
            """

            ranked_sql = """
                WITH eligible AS (
                    SELECT *,
                           MAX(CASE WHEN is_cancelled = 1 AND cancel_scope = 'event' THEN 1 ELSE 0 END)
                               OVER (PARTITION BY instrument, venue, field, event_key) AS event_cancelled,
                           ROW_NUMBER() OVER (
                               PARTITION BY instrument, venue, field, event_key
                               ORDER BY revision DESC, ready_utc_us DESC, COALESCE(order_seq, 0) DESC, seq_id DESC
                           ) AS rn
                    FROM observations
                    WHERE (
                        ready_utc_us < ?
                        OR (ready_utc_us = ? AND (order_seq < ?))
                    )
                    AND (effective_start_us IS NULL OR effective_start_us <= ?)
                    AND (effective_end_us IS NULL OR effective_end_us > ?)
                )
                SELECT * FROM eligible
                ORDER BY event_utc_us ASC, event_key ASC, rn ASC
            """

            not_ready_sql = """
                SELECT * FROM observations
                WHERE NOT (
                    (
                        ready_utc_us < ?
                        OR (ready_utc_us = ? AND (order_seq < ?))
                    )
                    AND (effective_start_us IS NULL OR effective_start_us <= ?)
                    AND (effective_end_us IS NULL OR effective_end_us > ?)
                )
                ORDER BY event_key ASC, ready_utc_us ASC, seq_id ASC
            """

            for d_idx, dec in enumerate(decisions_raw):
                if not isinstance(dec, dict):
                    raise ContractError("INVALID_DECISION", f"Decision at index {d_idx} must be an object", next_owner="DE")
                decision_id = str(dec.get("decision_id") or f"D{d_idx + 1}")
                dec_dt = parse_aware_datetime(dec.get("decision_time"), f"decisions[{d_idx}].decision_time")
                dec_us = to_utc_micros(dec_dt)
                allow_tie = dec.get("decision_seq") if (allow_ordered_tie_global or dec.get("allow_tie_order") is True) else None

                conflicts = conn.execute(conflict_sql, (dec_us, dec_us, allow_tie, dec_us, dec_us)).fetchall()
                if conflicts:
                    c = conflicts[0]
                    exc = make_exception(
                        "REVISION_CONFLICT",
                        f"Conflicting values for {c['event_key']} at revision {c['revision']}",
                        decision_id=decision_id,
                        event_key=c["event_key"],
                        revision=c["revision"],
                    )
                    if first_exception is None:
                        first_exception = exc
                    overall_status = "invalid"

                ranked_rows = conn.execute(ranked_sql, (dec_us, dec_us, allow_tie, dec_us, dec_us)).fetchall()
                not_ready_rows = conn.execute(not_ready_sql, (dec_us, dec_us, allow_tie, dec_us, dec_us)).fetchall()

                selected: list[dict[str, Any]] = []
                rejected: list[dict[str, Any]] = []
                cancelled_keys: set[str] = set()
                selected_keys: set[str] = set()

                for row in ranked_rows:
                    key_tuple = row["event_key"]
                    val_parsed: Any = _parse_numeric_repr(row["value_repr"], row["is_numeric"])

                    if row["rn"] == 1:
                        if row["event_cancelled"] == 1 or row["is_cancelled"] == 1:
                            cancelled_keys.add(key_tuple)
                            rejected.append(
                                {
                                    "version_id": row["version_id"],
                                    "event_key": row["event_key"],
                                    "revision": row["revision"],
                                    "value": val_parsed,
                                    "reason": "cancelled",
                                }
                            )
                        else:
                            selected_keys.add(key_tuple)
                            selected.append(
                                {
                                    "version_id": row["version_id"],
                                    "instrument": row["instrument"],
                                    "venue": row["venue"],
                                    "field": row["field"],
                                    "event_key": row["event_key"],
                                    "session_id": row["session_id"],
                                    "revision": int(row["revision"]) if float(row["revision"]).is_integer() else row["revision"],
                                    "value": val_parsed,
                                    "value_str": row["value_repr"],
                                    "unit": row["unit"],
                                    "status": row["obs_status"],
                                    "assumed_delay": bool(row["assumed_delay"]),
                                }
                            )
                    else:
                        rejected.append(
                            {
                                "version_id": row["version_id"],
                                "event_key": row["event_key"],
                                "revision": row["revision"],
                                "value": val_parsed,
                                "reason": "superseded_by_higher_revision",
                            }
                        )

                late_keys: set[str] = set()
                for row in not_ready_rows:
                    ek = row["event_key"]
                    val_parsed = _parse_numeric_repr(row["value_repr"], row["is_numeric"])

                    if row["ready_utc_us"] > dec_us:
                        if ek in selected_keys:
                            reason = "late_revision"
                        else:
                            reason = "late_original"
                            late_keys.add(ek)
                    elif row["ready_utc_us"] == dec_us:
                        reason = "ambiguous_tie_at_cutoff"
                    else:
                        reason = "outside_effective_interval"

                    rejected.append(
                        {
                            "version_id": row["version_id"],
                            "event_key": ek,
                            "revision": row["revision"],
                            "value": val_parsed,
                            "reason": reason,
                        }
                    )

                expected_keys, closed_sessions = _expected_keys_for_decision(dec, calendar, dec_dt)
                gaps: list[dict[str, Any]] = []
                for ek in expected_keys:
                    if ek not in selected_keys:
                        if ek in late_keys:
                            gap_reason = "late_original"
                        elif ek in cancelled_keys:
                            gap_reason = "cancelled"
                        else:
                            gap_reason = "missing_observation"
                        gaps.append({"event_key": ek, "reason": gap_reason})
                        if first_exception is None:
                            code = "LATE_ORIGINAL" if gap_reason == "late_original" else "MISSING_OBSERVATION"
                            first_exception = make_exception(
                                code,
                                f"Required observation '{ek}' unavailable at {decision_id} ({gap_reason})",
                                decision_id=decision_id,
                                event_key=ek,
                                reason=gap_reason,
                            )
                        if overall_status == "ok":
                            overall_status = "insufficient"

                total_selected += len(selected)
                total_rejected += len(rejected)
                total_gaps += len(gaps)

                decision_results.append(
                    {
                        "decision_id": decision_id,
                        "decision_time": dec_dt.isoformat(),
                        "window_complete": len(gaps) == 0 and len(conflicts) == 0,
                        "selected": selected,
                        "rejected": rejected,
                        "gaps": gaps,
                        "closed_sessions": closed_sessions,
                    }
                )

            return make_response(
                status=overall_status,
                operation="asof_versions",
                units={"timestamps": "ISO-8601 UTC/offset", "values": sorted(units_seen) if units_seen else ["price"]},
                counts={
                    "input_observations": len(observations),
                    "decisions": len(decision_results),
                    "selected": total_selected,
                    "rejected": total_rejected,
                    "gaps": total_gaps,
                    "assumed_delays": assumed_delay_count,
                },
                first_exception=first_exception,
                next_owner="DE" if overall_status != "ok" else "QR",
                artifact_locator=locator,
                reason=first_exception["message"] if first_exception else "All required point-in-time vintages resolved",
                decisions=decision_results,
            )
        finally:
            conn.close()
    except ContractError as exc:
        return make_response(
            status="invalid",
            operation="asof_versions",
            counts={"input_observations": len(payload.get("observations", [])) if isinstance(payload, dict) else 0},
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner or "DE",
            artifact_locator=locator if isinstance(payload, dict) else None,
            reason=exc.message,
        )
