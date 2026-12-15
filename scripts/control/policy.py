"""The only paper transitions. There is deliberately no broker or live side effect."""

from __future__ import annotations

from scripts.core.contracts import parse_aware_datetime as at
from scripts.core.scope import identifier
from .evidence import allocate, reconcile, require, risk, validate_market

ROLES = {
    "reconcile": {"QD"},
    "validate": {"MV"},
    "allocate": {"PM"},
    "clear": {"RM"},
    "start": {"PM"},
    "instruct": {"QD"},
    "pause": {"QD", "RM"},
    "resolve": {"QD", "RM"},
    "restart": {"PM"},
    "retire": {"PM"},
    "close": {"QD"},
}
FIELDS = {
    "reconcile": {"repair"},
    "validate": {"claim"},
    "allocate": set(),
    "clear": {"expires", "restrictions", "loss_limit"},
    "pause": {"hold_id"},
    "resolve": {"hold_id"},
    "start": set(),
    "restart": set(),
    "instruct": {"order_id"},
    "retire": set(),
    "close": set(),
}
REQUIRED = {
    "reconcile": ["qd_reconcile_book"],
    "validate": ["de_instrument_release", "mv_market_check", "qr_paired_periods"],
    "allocate": ["pm_funding", "pm_capacity"],
    "clear": ["rm_limits", "rm_paths", "rm_exit_capacity", "rm_shocks"],
    "close": ["qd_reconcile_book"],
}


def new_state():
    return dict(
        phase="idle",
        approvals={},
        holds={},
        pending={},
        used=[],
        approved={},
        floor=0,
        expires=None,
        restrictions=[],
        changed=None,
    )


def stop(paper, seq, reason):
    if paper["phase"] not in ("retired", "retiring"):
        paper["phase"] = "paused"
    paper.update(approvals={}, approved={}, expires=None, restrictions=[], floor=seq, changed=reason)


