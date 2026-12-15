"""Verify risk receipts against the funded book and an immutable stress mandate."""

from collections import defaultdict
from decimal import Decimal, localcontext

from scripts.core.contracts import (
    ContractError,
    decimal_to_json,
    parse_aware_datetime as at,
    to_decimal as num,
)
from scripts.core.scope import digest, identifier
from scripts.execution.reconcile import WALLET
from scripts.risk.limits import rm_exit_capacity

from .funding_checks import order_cost


def _require(condition, code):
    if not condition:
        raise ContractError(code, "Risk evidence does not match the funded book and frozen mandate")


def _index(rows, key):
    by_key = {key(row): row for row in rows}
    _require(len(by_key) == len(rows), "DUPLICATE_RISK_KEY")
    return by_key


def _wallet(row):
    return tuple(identifier(row[k], k) for k in WALLET)


def _listing(row):
    asset = row.get("asset_class", row.get("market"))
    _require(asset and asset == row.get("market", asset), "RISK_MARKET")
    return _wallet(row) + (asset, row["instrument"])


def _leg(row):
    return _listing(row) + (row.get("window", "default"), at(row["settlement_date"]))


def _conversion(mandate, path, base, cutoff):
    rates = _index(mandate.get("rates", []), lambda r: r["currency"])
    _require(digest(path.get("rates", [])) == digest(mandate.get("rates", [])), "RISK_FX")
    fx = {base: Decimal(1)}
    for currency, row in rates.items():
        age = (cutoff - at(row["as_of"])).total_seconds()
        rate = num(row["rate"])
        _require(
            currency != base and rate > 0 and 0 < num(age) <= num(mandate["max_rate_age_seconds"]),
            "RISK_FX",
        )
        fx[currency] = rate
    return fx


def _economics(row):
    price, mult = num(row["price"]), num(row.get("multiplier", 1))
    fee, rate = num(row.get("fee", 0)), num(row.get("fee_rate", 0))
    _require(price > 0 and mult > 0 and min(fee, rate) >= 0, "ORDER_COST")
    return price, mult, fee, rate, row.get("fee_currency", row["currency"])


def _opening(snapshot, fund, path):
    """Only native, spendable balances. A receivable cannot pre-fund a debit."""
    snapshot_cash = _index(snapshot["cash_balances"], _wallet)
    available = {}
    for key, row in snapshot_cash.items():
        available[key] = (
            num(row["settled_cash"])
            + num(row.get("available_credit", 0))
            - sum(num(row.get(k, 0)) for k in ("commitments", "unavailable_collateral", "reserve", "fees"))
        )
    for payload in (fund, path):
        rows = _index(payload["cash_balances"], _wallet)
        _require(rows.keys() == snapshot_cash.keys(), "CASH_SCOPE")
        for key, row in rows.items():
            for k in (
                "settled_cash",
                "available_credit",
                "unavailable_collateral",
                "commitments",
                "reserve",
                "fees",
                "cash_floor",
            ):
                _require(num(row.get(k, 0)) == num(snapshot_cash[key].get(k, 0)), "CASH_STATE")

    events = fund["settlement_events"]
    dues = _index(snapshot["obligations"], lambda r: r["obligation_id"])
    actual = _index([r for r in events if r.get("obligation_id")], lambda r: r["obligation_id"])
    _require(dues.keys() == actual.keys(), "OBLIGATION_STATE")
    for oid, due in dues.items():
        row, key, amount = actual[oid], _wallet(due), num(due["amount"])
        _require(
            key == _wallet(row)
            and num(row["cash_delta"]) == amount
            and at(row["settlement_date"]) == at(due["due_at"])
            and not row.get("order_id")
            and not num(row.get("fee", 0))
            and not num(row.get("fee_rate", 0)),
            "OBLIGATION_STATE",
        )
        available[key] += min(amount, 0)
    return available, snapshot_cash


