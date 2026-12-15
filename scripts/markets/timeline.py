"""Validate chronology, observations and compulsory records before processing a new event."""

from scripts.core.contracts import ContractError
from . import execution, lifecycle
from .schema import BASE_EVENT, EVENTS, OPTIONAL, WALLET
from .terms import Incomplete, fields, integer, number, text, time, wallet


def schedule(book):
    return sorted(
        (
            (instant, s, field)
            for s, t in book.terms.items()
            for field in ("settlement_times", "funding_times")
            for instant in t.get(field, [])
            if instant >= book.start and (s, instant) not in book.funded
        ),
        reverse=True,
    )


def check_deadlines(book, pending, *, final=False):
    def due(ts):
        return ts < book.now or (final and ts == book.now)

    while pending and due(pending[-1][0]):
        ts, s, field = pending.pop()
        if (s, ts) not in book.funded:
            code = "MISSING_FUNDING" if field == "funding_times" else "MISSING_VARIATION"
            raise Incomplete(code, f"Missing {field} record for {s} at {ts.isoformat()}", next_owner="DE")
    for obligation in book.obligations.values():
        if due(obligation["due_at"]):
            raise Incomplete("MISSING_SETTLEMENT", "An outstanding payment has reached its value date")
    for deadline in book.recalls.values():
        if due(deadline):
            raise Incomplete("RECALL_DEADLINE", "Open short after a mandatory recall", next_owner="RM")
    open_orders = {order["instrument"] for order in book.orders.values()}
    exposed = {symbol for (_, symbol), q in book.positions.items() if q} | open_orders
    for s in sorted(exposed):
        t = book.terms[s]
        if "notice_at" in t and t["notice_at"] <= book.now:
            raise Incomplete("DELIVERY_REQUIRED", "Exit futures before physical delivery notice")
        if "expires_at" in t and due(t["expires_at"]):
            raise Incomplete("MISSING_EXPIRY", "Open contracts require the official expiry event")
        if "close_at" in t and due(t["close_at"]) and s in open_orders:
            raise Incomplete("UNRESOLVED_ORDER", "Working orders remain beyond the supplied trading window")
    if final and book.margin_calls:
        raise Incomplete(
            "LIQUIDATION_REQUIRED", "Supply executable liquidation after breach", next_owner="RM"
        )
    if final and book.gaps:
        raise Incomplete(
            "FEED_GAP", "No resynchronising snapshot after a feed interruption", next_owner="DE"
        )


def advance(book, row, pending):
    kind = text(row.get("kind"), "kind")
    if kind not in EVENTS:
        raise ContractError("UNKNOWN_EVENT", f"Unknown event {kind}")
    markets, terms, _ = EVENTS[kind]
    required = {"kind", "timestamp", "event_id"} | set(terms.split())
    optional = set(OPTIONAL.get(kind, "").split()) | BASE_EVENT
    fields(row, required, required | optional | (WALLET if "account" in required else set()))
    ts = time(row["timestamp"])
    seq = integer(row["sequence"], "sequence") if "sequence" in row else None
    if ts < book.now or (
        ts == book.now
        and book.history
        and (seq is None or book.last_sequence is None or seq <= book.last_sequence)
    ):
        raise ContractError(
            "EVENT_ORDER", "Require ascending times and explicit increasing sequence on ties"
        )
    ordered = [time(row[k], k) for k in ("source_time", "received_at", "ready_at") if k in row] + [ts]
    if ordered != sorted(ordered):
        raise ContractError("LOOKAHEAD", "Event contradicts source, receipt or availability times")
    if book.margin_calls and (kind != "liquidation" or ts != book.now):
        raise Incomplete(
            "LIQUIDATION_REQUIRED", "Require same-time liquidation before continuing", next_owner="RM"
        )
    if ts.date() > book.now.date():
        carried = {s for (_, s), q in book.positions.items() if q}
        for symbol in sorted(carried):
            item = book.terms[symbol]
            if item["market"] == "FUTURES" and "settlement_times" not in item:
                raise Incomplete("MISSING_CALENDAR", "Futures held across UTC dates need settlement_times")
    book.now, book.last_sequence = ts, seq
    check_deadlines(book, pending)
    book.fills, book.actions, book.postings = [], [], []
    if "instrument" in required:
        t = book.instrument(row)
        symbol = t["instrument"]
        if t["market"] not in markets.split():
            raise ContractError("EVENT_MARKET", f"{kind} unsupported for {t['market']}")
        if symbol in book.closed:
            raise ContractError("CONTRACT_CLOSED", f"Already closed {symbol}")
        if "notice_at" in t and ts >= t["notice_at"] and kind == "target":
            raise ContractError("NOTICE_PASSED", "Cannot enter a contract past its notice date")
        if "expires_at" in t and ts > t["expires_at"]:
            raise ContractError("PAST_EXPIRY", "No events after contract expiry")
        if kind in {"quote", "trade"}:
            if t["market"] == "FX":
                session = text(row.get("session_id"), "session_id")
                if session not in t["value_dates"] or t["value_dates"][session] < ts:
                    raise ContractError(
                        "MISSING_VALUE_DATE", "Require a current joint-calendar FX value date"
                    )
            elif "session_id" in row:
                raise ContractError("FX_SESSION", "session_id applies only to FX")
        return t
    return None


