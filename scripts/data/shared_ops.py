"""Shared cross-role operations: calendar_plan, sample_audit, manifest, evidence_slice, and impact."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any

from scripts.core.contracts import (
    make_exception,
    parse_aware_datetime,
    sanitize_for_json,
    to_decimal,
    to_utc_micros,
)
from scripts.data.checks import OpError, _require_list, run_op


def _calendar_plan_impl(payload: dict[str, Any]) -> dict[str, Any]:
    cutoff_us = to_utc_micros(parse_aware_datetime(payload.get("cutoff_time"), "cutoff_time"))
    events = _require_list(payload, "events", empty_status="insufficient")
    interval_min = payload.get("interval_minutes")
    interval_us = int(to_decimal(interval_min, "interval_minutes")) * 60_000_000 if interval_min is not None else None
    if interval_us is not None and interval_us <= 0:
        raise OpError("invalid", "INVALID_INTERVAL", "interval_minutes must be > 0", next_owner="QR")

    seen_ids: set[str] = set()
    seen_times: dict[int, bool] = {}
    eligible: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    buckets: dict[str, list[str]] = {}

    sequences = set()
    for ev in events:
        if not isinstance(ev, dict) or "id" not in ev:
            raise OpError("invalid", "INVALID_EVENT", "Each event must be a dict with 'id'", next_owner="DE")
        eid = str(ev["id"])
        if eid in seen_ids:
            raise OpError("invalid", "DUPLICATE_EVENT_ID", f"Duplicate event id {eid}", next_owner="DE")
        seen_ids.add(eid)
        dt = parse_aware_datetime(ev.get("time"), "event.time")
        ev_us = to_utc_micros(dt)
        has_seq = "sequence" in ev and ev["sequence"] is not None
        if ev_us in seen_times and not (has_seq and seen_times[ev_us]):
            raise OpError("invalid", "TIE_WITHOUT_ORDER_PROOF", f"Identical UTC timestamp at {dt.isoformat()} lacks sequence", next_owner="DE")
        seq = ev.get("sequence")
        if has_seq and (not isinstance(seq, int) or (ev_us, seq) in sequences):
            raise OpError("invalid", "BAD_SEQUENCE", "Require a distinct integer sequence within timestamp")
        sequences.add((ev_us, seq))
        seen_times[ev_us] = has_seq

        if interval_us is not None:
            b_start = (ev_us // interval_us) * interval_us
            b_iso = datetime.fromtimestamp(b_start / 1_000_000, tz=timezone.utc).isoformat()
            buckets.setdefault(b_iso, []).append(eid)

        entry = {"id": eid, "utc_time": dt.astimezone(timezone.utc).isoformat()}
        ready = max([ev_us] + [to_utc_micros(parse_aware_datetime(ev[k])) for k in ("ready_time","arrival_time") if ev.get(k)])
        (eligible if ready < cutoff_us else blocked).append(entry)

    purged_labels: list[str] = []
    if "fit_origin" in payload and "labels" in payload:
        origin_us = to_utc_micros(parse_aware_datetime(payload["fit_origin"], "fit_origin"))
        for lbl in _require_list(payload, "labels", empty_status=None):
            out_us = to_utc_micros(parse_aware_datetime(lbl.get("outcome_time"), "label.outcome_time"))
            if lbl.get("available_time"):
                out_us = max(out_us, to_utc_micros(parse_aware_datetime(lbl["available_time"])))
            if out_us >= origin_us:
                purged_labels.append(str(lbl.get("id")))

    dec_count = len(payload["decision_dates"]) if isinstance(payload.get("decision_dates"), list) else len(eligible)
    val_count = len(payload["valuation_dates"]) if isinstance(payload.get("valuation_dates"), list) else len(events)
    return {
        "status": "ok" if eligible else "insufficient",
        "operation": "calendar_plan",
        "units": {"interval": "minutes" if interval_min is not None else "events"},
        "counts": {
            "events": len(events),
            "eligible": len(eligible),
            "blocked": len(blocked),
            "purged_labels": len(purged_labels),
            "decisions": dec_count,
            "valuations": val_count,
        },
        "first_exception": None if eligible else make_exception("NO_ELIGIBLE_EVENTS", "No events eligible at cutoff"),
        "next_owner": "QR" if eligible else "DE",
        "first_usable": eligible[0]["utc_time"] if eligible else None,
        "last_usable": eligible[-1]["utc_time"] if eligible else None,
        "eligible_events": eligible,
        "blocked_events": blocked,
        "buckets": buckets,
        "purged_labels": purged_labels,
    }


def calendar_plan(payload: dict[str, Any]) -> dict[str, Any]:
    """Enforce aware UTC clocks, left-closed bucketing, tie ordering, and label purging."""
    return run_op("calendar_plan", payload, _calendar_plan_impl, default_owner="QR")


def _sample_audit_impl(payload: dict[str, Any]) -> dict[str, Any]:
    for key in ("raw_rows","warmup_rows","unmatched_rows","duplicate_rows","immature_rows","prior_exposure_rows","price_count","signal_window","outcome_horizon","independent_units","required_units"):
        if key in payload:
            number = to_decimal(payload[key], key)
            if number < 0 or number != int(number):
                raise OpError("invalid", "INVALID_COUNT", f"Invalid count {key}")
    raw_rows = int(to_decimal(payload.get("raw_rows"), "raw_rows"))
    if raw_rows < 0:
        raise OpError("invalid", "NEGATIVE_RAW_ROWS", "raw_rows must be >= 0", next_owner="QR")
    warmup = int(to_decimal(payload.get("warmup_rows", 0), "warmup_rows"))
    unmatched = int(to_decimal(payload.get("unmatched_rows", 0), "unmatched_rows"))
    immature = int(to_decimal(payload.get("immature_rows", 0), "immature_rows"))
    duplicates = int(to_decimal(payload.get("duplicate_rows", 0), "duplicate_rows"))
    prior_exp = int(to_decimal(payload.get("prior_exposure_rows", 0), "prior_exposure_rows"))
    if min(warmup, unmatched, immature, duplicates, prior_exp) < 0:
        raise OpError("invalid", "NEGATIVE_EXCLUSION", "Exclusion counts must be >= 0", next_owner="QR")

    usable = raw_rows - warmup - duplicates - unmatched - immature - prior_exp
    if usable < 0:
        raise OpError("invalid", "OVER_EXCLUDED_SAMPLE", f"Exclusions exceed raw_rows ({usable})", next_owner="DE")

    evidence_use = str(payload.get("evidence_use", "development"))
    if evidence_use not in {"fit", "development", "protected_oos", "prospective_paper"}:
        raise OpError("invalid", "INVALID_EVIDENCE_USE", f"Unsupported evidence_use: {evidence_use!r}", next_owner="MV")

    seen_in_sel = bool(payload.get("seen_in_selection", False))
    fresh_oos = 0  # A public calculator has no protected-access history.
    independent = payload.get("independent_units")
    required = payload.get("required_units")
    if independent is not None and int(independent) > usable:
        raise OpError("invalid", "IMPOSSIBLE_COUNT", "Independent units exceed usable observations")
    underpowered = required is not None and (independent is None or int(independent) < int(required))

    mature_origins = None
    if "price_count" in payload and "signal_window" in payload:
        prices = int(to_decimal(payload["price_count"], "price_count"))
        sig_win = int(to_decimal(payload["signal_window"], "signal_window"))
        horizon = int(to_decimal(payload.get("outcome_horizon", 1), "outcome_horizon"))
        if sig_win == 0 or horizon == 0:
            raise OpError("invalid", "INVALID_WINDOW", "Use positive windows and horizons")
        mature_origins = max(0, prices - sig_win - horizon + 1)

    insufficient = usable == 0 or (seen_in_sel and evidence_use == "protected_oos")
    if underpowered or (evidence_use == "protected_oos" and not fresh_oos) or mature_origins == 0:
        insufficient = True
    status = "insufficient" if insufficient else "ok"
    first_exc = (
        make_exception("NO_FRESH_OOS", "Sample seen during selection has zero fresh OOS rows") if seen_in_sel and evidence_use == "protected_oos"
        else make_exception("EMPTY_USABLE_SAMPLE", "Zero usable rows remain after exclusions") if usable == 0
        else make_exception("INSUFFICIENT_SUPPORT", "Review maturity, independent units and access") if insufficient else None
    )
    return {
        "status": status,
        "operation": "sample_audit",
        "independent_units": independent,
        "required_units": required,
        "units": {"rows": "count", "origins": "count"},
        "counts": {"raw_rows": raw_rows, "usable_rows": usable, "fresh_oos_rows": fresh_oos, **({"mature_origins": mature_origins} if mature_origins is not None else {})},
        "first_exception": first_exc,
        "next_owner": "MV" if status == "ok" else "QR",
        "evidence_use": evidence_use,
        "seen_in_selection": seen_in_sel,
        "usable_rows": usable,
        "fresh_oos_rows": fresh_oos,
        "mature_origins": mature_origins,
    }


def sample_audit(payload: dict[str, Any]) -> dict[str, Any]:
    """Reconcile usable sample rows, mature origins, and fresh out-of-sample eligibility."""
    return run_op("sample_audit", payload, _sample_audit_impl, default_owner="QR")


def _manifest_impl(payload: dict[str, Any]) -> dict[str, Any]:
    request = payload.get("request")
    if not isinstance(request, dict):
        raise OpError("invalid", "MISSING_REQUEST", "Field 'request' must be a dict", next_owner="shared")

    if "authorized" in payload and payload["authorized"] is not True:
        raise OpError("invalid", "ACCESS_REVOKED", "Permission revoked; reuse blocked", next_owner="RM")

    parents = payload.get("parents", [])
    if not isinstance(parents, list):
        raise OpError("invalid", "INVALID_PARENTS", "Field 'parents' must be a list", next_owner="DE")
    if any(not isinstance(p, dict) or not p.get("id") for p in parents):
        raise OpError("invalid", "INVALID_PARENTS", "Each parent needs an ID", next_owner="DE")
    missing_parents = [p["id"] for p in parents if p.get("present") is not True]

    canon_req = json.dumps(sanitize_for_json(request), sort_keys=True, separators=(",", ":")).encode("utf-8")
    request_sha256 = hashlib.sha256(canon_req).hexdigest()

    source_raw = payload.get("source_bytes")
    source_sha256 = None
    if source_raw is not None:
        raw_bytes = source_raw if isinstance(source_raw, bytes) else str(source_raw).encode("utf-8")
        source_sha256 = hashlib.sha256(raw_bytes).hexdigest()

    artifacts = payload.get("artifacts", [])
    if not isinstance(artifacts, list):
        raise OpError("invalid", "INVALID_ARTIFACTS", "artifacts must be a list", next_owner="QD")
    artifact_receipts: list[dict[str, Any]] = []
    mismatched_artifacts: list[str] = []
    missing_artifacts: list[str] = []
    for artifact in artifacts:
        if not isinstance(artifact, dict) or not str(artifact.get("id", "")).strip():
            raise OpError("invalid", "INVALID_ARTIFACT", "Each artifact needs a non-empty id", next_owner="QD")
        artifact_id = str(artifact["id"]).strip()
        expected_sha = artifact.get("sha256")
        content = artifact.get("content")
        if expected_sha is not None:
            if not isinstance(expected_sha, str) or re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha) is None:
                raise OpError("invalid", "INVALID_ARTIFACT_SHA256", f"{artifact_id} has an invalid sha256", next_owner="QD")
            expected_sha = expected_sha.lower()
        if content is None:
            if expected_sha is None:
                missing_artifacts.append(artifact_id)
            artifact_receipts.append({"id": artifact_id, "sha256": expected_sha, "present": expected_sha is not None})
            continue
        raw = content if isinstance(content, bytes) else str(content).encode("utf-8")
        actual_sha = hashlib.sha256(raw).hexdigest()
        if expected_sha is not None and actual_sha != expected_sha:
            mismatched_artifacts.append(artifact_id)
        artifact_receipts.append({"id": artifact_id, "sha256": actual_sha, "present": True})

    identity = json.dumps([request_sha256, source_sha256, parents, artifact_receipts], sort_keys=True, separators=(",", ":"))
    combined = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    protected = set(payload.get("protected_keys", [])) | {"secret", "secrets", "password", "token", "protected_outcomes"}
    def redact(value):
        if isinstance(value, list):
            return [redact(x) for x in value]
        if isinstance(value, dict):
            return {k:redact(v) for k,v in value.items() if k.lower() not in protected}
        return value
    public_inventory = redact(request)

    status = "insufficient" if missing_parents or missing_artifacts or mismatched_artifacts else "ok"
    if mismatched_artifacts:
        first_exception = make_exception("ARTIFACT_SHA256_MISMATCH", f"Artifact digest mismatch: {mismatched_artifacts}")
        next_owner = "QD"
    elif missing_artifacts:
        first_exception = make_exception("MISSING_ARTIFACT_DIGEST", f"Missing artifact digest: {missing_artifacts}")
        next_owner = "QD"
    else:
        first_exception = make_exception("MISSING_PARENTS", f"Missing parent(s): {missing_parents}") if missing_parents else None
        next_owner = "DE" if missing_parents else "shared"
    return {
        "status": status,
        "operation": "manifest",
        "units": {"digest": "sha256_hex"},
        "counts": {"parents": len(parents), "missing_parents": len(missing_parents), "public_keys": len(public_inventory), "artifacts": len(artifact_receipts), "missing_artifacts": len(missing_artifacts), "mismatched_artifacts": len(mismatched_artifacts)},
        "first_exception": first_exception,
        "next_owner": next_owner,
        "request_sha256": request_sha256,
        "source_sha256": source_sha256,
        "artifact_receipts": artifact_receipts,
        "manifest_sha256": combined,
        "reusable": False,
        "access": "custodian_required",
        "missing_parents": missing_parents,
        "public_inventory": public_inventory,
    }


def manifest(payload: dict[str, Any]) -> dict[str, Any]:
    """Fingerprint request, source and declared parents. Only the custodian can release a result."""
    return run_op("manifest", payload, _manifest_impl, default_owner="shared")


def _test_run_receipt_impl(payload: dict[str, Any]) -> dict[str, Any]:
    command = payload.get("command")
    if not isinstance(command, str) or not command.strip():
        raise OpError("invalid", "MISSING_TEST_COMMAND", "command is required")
    python_version = payload.get("python_version")
    pytest_version = payload.get("pytest_version")
    if not isinstance(python_version, str) or not python_version.strip():
        raise OpError("invalid", "MISSING_PYTHON_VERSION", "python_version is required")
    if not isinstance(pytest_version, str) or not pytest_version.strip():
        raise OpError("invalid", "MISSING_PYTEST_VERSION", "pytest_version is required")

    passed = payload.get("passed")
    if type(passed) is not bool:
        raise OpError("invalid", "INVALID_TEST_STATUS", "passed must be a boolean")
    tests_passed = int(to_decimal(payload.get("tests_passed"), "tests_passed"))
    subtests_passed = int(to_decimal(payload.get("subtests_passed", 0), "subtests_passed"))
    if tests_passed < 0 or subtests_passed < 0:
        raise OpError("invalid", "NEGATIVE_TEST_COUNT", "Test counts must be nonnegative")

    for field in ("source_digest", "output_digest"):
        digest = payload.get(field)
        if digest is not None and (not isinstance(digest, str) or re.fullmatch(r"[0-9a-fA-F]{64}", digest) is None):
            raise OpError("invalid", f"INVALID_{field.upper()}", f"{field} must be a 64-character sha256")

    source_content = payload.get("source_content")
    source_digest = payload.get("source_digest")
    if source_content is not None:
        raw = source_content if isinstance(source_content, bytes) else str(source_content).encode("utf-8")
        source_digest = hashlib.sha256(raw).hexdigest()

    output_content = payload.get("output_content")
    output_digest = payload.get("output_digest")
    if output_content is not None:
        raw = output_content if isinstance(output_content, bytes) else str(output_content).encode("utf-8")
        output_digest = hashlib.sha256(raw).hexdigest()

    body = {
        "command": command.strip(),
        "python_version": python_version.strip(),
        "pytest_version": pytest_version.strip(),
        "passed": passed,
        "tests_passed": tests_passed,
        "subtests_passed": subtests_passed,
        "source_digest": source_digest,
        "output_digest": output_digest,
    }
    run_digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    status = "ok" if passed else "invalid"
    return {
        "status": status,
        "operation": "test_run_receipt",
        "units": {"tests": "count", "subtests": "count", "digest": "sha256_hex"},
        "counts": {
            "tests_passed": tests_passed,
            "subtests_passed": subtests_passed,
        },
        "first_exception": None if passed else make_exception("TEST_RUN_FAILED", "Pinned test run did not pass"),
        "next_owner": "QD" if not passed else "MV",
        "run_digest": run_digest,
        "receipt": body,
    }


def create_test_receipt(payload: dict[str, Any]) -> dict[str, Any]:
    """Pin exact test command, interpreter, source and output digests."""
    return run_op("test_run_receipt", payload, _test_run_receipt_impl, default_owner="QD")


def _evidence_slice_impl(payload: dict[str, Any]) -> dict[str, Any]:
    rows = _require_list(payload, "rows", empty_status=None)
    allowed_parts = set(payload["allowed_partitions"]) if isinstance(payload.get("allowed_partitions"), list) else None
    req_part = payload.get("requested_partition")
    protected = {"protected", "protected_oos", "prospective_paper", "holdout", "restricted"}
    if str(req_part).strip().lower() in protected or (allowed_parts is not None and req_part is not None and req_part not in allowed_parts):
        raise OpError("invalid", "FORBIDDEN_PARTITION", f"Partition {req_part!r} is forbidden; no counts revealed", next_owner="RM")

    allowed_fields = set(payload["allowed_fields"]) if isinstance(payload.get("allowed_fields"), list) else None
    limit = int(to_decimal(payload.get("example_limit", 10), "example_limit"))
    if limit < 1:
        raise OpError("invalid", "INVALID_LIMIT", "example_limit must be >= 1", next_owner="shared")

    visible: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise OpError("invalid", "INVALID_ROW", "Each row must be a dict", next_owner="DE")
        part = row.get("partition")
        if str(part).strip().lower() in protected:
            continue
        if allowed_parts is not None and part not in allowed_parts:
            continue
        if req_part is not None and part != req_part:
            continue
        if allowed_fields is not None and not {"passed","time","key"} <= allowed_fields:
            raise OpError("invalid", "FIELD_ACCESS", "Filtering needs access to passed, time and key")
        visible.append(row if allowed_fields is None else {k:v for k,v in row.items() if k in allowed_fields})

    if not visible and payload.get("require_non_empty", True):
        raise OpError("insufficient", "EMPTY_SAMPLE", "No visible rows available in slice", next_owner="DE")

    failed_rows = [r for r in visible if not r.get("passed", True)]
    failed_sorted = sorted(failed_rows, key=lambda r: (to_utc_micros(parse_aware_datetime(r.get("time"), "row.time")), str(r.get("key", ""))))
    reasons: dict[str, int] = {}
    for r in failed_sorted:
        reason = str(r.get("reason") or "unspecified")
        reasons[reason] = reasons.get(reason, 0) + 1

    sliced = failed_sorted[:limit]
    examples = [{k: v for k, v in r.items() if k in allowed_fields} if allowed_fields is not None else dict(r) for r in sliced]
    locators = [r.get("locator") for r in sliced if r.get("locator") is not None]
    truncated = len(failed_sorted) > limit
    return {
        "status": "ok",
        "operation": "evidence_slice",
        "units": {"rows": "count"},
        "counts": {"total": len(visible), "matched": len(visible) - len(failed_rows), "failed": len(failed_rows), "returned": len(examples)},
        "first_exception": None,
        "next_owner": "shared",
        "truncated": truncated,
        "failure_reasons": reasons,
        "examples": examples,
        "locators": locators,
    }


def evidence_slice(payload: dict[str, Any]) -> dict[str, Any]:
    """Filter visible partitions, group failures by reason, and return bounded sorted examples."""
    return run_op("evidence_slice", payload, _evidence_slice_impl, default_owner="shared")


def _impact_impl(payload: dict[str, Any]) -> dict[str, Any]:
    roots = _require_list(payload, "roots", empty_status="invalid")
    nodes = payload.get("nodes")
    if not isinstance(nodes, dict):
        raise OpError("invalid", "MISSING_NODES", "Field 'nodes' must be a dict", next_owner="shared")

    paths_by_node: dict[str, list[list[str]]] = {}
    unresolved: list[dict[str, str]] = []

    def _dfs(node_id: str, path: list[str], on_path: set[str]) -> None:
        meta = nodes.get(node_id)
        if not isinstance(meta, dict) or meta.get("present", True) is False:
            unresolved.append({"node": node_id, "reason": "MISSING_NODE"})
            return
        paths_by_node.setdefault(node_id, []).append(list(path))
        for child in meta.get("children", []):
            cid = str(child)
            if cid in on_path:
                unresolved.append({"node": cid, "reason": "CYCLE_DETECTED"})
                continue
            on_path.add(cid)
            path.append(cid)
            _dfs(cid, path, on_path)
            path.pop()
            on_path.remove(cid)

    for root in roots:
        rid = str(root)
        _dfs(rid, [rid], {rid})

    affected = sorted(paths_by_node.keys(), key=lambda n: (0 if nodes.get(n, {}).get("active", False) else 1, n))
    priority_active = [n for n in affected if nodes.get(n, {}).get("active", False)]
    owners = sorted({str(nodes[n]["owner"]) for n in affected if n in nodes and nodes[n].get("owner")})
    status = "invalid" if unresolved else "ok"
    return {
        "status": status,
        "operation": "impact",
        "units": {"nodes": "count"},
        "counts": {"affected": len(affected), "priority_active": len(priority_active), "unresolved": len(unresolved)},
        "first_exception": make_exception(unresolved[0]["reason"], f"Unresolved lineage at {unresolved[0]['node']}") if unresolved else None,
        "next_owner": owners[0] if owners else "shared",
        "affected_nodes": affected,
        "priority_active": priority_active,
        "paths": paths_by_node,
        "owners": owners,
        "unresolved_links": unresolved,
    }


def impact(payload: dict[str, Any]) -> dict[str, Any]:
    """Traverse parent-to-child dependencies, prioritize active versions, and flag cycles or missing runs."""
    return run_op("impact", payload, _impact_impl, default_owner="shared")