def _orders(snapshot, approved, path, fund, terms, configs, fx, available):
    pending = _index(snapshot["orders"], lambda r: r["order_id"])
    orders = {**pending, **approved}
    fills = _index(path["fills"], lambda r: r["event_id"])
    _require(not pending.keys() & approved.keys() and orders.keys() == fills.keys(), "MISSING_ORDER_PATH")
    legs = _index(
        [r for r in fund["settlement_events"] if not r.get("obligation_id")],
        lambda r: (r["order_id"], r.get("leg", "quote")),
    )
    reserved, path_debits = defaultdict(Decimal), defaultdict(Decimal)
    costs = Decimal(0)
    for oid, order in orders.items():
        row, key, symbol = fills[oid], _wallet(order), order["instrument"]
        term, config = terms[symbol], configs[symbol]
        market = term["market"]
        qty = num(order["request_qty"] if oid in approved else order["remaining"])
        price, mult, _, _, fee_ccy = _economics(order)
        charge = order_cost(dict(order, request_qty=qty))
        _require(
            _leg(order) == _leg(row)
            and _economics(row) == _economics(order)
            and num(row["signed_qty"]) == qty
            and row["status"] in {"working", "pending_cancel"}
            and mult == num(term.get("multiplier", 1)),
            "ORDER_ECONOMICS",
        )
        notional = qty * price * mult
        margin = market in {"FUTURES", "PERPETUALS"}
        spot = market in {"FX", "CRYPTO_SPOT"}
        if margin:
            _require(not term.get("inverse"), "INVERSE_UNSUPPORTED")
            delta = -abs(qty) * num(term["initial_margin"])
        else:
            delta = -notional
        if oid in approved:
            trade = legs.pop((oid, "quote"))
            trade_price, trade_mult, fee, rate, charged = _economics(trade)
            _require(
                _leg(trade) == _leg(order)
                and (trade_price, trade_mult, charged) == (price, mult, fee_ccy)
                and fee + abs(delta) * rate == charge
                and num(trade["qty"]) == qty
                and num(trade.get("cash_delta", delta)) == delta,
                "FUNDED_ECONOMICS",
            )
        debit = max(-delta, 0)
        fee_key = _wallet(dict(order, currency=fee_ccy))
        _require(key in available and (not charge or fee_key in available), "FEE_WALLET")
        if market not in {"EQUITIES", "CRYPTO_SPOT"}:
            _require(num(row["cash_required"]) == debit, "RISK_DEBIT")
        else:
            _require(num(row.get("cash_required", 0)) <= debit, "RISK_DEBIT")
        path_debits[key] += debit
        debits = [(key, debit)]
        if charge:
            path_debits[fee_key] += charge
            debits.append((fee_key, charge))
            costs += charge * fx[fee_ccy]
        if spot:
            base = _wallet(dict(order, currency=term["base_asset"]))
            _require(base in available, "BASE_WALLET")
            if oid in approved:
                leg = legs.pop((oid, "base"))
                _require(
                    _leg(leg) == _leg(dict(order, currency=term["base_asset"]))
                    and num(leg["cash_delta"]) == qty
                    and not num(leg.get("fee", 0))
                    and not num(leg.get("fee_rate", 0)),
                    "BASE_LEG",
                )
            debits.append((base, max(-qty, 0)))
        for wallet, amount in debits:
            if oid in approved:
                available[wallet] -= amount
            else:
                reserved[wallet] += amount
        costs += max(0, qty * mult * (price - num(config["mark"]))) * fx[key[2]]
    _require(not legs, "EXTRA_SETTLEMENT")
    return costs, reserved, path_debits


def _cash_limits(funding, paths, limits, mandate, available, cash, reserved, path_debits):
    projected = _index(paths["result"]["cash_by_scope"], _wallet)
    funded = _index(funding["result"]["cash_scopes"], _wallet)
    _require(available.keys() == projected.keys() == funded.keys(), "CASH_SCOPE")
    for key, amount in available.items():
        _require(reserved[key] <= num(cash[key].get("commitments", 0)), "WORKING_CASH")
        _require(
            num(decimal_to_json(path_debits[key])) == num(projected[key]["gross_debits"]), "RISK_DEBIT"
        )
        floor = max(
            num(cash[key].get("cash_floor", 0)),
            num(funded[key]["cash_floor"]),
            num(projected[key]["cash_floor"]),
        )
        _require(amount >= floor and num(funded[key]["lowest_headroom"]) >= floor, "CASH_FLOOR")

    data = limits["payload"]
    _require(
        digest(data["rules"]) == digest(mandate["rules"]) and limits["result"].get("limits_met") is True,
        "LIMIT_MANDATE",
    )
    rules, observed = (_index(data[k], _wallet) for k in ("rules", "measurements"))
    _require(rules.keys() == observed.keys() == available.keys(), "LIMIT_SCOPE")
    for key, rule in rules.items():
        row = observed[key]
        _require(
            rule["scope"] == "free_cash"
            and rule["unit"] == key[2]
            and rule["operator"] in {">", ">="}
            and rule["requires_denominator"] is False
            and rule["version"]
            and all(row.get(k) == rule[k] for k in ("rule_id", "scope", "unit", "version")),
            "LIMIT_MANDATE",
        )
        value, threshold = num(row["numerator"]), num(rule["threshold"])
        _require(
            value == available[key]
            and threshold >= 0
            and (value > threshold if rule["operator"] == ">" else value >= threshold),
            "LIMIT_MEASUREMENT",
        )


