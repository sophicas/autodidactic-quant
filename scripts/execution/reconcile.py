"""Compare two complete paper books at a common cutoff. This grants no trading authority."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, localcontext

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    parse_aware_datetime,
)
from scripts.core.scope import digest, identifier
from scripts.markets.schema import MARKETS

from .postings import LISTING, WALLET, check_postings, keys as _keys, money as _money

TABLES = {
    "cash_balances": ("settled_cash", ()),
    "positions": ("quantity", ("market", "instrument")),
    "orders": ("remaining", ("market", "instrument", "order_id")),
    "fills": ("signed_qty", ("market", "instrument", "fill_id", "order_id")),
    "obligations": ("amount", ("obligation_id",)),
    "dispositions": (None, ("market", "instrument", "order_id")),
}
CASH_TERMS = ("available_credit", "unavailable_collateral", "commitments", "reserve", "fees", "cash_floor")
TIMED = {"orders", "fills", "dispositions"}


def _cash(row, at, references):
    """Check the dated credit terms in this wallet, even if another row is already open."""
    settled = _money(row["settled_cash"], "settled_cash")
    amounts = {k: _money(row.get(k, 0), k) for k in CASH_TERMS}
    if min(amounts.values()) < 0:
        raise ContractError(
            "NEGATIVE_CASH_TERM", "Credit, fees, floors, reserves and locks must be nonnegative"
        )
    if row.get("settlement_state", "settled") != "settled":
        raise ContractError("UNSETTLED_CASH", "Unsettled legs belong in obligations")
    if "available_at" in row and parse_aware_datetime(row["available_at"], "available_at") > at:
        raise ContractError("FUTURE_BOOK_EVENT", "Cash is not available at this cutoff")
    credit = amounts["available_credit"]
    if credit or "credit_authority" in row:
        authority = row.get("credit_authority")
        if not isinstance(authority, dict) or set(authority) != {
            "reference",
            "valid_from",
            "valid_until",
            "limit",
        }:
            raise ContractError("CREDIT_AUTHORITY", "Provide a dated authority and amount for this wallet")
        reference = identifier(authority["reference"], "credit authority")
        start = parse_aware_datetime(authority["valid_from"], "valid_from")
        end = parse_aware_datetime(authority["valid_until"], "valid_until")
        if reference in references or not start <= at < end or _money(authority["limit"], "limit") < credit:
            raise ContractError("CREDIT_AUTHORITY", "Require unique, current, sufficient credit authority")
        references.add(reference)
    locked = amounts["commitments"] + amounts["unavailable_collateral"]
    if settled + credit < locked:
        raise ContractError("UNCOVERED_CASH", "Settled cash and authorised credit do not cover this wallet")
    return settled >= 0 and not locked


def _order_ledger(result):
    """Join each fill to exactly one listing and check receipt and execution separately."""
    active = {row["order_id"]: row for row in result["orders"]}
    closed = {row["order_id"]: row for row in result["dispositions"]}
    if len(active.keys() | closed.keys()) != len(result["orders"]) + len(result["dispositions"]):
        raise ContractError("DUPLICATE_ORDER", "Require unique, disjoint working and terminal order IDs")
    seen, totals = set(), defaultdict(Decimal)
    for fill in result["fills"]:
        oid = fill["order_id"]
        order = active.get(oid) or closed.get(oid)
        if order is None:
            raise ContractError("ORPHAN_FILL", "Fill has no current or terminal order")
        if fill["fill_id"] in seen:
            raise ContractError("DUPLICATE_FILL", "Use a distinct fill ID for each execution")
        seen.add(fill["fill_id"])
        if _keys(order, LISTING) != _keys(fill, LISTING):
            raise ContractError("FILL_SCOPE", "Fill and order must have the same wallet and listing")
        received = parse_aware_datetime(fill["timestamp"], "timestamp")
        executed = parse_aware_datetime(fill.get("executed_at", fill["timestamp"]), "executed_at")
        if executed > received:
            raise ContractError("FILL_TIME", "Execution follows receipt")
        if oid in closed:
            ended = parse_aware_datetime(order["timestamp"], "timestamp")
            if received > ended and executed >= ended:
                raise ContractError(
                    "LATE_FILL", "A late report requires proof of execution before termination"
                )
        amount = _money(fill["signed_qty"], "signed_qty")
        if totals[oid] * amount < 0:
            raise ContractError("FILL_DIRECTION", "Fills reverse direction on the same order")
        totals[oid] += amount

    for oid, order in (active | closed).items():
        filled = totals[oid]
        remaining = _money(order.get("remaining", 0), "remaining")
        status = order.get("status")
        if oid in active:
            if filled * remaining < 0:
                raise ContractError("FILL_DIRECTION", "Fills contradict signed leaves")
        elif (status == "filled" and not filled) or (status == "rejected" and filled) or remaining:
            raise ContractError("DISPOSITION_MISMATCH", "Terminal outcome contradicts executions or leaves")
        if "request_qty" in order:
            requested = _money(order["request_qty"], "request_qty")
            if not requested or requested * filled < 0 or abs(filled) > abs(requested):
                raise ContractError("ORDER_MISMATCH", "Fills contradict the requested size or side")
            if oid in active and requested != filled + remaining:
                raise ContractError(
                    "ORDER_MISMATCH", "Fills and signed leaves must add to requested quantity"
                )
            if oid in closed and (status == "filled") != (filled == requested):
                raise ContractError(
                    "DISPOSITION_MISMATCH", "Terminal status contradicts requested quantity"
                )


def _snapshot(snapshot, at):
    if not isinstance(snapshot, dict) or set(snapshot) != set(TABLES) | {"as_of"}:
        raise ContractError("MISSING_BOOK", "Include as_of and exactly the six supported book tables")
    if parse_aware_datetime(snapshot["as_of"], "as_of") != at:
        raise ContractError("CLOCK_MISMATCH", "Snapshot times differ")
    result, cash_scopes, references = {}, set(), set()
    flat = True
    for table, (amount, extra) in TABLES.items():
        rows = snapshot[table]
        if not isinstance(rows, list) or (table == "cash_balances" and not rows):
            raise ContractError("MISSING_BOOK", "Include every table and at least one cash balance")
        unique = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ContractError("INVALID_BOOK_ROW", f"Require an object in {table}")
            key = _keys(row, WALLET + extra)
            if key in unique:
                raise ContractError("DUPLICATE_BOOK_ROW", "Repeated " + table + " key")
            scope = key[: len(WALLET)]
            if table == "cash_balances":
                cash_scopes.add(scope)
                if not _cash(row, at, references):
                    flat = False
            elif scope not in cash_scopes:
                raise ContractError("MISSING_WALLET", "Supply a settled cash row for each wallet")
            if "market" in extra and (
                row["market"] not in MARKETS
                or row["market"] == "INDICES"
                or row.get("asset_class", row["market"]) != row["market"]
            ):
                raise ContractError("INVALID_MARKET", "Use a consistent tradable listing")
            if amount is not None and table != "cash_balances":
                value = _money(row[amount], amount)
                if table in {"fills", "orders"} and not value:
                    raise ContractError("ZERO_QUANTITY", "Require a nonzero signed quantity")
                if table in {"orders", "obligations"} or (table == "positions" and value):
                    flat = False
            if table in TIMED and parse_aware_datetime(row["timestamp"], "timestamp") > at:
                raise ContractError("FUTURE_BOOK_EVENT", "Book event is later than reconciliation")
            if table == "obligations":
                parse_aware_datetime(row["due_at"], "due_at")
            if table == "dispositions" and row["status"] not in {
                "cancelled",
                "filled",
                "rejected",
                "expired",
            }:
                raise ContractError("OPEN_ORDER", "Require a terminal disposition")
            if table == "orders" and row.get("status", "working") in {
                "cancelled",
                "filled",
                "rejected",
                "expired",
            }:
                raise ContractError("OPEN_ORDER", "A terminal order cannot still be working")
            unique[key] = row
        result[table] = [unique[k] for k in sorted(unique)]
    _order_ledger(result)
    return result, flat


def _opening(payload, current, at):
    if "opening" not in payload:
        if current["fills"] or payload.get("settlements"):
            raise ContractError("MISSING_OPENING", "Supply the book before the first fill or settlement")
        return current, at
    raw = payload["opening"]
    if not isinstance(raw, dict):
        raise ContractError("INVALID_OPENING", "Provide a dated opening book")
    start = parse_aware_datetime(raw.get("as_of"), "opening.as_of")
    if start > at:
        raise ContractError("INVALID_OPENING", "Opening book is later than the cutoff")
    initial, _ = _snapshot({"orders": [], "fills": [], "dispositions": [], **raw}, start)
    if initial["fills"]:
        raise ContractError("OPENING_FILL", "Use opening balances before the first reported fill")
    return initial, start


def qd_reconcile_book(payload: dict) -> dict:
    name = "qd_reconcile_book"
    try:
        stamp = parse_aware_datetime(payload["as_of"], "as_of")
        with localcontext() as context:
            context.prec = 320  # Accumulate every supported native amount without losing small legs.
            simulator, flat = _snapshot(payload["simulator"], stamp)
            local, _ = _snapshot(payload["local"], stamp)
            for table in TABLES:
                if digest(simulator[table]) != digest(local[table]):
                    raise ContractError("BOOK_MISMATCH", "Reconcile " + table)
            opening, start = _opening(payload, simulator, stamp)
            anchor, no_inventory = check_postings(payload, opening, simulator, start, stamp)
        return make_response(
            operation=name,
            status="ok",
            verified=True,
            flat=flat and no_inventory,
            opening_digest=anchor,
            opening_as_of=start.isoformat(),
            as_of=payload["as_of"],
            snapshot_digest=digest(dict(simulator, as_of=stamp.isoformat())),
            counts={k: len(v) for k, v in simulator.items()},
            next_owner="PM",
            artifact_locator=payload.get("artifact_locator"),
        )
    except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError, RecursionError) as exc:
        return make_response(
            operation=name,
            status="invalid",
            verified=False,
            blocked=True,
            next_owner="QD",
            first_exception=make_exception(getattr(exc, "code", "INVALID_SNAPSHOT"), str(exc)[:150]),
        )
