"""Deterministic order priority, cancellations, latency and executable event handling."""

from datetime import timedelta

from scripts.core.contracts import ContractError
from .ledger import fee_for
from .schema import WALLET
from .terms import ZERO, fields, flag, integer, market_price, quantity, rows, text, time, wallet


def trading_window(book, t):
    symbol = t["instrument"]
    if symbol in book.closed or t.get("event_family") in book.disputes:
        raise ContractError("NOT_TRADABLE", "Closed or disputed market")
    if book.now < t.get("open_at", book.now) or ("close_at" in t and book.now >= t["close_at"]):
        raise ContractError("MARKET_WINDOW", "Event outside the supplied trading window")
    if symbol in book.halted:
        raise ContractError("HALTED", f"{symbol} is halted")


def _order(book, row, w, t, signed, submitted):
    oid = text(row.get("order_id"), "order_id")
    if oid in book.used_order_ids:
        raise ContractError("DUPLICATE_ORDER", "Order ID has already been used")
    book.used_order_ids.add(oid)
    method = row.get("order_type")
    if method not in {"market", "limit"}:
        raise ContractError("ORDER_TYPE", "Use market or limit")
    if ("price_bound" in row and method == "limit") or ("limit_price" in row and method == "market"):
        raise ContractError("ORDER_BOUND", "Specify only the bound for this order type")
    key = "limit_price" if method == "limit" else "price_bound"
    bound = market_price(t, row.get(key), key, grid=True)
    ahead = quantity(t, row.get("queue_ahead", 0))
    if ahead < 0 or (ahead and method != "limit"):
        raise ContractError("QUEUE", "Queue ahead is a nonnegative limit order quantity")
    if not signed:
        book.actions.append(dict(order_id=oid, action="already_targeted"))
        return
    if abs(signed) < t.get("min_quantity", t["lot_size"]):
        raise ContractError("BELOW_MINIMUM", "Order size below venue minimum")
    latency = integer(row.get("latency_us", 0), "latency_us")
    book.orders[oid] = {
        "order_id": oid,
        "instrument": t["instrument"],
        "wallet": w,
        "remaining": signed,
        "order_type": method,
        "bound": bound,
        "submitted": submitted,
        "queue_ahead": ahead,
        "eligible_at": submitted + timedelta(microseconds=latency),
        "pending_cancel": flag(row, "pending_cancel"),
        "group_id": row.get("group_id"),
    }
    if book.orders[oid]["pending_cancel"]:
        book.awaiting_cancel.add(oid)
    book.actions.append(dict(order_id=oid, action="accepted", signed_quantity=signed))


def load_orders(book, opening):
    previous = previous_sequence = None
    for row in rows(opening, "orders"):
        fields(
            row,
            {"timestamp", "instrument", "order_id", "signed_quantity", "order_type"},
            WALLET
            | {
                "timestamp",
                "sequence",
                "instrument",
                "signed_quantity",
                "order_type",
                "order_id",
                "limit_price",
                "queue_ahead",
                "pending_cancel",
                "group_id",
                "latency_us",
            },
        )
        t = book.instrument(row)
        ts = time(row["timestamp"])
        seq = integer(row["sequence"], "sequence") if "sequence" in row else None
        if ts >= book.start or (
            previous
            and (
                ts < previous
                or (
                    ts == previous
                    and (seq is None or previous_sequence is None or seq <= previous_sequence)
                )
            )
        ):
            raise ContractError("OPENING_ORDER_TIME", "Require ordered working orders before the opening")
        if row["order_type"] != "limit" or t["market"] == "INDICES":
            raise ContractError("OPENING_ORDER_TYPE", "Only open tradable limit orders may carry forward")
        qty = quantity(t, row["signed_quantity"])
        if not qty:
            raise ContractError("OPENING_QUANTITY", "An open order must have remaining quantity")
        _order(book, row, wallet(row, t), t, qty, ts)
        previous, previous_sequence = ts, seq
    book.actions.clear()


