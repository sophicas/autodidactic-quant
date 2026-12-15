"""Performance & Reporting Analyst. Render only explicitly released evidence."""
from calendar import month_abbr
from datetime import date
from math import isclose, isfinite, isqrt, prod, sqrt

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_utc_micros,
)
from scripts.core.performance import performance
from scripts.core.scope import digest
from .render import document, panel, esc
from .confidence import VIEWS, confidence_panels

ROLLING = ("volatility", "sharpe", "sortino")
CHARTS = {
    "equity": "net returns",
    "excess": "aligned benchmark returns",
    "drawdown": "net returns",
    "duration": "net returns",
    "volatility": "a full rolling window",
    "sharpe": "a full window with varying excess returns and matching cash convention",
    "sortino": "a full window with downside variation",
    "distribution": "net returns",
    "monthly": "ordered daily or monthly dates",
    "gross_net": "aligned gross returns",
}
PANELS = {
    "in_out_sample": ("In-sample and out-of-sample results", "bar"),
    "sensitivity": ("Parameter sensitivity", "heatmap"),
    "walk_forward": ("Walk-forward results", "bar"),
    "turnover": ("Turnover", "line"),
    "costs": ("Transaction costs", "bar"),
    "allocation": ("Allocation over time", "line"),
    "correlation": ("Return correlations", "heatmap"),
    "risk_contribution": ("Risk contribution", "bar"),
    "strategy_attribution": ("Contribution by strategy", "bar"),
    "asset_attribution": ("Contribution by asset", "bar"),
    "factor_attribution": ("Contribution by factor", "bar"),
    "paper_comparison": ("Expected and simulated performance", "line"),
    "slippage": ("Execution slippage", "bar"),
}
METRICS = ("total_return", "max_drawdown", "volatility", "sharpe", "sortino", "cagr",
           "turnover", "fees")


def pra_timing_chain(payload):
    """Check timezone-aware PRA stage ordering without claiming historical PIT availability."""
    if not isinstance(payload, dict):
        return make_response(
            status="invalid",
            operation="pra_timing_chain",
            first_exception=make_exception("INVALID_PAYLOAD", "Payload must be a JSON object"),
            next_owner="PRA",
        )
    stages = payload.get("stages")
    if not isinstance(stages, list):
        return make_response(
            status="invalid",
            operation="pra_timing_chain",
            first_exception=make_exception("INVALID_STAGES", "stages must be a list"),
            next_owner="PRA",
        )
    required = payload.get("required_stages", ["readiness", "fit_cutoff", "issuance"])
    if not isinstance(required, list) or not required or any(not isinstance(x, str) or not x.strip() for x in required):
        return make_response(
            status="invalid",
            operation="pra_timing_chain",
            first_exception=make_exception("INVALID_REQUIRED_STAGES", "required_stages must be a non-empty string list"),
            next_owner="PRA",
        )
    required = list(dict.fromkeys(required))
    by_name = {}
    for stage in stages:
        if not isinstance(stage, dict) or not isinstance(stage.get("stage"), str) or not stage["stage"].strip():
            return make_response(
                status="invalid",
                operation="pra_timing_chain",
                first_exception=make_exception("INVALID_STAGE", "Each stage needs a non-empty stage name"),
                next_owner="PRA",
            )
        name = stage["stage"].strip()
        if name in by_name:
            return make_response(
                status="invalid",
                operation="pra_timing_chain",
                first_exception=make_exception("DUPLICATE_STAGE", f"Duplicate stage: {name}"),
                next_owner="PRA",
            )
        try:
            timestamp = parse_aware_datetime(stage.get("timestamp"), f"{name}.timestamp")
        except (ContractError, KeyError, TypeError, ValueError) as exc:
            code = exc.code if isinstance(exc, ContractError) else "INVALID_TIMESTAMP"
            return make_response(
                status="invalid",
                operation="pra_timing_chain",
                first_exception=make_exception(code, f"{name} requires a timezone-aware timestamp"),
                next_owner="PRA",
            )
        by_name[name] = to_utc_micros(timestamp)

    missing = [name for name in required if name not in by_name]
    if missing:
        return make_response(
            status="invalid",
            operation="pra_timing_chain",
            counts={"stages": len(stages), "missing": len(missing)},
            first_exception=make_exception("MISSING_STAGE", f"Missing stage(s): {missing}"),
            next_owner="PRA",
        )
    ordered = [by_name[name] for name in required]
    if any(right < left for left, right in zip(ordered, ordered[1:])):
        return make_response(
            status="invalid",
            operation="pra_timing_chain",
            counts={"stages": len(stages), "missing": 0},
            first_exception=make_exception("REVERSED_TIMING_CHAIN", "Required stages must be ordered"),
            next_owner="PRA",
        )
    return make_response(
        status="ok",
        operation="pra_timing_chain",
        units={"time": "UTC ISO-8601"},
        counts={"stages": len(stages), "missing": 0},
        first_exception=None,
        next_owner="PRA",
        pit_certified=False,
        chronological=True,
        stage_order=required,
    )


