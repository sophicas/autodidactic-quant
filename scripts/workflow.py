"""Research Director (RD) research workflow boundary. All inputs here must be released metadata."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4

from scripts.core.scope import digest
from scripts.memory import read, store
from scripts.memory.__main__ import load_input
from scripts.memory.store import identifier, require


class Workflow:
    def __init__(self, path=None):
        path = path or os.environ.get("AQ_WORKFLOW")
        require(path and str(path) != "-", "Set AQ_WORKFLOW or pass --workflow with a private study profile")
        profile = load_input(path)
        fields = {"store", "scope", "study", "version", "topic", "actor", "role", "task"}
        require(isinstance(profile, dict) and set(profile) in (fields, fields | {"parents"}),
                "Expected study profile with store, scope, study, version, topic, actor, role, task and optional parents")
        for field in fields - {"store"}:
            identifier(profile[field])
        require(profile["role"] in store.ROLES, "Unknown workflow role")
        require(isinstance(profile["store"], str), "Invalid store path")
        self.path = Path(profile["store"])
        self.profile = profile
        self.scope = profile["scope"]
        self.parents = profile.get("parents", [])
        require(isinstance(self.parents, list) and len(self.parents) <= 64, "Invalid profile parents")
        for parent in self.parents:
            identifier(parent)

    def _snapshot(self, conn):
        p = self.profile
        state = read.resume(conn, self.scope, p["study"])
        guidance = read.recall(conn, self.scope, p["topic"], budget=4096)
        events = read.recall(conn, self.scope, p["topic"], layer="event", budget=4096)
        head = next((t for t in state["tasks"] if t["task"] == p["task"]), None)
        if head and "withdrawn_by" not in head:
            require(head["version"] == p["version"] and head["role"] == p["role"],
                    "Give a new revision or role a distinct task ID")
        for key in self.parents:
            parent = store.current(conn, self.scope, key)
            require(parent["kind"] == "event" or
                    (parent["kind"] in {"semantic", "procedural"} and store.accepted(conn, key)),
                    "A dependency must be an event or accepted lesson")
        # Parallel tasks have independent heads. Recheck the current task and
        # all controls and guidance at commit, without locking during calculations.
        token = digest([p, head, state["controls"], guidance])
        return dict(**state, head=head, token=token, guidance=guidance["matches"],
                    events=events["matches"], guidance_truncated=guidance["truncated"],
                    events_truncated=events["truncated"], paper_authority=False)

    def context(self):
        with store.connect(self.path) as conn, conn:
            conn.execute("BEGIN")
            return self._snapshot(conn)

    def begin(self):
        """Open a task once. A restart retrieves its current state without resetting it."""
        before = self.context()
        p = self.profile
        if before["head"]:
            require(not before["head"].get("withdrawn_by"), "Repair the withdrawn checkpoint first")
            return dict(saved=[], context=before)
        return self.record(dict(
            token=before["token"], id="start."+uuid4().hex, visibility="released",
            evidence=digest(p), outcome="opened", summary=f"{p['role']} opened {p['task']} for {p['topic']}.",
            parents=[], next="Check retrieved context and restrictions before work.",
            remaining="Consult the current study mandate.",
        ))

    def record(self, receipt, *, calculation=False):
        """Consume one released handoff. Commit its event, controls and head together."""
        fields = {"token", "id", "summary", "evidence", "outcome", "next", "remaining",
                  "parents", "visibility"}
        require(isinstance(receipt, dict) and fields <= receipt.keys() <=
                fields | {"hold", "exposure", "lesson", "repair"}, "Invalid workflow receipt fields")
        require(receipt["visibility"] == "released", "Unreleased workflow receipt")
        require(isinstance(receipt["parents"], list), "Missing receipt parents")
        p = self.profile
        common = {k: p[k] for k in ("study", "version", "role", "actor")}
        common.update(visibility="released", evidence=receipt["evidence"])
        key = identifier(receipt["id"])
        require(len(key) <= 108, "Use an event ID of at most 108 characters")
        with store.connect(self.path) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            current = self._snapshot(conn)
            require(current["token"] == receipt["token"], "Stale context. Retrieve again before handoff")
            head = current["head"] or {}
            if "withdrawn_by" in head:
                require(receipt.get("repair") == head["withdrawn_by"] and
                        (receipt["parents"] or self.parents), "Withdrawn task requires replacement evidence")
            else:
                require("repair" not in receipt, "No withdrawn task to repair")
            parents = [*self.parents, *head.get("parents", []), *receipt["parents"]]
            for parent in parents:
                identifier(parent)
            event = dict(common, id=key, kind="event", topic="calculation" if calculation else p["topic"],
                         summary=receipt["summary"], outcome=receipt["outcome"],
                         parents=list(dict.fromkeys(parents)))
            items = [event]
            for kind in ("hold", "exposure"):
                if kind in receipt:
                    items.append(dict(common, id=key+"."+kind, kind=kind, summary=receipt[kind]))
            if "lesson" in receipt:
                lesson = receipt["lesson"]
                require(isinstance(lesson, dict) and set(lesson) in (
                    {"summary","conditions","invalidate"},
                    {"summary","conditions","invalidate","check"}), "Invalid proposed lesson")
                items.append(dict(common, **lesson, id=key+".lesson", topic=p["topic"],
                                  kind="procedural" if "check" in lesson else "semantic", parents=[key]))
            items.append(dict(common, id=key+".head", kind="checkpoint", task=p["task"],
                              previous=head.get("id", head.get("previous")), parents=[key],
                              summary=receipt["summary"], next=receipt["next"],
                              remaining=receipt["remaining"]))
            for item in items:
                result = store.append_record(conn, self.scope, item)
                require(result["recorded"], "Reused receipt ID. Resume to verify the original commit")
            return dict(saved=[i["id"] for i in items], context=self._snapshot(conn))

    def calculate(self, operation, compute, receipt_out=None):
        before = self.context()
        require(not (before["head"] or {}).get("withdrawn_by"), "Repair the withdrawn checkpoint first")
        # Never serialize payloads, individual results, errors, paths or report HTML.
        # Every invocation is a distinct attempt, even for identical evidence.
        key = "op." + uuid4().hex
        try:
            result = compute()
        except Exception:
            self._attempt(before, key, operation, "invalid", key)
            raise
        dispatch = result["dispatch"]
        verdict = result.get("verdict") if operation == "final_report" else None
        saved = self._attempt(before, key, operation, dispatch["outcome"],
                              dispatch["evidence_digest"], verdict)
        if receipt_out is not None:
            # Keep evidence bytes and full report inputs independent of retrieval.
            receipt_out.update(saved=saved["saved"], controls=before["controls"],
                               guidance=before["guidance"], truncated=before["guidance_truncated"],
                               token=saved["context"]["token"], paper_authority=False)
        return result

    def _attempt(self, before, key, operation, outcome, evidence, verdict=None):
        head = before["head"] or {}
        # A report may carry a rejected verdict even though rendering succeeded.
        # Only the closed vocabulary is releasable, never free-form report text.
        reported = verdict in ("supported", "rejected", "inconclusive", "blocked", "unfinished", "declined")
        summary = (f"Report verdict {verdict}. Dispatch {outcome}. No authority granted."
                   if reported else f"{operation} calculation returned {outcome}. No authority granted.")
        return self.record(dict(
            id=key, token=before["token"], visibility="released", evidence=evidence,
            summary=summary, outcome=verdict if reported else outcome, parents=[],
            next="Review the calculation before handoff." if outcome == "review_required"
                 else "Stop the affected route and review the blocker.",
            remaining=head.get("remaining", "Consult the current study mandate."),
        ), calculation=not reported)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow", help="External study profile, defaults to AQ_WORKFLOW")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("begin")
    commands.add_parser("context")
    commands.add_parser("record").add_argument("--input", required=True)
    args = parser.parse_args(argv)
    try:
        workflow = Workflow(args.workflow)
        if args.action == "record":
            result = workflow.record(load_input(args.input))
        elif args.action == "begin":
            result = workflow.begin()
        else:
            result = workflow.context()
        print(json.dumps(result, allow_nan=False))
        return 0
    except (ValueError, OSError, TypeError, sqlite3.Error) as exc:
        print(json.dumps(dict(error=str(exc), blocked=True, paper_authority=False)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
