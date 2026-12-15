"""Joins between immutable paper evidence. Unmatched dimensions block a decision."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from scripts.core.contracts import ContractError, parse_aware_datetime as at, to_decimal as number
from scripts.core.scope import digest, identifier
from scripts.execution.postings import NO_DEFERRED_PRINCIPAL, WALLET


def require(condition, code="EVIDENCE_MISMATCH"):
    if not condition:
        raise ContractError(code, "Check the current authority, scope and evidence")


def wallet(row):
    return tuple(identifier(row[k], k) for k in WALLET)


def listing(row):
    return wallet(row) + (row.get("asset_class", row.get("market", "")).upper(), row["instrument"])


def totals(rows, field, key=listing):
    values = defaultdict(Decimal)
    for row in rows:
        values[key(row)] += number(row[field])
    return {k: v for k, v in values.items() if v}


def index(rows, key):
    result = {key(row): row for row in rows}
    require(len(result) == len(rows), "DUPLICATE_KEY")
    return result


def _balances(a, b):
    left, right = index(a, wallet), index(b, wallet)
    require(left.keys() == right.keys(), "CASH_SCOPE")
    for key in left:
        for field in (
            "settled_cash",
            "available_credit",
            "unavailable_collateral",
            "commitments",
            "reserve",
            "fees",
            "cash_floor",
        ):
            require(number(left[key].get(field, 0)) == number(right[key].get(field, 0)), "CASH_STATE")


def reconcile(paper, snapshot, *, closing=False):
    active = index(snapshot["orders"], lambda r: r["order_id"])
    terminal = index(snapshot["dispositions"], lambda r: r["order_id"])
    fills = defaultdict(list)
    for fill in snapshot["fills"]:
        fills[fill["order_id"]].append(fill)
    for oid, order in list(paper["pending"].items()):
        row = active.get(oid) or terminal.get(oid)
        require(row and listing(row) == listing(order), "PENDING_MISSING")
        all_fills = fills[oid]
        require(
            all(
                listing(r) == listing(order) and number(r["signed_qty"]) * number(order["request_qty"]) > 0
                for r in all_fills
            ),
            "FILL_MISMATCH",
        )
        filled = sum(number(r["signed_qty"]) for r in all_fills)
        original = number(order["request_qty"])
        require(number(row.get("request_qty", original)) == original, "ORDER_MISMATCH")
        if "settlement_date" in order and listing(order)[-2] not in NO_DEFERRED_PRINCIPAL:
            due = at(order["settlement_date"])
            require(
                all(value and at(value) == due for value in
                    (r.get("settlement_date", row.get("settlement_date")) for r in all_fills)),
                "SETTLEMENT_DATE",
            )
        require(abs(filled) <= abs(original), "OVERFILL")
        if oid in active:
            require(original - filled == number(row["remaining"]), "ORDER_MISMATCH")
        else:
            require((row["status"] == "filled") == (original == filled), "DISPOSITION_MISMATCH")
            if row["status"] == "rejected":
                require(not filled, "DISPOSITION_MISMATCH")
            del paper["pending"][oid]
    if closing:
        require(not paper["pending"] and not active, "WORK_OUTSTANDING")
    for oid, row in active.items():
        if oid not in paper["pending"]:
            filled = sum(number(f["signed_qty"]) for f in fills[oid])
            original = number(row["remaining"]) + filled
            require(number(row.get("request_qty", original)) == original, "ORDER_MISMATCH")
            paper["pending"][oid] = dict(row, request_qty=str(original))


def validate_market(scope, release, replay):
    request = replay["payload"]
    require(
        release["result"]["release_id"] == scope["release"] and release["payload"]["scope_record"] == scope,
        "STALE_RELEASE",
    )
    require(digest(release["payload"]["instruments"]) == digest(request["instruments"]), "STALE_TERMS")
    require(
        request["version"] == scope["build"] and replay["result"].get("complete") is True, "STALE_BUILD"
    )
    require(
        request["events"]
        and at(request["opening"]["timestamp"]) <= at(scope["as_of"])
        and all(at(e["timestamp"]) <= at(scope["as_of"]) for e in request["events"]),
        "FUTURE_REPLAY",
    )
    from .validation_checks import check_terms

    check_terms(scope, release, replay)
    last = replay["result"]["ending_state"]
    require(not any(last.get(k) for k in ("margin_calls", "gaps", "recalls")), "UNRESOLVED_REPLAY")


def allocate(scope, snapshot, instruments, funding, capacity, paper):
    data = funding["payload"]
    require(
        data.get("positions") and data.get("cash_balances") and capacity["payload"]["orders"],
        "EMPTY_PROPOSAL",
    )
    require(at(data["decision_time"]) == at(scope["as_of"]), "BOOK_TIME")
    _balances(snapshot["cash_balances"], data["cash_balances"])
    terms = {r["instrument"]: r for r in instruments}
    intents = funding["result"]["aggregated_intentions"]
    orders = capacity["payload"]["orders"]
    order_ids = index(orders, lambda r: identifier(r["order_id"], "order_id"))
    for row in orders + intents + snapshot["positions"] + snapshot["orders"]:
        full = listing(row)
        term = terms[row["instrument"]]
        require(
            full[-2] == term["market"]
            and row["venue"] == term["venue"]
            and row["currency"] == term["currency"]
            and full[-2] != "INDICES",
            "UNKNOWN_LISTING",
        )
        if "request_qty" in row:
            require(
                row["order_id"] not in paper["used"]
                and row["order_id"] not in paper["pending"]
                and number(row["request_qty"]) != 0
                and number(row.get("lot_size", 1)) == number(term.get("lot_size", 1)),
                "ORDER_NOT_ELIGIBLE",
            )
    require(totals(intents, "filled_qty") == totals(snapshot["positions"], "quantity"), "POSITION_STATE")
    require(totals(intents, "working_qty") == totals(snapshot["orders"], "remaining"), "ORDER_STATE")

    def bucket(row):
        return listing(row) + (
            row.get("window", "default"),
            at(row["settlement_date"]) if row.get("settlement_date") else None,
        )

    require(
        totals(intents, "additional_need", bucket) == totals(orders, "request_qty", bucket), "SIZE_MISMATCH"
    )
    for sign in (-1, 1):
        needs = [r for r in intents if number(r["additional_need"]) * sign > 0]
        actual = [r for r in orders if number(r["request_qty"]) * sign > 0]
        require(
            totals(needs, "additional_need", bucket) == totals(actual, "request_qty", bucket),
            "SIZE_MISMATCH",
        )
    # Require contract-specific cash flows for unsettled obligations before allocating.
    obligations = index(snapshot["obligations"], lambda r: r["obligation_id"])
    legs = index(
        [e for e in data.get("settlement_events", []) if e.get("obligation_id")],
        lambda e: e["obligation_id"],
    )
    require(legs.keys() == obligations.keys(), "OBLIGATION_STATE")
    for k, leg in legs.items():
        due = obligations[k]
        require(
            wallet(leg) == wallet(due)
            and number(leg["cash_delta"]) == number(due["amount"])
            and at(leg["settlement_date"]) == at(due["due_at"]),
            "OBLIGATION_STATE",
        )
    from .funding_checks import check_funding

    check_funding(scope, snapshot, instruments, funding, capacity, order_ids)
    return order_ids


def risk(scope, snapshot, funding, approved, paths, limits, shocks, exits, loss_limit, instruments):
    fund, path, stress = (j["payload"] for j in (funding, paths, shocks))
    require(
        number(path["capital_basis"]) == number(fund["nav"]) == number(stress["starting_equity"])
        and "ending_equity" in stress,
        "RISK_CAPITAL",
    )
    currency = fund.get("base_currency", "USD")
    require(
        currency == path.get("base_currency", path.get("currency", "USD")) == stress.get("currency", "USD"),
        "RISK_CURRENCY",
    )
    require(
        at(path["decision_time"]) == at(scope["as_of"]) == at(limits["payload"]["decision_time"]),
        "RISK_TIME",
    )
    _balances(snapshot["cash_balances"], path["cash_balances"])
    require(
        totals(snapshot["positions"], "quantity") == totals(path["positions"], "quantity"), "POSITION_STATE"
    )
    require(limits["result"].get("limits_met") is True and limits["payload"]["rules"], "LIMIT_BREACH")
    require(
        number(loss_limit) >= 0 and number(shocks["result"]["total_loss"]) <= number(loss_limit),
        "STRESS_BREACH",
    )
    require(paths["result"].get("blocked") is False, "RISK_PATH")
    fills = index(path["fills"], lambda f: f["event_id"])
    expected = {**approved, **index(snapshot["orders"], lambda r: r["order_id"])}
    require(expected.keys() == fills.keys(), "MISSING_ORDER_PATH")
    for oid, order in expected.items():
        row = fills[oid]
        require(
            listing(row) == listing(order)
            and row.get("status") in {"working", "pending_cancel"}
            and number(row["signed_qty"])
            == number(order["request_qty"] if oid in approved else order["remaining"])
            and row.get("window", "default") == order.get("window", "default")
            and row.get("settlement_date") == order.get("settlement_date"),
            "ORDER_PATH",
        )
    # Cover both opening and intended quantities. A fully offset target still has an exit path.
    size = defaultdict(Decimal)
    for row in snapshot["positions"]:
        size[listing(row)] += abs(number(row["quantity"]))
    for row in fills.values():
        size[listing(row)] += abs(number(row["signed_qty"]))
    covered = index(exits, lambda j: listing(j["binding"]))
    require({k for k, value in size.items() if value} == covered.keys(), "EXIT_SCOPE")
    for key, item in covered.items():
        require(
            number(item["payload"]["order_qty"]) >= size[key]
            and "deadline_sessions" in item["payload"]
            and number(item["result"]["remaining_at_deadline"]) == 0,
            "EXIT_CAPACITY",
        )

    from .risk_checks import check_risk

    require(scope.get("risk"), "MISSING_RISK_MANDATE")
    check_risk(
        scope,
        snapshot,
        funding,
        approved,
        paths,
        limits,
        shocks,
        exits,
        loss_limit,
        instruments,
        scope["risk"],
    )
