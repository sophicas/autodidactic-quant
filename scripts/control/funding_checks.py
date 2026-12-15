"""Bind PM capacity to dated, scoped funding records before the paper decision."""

from collections import defaultdict
from decimal import Decimal, localcontext

from scripts.core.contracts import ContractError, decimal_to_json, to_decimal as number
from scripts.core.scope import identifier
from scripts.execution.reconcile import WALLET
from scripts.markets.terms import MARGIN, SPOT, market_price, parse_terms, quantity, rounded, time


def _require(ok, code):
    if not ok:
        raise ContractError(code, "Reconcile the dated order, charges and settlement legs", next_owner="PM")


def _wallet(row):
    return tuple(identifier(row.get(k), k) for k in WALLET)


def _listing(row):
    market = identifier(row.get("market", row.get("asset_class")), "market").upper()
    _require(market == row.get("asset_class", market).upper(), "AMBIGUOUS_MARKET")
    return _wallet(row), market, identifier(row.get("instrument"), "instrument")


def _scope(row):
    return (
        _listing(row),
        identifier(row.get("window", "default"), "window"),
        time(row.get("settlement_date"), "settlement_date"),
    )


def _unique(rows, field):
    result = {}
    for row in rows:
        key = identifier(row.get(field), field)
        _require(key not in result, "DUPLICATE_FUNDING_ID")
        result[key] = row
    return result


def _amount(row, field):
    value = number(row.get(field, 0), field)
    _require(value >= 0, "NEGATIVE_CHARGE")
    return value


def order_cost(row):
    """Return the explicit cash fee plus the notional charge, in the charged asset."""
    qty = number(
        next((row[k] for k in ("request_qty", "signed_qty", "remaining", "qty") if k in row), None)
    )
    rate = _amount(row, "fee_rate")
    _require(not rate or row.get("fee_currency", row["currency"]) == row["currency"], "FEE_CURRENCY")
    return (
        _amount(row, "fee") + abs(qty * number(row.get("price")) * number(row.get("multiplier", 1))) * rate
    )


def _economics(order, qty, term, as_of):
    _, market, _ = _listing(order)
    _require(
        (term["venue"], term["currency"], term["market"]) == (order["venue"], order["currency"], market),
        "UNKNOWN_LISTING",
    )
    _require(market != "INDICES" and not term.get("inverse"), "UNSUPPORTED_FUNDING")
    _require(
        ("open_at" not in term or term["open_at"] <= as_of)
        and all(as_of < term[k] for k in ("notice_at", "close_at", "expires_at") if k in term),
        "CLOSED_INSTRUMENT",
    )
    price = market_price(term, order.get("price"), grid=True)
    multiplier = number(order.get("multiplier", 1))
    _require(
        multiplier == term.get("multiplier", 1)
        and quantity(term, qty) != 0
        and abs(qty) >= term.get("min_quantity", 0),
        "CONTRACT_MISMATCH",
    )
    _require(not _amount(order, "impact_coeff"), "UNPRICED_IMPACT")
    settlement = _scope(order)[2]
    _require(settlement > as_of, "STALE_SETTLEMENT")
    if market == "FX":
        _require(term["value_dates"].get(order.get("session_id")) == settlement, "FX_VALUE_DATE")
    value = qty * price * multiplier
    _require(abs(number(order.get("linear_value", value))) == abs(value), "NOTIONAL_MISMATCH")
    fee_ccy = order.get("fee_currency", order["currency"])
    _require(fee_ccy == term.get("fee_currency", term["currency"]), "FEE_CURRENCY")
    rate = max(
        term.get("fee_rate", 0), term.get("taker_fee_rate", 0), term.get("maker_fee_rate", 0)
    ) + term.get("tax_rate", 0)
    basis = abs(qty) if fee_ccy == term.get("base_asset") else abs(value)
    _require(
        fee_ccy in (term["currency"], term.get("base_asset"))
        and order_cost(order) >= rounded(basis * rate, term, "fee_decimals"),
        "UNDERFUNDED_FEE",
    )
    # Margin is a reserve, never the contract notional or a speculative variation credit.
    return -abs(qty) * term["initial_margin"] if market in MARGIN else -value


def _split_legs(data, snapshot):
    existing = _unique(snapshot["obligations"], "obligation_id")
    quotes, bases = {}, {}
    for leg in _unique(data["settlement_events"], "event_id").values():
        if "obligation_id" in leg:
            due = existing.pop(identifier(leg["obligation_id"], "obligation_id"), None)
            _require(
                due
                and not ({"order_id", "qty", "leg", "working_order_id"} & leg.keys())
                and _wallet(leg) == _wallet(due)
                and number(leg.get("cash_delta")) == number(due["amount"])
                and time(leg["settlement_date"]) == time(due["due_at"])
                and not (_amount(leg, "fee") or _amount(leg, "fee_rate")),
                "OBLIGATION_REUSE",
            )
            continue
        _require("order_id" in leg and "working_order_id" not in leg, "UNMATCHED_SETTLEMENT")
        oid = identifier(leg.get("order_id"), "order_id")
        side = leg.get("leg", "quote")
        _require(side in ("quote", "base"), "INVALID_SETTLEMENT_LEG")
        dest = bases if side == "base" else quotes
        _require(oid not in dest, "DUPLICATE_SETTLEMENT")
        dest[oid] = leg
    _require(not existing, "MISSING_OBLIGATION")
    return quotes, bases


