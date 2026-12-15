"""Strategy-neutral, event-by-event historical replay. No paper or live side effects."""

from decimal import Context, localcontext

from scripts.core.contracts import ContractError, make_exception, make_response
from .execution import load_orders
from .ledger import Book
from .persistence import configuration, digest, restore, snapshot, wire
from .schema import INPUT_FIELDS, REQUIRED_FIELDS, market_schema
from .terms import ZERO, Incomplete, fields, flag, integer, number, rows, text
from .timeline import advance, apply, check_deadlines, schedule
from .valuation import balances

__all__ = ["market_replay", "market_schema"]


def _response(status, **values):
    return make_response(status=status, operation="market_replay", activation_allowed=False, **values)


def _run(payload, progress):
    fields(payload, REQUIRED_FIELDS, INPUT_FIELDS)
    if "artifact_locator" in payload:
        text(payload["artifact_locator"], "artifact_locator")
    final = flag(payload, "final", True)
    events = rows(payload, "events")
    limit = integer(payload.get("stop_after", len(events) + 1), "stop_after", minimum=1)
    book = Book(payload)
    load_orders(book, payload["opening"])
    config = configuration(payload)
    resume = "checkpoint" in payload or "checkpoint_digest" in payload
    if resume:
        restore(book, payload, config)
    pending = schedule(book)
    check_deadlines(book, pending)
    opening = balances(book, "resume" if resume else "opening")
    first_equity = opening["equity"]
    last = initial = wire(opening)
    prior = {key: i for i, key in enumerate(book.history)}
    last_overlap = None
    seen, trace = set(), []
    flow, fills, repeats = ZERO, 0, 0
    for event in events:
        if len(trace) >= limit:
            final = False
            break
        progress["event_id"] = None
        event_id = text(event.get("event_id"), "event_id")
        progress["event_id"] = event_id
        if event_id in seen:
            raise ContractError("DUPLICATE_EVENT", "Every event needs a unique ID")
        seen.add(event_id)
        event_hash = digest(wire(event))
        if event_id in prior:
            contiguous = last_overlap is None or prior[event_id] == last_overlap + 1
            if trace or not contiguous or event_hash != book.history[event_id]:
                raise ContractError("REPLAY_CONFLICT", "Changed or out-of-order replay of a known event")
            last_overlap = prior[event_id]
            repeats += 1
            continue
        if not trace and last_overlap is not None and last_overlap + 1 != len(prior):
            raise ContractError("REPLAY_CONFLICT", "Overlapping events must end at the checkpoint boundary")
        terms = advance(book, event, pending)
        apply(book, event, terms)
        if event["kind"] == "cash_flow" and event["reason"] == "external":
            flow += number(event["amount"], "amount") * book.rate(event["currency"])
        last = wire(balances(book, event["kind"]))
        book.history[event_id] = event_hash
        trace.append(
            {
                "event_id": event_id,
                "event_digest": event_hash,
                "timestamp": book.now.isoformat(),
                "kind": event["kind"],
                "sequence": book.last_sequence,
                "actions": wire(book.actions),
                "fills": wire(book.fills),
                "postings": wire(book.postings),
                "balances": last,
            }
        )
        fills += len(book.fills)
        progress["events"] += 1
    check_deadlines(book, pending, final=final)
    checkpoint = snapshot(book, config)
    ending = number(last["equity"], "ending_equity")
    return _response(
        "ok",
        version=book.version,
        base_currency=book.base,
        complete=final,
        opening_digest=config,
        counts={
            "events": len(trace),
            "historical_events": len(book.history),
            "fills": fills,
            "repeated_events": repeats,
            "instruments": len(book.terms),
        },
        units={"equity": book.base, "net_pnl": book.base, "fees": "charged currency"},
        opening_state=initial,
        ending_state=last,
        ending_equity=last["equity"],
        net_pnl=wire(ending - first_equity - flow),
        external_flow=wire(flow),
        trace=trace,
        checkpoint=checkpoint,
        checkpoint_digest=digest(checkpoint),
        artifact_locator=payload.get("artifact_locator"),
        next_owner="MV",
    )


def market_replay(payload):
    """A failed batch never returns a resumable partial state or a successful decision."""
    progress = {"events": 0, "event_id": None}
    try:
        with localcontext(Context(prec=50)):
            return _run(payload, progress)
    except ContractError as exc:
        status = "insufficient" if isinstance(exc, Incomplete) else "invalid"
        code, message, owner = exc.code, exc.message, exc.next_owner
    except (ArithmeticError, TypeError, ValueError, KeyError, AttributeError, IndexError, RecursionError):
        status, code = "invalid", "INVALID_REPLAY"
        message, owner = "Malformed or unrepresentable replay input", "QD"
    return _response(
        status,
        complete=False,
        reason=message,
        next_owner=owner or "QD",
        counts={"events": progress["events"]},
        first_exception=make_exception(code, message, event_id=progress["event_id"]),
    )
