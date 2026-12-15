"""Research checks for chronological splits, trial families and paired effects."""

from __future__ import annotations

import math
import random
import re
import hashlib
import json
from datetime import date
from decimal import Decimal, localcontext, ROUND_FLOOR, ROUND_CEILING
from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_response,
    parse_aware_datetime,
    to_decimal,
    to_utc_micros,
)
from scripts.core.scope import HORIZONS, digest, identifier
from scripts.research._helpers import (
    average_ranks,
    check_payload,
    fail_response,
    intervals_overlap,
    linear_quantile,
    norm_cdf,
    norm_ppf,
    parse_half_open,
    require_int,
    require_list,
    require_str,
    solve_linear_system,
    to_float_list,
)


def qr_split_audit(payload: dict[str, Any]) -> dict[str, Any]:
    """Audit chronological folds, label maturity, scaler eligibility, and prediction coverage."""
    op = "qr_split_audit"
    try:
        p = check_payload(payload, ("folds", "rows"))
        folds_raw = require_list(p, "folds")
        rows_raw = require_list(p, "rows")
        folds: dict[str, dict[str, int]] = {}
        for f in folds_raw:
            fid = require_str(f, "fold_id")
            ts = to_utc_micros(parse_aware_datetime(f.get("train_start"), f"folds[{fid}].train_start"))
            fc = to_utc_micros(parse_aware_datetime(f.get("fit_cutoff"), f"folds[{fid}].fit_cutoff"))
            rc = to_utc_micros(parse_aware_datetime(f.get("refit_completed_at"), f"folds[{fid}].refit_completed_at"))
            ss, se = parse_half_open(f.get("scoring_start"), f.get("scoring_end"), f"folds[{fid}].scoring")
            if not (ts <= fc <= rc <= ss < se):
                return fail_response(op, "invalid", "INVALID_FOLD_ORDER", f"Fold '{fid}' timestamps out of order", next_owner="QR")
            folds[fid] = {"train_start": ts, "fit_cutoff": fc, "refit_completed_at": rc, "scoring_start": ss, "scoring_end": se}

        default_fid = next(iter(folds))
        retained, excluded, origins = [], [], set()
        excluded_ids: set[str] = set()
        eligible_training = {fid: set() for fid in folds}
        seen_rows = set()
        for r in rows_raw:
            rid = require_str(r, "row_id")
            fid = str(r.get("fold_id") or default_fid)
            if fid not in folds:
                raise ContractError("UNKNOWN_FOLD", f"Row '{rid}' references unknown fold '{fid}'")
            if (fid, rid) in seen_rows:
                raise ContractError("DUPLICATE_ROW", "Duplicate fold and row ID")
            seen_rows.add((fid, rid))
            fld = folds[fid]
            part = require_str(r, "partition")
            dt = to_utc_micros(parse_aware_datetime(r.get("decision_time"), f"rows[{rid}].decision_time"))
            fr = to_utc_micros(parse_aware_datetime(r.get("feature_ready_at"), f"rows[{rid}].feature_ready_at"))
            ls, le = parse_half_open(r.get("label_start"), r.get("label_end"), f"rows[{rid}].label")
            lk = to_utc_micros(parse_aware_datetime(r.get("label_known_at"), f"rows[{rid}].label_known_at"))

            reason = None
            if fr >= dt:
                reason = "LATE_FEATURE"
            elif part == "reserved":
                reason = "RESERVED_PARTITION"
            elif part == "train":
                if not fld["train_start"] <= dt < fld["fit_cutoff"]:
                    reason = "OUTSIDE_TRAIN"
                elif le > fld["fit_cutoff"]:
                    reason = "IMMATURE_LABEL"
                elif lk > fld["fit_cutoff"]:
                    reason = "LATE_LABEL"
                elif intervals_overlap((ls, le), (fld["scoring_start"], fld["scoring_end"])) is not None:
                    reason = "SCORING_OVERLAP"
            elif part == "scoring":
                if fld["refit_completed_at"] > dt:
                    reason = "FIT_NOT_COMPLETED"
                elif not (fld["scoring_start"] <= dt < fld["scoring_end"]):
                    reason = "OUTSIDE_SCORING_WINDOW"
            else:
                raise ContractError("INVALID_PARTITION", f"Unknown partition '{part}' on row '{rid}'")

            if reason:
                excluded.append({"row_id": rid, "reason": reason})
                excluded_ids.add(rid)
            else:
                if part == "train":
                    eligible_training[fid].add(rid)
                retained.append(rid)
                origins.add(dt)

        scaler_rows = p.get("scaler_fitted_on") or []
        if isinstance(scaler_rows, list):
            if len(folds) > 1 and scaler_rows:
                raise ContractError("SCALER_FOLD", "Give scaler_fitted_on as a map of folds to training IDs")
            scaler_rows = {default_fid: scaler_rows}
        if not isinstance(scaler_rows, dict) or any(not isinstance(ids,list) for ids in scaler_rows.values()):
            raise ContractError("SCALER_FOLD", "Require lists of scaler training IDs")
        first_forbidden = next((str(rid) for fid,ids in scaler_rows.items() for rid in ids
                                if rid not in eligible_training.get(str(fid),set())), None)
        missing_pairs, duplicate_pairs = [], []
        if p.get("expected_keys") is not None:
            exp_set = {
                (require_str(k, "model"), require_str(k, "instrument"), to_utc_micros(parse_aware_datetime(k.get("origin"), "origin")), require_str(k, "horizon"))
                for k in require_list(p, "expected_keys", allow_empty=True)
            }
            act_counts: dict[tuple[str, str, int, str], int] = {}
            for k in (p.get("actual_keys") or []):
                key = (require_str(k, "model"), require_str(k, "instrument"), to_utc_micros(parse_aware_datetime(k.get("origin"), "origin")), require_str(k, "horizon"))
                act_counts[key] = act_counts.get(key, 0) + 1
            missing_pairs = [list(k) for k in sorted(exp_set - set(act_counts))]
            duplicate_pairs = [list(k) for k, cnt in act_counts.items() if cnt > 1]

        invalid_run = bool(first_forbidden or missing_pairs or duplicate_pairs)
        exc = {"code": "FORBIDDEN_ROW_OR_COVERAGE", "message": f"First forbidden row: {first_forbidden}"} if invalid_run else None
        return make_response(
            status="invalid" if invalid_run else "ok",
            operation=op,
            counts={"retained": len(retained), "excluded": len(excluded), "unique_origins": len(origins), "missing_pairs": len(missing_pairs), "duplicate_pairs": len(duplicate_pairs)},
            first_exception=exc,
            next_owner="QR",
            artifact_locator=p.get("artifact_locator"),
            retained_rows=retained,
            excluded_rows=excluded,
            first_forbidden_row=first_forbidden,
            missing_pairs=missing_pairs,
            duplicate_pairs=duplicate_pairs,
        )
    except ContractError as exc:
        owner = "DE" if "TIMESTAMP" in exc.code else "QR"
        return fail_response(op, "invalid", exc.code, exc.message, next_owner=owner)


