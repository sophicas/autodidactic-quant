"""Shared · handoff_check: verify receipt fields, versions, holds, limits, and no-activation gates."""

from __future__ import annotations

from typing import Any

from scripts.core.contracts import (
    ContractError,
    make_exception,
    make_response,
    to_decimal,
)

DEFAULT_REQUIRED_FIELDS = (
    "question_id",
    "owner",
    "recipient",
    "version",
    "intended_use",
    "artifact_locator",
)


def handoff_check(payload: dict[str, Any]) -> dict[str, Any]:
    """Check handoff receipt completeness, version currency, holds, limits, and activation policy."""
    locator = payload.get("artifact_locator") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_INPUT", "Input payload must be a JSON object", next_owner="RD")

        receipt = payload.get("receipt")
        if not isinstance(receipt, dict):
            raise ContractError("MISSING_FIELD", "Field 'receipt' must be an object", next_owner="RD")

        expected = payload.get("expected") or {}
        if not isinstance(expected, dict):
            raise ContractError("INVALID_EXPECTED", "Field 'expected' must be an object", next_owner="RD")

        from .scope import check_binding
        check_binding(receipt, expected)
        owner = str(receipt.get("owner") or receipt.get("from_role") or "DE")
        recipient = str(receipt.get("recipient") or receipt.get("to_role") or "MV")
        rec_locator = locator or receipt.get("artifact_locator")

        mismatches: list[dict[str, Any]] = []

        # 1. Required receipt fields
        req_fields = tuple(dict.fromkeys((*DEFAULT_REQUIRED_FIELDS, *expected.get("required_fields", []))))
        field_aliases = {
            "owner": ("owner", "from_role"),
            "recipient": ("recipient", "to_role"),
            "version": ("version", "release_id", "data_version"),
            "intended_use": ("intended_use", "scope"),
        }
        for fld in req_fields:
            candidates = field_aliases.get(fld, (fld,))
            present = any(receipt.get(c) not in (None, "") for c in candidates)
            if not present:
                mismatches.append(
                    {
                        "code": "MISSING_RECEIPT_FIELD",
                        "field": fld,
                        "message": f"Required receipt field '{fld}' is missing",
                        "owner": owner,
                    }
                )

        # 2. Route / transition validation
        allowed_routes = expected.get("allowed_transitions")
        if isinstance(allowed_routes, list) and allowed_routes:
            route_ok = any(
                (
                    isinstance(r, (list, tuple))
                    and len(r) == 2
                    and str(r[0]) == owner
                    and str(r[1]) == recipient
                )
                for r in allowed_routes
            )
            if not route_ok:
                mismatches.append(
                    {
                        "code": "INVALID_ROUTE",
                        "field": "route",
                        "message": f"Transition {owner} -> {recipient} is not in allowed_transitions",
                        "owner": owner,
                    }
                )

        # 2b. Active handoff markets must match actual released coverage.
        covered_markets = expected.get("covered_markets")
        scope_record = receipt.get("scope_record")
        if isinstance(covered_markets, list):
            if not isinstance(scope_record, dict) or not isinstance(scope_record.get("markets"), list):
                mismatches.append(
                    {
                        "code": "MISSING_MARKET_COVERAGE",
                        "field": "scope_record.markets",
                        "message": "Handoff must bind active markets to released coverage",
                        "owner": owner,
                    }
                )
            else:
                active = scope_record["markets"]
                if any(not isinstance(market, str) or not market.strip() for market in active):
                    mismatches.append(
                        {
                            "code": "INVALID_MARKET_COVERAGE",
                            "field": "scope_record.markets",
                            "message": "Active markets must be non-empty strings",
                            "owner": owner,
                        }
                    )
                elif set(active) != set(covered_markets):
                    mismatches.append(
                        {
                            "code": "MARKET_COVERAGE_MISMATCH",
                            "field": "scope_record.markets",
                            "expected": sorted(set(covered_markets)),
                            "observed": sorted(set(active)),
                            "message": "Declared active markets differ from released coverage",
                            "owner": owner,
                        }
                    )

        # 3. Version and parent freshness checks
        receipt_version = receipt.get("version") or receipt.get("release_id") or receipt.get("data_version")
        required_version = expected.get("required_version")
        if required_version is not None and receipt_version != required_version:
            mismatches.append(
                {
                    "code": "STALE_VERSION",
                    "field": "version",
                    "expected": required_version,
                    "observed": receipt_version,
                    "message": f"Run version '{receipt_version}' does not match required '{required_version}'",
                    "owner": owner,
                }
            )

        current_versions = expected.get("current_versions")
        parents = receipt.get("parents", {})
        if not isinstance(parents, dict):
            raise ContractError("INVALID_PARENTS", "Parents must map IDs to versions")
        if isinstance(current_versions, dict) and isinstance(parents, dict):
            for p_key, expected_ver in current_versions.items():
                obs_ver = parents.get(p_key)
                if obs_ver is None:
                    mismatches.append(
                        {
                            "code": "MISSING_PARENT",
                            "field": f"parents.{p_key}",
                            "expected": expected_ver,
                            "observed": None,
                            "message": f"Missing required parent '{p_key}' (expected {expected_ver})",
                            "owner": owner,
                        }
                    )
                elif obs_ver != expected_ver:
                    mismatches.append(
                        {
                            "code": "STALE_PARENT",
                            "field": f"parents.{p_key}",
                            "expected": expected_ver,
                            "observed": obs_ver,
                            "message": f"Stale parent '{p_key}': expected {expected_ver}, got {obs_ver}",
                            "owner": owner,
                        }
                    )

        # 4. Holds check (e.g. risk_hold blocks activation)
        holds = receipt.get("holds") or []
        active_holds: list[str] = []
        for h in holds:
            if isinstance(h, str) and h.strip():
                active_holds.append(h.strip())
            elif isinstance(h, dict) and str(h.get("status", "open")).lower() != "cleared":
                active_holds.append(str(h.get("type") or h.get("id") or "hold"))

        if active_holds:
            mismatches.append(
                {
                    "code": "ACTIVE_HOLD",
                    "field": "holds",
                    "holds": active_holds,
                    "message": f"Active hold(s) block progression/activation: {', '.join(active_holds)}",
                    "owner": "RM",
                }
            )

        # 5. Budget and limits checks
        budget = receipt.get("budget") or {}
        if not isinstance(budget,dict):
            raise ContractError("INVALID_BUDGET", "Budget must be an object")
        if expected.get("budget_limit") is not None and budget.get("used") is None:
            raise ContractError("MISSING_BUDGET", "Record actual use against the budget")
        if isinstance(budget, dict) and budget.get("used") is not None:
            used = to_decimal(budget["used"], "receipt.budget.used")
            if used < 0:
                raise ContractError("NEGATIVE_BUDGET", "Use nonnegative recorded spending")
            limit_raw = expected.get("budget_limit", budget.get("limit"))
            if limit_raw is not None:
                limit = to_decimal(limit_raw, "budget_limit")
                if used > limit:
                    mismatches.append(
                        {
                            "code": "BUDGET_EXCEEDED",
                            "field": "budget",
                            "expected": limit,
                            "observed": used,
                            "message": f"Budget used ({used}) exceeds limit ({limit})",
                            "owner": owner,
                        }
                    )

        limits = receipt.get("limits") or {}
        expected_limits = expected.get("limits") or {}
        if not isinstance(limits, dict) or not isinstance(expected_limits, dict):
            raise ContractError("INVALID_LIMITS", "Limits must be objects")
        if isinstance(limits, dict) and isinstance(expected_limits, dict):
            for lim_key, max_val_raw in expected_limits.items():
                if limits.get(lim_key) is None:
                    raise ContractError("MISSING_LIMIT", f"Missing observed measure {lim_key}")
                if lim_key in limits and limits[lim_key] is not None:
                    obs_lim = to_decimal(limits[lim_key], f"receipt.limits.{lim_key}")
                    max_lim = to_decimal(max_val_raw, f"expected.limits.{lim_key}")
                    if obs_lim > max_lim:
                        mismatches.append(
                            {
                                "code": "LIMIT_EXCEEDED",
                                "field": f"limits.{lim_key}",
                                "expected": max_lim,
                                "observed": obs_lim,
                                "message": f"Limit '{lim_key}' breached: {obs_lim} > {max_lim}",
                                "owner": "RM",
                            }
                        )

        # 6. Unresolved exceptions on receipt
        rec_exceptions = receipt.get("exceptions") or []
        if isinstance(rec_exceptions, list) and rec_exceptions:
            mismatches.append(
                {
                    "code": "UNRESOLVED_EXCEPTIONS",
                    "field": "exceptions",
                    "message": f"{len(rec_exceptions)} unresolved exception(s) carried on receipt",
                    "owner": owner,
                }
            )

        # 7. Recipient review & No-activation gate
        recipient_reviewed = receipt.get("recipient_reviewed") is True
        activation_requested = bool(receipt.get("activation_requested", False))

        if activation_requested:
            mismatches.append(
                {
                    "code": "ACTIVATION_NOT_PERMITTED",
                    "field": "activation_requested",
                    "message": "Only the portfolio decision can authorise a paper start",
                    "owner": recipient,
                }
            )

        if bool(expected.get("require_recipient_review", False)) and not recipient_reviewed:
            mismatches.append(
                {
                    "code": "RECIPIENT_REVIEW_REQUIRED",
                    "field": "recipient_reviewed",
                    "message": f"Structurally valid record still requires review by recipient '{recipient}'",
                    "owner": recipient,
                }
            )


        if mismatches:
            first = mismatches[0]
            exc = make_exception(first["code"], first["message"], field=first.get("field"))
            return make_response(
                status="invalid",
                operation="handoff_check",
                units={},
                counts={"mismatches": len(mismatches), "active_holds": len(active_holds)},
                first_exception=exc,
                next_owner=first.get("owner", owner),
                artifact_locator=rec_locator,
                reason=first["message"],
                mismatches=mismatches,
                needs_recipient_review=not recipient_reviewed,
                activation_allowed=False,
            )

        return make_response(
            status="ok",
            operation="handoff_check",
            units={},
            counts={"mismatches": 0, "active_holds": 0},
            first_exception=None,
            next_owner=recipient,
            artifact_locator=rec_locator,
            reason=(
                "Handoff receipt valid; recipient review pending; activation disabled"
                if not recipient_reviewed
                else "Handoff receipt valid; paper activity requires a separate PM decision"
            ),
            mismatches=[],
            needs_recipient_review=not recipient_reviewed,
            activation_allowed=False,
        )
    except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError) as exc:
        if not isinstance(exc, ContractError):
            exc = ContractError("INVALID_RECEIPT","Check receipt field types")
        return make_response(
            status="invalid",
            operation="handoff_check",
            counts={},
            first_exception=make_exception(exc.code, exc.message, **exc.details),
            next_owner=exc.next_owner or "RD",
            artifact_locator=locator,
            reason=exc.message,
            activation_allowed=False,
        )
