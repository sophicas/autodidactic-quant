"""Research Director (RD) and Research Analyst (RA) operations."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import re
from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_response,
    parse_aware_datetime,
    to_decimal,
    to_utc_micros,
)
from scripts.research._helpers import (
    check_payload,
    fail_response,
    intervals_overlap,
    parse_half_open,
    require_int,
    require_list,
    require_str,
)


def _schedule_jobs(jobs: list[dict[str, Any]], workers: int, review_dur: Decimal) -> tuple[Decimal, Decimal]:
    """Compute (elapsed_minutes, resource_demand) for a DAG of jobs on fixed workers."""
    by_id: dict[str, tuple[Decimal, list[str]]] = {}
    for j in jobs:
        jid = require_str(j, "id")
        if jid in by_id:
            raise ContractError("DUPLICATE_JOB_ID", f"Duplicate job id: {jid}")
        dur = to_decimal(j.get("duration"), f"jobs[{jid}].duration")
        if dur < 0:
            raise ContractError("NEGATIVE_DURATION", f"Job '{jid}' duration must be >= 0")
        deps = j.get("depends_on", [])
        if not isinstance(deps, list) or any(not isinstance(d, str) for d in deps):
            raise ContractError("INVALID_DEPS", f"Job '{jid}' depends_on must be a list")
        by_id[jid] = (dur, deps)

    remaining = dict(by_id)
    done_end: dict[str, Decimal] = {}
    worker_free = [Decimal(0)] * min(workers, len(jobs))
    while remaining:
        ready = [jid for jid, (_, deps) in remaining.items() if all(d in done_end for d in deps)]
        if not ready:
            raise ContractError("CYCLIC_OR_MISSING_DEP", "Job dependencies contain a cycle or missing job")
        ready.sort(key=lambda jid: (max((done_end[d] for d in remaining[jid][1]), default=Decimal(0)), jid))
        jid = ready[0]
        dur, deps = remaining.pop(jid)
        dep_ready = max((done_end[d] for d in deps), default=Decimal(0))
        worker_free.sort()
        start = max(worker_free[0], dep_ready)
        end = start + dur
        worker_free[0] = end
        done_end[jid] = end

    makespan = max(done_end.values(), default=Decimal(0))
    demand = sum((dur for dur, _ in by_id.values()), Decimal(0)) + review_dur
    return makespan + review_dur, demand


def _budget_amount(value: Any, field: str) -> Decimal:
    amount = to_decimal(value, field)
    if amount < 0:
        raise ContractError("NEGATIVE_BUDGET", f"{field} cannot be negative")
    return amount


def rd_budget(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate budget capacity, candidate/attempt counts, and worker-constrained schedule."""
    op = "rd_budget"
    try:
        p = check_payload(payload, ("limits", "ledger_revision"))
        limits = p["limits"]
        if not isinstance(limits, dict) or not limits:
            raise ContractError("INVALID_LIMITS", "Field 'limits' must be a non-empty object")
        rev = require_int(p["ledger_revision"], "ledger_revision", min_val=0)
        if "expected_revision" in p and require_int(p["expected_revision"], "expected_revision", min_val=0) != rev:
            return fail_response(op, "invalid", "CONFLICTING_REVISION", "Ledger revision mismatch", next_owner="RD")

        spent, reserve = p.get("spent", {}), p.get("reserve", {})
        commitments, attempts = p.get("commitments", []), p.get("attempts", [])
        prop, conversions = p.get("proposal", {}), p.get("conversions", {})
        if not all(isinstance(obj, dict) for obj in (spent, reserve, prop, conversions)):
            raise ContractError("INVALID_TYPES", "Expected budget objects")
        if any(not isinstance(resource, str) or not resource.strip() or not isinstance(spec, dict)
               for resource, spec in limits.items()):
            raise ContractError("INVALID_LIMITS", "Each resource needs a named limit and unit")
        if set(spent) - set(limits) or set(reserve) - set(limits):
            raise ContractError("UNKNOWN_RESOURCE", "Every charge and reserve needs a matching resource limit")
        for rows in (commitments, attempts, prop.get("jobs", [])):
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ContractError("INVALID_TYPES", "Commitments, attempts and jobs must be lists of records")

        seen_charges: set[str] = set()
        committed_by_res: dict[str, Decimal] = {}
        paid_by_res: dict[str, Decimal] = {}
        for c in commitments:
            cid = require_str(c, "id")
            if cid in seen_charges:
                return fail_response(op, "invalid", "DUPLICATE_CHARGE", f"Duplicate commitment id '{cid}'", next_owner="RD")
            seen_charges.add(cid)
            status = c.get("status", "unspent")
            if status not in ("unspent", "spent", "cancelled"):
                raise ContractError("INVALID_COMMITMENT", "Unrecognised commitment status")
            res = require_str(c, "resource")
            if res not in limits:
                raise ContractError("UNKNOWN_RESOURCE", "Commitment has no matching resource limit")
            if "unit" in c and c["unit"] != limits[res].get("unit"):
                raise ContractError("UNIT_MISMATCH", "Record commitments in the resource unit")
            amt = _budget_amount(c.get("amount"), f"commitments[{cid}].amount")
            if status != "cancelled":
                bucket = committed_by_res if status == "unspent" else paid_by_res
                bucket[res] = bucket.get(res, Decimal(0)) + amt

        seen_attempts: set[str] = set()
        candidates: set[str] = set()
        for a in attempts:
            aid = require_str(a, "attempt_id")
            if aid in seen_attempts:
                return fail_response(op, "invalid", "DUPLICATE_ATTEMPT_ID", f"Duplicate attempt id '{aid}'", next_owner="RD")
            seen_attempts.add(aid)
            candidates.add(require_str(a, "candidate_id"))

        prop_amt_by_res: dict[str, Decimal] = {}
        prop_mode = prop.get("mode", "new_research")
        if prop_mode not in ("new_research", "authorised_review"):
            raise ContractError("INVALID_MODE", f"Unsupported proposal mode {prop_mode!r}")
        if prop:
            if ("resource" in prop) != ("amount" in prop) or ("unit" in prop and "resource" not in prop):
                raise ContractError("PARTIAL_CHARGE", "Supply both proposal resource and amount")
            if prop.get("attempt_id"):
                paid = require_str(prop, "attempt_id")
                if paid in seen_attempts:
                    return fail_response(op, "invalid", "DUPLICATE_ATTEMPT_ID", f"Duplicate attempt id '{paid}'", next_owner="RD")
                seen_attempts.add(paid)
            if prop.get("candidate_id"):
                cand = require_str(prop, "candidate_id")
                candidates.add(f"{cand}#horizon" if prop.get("horizon_changed") else cand)
            if "resource" in prop and "amount" in prop:
                pres = require_str(prop, "resource")
                if pres not in limits:
                    raise ContractError("UNKNOWN_RESOURCE", f"Proposal resource '{pres}' not in limits")
                pamt = _budget_amount(prop["amount"], "proposal.amount")
                lim_unit = require_str(limits[pres], "unit")
                punit = require_str(prop, "unit") if "unit" in prop else lim_unit
                if punit != lim_unit:
                    rate = conversions.get(f"{punit}->{lim_unit}")
                    if rate is None:
                        return fail_response(op, "invalid", "MISSING_CONVERSION_RATE", f"Missing conversion {punit}->{lim_unit}", next_owner="RD")
                    scale = to_decimal(rate, "conversion_rate")
                    if scale <= 0:
                        raise ContractError("INVALID_CONVERSION_RATE", "Conversion rate must be positive")
                    pamt *= scale
                prop_amt_by_res[pres] = pamt

        before: dict[str, Decimal] = {}
        after: dict[str, Decimal] = {}
        units_map: dict[str, str] = {}
        implicated: list[str] = []
        binding_res: str | None = None
        binding_val: Decimal | None = None
        for res, spec in limits.items():
            lim = _budget_amount(spec.get("limit"), f"limits[{res}].limit")
            units_map[res] = require_str(spec, "unit")
            sp = _budget_amount(spent.get(res, 0), f"spent[{res}]")
            if sp < paid_by_res.get(res, 0):
                raise ContractError("UNRECONCILED_SPEND", "Spent commitments exceed recorded spending")
            cm = committed_by_res.get(res, Decimal(0))
            rv = _budget_amount(reserve.get(res, 0), f"reserve[{res}]")
            rem_before = lim - sp - cm - rv
            pamt = prop_amt_by_res.get(res, Decimal(0))
            if prop_mode == "authorised_review":
                rv_after = rv - pamt
                rem_after = rem_before if rv_after >= 0 else rem_before + rv_after
            else:
                rem_after = rem_before - pamt
            before[res] = rem_before
            after[res] = rem_after
            if rem_after < 0:
                implicated.append(res)
            if binding_val is None or rem_after < binding_val:
                binding_val = rem_after
                binding_res = res

        schedule_info: dict[str, Any] = {}
        deadline_exceeded = False
        if prop.get("jobs") or "review_duration" in prop or "deadline_minutes" in prop:
            workers = require_int(prop.get("workers_available", 1), "workers_available", min_val=1)
            rev_dur = _budget_amount(prop.get("review_duration", 0), "proposal.review_duration")
            elapsed, demand = _schedule_jobs(prop.get("jobs", []), workers, rev_dur)
            schedule_info = {"elapsed_minutes": elapsed, "resource_demand": demand, "workers_available": workers}
            if prop.get("deadline_minutes") is not None:
                dl = _budget_amount(prop["deadline_minutes"], "proposal.deadline_minutes")
                schedule_info["deadline_minutes"] = dl
                if elapsed > dl:
                    deadline_exceeded = True
                    implicated.append("deadline")
                    binding_res = "deadline"

        insufficient = any(v < 0 for v in after.values()) or deadline_exceeded
        status = "insufficient" if insufficient else "ok"
        exc = {"code": "BUDGET_SHORTFALL", "message": f"Binding limit '{binding_res}' exhausted"} if insufficient else None
        return make_response(
            status=status,
            operation=op,
            units=units_map,
            counts={"resources": len(limits), "candidates": len(candidates), "attempts": len(seen_attempts), "implicated": len(implicated)},
            first_exception=exc,
            next_owner="RD",
            artifact_locator=p.get("artifact_locator"),
            remaining_before=before,
            remaining_after=after,
            binding_limit=binding_res,
            implicated_ids=implicated,
            ledger_revision=rev,
            proposed_next_revision=rev + 1,
            schedule=schedule_info,
        )
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="RD")