def target(book, row, t):
    trading_window(book, t)
    if row["version"] != book.version:
        raise ContractError("STALE_TARGET", "Target does not match the frozen version")
    symbol = t["instrument"]
    if symbol in book.gaps:
        raise ContractError("STALE_FEED", "Resolve the feed gap before targeting")
    sources = row.get("inputs", [])
    if not isinstance(sources, list) or any(
        not isinstance(s, str) or s not in book.history for s in sources
    ):
        raise ContractError("FUTURE_INPUT", "Target inputs must reference prior visible events")
    if "group_id" in row:
        text(row["group_id"], "group_id")
    w = wallet(row, t)
    current = book.held(w, t)
    existing = sum(
        (o["remaining"] for o in book.orders.values() if o["instrument"] == symbol and o["wallet"] == w),
        ZERO,
    )
    residual = quantity(t, row["target_quantity"]) - current - existing
    _order(book, row, w, t, quantity(t, residual), book.now)


def cancel(book, event):
    oid = text(event["order_id"], "order_id")
    kind = event["kind"]
    order = book.orders.get(oid)
    if order is None:
        if oid in book.awaiting_cancel and kind == "cancel_ack":
            book.awaiting_cancel.remove(oid)
            book.actions.append(dict(order_id=oid, action="late_ack"))
            return
        raise ContractError("UNKNOWN_ORDER", "Unknown or terminal order")
    pending = order["pending_cancel"]
    if kind == "cancel":
        if pending:
            raise ContractError("DUPLICATE_CANCEL", "Already awaiting cancellation")
        order["pending_cancel"] = True
        book.awaiting_cancel.add(oid)
    else:
        if kind == "cancel_ack" and not pending:
            raise ContractError("CANCEL_MISMATCH", "No cancellation request")
        book.awaiting_cancel.discard(oid)
        del book.orders[oid]
    book.actions.append(dict(order_id=oid, action=kind))


def cancel_all(book, symbol, reason, scope=None):
    for oid, o in list(book.orders.items()):
        if o["instrument"] == symbol and (scope is None or o["wallet"] == scope):
            book.actions.append(dict(order_id=oid, action=reason))
            del book.orders[oid]


def _quote(book, row, t):
    symbol = t["instrument"]
    if row.get("price_source", "book") not in {"book", "auction"}:
        raise ContractError("INVALID_SOURCE", "Require executable book or auction liquidity")
    bid = market_price(t, row["bid"], "bid", grid=True)
    ask = market_price(t, row["ask"], "ask", grid=True)
    bs, az = quantity(t, row["bid_size"]), quantity(t, row["ask_size"])
    if "side" in row:
        if t["market"] != "PREDICTION" or row["side"] != "NO" or not t.get("complementary"):
            raise ContractError("BOOK_SIDE", "NO conversion requires complementary unit claims")
        bid, ask, bs, az = 1 - ask, 1 - bid, az, bs
    if ask < bid:
        raise ContractError("CROSSED_BOOK", "Crossed bid and ask")
    previous = book.books.get(symbol)
    mode = row.get("book_update", "snapshot")
    if mode not in {"snapshot", "absolute", "incremental"}:
        raise ContractError("BOOK_UPDATE", "Unsupported book update")
    if mode != "snapshot" and (symbol in book.gaps or previous is None):
        raise ContractError("MISSING_SNAPSHOT", "A fresh full snapshot is required")
    seq = row.get("feed_seq")
    sequenced = previous and previous["feed_seq"] is not None
    if t["market"] == "CRYPTO_SPOT" or seq is not None or mode != "snapshot" or sequenced:
        integer(seq, "feed_seq")
        if previous:
            prior = previous["feed_seq"]
            if symbol in book.gaps:
                if prior is not None and seq <= prior:
                    raise ContractError("STALE_SNAPSHOT", "Recovery snapshot must advance feed sequence")
            elif prior is None or seq != prior + 1:
                raise ContractError(
                    "FEED_GAP", "Repeated or missing feed sequence. Record gap and resynchronise."
                )
    if mode == "incremental":
        if previous["bid"] != bid or previous["ask"] != ask:
            raise ContractError("LEVEL_CHANGED", "A level change requires an absolute update")
        bs += previous["bid_size"]
        az += previous["ask_size"]
    if bs < 0 or az < 0:
        raise ContractError("NEGATIVE_DEPTH", "Book depth cannot be negative")
    book.gaps.discard(symbol)
    depth = dict(bid=bid, ask=ask, bid_size=bs, ask_size=az, feed_seq=seq)
    book.books[symbol] = depth
    return depth