def qr_trial_family(payload: dict[str, Any]) -> dict[str, Any]:
    """Audit search candidates/attempts, select winner, and apply Holm step-down control."""
    op = "qr_trial_family"
    try:
        p = check_payload(payload, ("candidates", "attempts"))
        cands = require_list(p, "candidates")
        attempts = require_list(p, "attempts")
        alpha = float(to_decimal(p.get("alpha", "0.05"), "alpha"))
        objective = p.get("objective", "min")
        if objective not in {"min", "max"} or not (0.0 < alpha < 1.0):
            raise ContractError("INVALID_CONFIG", "objective must be 'min'|'max' and alpha in (0, 1)")

        cand_ids = {require_str(c, "candidate_id") for c in cands}
        attempts_by_cand: dict[str, int] = {cid: 0 for cid in cand_ids}
        for a in attempts:
            require_str(a, "attempt_id")
            cid = require_str(a, "candidate_id")
            parse_aware_datetime(a.get("timestamp"), "attempt.timestamp")
            if cid not in attempts_by_cand:
                return fail_response(op, "invalid", "UNKNOWN_CANDIDATE", f"Attempt references unknown candidate '{cid}'", next_owner="QR")
            attempts_by_cand[cid] += 1

        eligible, exclusions = [], []
        extra_choices = 0
        for c in cands:
            cid = require_str(c, "candidate_id")
            require_str(c, "fingerprint")
            if attempts_by_cand[cid] == 0:
                return fail_response(op, "invalid", "MISSING_ATTEMPT", f"Candidate '{cid}' has no logged attempts", next_owner="QR")
            if c.get("protected_score_used"):
                return fail_response(op, "invalid", "PROTECTED_SCORE_USED", f"Candidate '{cid}' used protected scores", next_owner="QR")
            if c.get("undeclared_change"):
                return fail_response(op, "invalid", "UNDECLARED_CHANGE", f"Candidate '{cid}' has undeclared changes", next_owner="QR")
            if c.get("seed_selected_by_perf"):
                extra_choices += 1
            score = to_decimal(c.get("dev_score"), f"candidates[{cid}].dev_score")
            if c.get("eligible", True):
                eligible.append((score, cid))
            else:
                exclusions.append({"candidate_id": cid, "reason": "ineligible"})

        eligible.sort(key=lambda item: (item[0] if objective == "min" else -item[0], item[1]))
        winner = {"candidate_id": eligible[0][1], "dev_score": eligible[0][0]} if eligible else None

        holm_results: list[dict[str, Any]] = []
        raw_p = p.get("p_values")
        if raw_p:
            items = [(str(k), float(to_decimal(v, f"p_values[{k}]"))) for k, v in raw_p.items()] if isinstance(raw_p, dict) else [(require_str(x, "id"), float(to_decimal(x.get("p_value"), "p_value"))) for x in raw_p]
            for tid, pv in items:
                if not (0.0 <= pv <= 1.0):
                    raise ContractError("INVALID_PVALUE", f"p-value for '{tid}' must be in [0, 1]")
            m = len(items)
            ordered = sorted(items, key=lambda x: (x[1], x[0]))
            run_max, still_rejecting = 0.0, True
            for j, (tid, pv) in enumerate(ordered, start=1):
                thresh = alpha / (m - j + 1)
                if still_rejecting and pv <= thresh:
                    rejected = True
                else:
                    still_rejecting = False
                    rejected = False
                run_max = min(1.0, max(run_max, (m - j + 1) * pv))
                holm_results.append({"id": tid, "raw_p": pv, "adjusted_p": round(run_max, 12), "threshold": round(thresh, 12), "rejected": rejected})

        return make_response(
            status="ok",
            operation=op,
            counts={"candidates": len(cands) + extra_choices, "attempts": len(attempts), "exclusions": len(exclusions), "rejected": sum(1 for h in holm_results if h["rejected"])},
            next_owner="QR",
            artifact_locator=p.get("artifact_locator"),
            winner=winner,
            exclusions=exclusions,
            holm_results=holm_results,
        )
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="QR")


