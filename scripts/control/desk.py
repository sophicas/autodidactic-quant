"""Custodian-only offline desk. Workers exchange opaque, signed envelopes."""

from __future__ import annotations

import json
import secrets
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from scripts.core.contracts import ContractError, VALID_ROLES, parse_aware_datetime as at
from scripts.core.dispatch import check_payload, compact, lookup, outcome
from scripts.core.scope import canonical, check_scope, digest, identifier
from .custody import isolated_run, source_image, transaction
from .evidence import require
from .keys import check_identity, identity, seal, storage_key, unseal
from .policy import FIELDS, REQUIRED, ROLES, decide
from .view import PARTITIONS, RELEASE_FIELDS, View

BASE = {"desk", "scope", "revision", "request_id", "action"}
PROTECTED = {"market_replay", "mv_market_check", "sample_audit", "qr_paired_periods"}
PAPER = {op for checks in REQUIRED.values() for op in checks} - {
    "mv_market_check",
    "de_instrument_release",
    "qr_paired_periods",
}


def utc():
    return datetime.now(timezone.utc)


def _options(scope):
    return dict(markets=scope["markets"], horizon=scope["horizon"], version=1)


def _can_compute(operation, role, scope):
    # Only a custodian can deliver protected replay statistics to the independent reviewer.
    return lookup(
        operation,
        role=None if role == "MV" and operation in {"market_replay", "qr_paired_periods"} else role,
        **_options(scope),
    )


def _append(journal, view, now, action, **values):
    return journal.append(
        action=action, time=now.isoformat(), desk=view.desk, scope=view.fingerprint, **values
    )


def _ids(values):
    require(isinstance(values, list) and len(set(values)) == len(values), "REPEATED_ID")
    return [identifier(x, "observation") for x in values]


