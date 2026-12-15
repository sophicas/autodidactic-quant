"""Portfolio Manager operations: funding, capacity, paired books, attribution, and optimisation."""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
import math
from typing import Any, Callable

from scripts.core.contracts import ContractError, make_exception, make_response, parse_aware_datetime, to_decimal
from scripts.core.symmetric import checked_covariance

_ROUND_MODES = {"floor": ROUND_FLOOR, "round": ROUND_HALF_UP, "ceil": ROUND_CEILING}
_ZERO = Decimal("0")
_ONE = Decimal("1")


def _run_pm(operation: str, payload: Any, fn: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    locator = payload.get("artifact_locator") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_PAYLOAD", "Payload must be a JSON object")
        result = fn(payload)
    except ContractError as exc:
        result = dict(status="invalid", next_owner=exc.next_owner or "PM",
                      first_exception=make_exception(exc.code, exc.message, **exc.details))
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        result = dict(status="invalid", next_owner="PM",
                      first_exception=make_exception("INVALID_INPUT", str(exc)[:180]))
    if result["status"] != "ok":
        result["blocked"] = True
        if operation == "pm_funding":
            result["funding_ok"] = False
        if operation == "pm_capacity":
            result["capacity_ok"] = False
    return make_response(operation=operation, artifact_locator=locator, **result)


def _lot_round(raw_qty: Decimal, lot_size: Decimal, rule: str) -> Decimal:
    if lot_size <= _ZERO:
        raise ContractError("INVALID_LOT_SIZE", f"lot_size must be positive, got {lot_size}")
    mode = _ROUND_MODES.get(rule)
    if mode is None:
        raise ContractError("INVALID_LOT_RULE", f"Unsupported lot_rule: {rule!r}")
    units = (raw_qty / lot_size).to_integral_value(rounding=mode)
    return units * lot_size


def _compound_returns(returns: list[Decimal]) -> Decimal:
    acc = _ONE
    for r in returns:
        acc *= _ONE + r
    return acc - _ONE


def _max_drawdown(returns: list[Decimal]) -> Decimal:
    peak = _ONE
    equity = _ONE
    max_dd = _ZERO
    for r in returns:
        equity *= _ONE + r
        if equity > peak:
            peak = equity
        if peak > _ZERO:
            dd = (peak - equity) / peak
            if dd > max_dd:
                max_dd = dd
    return max_dd


def _solve_box_eq_qp(cov: list[list[float]], lower: list[float], upper: list[float], target: float) -> list[float]:
    n = len(cov)
    w = lower[:]
    rem = target - sum(w)
    for i in range(n):
        add = min(upper[i] - w[i], max(0.0, rem))
        w[i] += add
        rem -= add
    for _ in range(5000):
        grad = [sum(cov[i][j] * w[j] for j in range(n)) for i in range(n)]
        max_step = 0.0
        for i in range(n):
            for j in range(i + 1, n):
                denom = cov[i][i] + cov[j][j] - 2.0 * cov[i][j]
                lo_d = max(lower[i] - w[i], w[j] - upper[j])
                hi_d = min(upper[i] - w[i], w[j] - lower[j])
                if lo_d >= hi_d:
                    continue
                if denom > 1e-15:
                    delta = -(grad[i] - grad[j]) / denom
                else:
                    delta = hi_d if (grad[i] - grad[j]) < 0 else lo_d
                delta = max(lo_d, min(hi_d, delta))
                if abs(delta) > max_step:
                    max_step = abs(delta)
                if abs(delta) > 1e-15:
                    w[i] += delta
                    w[j] -= delta
                    for k in range(n):
                        grad[k] += (cov[k][i] - cov[k][j]) * delta
        if max_step < 1e-13:
            break
    return w


def _verify_kkt(cov: list[list[float]], w: list[float], lower: list[float], upper: list[float], target: float, tol: float = 1e-7) -> dict[str, Any]:
    n = len(cov)
    grad = [sum(cov[i][j] * w[j] for j in range(n)) for i in range(n)]
    interior = [i for i in range(n) if lower[i] + 1e-9 < w[i] < upper[i] - 1e-9]
    if interior:
        nu = sum(grad[i] for i in interior) / len(interior)
    else:
        lo_nu = max((grad[i] for i in range(n) if upper[i] > lower[i] and w[i] >= upper[i] - 1e-9), default=-math.inf)
        hi_nu = min((grad[i] for i in range(n) if upper[i] > lower[i] and w[i] <= lower[i] + 1e-9), default=math.inf)
        nu = min(hi_nu, max(0.0, lo_nu))
    max_res = abs(sum(w) - target)
    binding: list[dict[str, Any]] = []
    for i in range(n):
        max_res = max(max_res, lower[i] - w[i], w[i] - upper[i])
        if upper[i] == lower[i]:
            binding.append({"index":i,"bound":"fixed","value":lower[i]})
        elif w[i] <= lower[i] + 1e-9:
            max_res = max(max_res, nu - grad[i])
            binding.append({"index": i, "bound": "lower", "value": lower[i]})
        elif w[i] >= upper[i] - 1e-9:
            max_res = max(max_res, grad[i] - nu)
            binding.append({"index": i, "bound": "upper", "value": upper[i]})
        else:
            max_res = max(max_res, abs(grad[i] - nu))
    return {"kkt_verified": max_res <= tol, "max_kkt_residual": max_res, "nu": nu, "binding_bounds": binding}


# Settlement cash is fungible only inside a single identified bucket.
_CASH_KEYS = ("account", "venue", "currency", "collateral_pool", "settlement_account")
_MARKETS = {"EQUITIES", "FUTURES", "OPTIONS", "CRYPTO_SPOT", "PERPETUALS", "PREDICTION", "FX"}


def _name(row, key, default=None):
    value = row.get(key, default)
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        raise ContractError("INVALID_SCOPE", f"Provide an unambiguous {key}", next_owner="QD")
    return value


def _scope(row, base):
    return tuple(_name(row, key, base if key == "currency" else "default") for key in _CASH_KEYS)


def _fields(bucket):
    return dict(zip(_CASH_KEYS, bucket))


def _instrument(row):
    market = _name(row, "asset_class", row.get("market", "EQUITIES")).upper()
    if market not in _MARKETS or _name(row, "market", market).upper() != market:
        raise ContractError("INVALID_MARKET", "Specify a consistent tradable market and instrument")
    return market, _name(row, "instrument"), _name(row, "window", "default")


def _nonnegative(row, key, default=_ZERO):
    value = to_decimal(row.get(key, default), key)
    if value < 0:
        raise ContractError("NEGATIVE_TERM", f"{key} cannot be negative")
    return value


def _rows(payload, key):
    rows = payload.get(key, [])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ContractError("INVALID_ROWS", f"{key} must be a list of objects")
    return rows


def _cash_accounts(p, base, decision):
    balances = p.get("cash_balances", {})
    if isinstance(balances, dict):
        rows = []
        for ccy, bal in balances.items():
            if not isinstance(bal, dict) or bal.get("currency", ccy) != ccy:
                raise ContractError("INVALID_BALANCE", "Currency keys must match each balance")
            rows.append(dict(bal, currency=ccy))
    else:
        rows = _rows(p, "cash_balances")
        for row in rows:
            for name in ("account", "venue", "currency"):
                _name(row, name)
    headroom, floors, state = {}, {}, {}
    for row in rows:
        bucket = _scope(row, base)
        if row.get("settlement_state", "settled") != "settled":
            continue
        if "available_at" in row and (decision is None or parse_aware_datetime(row["available_at"]) >= decision):
            continue
        if bucket in headroom:
            raise ContractError("DUPLICATE_CASH", "Provide one settled opening balance per cash bucket")
        components = (to_decimal(row.get("settled_cash"), "settled_cash"), _nonnegative(row, "available_credit"),
                      _nonnegative(row, "unavailable_collateral"), _nonnegative(row, "commitments"), _nonnegative(row, "reserve"))
        state[bucket] = components
        headroom[bucket] = components[0] + components[1] - sum(components[2:])
        floors[bucket] = max(_nonnegative(row, "cash_floor"), _nonnegative(p, "cash_floor"))
    return headroom, floors, state


def _intentions(p, base, nav, decision):
    groups, directions = {}, {}
    for row in _rows(p, "positions"):
        bucket = _scope(row, base)
        market, instrument, window = _instrument(row)
        date = parse_aware_datetime(row["settlement_date"]) if "settlement_date" in row else None
        key = (bucket, market, instrument, window, date)
        lot = to_decimal(row.get("lot_size", 1), "lot_size")
        if row.get("target_qty") is not None:
            target = to_decimal(row["target_qty"], "target_qty")
            if lot <= 0 or target % lot:
                raise ContractError("INVALID_LOT_SIZE", "Target must be a multiple of a positive lot")
        else:
            if market != "EQUITIES":
                raise ContractError("EXPLICIT_QUANTITY", "Use a market-specific target quantity for this instrument")
            if bucket[2] != base:
                fx_time = parse_aware_datetime(row.get("fx_time"), "fx_time")
                age_limit = _nonnegative(row, "max_fx_age_seconds", p.get("max_fx_age_seconds"))
                if not decision or fx_time >= decision or (decision - fx_time).total_seconds() > age_limit:
                    raise ContractError("INVALID_FX_TIME", "FX must be known before sizing and within its age limit")
            fx = to_decimal(row.get("fx", 1 if bucket[2] == base else None), "fx")
            price = to_decimal(row.get("price"), "price")
            multiplier = to_decimal(row.get("multiplier", 1), "multiplier")
            if bucket[2] == base and fx != 1:
                raise ContractError("INVALID_FX", "Use identity FX for the reporting currency")
            if min(price, multiplier, fx) <= 0:
                raise ContractError("INVALID_TERMS", "Price, multiplier and FX must be positive")
            target = _lot_round(to_decimal(row.get("weight")) * nav / (price * multiplier * fx), lot, p.get("lot_rule", "round"))
        held = to_decimal(row.get("filled_qty", 0))
        working = to_decimal(row.get("working_qty", 0)) + to_decimal(row.get("pending_cancel_qty", 0))
        need = target - held - working
        group = groups.setdefault(key, {**_fields(bucket), "asset_class": market, "instrument": instrument,
                                        "window": window, "settlement_date": date, "target_qty": _ZERO,
                                        "filled_qty": _ZERO, "working_qty": _ZERO, "additional_need": _ZERO,
                                        "sleeves": {}, "netting_agreement_id": row.get("netting_agreement_id")})
        if need:
            signs = directions.setdefault(key, set())
            signs.add(need > 0)
            if group["netting_agreement_id"] != row.get("netting_agreement_id"):
                group["netting_agreement_id"] = None
            if len(signs) > 1 and not (date and isinstance(group["netting_agreement_id"], str) and group["netting_agreement_id"].strip()):
                raise ContractError("UNPROVEN_NETTING", "Opposite needs require matching terms and an explicit settlement date")
        group["target_qty"] += target
        group["filled_qty"] += held
        group["working_qty"] += working
        group["additional_need"] += need
        sleeve = _name(row, "sleeve", "main")
        group["sleeves"][sleeve] = group["sleeves"].get(sleeve, _ZERO) + target
    return groups


def _cash_change(row):
    explicit = to_decimal(row["cash_delta"]) if row.get("cash_delta") is not None else None
    market = _name(row, "asset_class", row.get("market", "EQUITIES")).upper()
    if market not in _MARKETS or _name(row, "market", market).upper() != market:
        raise ContractError("INVALID_MARKET", "A benchmark or unrecognised market cannot generate settlement cash")
    if market != "EQUITIES" or row.get("qty") is None or row.get("price") is None:
        if explicit is None:
            raise ContractError("EXPLICIT_CASH", "Post native cash legs or provide equity price and quantity")
        return explicit
    price = to_decimal(row["price"], "price")
    multiplier = to_decimal(row.get("multiplier", 1), "multiplier")
    if min(price, multiplier) <= 0:
        raise ContractError("INVALID_TERMS", "Require positive settlement price and multiplier")
    calculated = -to_decimal(row["qty"], "qty") * price * multiplier
    if explicit is not None and explicit != calculated:
        raise ContractError("CASH_MISMATCH", "Gross settlement amount disagrees with quantity, price and multiplier")
    return calculated


def _held(reason, **details):
    return {"status": "insufficient", "funding_ok": False, "reason": reason, "next_owner": "QD",
            "first_exception": make_exception("FUNDING_UNRESOLVED", reason, **details)}

def pm_funding(payload: dict[str, Any]) -> dict[str, Any]:
    """Check scoped commitments against settled cash, with adverse ordering of tied postings."""
    def _impl(p):
        if p.get("unreconciled") or any(row.get("working_state_uncertain") for row in _rows(p, "positions")):
            return _held("Reconcile holdings and working state before funding")
        nav = to_decimal(p.get("nav"), "nav")
        if nav <= 0:
            raise ContractError("INVALID_NAV", "nav must be positive")
        base = _name(p, "base_currency", "USD")
        decision_raw = p.get("decision_time", p.get("as_of"))
        decision = parse_aware_datetime(decision_raw) if decision_raw is not None else None
        groups = _intentions(p, base, nav, decision)
        headroom, floors, _ = _cash_accounts(p, base, decision)
        if not headroom:
            return _held("Missing settled opening balances")
        for key, group in groups.items():
            if key[0] not in headroom:
                return _held("Missing scoped opening cash", **_fields(key[0]))
        events = _rows(p, "settlement_events")
        matched, postings, ids = {}, [], set()
        for idx, row in enumerate(events):
            bucket = _scope(row, base)
            eid = _name(row, "event_id", f"row-{idx}")
            if (bucket, eid) in ids:
                raise ContractError("DUPLICATE_EVENT", "Duplicate settlement event within a cash bucket")
            ids.add((bucket, eid))
            settle = parse_aware_datetime(row.get("settlement_date"), "settlement_date")
            if decision is not None and settle <= decision:
                raise ContractError("SETTLEMENT_BEFORE_DECISION", "Opening state must include prior and simultaneous settlements")
            delta = _cash_change(row)
            if row.get("qty") is not None and row.get("instrument"):
                qty = to_decimal(row["qty"], "qty")
                market, instrument, window = _instrument(row)
                if market == "EQUITIES" and delta * qty >= 0:
                    raise ContractError("SETTLEMENT_DIRECTION", "Equity quantity and cash must have opposite signs")
                key = (bucket, market, instrument, window, settle)
                fallback = (*key[:-1], None)
                if key in groups and fallback in groups:
                    raise ContractError("AMBIGUOUS_DATE", "Do not mix dated and undated targets for one scope")
                if key not in groups:
                    key = fallback
                if groups and (key not in groups or groups[key]["additional_need"] * qty <= 0):
                    return _held("Settlement does not match the target scope and direction", event_id=eid, **_fields(bucket))
                matched[key] = matched.get(key, _ZERO) + qty
            fee_currency = _name(row, "fee_currency", bucket[2])
            rate = _nonnegative(row, "fee_rate")
            if rate and fee_currency != bucket[2]:
                raise ContractError("NATIVE_FEE_REQUIRED", "Quote the fee in the charged currency")
            fee = _nonnegative(row, "fee") + abs(delta) * rate
            if fee:
                fee_key = _scope(dict(row, currency=fee_currency), base)
                postings.append((settle, fee_key, -fee, eid))
            when = settle
            if delta > 0:
                if row.get("settlement_state", "settled") != "settled":
                    continue
                if "available_at" in row:
                    when = max(when, parse_aware_datetime(row["available_at"]))
            postings.append((when, bucket, delta, eid))
        for key, group in groups.items():
            if group["additional_need"] != matched.get(key, _ZERO):
                return _held("Reconcile signed settlement quantities", instrument=key[2], **_fields(key[0]))

        lows = dict(headroom)
        breaches = []

        def check(bucket, eid):
            value = headroom[bucket]
            lows[bucket] = min(lows[bucket], value)
            if value < floors[bucket]:
                breaches.append({**_fields(bucket), "event_id": eid, "headroom": value,
                                 "shortfall": floors[bucket] - value})

        for bucket in headroom:
            check(bucket, "opening")
        for when, bucket, amount, eid in sorted(postings, key=lambda item: (item[0], item[2] >= 0)):
            if bucket not in headroom:
                return _held("No opening balance for settlement or fee", event_id=eid, **_fields(bucket))
            headroom[bucket] += amount
            check(bucket, eid)

        balances = [{**_fields(k), "headroom": value, "lowest_headroom": lows[k], "cash_floor": floors[k]}
                    for k, value in headroom.items()]
        unambiguous = len({k[2] for k in headroom}) == len(headroom)
        return {
            "status": "ok", "funding_ok": not breaches, "next_owner": "PM" if breaches else "RM",
            "first_exception": make_exception("CASH_FLOOR", "Insufficient settled cash", **breaches[0]) if breaches else None,
            "counts": {"intentions": len(groups), "events": len(events), "breaches": len(breaches)},
            "units": {"base_currency": base, "headroom": "native currency"},
            "aggregated_intentions": list(groups.values()), "cash_scopes": balances,
            "currency_headroom": {k[2]: value for k, value in headroom.items()} if unambiguous else None,
            "lowest_headroom": min(lows.values()) if len(lows) == 1 else None,
            "breaches": breaches,
        }
    return _run_pm("pm_funding", payload, _impl)


def pm_capacity(payload: dict[str, Any]) -> dict[str, Any]:
    """Allocate one frozen liquidity pool per listing and window in supplied priority order."""
    def _impl(p):
        orders = _rows(p, "orders")
        if not orders:
            raise ContractError("MISSING_ORDERS", "orders must be a non-empty list")
        results, pools, costs, seen = [], {}, {}, set()
        base = _name(p, "currency", "USD")
        first_limit = None
        for idx, row in enumerate(orders):
            if row.get("eligible_volume") is None:
                return {"status": "insufficient", "capacity_ok": False, "next_owner": "DE",
                        "first_exception": make_exception("MISSING_VOLUME", f"Order {idx} missing eligible volume")}
            bucket = _scope(row, base)
            market, symbol, window = _instrument(row)
            order_id = row.get("order_id", idx)
            if not isinstance(order_id, (str, int)) or (bucket, order_id) in seen:
                raise ContractError("DUPLICATE_ORDER", "Require a unique order ID per account scope")
            seen.add((bucket, order_id))
            # Separate cash buckets do not create additional executable market depth.
            key = (market, symbol, bucket[1], bucket[2], window)
            req = to_decimal(row.get("request_qty"), "request_qty")
            lot = to_decimal(row.get("lot_size", 1), "lot_size")
            volume = _nonnegative(row, "eligible_volume")
            cap = _nonnegative(row, "participation_cap", None)
            used = _nonnegative(row, "consumed_volume")
            depth = _nonnegative(row, "depth") if row.get("depth") is not None else None
            if cap > 1 or lot <= 0 or used > volume:
                raise ContractError("INVALID_CAPACITY_PARAMS", "Verify lot size, volume, participation and consumption")
            terms = (volume, cap, used, depth, lot)
            initial, prior = pools.get(key, (terms, _ZERO))
            if initial != terms:
                raise ContractError("INCONSISTENT_WINDOW", "Freeze one liquidity snapshot for the listing and window")
            bound = max(_ZERO, cap * volume - used - prior)
            binding = "participation"
            if depth is not None and depth - prior < bound:
                bound, binding = max(_ZERO, depth - prior), "depth"
            fill = _lot_round(min(abs(req), bound), lot, "floor")
            pools[key] = (terms, prior + fill)
            residual = abs(req) - fill
            if not residual:
                binding = "request"
            elif abs(req) <= bound:
                binding = "lot"
            expense = _ZERO
            fee = _nonnegative(row, "fee_rate")
            impact = _nonnegative(row, "impact_coeff")
            sigma = _nonnegative(row, "volatility")
            if fill and (fee or impact):
                if row.get("linear_value") is not None:
                    x = abs(to_decimal(row["linear_value"])) * fill / abs(req)
                else:
                    x = fill * _nonnegative(row, "price", None) * _nonnegative(row, "multiplier", 1)
                if not x:
                    raise ContractError("MISSING_VALUE", "Provide positive notional for the cost estimate")
                expense = fee * x
                if impact:
                    traded = _nonnegative(row, "market_value_traded", None)
                    if not traded or not sigma:
                        raise ContractError("INVALID_IMPACT", "Positive volume value and volatility required")
                    expense += impact * sigma * x * (x / traded).sqrt()
            costs[bucket[2]] = costs.get(bucket[2], _ZERO) + expense
            scope = {**_fields(bucket), "asset_class": market, "instrument": symbol, "window": window,
                     "order_id": order_id}
            if "settlement_date" in row:
                scope["settlement_date"] = parse_aware_datetime(row["settlement_date"])
            results.append({**scope, "permitted_qty": fill if req >= 0 else -fill, "residual_qty": residual,
                            "binding_limit": binding, "cost": expense})
            if residual and first_limit is None:
                first_limit = make_exception("PARTIAL_CAPACITY", "Resize or reprice the residual", **scope,
                                             residual_qty=residual, binding_limit=binding)
        return {"status": "ok", "capacity_ok": first_limit is None, "first_exception": first_limit,
                "next_owner": "PM", "counts": {"orders": len(results)}, "units": {"cost": "native currency"},
                "orders": results, "cost_by_currency": costs,
                "total_cost": next(iter(costs.values())) if len(costs) == 1 else None}
    return _run_pm("pm_capacity", payload, _impl)


def _book_events(rows, base):
    groups = {}
    for row in rows:
        bucket = _scope(row, base)
        market = _name(row, "asset_class", row.get("market", "portfolio")).upper()
        if market != _name(row, "market", market).upper():
            raise ContractError("INVALID_MARKET", "Market and asset class differ")
        key = (bucket, market, _name(row, "instrument", "portfolio"))
        events = groups.setdefault(key, {})
        eid = row.get("event_id")
        if not isinstance(eid, str) or not eid:
            raise ContractError("NULL_EVENT_KEY", "Missing event ID", next_owner="QD")
        if eid in events:
            raise ContractError("DUPLICATE_EVENT_KEY", f"Duplicate event ID {eid}", next_owner="QD")
        ts = parse_aware_datetime(row.get("timestamp"))
        turnover = _nonnegative(row, "turnover")
        cost = to_decimal(row.get("cost", turnover * _nonnegative(row, "fee_rate")), "cost")
        gross = row.get("gross_return", row.get("return"))
        net = to_decimal(row["net_return"]) if "net_return" in row else to_decimal(gross, "return") - cost
        if gross is not None and to_decimal(gross) - cost != net:
            raise ContractError("RETURN_MISMATCH", f"Net and gross returns disagree at {eid}", next_owner="QD")
        if net < -1:
            raise ContractError("RETURN_BELOW_RUIN", "A loss exceeds the assigned capital", next_owner="QD")
        events[eid] = (ts, net, turnover, cost)
    return groups


def _paired_path(a, b):
    if a.keys() != b.keys() or any(a[k][0] != b[k][0] for k in a):
        raise ContractError("UNMATCHED_MARKS", "Align event IDs and valuation timestamps", next_owner="QD")
    if len({v[0] for v in a.values()}) != len(a):
        raise ContractError("AMBIGUOUS_MARK", "Provide one return per valuation interval", next_owner="QD")
    order = sorted(a, key=lambda k: a[k][0])

    def measures(path):
        series = [path[k][1] for k in order]
        if -1 in series[:-1]:
            raise ContractError("RETURN_AFTER_RUIN", "Rebase after exhaustion of capital", next_owner="QD")
        return {"net_return": _compound_returns(series), "cost": sum(path[k][3] for k in order),
                "turnover": sum(path[k][2] for k in order), "max_drawdown": _max_drawdown(series)}

    left, right = measures(a), measures(b)
    return {"book_a": left, "book_b": right,
            "diff_b_minus_a": {k: right[k] - left[k] for k in ("net_return", "cost", "max_drawdown")},
            "turnover_saved_a_minus_b": left["turnover"] - right["turnover"]}


def pm_paired_books(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare matching valuation paths without compounding across independent books."""
    def _impl(p):
        base = _name(p, "base_currency", "USD")
        a, b = (_book_events(_rows(p, key), base) for key in ("book_a", "book_b"))
        if not a or a.keys() != b.keys():
            raise ContractError("UNMATCHED_SCOPE", "Use the same account and instrument scopes", next_owner="QD")
        checked = "funding_a" in p or "funding_b" in p
        if checked:
            opening = None
            for side in ("funding_a", "funding_b"):
                proposal = p.get(side)
                if not isinstance(proposal, dict):
                    return _held("Supply both funding inputs for a funded comparison")
                report = pm_funding(proposal)
                if not report.get("funding_ok"):
                    return {"status": "insufficient", "funding_ok": False, "next_owner": report.get("next_owner"),
                            "reason": f"Unfunded {side}", "first_exception": report.get("first_exception")}
                as_of = parse_aware_datetime(proposal.get("decision_time", proposal.get("as_of")))
                currency = _name(proposal, "base_currency", "USD")
                balances, floors, cash_terms = _cash_accounts(proposal, currency, as_of)
                if {k[0] for k in a} != balances.keys():
                    raise ContractError("UNMATCHED_CASH", "Valuation and funding scopes differ", next_owner="QD")
                inventory = {}
                for row in _rows(proposal, "positions"):
                    key = (_scope(row, currency), *_instrument(row)[:2])
                    values = tuple(to_decimal(row.get(name, 0)) for name in ("filled_qty", "working_qty", "pending_cancel_qty"))
                    if any(values):
                        inventory[key] = tuple(x + y for x, y in zip(inventory.get(key, (0, 0, 0)), values))
                if any(ts < as_of for path in a.values() for ts, *_ in path.values()):
                    raise ContractError("PRE_OPEN_MARK", "Pair only returns after the opening snapshot", next_owner="QD")
                snapshot = (currency, as_of, to_decimal(proposal["nav"]), cash_terms, floors, inventory)
                if opening is not None and snapshot != opening:
                    raise ContractError("UNMATCHED_OPENING", "Reconcile opening NAV, cash terms, inventory and time", next_owner="QD")
                opening = snapshot
        paths = [{**_fields(key[0]), "asset_class": key[1], "instrument": key[2],
                  **_paired_path(a[key], b[key])} for key in a]
        return {"status": "ok", "counts": {"events": len(p["book_a"]), "paths": len(paths)},
                "units": {"return": "fraction", "turnover": "multiple"},
                "comparison_use": "funding_checked" if checked else "measurement_only",
                **(paths[0] if len(paths) == 1 else {"paths": paths})}
    return _run_pm("pm_paired_books", payload, _impl)


def pm_attribution(payload: dict[str, Any]) -> dict[str, Any]:
    """Reconcile benchmark, intended, and paper returns with sequential effect attribution."""
    def _impl(p: dict[str, Any]) -> dict[str, Any]:
        if p.get("unreconciled"):
            return {"status": "insufficient", "next_owner": "QD", "first_exception": make_exception("UNRECONCILED_ATTRIBUTION", "Attribution inputs unreconciled")}
        kinds = ("benchmark", "intended", "paper")
        if any(k + "_returns" in p for k in kinds):
            series = [p.get(k + "_returns") for k in kinds]
            if not all(isinstance(x,list) and x for x in series) or len({len(x) for x in series}) != 1:
                raise ContractError("UNMATCHED_PATHS", "Supply three aligned nonempty return series")
        elif not all(k + "_return" in p for k in kinds):
            raise ContractError("MISSING_RETURNS","Supply benchmark, intended and paper returns")
        rb = _compound_returns([to_decimal(x, "benchmark_returns") for x in p["benchmark_returns"]]) if "benchmark_returns" in p else to_decimal(p["benchmark_return"], "benchmark_return")
        ri = _compound_returns([to_decimal(x, "intended_returns") for x in p["intended_returns"]]) if "intended_returns" in p else to_decimal(p["intended_return"], "intended_return")
        rp = _compound_returns([to_decimal(x, "paper_returns") for x in p["paper_returns"]]) if "paper_returns" in p else to_decimal(p["paper_return"], "paper_return")
        tol = to_decimal(p.get("tolerance", "0.0001"), "tolerance")
        if tol < _ZERO:
            raise ContractError("INVALID_TOLERANCE", "tolerance must be nonnegative")
        intended_active = ri - rb
        shortfall = rp - ri
        total_active = rp - rb
        explained = _ZERO
        breakdown: list[dict[str, Any]] = []
        for eff in p.get("effects", []):
            imp = to_decimal(eff["impact"], "impact")
            explained += imp
            breakdown.append({"name": str(eff["name"]), "impact": imp})
        residual = shortfall - explained
        within_tol = abs(residual) <= tol
        return {
            "status": "ok",
            "counts": {"effects": len(breakdown)},
            "units": {"return": "fraction"},
            "next_owner": None if within_tol else "QD",
            "first_exception": None if within_tol else make_exception("ATTRIBUTION_RESIDUAL_BREACH", f"Residual {residual} exceeds tolerance {tol}"),
            "intended_active_return": intended_active,
            "implementation_shortfall": shortfall,
            "total_active_return": total_active,
            "explained_shortfall": explained,
            "residual": residual,
            "within_tolerance": within_tol,
            "breakdown": breakdown,
        }
    return _run_pm("pm_attribution", payload, _impl)


def pm_optimise(payload: dict[str, Any]) -> dict[str, Any]:
    """Solve constrained minimum-variance allocation with eigenvalue, feasibility, KKT, and cash-floor checks."""
    def _impl(p: dict[str, Any]) -> dict[str, Any]:
        if p.get("unreconciled"):
            return {"status": "insufficient", "next_owner": "QD", "first_exception": make_exception("UNRECONCILED_STATE", "Unreconciled state; pause optimisation")}
        cov_raw = p.get("covariance")
        if not isinstance(cov_raw, list) or not cov_raw:
            raise ContractError("MISSING_COVARIANCE", "covariance must be a non-empty square matrix")
        n = len(cov_raw)
        cov: list[list[float]] = []
        for row in cov_raw:
            if not isinstance(row, list) or len(row) != n:
                raise ContractError("INVALID_COVARIANCE", "covariance must be square")
            cov.append([float(to_decimal(v, "covariance")) for v in row])
        for i in range(n):
            if cov[i][i] < 0.0:
                raise ContractError("NEGATIVE_VARIANCE", f"Negative diagonal variance at index {i}")
        cov, min_eig = checked_covariance(cov)
        cash_floor = float(to_decimal(p.get("cash_floor", _ZERO), "cash_floor"))
        target = float(to_decimal(p.get("invested_weight", Decimal(str(1.0 - cash_floor))), "invested_weight"))
        if target + cash_floor > 1.0 + 1e-9:
            raise ContractError("CASH_FLOOR_CONFLICT", "invested_weight + cash_floor exceeds 1.0")
        lower = [float(to_decimal(v, "lower_bounds")) for v in p.get("lower_bounds", [0.0] * n)]
        upper = [float(to_decimal(v, "upper_bounds",)) for v in p.get("upper_bounds", [1.0] * n)]
        if len(lower) != n or len(upper) != n or any(lower[i] > upper[i] for i in range(n)):
            raise ContractError("INVALID_BOUNDS", "Invalid lower_bounds or upper_bounds")
        if sum(lower) > target + 1e-12 or sum(upper) < target - 1e-12:
            raise ContractError("INFEASIBLE_CONSTRAINTS", f"Bounds [{sum(lower)}, {sum(upper)}] cannot sum to {target}")
        w = _solve_box_eq_qp(cov, lower, upper, target)
        kkt = _verify_kkt(cov, w, lower, upper, target)
        if not kkt["kkt_verified"]:
            raise ContractError("KKT_FAILED", f"KKT residual {kkt['max_kkt_residual']} exceeds tolerance")
        var = sum(w[i] * cov[i][j] * w[j] for i in range(n) for j in range(n))
        nav = float(to_decimal(p.get("nav", _ONE), "nav"))
        fee_rate = float(to_decimal(p.get("fee_rate", _ZERO), "fee_rate"))
        w0 = [float(to_decimal(v, "current_weights")) for v in p.get("current_weights", [0.0] * n)]
        if nav <= 0 or fee_rate < 0 or not 0 <= cash_floor <= 1:
            raise ContractError("INVALID_FUNDING_TERMS", "Require positive NAV, nonnegative fees and a valid cash floor")
        if len(w0) != n:
            raise ContractError("INVALID_CURRENT_WEIGHTS", "current_weights length must match covariance")
        fees = sum(abs(w[i] - w0[i]) for i in range(n)) * nav * fee_rate
        post_fee_cash_frac = (nav * (1.0 - sum(w)) - fees) / nav
        if post_fee_cash_frac < cash_floor - 1e-12:
            raise ContractError("CASH_FLOOR_BREACHED", f"Post-fee cash {post_fee_cash_frac:.6f} below floor {cash_floor:.6f}")
        return {
            "status": "ok",
            "counts": {"assets": n, "binding_bounds": len(kkt["binding_bounds"])},
            "units": {"weights": "fraction", "variance": "squared_return"},
            "weights": w,
            "portfolio_variance": var,
            "portfolio_volatility": math.sqrt(max(0.0, var)),
            "min_eigenvalue": min_eig,
            "post_fee_cash_fraction": post_fee_cash_frac,
            "fees": fees,
            "supported_constraints": ["full_investment", "cash_floor", "lower_bounds", "upper_bounds"],
            **kkt,
        }
    return _run_pm("pm_optimise", payload, _impl)
