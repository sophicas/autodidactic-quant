"""Shared · performance: exact path returns, risk, Sharpe, drawdown, and activity metrics."""

from __future__ import annotations

from decimal import Decimal
import math
from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    to_decimal,
)


def performance(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute growth, risk, Sharpe, drawdown, conditional ratios, and cost metrics."""
    locator = payload.get("artifact_locator") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_INPUT", "Input payload must be a JSON object", next_owner="QD")

        currency = str(payload.get("currency", "USD"))
        frequency = str(payload.get("frequency", "daily"))
        mar = to_decimal(payload.get("mar", 0), "mar")

        returns: list[Decimal] = []
        labels: list[str] = []
        missing_count = 0
        stale_count = 0
        ruin_flag = False
        flow_adjusted = False
        opening_eq: Decimal | None = (
            to_decimal(payload["opening_equity"], "opening_equity")
            if payload.get("opening_equity") is not None
            else None
        )
        ending_eq: Decimal | None = None

        raw_valuations = payload.get("valuations")
        raw_returns = payload.get("returns")

        if isinstance(raw_valuations, list):
            points: list[dict[str, Any]] = []
            if opening_eq is not None:
                points.append(
                    {
                        "label": "open",
                        "equity": opening_eq,
                        "external_flow": Decimal("0"),
                        "flow_timing": "end",
                        "is_missing": False,
                        "is_stale": False,
                    }
                )
            for idx, v in enumerate(raw_valuations):
                if not isinstance(v, dict):
                    raise ContractError("INVALID_VALUATION", f"Valuation at index {idx} must be an object", next_owner="QD")
                lbl = str(v.get("session_id") or v.get("date") or v.get("timestamp") or f"T{idx}")
                is_missing = bool(v.get("is_missing", False)) or v.get("equity") is None
                is_stale = bool(v.get("is_stale", False))
                if is_stale:
                    stale_count += 1
                eq = None if is_missing else to_decimal(v["equity"], f"valuations[{idx}].equity")
                flow = to_decimal(v.get("external_flow", 0), f"valuations[{idx}].external_flow")
                if flow != 0:
                    flow_adjusted = True
                timing = str(v.get("flow_timing", "end")).lower()
                if timing not in {"end", "start"}:
                    raise ContractError("INVALID_FLOW_TIMING", f"flow_timing must be 'end' or 'start', got {timing!r}", next_owner="QD")
                points.append(
                    {
                        "label": lbl,
                        "equity": eq,
                        "external_flow": flow,
                        "flow_timing": timing,
                        "is_missing": is_missing,
                        "is_stale": is_stale,
                    }
                )

            if not points:
                return make_response(
                    status="insufficient",
                    operation="performance",
                    units={"currency": currency, "return": "decimal", "frequency": frequency},
                    counts={"observations": 0, "returns": 0, "missing": 0},
                    first_exception=make_exception("EMPTY_VALUATIONS", "No valuation points provided"),
                    next_owner="QD",
                    artifact_locator=locator,
                    reason="No valuation points provided",
                )

            if opening_eq is None:
                opening_eq = points[0]["equity"]
            labels.append(points[0]["label"])

            for idx in range(1, len(points)):
                prev_pt = points[idx - 1]
                cur_pt = points[idx]
                if prev_pt["is_missing"] or cur_pt["is_missing"]:
                    missing_count += 1
                    continue
                v_prev: Decimal = prev_pt["equity"]
                v_cur: Decimal = cur_pt["equity"]
                flow: Decimal = cur_pt["external_flow"]
                if cur_pt["flow_timing"] == "end":
                    base = v_prev
                    if base <= 0:
                        ruin_flag = True
                        break
                    r_t = (v_cur - flow) / base - Decimal("1")
                else:
                    base = v_prev + flow
                    if base <= 0:
                        ruin_flag = True
                        break
                    r_t = v_cur / base - Decimal("1")
                returns.append(r_t)
                labels.append(cur_pt["label"])
                ending_eq = v_cur

            if ending_eq is None and points[-1]["equity"] is not None:
                ending_eq = points[-1]["equity"]
        elif isinstance(raw_returns, list):
            labels = ["open"] + [f"T{i + 1}" for i in range(len(raw_returns))]
            for i, r in enumerate(raw_returns):
                if r is None:
                    missing_count += 1
                    continue
                returns.append(to_decimal(r, f"returns[{i}]"))
        else:
            return make_response(
                status="insufficient",
                operation="performance",
                units={"currency": currency, "return": "decimal", "frequency": frequency},
                counts={"observations": 0, "returns": 0},
                first_exception=make_exception("MISSING_SERIES", "Provide either 'valuations' or 'returns'"),
                next_owner="QD",
                artifact_locator=locator,
                reason="Provide either 'valuations' or 'returns'",
            )

        n = len(returns)
        if n == 0:
            return make_response(
                status="insufficient",
                operation="performance",
                units={"currency": currency, "return": "decimal", "frequency": frequency},
                counts={"returns": 0, "missing": missing_count, "stale": stale_count},
                first_exception=make_exception("NO_USABLE_RETURNS", "No usable return intervals available"),
                next_owner="QD",
                artifact_locator=locator,
                reason="No usable return intervals available",
            )

        if missing_count or stale_count or ruin_flag:
            return make_response(operation="performance", status="insufficient", next_owner="QD",
                                 reason="Stale or incomplete path or non-positive return denominator",
                                 counts={"missing": missing_count, "stale": stale_count}, artifact_locator=locator)
        if any(r < -1 for r in returns) or any(r == -1 for r in returns[:-1]):
            raise ContractError("RUIN", "Do not compound past exhaustion of capital")
        # Compounded wealth path starting at W_0 = 1
        wealth: list[Decimal] = [Decimal("1")]
        for r_t in returns:
            wealth.append(wealth[-1] * (Decimal("1") + r_t))
        # A round trip to the same observed NAV must recover its peak exactly.
        if isinstance(raw_valuations, list) and not flow_adjusted and opening_eq and opening_eq > 0:
            wealth = [p["equity"] / opening_eq for p in points]
        ending_wealth = wealth[-1]
        total_return = ending_wealth - Decimal("1")

        # CAGR (only when elapsed_years >= 1 and positive wealth)
        elapsed_years_raw = payload.get("elapsed_years")
        if elapsed_years_raw is not None:
            elapsed_years = to_decimal(elapsed_years_raw, "elapsed_years")
            if elapsed_years >= Decimal("1") and ending_wealth > 0:
                cagr_val = (ending_wealth.ln() / elapsed_years).exp() - Decimal("1")
                if not cagr_val.is_finite() or not math.isfinite(float(cagr_val)):
                    raise ContractError(
                        "NON_FINITE_NUMBER",
                        "Calculated CAGR must be finite and JSON-representable",
                        next_owner="QD",
                    )
                cagr_block: dict[str, Any] = {"value": cagr_val, "status": "ok"}
            else:
                cagr_block = {
                    "value": None,
                    "status": "not_applicable",
                    "reason": "span_shorter_than_one_complete_year" if elapsed_years < 1 else "non_positive_ending_wealth",
                }
        else:
            cagr_block = {"value": None, "status": "not_applicable", "reason": "elapsed_years_not_declared"}

        # Volatility (sample SD, divisor n - 1)
        mean_r = sum(returns) / Decimal(n)
        if n < 2:
            vol_block: dict[str, Any] = {"value": None, "status": "insufficient", "reason": "fewer_than_two_usable_periods"}
        else:
            var_r = sum((r_t - mean_r) ** 2 for r_t in returns) / Decimal(n - 1)
            vol_block = {"value": var_r.sqrt(), "status": "ok", "frequency": frequency}

        # Sharpe ratio (native period, matched cash returns or labelled zero-rate sensitivity)
        cash_returns_raw = payload.get("cash_returns")
        if cash_returns_raw is not None:
            if not isinstance(cash_returns_raw, list) or len(cash_returns_raw) != n:
                raise ContractError(
                    "MISMATCHED_CASH_SERIES",
                    f"cash_returns length must match returns length ({n})",
                    next_owner="QR",
                )
            cash_series = [to_decimal(c, f"cash_returns[{i}]") for i, c in enumerate(cash_returns_raw)]
            cash_convention = "matched_cash_series"
        else:
            cash_series = [Decimal("0")] * n
            cash_convention = "zero_rate_sensitivity"

        if n < 2:
            sharpe_block: dict[str, Any] = {
                "value": None,
                "status": "insufficient",
                "reason": "fewer_than_two_usable_periods",
                "cash_convention": cash_convention,
            }
        else:
            excess = [r_t - f_t for r_t, f_t in zip(returns, cash_series)]
            mean_x = sum(excess) / Decimal(n)
            var_x = sum((x - mean_x) ** 2 for x in excess) / Decimal(n - 1)
            if var_x == 0:
                sharpe_block = {
                    "value": None,
                    "status": "undefined",
                    "reason": "zero_excess_return_dispersion",
                    "cash_convention": cash_convention,
                    "annualised": False,
                }
            else:
                sharpe_block = {
                    "value": mean_x / var_x.sqrt(),
                    "status": "ok",
                    "frequency": frequency,
                    "cash_convention": cash_convention,
                    "annualised": False,
                }

        # Maximum drawdown including opening wealth W_0 = 1
        running_peak = wealth[0]
        running_peak_idx = 0
        max_dd = Decimal("0")
        mdd_peak_idx = 0
        mdd_trough_idx = 0

        for idx, w in enumerate(wealth):
            if w >= running_peak:
                running_peak = w
                running_peak_idx = idx
            dd = Decimal("1") - (w / running_peak) if running_peak > 0 else Decimal("1")
            if dd > max_dd:
                max_dd = dd
                mdd_peak_idx = running_peak_idx
                mdd_trough_idx = idx

        recovery_idx: int | None = None
        if max_dd > 0:
            peak_target = wealth[mdd_peak_idx]
            for idx in range(mdd_trough_idx + 1, len(wealth)):
                if wealth[idx] >= peak_target:
                    recovery_idx = idx
                    break
            recovered = recovery_idx is not None
        else:
            recovered = True
            recovery_idx = 0

        mdd_block: dict[str, Any] = {
            "value": max_dd,
            "status": "ok",
            "peak_index": mdd_peak_idx,
            "peak_label": labels[mdd_peak_idx] if mdd_peak_idx < len(labels) else str(mdd_peak_idx),
            "trough_index": mdd_trough_idx,
            "trough_label": labels[mdd_trough_idx] if mdd_trough_idx < len(labels) else str(mdd_trough_idx),
            "recovered": recovered,
            "recovery_index": recovery_idx,
            "recovery_label": labels[recovery_idx] if (recovery_idx is not None and recovery_idx < len(labels)) else None,
        }

        # Conditional metrics: Sortino & Calmar
        downside_sq = sum(min(Decimal("0"), r_t - mar) ** 2 for r_t in returns) / Decimal(n)
        if downside_sq == 0:
            sortino_block: dict[str, Any] = {"value": None, "status": "undefined", "reason": "zero_downside_deviation", "mar": mar}
        else:
            dd_dev = downside_sq.sqrt()
            sortino_block = {
                "value": (mean_r - mar) / dd_dev,
                "downside_deviation": dd_dev,
                "status": "ok",
                "mar": mar,
            }

        if cagr_block["status"] == "ok" and max_dd > 0:
            calmar_block: dict[str, Any] = {"value": cagr_block["value"] / max_dd, "status": "ok"}
        else:
            calmar_block = {
                "value": None,
                "status": "undefined" if max_dd == 0 and cagr_block["status"] == "ok" else "not_applicable",
                "reason": "zero_drawdown" if max_dd == 0 else cagr_block.get("reason", "cagr_unavailable"),
            }

        # Optional relative performance vs benchmark
        relative_block: dict[str, Any] | None = None
        bench_raw = payload.get("benchmark_returns")
        if bench_raw is not None:
            if not isinstance(bench_raw, list) or len(bench_raw) != n:
                raise ContractError("MISMATCHED_BENCHMARK", f"benchmark_returns length must equal {n}", next_owner="QR")
            bench = [to_decimal(b, f"benchmark_returns[{i}]") for i, b in enumerate(bench_raw)]
            active = [r_t - b_t for r_t, b_t in zip(returns, bench)]
            mean_a = sum(active) / Decimal(n)
            bench_wealth = Decimal("1")
            for b_t in bench:
                bench_wealth *= Decimal("1") + b_t
            bench_total = bench_wealth - Decimal("1")
            if n >= 2:
                var_a = sum((a - mean_a) ** 2 for a in active) / Decimal(n - 1)
                te = var_a.sqrt()
                ir = (mean_a / te) if te > 0 else None
            else:
                te = None
                ir = None
            relative_block = {
                "benchmark_total_return": bench_total,
                "active_total_return": total_return - bench_total,
                "mean_active_return": mean_a,
                "tracking_error": te,
                "information_ratio": ir,
            }

        # Costs and activity
        executions = payload.get("executions") or []
        initial_capital_raw = payload.get("initial_capital")
        initial_capital = (
            to_decimal(initial_capital_raw, "initial_capital")
            if initial_capital_raw is not None
            else opening_eq
        )
        executed_notional = Decimal("0")
        total_fees = Decimal("0")
        distinct_decisions: set[str] = set()
        for ex in executions:
            if isinstance(ex, dict):
                qty = abs(to_decimal(ex.get("signed_quantity", 0), "executions.signed_quantity"))
                price = to_decimal(ex.get("price", 0), "executions.price")
                notional = to_decimal(ex["notional"], "executions.notional") if ex.get("notional") is not None else qty * price
                fee = to_decimal(ex.get("fee", 0), "executions.fee")
                executed_notional += notional
                total_fees += fee
                if ex.get("parent_id"):
                    distinct_decisions.add(str(ex["parent_id"]))

        turnover = (
            (executed_notional / initial_capital)
            if (initial_capital is not None and initial_capital > 0)
            else None
        )
        net_pnl = (ending_eq - opening_eq) if (ending_eq is not None and opening_eq is not None) else None
        gross_pnl = (net_pnl + total_fees) if net_pnl is not None else None

        costs_activity = {
            "fill_count": len(executions),
            "distinct_decisions": len(distinct_decisions),
            "executed_notional": executed_notional,
            "turnover_vs_initial_capital": turnover,
            "turnover_halved": False,
            "total_fees": total_fees,
            "gross_pnl": gross_pnl,
            "net_pnl": net_pnl,
        }

        return make_response(
            status="ok",
            operation="performance",
            units={"currency": currency, "return": "decimal", "frequency": frequency},
            counts={
                "returns": n,
                "missing": missing_count,
                "stale": stale_count,
                "fills": len(executions),
            },
            first_exception=None,
            next_owner="MV",
            artifact_locator=locator,
            reason="Performance metrics calculated",
            opening_equity=opening_eq,
            ending_equity=ending_eq,
            period_returns=returns,
            wealth_path=wealth,
            total_return=total_return,
            cagr=cagr_block,
            volatility=vol_block,
            sharpe=sharpe_block,
            max_drawdown=mdd_block,
            sortino=sortino_block,
            calmar=calmar_block,
            relative_performance=relative_block,
            costs_and_activity=costs_activity,
            flow_adjusted=flow_adjusted,
            ruin_flag=ruin_flag,
        )
    except ContractError as exc:
        return make_response(
            status="invalid",
            operation="performance",
            counts={},
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner or "QD",
            artifact_locator=locator,
            reason=exc.message,
        )
