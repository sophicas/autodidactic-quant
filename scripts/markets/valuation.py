"""Value a portfolio and check reservations without netting separate wallets."""

from collections import defaultdict

from scripts.core.contracts import ContractError
from .terms import MARGIN, SPOT, ZERO, wallet
from .ledger import cash_rows, exposure, fee_for, variation


def _orders(book, locked):
    buys, sells = defaultdict(int), defaultdict(int)
    for order in book.orders.values():
        symbol, w = order["instrument"], order["wallet"]
        t = book.terms[symbol]
        key = w, symbol
        c, q, bound = t["currency"], order["remaining"], order["bound"]
        if q > 0:
            buys[key] += q
        else:
            sells[key] -= q
        if t["market"] not in MARGIN:
            if q > 0:
                locked[w, c] += exposure(t, q, bound)
            elif t["market"] in SPOT:
                locked[w, t["base_asset"]] += abs(q)
        # A sell can pay its quote fee from the same atomic credit, but an FX receipt is deferred.
        rate = max(t.get(k, ZERO) for k in ("fee_rate", "maker_fee_rate", "taker_fee_rate"))
        fee_c, cost = fee_for(book, t, q, bound, rate + t.get("tax_rate", ZERO))
        if t["market"] in MARGIN or t["market"] == "FX" or (q > 0 and fee_c == c) or (q < 0 and fee_c != c):
            locked[w, fee_c] += cost
    return buys, sells


def _short_lock(book, key, t, quantity, sells, locked):
    w, _ = key
    short = max(ZERO, sells - quantity)
    if short:
        if "short_margin" not in t:
            raise ContractError(
                "NO_SHORT_TERMS", "A short position requires explicit margin terms", next_owner="RM"
            )
        if t["market"] == "EQUITIES":
            if short > book.borrow.get(key, ZERO) or (key in book.recalls and sells):
                raise ContractError(
                    "NO_BORROW", "Eligible borrowed shares do not cover the short", next_owner="RM"
                )
        locked[w, t["currency"]] += short * t["short_margin"]


def balances(book, reason):
    """A complete, wallet-level reconciliation point after one event."""
    value = ZERO
    locked, initial, maintenance, unrealised = (defaultdict(int) for _ in range(4))
    derivatives = defaultdict(set)
    for (_, c), amount in sorted(book.cash.items()):
        if amount:
            value += amount * book.rate(c)
    for entry in book.obligations.values():
        for leg in entry["legs"]:
            amount, c = leg["amount"], leg["currency"]
            if amount:
                value += amount * book.rate(c)
            if amount < 0:
                locked[wallet(leg), c] -= amount
    buys, sells = _orders(book, locked)
    positions = []
    for key in sorted(book.positions.keys() | buys.keys() | sells.keys()):
        w, symbol = key
        t = book.terms[symbol]
        market, c = t["market"], t["currency"]
        if market in SPOT:
            continue
        q = book.positions.get(key, ZERO)
        if market in MARGIN:
            largest = max(abs(q + buys[key]), abs(q - sells[key]))
            initial[w, c] += abs(q) * t["initial_margin"]
            maintenance[w, c] += abs(q) * t["maintenance_margin"]
            locked[w, c] += (largest - abs(q)) * t["initial_margin"]
            if q:
                derivatives[w, c].add(key)
                pnl = variation(t, q, book.basis[key], book.mark(symbol))
                unrealised[w, c] += pnl
                value += pnl * book.rate(c)
        else:
            _short_lock(book, key, t, q, sells[key], locked)
            if q:
                value += exposure(t, q, book.mark(symbol)) * book.rate(c)
        if q:
            positions.append(dict(w._asdict(), instrument=symbol, quantity=q, basis=book.basis.get(key)))

    calls = set()
    for key in sorted(book.cash.keys() | locked.keys() | initial.keys()):
        available = book.cash.get(key, ZERO) - locked[key]
        if available < 0:
            raise ContractError(
                "UNFUNDED",
                f"Insufficient settled {key[1]} in {key[0].account} at {key[0].venue}",
                next_owner="PM",
            )
        if initial[key]:
            collateral = available + min(ZERO, unrealised[key])
            if reason in {"opening", "target", "transfer"} and collateral < initial[key]:
                raise ContractError("INITIAL_MARGIN", "Insufficient initial margin", next_owner="RM")
            if collateral < maintenance[key]:
                calls.update(derivatives[key])
            locked[key] += initial[key]
    book.margin_calls = calls
    return {
        "cash": cash_rows(book.cash),
        "positions": positions,
        "fees": cash_rows(book.fees),
        "locked": cash_rows(locked),
        "obligations": [book.obligations[k] for k in sorted(book.obligations)],
        "marks": [dict(instrument=s, price=v, as_of=ts) for s, (v, ts) in sorted(book.marks.items())],
        "rates": [dict(currency=c, rate=v, as_of=ts) for c, (v, ts) in sorted(book.rates.items())],
        "equity": value,
        "margin_calls": [dict(w._asdict(), instrument=s) for w, s in sorted(calls)],
        "orders": [
            dict(o["wallet"]._asdict(), **{k: v for k, v in o.items() if k != "wallet"})
            for o in book.orders.values()
        ],
        "recalls": [
            dict(w._asdict(), instrument=s, deadline=d) for (w, s), d in sorted(book.recalls.items())
        ],
        "indices": dict(book.indices),
        "disputed_families": sorted(book.disputes),
        "halted": sorted(book.halted),
        "gaps": sorted(book.gaps),
        "closed": sorted(book.closed),
    }
