"""Join the frozen trading mandate, source vintages, journal and paired evidence.

Only the custodian calls these checks with current, authenticated receipts. A matched
accounting replay by itself never establishes support for a trading claim.
"""

from decimal import Context, Decimal, localcontext
from random import Random
from re import search

from scripts.core.contracts import ContractError, parse_aware_datetime as at, to_decimal as number
from scripts.core.scope import digest, identifier

from .evidence import require


_RULE = {
    "paired_unit",
    "outcome_unit",
    "block_length",
    "min_blocks",
    "draws",
    "seed",
    "alpha",
    "max_width",
    "threshold",
}
_MANDATE = {"benchmark", "costs", "instruments", "calendar_digest", "baseline_digest", "rule"}
_CLAIM = {"kind", "verdict", "limitations", "hypothesis", "benchmark", "costs", "instruments"}


def check_terms(scope, release, replay):
    """Check the known interval at each use, including pre-existing inventory and orders."""
    try:
        _dated_terms(scope, release["payload"], replay["payload"], replay["result"])
    except ContractError:
        raise
    except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError, IndexError) as exc:
        raise ContractError("INVALID_TERMS", "Incomplete temporal evidence") from exc


def _dated_terms(scope, release, history, result):
    cutoff = at(scope["as_of"])
    windows = {}
    for t in release["instruments"]:
        symbol = t["instrument"]
        meta = release["metadata"][symbol]
        windows[symbol] = (
            at(meta["available_at"]),
            at(meta["valid_from"]),
            at(meta["valid_to"]) if "valid_to" in meta else None,
            t,
        )

    def use(symbol, when, kind=""):
        known, first, end, t = windows[symbol]
        # There is no intra-timestamp publication sequence in the release metadata.
        require(known < when <= cutoff and first <= when, "TERMS_NOT_KNOWN")
        if end is not None and when >= end:
            # A published close terminates trading. Existing claims can still be settled
            # under those same rules. No new target or fill may use an expired vintage.
            closing = when == end and (
                kind == "delist" or (kind == "expiry" and when == at(t["expires_at"]))
            )
            outcome = (
                t["market"] == "PREDICTION"
                and end >= at(t["close_at"])
                and kind in {"resolve", "void", "dispute", "holding"}
            )
            require(closing or outcome, "TERMS_EXPIRED")

    opening = history["opening"]
    start = at(opening["timestamp"])
    for group in ("marks", "orders", "positions", "borrows"):
        for row in opening.get(group, []):
            symbol = row["instrument"]
            use(symbol, start, "holding" if group == "positions" else "")
            if group == "orders":
                use(symbol, at(row["timestamp"]))
            if "as_of" in row:
                use(symbol, at(row["as_of"]))

    trace = result["trace"]
    events = history["events"]
    require(len(trace) == len(events) > 0, "INCOMPLETE_REPLAY")
    for event, row in zip(events, trace):
        when, kind = at(event["timestamp"]), event["kind"]
        require(when == at(row["timestamp"]) and event["event_id"] == row["event_id"], "EVENT_MISMATCH")
        if "instrument" in event:
            symbol = event["instrument"]
            use(symbol, when, kind)
            if "as_of" in event:
                use(symbol, at(event["as_of"]), kind)
            if kind in {"mark", "quote", "trade", "liquidation"} and "source_time" in event:
                use(symbol, at(event["source_time"]), kind)
            terms = windows[symbol][3]
            if terms["market"] == "OPTIONS" and kind in {"expiry", "exercise", "assignment"}:
                use(terms["underlying"], when)
        for fill in row["fills"]:
            use(fill["instrument"], when)
        for pos in row["balances"]["positions"]:
            use(pos["instrument"], when, "holding")
        for order in row["balances"]["orders"]:
            use(order["instrument"], when)


