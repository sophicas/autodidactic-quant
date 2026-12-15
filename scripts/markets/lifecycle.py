"""Explicit contract events and their dated cash-flow consequences."""

from scripts.core.contracts import ContractError
from .execution import cancel_all, fill
from .ledger import exposure, variation
from .terms import (
    ONE,
    ZERO,
    Incomplete,
    fields,
    market_price,
    number,
    quantity,
    rounded,
    text,
    time,
    wallet,
)


def _holdings(book, symbol):
    return [(w, q) for (w, s), q in sorted(book.positions.items()) if s == symbol and q]


def _close(book, symbol):
    cancel_all(book, symbol, "contract_closed")
    book.closed.add(symbol)


def equity(book, event, t):
    symbol = t["instrument"]
    kind = event["kind"]
    if kind == "borrow":
        w = wallet(event, t)
        book.borrow[w, symbol] = number(event["quantity"], "borrow", unsigned=True)
        return
    if kind == "recall":
        w = wallet(event, t)
        deadline = time(event["deadline"], "deadline")
        if deadline < book.now or book.held(w, t) >= 0:
            raise ContractError("BAD_RECALL", "Require a short position and unexpired recall deadline")
        book.recalls[w, symbol] = deadline
        return
    holdings = _holdings(book, symbol)
    if kind == "split":
        ratio = number(event["ratio"], "ratio", positive=True)
        for w, q in holdings:
            book.adjust(w, t, q * (ratio - ONE), "split")
        for key in list(book.borrow):
            if key[1] == symbol:
                book.borrow[key] = quantity(t, book.borrow[key] * ratio)
        for order in book.orders.values():
            if order["instrument"] == symbol:
                order["remaining"] = quantity(t, order["remaining"] * ratio)
                order["queue_ahead"] = quantity(t, order["queue_ahead"] * ratio)
                order["bound"] = market_price(t, order["bound"] / ratio, grid=True)
        if symbol in book.marks:
            mark = book.mark(symbol)
            book.marks[symbol] = mark / ratio, book.now
        book.books.pop(symbol, None)
        return
    distribution = kind == "dividend"
    key = "amount_per_share" if distribution else "cash_per_share"
    price = number(event[key], key, unsigned=True)
    tax = number(event.get("withholding_rate", ZERO), "withholding_rate", rate=True)
    due = time(event["due_at"], "due_at")
    for i, (w, q) in enumerate(holdings):
        amount = q * price * (ONE - tax if q > 0 else ONE)
        if amount:
            book.promise(f"{event['event_id']}:{i}", due, [(w, t["currency"], amount)])
        if not distribution:
            book.adjust(w, t, -q, "delist")
    if not distribution:
        _close(book, symbol)


def future(book, event, t):
    symbol = t["instrument"]
    expiry = event["kind"] == "expiry"
    if expiry and book.now != t["expires_at"]:
        raise ContractError("WRONG_EXPIRY", "Use the actual expiry time")
    settle = market_price(t, event["price"])
    if t.get("settlement_times") and not expiry:
        if book.now not in t["settlement_times"] or (symbol, book.now) in book.funded:
            raise ContractError("BAD_SETTLEMENT_TIME", "Unscheduled or duplicate futures settlement")
        book.funded.add((symbol, book.now))
    for w, q in _holdings(book, symbol):
        if expiry and t["delivery"] == "physical":
            raise Incomplete("DELIVERY_REQUIRED", "Physical futures must exit by notice time")
        pnl = variation(t, q, book.basis[w, symbol], settle)
        book.post(w, t["currency"], rounded(pnl, t, "settlement_decimals"), "variation")
        if expiry:
            del book.basis[w, symbol]
            book.adjust(w, t, -q, "expiry")
        else:
            book.basis[w, symbol] = settle
    book.marks[symbol] = settle, book.now
    if expiry:
        _close(book, symbol)