def fill(book, row, t, w, oid, q, price, *, maker=False, forced=False):
    execution_id = f"{row['event_id']}:{len(book.fills)}"
    market = t["market"]
    c = t["currency"]
    fee_key = "maker_fee_rate" if maker else "taker_fee_rate"
    rate = t.get(fee_key, t.get("fee_rate", ZERO))
    if forced:
        rate += t.get("liquidation_fee_rate", ZERO)
    fee_c, fee = fee_for(book, t, q, price, rate + t.get("tax_rate", ZERO))
    if market == "FX":
        session = row.get("session_id")
        if session not in t["value_dates"]:
            raise ContractError("MISSING_VALUE_DATE", "No approved joint-calendar value date for FX")
        book.promise(execution_id, t["value_dates"][session], [(w, t["base_asset"], q), (w, c, -q * price)])
    elif market == "CRYPTO_SPOT":
        book.post(w, t["base_asset"], q, "crypto_base")
        book.post(w, c, -q * price, "crypto_quote")
    else:
        book.trade_position(w, t, q, price, "liquidation" if forced else "fill")
    book.charge(w, fee_c, fee, "execution_charge")
    book.fills.append(
        dict(
            w._asdict(),
            execution_id=execution_id,
            order_id=oid,
            instrument=t["instrument"],
            signed_quantity=q,
            price=price,
            fee=fee,
            fee_currency=fee_c,
            liquidity="maker" if maker else "taker",
        )
    )


def match(book, row, t):
    trading_window(book, t)
    symbol = t["instrument"]
    passive = row["kind"] == "trade"
    if passive:
        if symbol in book.gaps or symbol not in book.books:
            raise ContractError("MISSING_SNAPSHOT", "No fresh book for a resting-order fill")
        price = market_price(t, row["price"], grid=True)
        qty = quantity(t, row["size"])
        if qty <= 0 or row["aggressor"] not in {"buy", "sell"}:
            raise ContractError("TRADE_PRINT", "Require positive size and aggressor buy or sell")
        depth = {"bid": price, "ask": price, "bid_size": ZERO, "ask_size": ZERO}
        depth["ask_size" if row["aggressor"] == "sell" else "bid_size"] = qty
    else:
        depth = _quote(book, row, t)
    observed = time(row["source_time"]) if "source_time" in row else book.now
    for oid, order in list(book.orders.items()):
        if order["instrument"] != symbol or order["eligible_at"] > observed:
            continue
        buy = order["remaining"] > 0
        side = "ask" if buy else "bid"
        available = side + "_size"
        price = depth[side]
        limit = order["order_type"] == "limit"
        if passive and (not limit or price != order["bound"]):
            continue
        crosses = price <= order["bound"] if buy else price >= order["bound"]
        if crosses and depth[available] > 0:
            if passive:
                ahead = min(order["queue_ahead"], depth[available])
                depth[available] -= ahead
                order["queue_ahead"] -= ahead
            amount = min(abs(order["remaining"]), depth[available])
            if amount > 0:
                q = amount if buy else -amount
                fill(book, row, t, order["wallet"], oid, q, price, maker=passive)
                order["remaining"] -= q
                depth[available] -= amount
        if not order["remaining"] or not limit:
            if order["remaining"]:
                book.actions.append(dict(order_id=oid, action="cancel_ioc", unfilled=order["remaining"]))
            del book.orders[oid]