def _resolve_instruments(instruments: list[str], window: tuple[int, int], aliases: list[dict[str, Any]]) -> set[str]:
    """Require one stable instrument identity throughout each observation window."""
    resolved: set[str] = set()
    for inst in instruments:
        if not isinstance(inst, str) or not inst.strip():
            raise ContractError("INVALID_INSTRUMENT", "Supply non-empty instrument identifiers")
        matches = set()
        for rec in aliases:
            if rec.get("alias") == inst:
                vf = to_utc_micros(parse_aware_datetime(rec["valid_from"], "valid_from")) if rec.get("valid_from") else None
                vt = to_utc_micros(parse_aware_datetime(rec["valid_to"], "valid_to")) if rec.get("valid_to") else None
                if vf is not None and vt is not None and vf >= vt:
                    raise ContractError("INVALID_ALIAS", "Alias interval is empty or reversed")
                if (vf is not None and vf >= window[1]) or (vt is not None and vt <= window[0]):
                    continue
                if (vf is not None and vf > window[0]) or (vt is not None and vt < window[1]):
                    raise ContractError("PARTIAL_ALIAS", "Split the study where the alias changes")
                matches.add(require_str(rec, "canonical_id"))
        if len(matches) > 1:
            raise ContractError("AMBIGUOUS_ALIAS", "Conflicting instrument identities in one window")
        resolved.update(matches or {inst})
    return resolved