def decide(view, actor, role, request, now):
    action, seq = request["action"], view.seq + 1
    state, scope = view.paper, view.scope
    approvals = state["approvals"]
    require(role in ROLES.get(action, set()), "DENIED")
    identifier(request["reason"], "reason")
    require(state["phase"] != "retired", "RETIRED")
    if action != "pause":
        require(request["parents"] == approvals, "STALE_DECISIONS")
    if action == "pause":
        hold = identifier(request["hold_id"], "hold")
        require(hold not in view.hold_ids and not hold.startswith("desk-"), "DUPLICATE_HOLD")
        state["holds"][hold] = dict(owner=actor, role=role, opened=seq)
        stop(state, seq, "hold")
        return
    evidence = request["evidence"]
    require(isinstance(evidence, list) and len(set(evidence)) == len(evidence), "INVALID_EVIDENCE")
    items = [view.receipt(key, now) for key in evidence]
    ops = [j["operation"] for j in items]
    required = REQUIRED.get(action, [])
    require(
        set(ops) == set(required) and all(ops.count(k) == 1 for k in required if k != "rm_exit_capacity"),
        "MISSING_EVIDENCE",
    )
    for item in items:
        if item["operation"] not in ("de_instrument_release", "mv_market_check", "qr_paired_periods"):
            require(item["seq"] > state["floor"], "OLD_EVIDENCE")
        if item["operation"] != "de_instrument_release":
            require(item["actor"] == actor, "EVIDENCE_OWNER")
    current = {j["operation"]: j for j in items}
    if action == "retire":
        require(state["phase"] != "retiring", "RETIRING")
        stop(state, seq, "retire")
        state["phase"] = "retiring"
        return
    if action == "close":
        require(state["phase"] == "retiring" and not state["holds"], "OPEN_ITEMS")
        result = current["qd_reconcile_book"]
        require(result["result"].get("flat") is True, "OPEN_ITEMS")
        require(at(result["payload"]["as_of"]) == at(scope["as_of"]), "STALE_BOOK")
        reconcile(state, result["payload"]["simulator"], closing=True)
        state["phase"] = "retired"
        return
    if action == "instruct":
        require(view.active(now), "NO_PAPER_AUTHORITY")
        oid = identifier(request["order_id"], "order")
        require(oid in state["approved"] and oid not in state["used"], "UNAPPROVED_ORDER")
        state["pending"][oid] = state["approved"][oid]
        state["used"].append(oid)
        return
    require(state["phase"] != "active", "PAUSE_FIRST")
    if action == "reconcile":
        job = current["qd_reconcile_book"]
        require(
            job["result"].get("verified") is True and at(job["payload"]["as_of"]) == at(scope["as_of"]),
            "STALE_BOOK",
        )
        if state["phase"] == "paused" or state["holds"]:
            identifier(request["repair"], "repair record")
        reconcile(state, job["payload"]["simulator"])
        state.update(approvals={"reconcile": seq}, approved={}, expires=None, restrictions=[])
        return
    require("reconcile" in approvals, "MISSING_RECONCILIATION")
    if action == "validate":
        from .validation_checks import check_support

        comparison = current["qr_paired_periods"]
        check = current["mv_market_check"]
        require(check["result"].get("verified") is True, "UNSUPPORTED_CLAIM")
        source = view.receipt(check["source"], now)
        require(
            comparison["source"] == check["source"]
            and check["partition"] == "protected"
            and comparison["partition"] == "protected",
            "UNLINKED_COMPARISON",
        )
        require(source["source"] == current["de_instrument_release"]["job"], "STALE_RELEASE")
        validate_market(scope, current["de_instrument_release"], source)
        check_support(scope, request["claim"], current["de_instrument_release"], source, comparison)
        state.update(
            approvals={"reconcile": approvals["reconcile"], "validate": seq},
            approved={},
            expires=None,
            restrictions=[],
        )
        return
    require("validate" in approvals, "MISSING_VALIDATION")
    if action == "resolve":
        hold = identifier(request["hold_id"], "hold")
        require(hold in state["holds"] and state["holds"][hold]["owner"] == actor, "NOT_HOLD_OWNER")
        del state["holds"][hold]
        return
    require(not state["holds"] and state["phase"] != "retiring", "OPEN_ITEMS")
    snapshot = view.evidence("reconcile", "qd_reconcile_book", now)["payload"]["simulator"]
    if action == "allocate":
        funding, capacity = current["pm_funding"], current["pm_capacity"]
        require(
            funding["result"].get("funding_ok") is True and capacity["result"].get("capacity_ok") is True,
            "UNFUNDED",
        )
        release = view.evidence("validate", "de_instrument_release", now)
        history = set(release["result"].get("historical_only", []))
        require(
            not any(r["instrument"] in history for r in capacity["payload"]["orders"]), "HISTORICAL_ONLY"
        )
        eligible = set(scope["evaluation"]["instruments"])
        require(
            all(row["instrument"] in eligible for row in capacity["payload"]["orders"]),
            "UNSUPPORTED_INSTRUMENT",
        )
        instruments = release["payload"]["instruments"]
        state["approved"] = allocate(scope, snapshot, instruments, funding, capacity, state)
        approvals.pop("clear", None)
        approvals["allocate"] = seq
        state.update(expires=None, restrictions=[])
        return
    require("allocate" in approvals, "MISSING_ALLOCATION")
    if action == "clear":
        require(at(request["expires"]) > now, "EXPIRED")
        restrictions = request["restrictions"]
        require(
            isinstance(restrictions, list) and all(identifier(v, "restriction") for v in restrictions),
            "RESTRICTIONS",
        )
        risk(
            scope,
            snapshot,
            view.evidence("allocate", "pm_funding", now),
            state["approved"],
            current["rm_paths"],
            current["rm_limits"],
            current["rm_shocks"],
            [j for j in items if j["operation"] == "rm_exit_capacity"],
            request["loss_limit"],
            view.evidence("validate", "de_instrument_release", now)["payload"]["instruments"],
        )
        state.update(restrictions=restrictions, expires=request["expires"])
        approvals["clear"] = seq
        return
    require(
        (action == "start" and state["phase"] == "idle")
        or (action == "restart" and state["phase"] == "paused"),
        "WRONG_PHASE",
    )
    require(view.ready(now), "NO_CLEARANCE")
    approvals[action] = seq
    state.update(phase="active", changed=None)
