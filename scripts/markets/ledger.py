"""Wallet-scoped settlement, valuation and derivative accounting."""

from decimal import Decimal

from scripts.core.contracts import ContractError
from .schema import WALLET
from .terms import (
    MARGIN,
    ONE,
    SPOT,
    ZERO,
    Incomplete,
    fields,
    instrument_table,
    market_price,
    number,
    quantity,
    rounded,
    rows,
    text,
    time,
    wallet,
)


def cash_rows(mapping):
    return [
        dict(w._asdict(), currency=c, amount=value) for (w, c), value in sorted(mapping.items()) if value
    ]


def exposure(t, q, price):
    """Signed notional expressed in contract settlement currency."""
    if t.get("inverse"):
        return q * t["multiplier"] / price
    return q * t.get("multiplier", ONE) * price


def variation(t, q, basis, price):
    if t.get("inverse"):
        return q * t["multiplier"] * (ONE / basis - ONE / price)
    return q * t["multiplier"] * (price - basis)


def increased_basis(t, old, previous, delta, price):
    """Average same-side entries, avoiding separately rounded reciprocals."""
    if t.get("inverse"):
        return (old + delta) * previous * price / (old * price + delta * previous)
    return (old * previous + delta * price) / (old + delta)


def fee_for(book, t, q, price, rate):
    """Proportional execution charge. A base-asset fee uses base quantity."""
    currency = t.get("fee_currency", t["currency"])
    if currency == t.get("base_asset"):
        amount = abs(q) * rate
    else:
        amount = abs(exposure(t, q, price)) * rate
        if currency != t["currency"]:
            amount = amount * book.rate(t["currency"]) / book.rate(currency)
    return currency, rounded(amount, t, "fee_decimals")