def _mandate(scope, claim, release, replay, comparison):
    plan = scope.get("evaluation")
    require(
        isinstance(plan, dict)
        and plan.keys() == _MANDATE
        and isinstance(plan["rule"], dict)
        and plan["rule"].keys() == _RULE,
        "MISSING_MANDATE",
    )
    identifier(plan["benchmark"], "benchmark")
    require(plan["costs"] == "replay_net", "COST_RULE")
    require(
        isinstance(claim, dict)
        and claim.keys() == _CLAIM
        and claim["kind"] == "trading"
        and claim["verdict"] == "supported"
        and claim["hypothesis"] == scope["hypothesis"]
        and all(claim[k] == plan[k] for k in ("benchmark", "costs", "instruments"))
        and isinstance(claim["limitations"], str)
        and claim["limitations"].strip(),
        "UNSUPPORTED_CLAIM",
    )
    symbols = plan["instruments"]
    require(
        isinstance(symbols, list) and symbols and len(set(symbols)) == len(symbols),
        "UNSUPPORTED_INSTRUMENT",
    )
    for s in symbols:
        identifier(s, "instrument")
    release_data, history = release["payload"], replay["payload"]
    require(
        release_data["scope_record"] == scope
        and release["result"]["release_id"] == scope["release"]
        and digest(release_data["instruments"]) == digest(history["instruments"])
        and history["version"] == scope["build"],
        "STALE_RELEASE",
    )
    require(
        replay["operation"] == "market_replay"
        and comparison["operation"] == "qr_paired_periods"
        and comparison["partition"] == replay["partition"] == "protected"
        and comparison["source"] == replay["job"]
        and comparison["actor"] == replay["actor"]
        and comparison["role"] == replay["role"] == "MV",
        "UNLINKED_COMPARISON",
    )
    fingerprint = digest(scope)
    require(all(j["scope"] == fingerprint for j in (release, replay, comparison)), "STALE_SCOPE")
    result = replay["result"]
    require(
        result["complete"] is True
        and result["status"] == "ok"
        and result["version"] == scope["build"]
        and result["base_currency"] == history["base_currency"],
        "INCOMPLETE_REPLAY",
    )
    eligible = {t["instrument"] for t in history["instruments"] if t["market"] != "INDICES"}
    eligible.difference_update(release["result"].get("historical_only", []))
    traded = {
        fill["instrument"]
        for row in result["trace"]
        for fill in row["fills"]
        if number(fill["signed_quantity"]) != 0 and row["kind"] in {"quote", "trade"}
    }
    require(set(symbols) <= eligible & traded, "UNSUPPORTED_INSTRUMENT")
    paired = comparison["payload"]
    require(
        paired.keys() == _RULE | {"horizon", "calendar", "baseline", "candidate"}
        and paired["horizon"] == scope["horizon"]
        and paired["outcome_unit"] == result["base_currency"]
        and digest({k: paired[k] for k in _RULE}) == digest(plan["rule"])
        and digest(paired["baseline"]) == plan["baseline_digest"]
        and digest(paired["calendar"]) == plan["calendar_digest"],
        "FROZEN_COMPARISON",
    )
    ids = [digest(identifier(row["id"], "observation")) for row in paired["calendar"]]
    require(
        ids and len(ids) == len(set(ids)) and ids == replay["observations"] == comparison["observations"],
        "OBSERVATION_HISTORY",
    )
    return plan


def _period_values(replay, paired, benchmark):
    """Use every intervening event. Only external capital flows are excluded from net P&L."""
    history, result = replay["payload"], replay["result"]
    trace = result["trace"]
    require(len(trace) == len(history["events"]) > 0, "INCOMPLETE_REPLAY")
    calendar = paired["calendar"]
    require(
        len(calendar) == len(paired["candidate"]) == len(paired["baseline"])
        and calendar[-1]["id"] == trace[-1]["event_id"],
        "INCOMPLETE_COMPARISON",
    )
    start = previous = number(result["opening_state"]["equity"])
    capital = period_flow = Decimal(0)
    effects = []
    for event, row in zip(history["events"], trace):
        require(
            event["event_id"] == row["event_id"] and at(event["timestamp"]) == at(row["timestamp"]),
            "EVENT_MISMATCH",
        )
        if event["kind"] == "cash_flow" and event["reason"] == "external":
            currency = event["currency"]
            rates = {r["currency"]: number(r["rate"]) for r in row["balances"]["rates"]}
            rate = Decimal(1) if currency == history["base_currency"] else rates[currency]
            change = number(event["amount"]) * rate
            capital += change
            period_flow += change
        i = len(effects)
        if i >= len(calendar) or calendar[i]["id"] != row["event_id"]:
            continue
        stamp = calendar[i]
        # Market replay resolves microseconds. A later tick can parse to the same Python datetime.
        require(
            not search(r"[.,]\d{6}\d*[1-9]", stamp["timestamp"])
            and at(stamp["timestamp"]) == at(row["timestamp"])
            and stamp.get("sequence") == row["sequence"],
            "UNMATCHED_CLOCK",
        )
        left, right = paired["candidate"][i], paired["baseline"][i]
        require(left["id"] == right["id"] == stamp["id"], "UNMATCHED_PERIODS")
        equity = number(row["balances"]["equity"])
        net = equity - previous - period_flow
        require(number(left["value"]) == net, "UNMATCHED_NET")
        baseline = number(right["value"])
        if benchmark == "cash_flat":
            require(baseline == 0, "BENCHMARK_MISMATCH")
        effects.append(net - baseline)
        previous, period_flow = equity, Decimal(0)
    require(
        len(effects) == len(calendar)
        and previous == number(result["ending_equity"])
        and capital == number(result["external_flow"])
        and previous - start - capital == number(result["net_pnl"]),
        "INCOMPLETE_COMPARISON",
    )
    return effects


