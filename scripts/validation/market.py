"""Independent, full-history accounting check for historical market_replay results.

No simulation code or candidate state is used to make a reference decision.
The observer rebuilds orders, postings, obligations and valuation from raw rows.
A successful comparison establishes arithmetic agreement only.
"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Context, Decimal, ROUND_HALF_UP, localcontext
from hashlib import sha256
import json
import re

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
    to_decimal,
)

_ZERO = Decimal(0)
_ONE = Decimal(1)
_MARGIN = {"PERPETUALS", "FUTURES"}
_CASH = {"FX", "CRYPTO_SPOT"}
_MARKETS = _MARGIN | _CASH | {"EQUITIES", "OPTIONS", "INDICES", "PREDICTION"}
_WALLET = ("account", "venue", "collateral_pool", "settlement_account")
_CONFIG = {
    "version",
    "base_currency",
    "opening",
    "instruments",
    "max_rate_age_seconds",
    "max_mark_age_seconds",
}


_TERM_KEYS = {
    "EQUITIES": "short_margin",
    "INDICES": "",
    "FUTURES": "delivery expires_at initial_margin maintenance_margin multiplier notice_at "
    "settlement_decimals settlement_times",
    "OPTIONS": "delivery expires_at multiplier right short_margin strike style underlying",
    "CRYPTO_SPOT": "base_asset maker_fee_rate taker_fee_rate",
    "PERPETUALS": "funding_times initial_margin inverse liquidation_fee_rate maintenance_margin multiplier",
    "PREDICTION": "complementary event_family rule_version",
    "FX": "base_asset value_dates",
}

# Fields outside the published wire format are never interpreted as instructions or fills.
_EVENT_KEYS = {
    "target": "account instrument order_id version target_quantity order_type price_bound limit_price "
    "latency_us inputs group_id queue_ahead",
    "quote": "instrument bid ask bid_size ask_size price_source feed_seq book_update session_id side",
    "trade": "instrument price size aggressor session_id",
    "mark": "instrument price as_of",
    "rate": "currency rate as_of",
    "index": "instrument price methodology_version weights effective_at return_convention",
    "split": "instrument ratio",
    "dividend": "instrument amount_per_share due_at withholding_rate",
    "delist": "instrument cash_per_share due_at",
    "borrow": "account instrument quantity",
    "recall": "account instrument deadline",
    "option_adjust": "instrument strike multiplier price",
    "funding": "instrument rate",
    "liquidation": "account instrument bid ask bid_size ask_size",
    "dispute": "instrument rule_version",
    "settle": "obligation_id",
    "cash_flow": "account venue currency amount reason",
    "transfer": "account venue currency amount destination due_at",
    **dict.fromkeys(["halt", "resume", "gap"], "instrument"),
    **dict.fromkeys(["cancel", "cancel_ack", "reject"], "order_id"),
    **dict.fromkeys(["variation", "expiry"], "instrument price"),
    **dict.fromkeys(["exercise", "assignment"], "account instrument quantity price"),
    **dict.fromkeys(["resolve", "void"], "instrument rule_version payout due_at"),
}

_OPEN_KEYS = {
    "cash": "account venue currency amount",
    "positions": "account instrument quantity basis",
    "rates": "currency rate as_of",
    "marks": "instrument price as_of",
    "borrows": "account instrument quantity",
    "obligations": "obligation_id due_at legs",
    "orders": "account timestamp sequence instrument order_id signed_quantity order_type limit_price "
    "pending_cancel queue_ahead latency_us group_id",
}


def _shape(row, allowed):
    fields = set(allowed.split())
    if "account" in fields:
        fields.update(_WALLET)
    _require(isinstance(row, dict) and row.keys() <= fields, "unexpected.field")


def _require(ok, field, code="SOURCE_CONSTRAINT"):
    if not ok:
        raise ContractError(code, f"Check failed at {field}", details={"field": field})


def _instant(value):
    _require(isinstance(value, str) and not re.search(r"[.,]\d{7}", value), "timestamp.precision")
    return parse_aware_datetime(value).astimezone(timezone.utc)


def _number(value):
    n = to_decimal(value)
    _require(abs(n.as_tuple().exponent) <= 10000, "number")
    return n


def _identifier(name):
    _require(isinstance(name, str) and name and name.strip() == name, "identifier")
    return name


def _hash(raw):
    def convert(x):
        if isinstance(x, Decimal):
            return format(x, "f")
        if isinstance(x, datetime):
            return x.isoformat()
        raise TypeError("Invalid source representation")

    encoded = json.dumps(
        raw, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=convert
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _compare(expected, actual, path):
    """Stop at the first differing leaf. Do not include protected row values in diagnostics."""
    if isinstance(expected, dict):
        _require(isinstance(actual, dict), path, "LEDGER_MISMATCH")
        for key, value in expected.items():
            _require(key in actual, f"{path}.{key}", "MISSING_FIELD")
            _compare(value, actual[key], f"{path}.{key}")
        ok = expected.keys() == actual.keys()
    elif isinstance(expected, list):
        _require(isinstance(actual, list) and len(actual) == len(expected), path, "ROW_COUNT")
        for i, value in enumerate(expected):
            _compare(value, actual[i], f"{path}[{i}]")
        return
    elif isinstance(expected, Decimal):
        try:
            ok = isinstance(actual, str) and _number(actual) == expected
        except ContractError:
            ok = False
    elif isinstance(expected, datetime):
        ok = expected.isoformat() == actual
    else:
        ok = type(expected) is type(actual) and expected == actual
    _require(ok, path, "LEDGER_MISMATCH")


def _wallet(row, instrument=None):
    venue = instrument["venue"] if instrument else row["venue"]
    _require(venue == row.get("venue", venue), "wallet.venue")
    return tuple(
        _identifier(k)
        for k in (
            row["account"],
            venue,
            row.get("collateral_pool", "default"),
            row.get("settlement_account", "default"),
        )
    )


def _row(wallet, **fields):
    return dict(zip(_WALLET, wallet), **fields)


def _amounts(values):
    return [_row(w, currency=c, amount=n) for (w, c), n in sorted(values.items()) if n]


def _round(amount, terms, places):
    if places not in terms:
        return amount
    return amount.quantize(_ONE.scaleb(-terms[places]), rounding=ROUND_HALF_UP)


def _notional(terms, quantity, price):
    units = quantity * terms.get("multiplier", _ONE)
    return units / price if terms.get("inverse") else units * price


def _variation(terms, quantity, old, new):
    spread = _ONE / old - _ONE / new if terms.get("inverse") else new - old
    return quantity * terms["multiplier"] * spread


def _price(t, value, executable=False):
    price = _number(value)
    if t["market"] == "PREDICTION":
        _require(0 <= price <= 1, "claim.price")
    elif t["market"] != "FUTURES":
        _require(price > 0 or (price == 0 and t["market"] == "OPTIONS"), "price")
    if executable:
        _require(
            price % t["tick_size"] == 0 and t.get("min_price", price) <= price <= t.get("max_price", price),
            "price.grid",
        )
    return price


def _lots(t, value):
    units = _number(value)
    _require(units % t["lot_size"] == 0, "quantity.grid")
    return units


def _terms(rows):
    """Normalise contract dimensions before deriving values or quantities."""
    instruments = {}
    positive = {
        "multiplier",
        "initial_margin",
        "maintenance_margin",
        "lot_size",
        "tick_size",
        "short_margin",
        "strike",
        "min_quantity",
    }
    for row in rows:
        symbol, market = _identifier(row["instrument"]), _identifier(row["market"]).upper()
        _require(symbol not in instruments and market in _MARKETS, "instruments")
        allowed = "instrument market venue currency open_at close_at "
        if market != "INDICES":
            allowed += (
                "fee_currency fee_decimals fee_rate lot_size max_price min_price "
                "min_quantity tax_rate tick_size "
            )
        _shape(row, allowed + _TERM_KEYS[market])
        t = instruments[symbol] = dict(row, market=market)
        _identifier(t["venue"])
        _identifier(t["currency"])
        if market != "INDICES":
            _require({"lot_size", "tick_size"} <= t.keys(), "instrument.grid")
        for k in positive & t.keys():
            t[k] = _number(t[k])
            _require(t[k] > 0, k)
        for k in {
            "fee_rate",
            "tax_rate",
            "maker_fee_rate",
            "taker_fee_rate",
            "liquidation_fee_rate",
        } & t.keys():
            t[k] = _number(t[k])
            _require(0 <= t[k] <= 1, k)
        for k in {"min_price", "max_price"} & t.keys():
            t[k] = _price(t, t[k])
        for k in {"fee_decimals", "settlement_decimals"} & t.keys():
            _require(type(t[k]) is int and 0 <= t[k] <= 30, k)
        if "max_price" in t and "min_price" in t:
            _require(t["min_price"] <= t["max_price"], "price.band")
        if "fee_currency" in t:
            allowed_fees = {t["currency"]}
            if market == "CRYPTO_SPOT":
                allowed_fees.add(t["base_asset"])
            _require(_identifier(t["fee_currency"]) in allowed_fees or market == "FX", "fee.currency")
        for k in {"open_at", "close_at", "expires_at", "notice_at"} & t.keys():
            t[k] = _instant(t[k])
        for k in {"funding_times", "settlement_times"} & t.keys():
            _require(isinstance(t[k], list), k)
            t[k] = [_instant(x) for x in t[k]]
            _require(t[k] == sorted(set(t[k])), k)
        if market in {"OPTIONS", "FUTURES"}:
            t.setdefault("close_at", t["expires_at"])
            _require(t["delivery"] in ("cash", "physical") and t["close_at"] <= t["expires_at"], "delivery")
        if "open_at" in t and "close_at" in t:
            _require(t["open_at"] < t["close_at"], "trading.window")
        if market in _MARGIN:
            _require(t["initial_margin"] >= t["maintenance_margin"] and "multiplier" in t, "margin")
        if market == "PERPETUALS":
            _require(type(t["inverse"]) is bool and "funding_times" in t, "perpetual")
        if market == "FUTURES":
            _require(all(d < t["expires_at"] for d in t.get("settlement_times", [])), "settlement_times")
            if t["delivery"] == "physical":
                _require(t["notice_at"] <= t["expires_at"], "notice_at")
            else:
                _require("notice_at" not in t, "notice_at")
        if market == "FX":
            t["value_dates"] = {_identifier(k): _instant(v) for k, v in t["value_dates"].items()}
            _require(t["value_dates"], "value_dates")
        if market in _CASH:
            _require(_identifier(t["base_asset"]) != t["currency"], "base_asset")
        if market == "PREDICTION":
            _require(
                _identifier(t["event_family"])
                and _identifier(t["rule_version"])
                and "close_at" in t
                and type(t.get("complementary", False)) is bool,
                "resolution",
            )
    _require(instruments, "instruments")
    for t in instruments.values():
        if t["market"] == "OPTIONS":
            u = instruments[t["underlying"]]
            _require(
                t["right"] in ("call", "put")
                and t["style"] in ("american", "european")
                and {"strike", "multiplier"} <= t.keys()
                and u["currency"] == t["currency"]
                and u["market"] in ("EQUITIES", "INDICES"),
                "option.terms",
            )
            if t["delivery"] == "physical":
                _require(u["venue"] == t["venue"] and u["market"] == "EQUITIES", "deliverable")
    return instruments


class _Audit:
    """A shadow journal. Each side of a posting is derived from the original instruction."""

    def __init__(self):
        self.checked = self.executions = 0
        self.event = None
        self.history, self.depth, self.order, self.calls = {}, {}, {}, set()
        self.suspended, self.closed, self.disputed, self.gaps = set(), set(), set(), set()
        self.ids, self.settled, self.posted = set(), set(), set()
        self.money, self.fees, self.positions = (defaultdict(Decimal) for _ in range(3))
        self.basis, self.rates, self.marks, self.owed = {}, {}, {}, {}
        self.borrow, self.recall, self.indices = {}, {}, {}
        self.claims, self.pending = {}, set()
        self.external = _ZERO
        self.sequence = None
        self._reset()

    def _reset(self):
        self.fills, self.postings, self.actions = [], [], []

    def _open(self, request):
        self.request = request
        self.version = _identifier(request["version"])
        self.base = _identifier(request["base_currency"])
        _require(isinstance(request["instruments"], list), "instruments")
        self.terms = _terms(request["instruments"])
        for k in {"max_mark_age_seconds", "max_rate_age_seconds"} & request.keys():
            _require(_number(request[k]) >= 0, k)
        opening = request["opening"]
        _require(opening.keys() <= _OPEN_KEYS.keys() | {"timestamp"}, "opening")
        for field in opening.keys() & _OPEN_KEYS.keys():
            _require(isinstance(opening[field], list), "opening." + field)
            for item in opening[field]:
                _shape(item, _OPEN_KEYS[field])
                if field == "obligations":
                    for leg in item["legs"]:
                        _shape(leg, _OPEN_KEYS["cash"])
        self.now = self.start = _instant(opening["timestamp"])
        for x in opening["cash"]:
            key = _wallet(x), _identifier(x["currency"])
            _require(key not in self.money and _number(x["amount"]) >= 0, "opening.cash")
            self.money[key] = _number(x["amount"])
        for x in opening.get("positions", []):
            s = x["instrument"]
            t = self.terms[s]
            key = _wallet(x, t), s
            _require(
                key not in self.positions and t["market"] not in _CASH | {"INDICES"}, "opening.positions"
            )
            self.positions[key] = _lots(t, x["quantity"])
            if t["market"] in _MARGIN and self.positions[key]:
                self.basis[key] = _price(t, x["basis"])
            else:
                _require("basis" not in x, "positions.basis")
        for x in opening.get("borrows", []):
            t = self.terms[x["instrument"]]
            key = _wallet(x, t), x["instrument"]
            _require(
                t["market"] == "EQUITIES" and key not in self.borrow and _number(x["quantity"]) >= 0,
                "opening.borrows",
            )
            self.borrow[key] = _number(x["quantity"])
        for what in ("mark", "rate"):
            for x in opening.get(what + "s", []):
                self._observe(what, x, initial=True)
        for x in opening.get("obligations", []):
            legs = [(_wallet(r), r["currency"], _number(r["amount"])) for r in x["legs"]]
            self._promise(x["obligation_id"], _instant(x["due_at"]), legs)
        prior, seq = None, None
        for x in opening.get("orders", []):
            ts = _instant(x["timestamp"])
            _require(
                ts < self.start
                and x["order_type"] == "limit"
                and (
                    prior is None
                    or prior < ts
                    or (
                        prior == ts
                        and type(seq) is int
                        and type(x.get("sequence")) is int
                        and x["sequence"] > seq
                    )
                ),
                "opening.orders",
            )
            self._submit(x, ts, opening=True)
            prior, seq = ts, x.get("sequence")
        self._reset()

    def _observe(self, what, x, initial=False):
        source = self.now
        if x.get("kind") in {"mark", "rate"} and "source_time" in x:
            source = _instant(x["source_time"])
        stamp = _instant(x["as_of"]) if "as_of" in x else source
        if what == "mark":
            data, item = self.marks, x["instrument"]
            val = _price(self.terms[item], x["price"])
        else:
            data, item = self.rates, _identifier(x["currency"])
            val = _number(x["rate"])
            _require(val > 0 and (item != self.base or val == 1), "rate")
        _require(
            stamp <= source and (item not in data or (not initial and data[item][1] <= stamp)),
            f"{what}.as_of",
        )
        data[item] = val, stamp

    def _value(self, item, what="rate"):
        if what == "rate" and item == self.base:
            return _ONE
        val, stamp = (self.rates if what == "rate" else self.marks)[item]
        max_age = self.request.get("max_" + what + "_age_seconds")
        if max_age is not None:
            age = self.now - stamp
            micros = (age.days * 86400 + age.seconds) * 1000000 + age.microseconds
            _require(micros <= _number(max_age) * 1000000, f"{what}.age")
        return val

    def _promise(self, name, when, legs):
        _require(
            _identifier(name) not in self.owed and name not in self.settled and when >= self.now and legs,
            "obligation",
        )
        bundle = dict(
            obligation_id=name, due_at=when, legs=[_row(w, currency=c, amount=n) for w, c, n in legs]
        )
        self.owed[name] = bundle
        self.postings.append(dict(kind="obligation", **bundle))

    def _cash(self, w, c, amount, reason):
        self.money[w, c] += amount
        self.postings.append(_row(w, kind="cash", currency=c, amount=amount, reason=reason))

    def _funds(self, x):
        kind = x["kind"]
        if kind == "settle":
            name = x["obligation_id"]
            _require(self.claims.pop(name, None) not in self.disputed, "disputed.payment")
            item = self.owed.pop(name)
            _require(self.now == item["due_at"], "settlement.date")
            for leg in item["legs"]:
                self._cash(_wallet(leg), leg["currency"], leg["amount"], "settlement")
            self.settled.add(name)
            self.postings.append(dict(kind="settled", obligation_id=name))
            return
        w, c, amount = _wallet(x), _identifier(x["currency"]), _number(x["amount"])
        if kind == "transfer":
            _shape(x["destination"], "account venue")
            dest = _wallet(x["destination"])
            _require(dest != w and amount > 0, "transfer")
            self._cash(w, c, -amount, "transfer")
            self._promise(self.event, _instant(x["due_at"]), [(dest, c, amount)])
        else:
            reason = x["reason"]
            if reason in {"borrow_fee", "tax"}:
                _require(amount < 0, "cash_flow.sign")
                self.fees[w, c] -= amount
            elif reason == "external":
                self.external += amount * self._value(c)
            else:
                _require(reason in {"interest", "financing"}, "cash_flow.reason")
            self._cash(w, c, amount, reason)

    def _fee(self, t, units, price, liquidity):
        c = t["currency"]
        asset = t.get("fee_currency", c)
        # Reservations use the largest applicable charge. Actual charges use the fill side.
        rate = t.get("fee_rate", _ZERO)
        if liquidity == "reserve":
            rate = max(rate, t.get("maker_fee_rate", _ZERO), t.get("taker_fee_rate", _ZERO))
        else:
            rate = t.get(liquidity + "_fee_rate", rate)
            if liquidity == "liquidation":
                rate = t.get("taker_fee_rate", t.get("fee_rate", _ZERO)) + t.get(
                    "liquidation_fee_rate", _ZERO
                )
        rate += t.get("tax_rate", _ZERO)
        if asset == t.get("base_asset"):
            cost = abs(units) * rate
        else:
            cost = abs(_notional(t, units, price)) * rate
            if asset != c:
                cost = cost * self._value(c) / self._value(asset)
        return asset, _round(cost, t, "fee_decimals")

    def _snapshot(self, kind):
        """Revalue separately from cash movements. Debits encumber actual settlement wallets."""
        nav = sum((v * self._value(c) for (_, c), v in sorted(self.money.items()) if v), _ZERO)
        reserved, initial, maintenance, mtm = (defaultdict(Decimal) for _ in range(4))
        for obligation in self.owed.values():
            for leg in obligation["legs"]:
                amount, c = leg["amount"], leg["currency"]
                if amount:
                    nav += amount * self._value(c)
                if amount < 0:
                    reserved[_wallet(leg), c] -= amount
        outstanding = defaultdict(lambda: [_ZERO, _ZERO])
        for o in self.order.values():
            w, s, units = _wallet(o), o["instrument"], o["remaining"]
            t = self.terms[s]
            market, c = t["market"], t["currency"]
            outstanding[w, s][int(units < 0)] += abs(units)
            if market not in _MARGIN:
                if units > 0:
                    reserved[w, c] += _notional(t, units, o["bound"])
                elif market in _CASH:
                    reserved[w, t["base_asset"]] -= units
            asset, cost = self._fee(t, units, o["bound"], "reserve")
            if market in _MARGIN | {"FX"} or ((units > 0) == (asset == c)):
                reserved[w, asset] += cost

        positions = []
        derivative_keys = defaultdict(set)
        for key in sorted(self.positions.keys() | outstanding.keys()):
            w, s = key
            t = self.terms[s]
            market, c = t["market"], t["currency"]
            if market in _CASH:
                continue
            q = self.positions.get(key, _ZERO)
            buys, sells = outstanding[key]
            if q:
                positions.append(_row(w, instrument=s, quantity=q, basis=self.basis.get(key)))
            if market in _MARGIN:
                potential = max(abs(q - sells), abs(q + buys))
                reserved[w, c] += (potential - abs(q)) * t["initial_margin"]
                initial[w, c] += abs(q) * t["initial_margin"]
                maintenance[w, c] += abs(q) * t["maintenance_margin"]
                if q:
                    derivative_keys[w, c].add(key)
                    floating = _variation(t, q, self.basis[key], self._value(s, "mark"))
                    mtm[w, c] += floating
                    nav += floating * self._value(c)
            else:
                if q:
                    nav += _notional(t, q, self._value(s, "mark")) * self._value(c)
                if sells > q:
                    short = sells - q
                    if market == "EQUITIES":
                        _require(
                            short <= self.borrow.get(key, _ZERO) and (key not in self.recall or sells == 0),
                            "borrow",
                        )
                    _require(market in {"EQUITIES", "OPTIONS"}, "uncovered.position")
                    reserved[w, c] += short * t["short_margin"]

        self.calls.clear()
        for key in self.money.keys() | reserved.keys() | initial.keys():
            free = self.money.get(key, _ZERO) - reserved[key]
            _require(free >= 0, "cash.available")
            if initial[key]:
                collateral = free + min(_ZERO, mtm[key])
                if kind in {"opening", "target", "transfer"}:
                    _require(collateral >= initial[key], "initial_margin")
                if collateral < maintenance[key]:
                    self.calls.update(derivative_keys[key])
                reserved[key] += initial[key]
        return {
            "cash": _amounts(self.money),
            "fees": _amounts(self.fees),
            "positions": positions,
            "locked": _amounts(reserved),
            "obligations": [self.owed[k] for k in sorted(self.owed)],
            "marks": [dict(instrument=s, price=p, as_of=d) for s, (p, d) in sorted(self.marks.items())],
            "rates": [dict(currency=c, rate=r, as_of=d) for c, (r, d) in sorted(self.rates.items())],
            "equity": nav,
            "orders": list(self.order.values()),
            "margin_calls": [_row(w, instrument=s) for w, s in sorted(self.calls)],
            "recalls": [_row(w, instrument=s, deadline=d) for (w, s), d in sorted(self.recall.items())],
            "indices": self.indices,
            "disputed_families": sorted(self.disputed),
            "halted": sorted(self.suspended),
            "gaps": sorted(self.gaps),
            "closed": sorted(self.closed),
        }

    def _move(self, w, s, units, reason):
        self.positions[w, s] = _lots(self.terms[s], self.positions[w, s] + units)
        self.postings.append(_row(w, kind="position", instrument=s, quantity=units, reason=reason))

    def _deal(self, w, s, q, price, reason):
        t = self.terms[s]
        if t["market"] in _MARGIN:
            key = w, s
            before = self.positions[key]
            after = before + q
            if before * q < 0:
                covered = min(abs(q), abs(before)).copy_sign(before)
                pnl = _variation(t, covered, self.basis[key], price)
                self._cash(w, t["currency"], _round(pnl, t, "settlement_decimals"), "realised")
            if not after:
                del self.basis[key]
            elif before * after <= 0:
                self.basis[key] = price
            elif q * before > 0:
                basis = self.basis[key]
                if t.get("inverse"):
                    denominator = before * price + q * basis
                    self.basis[key] = after * basis * price / denominator
                else:
                    self.basis[key] = (before * basis + q * price) / after
        else:
            self._cash(w, t["currency"], -_notional(t, q, price), reason)
        self._move(w, s, q, reason)

    def _execute(self, x, w, oid, units, price, liquidity):
        s = x["instrument"]
        t = self.terms[s]
        execution_id = f"{self.event}:{len(self.fills)}"
        asset, fee = self._fee(t, units, price, liquidity)
        c = t["currency"]
        if t["market"] == "FX":
            self._promise(
                execution_id,
                t["value_dates"][x["session_id"]],
                [(w, t["base_asset"], units), (w, c, -units * price)],
            )
        elif t["market"] == "CRYPTO_SPOT":
            self._cash(w, t["base_asset"], units, "crypto_base")
            self._cash(w, c, -units * price, "crypto_quote")
        else:
            self._deal(w, s, units, price, "liquidation" if liquidity == "liquidation" else "fill")
        if fee:
            self.fees[w, asset] += fee
            self._cash(w, asset, -fee, "execution_charge")
        self.fills.append(
            _row(
                w,
                execution_id=execution_id,
                order_id=oid,
                instrument=s,
                price=price,
                signed_quantity=units,
                fee_currency=asset,
                fee=fee,
                liquidity="maker" if liquidity == "maker" else "taker",
            )
        )

    def _submit(self, x, ts, opening=False):
        oid, s = _identifier(x["order_id"]), x["instrument"]
        t = self.terms[s]
        w = _wallet(x, t)
        _require(oid not in self.ids and t["market"] != "INDICES", "order_id")
        self.ids.add(oid)
        if opening:
            units = _lots(t, x["signed_quantity"])
            _require(units, "opening.quantity")
        else:
            _require(x["version"] == self.version and s not in self.gaps, "target.version_or_gap")
            sources = x.get("inputs", [])
            _require(isinstance(sources, list) and all(k in self.history for k in sources), "target.inputs")
            if t["market"] in _CASH:
                asset = t["base_asset"]
                held = self.money.get((w, asset), _ZERO) + sum(
                    leg["amount"]
                    for debt in self.owed.values()
                    for leg in debt["legs"]
                    if _wallet(leg) == w and leg["currency"] == asset
                )
            else:
                held = self.positions.get((w, s), _ZERO)
            working = sum(
                o["remaining"] for o in self.order.values() if o["instrument"] == s and _wallet(o) == w
            )
            units = _lots(t, _lots(t, x["target_quantity"]) - held - working)
        typ = x["order_type"]
        _require(typ in {"market", "limit"}, "order_type")
        _require(("price_bound" not in x if typ == "limit" else "limit_price" not in x), "order.bound")
        if "group_id" in x:
            _identifier(x["group_id"])
        _require(type(x.get("pending_cancel", False)) is bool, "pending_cancel")
        key = "limit_price" if typ == "limit" else "price_bound"
        bound = _price(t, x[key], True)
        ahead = _lots(t, x.get("queue_ahead", 0))
        _require(ahead >= 0 and (not ahead or typ == "limit"), "queue_ahead")
        if units == 0:
            self.actions.append(dict(order_id=oid, action="already_targeted"))
            return
        lag = x.get("latency_us", 0)
        _require(
            type(lag) is int and lag >= 0 and abs(units) >= t.get("min_quantity", t["lot_size"]),
            "order.minimum_or_delay",
        )
        self.order[oid] = _row(
            w,
            order_id=oid,
            instrument=s,
            order_type=typ,
            remaining=units,
            bound=bound,
            eligible_at=ts + timedelta(microseconds=lag),
            submitted=ts,
            queue_ahead=ahead,
            pending_cancel=x.get("pending_cancel", False),
            group_id=x.get("group_id"),
        )
        if self.order[oid]["pending_cancel"]:
            self.pending.add(oid)
        self.actions.append(dict(order_id=oid, action="accepted", signed_quantity=units))

    def _cancel(self, x):
        key, action = x["order_id"], x["kind"]
        if key not in self.order:
            _require(key in self.pending and action == "cancel_ack", "cancel.order_id")
            self.pending.remove(key)
            action = "late_ack"
        elif action == "cancel":
            _require(not self.order[key]["pending_cancel"], "cancel.pending")
            self.order[key]["pending_cancel"] = True
            self.pending.add(key)
        else:
            order = self.order.pop(key)
            self.pending.discard(key)
            _require(action == "reject" or order["pending_cancel"], "cancel.acknowledgement")
        self.actions.append(dict(order_id=key, action=action))

    def _withdraw(self, s, action="contract_closed", w=None):
        for oid, order in list(self.order.items()):
            if order["instrument"] == s and (w is None or w == _wallet(order)):
                del self.order[oid]
                self.actions.append(dict(order_id=oid, action=action))
        if action == "contract_closed":
            self.closed.add(s)

    def _liquidity(self, x, t):
        s = t["instrument"]
        bid, ask = [_price(t, x[k], True) for k in ("bid", "ask")]
        b, a = [_lots(t, x[k]) for k in ("bid_size", "ask_size")]
        if "side" in x:
            _require(
                x["side"] == "NO" and t["market"] == "PREDICTION" and t.get("complementary") is True,
                "quote.side",
            )
            bid, ask, b, a = 1 - ask, 1 - bid, a, b
        _require(bid <= ask and x.get("price_source", "book") in {"auction", "book"}, "quote")
        update = x.get("book_update", "snapshot")
        prev = self.depth.get(s)
        _require(
            update == "snapshot" or (update in {"incremental", "absolute"} and prev and s not in self.gaps),
            "quote.snapshot",
        )
        seq = x.get("feed_seq")
        if (
            t["market"] == "CRYPTO_SPOT"
            or seq is not None
            or update != "snapshot"
            or (prev and prev["feed_seq"] is not None)
        ):
            _require(type(seq) is int and seq >= 0, "quote.sequence")
            if prev:
                prior = prev["feed_seq"]
                if s in self.gaps:
                    _require(prior is None or seq > prior, "quote.recovery")
                else:
                    _require(prior is not None and seq == prior + 1, "quote.sequence")
        if update == "incremental":
            _require(prev["bid"] == bid and prev["ask"] == ask, "quote.level")
            a += prev["ask_size"]
            b += prev["bid_size"]
        _require(min(a, b) >= 0, "quote.quantity")
        self.gaps.discard(s)
        self.depth[s] = dict(ask=ask, ask_size=a, bid=bid, bid_size=b, feed_seq=seq)
        return self.depth[s]

    def _match(self, x, t):
        s = x["instrument"]
        if t["market"] == "FX":
            _require(t["value_dates"][x["session_id"]] >= self.now, "value_date")
        else:
            _require("session_id" not in x, "session_id")
        passive = x["kind"] == "trade"
        if passive:
            price = _price(t, x["price"], True)
            size = _lots(t, x["size"])
            _require(
                s in self.depth and s not in self.gaps and x["aggressor"] in {"buy", "sell"} and size > 0,
                "trade",
            )
            pool = dict(ask=price, bid=price, ask_size=0, bid_size=0)
            pool["ask_size" if x["aggressor"] == "sell" else "bid_size"] = size
        else:
            pool = self._liquidity(x, t)
        # One liquidity budget per side of this event, shared by all eligible accounts.
        observed = _instant(x["source_time"]) if "source_time" in x else self.now
        for oid, o in list(self.order.items()):
            if o["instrument"] != s or observed < o["eligible_at"]:
                continue
            units = o["remaining"]
            side = "ask" if units > 0 else "bid"
            px, budget = pool[side], side + "_size"
            if passive and (o["order_type"] != "limit" or px != o["bound"]):
                continue
            if (o["bound"] - px) * units >= 0 and pool[budget] > 0:
                if passive:
                    ahead = min(pool[budget], o["queue_ahead"])
                    pool[budget] -= ahead
                    o["queue_ahead"] -= ahead
                amount = min(pool[budget], abs(units))
                if amount:
                    delta = amount.copy_sign(units)
                    self._execute(x, _wallet(o), oid, delta, px, "maker" if passive else "taker")
                    o["remaining"] -= delta
                    pool[budget] -= amount
            if not o["remaining"] or o["order_type"] == "market":
                del self.order[oid]
                if o["remaining"]:
                    self.actions.append(dict(order_id=oid, action="cancel_ioc", unfilled=o["remaining"]))

    def _held(self, s):
        return [(w, q) for (w, symbol), q in sorted(self.positions.items()) if s == symbol and q]

    def _equity(self, x, t):
        s, kind = x["instrument"], x["kind"]
        if kind == "borrow":
            qty = _number(x["quantity"])
            _require(qty >= 0, "borrow.quantity")
            self.borrow[_wallet(x, t), s] = qty
        elif kind == "recall":
            key = _wallet(x, t), s
            deadline = _instant(x["deadline"])
            _require(self.positions[key] < 0 and deadline >= self.now, "recall")
            self.recall[key] = deadline
        elif kind == "split":
            ratio = _number(x["ratio"])
            _require(ratio > 0, "split.ratio")
            for w, q in self._held(s):
                self._move(w, s, q * (ratio - 1), kind)
            for key in self.borrow:
                if key[1] == s:
                    self.borrow[key] = _lots(t, self.borrow[key] * ratio)
            for order in self.order.values():
                if order["instrument"] == s:
                    for k in ("remaining", "queue_ahead"):
                        order[k] = _lots(t, order[k] * ratio)
                    order["bound"] = _price(t, order["bound"] / ratio, True)
            if s in self.marks:
                self.marks[s] = self._value(s, "mark") / ratio, self.now
            self.depth.pop(s, None)
        else:
            rate = _number(x.get("withholding_rate", 0))
            price = _number(x["cash_per_share" if kind == "delist" else "amount_per_share"])
            _require(0 <= rate <= 1 and price >= 0, "distribution")
            for i, (w, q) in enumerate(self._held(s)):
                net = q * price * (1 - rate if q > 0 else 1)
                if net:
                    self._promise(f"{self.event}:{i}", _instant(x["due_at"]), [(w, t["currency"], net)])
                if kind == "delist":
                    self._move(w, s, -q, kind)
            if kind == "delist":
                self._withdraw(s)

    def _derivative(self, x, t):
        kind, s, c = x["kind"], x["instrument"], t["currency"]
        if kind == "liquidation":
            w = _wallet(x, t)
            bid, ask = [_price(t, x[k], True) for k in ("bid", "ask")]
            b, a = [_lots(t, x[k]) for k in ("bid_size", "ask_size")]
            qty = self.positions[w, s]
            _require(
                (w, s) in self.calls
                and s not in self.gaps | self.suspended
                and bid <= ask
                and min(b, a) >= 0
                and (b if qty > 0 else a) >= abs(qty),
                "liquidation",
            )
            self._withdraw(s, "liquidation", w)
            self._execute(x, w, "liquidation", -qty, bid if qty > 0 else ask, "liquidation")
            return
        if kind == "funding" or (kind == "variation" and t.get("settlement_times")):
            due = t["funding_times" if kind == "funding" else "settlement_times"]
            _require(self.now in due and (s, self.now) not in self.posted, "settlement.schedule")
            self.posted.add((s, self.now))
        if kind == "funding":
            rate = _number(x["rate"])
            for w, q in self._held(s):
                self._cash(w, c, -rate * _notional(t, q, self._value(s, "mark")), "funding")
            return
        px = _price(t, x["price"])
        for w, q in self._held(s):
            pnl = _variation(t, q, self.basis[w, s], px)
            self._cash(w, c, _round(pnl, t, "settlement_decimals"), "variation")
            if kind == "expiry":
                _require(t["delivery"] == "cash", "futures.delivery")
                self._move(w, s, -q, kind)
                del self.basis[w, s]
            else:
                self.basis[w, s] = px
        self.marks[s] = px, self.now
        if kind == "expiry":
            self._withdraw(s)

    def _option(self, x, t):
        s, kind = x["instrument"], x["kind"]
        if kind == "option_adjust":
            _require(all(o["instrument"] != s for o in self.order.values()), "option.working")
            for key in ("strike", "multiplier"):
                t[key] = _number(x[key])
                _require(t[key] > 0, f"option.{key}")
            self._observe("mark", x)
            return
        price = _number(x["price"])
        _require(price >= 0, "underlying.price")
        sign = 1 if t["right"] == "call" else -1
        value = max(_ZERO, sign * (price - t["strike"]))
        if kind == "expiry":
            positions = self._held(s)
            self._withdraw(s)
        else:
            w, units = _wallet(x, t), _lots(t, x["quantity"])
            signed = units if kind == "exercise" else -units
            _require(
                self.now < t["expires_at"]
                and t["style"] == "american"
                and value > 0
                and units > 0
                and signed * self.positions[w, s] >= units**2,
                "option.exercise",
            )
            positions = [(w, signed)]
        for w, q in positions:
            self._move(w, s, -q, kind)
            if value:
                deliverable = q * t["multiplier"]
                if t["delivery"] == "physical":
                    _require(t["underlying"] not in self.closed, "option.underlying")
                    self._deal(w, t["underlying"], sign * deliverable, t["strike"], "option_delivery")
                else:
                    self._cash(w, t["currency"], deliverable * value, "option_payout")

    def _prediction(self, x, t):
        s, family, kind = x["instrument"], t["event_family"], x["kind"]
        _require(x["rule_version"] == t["rule_version"] and self.now >= t["close_at"], "claim.resolution")
        group = [k for k, v in self.terms.items() if v.get("event_family") == family]
        if kind == "dispute":
            self.disputed.add(family)
            for symbol in group:
                self._withdraw(symbol, "dispute")
            return
        payout = _number(x["payout"])
        _require(0 <= payout <= 1, "claim.payout")
        for i, (w, q) in enumerate(self._held(s)):
            self._move(w, s, -q, kind)
            if payout:
                self._promise(f"{self.event}:{i}", _instant(x["due_at"]), [(w, t["currency"], q * payout)])
                self.claims[f"{self.event}:{i}"] = family
        self._withdraw(s)
        if set(group) <= self.closed:
            self.disputed.discard(family)

    def _index(self, x):
        s, effective = x["instrument"], _instant(x["effective_at"])
        weights = {_identifier(k): _number(v) for k, v in x["weights"].items()}
        _require(
            sum(weights.values()) == 1
            and min(weights.values()) >= 0
            and effective <= self.now
            and (s not in self.indices or self.indices[s]["effective_at"] <= effective)
            and x["return_convention"] in {"price", "gross_total", "net_total"},
            "index.membership",
        )
        self.indices[s] = dict(
            effective_at=effective,
            published_at=self.now,
            weights=weights,
            methodology_version=_identifier(x["methodology_version"]),
            return_convention=x["return_convention"],
        )
        self._observe("mark", x)

    def _deadlines(self, final=False):
        def due(stamp):
            return stamp <= self.now if final else stamp < self.now

        _require(all(not due(item["due_at"]) for item in self.owed.values()), "overdue.payment")
        _require(all(not due(d) for d in self.recall.values()), "overdue.recall")
        working = {o["instrument"] for o in self.order.values()}
        open_symbols = working | {s for (_, s), q in self.positions.items() if q}
        for s in open_symbols:
            terms = self.terms[s]
            if "notice_at" in terms:
                _require(self.now < terms["notice_at"], "delivery.notice")
            if "expires_at" in terms:
                _require(not due(terms["expires_at"]), "overdue.expiry")
            if s in working and "close_at" in terms:
                _require(not due(terms["close_at"]), "overdue.order")
        if final:
            _require(not self.calls and not self.gaps, "terminal.margin_or_gap")
            for s, t in self.terms.items():
                for date in t.get("funding_times", []) + t.get("settlement_times", []):
                    _require(
                        date < self.start or date > self.now or (s, date) in self.posted,
                        "missing.scheduled_posting",
                    )

    def _step(self, x):
        kind = x["kind"]
        _shape(x, "kind timestamp event_id sequence source_time received_at ready_at " + _EVENT_KEYS[kind])
        ts, seq = _instant(x["timestamp"]), x.get("sequence")
        _require("sequence" not in x or (type(seq) is int and seq >= 0), "sequence")
        _require(
            ts >= self.now
            and (
                ts != self.now
                or not self.history
                or (seq is not None and self.sequence is not None and seq > self.sequence)
            ),
            "event.order",
        )
        dates = [_instant(x[k]) for k in ("source_time", "received_at", "ready_at", "timestamp") if k in x]
        _require(dates == sorted(dates), "event.availability")
        _require(not self.calls or (ts == self.now and kind == "liquidation"), "margin.call")
        if self.now.date() < ts.date():
            for (_, s), q in self.positions.items():
                if q and self.terms[s]["market"] == "FUTURES":
                    _require("settlement_times" in self.terms[s], "futures.calendar")
        self.now, self.sequence = ts, seq
        self._deadlines()
        self._reset()
        if kind in {"cash_flow", "transfer", "settle"}:
            self._funds(x)
        elif kind == "rate":
            self._observe(kind, x)
        elif kind in {"cancel", "reject", "cancel_ack"}:
            self._cancel(x)
        else:
            self._instrument_event(x)
        for key in list(self.recall):
            if self.positions[key] >= 0:
                del self.recall[key]
                self.borrow.pop(key, None)

    def _instrument_event(self, x):
        kind, s = x["kind"], x["instrument"]
        t = self.terms[s]
        market = t["market"]
        _require(s not in self.closed and self.now <= t.get("expires_at", self.now), "contract.closed")
        if kind == "expiry":
            _require(self.now == t["expires_at"], "contract.expiry")
        if market == "INDICES":
            _require(kind == "index", "index.reference_only")
            self._index(x)
        elif kind in {"target", "trade", "quote"}:
            _require(
                s not in self.suspended
                and t.get("event_family") not in self.disputed
                and self.now >= t.get("open_at", self.now)
                and ("close_at" not in t or self.now < t["close_at"]),
                "trading.window",
            )
            if kind == "target":
                _require("notice_at" not in t or self.now < t["notice_at"], "future.notice")
                self._submit(x, self.now)
            else:
                self._match(x, t)
        elif kind == "mark":
            self._observe(kind, x)
        elif kind == "halt":
            _require(s not in self.suspended, "halt.duplicate")
            self.suspended.add(s)
        elif kind in {"gap", "resume"}:
            if kind == "resume":
                self.suspended.remove(s)
            else:
                _require(s not in self.gaps, "gap.duplicate")
            self.gaps.add(s)
        elif market == "EQUITIES" and kind in {"split", "borrow", "recall", "dividend", "delist"}:
            self._equity(x, t)
        elif market == "OPTIONS" and kind in {"exercise", "assignment", "option_adjust", "expiry"}:
            self._option(x, t)
        elif market == "PREDICTION" and kind in {"dispute", "resolve", "void"}:
            self._prediction(x, t)
        elif (
            (market in _MARGIN and kind == "liquidation")
            or (market == "FUTURES" and kind in {"variation", "expiry"})
            or (market == "PERPETUALS" and kind == "funding")
        ):
            self._derivative(x, t)
        else:
            raise ContractError("UNSUPPORTED_EVENT", "Unsupported event for the instrument")

    def _checkpoint(self, candidate, digest):
        saved = candidate["checkpoint"]
        _compare(_hash(saved), candidate["checkpoint_digest"], "checkpoint_digest")
        _compare("market-replay-1", saved["format"], "checkpoint.format")
        _compare(digest, saved["config_digest"], "checkpoint.config_digest")
        orders = {
            oid: dict(wallet=_wallet(o), **{k: v for k, v in o.items() if k not in _WALLET})
            for oid, o in self.order.items()
        }
        max_age = {
            k: _number(self.request[f"max_{k}_age_seconds"])
            for k in ("mark", "rate")
            if f"max_{k}_age_seconds" in self.request
        }
        fields = dict(
            start=self.start,
            now=self.now,
            version=self.version,
            base=self.base,
            terms=self.terms,
            max_age=max_age,
            cash=self.money,
            positions=self.positions,
            basis=self.basis,
            fees=self.fees,
            marks=self.marks,
            rates=self.rates,
            obligations=self.owed,
            orders=orders,
            borrow=self.borrow,
            recalls=self.recall,
            indices=self.indices,
            books=self.depth,
            halted=self.suspended,
            closed=self.closed,
            gaps=self.gaps,
            disputes=self.disputed,
            margin_calls=self.calls,
            funded=self.posted,
            used_order_ids=self.ids,
            paid=self.settled,
            history=self.history,
            last_sequence=self.sequence,
            outcome_obligations=self.claims,
            awaiting_cancel=self.pending,
        )
        state = saved["state"]
        _require(state.keys() == fields.keys(), "checkpoint.state", "CHECKPOINT_FIELDS")
        for key, value in fields.items():
            # A newly computed digest alone cannot establish that a checkpoint belongs to this run.
            decoded = _decode(state[key])
            _require(_exact(value, decoded), f"checkpoint.state.{key}", "CHECKPOINT_STATE")
            if key in {"history", "terms", "orders", "obligations"}:
                _require(list(decoded) == list(value), f"checkpoint.state.{key}", "CHECKPOINT_ORDER")

    def run(self, request, candidate):
        _require(isinstance(request, dict) and isinstance(candidate, dict), "request_or_candidate")
        _require(
            set(request) <= _CONFIG | {"events", "final", "stop_after", "artifact_locator"},
            "request.full_history",
            "FULL_HISTORY_REQUIRED",
        )
        events = request["events"]
        _require(isinstance(events, list) and len(events) > 0, "request.events", "FULL_HISTORY_REQUIRED")
        limit = request.get("stop_after", len(events))
        _require(
            type(limit) is int and limit >= len(events) and request.get("final", True) is True,
            "request.final",
            "FULL_HISTORY_REQUIRED",
        )
        for k, v in (
            ("operation", "market_replay"),
            ("status", "ok"),
            ("first_exception", None),
            ("complete", True),
            ("activation_allowed", False),
            ("next_owner", "MV"),
        ):
            _require(k in candidate, k, "MISSING_FIELD")
            _compare(v, candidate[k], k)
        _require(isinstance(candidate.get("trace"), list), "trace", "FULL_HISTORY_REQUIRED")
        if "dispatch" in candidate:
            expected_dispatch = dict(
                outcome="review_required", blockers=[], next_owner="MV", paper_authority=False
            )
            if "evidence_digest" in candidate["dispatch"]:
                expected_dispatch["evidence_digest"] = candidate["dispatch"]["evidence_digest"]
            _compare(expected_dispatch, candidate["dispatch"], "dispatch")
        if "output_version" in candidate:
            _compare(1, candidate["output_version"], "output_version")
        digest = _hash({k: v for k, v in request.items() if k in _CONFIG})
        _compare(digest, candidate["opening_digest"], "opening_digest")
        self._open(request)
        _compare(self.version, candidate["version"], "version")
        _compare(self.base, candidate["base_currency"], "base_currency")
        self._deadlines()
        state = self._snapshot("opening")
        _compare(state, candidate["opening_state"], "opening_state")
        starting = state["equity"]
        trace = candidate["trace"]
        for i, event in enumerate(events):
            self.event = _identifier(event["event_id"])
            path = f"trace[{i}]"
            _require(self.event not in self.history, "event_id", "DUPLICATE_EVENT")
            _require(i < len(trace), path, "MISSING_EVENT")
            hashed = _hash(event)
            self._step(event)
            state = self._snapshot(event["kind"])
            expected = dict(
                event_id=self.event,
                event_digest=hashed,
                timestamp=self.now,
                sequence=self.sequence,
                kind=event["kind"],
                fills=self.fills,
                actions=self.actions,
                postings=self.postings,
                balances=state,
            )
            _compare(expected, trace[i], path)
            self.history[self.event] = hashed
            self.checked += 1
            self.executions += len(self.fills)
        _require(self.checked == len(trace), "trace", "EXTRA_EVENT")
        self._deadlines(final=True)
        self.event = None
        pnl = state["equity"] - starting - self.external
        _compare(state, candidate["ending_state"], "ending_state")
        _compare(state["equity"], candidate["ending_equity"], "ending_equity")
        _compare(self.external, candidate["external_flow"], "external_flow")
        _compare(pnl, candidate["net_pnl"], "net_pnl")
        _compare(
            dict(
                events=self.checked,
                historical_events=self.checked,
                repeated_events=0,
                instruments=len(self.terms),
                fills=self.executions,
            ),
            candidate["counts"],
            "counts",
        )
        _compare(
            dict(equity=self.base, net_pnl=self.base, fees="charged currency"), candidate["units"], "units"
        )
        self._checkpoint(candidate, digest)
        # Check receipt integrity last so a bad fill reports its first divergent event.
        if "evidence_digest" in candidate.get("dispatch", {}):
            _compare(
                _hash({k: v for k, v in candidate.items() if k != "dispatch"}),
                candidate["dispatch"]["evidence_digest"],
                "dispatch.evidence_digest",
            )
        return dict(
            version=self.version,
            opening_digest=digest,
            checkpoint_digest=candidate["checkpoint_digest"],
            net_pnl=format(pnl, "f"),
            ending_equity=format(state["equity"], "f"),
            units={"net_pnl": self.base, "ending_equity": self.base},
        )


def _exact(expected, value):
    """Do not accept changed type tags through Python's True == 1 == Decimal('1')."""
    if isinstance(expected, dict):
        return (
            isinstance(value, dict)
            and expected.keys() == value.keys()
            and all(_exact(item, value[k]) for k, item in expected.items())
        )
    if isinstance(expected, (tuple, list)):
        return (
            type(expected) is type(value)
            and len(expected) == len(value)
            and all(_exact(a, b) for a, b in zip(expected, value))
        )
    return type(expected) is type(value) and expected == value