class Desk:
    """Construct only in the trusted operator process. There is no implicit default desk."""

    def __init__(self, directory, key: str):
        self.directory, self._key = Path(directory), key
        self._box, self.public = storage_key(key), identity(key)

    @classmethod
    def create(cls, directory, key, scope_record):
        now = utc()
        fingerprint = check_scope(scope_record)
        require(at(scope_record["as_of"]) <= now, "FUTURE_SCOPE")
        desk = cls(directory, key)
        with transaction(directory, desk._box, create=True) as journal:
            journal.append(
                action="create",
                desk=secrets.token_hex(16),
                time=now.isoformat(),
                scope=fingerprint,
                scope_record=scope_record,
                build=source_image()[1],
                issuer=desk.public,
            )
        return desk

    @contextmanager
    def _lock(self):
        with transaction(self.directory, self._box) as journal:
            view, now = View(journal), utc()
            require(journal.events[0]["issuer"] == self.public, "DENIED")
            require(at(journal.events[-1]["time"]) <= now, "CLOCK_ROLLBACK")
            if not view.current(now):
                view.invalidate("expired authority")
                _append(journal, view, now, "expired", paper=view.paper)
                view = View(journal)
            yield journal, view, now

    def status(self):
        with self._lock() as (journal, v, now):
            if v.build != source_image()[1] and v.paper["approvals"]:
                v.invalidate("source changed")
                _append(journal, v, now, "build_changed", paper=v.paper)
                v = View(journal)
            return dict(v.summary(now), public=self.public, calculator_build=v.build)

    def audit(self):
        """Return custody metadata only, never frozen payloads or protected results."""
        with self._lock() as (journal, v, now):
            keys = (
                "version",
                "seq",
                "time",
                "desk",
                "action",
                "scope",
                "actor",
                "role",
                "grant",
                "reason",
                "request",
                "job",
                "input_digest",
                "result_digest",
                "operation",
                "previous",
                "partition",
                "build",
                "scope_record",
                "signature_digest",
                "decision",
                "exposure_count",
                "recipient",
                "hold_id",
            )
            return {
                "head": journal.previous,
                "entries": [{k: r[k] for k in keys if k in r} for r in v.rows],
            }

    def grant(self, actor, role, public, permissions, partitions, expires):
        identifier(actor, "actor")
        check_identity(public)
        require(
            role in VALID_ROLES - {"shared"}
            and public != self.public
            and isinstance(permissions, list)
            and permissions
            and isinstance(partitions, list)
            and partitions
            and set(partitions) <= PARTITIONS,
            "INVALID_GRANT",
        )
        require("protected" not in partitions or role == "MV", "DENIED")
        with self._lock() as (journal, v, now):
            require(at(expires) > now and actor not in v.grants, "INVALID_GRANT")
            for prior in v.actors.values():
                if prior["actor"] == actor:
                    require(prior["role"] == role and prior["public"] == public, "ROLE_CONFLICT")
                else:
                    require(
                        prior["public"][:64] != public[:64] and prior["public"][64:] != public[64:],
                        "ROLE_CONFLICT",
                    )
            for permission in permissions:
                kind, _, op = permission.partition(":")
                if kind == "decide":
                    require(role in ROLES.get(op, set()) and "paper" in partitions, "DENIED")
                else:
                    require(
                        kind == "compute"
                        and permission == "compute:" + _can_compute(op, role, v.scope)["name"],
                        "DENIED",
                    )
            record = _append(
                journal,
                v,
                now,
                "grant",
                actor=actor,
                role=role,
                public=public,
                permissions=permissions,
                partitions=partitions,
                expires=expires,
            )
            return dict(desk=v.desk, scope=v.fingerprint, revision=record["seq"], issuer=self.public)

    def revoke(self, actor, reason):
        identifier(reason, "reason")
        with self._lock() as (journal, v, now):
            require(actor in v.grants, "DENIED")
            v.invalidate("grant withdrawn")
            _append(journal, v, now, "revoke", actor=actor, reason=reason, paper=v.paper)

    def revise(self, scope_record, reason):
        identifier(reason, "reason")
        fingerprint = check_scope(scope_record)
        with self._lock() as (journal, v, now):
            require(
                scope_record["study"] == v.scope["study"]
                and at(scope_record["as_of"]) <= now
                and v.paper["phase"] != "retired",
                "INVALID_REVISION",
            )
            require(not any(row["scope"] == fingerprint for row in v.rows), "REPEATED_SCOPE")
            v.invalidate("scope changed")
            journal.append(
                action="revise",
                desk=v.desk,
                scope=fingerprint,
                time=now.isoformat(),
                scope_record=scope_record,
                previous_scope=v.fingerprint,
                build=source_image()[1],
                reason=reason,
                paper=v.paper,
            )

    def freeze(
        self,
        job,
        actor,
        operation,
        partition,
        expires,
        *,
        payload=None,
        source=None,
        binding=None,
        release_fields=None,
        observation_ids=None,
    ):
        """Freeze operator-owned JSON. No worker supplies inputs or output paths at evaluation time."""
        identifier(job, "job")
        with self._lock() as (journal, v, now):
            grant = v.grant(actor, now, permission="compute:" + operation, partition=partition)
            entry = _can_compute(operation, grant["role"], v.scope)
            require(now < at(expires) <= at(grant["expires"]), "INVALID_EXPIRY")
            require(job not in v.jobs and v.build == source_image()[1], "DUPLICATE_OR_STALE_JOB")
            require(
                not (operation in PAPER and (partition != "paper" or entry["role"] != grant["role"])),
                "PARTITION",
            )
            if operation == "de_instrument_release":
                require(grant["role"] == "DE" and payload["scope_record"] == v.scope, "STALE_RELEASE")
            if partition == "protected":
                require(
                    grant["role"] == "MV"
                    and operation in PROTECTED
                    and isinstance(release_fields, list)
                    and release_fields
                    and set(release_fields) <= RELEASE_FIELDS,
                    "DENIED",
                )
            elif operation == "market_replay":
                require(grant["role"] == "QD", "DENIED")
            linked = operation == "mv_market_check" or (
                operation == "qr_paired_periods" and partition == "protected"
            )
            if linked:
                require(grant["role"] == "MV" and observation_ids is None, "ORIGINAL_REQUIRED")
                original = v.receipt(source, now)
                require(
                    original["operation"] == "market_replay" and partition == original["partition"],
                    "PARTITION",
                )
                if partition == "protected":
                    require(original["actor"] == actor, "DENIED")
                if operation == "mv_market_check":
                    require(payload is None, "ORIGINAL_REQUIRED")
                    payload = dict(request=original["payload"], candidate=original["result"])
            elif (operation == "market_replay" and partition == "protected") or (
                operation == "qd_reconcile_book" and isinstance(payload, dict)
                and ("instruments" in payload or set(v.scope["markets"]) & {"FX", "CRYPTO_SPOT"})
            ):
                if operation == "qd_reconcile_book":
                    require(source and "instruments" in payload, "MISSING_RELEASE")
                release = v.receipt(source, now)
                require(
                    release["operation"] == "de_instrument_release"
                    and release["role"] == "DE"
                    and release["result"]["release_id"] == v.scope["release"]
                    and release["payload"]["scope_record"] == v.scope
                    and digest(release["payload"]["instruments"]) == digest(payload["instruments"]),
                    "STALE_RELEASE",
                )
            else:
                require(source is None, "INVALID_SOURCE")
                require(operation != "qr_paired_periods" or grant["role"] == "QR", "DENIED")
            if operation == "market_replay" and partition == "protected":
                plan = v.scope.get("evaluation")
                require(
                    plan
                    and plan.get("rule")
                    and plan.get("calendar_digest")
                    and plan.get("baseline_digest")
                    and plan.get("instruments")
                    and plan.get("costs") == "replay_net",
                    "MISSING_MANDATE",
                )
                require(
                    all(at(row["timestamp"]) <= at(v.scope["as_of"]) for row in payload["events"]),
                    "FUTURE_REPLAY",
                )
            require(
                isinstance(payload, dict)
                and not set(payload)
                & {
                    "artifact_locator",
                    "input",
                    "output",
                    "path",
                    "authorized",
                    "access_verified",
                    "allowed_partitions",
                    "allowed_fields",
                },
                "CUSTODY_ONLY",
            )
            require(set(payload) <= set(entry["input_fields"]) | {"input_version"}, "UNDECLARED_INPUT")
            if operation == "market_replay":
                require(
                    payload.get("version") == v.scope["build"]
                    and not set(payload) & {"checkpoint", "checkpoint_digest", "stop_after"}
                    and payload.get("final", True) is True,
                    "ORIGINAL_REQUIRED",
                )
            check_payload(entry, payload, **_options(v.scope))
            if operation == "rm_exit_capacity":
                require(isinstance(binding, dict) and binding, "EXIT_SCOPE")
            else:
                require(binding is None, "UNEXPECTED_BINDING")
            payload = {k: value for k, value in payload.items() if k != "input_version"}
            observations = [] if observation_ids is None else [digest(x) for x in _ids(observation_ids)]
            if linked:
                observations = original["observations"]
            if operation == "market_replay":
                events = [row["event_id"] for row in payload["events"]]
                if partition == "protected":
                    # DE supplies stable economic keys. Selection and the benchmark are pinned in scope.
                    selected = set(observation_ids or [])
                    require(
                        observations
                        and events
                        and observation_ids[-1] == events[-1]
                        and observation_ids == [e for e in events if e in selected],
                        "OBSERVATION_HISTORY",
                    )
                    require(not v.exposed.intersection(digest(e) for e in events), "EXPOSED_COHORT")
                else:
                    # Development access spends every event, even if the caller supplies no cohort.
                    observations = list(dict.fromkeys(observations + [digest(x) for x in events]))
            if operation == "qr_paired_periods":
                cells = [digest(row["id"]) for row in payload["calendar"]]
                if partition == "protected":
                    require(cells == observations and observations, "OBSERVATION_HISTORY")
                    plan = v.scope.get("evaluation", {})
                    require(
                        digest(payload["calendar"]) == plan.get("calendar_digest")
                        and digest(payload["baseline"]) == plan.get("baseline_digest")
                        and plan.get("rule")
                        == {
                            k: value
                            for k, value in payload.items()
                            if k not in ("calendar", "candidate", "baseline", "horizon")
                        },
                        "FROZEN_COMPARISON",
                    )
                else:
                    observations = list(dict.fromkeys(observations + cells))
            if operation == "sample_audit" and partition == "protected":
                require(
                    observations
                    and len(observations) == payload["raw_rows"]
                    and not set(payload) & {"seen_in_selection", "prior_exposure_rows", "evidence_use"},
                    "OBSERVATION_HISTORY",
                )
            obj = dict(
                job=job,
                operation=operation,
                partition=partition,
                actor=actor,
                grant=grant["seq"],
                expires=expires,
                payload=payload,
                source=source,
                binding=binding,
                release_fields=release_fields,
                observations=observations,
                role=grant["role"],
            )
            record = _append(journal, v, now, "freeze", input_digest=digest(obj), **obj)
            return {
                "job": job,
                "scope": v.fingerprint,
                "input_digest": record["input_digest"],
                "revision": record["seq"],
            }

    def _authenticate(self, v, envelope, now):
        key = envelope.get("sender")
        actors = [k for k, g in v.grants.items() if g["public"] == key]
        require(len(actors) == 1, "DENIED")
        actor = actors[0]
        grant = v.grant(actor, now)
        cmd = unseal(self._key, grant["public"], envelope)
        action = cmd["action"]
        if action in ROLES:
            v.grant(actor, now, permission="decide:" + action, partition="paper")
            extras = {"reason", "evidence", "parents"} | FIELDS[action]
        else:
            require(action in {"read", "compute", "inspect"}, "DENIED")
            extras = set() if action == "inspect" else {"job"}
        require(
            set(cmd) == BASE | extras and cmd["desk"] == v.desk and cmd["scope"] == v.fingerprint,
            "WRONG_SCOPE",
        )
        require(identifier(cmd["request_id"], "request") not in v.request_ids, "DUPLICATE_REQUEST")
        require(
            type(cmd["revision"]) is int
            and 0 <= cmd["revision"] <= v.seq
            and (action in {"pause", "inspect"} or cmd["revision"] == v.seq),
            "STALE_REQUEST",
        )
        if action not in {"pause", "retire"}:
            require(v.build == source_image()[1], "BUILD_CHANGED")
        return grant, cmd

    def _calculate(self, view, job):
        payload = job["payload"]
        protected_audit = job["partition"] == "protected" and job["operation"] == "sample_audit"
        if protected_audit:
            # Previously exposed observation IDs stay spent even after a new release.
            prior = len(view.exposed.intersection(job["observations"]))
            payload = dict(payload, prior_exposure_rows=prior, evidence_use="development")
        task = dict(name=job["operation"], payload=payload, **_options(view.scope))
        result = isolated_run(self.directory, view.build, task)
        if protected_audit:
            result.update(evidence_use="protected_oos", fresh_oos_rows=result.get("usable_rows", 0))
            result["counts"]["fresh_oos_rows"] = result["fresh_oos_rows"]
            result["dispatch"] = outcome(result)
        return result

    def handle(self, envelope):
        """Submit one signed command. Calculations run outside the decision lock, then recheck."""
        try:
            return self._submit(json.loads(canonical(envelope)))
        except ContractError:
            raise
        except (TypeError, ValueError, KeyError, AttributeError, ArithmeticError, RecursionError) as exc:
            raise ContractError("INVALID_COMMAND", "Malformed request or incomplete evidence") from exc

    def _submit(self, envelope):
        result = None
        with self._lock() as (journal, v, now):
            actor, cmd = self._authenticate(v, envelope, now)
            if cmd["action"] == "compute":
                job = v.job(cmd["job"], now, actor["actor"])
                require(job["job"] not in v.results, "USE_READ")
                if job["operation"] == "market_replay" and job["partition"] == "protected":
                    require(
                        not v.exposed.intersection(digest(e["event_id"]) for e in job["payload"]["events"]),
                        "EXPOSED_COHORT",
                    )
            else:
                return self._commit(journal, v, now, actor, cmd, envelope, None)
        result = self._calculate(v, job)
        with self._lock() as (journal, current, now):
            actor, cmd = self._authenticate(current, envelope, now)
            return self._commit(journal, current, now, actor, cmd, envelope, result)

    def _commit(self, journal, v, now, grant, cmd, envelope, result):
        actor, role, action = grant["actor"], grant["role"], cmd["action"]
        record = dict(
            actor=actor,
            role=role,
            grant=grant["seq"],
            request=cmd,
            signature_digest=digest(envelope),
            envelope=envelope,
        )
        reply = {"request_id": cmd["request_id"], "action": action}
        if action in {"read", "compute"}:
            key = cmd["job"]
            job = v.job(key, now, actor)
            if action == "read":
                require(key in v.results, "NOT_COMPUTED")
                result = v.results[key]["result"]
            else:
                require(key not in v.results and result is not None, "USE_READ")
                if job["operation"] == "qd_reconcile_book" and result.get("verified") is True:
                    problem = v.continuity_error(job["payload"], result)
                    if problem:
                        result.pop("snapshot_digest", None)
                        result.update(
                            status="invalid",
                            verified=False,
                            blocked=True,
                            flat=False,
                            next_owner="QD",
                            first_exception={
                                "code": problem,
                                "message": "Reconcile the fixed opening book, orders, fills and settlements",
                            },
                        )
                        result["dispatch"] = outcome(result)
                touched = job["observations"]
                if job["operation"] == "market_replay":
                    # Paired endpoints may omit intermediate events used to form those outcomes.
                    touched = list(
                        dict.fromkeys(touched + [digest(e["event_id"]) for e in job["payload"]["events"]])
                    )
                record.update(result=result, observations=touched)
            partition = job["partition"]
            record.update(
                job=key,
                operation=job["operation"],
                partition=partition,
                recipient=actor,
                input_digest=job["input_digest"],
                result_digest=digest(result),
                exposure_count=len(record.get("observations", job["observations"])),
            )
            if partition == "protected":
                # Counts and selected scalar fields only. Never emit raw exceptions or checkpoints.
                released = {k: result[k] for k in job["release_fields"] if k in result}
            else:
                released = compact(result)
            reply.update(job=key, result=released)
            blocked = result["dispatch"]["outcome"] == "blocked"
            adverse = blocked and partition == "paper" and job["operation"] in PAPER | {"rm_watch"}
            if action == "compute" and job["operation"] == "qd_reconcile_book" and result.get("verified"):
                # A changed snapshot cannot silently keep an old allocation in force.
                if v.paper["approvals"] and v.last_book and result["snapshot_digest"] != v.last_book[1]:
                    v.invalidate("book changed")
                    v.paper["floor"] = v.seq
                    record["paper"] = v.paper
            if action == "compute" and (result.get("pause_all_dependents") or adverse):
                if v.paper["phase"] in {"active", "paused"} and role in {"QD", "RM"}:
                    hold = "desk-" + str(v.seq + 1)
                    v.paper["holds"][hold] = dict(owner=actor, role=role, opened=v.seq + 1)
                    record["hold_id"] = hold
                v.invalidate("adverse evidence")
                record["paper"] = v.paper
        elif action != "inspect":
            decide(v, actor, role, cmd, now)
            record.update(reason=cmd["reason"], paper=v.paper, decision=v.paper["phase"])
        _append(journal, v, now, action, **record)
        view = View(journal)
        reply.update(
            view.summary(now, private="paper" in grant["partitions"] and role in {"MV", "QD", "PM", "RM"})
        )
        return seal(self._key, grant["public"], reply)