def _exposure(snapshot, path, terms, configs):
    """Aggregate reachable extremes across order windows before applying the listing cap."""
    opening = _index(snapshot["positions"], _listing)
    size, upper, lower = defaultdict(Decimal), defaultdict(Decimal), defaultdict(Decimal)
    opening_seen = set()
    for pos in path["positions"]:
        key, symbol = _listing(pos), pos["instrument"]
        term, config = terms[symbol], configs[symbol]
        _require(
            (key[-2], key[1], key[2]) == (term["market"], term["venue"], term["currency"])
            and not term.get("inverse"),
            "RISK_LISTING",
        )
        _require(
            num(pos["mark"]) == num(config["mark"]) > 0
            and num(pos["cap_qty"]) == num(config["cap_qty"]) > 0
            and num(pos.get("multiplier", 1)) == num(term.get("multiplier", 1))
            and "fx" not in pos,
            "RISK_TERMS",
        )
        qty = num(pos["quantity"])
        if qty:
            _require(key not in opening_seen and num(opening[key]["quantity"]) == qty, "OPENING_QUANTITY")
            opening_seen.add(key)
        size[key] += abs(qty)
        upper[key] += qty
        lower[key] += qty
    _require(opening_seen == {k for k, row in opening.items() if num(row["quantity"])}, "OPENING_QUANTITY")
    for fill in path["fills"]:
        key, qty = _listing(fill), num(fill["signed_qty"])
        _require(key in size, "MISSING_POSITION")
        size[key] += abs(qty)
        upper[key] += max(qty, 0)
        lower[key] += min(qty, 0)
    for key in size:
        # rm_exit_capacity models a sale at a bid. Short covers require separate ask-side evidence.
        _require(lower[key] >= 0, "SHORT_EXIT_UNSUPPORTED")
        _require(upper[key] <= num(configs[key[-1]]["cap_qty"]), "AGGREGATE_CAP")
    return {k: (upper[k], volume) for k, volume in size.items() if volume}


def _stress(shocks, exposure, terms, mandate, fx, nav, costs, limit):
    """Apply the declared instrument repricing to each wallet's adverse long exposure."""
    stress = shocks["payload"]
    _require(0 <= num(limit) <= num(mandate["loss_limit"]), "LOSS_AUTHORITY")
    _require(
        num(stress["starting_equity"]) == num(stress["ending_equity"]) == nav
        and num(stress.get("external_flows", 0)) == 0
        and num(stress.get("costs", 0)) == costs,
        "SCENARIO_CASH",
    )
    rows = _index(stress["positions"], _listing)
    _require(rows.keys() == exposure.keys(), "SCENARIO_SCOPE")
    loss = costs
    for key, row in rows.items():
        config, term = mandate["instruments"][key[-1]], terms[key[-1]]
        qty = exposure[key][0]
        mark = num(config["mark"])
        pct = num(config["shock_pct"])
        mult = num(term.get("multiplier", 1))
        # An option shock describes the instrument's own repriced premium, never a delta proxy.
        if term["market"] == "OPTIONS":
            _require(num(config["repriced_mark"]) == mark * (1 + pct), "OPTION_REPRICE")
        _require(
            row.get("type", "linear") == "linear"
            and num(row["qty"]) == qty
            and num(row["spot"]) == mark * fx[key[2]]
            and num(row.get("multiplier", 1)) == mult
            and num(row["shock_pct"]) == pct
            and -1 <= pct < 0,
            "SCENARIO_TERMS",
        )
        loss -= qty * mark * mult * pct * fx[key[2]]
    _require(
        num(shocks["result"]["total_loss"]) == num(decimal_to_json(loss)) and loss <= num(limit),
        "SCENARIO_LOSS",
    )


def _settled(result, deadline):
    _require(result["status"] == "ok" and num(result["remaining_at_deadline"]) == 0, "EXIT_CAPACITY")
    for leg in result["schedule"]:
        if num(leg["filled_qty"]):
            _require(
                leg["session"] <= leg["settles_at_session"] <= deadline and num(leg["proceeds"]) > 0,
                "EXIT_SETTLEMENT",
            )
    _require(num(result["spendable_cash_by_deadline"]) > 0, "EXIT_CASH")