def _bartlett_hac(diffs: list[float], lags: int, null_c: float, alpha: float, min_rows: int) -> dict[str, Any]:
    """Compute Bartlett HAC long-run variance, SE, and gated asymptotic inference."""
    t_len = len(diffs)
    if not (0 <= lags < t_len):
        raise ContractError("INVALID_LAGS", f"lags must satisfy 0 <= L < T ({t_len}), got {lags}")
    mean_d = sum(diffs) / t_len
    u = [d - mean_d for d in diffs]
    gammas = [sum(u[t] * u[t - k] for t in range(k, t_len)) / t_len for k in range(lags + 1)]
    omega = gammas[0] + 2.0 * sum((1.0 - k / (lags + 1.0)) * gammas[k] for k in range(1, lags + 1))
    withheld = None
    se = math.sqrt(omega / t_len) if omega > 0.0 else None
    z_stat = p_val = lower_bd = None
    if omega <= 0.0:
        withheld = "zero_or_negative_long_run_variance"
    elif t_len < min_rows:
        withheld = "insufficient_rows_for_asymptotics"
    else:
        z_stat = (mean_d - null_c) / se
        p_val = 1.0 - norm_cdf(z_stat)
        lower_bd = mean_d - norm_ppf(1.0 - alpha) * se
    return {"mean": mean_d, "gamma_0": gammas[0], "gammas": gammas, "long_run_variance": omega, "se": se, "z_stat": z_stat, "p_value": p_val, "lower_bound": lower_bd, "uncertainty_withheld_reason": withheld}


def qr_effect_tests(payload: dict[str, Any]) -> dict[str, Any]:
    """Run paired mean/forecast HAC tests, rank correlation, OLS residual edge, or normal power."""
    op = "qr_effect_tests"
    try:
        p = check_payload(payload, ("claim_type",))
        ctype = require_str(p, "claim_type")
        alpha = float(to_decimal(p.get("alpha", "0.05"), "alpha"))
        units = p.get("units") or {}

        if ctype == "sample_size":
            sigma = float(to_decimal(p.get("sigma"), "sigma"))
            delta = float(to_decimal(p.get("delta"), "delta"))
            power = float(to_decimal(p.get("power", "0.80"), "power"))
            if sigma <= 0 or delta <= 0:
                raise ContractError("INVALID_SCALE", "sigma and delta must be > 0")
            n_req = math.ceil(((norm_ppf(1.0 - alpha) + norm_ppf(power)) * sigma / delta) ** 2)
            return make_response(status="ok", operation=op, units=units, counts={"required_observations": n_req}, next_owner="QR", required_observations=n_req)

        if ctype == "mean_advantage":
            diffs = to_float_list(p["differences"], "differences") if "differences" in p else [c - b for c, b in zip(to_float_list(p.get("candidate_returns"), "candidate_returns"), to_float_list(p.get("baseline_returns"), "baseline_returns"), strict=True)]
            res = _bartlett_hac(diffs, require_int(p.get("lags", 0), "lags", min_val=0), float(to_decimal(p.get("null_boundary", 0), "null_boundary")), alpha, require_int(p.get("min_asymptotic_rows", 30), "min_asymptotic_rows", min_val=1))
            return make_response(status="ok", operation=op, units=units, counts={"observations": len(diffs)}, next_owner="QR", **res)

        if ctype == "forecast_improvement":
            if p.get("horizons") is not None and len(set(p["horizons"])) > 1:
                return fail_response(op, "invalid", "MISMATCHED_HORIZONS", "Forecast horizons must match", next_owner="QR")
            act = to_float_list(p.get("actuals"), "actuals")
            bp = to_float_list(p.get("baseline_preds"), "baseline_preds")
            cp = to_float_list(p.get("candidate_preds"), "candidate_preds")
            if not (len(act) == len(bp) == len(cp)):
                raise ContractError("LENGTH_MISMATCH", "actuals, baseline_preds, and candidate_preds must have equal length")
            loss = p.get("loss", "squared")
            if loss == "absolute":
                diffs = [abs(a - b) - abs(a - c) for a, b, c in zip(act, bp, cp)]
            elif loss in {"squared", "brier"}:
                diffs = [(a - b) ** 2 - (a - c) ** 2 for a, b, c in zip(act, bp, cp)]
            else:
                raise ContractError("INVALID_LOSS", f"Unsupported loss '{loss}'")
            res = _bartlett_hac(diffs, require_int(p.get("lags", 0), "lags", min_val=0), 0.0, alpha, require_int(p.get("min_asymptotic_rows", 30), "min_asymptotic_rows", min_val=1))
            if p.get("clark_west"):
                if loss != "squared" or p.get("nested_models") is not True:
                    raise ContractError("INELIGIBLE_ADJUSTMENT", "Require nested models and squared forecast errors")
                cw = [(a - b) ** 2 - (a - c) ** 2 + (b - c) ** 2 for a, b, c in zip(act, bp, cp)]
                raw_mean = res["mean"]
                res = _bartlett_hac(cw, require_int(p.get("lags", 0), "lags", min_val=0), 0.0, alpha,
                                    require_int(p.get("min_asymptotic_rows", 30), "min_asymptotic_rows", min_val=1))
                res.update(raw_mean=raw_mean, clark_west_mean=res["mean"])
            return make_response(status="ok", operation=op, units=units, counts={"observations": len(diffs)}, next_owner="QR", raw_differences=diffs, **res)

        if ctype == "cross_sectional_signal":
            sig = to_float_list(p.get("signals"), "signals")
            ret = to_float_list(p.get("returns"), "returns")
            if len(sig) != len(ret) or len(sig) < 2:
                raise ContractError("LENGTH_MISMATCH", "signals and returns must have equal length >= 2")
            rs, rr = average_ranks(sig), average_ranks(ret)
            ms, mr = sum(rs) / len(rs), sum(rr) / len(rr)
            den_s = math.sqrt(sum((x - ms) ** 2 for x in rs))
            den_r = math.sqrt(sum((y - mr) ** 2 for y in rr))
            if den_s == 0.0 or den_r == 0.0:
                return fail_response(op, "undefined", "CONSTANT_RANKS", "Constant ranks produce undefined correlation", next_owner="QR", counts={"observations": len(sig)})
            corr = sum((x - ms) * (y - mr) for x, y in zip(rs, rr)) / (den_s * den_r)
            return make_response(status="ok", operation=op, units=units, counts={"observations": len(sig)}, next_owner="QR", rank_correlation=corr)

        if ctype == "residual_edge":
            y = to_float_list(p.get("excess_returns"), "excess_returns")
            fac_raw = require_list(p, "factors")
            if len(fac_raw) != len(y):
                raise ContractError("LENGTH_MISMATCH", "factors rows must match excess_returns length")
            x_mat = [[1.0] + to_float_list(row, f"factors[{i}]") for i, row in enumerate(fac_raw)]
            k = len(x_mat[0])
            xtx = [[sum(x_mat[t][i] * x_mat[t][j] for t in range(len(y))) for j in range(k)] for i in range(k)]
            xty = [sum(x_mat[t][i] * y[t] for t in range(len(y))) for i in range(k)]
            beta = solve_linear_system(xtx, xty)
            if beta is None:
                return fail_response(op, "invalid", "RANK_DEFICIENT", "Design matrix is rank deficient or has duplicate factor columns", next_owner="QR")
            sse = sum((y[t] - sum(x_mat[t][i] * beta[i] for i in range(k))) ** 2 for t in range(len(y)))
            withheld = "exact_fit_no_residual_uncertainty" if sse <= 1e-12 else None
            return make_response(status="ok", operation=op, units=units, counts={"observations": len(y), "regressors": k - 1}, next_owner="QR", intercept=beta[0], loadings=beta[1:], residual_sse=sse, uncertainty_withheld_reason=withheld)

        raise ContractError("UNKNOWN_CLAIM_TYPE", f"Unsupported claim_type '{ctype}'")
    except (ContractError, ValueError) as exc:
        code = exc.code if isinstance(exc, ContractError) else "LENGTH_MISMATCH"
        return fail_response(op, "invalid", code, str(exc), next_owner="QR")