def rd_exposure(payload: dict[str, Any]) -> dict[str, Any]:
    """Report exposure metadata. A role label cannot release private access records."""
    op = "rd_exposure"
    try:
        p = check_payload(payload, ("current_study", "prior_studies"))
        curr = p["current_study"]
        if not isinstance(curr, dict):
            raise ContractError("INVALID_STUDY", "current_study must be an object")
        priors = require_list(p, "prior_studies", allow_empty=True)
        aliases = p.get("aliases", [])
        logs = p.get("access_logs")
        role = str(p.get("recipient_role", "RD")).upper()
        for rows in (aliases, priors, logs if logs is not None else []):
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ContractError("INVALID_RECORDS", "Supply lists of study, alias and access records")
        attestation = p.get("completeness_attestation")
        completeness = None
        if attestation is not None:
            if not isinstance(attestation, dict):
                raise ContractError("INVALID_COMPLETENESS_ATTESTATION", "completeness_attestation must be an object")
            attestation_id = require_str(attestation, "attestation_id")
            attested_by = require_str(attestation, "attested_by")
            attested_at = parse_aware_datetime(
                attestation.get("attested_at"), "completeness_attestation.attested_at"
            )
            prior_complete = attestation.get("prior_studies_complete")
            access_complete = attestation.get("access_history_complete")
            if type(prior_complete) is not bool or type(access_complete) is not bool:
                raise ContractError(
                    "INVALID_COMPLETENESS_ATTESTATION",
                    "The attestation must mark prior study and access history completeness",
                )
            attestation_digest = attestation.get("digest")
            if attestation_digest is not None:
                require_str(attestation, "digest")
            completeness = {
                "attestation_id": attestation_id,
                "attested_by": attested_by,
                "attested_at": attested_at.isoformat(),
                "prior_studies_complete": prior_complete,
                "access_history_complete": access_complete,
                "digest": attestation_digest,
            }
        for study in (curr, *priors):
            require_str(study, "study_id")
            groups = study.get("event_groups", [])
            if not isinstance(groups, list) or any(not isinstance(g, str) or not g.strip() for g in groups):
                raise ContractError("INVALID_EVENT_GROUP", "Supply a list of event group IDs")
        for alias in aliases:
            require_str(alias, "alias")
            require_str(alias, "canonical_id")

        curr_win = parse_half_open(curr.get("window_start"), curr.get("window_end"), "current")
        if curr.get("label_maturity_end") is not None:
            curr_mat = to_utc_micros(parse_aware_datetime(curr["label_maturity_end"], "current_label_maturity_end"))
            curr_win = (curr_win[0], max(curr_win[1], curr_mat))
        curr_insts = _resolve_instruments(require_list(curr, "instruments"), curr_win, aliases)
        curr_groups = set(curr.get("event_groups") or [])

        logs_by_study: dict[str, list[dict[str, Any]]] = {}
        if isinstance(logs, list):
            for entry in logs:
                sid = require_str(entry, "study_id")
                parse_aware_datetime(entry.get("accessed_at"), f"access_logs[{sid}].accessed_at")
                logs_by_study.setdefault(sid, []).append(entry)

        counts = {"confirmed_consultation": 0, "possible_overlap": 0, "unknown": 0, "no_overlap": 0}
        findings: list[dict[str, Any]] = []
        for ps in priors:
            sid = require_str(ps, "study_id")
            pwin = parse_half_open(ps.get("window_start"), ps.get("window_end"), f"prior[{sid}]")
            if ps.get("label_maturity_end") is not None:
                pmat = to_utc_micros(parse_aware_datetime(ps["label_maturity_end"], f"prior[{sid}].label_maturity_end"))
                pwin = (pwin[0], max(pwin[1], pmat))
            pinsts = _resolve_instruments(require_list(ps, "instruments"), pwin, aliases)
            shared_inst = sorted(curr_insts & pinsts)
            shared_grp = sorted(curr_groups & set(ps.get("event_groups") or []))
            overlap = intervals_overlap(curr_win, pwin) if (shared_inst or shared_grp) else None

            study_logs = logs_by_study.get(sid)
            if (
                completeness is not None
                and completeness["prior_studies_complete"]
                and completeness["access_history_complete"]
                and not study_logs
            ):
                cat = "no_overlap"
            elif logs is None or study_logs is None:
                cat = "unknown"
            elif overlap is not None and any(e.get("affected_selection") or e.get("decision_influenced") for e in study_logs):
                cat = "confirmed_consultation"
            elif overlap is not None:
                cat = "possible_overlap"
            else:
                cat = "no_overlap"
            counts[cat] += 1

            item: dict[str, Any] = {
                "study_id": sid,
                "category": cat,
                "shared_instruments": shared_inst,
                "shared_event_groups": shared_grp,
                "overlap_start": datetime.fromtimestamp(overlap[0] / 1e6, tz=timezone.utc).isoformat() if overlap else None,
                "overlap_end": datetime.fromtimestamp(overlap[1] / 1e6, tz=timezone.utc).isoformat() if overlap else None,
                "permitted_next_action": "escalate_to_rd" if cat in {"confirmed_consultation", "unknown"} else ("quarantine_overlap" if cat == "possible_overlap" else "proceed"),
            }
            findings.append(item)

        blocked = any(counts[k] for k in ("confirmed_consultation", "unknown", "possible_overlap"))
        return make_response(
            status="ok",
            operation=op,
            units={"time": "UTC ISO-8601"},
            counts=counts,
            blocked=blocked,
            next_owner="RD" if blocked else role,
            artifact_locator=p.get("artifact_locator"),
            recipient_role=role,
            findings=findings,
            completeness_attestation=completeness,
        )
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="RD")