def _exits(exits, exposure, configs, terms, cutoff):
    bound = _index(exits, lambda j: _listing(j["binding"]))
    _require(bound.keys() == exposure.keys(), "EXIT_SCOPE")
    pools = defaultdict(Decimal)
    for key, item in bound.items():
        symbol = key[-1]
        expected, quantity = configs[symbol]["exit"], exposure[key][1]
        data = item["payload"]
        _require(
            num(data["order_qty"]) == quantity
            and "order_qty" not in expected
            and digest({k: v for k, v in data.items() if k != "order_qty"}) == digest(expected)
            and data["currency"] == key[2]
            and num(data["lot_size"]) == num(terms[symbol].get("lot_size", 1)),
            "EXIT_TERMS",
        )
        term = terms[symbol]
        unit = "shares" if term["market"] == "EQUITIES" else "units"
        _require(data.get("volume_unit", "shares") == unit, "EXIT_UNITS")
        stops = [at(term[k]) for k in ("expires_at", "notice_at", "close_at") if k in term]
        last = cutoff
        deadline = data["deadline_sessions"]
        _require(type(deadline) is int and deadline > 0, "EXIT_DEADLINE")
        for session in data["sessions"]:
            if stops or "timestamp" in session:
                stamp = at(session["timestamp"])
                _require(last < stamp and all(stamp < stop for stop in stops), "EXIT_CALENDAR")
                last = stamp
            _require(
                type(session["settlement_lag"]) is int
                and session["settlement_lag"] >= 0
                and all(num(session.get(k, 0)) >= 0 for k in ("competing_demand", "fee", "impact_cost")),
                "EXIT_COST",
            )
            if not session.get("halted"):
                _require(
                    num(session["volume"]) >= 0
                    and 0 <= num(session["participation_cap"]) <= 1
                    and num(session["executable_bid"]) > 0,
                    "EXIT_LIQUIDITY",
                )
        _settled(item["result"], deadline)
        pools[symbol] += quantity
    # Multiple wallets cannot independently consume one listing's full liquidity.
    # Never credit exit proceeds to the opening funding test.
    for symbol, quantity in pools.items():
        data = configs[symbol]["exit"]
        _settled(rm_exit_capacity(dict(data, order_qty=quantity)), data["deadline_sessions"])


def check_risk(
    scope, snapshot, funding, approved, paths, limits, shocks, exits, loss_limit, instruments, mandate
):
    """Reject stale, unpriced or unmatched evidence before RM clearance is recorded."""
    try:
        with localcontext() as context:
            context.prec = 120
            _require(digest(mandate) == digest(scope["risk"]), "RISK_MANDATE")
            fund, path = funding["payload"], paths["payload"]
            when, base = at(scope["as_of"]), fund.get("base_currency", "USD")
            _require(
                at(path["decision_time"])
                == at(limits["payload"]["decision_time"])
                == at(fund["decision_time"])
                == at(snapshot["as_of"])
                == when,
                "RISK_TIME",
            )
            _require(
                base
                == path.get("base_currency", path.get("currency", "USD"))
                == shocks["payload"].get("currency", "USD")
                == mandate.get("currency", "USD"),
                "RISK_CURRENCY",
            )
            _require(
                paths["result"]["blocked"] is False
                and funding["result"]["funding_ok"] is True
                and num(fund["nav"]) == num(path["capital_basis"]) > 0,
                "RISK_PATH",
            )
            terms = _index(instruments, lambda t: t["instrument"])
            configs = mandate["instruments"]
            fx = _conversion(mandate, path, base, when)
            exposure = _exposure(snapshot, path, terms, configs)
            available, cash = _opening(snapshot, fund, path)
            costs, reserved, debits = _orders(snapshot, approved, path, fund, terms, configs, fx, available)
            _cash_limits(funding, paths, limits, mandate, available, cash, reserved, debits)
            _stress(shocks, exposure, terms, mandate, fx, num(fund["nav"]), costs, loss_limit)
            _exits(exits, exposure, configs, terms, when)
    except ContractError:
        raise
    except (KeyError, TypeError, ValueError, ArithmeticError, IndexError, AttributeError) as exc:
        raise ContractError("INCOMPLETE_RISK", "Missing or invalid economic terms for risk review") from exc
