"""Rebuild a paper book from its opening balances and cumulative execution receipts."""

from collections import defaultdict
from datetime import timezone
from decimal import Context, Decimal, localcontext

from scripts.core.contracts import ContractError, parse_aware_datetime, to_decimal
from scripts.core.scope import digest, identifier
from scripts.markets.ledger import exposure, increased_basis, variation
from scripts.markets.terms import (
    MARGIN, SPOT, fields, flag, instrument_table, market_price, number, quantity, rounded, rows,
)

WALLET = ("account", "venue", "currency", "collateral_pool", "settlement_account")
LISTING = WALLET + ("market", "instrument")
# A funding date on these orders is not a deferred cash principal.
NO_DEFERRED_PRINCIPAL = MARGIN | {"CRYPTO_SPOT"}


def keys(row, names):
    return tuple(identifier(row.get(k), k) for k in names)


def money(value, name):
    if name in {"settled_cash", "fee", "cash_delta"}:
        return number(value, name)  # Native margin and inverse fees can carry 50 digits.
    amount = to_decimal(value, name)
    if len(amount.as_tuple().digits) > 40 or abs(amount.as_tuple().exponent) > 30:
        raise ContractError("INVALID_SCALE", f"Unrepresentable {name}")
    return amount


def _currency(row, name):
    return keys(dict(row, currency=name), WALLET)


def _balances(snapshot, terms):
    cash = {keys(row, WALLET): money(row["settled_cash"], "settled_cash") for row in snapshot["cash_balances"]}
    positions, basis, obligations = {}, {}, {}
    for row in snapshot["positions"]:
        listing = keys(row, LISTING)
        qty = money(row["quantity"], "quantity")
        if qty:
            if terms:
                term = _listing(row, terms)
                quantity(term, qty)
            if row["market"] in SPOT:
                raise ContractError("POSITION_TYPE", "Spot inventory belongs in the base currency wallet")
            positions[listing] = qty
            if row["market"] in MARGIN:
                basis[listing] = market_price(row, row.get("basis"), "basis")
    for row in snapshot["obligations"]:
        oid = row["obligation_id"]
        if oid in obligations:
            raise ContractError("DUPLICATE_OBLIGATION", "Use a distinct obligation ID for every cash leg")
        obligations[oid] = (keys(row, WALLET), money(row["amount"], "amount"),
                            parse_aware_datetime(row["due_at"], "due_at"), row.get("fill_id"))
    return cash, positions, basis, obligations


def _opening_digest(cash, positions, basis, obligations):
    """Bind economic balances independently of row order, marks and changing credit terms."""
    def balances(table):
        return [(key, str(value.normalize())) for key, value in sorted(table.items())]

    dues = [(oid, wallet, str(amount.normalize()), due.astimezone(timezone.utc).isoformat(), source)
            for oid, (wallet, amount, due, source) in sorted(obligations.items())]
    return digest([balances(cash), balances(positions), balances(basis), dues])


def _margin(term, listing, old, change, price, basis):
    """Only realised variation moves cash. Track the remaining contract basis on reversals."""
    new = old + change
    pnl = Decimal(0)
    if old * change < 0:
        closed = min(abs(old), abs(change)).copy_sign(old)
        pnl = rounded(variation(term, closed, basis[listing], price), term, "settlement_decimals")
    if not new:
        basis.pop(listing, None)
    elif old * new <= 0:
        basis[listing] = price
    elif old * change > 0:
        basis[listing] = increased_basis(term, old, basis[listing], change, price)
    return pnl


def _chronology(fills, start):
    ordered = []
    ties = defaultdict(set)
    for fill in fills:
        executed = parse_aware_datetime(fill.get("executed_at", fill["timestamp"]), "executed_at")
        if executed < start:
            raise ContractError("FILL_BEFORE_OPENING", "Opening balances must predate the fill history")
        sequence = fill.get("sequence")
        if sequence is not None and (type(sequence) is not int or sequence < 0):
            raise ContractError("INVALID_SEQUENCE", "Use nonnegative integer execution sequences")
        if fill["market"] in MARGIN:
            seen = ties[executed, keys(fill, LISTING)]
            if seen and (None in seen or sequence is None or sequence in seen):
                raise ContractError("AMBIGUOUS_FILL_ORDER", "Tied margin fills need distinct sequences")
            seen.add(sequence)
        ordered.append((executed, sequence or 0, fill["fill_id"], fill))
    return sorted(ordered)