def _bounds(values, block, draws, seed, alpha):
    """Recompute the declared interval from sliding contiguous window totals."""
    n = len(values)
    complete, remainder = divmod(n, block)

    def windows(length):
        total = sum(values[:length])
        blocks = [total]
        for start in range(1, n - block + 1):
            total += values[start + length - 1] - values[start - 1]
            blocks.append(total)
        return blocks

    chunks = windows(block)
    last = windows(remainder) if remainder else []
    rng = Random(seed)
    means = []
    for _ in range(draws):
        total = sum(rng.choice(chunks) for _ in range(complete))
        if remainder:
            total += rng.choice(last)
        means.append(total / n)
    means.sort()

    def percentile(p):
        location = p * (draws - 1)
        index = int(location)
        weight = location - index
        if not weight:
            return means[index]
        return means[index] + weight * (means[index + 1] - means[index])

    return percentile(alpha / 2), percentile(1 - alpha / 2)


def _decision(comparison, values):
    data, report = comparison["payload"], comparison["result"]
    require(
        report["operation"] == "qr_paired_periods"
        and report["status"] == "ok"
        and report["verdict"] == "support"
        and report["precision_met"] is True
        and report["first_exception"] is None
        and report["activation_allowed"] is False,
        "UNSUPPORTED_COMPARISON",
    )
    n = len(values)
    block, draws, minimum, seed = (data[k] for k in ("block_length", "draws", "min_blocks", "seed"))
    alpha, threshold, maximum = (number(data[k]) for k in ("alpha", "threshold", "max_width"))
    require(
        all(type(x) is int for x in (block, draws, minimum, seed))
        and block >= 1
        and n // block >= minimum >= 2
        and 0 < alpha < 1
        and draws * alpha >= 2
        and maximum > 0,
        "INADEQUATE_SAMPLE",
    )
    require(
        report["counts"] == dict(paired=n, complete_blocks=n // block, min_blocks=minimum, draws=draws)
        and report["calendar_digest"] == digest(data["calendar"])
        and report["horizon"] == data["horizon"]
        and report["units"] == {"period": data["paired_unit"], "effect": data["outcome_unit"]}
        and report["block_length"] == block
        and report["seed"] == seed
        and number(report["alpha"]) == alpha
        and number(report["threshold"]) == threshold
        and number(report["max_width"]) == maximum,
        "WRONG_COMPARISON",
    )
    low, high = _bounds(values, block, draws, seed, alpha)
    mean = sum(values) / n
    require(
        number(report["mean_delta"]) == mean
        and list(map(number, report["interval"])) == [low, high]
        and number(report["width"]) == high - low,
        "COMPARISON_MISMATCH",
    )
    require(0 < high - low <= maximum and min(mean, low) > threshold, "UNSUPPORTED_COMPARISON")


def check_support(scope, claim, release, replay, comparison):
    """Join signed trading support to the protected net comparison and its fixed uncertainty rule."""
    try:
        with localcontext(Context(prec=50)):
            plan = _mandate(scope, claim, release, replay, comparison)
            values = _period_values(replay, comparison["payload"], plan["benchmark"])
            _decision(comparison, values)
        return tuple(plan["instruments"])
    except ContractError:
        raise
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError, IndexError) as exc:
        raise ContractError("INVALID_SUPPORT", "Incomplete or malformed trading evidence") from exc