def _normalize_scope_val(val: Any, equiv_units: dict[str, Decimal]) -> tuple[Any, bool]:
    """Normalize {value, unit} dicts only when unit is in equivalent_units."""
    if isinstance(val, dict) and "value" in val and "unit" in val:
        unit = require_str(val, "unit")
        if unit in equiv_units:
            # Preserve comparison operators, denominators and all other qualifiers.
            rest = {k: v for k, v in val.items() if k not in {"unit", "value"}}
            return (to_decimal(val["value"], "value") * equiv_units[unit], rest), True
    return val, False


def rd_scope_diff(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare scope versions, preserving strict/inclusive bounds and unit bases."""
    op = "rd_scope_diff"
    try:
        p = check_payload(payload, ("previous", "current"))
        prev, curr = p["previous"], p["current"]
        if not isinstance(prev, dict) or not isinstance(curr, dict):
            raise ContractError("INVALID_SCOPE", "previous and current must be objects")
        equiv_raw = p.get("equivalent_units", {})
        if not isinstance(equiv_raw, dict) or not isinstance(p.get("freeze_active", False), bool):
            raise ContractError("INVALID_SCOPE", "Supply a scale map and a boolean freeze state")
        equiv_units = {str(k): to_decimal(v, f"equivalent_units[{k}]") for k, v in equiv_raw.items()}
        if any(scale <= 0 for scale in equiv_units.values()):
            raise ContractError("INVALID_UNIT_SCALE", "Equivalent unit scales must be positive")
        owner = str(curr.get("owner") or prev.get("owner") or "RD")

        changed: list[dict[str, Any]] = []
        absent_or_ambiguous: list[dict[str, Any]] = []
        normalized_matches: list[str] = []
        meta = {"source_location", "owner"}
        for key in sorted((set(prev) | set(curr)) - meta):
            pv, cv = prev.get(key), curr.get(key)
            if pv is None or cv is None:
                absent_or_ambiguous.append({"field": key, "previous": pv, "current": cv, "owner": owner})
                continue
            npv, pnorm = _normalize_scope_val(pv, equiv_units)
            ncv, cnorm = _normalize_scope_val(cv, equiv_units)
            if pnorm and cnorm and npv == ncv:
                normalized_matches.append(key)
            elif pv != cv or isinstance(pv, bool) != isinstance(cv, bool):
                changed.append({
                    "field": key,
                    "previous": pv,
                    "current": cv,
                    "previous_location": prev.get("source_location"),
                    "current_location": curr.get("source_location"),
                    "owner": owner,
                })

        allowance_exceeded = False
        if isinstance(curr.get("schedules"), list) and curr.get("candidate_allowance") is not None:
            allow = require_int(curr["candidate_allowance"], "candidate_allowance", min_val=1)
            allowance_exceeded = len(curr["schedules"]) > allow
            if allowance_exceeded:
                changed.append({"field": "candidate_allowance", "previous": allow, "current": len(curr["schedules"]), "owner": owner})

        freeze_blocked = bool(p.get("freeze_active")) and bool(changed or absent_or_ambiguous)
        return make_response(
            status="ok",
            operation=op,
            counts={"changed": len(changed), "absent_or_ambiguous": len(absent_or_ambiguous), "normalized_matches": len(normalized_matches)},
            next_owner=owner if (changed or absent_or_ambiguous) else None,
            artifact_locator=p.get("artifact_locator"),
            changed_fields=changed,
            absent_or_ambiguous_fields=absent_or_ambiguous,
            normalized_matches=normalized_matches,
            allowance_exceeded=allowance_exceeded,
            freeze_blocked=freeze_blocked,
            blocked=freeze_blocked or allowance_exceeded,
        )
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="RD")


def rd_options(payload: dict[str, Any]) -> dict[str, Any]:
    """Filter, price-check, and rank research options by consequence and least cost."""
    op = "rd_options"
    try:
        p = check_payload(payload, ("options",))
        options = require_list(p, "options", allow_empty=True)
        history_summary: dict[str, int] = {}
        if p.get("history_check") is not None:
            hc = p["history_check"]
            if not isinstance(hc, dict):
                raise ContractError("INVALID_HISTORY", "Supply history counts as an object")
            pc = require_int(hc.get("price_count"), "price_count", min_val=1)
            aw = require_int(hc.get("average_window"), "average_window", min_val=1)
            oh = require_int(hc.get("outcome_horizon"), "outcome_horizon", min_val=1)
            res = require_int(hc.get("reserved_outcomes", 0), "reserved_outcomes", min_val=0)
            mature = pc - aw - oh + 1
            if mature <= res:
                return fail_response(op, "insufficient", "INSUFFICIENT_HISTORY", f"Mature origins {mature} insufficient for reserve {res}", next_owner="RD")
            history_summary = {"mature_origins": mature, "reserved_outcomes": res, "development_outcomes": mature - res}

        excluded, deferred, unpriced, eligible = [], [], [], []
        seen = set()
        for opt in options:
            if not isinstance(opt, dict) or any(not isinstance(opt[k], bool) for k in
                    ("authorized", "resolved", "feasible_observation") if k in opt):
                raise ContractError("INVALID_OPTION", "Supply an option record with boolean status fields")
            oid = require_str(opt, "id")
            if oid in seen:
                raise ContractError("DUPLICATE_OPTION", "Option IDs must be distinct")
            seen.add(oid)
            if opt.get("resolved") is True or opt.get("authorized") is False:
                excluded.append({"id": oid, "reason": "resolved" if opt.get("resolved") else "unauthorized"})
            elif opt.get("feasible_observation") is False:
                deferred.append({"id": oid, "reason": "infeasible_observation"})
            elif opt.get("cost") is None:
                unpriced.append({"id": oid, "decision_affected": opt.get("decision_affected"), "unpriced": True})
            else:
                cost = to_decimal(opt["cost"], f"options[{oid}].cost")
                if cost < 0:
                    raise ContractError("NEGATIVE_COST", f"Option '{oid}' cost must be >= 0")
                rank = require_int(opt.get("consequence_rank", 0), f"options[{oid}].consequence_rank")
                eligible.append({**opt, "id": oid, "cost": cost, "consequence_rank": rank})

        eligible.sort(key=lambda o: (-o["consequence_rank"], o["cost"], o["id"]))
        return make_response(
            status="ok",
            operation=op,
            counts={"shortlisted": len(eligible), "excluded": len(excluded), "deferred": len(deferred), "unpriced": len(unpriced)},
            next_owner="RD",
            artifact_locator=p.get("artifact_locator"),
            shortlist=eligible,
            excluded=excluded,
            deferred=deferred,
            unpriced_options=unpriced,
            history_summary=history_summary,
        )
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="RD")


def ra_source_families(payload: dict[str, Any]) -> dict[str, Any]:
    """Group sources by persistent identifier, flagging identifier conflicts and sample reuse."""
    op = "ra_source_families"
    try:
        p = check_payload(payload, ("sources",))
        sources = require_list(p, "sources")
        known_pids = {str(k).strip().lower() for k in (p.get("known_pids") or [])}
        by_pid: dict[str, list[dict[str, Any]]] = {}
        by_title: dict[str, list[dict[str, Any]]] = {}
        sample_to_families: dict[str, set[str]] = {}
        commentary_links: list[dict[str, str]] = []

        for src in sources:
            sid = require_str(src, "source_id")
            title = require_str(src, "title")
            norm_title = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", title.lower())).strip()
            pid = str(src.get("pid", "")).strip().lower()
            rec = {**src, "source_id": sid, "norm_title": norm_title, "pid": pid}
            if pid:
                by_pid.setdefault(pid, []).append(rec)
            by_title.setdefault(norm_title, []).append(rec)
            if src.get("commentary_on"):
                commentary_links.append({"source_id": sid, "commentary_on": str(src["commentary_on"])})

        groups: dict[str, list[dict[str, Any]]] = {"new": [], "repeated": [], "revised": [], "unresolved": []}
        seen_ids: set[str] = set()
        for pid, items in by_pid.items():
            titles = {i["norm_title"] for i in items}
            editions = {str(i.get("edition", "")) for i in items}
            if len(titles) > 1:
                cat = "unresolved"
            elif len(editions) > 1:
                cat = "revised"
            elif pid in known_pids or len(items) > 1:
                cat = "repeated"
            else:
                cat = "new"
            fam_id = f"pid:{pid}"
            for i in items:
                seen_ids.add(i["source_id"])
                if i.get("sample_id"):
                    sample_to_families.setdefault(str(i["sample_id"]), set()).add(fam_id)
            groups[cat].append({"family_id": fam_id, "source_ids": [i["source_id"] for i in items], "editions": sorted(editions)})

        for ntitle, items in by_title.items():
            pids = {i["pid"] for i in items if i["pid"]}
            if len(pids) > 1:
                groups["unresolved"].append({"family_id": f"title:{ntitle}", "source_ids": [i["source_id"] for i in items], "reason": "conflicting_pids"})
                continue
            remaining = [i for i in items if i["source_id"] not in seen_ids]
            if remaining:
                fam_id = f"title:{ntitle}"
                for i in remaining:
                    if i.get("sample_id"):
                        sample_to_families.setdefault(str(i["sample_id"]), set()).add(fam_id)
                cat = "new" if any(i.get("is_replication") for i in remaining) else ("repeated" if len(remaining) > 1 else "new")
                groups[cat].append({"family_id": fam_id, "source_ids": [i["source_id"] for i in remaining]})

        reused_samples = {s: sorted(fams) for s, fams in sample_to_families.items() if len(fams) > 1}
        return make_response(
            status="ok",
            operation=op,
            counts={k: len(v) for k, v in groups.items()} | {"reused_samples": len(reused_samples)},
            next_owner="RA",
            artifact_locator=p.get("artifact_locator"),
            groups=groups,
            reused_samples=reused_samples,
            commentary_links=commentary_links,
        )
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="RA")


def ra_claim_audit(payload: dict[str, Any]) -> dict[str, Any]:
    """Verify claim traceability to source edition, exact locator, units, and derived costs."""
    op = "ra_claim_audit"
    try:
        p = check_payload(payload, ("claims",))
        claims = require_list(p, "claims")
        sources = p.get("sources", {})
        if not isinstance(sources, dict):
            raise ContractError("INVALID_SOURCES", "Supply a source inventory keyed by source_id")
        verified, blocked, seen = [], [], set()

        for c in claims:
            if not isinstance(c, dict):
                raise ContractError("INVALID_CLAIM", "Each claim must be an object")
            cid = require_str(c, "claim_id")
            if cid in seen:
                raise ContractError("DUPLICATE_CLAIM", "Use one claim per claim_id")
            seen.add(cid)
            sid = c.get("source_id")
            ed = c.get("edition")
            loc = c.get("locator")
            unit = c.get("unit")
            ltype = c.get("label_type")
            first_bad = next((k for k, v in (("source_id", sid), ("edition", ed), ("locator", loc), ("unit", unit)) if not isinstance(v, str) or not v.strip()), None)
            if first_bad:
                blocked.append({"claim_id": cid, "first_unsupported_field": first_bad, "locator": loc, "reason": f"Missing {first_bad}"})
                continue
            if ltype not in ("reported", "derived", "assumed"):
                blocked.append({"claim_id": cid, "first_unsupported_field": "label_type", "locator": loc, "reason": "Invalid label_type"})
                continue
            est = to_decimal(c.get("estimate"), f"claims[{cid}].estimate")
            src = sources.get(sid)
            if not isinstance(src, dict):
                blocked.append({"claim_id": cid, "first_unsupported_field": "source_id", "locator": loc, "reason": "Source absent from inventory"})
                continue
            if src.get("edition") != ed:
                blocked.append({"claim_id": cid, "first_unsupported_field": "edition", "locator": loc, "reason": "Edition mismatch"})
                continue
            if not isinstance(src.get("valid_locators"), list) or loc not in src["valid_locators"]:
                blocked.append({"claim_id": cid, "first_unsupported_field": "locator", "locator": loc, "reason": "Locator not in edition"})
                continue
            if src.get("gross_only") and "net" in unit.lower() and ltype == "reported":
                blocked.append({"claim_id": cid, "first_unsupported_field": "unit", "locator": loc, "reason": "Gross-only table cannot substantiate reported net"})
                continue
            if ltype == "derived":
                df = c.get("derived_from")
                if not isinstance(df, dict) or not {"gross_estimate", "cost_bp"} <= df.keys():
                    blocked.append({"claim_id": cid, "first_unsupported_field": "derived_from", "locator": loc, "reason": "Missing gross estimate or cost in basis points"})
                    continue
                if df.get("same_path") is not True:
                    blocked.append({"claim_id": cid, "first_unsupported_field": "derived_from.same_path", "locator": loc, "reason": "Requires same fixed-fill path"})
                    continue
                gross = to_decimal(df.get("gross_estimate"), "derived_from.gross_estimate")
                cost_bp = to_decimal(df.get("cost_bp"), "derived_from.cost_bp")
                basis = unit.lower().strip().removesuffix(" net").strip()
                scale = {"%": Decimal("0.01"), "bp": Decimal(1), "bps": Decimal(1),
                         "fraction": Decimal("0.0001")}.get(basis)
                if scale is None:
                    blocked.append({"claim_id": cid, "first_unsupported_field": "unit", "locator": loc, "reason": "Use %, bp, bps or fraction with optional net suffix"})
                    continue
                if abs(est - (gross - cost_bp * scale)) > Decimal("1e-9"):
                    blocked.append({"claim_id": cid, "first_unsupported_field": "estimate", "locator": loc, "reason": "Derived net mismatch"})
                    continue
            verified.append({"claim_id": cid, "source_id": sid, "edition": ed, "locator": loc, "estimate": est, "unit": unit, "label_type": ltype})

        status = "insufficient" if not verified else "ok"
        exc = {"code": "CLAIMS_BLOCKED", "message": f"{len(blocked)} claim(s) blocked"} if blocked and not verified else None
        return make_response(
            status=status,
            operation=op,
            counts={"verified": len(verified), "blocked": len(blocked)},
            first_exception=exc,
            next_owner="RA",
            artifact_locator=p.get("artifact_locator"),
            verified_claims=verified,
            blocked_claims=blocked,
            blocked=bool(blocked),
        )
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="RA")


def _valid_transfer_scope(item: dict[str, Any]) -> bool:
    """Two identical invalid labels or contract dates do not establish direct evidence."""
    from scripts.core.scope import HORIZONS, MARKETS

    for key, allowed in (("market", MARKETS), ("horizon", HORIZONS),
                         ("intended_use", ("research", "replay", "paper"))):
        if item.get(key) is not None and item[key] not in allowed:
            return False
    try:
        dates = {k: parse_aware_datetime(item[k], k) for k in ("expires_at", "valid_from", "valid_to")
                 if item.get(k) is not None}
    except ContractError:
        return False
    return "valid_from" not in dates or all(dates["valid_from"] < value for k, value in dates.items()
                                          if k != "valid_from")


def ra_scope_diff(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare brief and study dimensions, preserving unknowns and classifying transferability."""
    op = "ra_scope_diff"
    dims = {
        "instrument_implementation": ("signal", "market", "instrument", "venue", "implementation"),
        "scope": ("release", "terms", "calendar", "horizon", "intended_use"),
        "clock": ("lookback", "decision_schedule", "information_release", "earliest_fill", "holding_period", "return_grid"),
        "sample": ("sample_length", "overlapping_outcomes"),
        "method": ("baseline", "predictor_definition", "selection_process", "holdout_exposure", "weighting", "dependence_assumptions"),
        "economics": ("cost_basis", "charge_type", "capital_base", "financing"),
    }
    try:
        p = check_payload(payload, ("brief", "studies"))
        brief = p["brief"]
        if not isinstance(brief, dict):
            raise ContractError("INVALID_BRIEF", "brief must be an object")
        studies = require_list(p, "studies")
        comparisons, class_counts = [], {"direct": 0, "motivation": 0, "unusable": 0}
        signs: set[int] = set()
        refer_qr = False

        seen = set()
        for st in studies:
            if not isinstance(st, dict):
                raise ContractError("INVALID_STUDY", "Each study must be an object")
            sid = require_str(st, "study_id")
            if sid in seen:
                raise ContractError("DUPLICATE_STUDY", "Use one study per study_id")
            seen.add(sid)
            first_diff, gaps, unknowns = None, [], []
            unusable = bool(st.get("holdout_contaminated") or st.get("incompatible_instrument")
                            or not _valid_transfer_scope(brief) or not _valid_transfer_scope(st))
            contract_fields = ("contract_id", "contract_month", "expires_at", "valid_from", "valid_to", "terms_version")
            listed = any(str(item.get("market", "")).upper() in {"FUTURES", "OPTIONS"} for item in (brief, st))
            dated = tuple(f for f in contract_fields if f in brief or f in st
                          or (listed and f in ("contract_id", "expires_at")))
            for dname, fields in {**dims, "contract": dated}.items():
                for f in fields:
                    bv, sv = brief.get(f), st.get(f)
                    missing = [v is None or (isinstance(v, str) and v.strip().lower() in {"", "unknown", "pending"})
                               or (isinstance(v, (list, dict)) and not v) for v in (bv, sv)]
                    if all(missing):
                        unknowns.append(f)
                    elif any(missing) or type(bv) is not type(sv) or bv != sv:
                        gap = {"dimension": dname, "field": f, "brief": bv, "study": sv}
                        gaps.append(gap)
                        if first_diff is None:
                            first_diff = gap
                        if (dname == "contract" or f in {"instrument", "venue", "market", "financing", "holdout_exposure"}) and not any(missing):
                            unusable = True
                        if dname == "method":
                            refer_qr = True
            cls = "unusable" if unusable else ("motivation" if gaps or unknowns else "direct")
            class_counts[cls] += 1
            if st.get("effect_sign") in (-1, 1):
                signs.add(int(st["effect_sign"]))
            comparisons.append({
                "study_id": sid,
                "claim_id": st.get("claim_id"),
                "classification": cls,
                "first_material_difference": first_diff,
                "other_gaps": gaps[1:],
                "preserved_unknowns": unknowns,
            })

        conflict = len(signs) > 1
        return make_response(
            status="ok",
            operation=op,
            counts=class_counts | {"total": len(studies)},
            next_owner="QR" if (refer_qr or conflict) else "RA",
            artifact_locator=p.get("artifact_locator"),
            comparisons=comparisons,
            conflicting_findings=conflict,
            do_not_average=conflict,
            blocked=conflict or class_counts["direct"] < len(studies),
        )
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="RA")