class Book:
    def __init__(self, payload):
        self.version = text(payload["version"], "version")
        self.base = text(payload["base_currency"], "base_currency")
        self.terms = instrument_table(payload)
        self.max_age = {
            name: number(payload[f"max_{name}_age_seconds"], "age", unsigned=True)
            for name in ("rate", "mark")
            if f"max_{name}_age_seconds" in payload
        }
        self.cash, self.positions, self.basis, self.fees = {}, {}, {}, {}
        self.marks, self.rates, self.obligations, self.orders = {}, {}, {}, {}
        self.borrow, self.recalls, self.indices, self.books = {}, {}, {}, {}
        self.halted, self.gaps, self.closed, self.disputes = set(), set(), set(), set()
        self.margin_calls, self.funded, self.used_order_ids = set(), set(), set()
        self.paid = set()
        self.awaiting_cancel = set()
        self.outcome_obligations = {}
        self.history, self.last_sequence = {}, None
        self.postings, self.fills, self.actions = [], [], []
        opening = payload["opening"]
        fields(
            opening,
            {"timestamp", "cash"},
            {"timestamp", "cash", "positions", "marks", "rates", "obligations", "orders", "borrows"},
        )
        self.start = self.now = time(opening["timestamp"])
        for row in rows(opening, "cash"):
            fields(row, {"currency", "amount"}, WALLET | {"currency", "amount"})
            key = (wallet(row), text(row["currency"], "currency"))
            if key in self.cash:
                raise ContractError("DUPLICATE_BALANCE", "One balance per wallet and currency")
            self.cash[key] = number(row["amount"], "cash", unsigned=True)
        for row in rows(opening, "positions"):
            fields(row, {"instrument", "quantity"}, WALLET | {"instrument", "quantity", "basis"})
            t = self.instrument(row)
            symbol = t["instrument"]
            if t["market"] in SPOT | {"INDICES"}:
                raise ContractError("POSITION_TYPE", "Use cash rows for spot inventory. No index holdings.")
            key = (wallet(row, t), symbol)
            if key in self.positions:
                raise ContractError("DUPLICATE_POSITION", "Aggregate each wallet and instrument once")
            self.positions[key] = q = quantity(t, row["quantity"])
            if t["market"] in MARGIN and q:
                self.basis[key] = market_price(t, row.get("basis"), "basis")
            elif "basis" in row:
                raise ContractError("UNUSED_BASIS", "Basis is for open futures and perpetuals only")
        for row in rows(opening, "borrows"):
            fields(row, {"instrument", "quantity"}, WALLET | {"instrument", "quantity"})
            t = self.instrument(row)
            key = wallet(row, t), t["instrument"]
            if key in self.borrow or t["market"] != "EQUITIES":
                raise ContractError("BAD_BORROW", "Require one borrow per wallet and equity")
            self.borrow[key] = number(row["quantity"], "borrow", unsigned=True)
        for market, table, key in (("marks", self.marks, "instrument"), ("rates", self.rates, "currency")):
            value = "price" if market == "marks" else "rate"
            for row in rows(opening, market):
                fields(row, {key, value}, {key, value, "as_of"})
                if row[key] in table:
                    raise ContractError("DUPLICATE_MARK", "Supply a single opening valuation per key")
                self.set_price(row, value)
        for row in rows(opening, "obligations"):
            fields(row, {"obligation_id", "due_at", "legs"}, {"obligation_id", "due_at", "legs"})
            legs = []
            for leg in rows(row, "legs"):
                fields(leg, {"currency", "amount"}, WALLET | {"currency", "amount"})
                legs.append(
                    (wallet(leg), text(leg["currency"], "currency"), number(leg["amount"], "amount"))
                )
            self.promise(row["obligation_id"], time(row["due_at"]), legs)
        self.postings.clear()

    def instrument(self, event):
        symbol = text(event.get("instrument"), "instrument")
        if symbol not in self.terms:
            raise ContractError("UNKNOWN_INSTRUMENT", f"Unregistered instrument {symbol}")
        return self.terms[symbol]

    def set_price(self, row, field):
        as_of = time(row["as_of"]) if "as_of" in row else self.now
        if row.get("kind") in {"mark", "rate"} and "source_time" in row:
            observed = time(row["source_time"])
            if "as_of" not in row:
                as_of = observed
            elif as_of > observed:
                raise ContractError("FUTURE_MARK", "Valuation effective after its source observation")
        if as_of > self.now:
            raise ContractError("FUTURE_MARK", "Valuation effective after event")
        if field == "price":
            tab, key = self.marks, self.instrument(row)["instrument"]
            value = market_price(self.terms[key], row[field])
        else:
            tab, key = self.rates, text(row["currency"], "currency")
            value = number(row[field], "rate", positive=True)
            if key == self.base and value != ONE:
                raise ContractError("BASE_RATE", "Base currency must have rate one")
        if key in tab and tab[key][1] > as_of:
            raise ContractError("STALE_UPDATE", f"Valuation moved backwards for {key}")
        tab[key] = value, as_of

    def lookup(self, kind, key):
        tab = self.rates if kind == "rate" else self.marks
        if key not in tab:
            raise Incomplete("MISSING_MARK", f"Missing {kind} for {key}", next_owner="DE")
        value, ts = tab[key]
        age = self.now - ts
        seconds = Decimal(age.days * 86400 + age.seconds) + Decimal(age.microseconds) / 1000000
        if kind in self.max_age and seconds > self.max_age[kind]:
            raise Incomplete("STALE_MARK", f"Stale {kind} for {key}", next_owner="DE")
        return value

    def rate(self, c):
        return ONE if c == self.base else self.lookup("rate", c)

    def mark(self, symbol):
        return self.lookup("mark", symbol)

    def post(self, w, currency, amount, reason):
        key = w, currency
        self.cash[key] = self.cash.get(key, ZERO) + amount
        self.postings.append(
            dict(w._asdict(), kind="cash", currency=currency, amount=amount, reason=reason)
        )

    def charge(self, w, c, fee, reason):
        if fee:
            self.fees[w, c] = self.fees.get((w, c), ZERO) + fee
            self.post(w, c, -fee, reason)

    def promise(self, identifier, due, legs):
        text(identifier, "obligation_id")
        if identifier in self.obligations or identifier in self.paid:
            raise ContractError("DUPLICATE_OBLIGATION", "Obligation ID was already used")
        if not legs or due < self.now:
            raise ContractError("BAD_OBLIGATION", "Require dated legs with a current or future value date")
        entry = {
            "obligation_id": identifier,
            "due_at": due,
            "legs": [dict(w._asdict(), currency=c, amount=a) for w, c, a in legs],
        }
        self.obligations[identifier] = entry
        self.postings.append(dict(entry, kind="obligation"))

    def pay(self, identifier):
        item = self.obligations.get(identifier)
        if not item or item["due_at"] != self.now:
            raise ContractError("INVALID_SETTLEMENT", "Require one open obligation on its value date")
        if self.outcome_obligations.get(identifier) in self.disputes:
            raise Incomplete("PAYOUT_DISPUTED", "An event family under dispute cannot release cash")
        self.outcome_obligations.pop(identifier, None)
        for row in item["legs"]:
            self.post(wallet(row), row["currency"], row["amount"], "settlement")
        self.postings.append(dict(kind="settled", obligation_id=identifier))
        self.paid.add(identifier)
        del self.obligations[identifier]

    def held(self, w, t):
        if t["market"] not in SPOT:
            return self.positions.get((w, t["instrument"]), ZERO)
        # Count both legs now for exposure. Positive receipts cannot fund another order until paid.
        c = t["base_asset"]
        pending = sum(
            (
                leg["amount"]
                for due in self.obligations.values()
                for leg in due["legs"]
                if leg["currency"] == c and wallet(leg) == w
            ),
            ZERO,
        )
        return self.cash.get((w, c), ZERO) + pending

    def adjust(self, w, t, delta, reason):
        symbol = t["instrument"]
        key = w, symbol
        q = self.positions.get(key, ZERO) + delta
        self.positions[key] = quantity(t, q)
        self.postings.append(
            dict(w._asdict(), kind="position", instrument=symbol, quantity=delta, reason=reason)
        )

    def trade_position(self, w, t, delta, price, reason):
        """Post cash principal or realised derivative variation, never both."""
        market, c = t["market"], t["currency"]
        key = w, t["instrument"]
        if market not in MARGIN:
            self.post(w, c, -exposure(t, delta, price), reason)
        else:
            old = self.positions.get(key, ZERO)
            new = old + delta
            if old * delta < 0:
                closed = min(abs(old), abs(delta)).copy_sign(old)
                pnl = variation(t, closed, self.basis[key], price)
                self.post(w, c, rounded(pnl, t, "settlement_decimals"), "realised")
            if not new:
                self.basis.pop(key, None)
            elif old * new <= 0:
                self.basis[key] = price
            elif old * delta > 0:
                self.basis[key] = increased_basis(t, old, self.basis[key], delta, price)
        self.adjust(w, t, delta, reason)