def _listing(row, terms):
    term = terms.get(row["instrument"])
    scope = ("market", "venue", "currency")
    if term is None or keys(row, scope) != keys(term, scope):
        raise ContractError("UNKNOWN_LISTING", "Use the registered market, venue and currency")
    return term


def _charge(fill, term, qty, price):
    fee = money(fill["fee"], "fee")
    charge = term.get("fee_currency", term["currency"])
    if fee < 0 or fill.get("fee_currency", charge) != charge:
        raise ContractError("FILL_FEE", "Use the charged amount and the registered fee currency")
    liquidity = fill.get("liquidity", "taker")
    if liquidity not in {"maker", "taker"}:
        raise ContractError("FILL_FEE", "Use maker or taker liquidity")
    rate = term.get(liquidity + "_fee_rate", term.get("fee_rate", 0)) + term.get("tax_rate", 0)
    if flag(fill, "forced"):
        rate += term.get("liquidation_fee_rate", 0)
    if rate or {"fee_rate", "maker_fee_rate", "taker_fee_rate", "tax_rate"} & term.keys():
        if rate and charge not in (term["currency"], term.get("base_asset")):
            raise ContractError("FILL_FEE", "Cross-currency fee rates require conversion evidence")
        size = abs(qty) if charge == term.get("base_asset") else abs(exposure(term, qty, price))
        if fee != rounded(size * rate, term, "fee_decimals"):
            raise ContractError("FILL_FEE", "Reported fee differs from registered costs")
    return charge, fee


def _trade(fill, order, terms, executed, positions, basis, cash, obligations):
    term = _listing(fill, terms)
    if executed < term.get("open_at", executed) or ("close_at" in term and executed >= term["close_at"]):
        raise ContractError("MARKET_WINDOW", "Execution outside the supplied trading window")
    market = term["market"]
    listing, wallet = keys(fill, LISTING), keys(fill, WALLET)
    if "price" not in fill or "fee" not in fill:
        raise ContractError("MISSING_FILL_ECONOMICS", "Every fill needs an execution price and fee, including zero")
    qty = quantity(term, money(fill["signed_qty"], "signed_qty"))
    price = market_price(term, money(fill["price"], "price"), grid=True)
    with localcontext(Context(prec=50)):  # Same native precision as market_replay.
        charge, fee = _charge(fill, term, qty, price)
        if market in MARGIN:
            delta = _margin(term, listing, positions[listing], qty, price, basis)
        else:
            delta = -exposure(term, qty, price)
    if "multiplier" in fill and money(fill["multiplier"], "multiplier") != term.get("multiplier", 1):
        raise ContractError("CONTRACT_MISMATCH", "Fill multiplier disagrees with the listing")
    if market not in SPOT:
        positions[listing] += qty
    if "cash_delta" in fill and money(fill["cash_delta"], "cash_delta") != delta:
        raise ContractError("CASH_MISMATCH", "Gross fill amount contradicts the execution")

    # A deferred principal stays open until an explicit payment receipt arrives.
    order_date = order.get("settlement_date") if market not in NO_DEFERRED_PRINCIPAL else None
    date = fill.get("settlement_date", order_date)
    due = parse_aware_datetime(date, "settlement_date") if date is not None else None
    if order_date is not None and due != parse_aware_datetime(order_date):
        raise ContractError("SETTLEMENT_DATE", "Fill and order settlement dates disagree")
    if market == "FX":
        value_date = term["value_dates"].get(fill.get("session_id"))
        if value_date is None or (due is not None and due != value_date):
            raise ContractError("FX_VALUE_DATE", "Require the joint-calendar FX value date")
        due = value_date
    if due is not None and (due < executed or market in NO_DEFERRED_PRINCIPAL):
        raise ContractError("SETTLEMENT_DATE", "Invalid deferred principal for this execution")
    if (due is None and "obligation_id" in fill) or ("base_obligation_id" in fill and market != "FX"):
        raise ContractError("UNEXPECTED_OBLIGATION", "Only deferred legs can reference obligations")

    if market in MARGIN:
        with localcontext(Context(prec=50)):
            cash[wallet] += delta
            cash[wallet] -= fee
        return
    if fee:
        cash[_currency(fill, charge)] -= fee
    legs = [(wallet, delta, "obligation_id")]
    if market in SPOT:
        legs.append((_currency(fill, term["base_asset"]), qty, "base_obligation_id"))
    for key, amount, field in legs:
        if due is None:
            cash[key] += amount
        else:
            cash.setdefault(key, Decimal(0))
            oid = identifier(fill.get(field), field)
            if oid in obligations:
                raise ContractError("DUPLICATE_OBLIGATION", "A settlement leg cannot be reused")
            obligations[oid] = (key, amount, due, fill["fill_id"])