def _check_trade(order, leg, base_leg, term, as_of, result):
    qty = number(order["request_qty"])
    delta = _economics(order, qty, term, as_of)
    _require(
        _scope(order) == _scope(leg) == _scope(result)
        and number(result["permitted_qty"]) == number(leg.get("qty")) == qty
        and number(result["residual_qty"]) == 0,
        "FUNDED_ORDER_SCOPE",
    )
    _require(
        number(leg.get("price")) == number(order["price"])
        and number(leg.get("multiplier", 1)) == number(order.get("multiplier", 1))
        and number(leg.get("cash_delta", delta if term["market"] == "EQUITIES" else None)) == delta,
        "SETTLEMENT_PRICE",
    )
    actual_fee = _amount(leg, "fee") + abs(delta) * _amount(leg, "fee_rate")
    _require(
        leg.get("fee_currency", leg["currency"]) == order.get("fee_currency", order["currency"])
        and actual_fee == order_cost(order)
        and number(result["cost"]) == number(decimal_to_json(actual_fee - _amount(order, "fee"))),
        "ORDER_CHARGES",
    )
    if term["market"] in SPOT:
        expected = dict(order, currency=term["base_asset"])
        _require(
            base_leg
            and _scope(expected) == _scope(base_leg)
            and "qty" not in base_leg
            and number(base_leg.get("cash_delta")) == qty
            and not (_amount(base_leg, "fee") or _amount(base_leg, "fee_rate")),
            "BASE_LEG",
        )
    else:
        _require(base_leg is None, "EXTRA_BASE_LEG")


def _working(data, snapshot, terms, as_of):
    """Account for every pending order separately, even when their signed sum is zero."""
    working = _unique(snapshot["orders"], "order_id")
    commitments, sales = defaultdict(Decimal), defaultdict(Decimal)
    held = {_listing(row): number(row["quantity"]) for row in snapshot["positions"]}
    allocated = defaultdict(Decimal)
    for pos in data["positions"]:
        key = _listing(pos)
        filled = number(pos.get("filled_qty", 0))
        if filled:
            _require(filled * held.get(key, 0) > 0, "INVENTORY_DIRECTION")
            allocated[key] += filled
        active, cancelling = number(pos.get("working_qty", 0)), number(pos.get("pending_cancel_qty", 0))
        if not (active or cancelling or "working_order_id" in pos):
            continue
        order = working.pop(identifier(pos.get("working_order_id"), "working_order_id"), None)
        _require(
            order
            and _scope(order) == _scope(pos)
            and bool(active) != bool(cancelling)
            and bool(cancelling) == (order.get("status") == "pending_cancel")
            and number(order["remaining"]) == active + cancelling,
            "WORKING_SCOPE",
        )
        qty = active + cancelling
        term = terms[order["instrument"]]
        # Only the unfilled remainder should encumber available cash.
        order = dict(order, request_qty=qty)
        delta = _economics(order, qty, term, as_of)
        commitments[key[0]] += max(0, -delta)
        fee_wallet = _wallet(dict(order, currency=order.get("fee_currency", order["currency"])))
        commitments[fee_wallet] += order_cost(order)
        if term["market"] in SPOT:
            commitments[_wallet(dict(order, currency=term["base_asset"]))] += max(0, -qty)
        elif term["market"] not in MARGIN:
            sales[key] += max(0, -qty)
    _require(not working, "MISSING_WORKING_ORDER")
    _require(dict(allocated) == {k: q for k, q in held.items() if q}, "INVENTORY_MISMATCH")
    available = {_wallet(row): _amount(row, "commitments") for row in snapshot["cash_balances"]}
    _require(all(available.get(key, -1) >= need for key, need in commitments.items()), "WORKING_RESERVE")
    return held, sales


def check_funding(scope, snapshot, instruments, funding, capacity, approved):
    """Require exclusive order/obligation identities and contract-consistent cash before clearance."""
    with localcontext() as ctx:
        ctx.prec = 120
        terms = {row["instrument"]: parse_terms(row) for row in instruments}
        data = funding["payload"]
        as_of = time(scope["as_of"])
        quotes, bases = _split_legs(data, snapshot)
        caps = _unique(capacity["result"]["orders"], "order_id")
        prior_ids = {
            row["order_id"] for name in ("orders", "dispositions", "fills") for row in snapshot[name]
        }
        _require(prior_ids.isdisjoint(approved), "REUSED_ORDER_ID")
        _require(
            quotes.keys() == caps.keys() == approved.keys() and bases.keys() <= quotes.keys(),
            "UNMATCHED_SETTLEMENT",
        )
        held, sales = _working(data, snapshot, terms, as_of)
        for oid, order in approved.items():
            term = terms[order["instrument"]]
            _check_trade(order, quotes[oid], bases.get(oid), term, as_of, caps[oid])
            if term["market"] not in MARGIN | SPOT:
                sales[_listing(order)] += max(0, -number(order["request_qty"]))
        # No inferred borrow, unsecured option writing, or dependence on a future purchase.
        _require(all(sold <= max(0, held.get(key, 0)) for key, sold in sales.items()), "UNBACKED_SALE")
