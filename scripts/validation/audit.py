"""Model validator independent audit operations: selection, replay, paired bounds, boundaries, and Sharpe."""

from __future__ import annotations

from decimal import Decimal
import itertools
import math
from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_decimal,
)

EULER_GAMMA = 0.5772156649015329
CONTINUOUS_FIELDS = frozenset({"price", "fill_price", "fee", "fees", "balance", "cash", "period_score", "score", "value", "return"})


def _fail(operation: str, exc: ContractError, locator: str | None, next_owner: str = "MV", status: str = "invalid") -> dict[str, Any]:
    return make_response(
        status=status,
        operation=operation,
        first_exception=make_exception(exc.code, exc.message, **exc.details),
        next_owner=exc.next_owner or next_owner,
        artifact_locator=locator,
        reason=exc.message,
    )


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    if not (0.0 < p < 1.0):
        raise ContractError("INVALID_PROBABILITY", f"Probability must be in (0, 1), got {p}")
    lo, hi = -12.0, 12.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if _norm_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _quantile_linear(sorted_vals: list[float], q: float) -> float:
    if not (0.0 <= q <= 1.0):
        raise ContractError("INVALID_QUANTILE", f"Quantile must be in [0, 1], got {q}")
    n = len(sorted_vals)
    if n == 0:
        raise ContractError("EMPTY_QUANTILE_VECTOR", "Quantile requires at least one draw")
    if n == 1:
        return sorted_vals[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def mv_selection_audit(payload: dict[str, Any]) -> dict[str, Any]:
    """Audit candidate genealogy, attempts, exposure logs, and selection rule compliance."""
    if not isinstance(payload, dict):
        return _fail("mv_selection_audit", ContractError("INVALID_PAYLOAD", "Payload must be a dict"), None)
    locator = payload.get("artifact_locator")
    try:
        brief = payload.get("brief")
        candidates = payload.get("candidates")
        attempts = payload.get("attempts")
        if not isinstance(brief, dict) or not isinstance(candidates, list) or not isinstance(attempts, list):
            raise ContractError("INVALID_INPUT", "Fields 'brief', 'candidates' (list), and 'attempts' (list) are required")
        selected_id = brief.get("selected_candidate_id")
        selected_at = parse_aware_datetime(brief.get("selected_at"), "brief.selected_at")
        permitted_splits = set(brief.get("permitted_split_ids") or [])
        cand_map = {str(c["candidate_id"]): c for c in candidates if isinstance(c, dict) and c.get("candidate_id")}
        if len(cand_map) != len(candidates):
            raise ContractError("DUPLICATE_CANDIDATE", "Candidates must have unique non-empty 'candidate_id'")
    except (ContractError, KeyError, TypeError) as exc:
        err = exc if isinstance(exc, ContractError) else ContractError("INVALID_INPUT", str(exc))
        return _fail("mv_selection_audit", err, locator)

    exposure_log = payload.get("exposure_log")
    if exposure_log is None:
        return make_response(
            status="insufficient",
            operation="mv_selection_audit",
            counts={"variants": len({c.get("rule_id", c["candidate_id"]) for c in candidates}), "attempts": len(attempts)},
            first_exception=make_exception("MISSING_EXPOSURE_LOG", "Missing exposure_log leaves freshness unverified"),
            next_owner="RD",
            artifact_locator=locator,
            eligible_use="unverified",
            exceptions=[],
            first_conflict=None,
        )
    if not isinstance(exposure_log, list):
        return _fail("mv_selection_audit", ContractError("INVALID_EXPOSURE_LOG", "exposure_log must be a list"), locator)

    attempt_cands: set[str] = set()
    retries = 0
    best_permitted: dict[str, float] = {}
    if not isinstance(exposure_log,list):
        return _fail("mv_selection_audit", ContractError("INVALID_LOG", "Require a dated exposure log"), locator)
    seen_attempts = set()
    for idx, att in enumerate(attempts):
        if not isinstance(att, dict) or not att.get("attempt_id") or not att.get("candidate_id"):
            return _fail("mv_selection_audit", ContractError("INVALID_ATTEMPT", f"Attempt at {idx} missing ids"), locator)
        if att["attempt_id"] in seen_attempts:
            return _fail("mv_selection_audit", ContractError("DUPLICATE_ATTEMPT", "Repeated attempt ID"), locator)
        seen_attempts.add(att["attempt_id"])
        cid = str(att["candidate_id"])
        attempt_cands.add(cid)
        if att.get("is_retry"):
            retries += 1
        split_id = att.get("split_id")
        if att.get("status", "completed") not in {"completed","ok","success"} or att.get("eligible",True) is not True:
            continue
        if att.get("completed_at") and parse_aware_datetime(att["completed_at"]) > selected_at:
            continue
        if split_id in permitted_splits and att.get("score") is not None:
            sc = float(to_decimal(att["score"], f"attempts[{idx}].score"))
            if cid not in best_permitted or sc > best_permitted[cid]:
                best_permitted[cid] = sc

    unmatched_brief = sorted(set(cand_map.keys()) - attempt_cands)
    unmatched_attempts = sorted(attempt_cands - set(cand_map.keys()))
    exceptions: list[dict[str, Any]] = []
    if selected_id not in cand_map or selected_id not in best_permitted:
        exceptions.append(make_exception("INVALID_SELECTION", "Selection needs a registered ID and a completed permitted score"))
    for cid in unmatched_brief:
        exceptions.append(make_exception("UNMATCHED_CANDIDATE", f"Candidate {cid!r} has no attempts", candidate_id=cid))
    for cid in unmatched_attempts:
        exceptions.append(make_exception("UNMATCHED_ATTEMPT", f"Attempt references unknown candidate {cid!r}", candidate_id=cid))

    for idx, exp in enumerate(exposure_log):
        if not isinstance(exp, dict):
            return _fail("mv_selection_audit", ContractError("INVALID_EXPOSURE", f"Exposure entry {idx} must be a dict"), locator)
        try:
            acc_dt = parse_aware_datetime(exp.get("accessed_at"), f"exposure_log[{idx}].accessed_at")
        except ContractError as exc:
            return _fail("mv_selection_audit", exc, locator)
        sp = exp.get("split_id")
        if sp not in permitted_splits and acc_dt <= selected_at:
            exceptions.append(make_exception("OOS_EXPOSURE_BEFORE_SELECTION", f"Split {sp!r} accessed before selection", candidate_id=exp.get("candidate_id"), split_id=sp, accessed_at=acc_dt.isoformat()))

    if brief.get("selection_rule") == "max_score" and best_permitted:
        top_cid = max(best_permitted, key=lambda k: best_permitted[k])
        if selected_id != top_cid:
            exceptions.append(make_exception("SELECTION_RULE_MISMATCH", f"Selected {selected_id!r} != max_score permitted candidate {top_cid!r}", expected=top_cid, observed=selected_id))

    variants = len({c.get("rule_id", c["candidate_id"]) for c in candidates})
    first_conflict = exceptions[0] if exceptions else None
    status = "invalid" if exceptions else "ok"
    return make_response(
        status=status,
        operation="mv_selection_audit",
        counts={
            "variants": variants,
            "attempts": len(attempts),
            "retries": retries,
            "unmatched_brief": len(unmatched_brief),
            "unmatched_attempts": len(unmatched_attempts),
            "exposures": len(exposure_log),
            "conflicts": len(exceptions),
        },
        first_exception=first_conflict,
        next_owner="RD" if exceptions else None,
        artifact_locator=locator,
        first_conflict=first_conflict,
        exceptions=exceptions,
        eligible_use="development_only" if exceptions else "independent_oos",
    )


def _index_replay(events: list[dict[str, Any]], label: str) -> tuple[list[tuple[Any, ...]], dict[tuple[Any, ...], tuple[int, dict[str, Any]]]]:
    order: list[tuple[Any, ...]] = []
    by_key: dict[tuple[Any, ...], tuple[int, dict[str, Any]]] = {}
    for idx, ev in enumerate(events):
        if not isinstance(ev, dict):
            raise ContractError("INVALID_EVENT", f"{label} event at {idx} must be a dict")
        key = (ev.get("path"), ev.get("session"), ev.get("sequence"), ev.get("id"))
        if any(p is None for p in key):
            raise ContractError("MISSING_REPLAY_KEY", f"{label} event at {idx} requires path, session, sequence, id")
        if key in by_key:
            raise ContractError("DUPLICATE_REPLAY_KEY", f"Duplicate key {key} in {label}")
        by_key[key] = (idx, ev)
        order.append(key)
    return order, by_key


def mv_replay_diff(payload: dict[str, Any]) -> dict[str, Any]:
    """Independently compare baseline and candidate replay traces, branch counts, and continuous tolerances."""
    if not isinstance(payload, dict):
        return _fail("mv_replay_diff", ContractError("INVALID_PAYLOAD", "Payload must be a dict"), None)
    locator = payload.get("artifact_locator")
    try:
        baseline = payload.get("baseline")
        candidate = payload.get("candidate")
        if not isinstance(baseline, list) or not isinstance(candidate, list):
            raise ContractError("INVALID_INPUT", "Fields 'baseline' and 'candidate' must be lists")
        abs_tol = to_decimal(payload.get("abs_tol", 0), "abs_tol")
        rel_tol = to_decimal(payload.get("rel_tol", 0), "rel_tol")
        b_order, b_map = _index_replay(baseline, "baseline")
        c_order, c_map = _index_replay(candidate, "candidate")
    except ContractError as exc:
        return _fail("mv_replay_diff", exc, locator)

    mismatches: list[dict[str, Any]] = []
    req_branches = payload.get("required_branches") or []
    b_branches = payload.get("baseline_branches") or {}
    c_branches = payload.get("candidate_branches") or {}
    for br in req_branches:
        if br not in c_branches:
            mismatches.append({"type": "MISSING_BRANCH_COUNTER", "branch": br, "expected": b_branches.get(br), "observed": None})
        elif br in b_branches and b_branches[br] != c_branches[br]:
            mismatches.append({"type": "BRANCH_COUNT_MISMATCH", "branch": br, "expected": b_branches[br], "observed": c_branches[br]})

    missing = [k for k in b_order if k not in c_map]
    extra = [k for k in c_order if k not in b_map]
    for k in missing:
        mismatches.append({"type": "MISSING_EVENT", "key": list(k), "position": b_map[k][0]})
    for k in extra:
        mismatches.append({"type": "EXTRA_EVENT", "key": list(k), "position": c_map[k][0]})

    shared_b = [k for k in b_order if k in c_map]
    shared_c = [k for k in c_order if k in b_map]
    reordered = 0
    for pos, (bk, ck) in enumerate(zip(shared_b, shared_c)):
        if bk != ck:
            reordered += 1
            mismatches.append({"type": "REORDERED_EVENT", "position": pos, "expected": list(bk), "observed": list(ck)})
            break

    worst_error = Decimal("0")
    differing = 0
    for k in shared_b:
        b_idx, b_ev = b_map[k]
        c_idx, c_ev = c_map[k]
        for field in sorted(set(b_ev.keys()) | set(c_ev.keys())):
            bv, cv = b_ev.get(field), c_ev.get(field)
            if field in CONTINUOUS_FIELDS and isinstance(bv, (int, float)) and isinstance(cv, (int, float)) and not isinstance(bv, bool) and not isinstance(cv, bool):
                bd, cd = to_decimal(bv, field), to_decimal(cv, field)
                err = abs(cd - bd)
                worst_error = max(worst_error, err)
                if err > abs_tol + rel_tol * abs(bd):
                    differing += 1
                    mismatches.append({"type": "VALUE_MISMATCH", "key": list(k), "field": field, "expected": bv, "observed": cv, "error": err})
            elif bv != cv:
                differing += 1
                mismatches.append({"type": "EXACT_MISMATCH", "key": list(k), "field": field, "expected": bv, "observed": cv})

    first_mm = mismatches[0] if mismatches else None
    status = "invalid" if mismatches else "ok"
    return make_response(
        status=status,
        operation="mv_replay_diff",
        units={"tolerance": "abs+rel"},
        counts={
            "baseline_events": len(baseline),
            "candidate_events": len(candidate),
            "matched": len(shared_b),
            "missing": len(missing),
            "extra": len(extra),
            "reordered": reordered,
            "differing": differing,
        },
        first_exception=make_exception(first_mm["type"], "Replay divergence detected", **first_mm) if first_mm else None,
        next_owner="QD" if mismatches else None,
        artifact_locator=locator,
        first_mismatch=first_mm,
        worst_error=worst_error,
        mismatches=mismatches,
    )


def _paired_draws(payload: dict[str, Any], weeks: int) -> tuple[int, list[list[int]] | None]:
    """Validate every supplied coordinate before comparing them (True == 1 == 1.0)."""
    base = payload.get("index_base", 1)
    if type(base) is not int or base not in (0, 1):
        raise ContractError("INVALID_INDEX_BASE", "index_base must be the integer 0 or 1")
    paired = None
    for key in ("draw_indices", "turnover_draw_indices", "net_draw_indices"):
        if key not in payload:
            continue
        draws = payload[key]
        if not isinstance(draws, list) or not draws:
            raise ContractError("INVALID_DRAW_INDICES", f"{key} must be a non-empty list of index lists")
        for row, draw in enumerate(draws):
            if not isinstance(draw, list) or len(draw) != weeks:
                raise ContractError("INVALID_DRAW_LENGTH", f"{key}[{row}] must have {weeks} entries")
            for col, pos in enumerate(draw):
                if type(pos) is not int:
                    raise ContractError("INVALID_DRAW_INDEX", f"{key}[{row}][{col}] must be an integer")
                if not base <= pos < base + weeks:
                    raise ContractError("INDEX_OUT_OF_RANGE", f"{key}[{row}][{col}] must be in [{base}, {base + weeks - 1}]")
        if (paired is None and key == "net_draw_indices") or (paired is not None and draws != paired):
            raise ContractError("INDEX_MISMATCH", "Both coordinates need the same draw indices")
        paired = draws
    return base, paired


def mv_paired_bounds(payload: dict[str, Any]) -> dict[str, Any]:
    """Verify paired daily-vs-weekly differences, calendar completeness, draw indices, and quantile bounds."""
    if not isinstance(payload, dict):
        return _fail("mv_paired_bounds", ContractError("INVALID_PAYLOAD", "Payload must be a dict"), None)
    locator = payload.get("artifact_locator")
    if payload.get("calendar_complete") is False:
        return _fail("mv_paired_bounds", ContractError("INCOMPLETE_CALENDAR", "Calendar completeness check failed"), locator, status="insufficient")
    if payload.get("path_reset") is True:
        return _fail("mv_paired_bounds", ContractError("PATH_RESET", "Trading path reset invalidates paired comparison"), locator)
    try:
        if "daily_starting_capital" in payload and "weekly_starting_capital" in payload:
            if to_decimal(payload["daily_starting_capital"], "daily_starting_capital") != to_decimal(payload["weekly_starting_capital"], "weekly_starting_capital"):
                raise ContractError("CAPITAL_MISMATCH", "Daily and weekly starting capital must match")

        vectors: list[tuple[Decimal, Decimal]] = []
        if "weekly_vectors" in payload:
            raw_vecs = payload["weekly_vectors"]
            if not isinstance(raw_vecs, list) or not raw_vecs:
                raise ContractError("INVALID_VECTORS", "weekly_vectors must be a non-empty list")
            for idx, v in enumerate(raw_vecs):
                if not isinstance(v, (list, tuple)) or len(v) != 2:
                    raise ContractError("INVALID_VECTOR_ITEM", f"weekly_vectors[{idx}] must be a 2-element [turnover, net] pair")
                vectors.append((to_decimal(v[0], f"v[{idx}][0]"), to_decimal(v[1], f"v[{idx}][1]")))
        elif "daily" in payload and "weekly" in payload:
            daily, weekly = payload["daily"], payload["weekly"]
            if not isinstance(daily, list) or not isinstance(weekly, list) or not daily:
                raise ContractError("INVALID_SERIES", "daily and weekly must be non-empty lists")
            d_map = {str(r["date"]): r for r in daily}
            w_map = {str(r["date"]): r for r in weekly}
            if len(d_map) != len(daily) or len(w_map) != len(weekly):
                raise ContractError("DUPLICATE_DATE", "Repeated dates cannot identify a pair")
            if set(d_map.keys()) != set(w_map.keys()):
                raise ContractError("UNMATCHED_DATES", "Daily and weekly dates must match exactly")
            from datetime import date
            previous = None
            for dt in sorted(d_map.keys()):
                try:
                    monday = date.fromisoformat(dt)
                except ValueError as err:
                    raise ContractError("INVALID_DATE", "Use ISO dates on matched weekly aggregates") from err
                start = monday.toordinal() - monday.weekday()
                if previous is not None and start - previous != 7:
                    raise ContractError("INVALID_WEEK", "Require one matched aggregate per consecutive ISO week")
                previous = start
                t_diff = to_decimal(d_map[dt]["turnover"], "daily.turnover") - to_decimal(w_map[dt]["turnover"], "weekly.turnover")
                n_diff = to_decimal(w_map[dt]["net_return"], "weekly.net_return") - to_decimal(d_map[dt]["net_return"], "daily.net_return")
                vectors.append((t_diff, n_diff))
        else:
            raise ContractError("MISSING_INPUTS", "Provide either 'weekly_vectors' or both 'daily' and 'weekly'")

        base, draw_indices = _paired_draws(payload, len(vectors))
        q_lo = float(to_decimal(payload.get("quantile_low", "0.025"), "quantile_low"))
        q_hi = float(to_decimal(payload.get("quantile_high", "0.975"), "quantile_high"))
    except (ContractError, KeyError, TypeError) as exc:
        err = exc if isinstance(exc, ContractError) else ContractError("INVALID_INPUT", str(exc))
        return _fail("mv_paired_bounds", err, locator)

    if not 0 <= q_lo < q_hi <= 1:
        return _fail("mv_paired_bounds", ContractError("INVALID_QUANTILES", "Check lower and upper probabilities"), locator)
    total_t = sum((v[0] for v in vectors), Decimal("0"))
    total_n = sum((v[1] for v in vectors), Decimal("0"))
    w_count = len(vectors)

    draw_totals: list[list[Decimal]] = []
    bounds: dict[str, list[float]] | None = None
    if draw_indices is not None:
        t_vals: list[float] = []
        n_vals: list[float] = []
        for draw in draw_indices:
            dt_sum, dn_sum = Decimal("0"), Decimal("0")
            for pos in draw:
                adj = pos - base
                dt_sum += vectors[adj][0]
                dn_sum += vectors[adj][1]
            draw_totals.append([dt_sum, dn_sum])
            t_vals.append(float(dt_sum))
            n_vals.append(float(dn_sum))
        t_vals.sort()
        n_vals.sort()
        bounds = {
            "turnover": [_quantile_linear(t_vals, q_lo), _quantile_linear(t_vals, q_hi)],
            "net": [_quantile_linear(n_vals, q_lo), _quantile_linear(n_vals, q_hi)],
        }

    return make_response(
        status="ok",
        operation="mv_paired_bounds",
        units={"turnover": "turnover_multiples", "net": "bp"},
        counts={"usable_weeks": w_count, "draws": len(draw_totals), "excluded_keys": len(payload.get("excluded_keys") or [])},
        first_exception=None,
        next_owner=None,
        artifact_locator=locator,
        totals=[total_t, total_n],
        usable_weeks=w_count,
        excluded_keys=list(payload.get("excluded_keys") or []),
        draw_totals=draw_totals,
        bounds=bounds,
        differences=vectors,
    )


def _eval_boundary_case(case: dict[str, Any], other_passed: bool) -> tuple[str, list[str]]:
    tb = case.get("turnover_bounds")
    nb = case.get("net_bounds")
    if not isinstance(tb, (list, tuple)) or len(tb) != 2 or not isinstance(nb, (list, tuple)) or len(nb) != 2:
        raise ContractError("INVALID_BOUNDS", "turnover_bounds and net_bounds must be 2-element [low, high] lists")
    t_lo, t_hi = to_decimal(tb[0], "turnover_bounds[0]"), to_decimal(tb[1], "turnover_bounds[1]")
    n_lo, n_hi = to_decimal(nb[0], "net_bounds[0]"), to_decimal(nb[1], "net_bounds[1]")
    if t_lo > t_hi or n_lo > n_hi:
        raise ContractError("REVERSED_BOUNDS", "Lower bound cannot exceed upper bound")
    failed_preds: list[str] = []
    if not (t_lo > 0):
        failed_preds.append("turnover_lower_gt_zero")
    if not (n_lo >= 0):
        failed_preds.append("net_lower_ge_zero")
    if t_hi <= 0 or n_hi < 0:
        return "Rejected", failed_preds
    if other_passed and t_lo > 0 and n_lo >= 0:
        return "Supported", failed_preds
    return "Inconclusive", failed_preds


def mv_boundary_cases(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate replay decision boundary predicates on unrounded turnover and net return bounds."""
    if not isinstance(payload, dict):
        return _fail("mv_boundary_cases", ContractError("INVALID_PAYLOAD", "Payload must be a dict"), None)
    locator = payload.get("artifact_locator")
    other_passed = payload.get("other_checks_passed", False)
    if type(other_passed) is not bool:
        return _fail("mv_boundary_cases", ContractError("INVALID_CLEARANCE", "Require a boolean flag"), locator)
    cases = payload.get("cases")
    if cases is None:
        cases = [{"case_id": "default", "turnover_bounds": payload.get("turnover_bounds"), "net_bounds": payload.get("net_bounds"), "expected": payload.get("expected")}]
    if not isinstance(cases, list) or not cases:
        return _fail("mv_boundary_cases", ContractError("INVALID_CASES", "Field 'cases' must be a non-empty list"), locator)

    results: list[dict[str, Any]] = []
    failed_case_ids: list[str] = []
    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            return _fail("mv_boundary_cases", ContractError("INVALID_CASE", f"Case at {idx} must be a dict"), locator)
        cid = str(case.get("case_id", f"case_{idx}"))
        try:
            verdict, failed_preds = _eval_boundary_case(case, other_passed)
        except ContractError as exc:
            return _fail("mv_boundary_cases", exc, locator)
        expected = case.get("expected")
        if expected is not None and verdict != expected:
            failed_case_ids.append(cid)
        results.append({"case_id": cid, "verdict": verdict, "expected": expected, "failed_predicates": failed_preds})

    status = "invalid" if failed_case_ids else "ok"
    first_exc = make_exception("BOUNDARY_CASE_FAILED", f"Failed boundary cases: {failed_case_ids}", failed_case_ids=failed_case_ids) if failed_case_ids else None
    return make_response(
        status=status,
        operation="mv_boundary_cases",
        units={"turnover": "turnover_multiples", "net": "bp"},
        counts={"cases": len(results), "failed": len(failed_case_ids)},
        first_exception=first_exc,
        next_owner="MV" if failed_case_ids else None,
        artifact_locator=locator,
        verdict=results[0]["verdict"] if len(results) == 1 else None,
        failed_case_ids=failed_case_ids,
        results=results,
    )


def _cscv_pbo(matrix: Any) -> dict[str, Any]:
    if not isinstance(matrix, list) or not matrix:
        raise ContractError("INVALID_BLOCK_MATRIX", "block_matrix requires >=2 variants and an even number >=2 of equal blocks")
    if any(not isinstance(row, list) for row in matrix):
        raise ContractError("INVALID_BLOCK_MATRIX", "block_matrix requires >=2 variants and an even number >=2 of equal blocks")
    m = len(matrix)
    b = len(matrix[0])
    if m < 2 or b < 2 or b % 2 != 0 or any(len(row) != b for row in matrix):
        raise ContractError("INVALID_BLOCK_MATRIX", "block_matrix requires >=2 variants and an even number >=2 of equal blocks")
    finite_matrix: list[list[float]] = []
    for row_index, row in enumerate(matrix):
        finite_row: list[float] = []
        for block_index, value in enumerate(row):
            try:
                dec = to_decimal(value, f"block_matrix[{row_index}][{block_index}]")
            except ContractError as exc:
                raise ContractError(
                    "INVALID_BLOCK_MATRIX",
                    f"block_matrix[{row_index}][{block_index}] must be a finite number",
                ) from exc
            converted = float(dec)
            if not math.isfinite(converted):
                raise ContractError(
                    "INVALID_BLOCK_MATRIX",
                    f"block_matrix[{row_index}][{block_index}] must be finite",
                )
            finite_row.append(converted)
        finite_matrix.append(finite_row)
    matrix = finite_matrix
    half = b // 2
    all_idx = set(range(b))
    nonpos = 0
    splits = 0

    def finite_mean(values: list[float]) -> float:
        try:
            mean = math.fsum(values) / len(values)
        except (FloatingPointError, OverflowError) as exc:
            raise ContractError(
                "INVALID_BLOCK_MATRIX",
                "block_matrix arithmetic mean overflowed",
            ) from exc
        if not math.isfinite(mean):
            raise ContractError(
                "INVALID_BLOCK_MATRIX",
                "block_matrix arithmetic means must be finite",
            )
        return mean

    for is_blocks in itertools.combinations(range(b), half):
        oos_blocks = sorted(all_idx - set(is_blocks))
        is_means = [finite_mean([matrix[v][k] for k in is_blocks]) for v in range(m)]
        best_v = max(range(m), key=lambda v: is_means[v])
        oos_means = [finite_mean([matrix[v][k] for k in oos_blocks]) for v in range(m)]
        best_oos = oos_means[best_v]
        rank = 1 + sum(1 for val in oos_means if val < best_oos)
        w = rank / (m + 1)
        logit = math.log(w / (1.0 - w))
        if logit <= 0.0:
            nonpos += 1
        splits += 1
    return {"splits": splits, "nonpositive_logits": nonpos, "pbo": nonpos / splits}


def mv_sharpe(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute period Sharpe, dependence-adjusted S_q, PSR(b), DSR, and optional CSCV overfitting."""
    if not isinstance(payload, dict):
        return _fail("mv_sharpe", ContractError("INVALID_PAYLOAD", "Payload must be a dict"), None)
    locator = payload.get("artifact_locator")
    try:
        if "returns" in payload and payload["returns"] is not None:
            raw = payload["returns"]
            if not isinstance(raw, list) or len(raw) < 2:
                raise ContractError("INSUFFICIENT_RETURNS", "At least 2 excess return observations are required")
            rets = [float(to_decimal(x, "returns")) for x in raw]
            t_obs = len(rets)
            mean = sum(rets) / t_obs
            var = sum((x - mean) ** 2 for x in rets) / (t_obs - 1)
            if var <= 0.0:
                return _fail("mv_sharpe", ContractError("ZERO_VARIANCE", "Zero return variance; Sharpe is undefined"), locator, status="undefined")
            sd = math.sqrt(var)
            sharpe = mean / sd
            m2 = sum((x - mean) ** 2 for x in rets) / t_obs
            skew = float(payload["skewness"]) if "skewness" in payload else (sum((x - mean) ** 3 for x in rets) / t_obs) / (m2 ** 1.5)
            kurt = float(payload["kurtosis"]) if "kurtosis" in payload else (sum((x - mean) ** 4 for x in rets) / t_obs) / (m2 ** 2)
        else:
            sharpe = float(to_decimal(payload.get("sharpe"), "sharpe"))
            t_obs = int(payload.get("n_obs", 0))
            if t_obs < 2:
                raise ContractError("INSUFFICIENT_OBS", "n_obs must be >= 2")
            skew = float(to_decimal(payload.get("skewness", 0), "skewness"))
            kurt = float(to_decimal(payload.get("kurtosis", 3), "kurtosis"))

        benchmark = float(to_decimal(payload.get("benchmark", 0), "benchmark"))
        v_psr = 1.0 - skew * sharpe + ((kurt - 1.0) / 4.0) * (sharpe ** 2)
        if v_psr <= 0.0:
            return _fail("mv_sharpe", ContractError("NONPOSITIVE_PSR_VARIANCE", "PSR denominator variance is nonpositive"), locator, status="undefined")
        psr = _norm_cdf(((sharpe - benchmark) * math.sqrt(t_obs - 1)) / math.sqrt(v_psr))

        sq = None
        if "q" in payload and payload["q"] is not None:
            q = int(payload["q"])
            lags = [float(to_decimal(r, "lag_correlations")) for r in (payload.get("lag_correlations") or [])]
            if q < 2 or len(lags) != q - 1 or any(abs(r) > 1.0 for r in lags):
                raise ContractError("INVALID_LAGS", "q >= 2 requires q-1 lag correlations in [-1, 1]")
            denom = 1.0 + 2.0 * sum((1.0 - (k + 1) / q) * lags[k] for k in range(q - 1))
            if denom <= 0.0:
                return _fail("mv_sharpe", ContractError("NONPOSITIVE_LAG_DENOM", "Dependence adjustment denominator is nonpositive"), locator, status="undefined")
            sq = sharpe * math.sqrt(q / denom)

        b_n = None
        dsr = None
        if "trial_sharpes" in payload and payload["trial_sharpes"] is not None:
            ts = [float(to_decimal(x, "trial_sharpes")) for x in payload["trial_sharpes"]]
            n_trials = len(ts)
            if n_trials > 1:
                t_mean = sum(ts) / n_trials
                trial_std = math.sqrt(sum((x - t_mean) ** 2 for x in ts) / (n_trials - 1))
            else:
                trial_std = 0.0
        else:
            n_trials = int(payload.get("n_trials", 1))
            trial_std = float(to_decimal(payload.get("trial_std", 0), "trial_std"))

        if n_trials > 1 and trial_std > 0.0:
            b_n = trial_std * ((1.0 - EULER_GAMMA) * _norm_ppf(1.0 - 1.0 / n_trials) + EULER_GAMMA * _norm_ppf(1.0 - 1.0 / (math.e * n_trials)))
            dsr = _norm_cdf(((sharpe - b_n) * math.sqrt(t_obs - 1)) / math.sqrt(v_psr))

        cscv = _cscv_pbo(payload["block_matrix"]) if payload.get("block_matrix") is not None else None
        derived_values = (sharpe, skew, kurt, psr, benchmark, sq, b_n, dsr)
        if any(value is not None and not math.isfinite(value) for value in derived_values):
            raise ContractError("NUMERIC_OVERFLOW", "Sharpe audit produced a non-finite result")
        if cscv is not None and any(not math.isfinite(value) for value in cscv.values()):
            raise ContractError("NUMERIC_OVERFLOW", "CSCV audit produced a non-finite result")
    except (ContractError, ValueError, TypeError) as exc:
        err = exc if isinstance(exc, ContractError) else ContractError("INVALID_INPUT", str(exc))
        return _fail("mv_sharpe", err, locator)
    except (FloatingPointError, OverflowError) as exc:
        return _fail(
            "mv_sharpe",
            ContractError("NUMERIC_OVERFLOW", "Numeric overflow while computing Sharpe audit"),
            locator,
        )

    return make_response(
        status="ok",
        operation="mv_sharpe",
        units={"sharpe": "per_period"},
        counts={"n_obs": t_obs, "n_trials": n_trials},
        first_exception=None,
        next_owner=None,
        artifact_locator=locator,
        sharpe=sharpe,
        skewness=skew,
        kurtosis=kurt,
        psr=psr,
        benchmark=benchmark,
        sq=sq,
        deflated_benchmark=b_n,
        dsr=dsr,
        cscv=cscv,
    )