def check_postings(payload, opening, current, start, at):
    """Require exact agreement by listing, wallet, obligation and payment, even for a flat close."""
    terms = instrument_table(payload) if "instruments" in payload else {}
    if current["fills"] and not terms:
        raise ContractError("MISSING_TERMS", "Supply registered instruments for the fill history")
    wallets, quantities, basis, obligations = _balances(opening, terms)
    if any(source is not None for *_, source in obligations.values()):
        raise ContractError("OPENING_FILL", "Opening obligations must predate the supplied fills")
    anchor = _opening_digest(wallets, quantities, basis, obligations)
    cash = defaultdict(Decimal, wallets)
    positions = defaultdict(Decimal, quantities)
    orders = {o["order_id"]: o for o in current["orders"] + current["dispositions"]}
    for executed, _, _, fill in _chronology(current["fills"], start):
        _trade(fill, orders[fill["order_id"]], terms, executed, positions, basis, cash, obligations)

    paid = {}
    for receipt in rows(payload, "settlements"):
        fields(receipt, {"obligation_id", "timestamp"}, {"obligation_id", "timestamp"})
        oid = identifier(receipt["obligation_id"], "obligation_id")
        if oid not in obligations:
            raise ContractError("INVALID_SETTLEMENT", "Payment needs a distinct, unpaid obligation")
        wallet, amount, due, _ = obligations.pop(oid)
        stamp = parse_aware_datetime(receipt["timestamp"], "timestamp")
        if not max(start, due) <= stamp <= at:
            raise ContractError("INVALID_SETTLEMENT", "Payment must fall between maturity and cutoff")
        cash[wallet] += amount
        paid[oid] = stamp
    for fill in current["fills"]:
        if fill["market"] == "FX":
            quote, base = paid.get(fill["obligation_id"]), paid.get(fill["base_obligation_id"])
            due = terms[fill["instrument"]]["value_dates"][fill["session_id"]]
            if quote != base or (quote is not None and quote != due):
                raise ContractError("FX_SETTLEMENT", "Both FX legs must settle together on the value date")

    closing_cash, closing_positions, closing_basis, open_dues = _balances(current, terms)
    if {k: v for k, v in positions.items() if v} != closing_positions or basis != closing_basis:
        raise ContractError("UNEXPLAINED_POSITION_CHANGE", "Positions or cost basis disagree with fills")
    if obligations != open_dues:
        raise ContractError("OBLIGATION_MISMATCH", "Check unpaid amounts, currencies, due times and fill IDs")
    if cash != closing_cash:
        raise ContractError("UNEXPLAINED_CASH_CHANGE", "Settled cash differs from fills, fees and payments")
    assets = {(t["venue"], t["base_asset"]) for t in terms.values() if t["market"] in SPOT}
    has_inventory = any(value and (key[1], key[2]) in assets for key, value in closing_cash.items())
    return anchor, not has_inventory