def _canonical_key_triplet(value: Any, field: str) -> tuple[str, str, str]:
    if not isinstance(value, dict):
        raise ContractError("INVALID_KEY", f"{field} must be a date-target triple")
    if set(("date", "target_date", "target")) - set(value):
        raise ContractError("INVALID_KEY", f"{field} must contain date, target_date and target")
    date_text = value["date"]
    target_date_text = value["target_date"]
    target = value["target"]
    if not isinstance(date_text, str) or not isinstance(target_date_text, str):
        raise ContractError("INVALID_DATE", f"{field} dates must be canonical YYYY-MM-DD strings")
    if not isinstance(target, str) or not target:
        raise ContractError("INVALID_TARGET", f"{field}.target must be a non-empty string")
    try:
        if date.fromisoformat(date_text).isoformat() != date_text:
            raise ValueError
        if date.fromisoformat(target_date_text).isoformat() != target_date_text:
            raise ValueError
    except ValueError as exc:
        raise ContractError("INVALID_DATE", f"{field} dates must be canonical YYYY-MM-DD strings") from exc
    return date_text, target_date_text, target


def _daily_keyed_values(
    raw: Any,
    field: str,
    expected_keys: list[tuple[str, str, str]],
    *,
    value_field: str,
    allow_plain_values: bool = False,
) -> list[Decimal]:
    if not isinstance(raw, list) or len(raw) != len(expected_keys):
        raise ContractError("LENGTH_MISMATCH", f"{field} length must match expected_keys exactly")
    values: list[Decimal] = []
    for i, (item, key) in enumerate(zip(raw, expected_keys)):
        if isinstance(item, dict):
            if set(("date", "target_date", "target")) - set(item):
                raise ContractError("UNMATCHED_KEY", f"{field}[{i}] does not contain the exact key triple")
            item_key = _canonical_key_triplet(item, f"{field}[{i}]")
            if item_key != key:
                raise ContractError("UNMATCHED_KEY", f"{field}[{i}] does not match the ordered schedule")
            value_fields = {"actual", "probability", "candidate", "baseline", "value", "p", "y"}
            if value_fields.intersection(item) - {value_field}:
                raise ContractError("INVALID_PAIRED_ROW", f"{field}[{i}] contains an unexpected value field")
            if value_field not in item:
                raise ContractError("INVALID_PAIRED_ROW", f"{field}[{i}] must contain '{value_field}'")
            item = item[value_field]
        elif not allow_plain_values:
            raise ContractError("INVALID_PAIRED_ROW", f"{field}[{i}] must include its schedule key")
        dec = to_decimal(item, f"{field}[{i}]")
        values.append(dec)
    return values


def _splitmix64(state: int) -> tuple[int, int]:
    mask = (1 << 64) - 1
    state = (state + 0x9E3779B97F4A7C15) & mask
    word = state
    word = ((word ^ (word >> 30)) * 0xBF58476D1CE4E5B9) & mask
    word = ((word ^ (word >> 27)) * 0x94D049BB133111EB) & mask
    word ^= word >> 31
    return word & mask, state


def _uniform_start(state: int, m: int) -> tuple[int, int]:
    mask64 = (1 << 64) - 1
    limit = mask64 + 1 - ((mask64 + 1) % m)
    while True:
        word, state = _splitmix64(state)
        if word < limit:
            return word % m, state


def _daily_decimal_quantile(values: list[Decimal], q: Decimal) -> Decimal:
    ordered = sorted(values)
    position = Decimal(len(ordered) - 1) * q
    lower = int(position.to_integral_value(rounding=ROUND_FLOOR))
    upper = int(position.to_integral_value(rounding=ROUND_CEILING))
    if lower == upper:
        return ordered[lower]
    fraction = position - Decimal(lower)
    return ordered[lower] * (Decimal(1) - fraction) + ordered[upper] * fraction