def require(condition, message):
    if not condition:
        raise ContractError("INVALID_REPORT", message, next_owner="PRA")


def text(value):
    return isinstance(value, str) and bool(value.strip())


def number(x):
    return type(x) in (int, float) and isfinite(x)


def vector(values, n, field):
    require(isinstance(values, list) and len(values) == n and all(map(number, values)),
            f"{field} requires {n} aligned finite numbers")
    return values


def inputs(p):
    source = p.get("source")
    if "source" in p:
        require(isinstance(source, dict) and "returns" not in p, "Use one performance source")
        body = {k: v for k, v in source.items() if k != "dispatch"}
        receipt = source.get("dispatch", {})
        require(receipt.get("evidence_digest") == digest(body) and source.get("output_version") == 1
                and receipt.get("outcome") == "review_required" and source.get("status") == "ok",
                "Need an intact full successful v1 result. Use narrative only for a blocked source")
        result = source
        if source["operation"] == "replay":
            schedule = p.get("schedule")
            require(schedule in source["schedules"], "Select a released replay schedule")
            branch = source["schedules"][schedule]
            require(branch["status"] == "ok", "Unusable schedule")
            result = branch["performance"]
        else:
            require("schedule" not in p, "schedule requires replay")
        require(result["operation"] == "performance" and result["status"] == "ok",
                "Expected a successful performance result")
        require(p.get("frequency", result["units"]["frequency"]) == result["units"]["frequency"],
                "Source frequency mismatch")
        require(p.get("mar", result["sortino"]["mar"]) == result["sortino"]["mar"],
                "Source MAR mismatch")
        return result
    require("schedule" not in p, "schedule requires replay")
    if "window" in p and not p.get("returns"):
        _validate_window(p["window"], 0)
    if "returns" not in p:
        require(not set(p).intersection({"dates", "cash_returns", "benchmark_returns", "gross_returns", "mar"}),
                "Aligned series require a return path")
        return None
    require(text(p.get("frequency")), "Declare the return frequency")
    require(number(p.get("mar", 0)), "Use a numeric minimum acceptable return")
    result = performance({k: p[k] for k in ("returns", "frequency", "cash_returns", "mar") if k in p})
    require(result["status"] == "ok", result.get("reason", "Invalid returns"))
    return result


def _validate_window(window, n):
    if type(window) is not int or not 2 <= window <= n:
        raise ContractError(
            "INVALID_WINDOW",
            "A full window is required. The rolling window must be an integer of at least 2 "
            f"and cannot exceed the number of available returns ({n}).",
            next_owner="PRA",
        )