def _decode(v):
    """Decode only known inert checkpoint values. Never restore a candidate as executable state."""
    if type(v) in (str, bool, int, type(None)):
        return v
    _require(isinstance(v, list) and v, "checkpoint.tag")
    tag, *items = v
    if tag == "d" and len(items) == 1 and isinstance(items[0], str):
        return _number(items[0])
    if tag == "z" and len(items) == 1 and isinstance(items[0], str):
        return _instant(items[0])
    if tag == "w" and len(items) == 4:
        return tuple(_identifier(k) for k in items)
    if tag == "t" and len(items) == 2:
        return tuple(map(_decode, items))
    if tag == "l":
        return list(map(_decode, items))
    if tag == "s":
        values = set(map(_decode, items))
    elif tag == "m":
        values = {_decode(k): _decode(val) for k, val in items}
    else:
        raise ContractError("CHECKPOINT_TAG", "Unknown checkpoint component")
    _require(len(values) == len(items), "checkpoint.duplicates")
    return values


def mv_market_check(payload):
    """Compare the complete original request and unabridged historical replay, never a summary."""
    audit = _Audit()
    observation = {}
    problem = locator = None
    try:
        _require(
            isinstance(payload, dict) and set(payload) <= {"request", "candidate", "artifact_locator"},
            "payload",
        )
        locator = _identifier(payload["artifact_locator"]) if "artifact_locator" in payload else None
        with localcontext(Context(prec=50)):
            observation = audit.run(payload["request"], payload["candidate"])
    except ContractError as exc:
        problem = make_exception(exc.code, "Source or ledger check failed", field=exc.details.get("field"))
    except (KeyError, TypeError, AttributeError, IndexError, ValueError, ArithmeticError, RecursionError):
        problem = make_exception("INVALID_RECONSTRUCTION", "Missing or malformed source or replay field")
    if problem:
        if audit.event is not None:
            problem["event_id"] = audit.event
        problem["verified_events"] = audit.checked
    return make_response(
        operation="mv_market_check",
        status="invalid" if problem else "ok",
        counts={"verified_events": audit.checked, "verified_fills": audit.executions},
        verified=problem is None,
        activation_allowed=False,
        first_exception=problem,
        next_owner="QD" if problem else "MV",
        artifact_locator=locator,
        **observation,
    )