def qr_daily_brier_ratio(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare paired daily Brier losses by a reproducible moving-block Brier ratio."""
    op = "qr_daily_brier_ratio"
    try:
        p = check_payload(payload, (
            "expected_keys", "actuals", "candidate", "baseline", "block_length",
            "seed", "draws", "alpha", "threshold", "max_width", "min_blocks",
        ))
        raw_keys = require_list(p, "expected_keys")
        if not raw_keys:
            raise ContractError("INVALID_KEY", "expected_keys must be a non-empty ordered list")
        keys: list[tuple[str, str, str]] = []
        seen: set[tuple[str, str, str]] = set()
        previous_date: str | None = None
        for i, raw_key in enumerate(raw_keys):
            key = _canonical_key_triplet(raw_key, f"expected_keys[{i}]")
            if key in seen:
                raise ContractError("DUPLICATE_KEY", f"Duplicate key triple at expected_keys[{i}]")
            if previous_date is not None and key[0] < previous_date:
                raise ContractError("REORDERED_KEYS", f"expected_keys must be nondecreasing by date at index {i}")
            seen.add(key)
            previous_date = key[0]
            keys.append(key)

        actual = _daily_keyed_values(
            p["actuals"], "actuals", keys, value_field="actual", allow_plain_values=True,
        )
        candidate = _daily_keyed_values(p["candidate"], "candidate", keys, value_field="probability")
        baseline = _daily_keyed_values(p["baseline"], "baseline", keys, value_field="probability")

        for i, y in enumerate(actual):
            if y not in (Decimal(0), Decimal(1)):
                raise ContractError("INVALID_ACTUAL", f"actuals[{i}] must be exactly 0 or 1")
        for i, prob in enumerate(candidate):
            if prob < 0 or prob > 1:
                raise ContractError("INVALID_PROBABILITY", f"candidate[{i}] must be finite and in [0,1]")
        for i, prob in enumerate(baseline):
            if prob < 0 or prob > 1:
                raise ContractError("INVALID_PROBABILITY", f"baseline[{i}] must be finite and in [0,1]")

        block = require_int(p["block_length"], "block_length", min_val=1)
        seed = require_int(p["seed"], "seed", min_val=0)
        if seed > (1 << 64) - 1:
            raise ContractError("INVALID_SEED", "seed must fit in an unsigned 64-bit integer")
        draws = require_int(p["draws"], "draws", min_val=0)
        minimum = require_int(p["min_blocks"], "min_blocks", min_val=2)
        alpha = to_decimal(p["alpha"], "alpha")
        threshold = to_decimal(p["threshold"], "threshold")
        max_width = to_decimal(p["max_width"], "max_width")
        if not 0 < alpha < 1:
            raise ContractError("INVALID_ALPHA", "alpha must be finite and strictly between 0 and 1")
        if max_width <= 0:
            raise ContractError("INVALID_MAX_WIDTH", "max_width must be positive and finite")

        if block > len(keys):
            raise ContractError("INVALID_BLOCK_LENGTH", "block_length must be <= the number of paired dates")

        n_rows = len(keys)
        date_groups: list[str] = []
        date_indices: dict[str, list[int]] = {}
        for i, key in enumerate(keys):
            date_text = key[0]
            if date_text not in date_indices:
                date_groups.append(date_text)
                date_indices[date_text] = []
            date_indices[date_text].append(i)
        d_dates = len(date_groups)
        if block > d_dates:
            raise ContractError("INVALID_BLOCK_LENGTH", "block_length must be <= the number of paired dates")

        complete_blocks = d_dates // block
        common_counts = {
            "paired_rows": n_rows,
            "paired_dates": d_dates,
            "complete_blocks": complete_blocks,
            "min_blocks": minimum,
            "draws": 0,
            "blocks_per_draw": (d_dates + block - 1) // block,
            "truncation": d_dates % block,
        }
        common = dict(
            units={"ratio": "1 - candidate_brier/baseline_brier", "horizon": "daily"},
            counts=common_counts,
            horizon="daily",
            block_length=block,
            seed=seed,
            alpha=str(alpha),
            threshold=str(threshold),
            max_width=str(max_width),
            artifact_locator=p.get("artifact_locator"),
            activation_allowed=False,
        )

        if complete_blocks < minimum:
            return fail_response(op, "insufficient", "TOO_FEW_BLOCKS",
                                 "Insufficient complete date blocks for the requested minimum",
                                 next_owner="QR", verdict="inconclusive", **common)
        if draws < 1000:
            return fail_response(op, "insufficient", "TOO_FEW_DRAWS",
                                 "At least 1000 bootstrap draws are required",
                                 next_owner="QR", verdict="inconclusive", **common)
        if draws * alpha / 2 < 25:
            return fail_response(op, "insufficient", "TOO_FEW_DRAWS",
                                 "Insufficient draws for the equal-tail resolution requirement",
                                 next_owner="QR", verdict="inconclusive", **common)

        evidence = p.get("dependence_evidence")
        if evidence is None:
            return fail_response(op, "insufficient", "DEPENDENCE_EVIDENCE_MISSING",
                                 "Pre-outcome independently reviewed dependence evidence is required",
                                 next_owner="QR", verdict="inconclusive", **common)
        if not isinstance(evidence, dict):
            raise ContractError("MALFORMED_DEPENDENCE_EVIDENCE", "dependence_evidence must be an object")

        required_evidence = (
            "prespecified", "assessment", "regime_assessment",
            "reviewer_id", "evidence_id", "evidence_sha256",
            "keys_digest", "block_length",
        )
        if any(name not in evidence for name in required_evidence):
            raise ContractError("MALFORMED_DEPENDENCE_EVIDENCE", "dependence_evidence is missing required bindings")
        if type(evidence["prespecified"]) is not bool:
            raise ContractError("MALFORMED_DEPENDENCE_EVIDENCE", "prespecified must be a boolean")
        if evidence["prespecified"] is not True:
            return fail_response(op, "insufficient", "DEPENDENCE_EVIDENCE_INADEQUATE",
                                 "Dependence evidence must be prespecified",
                                 next_owner="QR", verdict="inconclusive", **common)
        if evidence["assessment"] != "adequate" or evidence["regime_assessment"] != "no_unresolved_break":
            return fail_response(op, "insufficient", "DEPENDENCE_EVIDENCE_INADEQUATE",
                                 "Dependence evidence is inadequate",
                                 next_owner="QR", verdict="inconclusive", **common)
        for id_field in ("reviewer_id", "evidence_id"):
            if not isinstance(evidence[id_field], str) or not evidence[id_field].strip():
                raise ContractError("MALFORMED_DEPENDENCE_EVIDENCE", f"{id_field} must be a non-empty string")
        for digest_field in ("evidence_sha256", "keys_digest"):
            digest_value = evidence[digest_field]
            if (not isinstance(digest_value, str) or len(digest_value) != 64
                    or any(ch not in "0123456789abcdefABCDEF" for ch in digest_value)):
                raise ContractError("MALFORMED_DEPENDENCE_EVIDENCE", f"{digest_field} must be a SHA-256 hex digest")
        evidence_block = evidence["block_length"]
        if isinstance(evidence_block, bool) or not isinstance(evidence_block, int):
            raise ContractError("MALFORMED_DEPENDENCE_EVIDENCE", "dependence evidence block_length must be an integer")
        if evidence_block != block:
            raise ContractError("DEPENDENCE_BINDING_MISMATCH", "dependence evidence block_length does not match block_length")

        compact_keys = [[key[0], key[1], key[2]] for key in keys]
        encoded_keys = json.dumps(compact_keys, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        computed_digest = hashlib.sha256(encoded_keys).hexdigest()
        if evidence["keys_digest"].lower() != computed_digest:
            raise ContractError("DEPENDENCE_BINDING_MISMATCH", "dependence evidence keys_digest does not match computed keys")

        with localcontext() as ctx:
            ctx.prec = 50
            candidate_row_losses = [(candidate[i] - actual[i]) ** 2 for i in range(n_rows)]
            baseline_row_losses = [(baseline[i] - actual[i]) ** 2 for i in range(n_rows)]
            candidate_date_losses = [sum(candidate_row_losses[i] for i in date_indices[d]) for d in date_groups]
            baseline_date_losses = [sum(baseline_row_losses[i] for i in date_indices[d]) for d in date_groups]
            point_base = sum(baseline_row_losses)
            if point_base == 0:
                raise ContractError("ZERO_BASELINE_DENOMINATOR", "The paired baseline Brier denominator is zero")
            point = Decimal(1) - sum(candidate_row_losses) / point_base

        replicates: list[Decimal] = []
        state = seed
        m = d_dates - block + 1
        blocks_per_draw = (d_dates + block - 1) // block
        first_starts: list[list[int]] = []
        with localcontext() as ctx:
            ctx.prec = 50
            for _ in range(draws):
                selected: list[int] = []
                starts_for_draw: list[int] = []
                for _ in range(blocks_per_draw):
                    start, state = _uniform_start(state, m)
                    starts_for_draw.append(start)
                    selected.extend(range(start, start + block))
                selected = selected[:d_dates]
                if len(first_starts) < 2:
                    first_starts.append(starts_for_draw)
                replicate_candidate = sum((candidate_date_losses[i] for i in selected), Decimal(0))
                replicate_baseline = sum((baseline_date_losses[i] for i in selected), Decimal(0))
                if replicate_baseline == 0:
                    common_counts["draws"] = draws
                    common.update(counts=common_counts)
                    return fail_response(
                        op, "insufficient", "ZERO_REPLICATE_DENOMINATOR",
                        "A replicate has a zero baseline Brier denominator",
                        next_owner="QR", verdict="inconclusive", **common,
                    )
                replicates.append(Decimal(1) - replicate_candidate / replicate_baseline)

        common_counts["draws"] = draws
        common.update(counts=common_counts)
        with localcontext() as ctx:
            ctx.prec = 50
            tail = alpha / 2
            lo = _daily_decimal_quantile(replicates, tail)
            hi = _daily_decimal_quantile(replicates, Decimal(1) - tail)
            width = hi - lo
            common.update(
                point=str(point),
                interval=[str(lo), str(hi)],
                width=str(width),
                first_starts=first_starts,
            )
            if width == 0 or width > max_width:
                code = "DEGENERATE_INTERVAL" if width == 0 else "IMPRECISE"
                return fail_response(op, "insufficient", code,
                                     "The bootstrap interval is zero-width or wider than max_width",
                                     next_owner="QR", verdict="inconclusive", **common)
            if lo > threshold:
                verdict = "support"
            elif hi <= threshold:
                verdict = "reject"
            else:
                verdict = "inconclusive"
                return fail_response(op, "insufficient", "UNDECIDED",
                                     "The interval does not settle the frozen threshold",
                                     next_owner="QR", verdict=verdict, **common)
            return make_response(
                status="ok",
                operation=op,
                units=common["units"],
                counts=common_counts,
                next_owner="MV",
                artifact_locator=p.get("artifact_locator"),
                activation_allowed=False,
                horizon="daily",
                block_length=block,
                seed=seed,
                alpha=str(alpha),
                threshold=str(threshold),
                max_width=str(max_width),
                point=str(point),
                interval=[str(lo), str(hi)],
                width=str(width),
                first_starts=first_starts,
                verdict=verdict,
            )
    except ContractError as exc:
        verdict = "inconclusive"
        if exc.code in {"DEPENDENCE_EVIDENCE_MISSING", "DEPENDENCE_EVIDENCE_INADEQUATE",
                        "TOO_FEW_BLOCKS", "TOO_FEW_DRAWS"}:
            status = "insufficient"
        elif exc.code in {"ZERO_REPLICATE_DENOMINATOR", "DRAW_RESOLUTION",
                          "DEGENERATE_INTERVAL", "IMPRECISE", "UNDECIDED"}:
            status = "insufficient"
        else:
            status = "invalid"
        return fail_response(op, status, exc.code, exc.message, next_owner="QR",
                             verdict=verdict, activation_allowed=False)
    except (ArithmeticError, ValueError, TypeError) as exc:
        return fail_response(op, "invalid", "INVALID_DAILY_BRIER_RATIO", str(exc),
                             next_owner="QR", verdict="inconclusive", activation_allowed=False)


def qr_paired_blocks(payload: dict[str, Any]) -> dict[str, Any]:
    """Run seeded moving-block bootstrap preserving paired dependence across outcomes."""
    op = "qr_paired_blocks"
    try:
        p = check_payload(payload, ("savings", "net_improvement", "block_length"))
        if p.get("horizon", "weekly") != "weekly":
            raise ContractError("INCOMPATIBLE_SCOPE", "Use qr_paired_periods for a non-weekly study")
        sav = to_float_list(p["savings"], "savings")
        net = to_float_list(p["net_improvement"], "net_improvement")
        if len(sav) != len(net):
            return fail_response(op, "invalid", "MISMATCHED_INDICES", "savings and net_improvement lengths must match", next_owner="QR")
        w_len = len(sav)
        if p.get("week_ids") is not None:
            wids = require_list(p, "week_ids")
            if len(wids) != w_len or len(set(wids)) != w_len:
                return fail_response(op, "invalid", "MISMATCHED_INDICES", "week_ids must match length and be unique", next_owner="QR")

        b_len = require_int(p["block_length"], "block_length", min_val=1)
        if b_len >= w_len:
            return fail_response(op, "invalid", "INVALID_BLOCK_LENGTH", f"block_length {b_len} must be < W ({w_len})", next_owner="QR")

        alpha = float(to_decimal(p.get("alpha", "0.05"), "alpha"))
        if not 0 < alpha < 1:
            raise ContractError("ALPHA", "Require a probability strictly between zero and one")
        n_blocks = math.ceil(w_len / b_len)
        max_start = w_len - b_len + 1
        explicit = p.get("explicit_starts")
        if explicit is not None:
            starts_list = require_list(p, "explicit_starts")
            for draw in starts_list:
                if len(draw) != n_blocks or any(not (1 <= s <= max_start) for s in draw):
                    raise ContractError("INVALID_STARTS", f"Each explicit start draw must have {n_blocks} starts in 1..{max_start}")
        else:
            draws = require_int(p.get("draws", 1000), "draws", min_val=1)
            rng = random.Random(require_int(p.get("seed", 0), "seed"))
            starts_list = [[rng.randint(1, max_start) for _ in range(n_blocks)] for _ in range(draws)]

        sav_totals, net_totals = [], []
        for starts in starts_list:
            idx: list[int] = []
            for s in starts:
                idx.extend(range(s - 1, min(s - 1 + b_len, w_len)))
                if len(idx) >= w_len:
                    break
            idx = idx[:w_len]
            sav_totals.append(sum(sav[i] for i in idx))
            net_totals.append(sum(net[i] for i in idx))

        sav_sorted, net_sorted = sorted(sav_totals), sorted(net_totals)
        q_lo, q_hi = alpha / 4.0, 1.0 - alpha / 4.0
        sav_iv = [linear_quantile(sav_sorted, q_lo), linear_quantile(sav_sorted, q_hi)]
        net_iv = [linear_quantile(net_sorted, q_lo), linear_quantile(net_sorted, q_hi)]
        # Resampling mechanics alone do not confer confirmatory support.
        weeks = p.get("week_ids") or []
        ordered = bool(weeks) and all(type(w) is int for w in weeks) and all(b == a + 1 for a,b in zip(weeks,weeks[1:]))
        if explicit is not None:
            verdict, status = "diagnostic", "ok"
        elif (not ordered or w_len // b_len < require_int(p.get("min_blocks", 2), "min_blocks", min_val=2)
              or len(starts_list)*alpha/4 < 1 or p.get("precision_verified") is not True):
            verdict, status = "inconclusive", "insufficient"
        elif sav_iv[0] > 0.0 and net_iv[0] >= 0.0:
            verdict, status = "support", "ok"
        elif sav_iv[1] <= 0.0 or net_iv[1] < 0.0:
            verdict, status = "reject", "ok"
        else:
            verdict = "inconclusive"
            status = "ok" if len(starts_list) == 1 else "insufficient"

        return make_response(
            status=status,
            operation=op,
            counts={"weeks": w_len, "draws": len(starts_list), "blocks_per_draw": n_blocks},
            next_owner="MV" if status == "ok" else "QR",
            artifact_locator=p.get("artifact_locator"),
            point_totals={"savings": sum(sav), "net_improvement": sum(net)},
            draw_totals={"savings": sav_totals, "net_improvement": net_totals} if explicit is not None else None,
            savings_interval=sav_iv,
            net_interval=net_iv,
            quantiles=[q_lo, q_hi],
            verdict=verdict,
        )
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="QR")


_PERIOD_FIELDS = (
    "horizon", "paired_unit", "outcome_unit", "calendar", "candidate", "baseline",
    "block_length", "seed", "draws", "min_blocks", "alpha", "max_width", "threshold",
)


def _period_time(value: str) -> tuple[int, str]:
    """Preserve the sub-microsecond suffix that datetime otherwise truncates."""
    micros = to_utc_micros(parse_aware_datetime(value, "timestamp"))
    fraction = re.match(r"^[^T ]+[T ]\d{2}:?\d{2}:?\d{2}[.,](\d+)", value.strip())
    return micros, fraction[1][6:].rstrip("0") if fraction else ""


def _ordered_periods(p: dict) -> list[Decimal]:
    """Match both sides against the supplied schedule before taking any differences."""
    calendar = require_list(p, "calendar")
    candidate, baseline = (require_list(p, k, allow_empty=True) for k in ("candidate", "baseline"))
    if len(candidate) != len(calendar) or len(baseline) != len(calendar):
        raise ContractError("UNMATCHED_PERIODS", "Each expected calendar ID needs both observations")
    previous = last_time = last_seq = None
    seen = set()
    paired = []
    for i, (period, left, right) in enumerate(zip(calendar, candidate, baseline)):
        if not all(isinstance(row, dict) for row in (period, left, right)):
            raise ContractError("INVALID_PERIOD", f"Require three records at offset {i}")
        key = identifier(period.get("id"), "period")
        if key in seen or left.get("id") != key or right.get("id") != key:
            raise ContractError("UNMATCHED_PERIODS", f"Duplicate or unmatched period at offset {i}")
        seen.add(key)
        ordinal = require_int(period.get("ordinal"), "ordinal")
        if previous is not None and ordinal != previous + 1:
            raise ContractError("CALENDAR_GAP", f"Non-consecutive schedule at offset {i}")
        stamp = _period_time(period.get("timestamp"))
        seq = require_int(period["sequence"], "sequence", min_val=0) if "sequence" in period else None
        for row in (left, right):
            if (("timestamp" in row and _period_time(row["timestamp"]) != stamp)
                    or ("ordinal" in row and require_int(row["ordinal"], "ordinal") != ordinal)
                    or ("sequence" in row and require_int(row["sequence"], "sequence") != seq)):
                raise ContractError("UNMATCHED_CLOCK", f"Observation disagrees with schedule at offset {i}")
        if last_time is not None and stamp < last_time:
            raise ContractError("REVERSED_CLOCK", f"Calendar time decreases at offset {i}")
        if stamp == last_time and (seq is None or last_seq is None or seq <= last_seq):
            raise ContractError("UNPROVEN_TIE", f"Equal timestamps need increasing sequence at offset {i}")
        previous, last_time, last_seq = ordinal, stamp, seq
        paired.append(to_decimal(left.get("value"), "candidate.value") - to_decimal(right.get("value"), "baseline.value"))
    return paired


def _moving_means(values: list[Decimal], block: int, draws: int, seed: int) -> list[Decimal]:
    """Sample contiguous, non-wrapping spans. Truncate only the final span."""
    prefix = [Decimal(0)]
    for delta in values:
        prefix.append(prefix[-1] + delta)
    n = len(values)
    rng = random.Random(seed)
    means = []
    for _ in range(draws):
        total = Decimal(0)
        for offset in range(0, n, block):
            start = rng.randrange(n - block + 1)
            total += prefix[start + min(block, n - offset)] - prefix[start]
        means.append(total / n)
    return sorted(means)


def qr_paired_periods(payload: dict[str, Any]) -> dict[str, Any]:
    """Mean net advantage per declared unit. No annualisation, rescheduling or selection."""
    op = "qr_paired_periods"
    try:
        p = check_payload(payload, _PERIOD_FIELDS)
        if p["horizon"] not in HORIZONS:
            raise ContractError("INCOMPATIBLE_SCOPE", "Specify a supported study horizon")
        units = {"period": identifier(p["paired_unit"], "paired_unit"),
                 "effect": identifier(p["outcome_unit"], "outcome_unit")}
        block = require_int(p["block_length"], "block_length", min_val=1)
        minimum = require_int(p["min_blocks"], "min_blocks", min_val=2)
        draws = require_int(p["draws"], "draws", min_val=1)
        seed = require_int(p["seed"], "seed")
        alpha = to_decimal(p["alpha"], "alpha")
        limit = to_decimal(p["max_width"], "max_width")
        target = to_decimal(p["threshold"], "threshold")
        if not 0 < alpha < 1 or limit <= 0:
            raise ContractError("INVALID_PRECISION", "Require 0 < alpha < 1 and positive max_width")
        with localcontext() as ctx:
            ctx.prec = 50
            values = _ordered_periods(p)
            n = len(values)
            tail = alpha / 2
            counts = {"paired": n, "complete_blocks": n // block, "min_blocks": minimum, "draws": 0}
            common = dict(units=units, counts=counts, horizon=p["horizon"], block_length=block,
                          paired_unit=p["paired_unit"], threshold=str(target), max_width=str(limit),
                          mean_delta=str(sum(values) / n), alpha=str(alpha), seed=seed,
                          calendar_digest=digest(p["calendar"]), artifact_locator=p.get("artifact_locator"),
                          activation_allowed=False)
            if n // block < minimum or draws * tail < 1:
                code = "TOO_FEW_BLOCKS" if n // block < minimum else "TOO_FEW_DRAWS"
                return fail_response(op, "insufficient", code, "Insufficient complete blocks or tail resolution",
                                     next_owner="QR", verdict="inconclusive", precision_met=False, **common)
            means = _moving_means(values, block, draws, seed)
            counts["draws"] = draws
            lo, hi = (linear_quantile(means, q) for q in (tail, 1 - tail))
            width = hi - lo
            common.update(interval=[str(lo), str(hi)], width=str(width), precision_met=0 < width <= limit)
            if width == 0 or width > limit or lo <= target < hi:
                code = "DEGENERATE_INTERVAL" if width == 0 else "IMPRECISE" if width > limit else "UNDECIDED"
                return fail_response(op, "insufficient", code, "The interval cannot settle the frozen comparison",
                                     next_owner="QR", verdict="inconclusive", **common)
            return make_response(operation=op, status="ok", next_owner="MV",
                                 verdict="support" if lo > target else "reject", **common)
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="QR",
                             verdict="inconclusive", activation_allowed=False)
    except (TypeError, ValueError, ArithmeticError):
        return fail_response(op, "invalid", "INVALID_PERIOD", "Malformed or unrepresentable period input",
                             next_owner="QR", verdict="inconclusive", activation_allowed=False)
