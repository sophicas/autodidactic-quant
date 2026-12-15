"""Current projection of a verified, append-only study journal."""

from __future__ import annotations

from copy import deepcopy
from decimal import localcontext

from scripts.core.contracts import ContractError, parse_aware_datetime as at
from scripts.core.scope import digest
from .evidence import reconcile, require
from .policy import new_state, stop

PARTITIONS = {"research", "paper", "protected"}
RELEASE_FIELDS = {
    "status",
    "counts",
    "verified",
    "net_pnl",
    "fresh_oos_rows",
    "mature_origins",
    "independent_units",
    "required_units",
    "complete",
    "verdict",
    "mean_delta",
    "precision_met",
    "interval",
}


class View:
    def __init__(self, journal):
        self.rows = journal.events
        self.seq = len(self.rows)
        self.desk = self.rows[0]["desk"]
        self.hold_ids, self.request_ids, self.actors, self.exposed = set(), set(), {}, set()
        self.paper = new_state()
        self.last_book = None  # Fills survive pauses, scope revisions and process restarts.
        self.book_origin = None
        for event in self.rows:
            action = event["action"]
            if event["desk"] != self.desk:
                raise ContractError("LOG_INTEGRITY", "Mixed custody records")
            if "hold_id" in event:
                self.hold_ids.add(event["hold_id"])
            if "request" in event:
                self.request_ids.add(event["request"]["request_id"])
                if action == "pause":
                    self.hold_ids.add(event["request"]["hold_id"])
            if action in {"create", "revise"}:
                self.scope, self.build = event["scope_record"], event["build"]
                self.grants, self.jobs, self.results = {}, {}, {}
            elif action == "grant":
                self.actors[event["actor"]] = event
                self.grants[event["actor"]] = event
            elif action == "revoke":
                self.grants.pop(event["actor"], None)
            elif action == "freeze":
                self.jobs[event["job"]] = event
            elif action == "compute":
                self.results[event["job"]] = event
                self.exposed.update(event.get("observations", []))
                if event["operation"] == "qd_reconcile_book" and event["result"].get("verified") is True:
                    if self.book_origin is None:
                        self.book_origin = (
                            event["result"].get("opening_digest"), event["result"].get("opening_as_of")
                        )
                    self.last_book = (
                        self.jobs[event["job"]]["payload"],
                        event["result"]["snapshot_digest"],
                    )
            if "paper" in event:
                self.paper = event["paper"]
        self.paper = deepcopy(self.paper)
        self.fingerprint = digest(self.scope)

    def grant(self, actor, now, *, permission=None, partition=None):
        grant = self.grants.get(actor)
        require(
            grant
            and at(grant["expires"]) > now
            and (permission is None or permission in grant["permissions"])
            and (partition is None or partition in grant["partitions"]),
            "DENIED",
        )
        return grant

    def job(self, key, now, actor=None):
        j = self.jobs.get(key)
        require(j and (actor is None or actor == j["actor"]), "DENIED")
        grant = self.grant(
            j["actor"], now, permission="compute:" + j["operation"], partition=j["partition"]
        )
        require(grant["seq"] == j["grant"] and at(j["expires"]) > now, "STALE_PERMISSION")
        if j["source"]:
            self.receipt(j["source"], now)
        return j

    def continuity_error(self, payload, result):
        """Keep a single economic opening and cumulative history through every phase."""
        if self.last_book is None:
            return None
        previous, _ = self.last_book
        snapshot, prior = payload["simulator"], previous["simulator"]
        if at(snapshot["as_of"]) < at(prior["as_of"]):
            return "BOOK_TIME_REVERSED"
        for table, key in (("dispositions", "order_id"), ("fills", "fill_id")):
            current = {row[key]: digest(row) for row in snapshot[table]}
            if any(current.get(row[key]) != digest(row) for row in prior[table]):
                return "BOOK_HISTORY_CHANGED"
        payments = {row["obligation_id"]: digest(row) for row in payload.get("settlements", [])}
        if any(payments.get(row["obligation_id"]) != digest(row) for row in previous.get("settlements", [])):
            return "BOOK_HISTORY_CHANGED"
        anchor, start = self.book_origin
        if not anchor or anchor != result["opening_digest"]:
            return "BOOK_OPENING_CHANGED"
        if "opening" in payload and (not start or at(start) != at(result["opening_as_of"])):
            return "BOOK_OPENING_CHANGED"
        if prior["orders"]:
            # A working order must remain visible or reach a terminal outcome,
            # even before the next formal reconcile decision.
            pending = {"pending": {}}
            try:
                with localcontext() as context:
                    context.prec = 120
                    reconcile(pending, prior)
                    reconcile(pending, snapshot)
            except ContractError as exc:
                return exc.code
        return None

    def receipt(self, key, now):
        job = self.job(key, now)
        event = self.results.get(key)
        require(
            event
            and event["result"]["dispatch"]["outcome"] == "review_required"
            and event["scope"] == self.fingerprint,
            "BLOCKED_EVIDENCE",
        )
        if job["operation"] == "qd_reconcile_book":
            require(
                self.last_book and event["result"]["snapshot_digest"] == self.last_book[1], "STALE_BOOK"
            )
        return {**job, "result": event["result"], "seq": event["seq"]}

    def evidence(self, decision, operation, now):
        entry = self.rows[self.paper["approvals"][decision] - 1]
        for key in entry["request"]["evidence"]:
            if self.jobs[key]["operation"] == operation:
                return self.receipt(key, now)
        raise ContractError("MISSING_EVIDENCE", "Referenced decision lacks required evidence")

    def current(self, now):
        if self.paper["expires"] and at(self.paper["expires"]) <= now:
            return False
        for action, seq in self.paper["approvals"].items():
            decision = self.rows[seq - 1]
            try:
                grant = self.grant(decision["actor"], now, permission="decide:" + action, partition="paper")
                if decision["grant"] != grant["seq"]:
                    return False
                for name in decision["request"]["evidence"]:
                    self.receipt(name, now)
            except ContractError:
                return False
        return True

    def ready(self, now):
        return (
            not self.paper["holds"]
            and set(self.paper["approvals"]) >= {"reconcile", "validate", "allocate", "clear"}
            and self.current(now)
        )

    def active(self, now):
        return (
            self.paper["phase"] == "active"
            and self.ready(now)
            and bool(self.paper["approvals"].keys() & {"start", "restart"})
        )

    def invalidate(self, reason):
        if self.paper["phase"] == "idle":
            self.paper.update(
                approvals={}, approved={}, expires=None, restrictions=[], floor=self.seq + 1, changed=reason
            )
        elif self.paper["phase"] != "retired":
            stop(self.paper, self.seq + 1, reason)

    def summary(self, now, *, private=True):
        data = dict(desk=self.desk, scope=self.fingerprint, revision=self.seq)
        if private:
            state = self.paper
            data.update(
                phase=state["phase"],
                active=self.active(now),
                parents=state["approvals"],
                holds=state["holds"],
                pending=list(state["pending"]),
                restrictions=state["restrictions"],
                expires=state["expires"],
                changed=state["changed"],
                permitted_orders=[k for k in state["approved"] if k not in state["used"]]
                if self.active(now)
                else [],
            )
        return data