class _RollingMoments:
    """Exact sums on a common binary scale avoid cancellation when points leave."""

    def __init__(self, dispersion=True):
        self.scale = 1
        self.total = 0
        self.squares = 0 if dispersion else None

    def update(self, value, sign):
        # Every finite float has a power-of-two denominator. Only increase the
        # scale when an incoming value needs more bits, never using future data.
        num, den = value.as_integer_ratio()
        if den > self.scale:
            factor = den // self.scale
            self.total *= factor
            if self.squares is not None:
                self.squares *= factor * factor
            self.scale = den
        x = num * (self.scale // den)
        self.total += sign * x
        if self.squares is not None:
            self.squares += sign * x * x

    def mean(self, n):
        return (self.total / self.scale) / n

    def stdev(self, n):
        # Sample variance is (n * sum(x²) - sum(x)²) / (n * (n-1)).
        num = n * self.squares - self.total * self.total
        if not num:
            return 0.0
        den = n * (n - 1)
        # As in statistics.stdev, retain two guard bits beyond binary64 and
        # round the root to odd before division. Squaring tiny floats can underflow.
        shift = max(0, 55 + (den.bit_length() - num.bit_length()) // 2)
        num <<= 2 * shift
        root = isqrt(num // den)
        if root * root * den != num:
            root |= 1
        return root / (self.scale << shift)


def rolling(r, cash, mar, window):
    """Return one observation per complete trailing window, oldest first."""
    _validate_window(window, len(r))
    require(cash is None or len(cash) == len(r), "Cash must align with returns")
    count = len(r) - window + 1
    vol = [None] * count
    sharpe = [None] * count if cash is not None else []
    sortino = [None] * count
    net, excess = _RollingMoments(), _RollingMoments()
    losses = _RollingMoments(dispersion=False)

    def update(i, sign):
        value = r[i]
        net.update(value, sign)
        if cash is not None:
            excess.update(value - cash[i], sign)
        losses.update(min(value - mar, 0)**2, sign)

    for i in range(len(r)):
        if i >= window:
            update(i - window, -1)
        update(i, 1)
        start = i + 1 - window
        if start < 0:
            continue
        vol[start] = net.stdev(window) * 100
        if cash is not None:
            sd = excess.stdev(window)
            if sd:
                sharpe[start] = excess.mean(window) / sd
        downside = sqrt(losses.mean(window))
        if downside:
            sortino[start] = (net.mean(window) - mar) / downside
    return vol, sharpe, sortino


def paths(p, result, charts, metrics):
    r = result["period_returns"]
    n = len(r)
    vector(p.get("returns", r), n, "returns")
    freq = result["units"]["frequency"]
    w = p.get("window", 20)
    # A short report with no requested rolling view can still show its other
    # charts. Never shorten a prespecified window to manufacture observations.
    requested = any(key in ROLLING for field in ("charts", "add_charts") for key in p.get(field, []))
    if "window" in p or requested:
        _validate_window(w, n)
    mar = result["sortino"]["mar"]
    convention = result["sharpe"]["cash_convention"]
    cash = [0]*n if convention == "zero_rate_sensitivity" else None
    if "cash_returns" in p:
        cash = vector(p["cash_returns"], n, "cash_returns")
        require(convention == "matched_cash_series", "Cannot replace source cash assumption")
        check = performance({"returns": r, "cash_returns": cash})["sharpe"]["value"]
        original = result["sharpe"]["value"]
        require(check == original or (number(check) and number(original) and isclose(check, original)),
                "Cash series differs from source Sharpe")
    labels = list(range(1, n+1))
    if "dates" in p:
        labels = p["dates"]
        require(isinstance(labels, list) and len(labels) == n and all(map(text, labels))
                and labels == sorted(set(labels)) and all(date.fromisoformat(s).isoformat() == s for s in labels),
                "Use one increasing ISO date per interval")
    axis = ["Open", *labels]
    wealth = result["wealth_path"]
    equity = {"Net": wealth}
    if "benchmark_returns" in p:
        b = vector(p["benchmark_returns"], n, "benchmark_returns")
        bench = performance({"returns": b})
        require(bench["status"] == "ok", "Invalid benchmark path")
        relative = result.get("relative_performance")
        if relative:
            require(isclose(relative["benchmark_total_return"], bench["total_return"], abs_tol=1e-12),
                    "Benchmark differs from recorded total")
        equity["Benchmark"] = bench["wealth_path"]
        gap = [(a-b)*100 for a, b in zip(wealth, equity["Benchmark"])]
        charts["excess"] = ("Cumulative return difference", "percentage points", axis, {"Net less benchmark": gap})
    charts["equity"] = ("Growth of one unit", "wealth index", axis, equity)
    if "gross_returns" in p:
        g = vector(p["gross_returns"], n, "gross_returns")
        gross = performance({"returns": g})
        require(gross["status"] == "ok", "Invalid gross path")
        charts["gross_net"] = ("Before and after costs", "wealth index", axis,
                               {"Gross": gross["wealth_path"], "Net": wealth})
    peak, last = 1, 0
    dd, duration = [], []
    for i, v in enumerate(wealth):
        if v >= peak:
            peak, last = v, i
        dd.append((v/peak-1)*100)
        duration.append(i-last)
    charts["drawdown"] = ("Underwater drawdown", "% below peak", axis, {"Net": dd})
    charts["duration"] = ("Time below peak", "periods", axis, {"Duration": duration})
    if w <= n and ("charts" not in p or requested):
        for key, values in zip(ROLLING, rolling(r, cash, mar, w)):
            if any(v is not None for v in values):
                charts[key] = (f"Rolling {key.title()} · {w} periods", "%" if key == "volatility" else "ratio",
                               labels[w-1:], {key.title(): values})
    low, high = min(r), max(r)
    bins = min(20, int(sqrt(n))+1) if high > low else 1
    width = (high-low)/bins
    counts = [0]*bins
    for v in r:
        counts[min(bins-1, int((v-low)/width)) if width else 0] += 1
    edges = [f"{low+i*width:.3%}" for i in range(bins)]
    charts["distribution"] = ("Net return distribution", f"count by lower edge · maximum {high:.3%}",
                              edges, {"Intervals": counts}, "bar")
    if "dates" in p and freq in ("daily", "monthly"):
        groups = {}
        for day, v in zip(labels, r):
            groups.setdefault(day[:7], []).append(v)
        require(freq != "monthly" or len(groups) == n, "Repeated monthly interval")
        years = sorted({day[:4] for day in labels})
        cols = {}
        for m in range(1, 13):
            months = [groups.get(f"{y}-{m:02}") for y in years]
            cols[month_abbr[m]] = [round((prod(1+v for v in vs)-1)*100, 4) if vs else None for vs in months]
        charts["monthly"] = ("Monthly net returns", "% compounded over supplied intervals, including partial months",
                             years, cols, "heatmap")
    metrics["total_return"] = ("Total return", f'{result["total_return"]:.2%}')
    for key in ("max_drawdown", "volatility", "sharpe", "sortino", "cagr"):
        v = result[key]["value"]
        if v is not None:
            label = "CAGR" if key == "cagr" else key.replace("_", " ").capitalize()
            metrics[key] = (label, f"{v:.3f}" if key in ("sharpe", "sortino") else f"{v:.2%}")
    costs = result["costs_and_activity"]
    if costs["fill_count"]:
        metrics["fees"] = ("Fees · " + result["units"]["currency"], costs["total_fees"])
        if costs["turnover_vs_initial_capital"] is not None:
            metrics["turnover"] = ("Turnover / initial capital", f'{costs["turnover_vs_initial_capital"]:.2%}')
    return (f"{n} {freq} intervals · {labels[0]} to {labels[-1]} · native-period ratios and volatility · "
            f"Sharpe uses {convention.replace('_', ' ')} · Sortino target {mar:.4%} · rolling window {w}")


def selection(p, field, defaults, allowed):
    ids = p.get(field, defaults)
    require(isinstance(ids, list) and all(text(k) and k in allowed for k in ids)
            and len(ids) == len(set(ids)), f"Unknown or duplicate {field} ID")
    return ids


def final_report(p):
    try:
        return _build(p)
    except (KeyError, TypeError, AttributeError, ValueError, ArithmeticError, IndexError) as exc:
        reason = str(exc)[:200]
        code = "INVALID_WINDOW" if isinstance(exc, ContractError) and exc.code == "INVALID_WINDOW" else "INVALID_REPORT"
        return make_response(operation="final_report", status="invalid", next_owner="PRA",
                             first_exception=make_exception(code, reason), reason=reason)


def _build(p):
    for key in ("title", "version", "evidence", "summary", "uncertainty", "limitations"):
        require(text(p.get(key)), f"Missing {key}")
    require(isinstance(p["holds"], list) and all(map(text, p["holds"])), "List all holds")
    require(p["verdict"] in ("supported", "rejected", "inconclusive", "blocked", "unfinished", "declined"),
            "Use a recorded verdict")
    result = inputs(p)
    charts, metrics = {}, {}
    note = paths(p, result, charts, metrics) if result else "No return path supplied."
    if "schedule" in p:
        note += " · Replay schedule " + p["schedule"]
    for key, item in p.get("panels", {}).items():
        require(text(key) and key not in CHARTS and key not in VIEWS, "Reserved chart ID")
        title, kind = PANELS.get(key, (None, None))
        title, kind = item.get("title", title), item.get("kind", kind)
        labels, series = item["labels"], item["series"]
        require(kind in ("bar", "line", "heatmap", "table", "candlestick") and text(title) and text(item["unit"])
                and isinstance(labels, list) and labels and all(map(text, labels))
                and isinstance(series, dict) and series and all(map(text, series)), "Invalid panel")
        require(kind in ("table", "heatmap") or len(series) <= 6, "Use at most six plotted series")
        for name, col in series.items():
            vector(col, len(labels), name)
        if kind == "candlestick":
            fields = ("open", "high", "low", "close")
            require(set(series) == set(fields), "Candles require open, high, low and close")
            series = {k: series[k] for k in fields}
            require(all(low <= min(op, close) <= max(op, close) <= high
                        for op, high, low, close in zip(*series.values())), "Invalid candle range")
        charts[key] = (title, item["unit"], labels, series, kind)
    for key, value in p.get("data", {}).items():
        require(text(key) and key not in METRICS and (number(value) or text(value)), "Invalid data item")
        metrics[key] = (key, value)
    confidence = confidence_panels(p.get("confidence", {}))
    allowed = set(CHARTS) | set(PANELS) | set(charts) | set(VIEWS)
    defaults = [k for k in [*CHARTS, *PANELS] if k in charts]
    defaults.extend(confidence)
    defaults.extend(k for k in p.get("panels", {}) if k not in PANELS)
    selected = selection(p, "charts", defaults, allowed)
    additions = selection(p, "add_charts", [], allowed)
    # Explicit additions follow the base report even for optional standard panel IDs.
    chart_ids = list(dict.fromkeys(selected + additions))
    if "charts" not in p:
        chart_ids = [k for k in chart_ids if k not in additions] + additions
    metric_ids = selection(p, "metrics", list(metrics), set(METRICS) | set(metrics))
    gaps = [f"{k} requires {CHARTS.get(k, 'a released panel')}" for k in chart_ids
            if k not in charts and k not in VIEWS]
    for k in VIEWS:
        if k not in confidence and (k in chart_ids or ("charts" not in p and (result or "confidence" in p))):
            evidence = "dated rolling intervals" if k == "rolling_confidence" else "paired comparison results"
            gaps.append(f"{k} requires released {evidence}")
    gaps.extend(f"{k} unavailable" for k in metric_ids if k not in metrics)
    if result and "charts" not in p:
        gaps.extend(f"{k} requires {v}" for k, v in CHARTS.items() if k not in charts)
    if result and "metrics" not in p:
        gaps.extend(f"{k} unavailable" for k in ("volatility", "sharpe", "sortino") if k not in metrics)
    gaps = list(dict.fromkeys(gaps))
    notes = p.get("chart_notes", {})
    require(isinstance(notes, dict) and set(notes) <= allowed and all(map(text, notes.values())),
            "Chart notes require a known ID and text")
    figures = []
    for key in chart_ids:
        if key not in charts and key not in confidence:
            continue
        title, body = confidence[key] if key in confidence else panel(*charts[key], chart_id=key)
        if key in notes:
            body += f'<p class="note">{esc(notes[key])}</p>'
        figures.append((title, body))
    cards = [metrics[k] for k in metric_ids if k in metrics]
    source_id = p["source"]["dispatch"]["evidence_digest"] if "source" in p else digest(p)
    return make_response(status="ok", operation="final_report", next_owner="PRA",
                         counts={"charts": len(figures), "metrics": len(cards), "gaps": len(gaps)},
                         verdict=p["verdict"], blocked=p["verdict"] != "supported",
                         active_holds=p["holds"], gaps=gaps, source_digest=source_id,
                         html=document(p, cards, figures, gaps, note, source_id))