def ra_search_delta(payload: dict[str, Any]) -> dict[str, Any]:
    """Summarize search pass yields, rank cheapest decisive gaps, and flag budget limits."""
    op = "ra_search_delta"
    try:
        p = check_payload(payload, ("search_log", "gaps", "remaining_allowance"))
        log = require_list(p, "search_log", allow_empty=True)
        gaps = require_list(p, "gaps", allow_empty=True)
        allow = p["remaining_allowance"]
        allow_amt = to_decimal(allow.get("amount"), "remaining_allowance.amount")
        allow_unit = require_str(allow, "unit")

        grouped: dict[tuple[str, str, str, str], dict[str, int]] = {}
        seen_queries: set[str] = set()
        primary_new = repeats = inaccessible = 0
        for e in log:
            qid = require_str(e, "query_id")
            seen_queries.add(qid)
            key = (str(e.get("premise", "")), str(e.get("direction", "")), str(e.get("source_family", "")), str(e.get("exclusion_reason", "none")))
            bucket = grouped.setdefault(key, {"primary_new": 0, "repeats": 0, "inaccessible": 0})
            if e.get("accessible") is False:
                bucket["inaccessible"] += 1
                inaccessible += 1
            elif e.get("is_repeat") or not e.get("is_primary", True):
                bucket["repeats"] += 1
                repeats += 1
            else:
                bucket["primary_new"] += 1
                primary_new += 1

        actionable: list[dict[str, Any]] = []
        for g in gaps:
            if g.get("material", True) and g.get("can_change_h", True):
                gunit = g.get("cost_unit", allow_unit)
                if gunit != allow_unit:
                    return fail_response(op, "invalid", "UNIT_MISMATCH", f"Gap cost unit '{gunit}' != '{allow_unit}'", next_owner="RA")
                cost = to_decimal(g.get("estimated_cost"), "gap.estimated_cost")
                if cost < 0:
                    raise ContractError("NEGATIVE_COST", "estimated_cost must be >= 0")
                actionable.append({**g, "estimated_cost": cost, "affordable": cost <= allow_amt})

        actionable.sort(key=lambda g: (g["estimated_cost"], str(g.get("gap_id", ""))))
        proposed = actionable[0] if actionable else None
        budget_warning = bool(proposed and not proposed["affordable"])
        has_new_route = bool(proposed and proposed.get("proposed_query") not in seen_queries)
        stop = (not actionable) or (not any(g["affordable"] for g in actionable)) or (not has_new_route and primary_new == 0)

        return make_response(
            status="ok",
            operation=op,
            units={"allowance": allow_unit},
            counts={"primary_new": primary_new, "repeats": repeats, "inaccessible": inaccessible, "actionable_gaps": len(actionable)},
            next_owner="RD" if budget_warning else "RA",
            artifact_locator=p.get("artifact_locator"),
            log_summary=[{"premise": k[0], "direction": k[1], "source_family": k[2], "exclusion_reason": k[3], **v} for k, v in grouped.items()],
            top_gaps=actionable,
            proposed_check=proposed,
            budget_warning=budget_warning,
            stop=stop,
        )
    except ContractError as exc:
        return fail_response(op, "invalid", exc.code, exc.message, next_owner="RA")