def option(book, event, t):
    symbol, kind = t["instrument"], event["kind"]
    if kind == "option_adjust":
        if any(o["instrument"] == symbol for o in book.orders.values()):
            raise ContractError("ADJUST_OPEN_ORDERS", "Reconcile option instructions before adjustment")
        t["multiplier"] = number(event["multiplier"], "multiplier", positive=True)
        t["strike"] = number(event["strike"], "strike", positive=True)
        book.set_price(event, "price")
        return
    underlying = book.terms[t["underlying"]]
    spot = number(event["price"], "underlying price", unsigned=True)
    sign = ONE if t["right"] == "call" else -ONE
    intrinsic = max(ZERO, sign * (spot - t["strike"]))
    if kind == "expiry":
        if book.now != t["expires_at"]:
            raise ContractError("WRONG_EXPIRY", "Supply option expiry at contract maturity")
        holdings = _holdings(book, symbol)
        _close(book, symbol)
    else:
        if book.now >= t["expires_at"] or t["style"] != "american" or intrinsic <= 0:
            raise ContractError("EARLY_EXERCISE", "Early exercise requires an in-the-money American option")
        w = wallet(event, t)
        q = quantity(t, event["quantity"])
        if q <= 0:
            raise ContractError("INVALID_EXERCISE", "Exercise quantity must be positive")
        signed = -q if kind == "assignment" else q
        if signed * book.held(w, t) < q * q:
            raise ContractError("UNMATCHED_OPTION", "Option side or quantity does not match holdings")
        holdings = [(w, signed)]
    for w, q in holdings:
        book.adjust(w, t, -q, kind)
        if intrinsic:
            if t["delivery"] == "physical":
                if t["underlying"] in book.closed:
                    raise Incomplete("CLOSED_DELIVERABLE", "Adjusted deliverable terms required")
                book.trade_position(
                    w, underlying, sign * q * t["multiplier"], t["strike"], "option_delivery"
                )
            else:
                book.post(w, t["currency"], q * t["multiplier"] * intrinsic, "option_payout")


def funding(book, event, t):
    symbol = t["instrument"]
    key = symbol, book.now
    if book.now not in t["funding_times"] or key in book.funded:
        raise ContractError("FUNDING_TIME", "Unknown or repeated funding instant")
    rate = number(event["rate"], "rate")
    for w, q in _holdings(book, symbol):
        mark = book.mark(symbol)
        book.post(w, t["currency"], -rate * exposure(t, q, mark), "funding")
    book.funded.add(key)


def liquidate(book, event, t):
    symbol, w = t["instrument"], wallet(event, t)
    if (w, symbol) not in book.margin_calls:
        raise ContractError("NO_MARGIN_CALL", "No verified maintenance breach for this position")
    q = book.held(w, t)
    bid, ask = (market_price(t, event[k], k, grid=True) for k in ("bid", "ask"))
    bs, az = (quantity(t, event[k]) for k in ("bid_size", "ask_size"))
    if bid > ask or bs < 0 or az < 0 or (bs if q > 0 else az) < abs(q):
        raise Incomplete("LIQUIDATION_DEPTH", "Cannot prove a full executable liquidation")
    if symbol in book.halted | book.gaps:
        raise Incomplete("LIQUIDATION_UNAVAILABLE", "No executable path during a halt or feed gap")
    cancel_all(book, symbol, "liquidation", w)
    fill(book, event, t, w, "liquidation", -q, bid if q > 0 else ask, forced=True)


def prediction(book, event, t):
    symbol, family = t["instrument"], t["event_family"]
    if event["rule_version"] != t["rule_version"] or book.now < t["close_at"]:
        raise ContractError("RESOLUTION_TERMS", "Match contract close and resolution version")
    if event["kind"] == "dispute":
        book.disputes.add(family)
        for s, other in book.terms.items():
            if other.get("event_family") == family:
                cancel_all(book, s, "dispute")
        return
    payout = number(event["payout"], "payout", rate=True)
    due = time(event["due_at"], "due_at")
    for i, (w, q) in enumerate(_holdings(book, symbol)):
        book.adjust(w, t, -q, event["kind"])
        if payout:
            claim = f"{event['event_id']}:{i}"
            book.promise(claim, due, [(w, t["currency"], q * payout)])
            book.outcome_obligations[claim] = family
    _close(book, symbol)
    # A shared dispute remains open until every product in that event family is closed.
    if all(s in book.closed for s, other in book.terms.items() if other.get("event_family") == family):
        book.disputes.discard(family)


def publish_index(book, event, t):
    effective = time(event["effective_at"], "effective_at")
    weights = event["weights"]
    if effective > book.now or not isinstance(weights, dict) or not weights:
        raise ContractError("INDEX_MEMBERSHIP", "Require a historically effective constituent map")
    fields(weights)
    weights = {text(k, "constituent"): number(v, "weight", rate=True) for k, v in sorted(weights.items())}
    if sum(weights.values(), ZERO) != ONE:
        raise ContractError("INDEX_WEIGHTS", "Require complete long-only weights summing to one")
    symbol = t["instrument"]
    prior = book.indices.get(symbol)
    if prior and prior["effective_at"] > effective:
        raise ContractError("STALE_INDEX", "Older membership cannot replace current composition")
    convention = text(event["return_convention"], "return_convention")
    if convention not in {"price", "gross_total", "net_total"}:
        raise ContractError("RETURN_CONVENTION", "Specify price, gross_total or net_total")
    book.indices[symbol] = {
        "return_convention": convention,
        "methodology_version": text(event["methodology_version"], "methodology_version"),
        "effective_at": effective,
        "published_at": book.now,
        "weights": weights,
    }
    book.set_price(event, "price")