def _cash_event(book, row):
    w = wallet(row)
    c = text(row["currency"], "currency")
    amount = number(row["amount"], "amount")
    if row["kind"] == "transfer":
        fields(row["destination"], {"account", "venue"}, WALLET)
        dst = wallet(row["destination"])
        if dst == w or amount <= 0:
            raise ContractError("TRANSFER", "Require a different destination and a positive amount")
        book.post(w, c, -amount, "transfer")
        book.promise(row["event_id"], time(row["due_at"]), [(dst, c, amount)])
        return
    reason = text(row["reason"], "reason")
    if reason in {"borrow_fee", "tax"} and amount < 0:
        book.charge(w, c, -amount, reason)
    elif reason in {"external", "interest", "financing"}:
        book.post(w, c, amount, reason)
    else:
        raise ContractError("CASH_FLOW", "Unsupported cash-flow reason or sign")


def apply(book, row, t):
    kind = row["kind"]
    if kind == "target":
        execution.target(book, row, t)
    elif kind in {"cancel", "cancel_ack", "reject"}:
        execution.cancel(book, row)
    elif kind in {"quote", "trade"}:
        execution.match(book, row, t)
    elif kind in {"mark", "rate"}:
        book.set_price(row, "price" if kind == "mark" else "rate")
    elif kind in {"halt", "resume", "gap"}:
        symbol = t["instrument"]
        if kind == "halt":
            if symbol in book.halted:
                raise ContractError("DUPLICATE_HALT", "Already halted")
            book.halted.add(symbol)
        elif kind == "resume":
            if symbol not in book.halted:
                raise ContractError("NOT_HALTED", "No halt to resume")
            book.halted.remove(symbol)
            book.gaps.add(symbol)
        else:
            if symbol in book.gaps:
                raise ContractError("DUPLICATE_GAP", "Feed gap already recorded")
            book.gaps.add(symbol)
    elif kind == "index":
        lifecycle.publish_index(book, row, t)
    elif kind in {"borrow", "recall", "dividend", "split", "delist"}:
        lifecycle.equity(book, row, t)
    elif kind == "variation" or (kind == "expiry" and t["market"] == "FUTURES"):
        lifecycle.future(book, row, t)
    elif kind in {"exercise", "assignment", "option_adjust", "expiry"}:
        lifecycle.option(book, row, t)
    elif kind in {"resolve", "dispute", "void"}:
        lifecycle.prediction(book, row, t)
    elif kind == "funding":
        lifecycle.funding(book, row, t)
    elif kind == "liquidation":
        lifecycle.liquidate(book, row, t)
    elif kind == "settle":
        book.pay(text(row["obligation_id"], "obligation_id"))
    elif kind in {"transfer", "cash_flow"}:
        _cash_event(book, row)
    else:
        raise ContractError("UNKNOWN_EVENT", "No handler for event")
    for key in list(book.recalls):
        if book.positions.get(key, 0) >= 0:
            book.borrow.pop(key, None)
            del book.recalls[key]
