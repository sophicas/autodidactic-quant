"""Risk Manager operations: paths, SQLite limits, exit capacity, shocks, watch, and tail."""

from __future__ import annotations

from collections import defaultdict
from datetime import timezone
from decimal import Decimal, ROUND_FLOOR
import json
import math
import sqlite3
from typing import Any, Callable

from scripts.core.contracts import ContractError, make_exception, make_response, parse_aware_datetime, to_decimal
from scripts.core.symmetric import checked_covariance

_ZERO = Decimal("0")
_ONE = Decimal("1")


def _run_rm(operation: str, payload: Any, fn: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    locator = payload.get("artifact_locator") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict):
            raise ContractError("INVALID_PAYLOAD", "Payload must be a JSON object")
        result = fn(payload)
    except ContractError as exc:
        result = dict(status="invalid", first_exception=make_exception(exc.code, exc.message, **exc.details),
                      next_owner=exc.next_owner or "RM")
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        result = dict(status="invalid", first_exception=make_exception("INVALID_INPUT", str(exc)[:180]),
                      next_owner="RM")
    if result["status"] != "ok":
        result["blocked"] = True
        if operation == "rm_limits":
            result["limits_met"] = False
    if operation == "rm_watch":
        result.update(advisory_only=True, activation_allowed=False, restart_allowed=False)
        if result["status"] != "ok":
            result.update(paused=True, blocked=True, next_owner="QD")
    return make_response(operation=operation, artifact_locator=locator, **result)


# Cash stays in its legal funding bucket. FX is for valuation only.
_BUCKET = ("account", "venue", "currency", "collateral_pool", "settlement_account")
_LEG = ("asset_class", "instrument", "window", "settlement_date")
_LIMIT = (*_BUCKET, *_LEG, "settlement_state", "denominator_id")


def _rows(value, field):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ContractError("INVALID_ROWS", f"{field} must be a list of records")
    return value


def _label(row, field, default=""):
    if field not in row:
        return default
    value = row[field]
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ContractError("INVALID_ID", f"{field} must be a nonempty canonical string")
    return value


def _dimensions(row, fields, currency=""):
    market = _label(row, "market")
    asset = _label(row, "asset_class", market).upper()
    if market and asset != market.upper():
        raise ContractError("CONFLICTING_MARKET", "Market and asset_class disagree")
    values = {}
    for field in fields:
        default = "default" if field in _BUCKET or field == "window" else ""
        values[field] = _label(row, field, currency if field == "currency" else default)
    if "asset_class" in values:
        values["asset_class"] = asset or ("EQUITIES" if values["instrument"] else "")
    if values.get("settlement_date"):
        timestamp = parse_aware_datetime(values["settlement_date"], "settlement_date")
        values["settlement_date"] = timestamp.astimezone(timezone.utc).isoformat()
    return tuple(values.values())


def _amount(row, name, alias=None):
    if alias and name in row and alias in row:
        raise ContractError("DUPLICATE_AMOUNT", f"Supply only one of {name} and {alias}")
    value = to_decimal(row.get(name, row.get(alias, _ZERO)), name)
    if value < 0:
        raise ContractError("NEGATIVE_AMOUNT", f"{name} must be non-negative")
    return value


def _cutoff(p):
    if "decision_time" in p and "as_of" in p and parse_aware_datetime(p["decision_time"]) != parse_aware_datetime(p["as_of"]):
        raise ContractError("CONFLICTING_CUTOFF", "Decision time and as_of disagree")
    return parse_aware_datetime(p.get("decision_time", p.get("as_of")), "decision_time")


def _check_age(p, timestamp, max_age):
    age = _cutoff(p) - parse_aware_datetime(timestamp, "fx_time")
    limit = to_decimal(max_age, "max_rate_age_seconds")
    if not 0 < Decimal(str(age.total_seconds())) <= limit:
        raise ContractError("STALE_FX", "Require FX observed before the cutoff and within its age limit", next_owner="DE")


def _rate(p, pos, currency, base, rates):
    quote = rates.get(currency)
    if "fx" in pos and quote is not None:
        raise ContractError("AMBIGUOUS_FX", f"Provide one rate source for {currency}")
    if currency == base and quote is None and "fx" not in pos:
        return _ONE
    quote = quote or {"rate": pos.get("fx"), "as_of": pos.get("fx_time")}
    rate = to_decimal(quote.get("rate"), "fx")
    if rate <= 0 or (currency == base and rate != 1):
        raise ContractError("INVALID_FX", "Require a positive rate and identity in the reporting currency")
    if currency != base:
        bounds = [to_decimal(source[name], name) for source in (p, pos)
                  for name in ("max_rate_age_seconds", "max_fx_age_seconds") if name in source]
        if not bounds:
            raise ContractError("MISSING_AGE_LIMIT", "Specify the maximum FX rate age")
        _check_age(p, quote.get("as_of"), min(bounds))
    return rate


def _cash_snapshots(p, base):
    if "cash" in p and "cash_balances" in p:
        raise ContractError("DUPLICATE_CASH", "Use one opening cash source")
    raw = p.get("cash_balances", p.get("cash", []))
    if isinstance(raw, dict):
        if "cash_balances" in p:
            if any(isinstance(v, dict) and v.get("currency", k) != k for k, v in raw.items()):
                raise ContractError("INVALID_CURRENCY", "Cash map and balance currencies disagree")
            raw = [dict(v, currency=k) if isinstance(v, dict) else {"currency": k, "settled_cash": v}
                   for k, v in raw.items()]
        else:
            raw = [raw]
    snapshots = {}
    for row in _rows(raw, "cash_balances"):
        key = _dimensions(row, _BUCKET, base)
        # Unsettled transfers, disputed payouts and pledged inventory cannot fund a trade.
        if _label(row, "settlement_state", "settled") != "settled":
            continue
        if "available_at" in row and parse_aware_datetime(row["available_at"]) > _cutoff(p):
            continue
        if "cash_balances" in p and "settled_cash" not in row and "settled" not in row:
            raise ContractError("MISSING_BALANCE", "Each settled snapshot must state its balance")
        if key in snapshots:
            raise ContractError("DUPLICATE_BALANCE", "Supply a single reconciled snapshot per funding bucket")
        if "settled" in row and "settled_cash" in row:
            raise ContractError("DUPLICATE_AMOUNT", "Use one settled balance")
        available = (
            to_decimal(row.get("settled_cash", row.get("settled", 0)), "settled_cash")
            + _amount(row, "available_credit", "credit")
            - _amount(row, "unavailable_collateral", "locks")
            - _amount(row, "commitments", "obligations")
            - _amount(row, "reserve") - _amount(row, "fees")
        )
        floor = max(_amount(row, "cash_floor"), _amount(p, "cash_floor"))
        snapshots[key] = (available, floor)
    return snapshots


def rm_paths(payload: dict[str, Any]) -> dict[str, Any]:
    """Bound signed position changes. Reserve buy-side cash before any prospective sale settles."""
    def _impl(p):
        cap = to_decimal(p.get("capital_basis"), "capital_basis")
        if cap <= 0:
            raise ContractError("INVALID_CAPITAL_BASIS", "capital_basis must be positive")
        base = _label(p, "base_currency", _label(p, "currency", "USD"))
        if "currency" in p and p["currency"] != base:
            raise ContractError("CONFLICTING_CURRENCY", "Specify one reporting currency")
        if p.get("unreconciled") or any(x.get("working_state_uncertain") for x in _rows(p.get("positions", []), "positions")):
            return {"status": "insufficient", "next_owner": "QD", "reason": "Reconcile opening state first"}
        cash = _cash_snapshots(p, base)
        rates = {}
        for quote in _rows(p.get("rates", []), "rates"):
            ccy = _label(quote, "currency")
            if not ccy or ccy in rates:
                raise ContractError("AMBIGUOUS_FX", "Each dated conversion must identify one currency")
            rates[ccy] = quote

        fields = _BUCKET + _LEG
        positions = {}
        for pos in _rows(p.get("positions", []), "positions"):
            key = _dimensions(pos, fields, base)
            if not pos.get("instrument") or key in positions:
                raise ContractError("INVALID_POSITION", "Supply one marked opening position per scoped instrument")
            if key[len(_BUCKET)] not in {"EQUITIES", "CRYPTO_SPOT", "FUTURES", "OPTIONS", "PERPETUALS", "FX", "PREDICTION"}:
                raise ContractError("INVALID_MARKET", "Use the held instrument or tradable proxy")
            positions[key] = pos
        if not positions and not cash and not p.get("fills"):
            raise ContractError("MISSING_SNAPSHOT", "No usable balances or positions")
        # Legacy position-only observations can diagnose quantity caps without a funding assertion.
        check_cash = "cash" in p or "cash_balances" in p or any(
            any(k in pos for k in _BUCKET) for pos in positions.values()
        )
        buys, sells, pending_buys, pending_sells, debits = (defaultdict(Decimal) for _ in range(5))
        seen = {}
        for fill in _rows(p.get("fills", []), "fills"):
            key = _dimensions(fill, fields, base)
            bucket = key[:len(_BUCKET)]
            event = _label(fill, "event_id")
            status = fill.get("status", "filled")
            if not event or not fill.get("instrument") or status not in {"filled", "pending_cancel", "working", "cancelled"}:
                raise ContractError("INVALID_FILL", "Supply event, instrument and supported status")
            event_key = (bucket, event)
            if event_key in seen:
                if seen[event_key] != fill:
                    raise ContractError("CONFLICTING_FILL_EVENT", f"Conflicting copies of {event}")
                continue
            seen[event_key] = fill
            if status == "cancelled":
                continue
            if key not in positions:
                raise ContractError("MISSING_MARK", "Every fill requires a matching scoped position and mark")
            qty = to_decimal(fill.get("signed_qty"), "signed_qty")
            plus, minus = (buys, sells) if status == "filled" else (pending_buys, pending_sells)
            if qty > 0:
                plus[key] += qty
            elif qty < 0:
                minus[key] -= qty
            if check_cash:
                pos = positions[key]
                # Non-cash contracts must supply their adverse margin or settlement debit separately.
                cash_product = key[len(_BUCKET)] in {"EQUITIES", "CRYPTO_SPOT"}
                fee_rate = _amount(fill, "fee_rate")
                fee_ccy = _label(fill, "fee_currency", bucket[2])
                if fee_rate and (fee_ccy != bucket[2] or not cash_product):
                    raise ContractError("NATIVE_FEE_REQUIRED", "Provide the fee amount in its charged currency")
                fee = _amount(fill, "fee")
                if not cash_product:
                    if "cash_required" not in fill:
                        raise ContractError("MISSING_DEBIT", "Supply the contractual cash or margin debit")
                    debit = _amount(fill, "cash_required")
                else:
                    price = to_decimal(fill.get("price", pos["mark"]), "price")
                    if price <= 0:
                        raise ContractError("INVALID_PRICE", "Cash trades require positive prices")
                    notional = qty * price * to_decimal(pos.get("multiplier", 1))
                    fee += abs(notional) * fee_rate
                    debit = max(notional, _ZERO)
                    debit = max(debit, _amount(fill, "cash_required"))
                debits[bucket] += debit
                if fee:
                    fee_bucket = _dimensions(dict(fill, currency=fee_ccy), _BUCKET, base)
                    debits[fee_bucket] += fee

        paths, breaches, cash_rows = {}, [], []
        gross, net = _ZERO, _ZERO
        buckets = {key[:len(_BUCKET)] for key in positions}
        explicit_fields = (set(fields) | {"market"}) - {"instrument"}
        legacy_ids = all(explicit_fields.isdisjoint(pos) for pos in positions.values())
        for key, pos in positions.items():
            scope = {k: v for k, v in zip(fields, key) if v}
            inst, ccy = scope["instrument"], scope["currency"]
            qty = to_decimal(pos.get("quantity"), "quantity")
            mult = to_decimal(pos.get("multiplier", 1), "multiplier")
            if mult <= 0:
                raise ContractError("INVALID_MULTIPLIER", "Multiplier must be positive")
            x = qty * mult * to_decimal(pos.get("mark"), "mark") * _rate(p, pos, ccy, base, rates)
            gross += abs(x)
            net += x
            hi = qty + buys[key] + pending_buys[key]
            lo = qty - sells[key] - pending_sells[key]
            worst = max(abs(hi), abs(lo))
            label = inst if legacy_ids else json.dumps(key, separators=(",", ":"))
            paths[label] = dict(scope, start=qty, max_reachable=hi, min_reachable=lo,
                                ending=qty + buys[key] - sells[key], exposure=x,
                                pending_cancel_at_risk=pending_buys[key] + pending_sells[key])
            if pos.get("cap_qty") is not None:
                limit = _amount(pos, "cap_qty")
                if worst > limit:
                    breaches.append(dict(scope, code="POSITION_CAP", worst_abs_qty=worst, cap_qty=limit))

        if check_cash:
            for key in sorted(set(cash) | buckets | set(debits)):
                scope = dict(zip(_BUCKET, key))
                if key not in cash:
                    breaches.append(dict(scope, code="MISSING_SETTLED_BALANCE"))
                    continue
                opening, floor = cash[key]
                remaining = opening - debits[key]
                row = dict(scope, opening=opening, gross_debits=debits[key], free_cash=remaining,
                           cash_floor=floor, headroom=remaining - floor)
                cash_rows.append(row)
                if remaining < floor:
                    breaches.append(dict(row, code="CASH_FLOOR"))
        missing = any(b["code"] == "MISSING_SETTLED_BALANCE" for b in breaches)
        return {
            "status": "insufficient" if missing else "ok",
            "counts": {"positions": len(paths), "unique_fills": len(seen), "breaches": len(breaches),
                       "funding_buckets": len(cash_rows)},
            "units": {"currency": base, "weights": "fraction", "cash_by_scope": "native"},
            "cash_by_scope": cash_rows, "cash_checked": check_cash,
            "free_cash": cash_rows[0]["free_cash"] if len(cash_rows) == 1 and not missing else None,
            "gross_exposure": gross, "gross_weight": gross / cap,
            "net_exposure": net if len(buckets) <= 1 else None,
            "net_weight": net / cap if len(buckets) <= 1 else None,
            "path_bounds": paths, "breaches": breaches, "blocked": bool(breaches) or not check_cash,
            "first_failure": breaches[0] if breaches else None,
            "next_owner": "QD" if missing or not check_cash else "PM" if breaches else "RM",
        }
    return _run_rm("rm_paths", payload, _impl)


def _limit_id(row):
    rule_id = _label(row, "rule_id")
    if not rule_id:
        raise ContractError("MISSING_RULE_ID", "Every rule and observation requires a rule ID")
    identity = {
        "rule_id": rule_id, "scope": _label(row, "scope", "book"),
        "unit": _label(row, "unit", "fraction"), "horizon": _label(row, "horizon", "1d"),
    }
    identity.update((k, v) for k, v in zip(_LIMIT, _dimensions(row, _LIMIT)) if v)
    return json.dumps(identity, sort_keys=True, separators=(",", ":"))


def _effective(p, row):
    start, end = row.get("effective_from"), row.get("effective_to")
    if start is None and end is None:
        return True
    when = _cutoff(p)
    return ((start is None or parse_aware_datetime(start) <= when)
            and (end is None or when < parse_aware_datetime(end)))


def rm_limits(payload: dict[str, Any]) -> dict[str, Any]:
    """Join one effective rule to one in-scope, version-matched measurement."""
    def _impl(p):
        rules = _rows(p.get("rules"), "rules")
        if not rules:
            raise ContractError("MISSING_RULES", "Supply at least one binding rule")
        expected = {}
        for rule in rules:
            key = _limit_id(rule)
            expected.setdefault(key, None)
            if not _effective(p, rule):
                continue
            if expected[key] is not None:
                raise ContractError("AMBIGUOUS_RULE", "Two versions govern the same rule and scope")
            if rule.get("operator") not in {">=", ">", "<=", "<"}:
                raise ContractError("INVALID_OPERATOR", "Unsupported comparison")
            if not isinstance(rule.get("requires_denominator", True), bool):
                raise ContractError("INVALID_DENOMINATOR_FLAG", "Use a boolean denominator requirement")
            to_decimal(rule.get("threshold"), "threshold")
            expected[key] = rule

        db = sqlite3.connect(":memory:")
        try:
            db.execute("CREATE TABLE rules (scope_id TEXT PRIMARY KEY, version TEXT)")
            db.execute("CREATE TABLE measurements (scope_id TEXT, version TEXT, idx INTEGER)")
            for key, rule in expected.items():
                version = _label(rule, "version") if rule is not None else None
                db.execute("INSERT INTO rules VALUES (?,?)", (key, version))
            observations = _rows(p.get("measurements", []), "measurements")
            for idx, row in enumerate(observations):
                if _effective(p, row):
                    db.execute("INSERT INTO measurements VALUES (?,?,?)",
                               (_limit_id(row), _label(row, "version"), idx))
            matches = defaultdict(list)
            for key, idx in db.execute(
                "SELECT r.scope_id, m.idx FROM rules r LEFT JOIN measurements m "
                "ON r.scope_id = m.scope_id AND r.version = m.version ORDER BY r.rowid, m.idx"
            ):
                if idx is not None:
                    matches[key].append(observations[idx])
        finally:
            db.close()

        results = []
        counts = {"expected": len(expected), "missing": 0, "ambiguous": 0, "undefined": 0, "breached": 0}
        for key, rule in expected.items():
            rows = matches[key]
            result = json.loads(key)
            if rule and "version" in rule:
                result["version"] = rule["version"]
            if not rows:
                result["state"] = "missing"
            elif len(rows) != 1:
                result.update(state="ambiguous", match_count=len(rows))
            else:
                row = rows[0]
                ratio = rule.get("requires_denominator", True)
                if "measure_id" in row:
                    result["measure_id"] = _label(row, "measure_id")
                if row.get("numerator") is None or (ratio and row.get("denominator") is None):
                    result["state"] = "missing"
                else:
                    den = to_decimal(row["denominator"]) if ratio else _ONE
                    if den <= 0:
                        result["state"] = "undefined"
                    else:
                        op = rule["operator"]
                        buffer = to_decimal(row["numerator"]) - to_decimal(rule["threshold"]) * den
                        if op.startswith("<"):
                            buffer = -buffer
                        passed = buffer >= 0 if op.endswith("=") else buffer > 0
                        result.update(operator=op, headroom=buffer, state="ok" if passed else "breached")
            if result["state"] != "ok":
                counts[result["state"]] += 1
            results.append(result)
        status = ("invalid" if counts["ambiguous"] else "undefined" if counts["undefined"]
                  else "insufficient" if counts["missing"] else "ok")
        failure = next((row for row in results if row["state"] != "ok"), None)
        return {
            "status": status, "counts": counts, "first_failure": failure, "evaluations": results,
            "first_exception": make_exception("ZERO_DENOMINATOR", "Denominator must be positive") if counts["undefined"] else None,
            "limits_met": failure is None, "blocked": failure is not None,
            "next_owner": "RM" if status != "ok" or failure is None else "PM",
        }
    return _run_rm("rm_limits", payload, _impl)


def rm_exit_capacity(payload: dict[str, Any]) -> dict[str, Any]:
    """Simulate multi-session liquidation capacity, impact/fees, and settlement cash by deadline."""
    def _impl(p: dict[str, Any]) -> dict[str, Any]:
        vol_unit = str(p.get("volume_unit", "shares")).lower()
        if vol_unit not in {"shares", "units"}:
            raise ContractError("INVALID_VOLUME_UNIT", f"volume_unit must be 'shares' or 'units', got {vol_unit!r}")
        rem = to_decimal(p.get("order_qty"), "order_qty")
        lot = to_decimal(p.get("lot_size", _ONE), "lot_size")
        if rem <= _ZERO or lot <= _ZERO:
            raise ContractError("INVALID_EXIT_PARAMS", "order_qty and lot_size must be positive")
        sessions = p.get("sessions")
        if not isinstance(sessions, list) or not sessions:
            raise ContractError("MISSING_SESSIONS", "sessions must be a non-empty list")
        settled_cash: dict[int, Decimal] = defaultdict(lambda: _ZERO)
        schedule: list[dict[str, Any]] = []
        total_cost = _ZERO
        completion_session: int | None = None
        for idx, s in enumerate(sessions, start=1):
            if s.get("volume") is None and not s.get("halted"):
                return {"status": "insufficient", "next_owner": "DE", "first_exception": make_exception("MISSING_VOLUME", f"Session {idx} missing volume")}
            if s.get("halted"):
                cap_units = _ZERO
            else:
                vol, part, comp = to_decimal(s["volume"], "volume"), to_decimal(s["participation_cap"], "participation_cap"), to_decimal(s.get("competing_demand", _ZERO), "competing_demand")
                raw_cap = max(_ZERO, part * vol - comp)
                if s.get("depth") is not None:
                    raw_cap = min(raw_cap, to_decimal(s["depth"], "depth"))
                cap_units = (min(rem, raw_cap) / lot).to_integral_value(rounding=ROUND_FLOOR) * lot
            rem -= cap_units
            bid = to_decimal(s.get("executable_bid", s.get("midpoint", _ZERO)), "executable_bid")
            half_spread = to_decimal(s.get("half_spread", _ZERO), "half_spread") if "executable_bid" not in s else _ZERO
            impact = to_decimal(s.get("impact_cost", _ZERO), "impact_cost")
            fee = to_decimal(s.get("fee", _ZERO), "fee")
            cost = cap_units * half_spread + impact + fee
            proceeds = cap_units * bid - cost
            total_cost += cost
            lag = int(s.get("settlement_lag", 1))
            settled_cash[idx + lag] += proceeds
            if rem == _ZERO and completion_session is None:
                completion_session = idx
            schedule.append({"session": idx, "filled_qty": cap_units, "remaining_qty": rem, "proceeds": proceeds, "settles_at_session": idx + lag})
        deadline = int(p.get("deadline_sessions", len(sessions)))
        filled_by_dl = sum((row["filled_qty"] for row in schedule if row["session"] <= deadline), _ZERO)
        rem_at_dl = to_decimal(p["order_qty"], "order_qty") - filled_by_dl
        spendable = sum((amt for sess, amt in settled_cash.items() if sess <= deadline), _ZERO)
        return {
            "status": "ok",
            "counts": {"sessions": len(sessions), "completed": 1 if completion_session is not None else 0},
            "units": {"quantity": vol_unit, "currency": p.get("currency", "USD")},
            "completion_session": completion_session,
            "remaining_qty": rem,
            "remaining_at_deadline": rem_at_dl,
            "total_cost": total_cost,
            "spendable_cash_by_deadline": spendable,
            "schedule": schedule,
        }
    return _run_rm("rm_exit_capacity", payload, _impl)


def rm_shocks(payload: dict[str, Any]) -> dict[str, Any]:
    """Reprice linear/option shocks, validate factor covariance PSD, and solve reverse stress."""
    def _impl(p: dict[str, Any]) -> dict[str, Any]:
        for a, b in (("starting_equity","ending_equity"), ("factor_covariance","factor_exposures")):
            if (a in p) != (b in p):
                raise ContractError("PARTIAL_INPUT", f"Supply both {a} and {b}")
        if not (p.get("positions") or p.get("factor_exposures") or p.get("reverse_stress") or "starting_equity" in p):
            raise ContractError("MISSING_SHOCK", "Specify at least one priced shock or stress input")
        reval_loss = _ZERO
        if "starting_equity" in p and "ending_equity" in p:
            reval_loss = to_decimal(p["starting_equity"], "starting_equity") - (to_decimal(p["ending_equity"], "ending_equity") - to_decimal(p.get("external_flows", _ZERO), "external_flows")) + to_decimal(p.get("costs", _ZERO), "costs")
        pos_losses: list[dict[str, Any]] = []
        for idx, pos in enumerate(p.get("positions", [])):
            ptype = str(pos.get("type", "linear"))
            qty, mult = to_decimal(pos.get("qty", _ONE), "qty"), to_decimal(pos.get("multiplier", _ONE), "multiplier")
            if ptype == "short_call":
                loss = max(_ZERO, to_decimal(pos["shocked_spot"], "shocked_spot") - to_decimal(pos["strike"], "strike")) * mult * abs(qty)
            elif ptype == "short_put":
                loss = max(_ZERO, to_decimal(pos["strike"], "strike") - to_decimal(pos["shocked_spot"], "shocked_spot")) * mult * abs(qty)
            else:
                loss = -(qty * mult * to_decimal(pos.get("spot", _ONE), "spot") * to_decimal(pos.get("shock_pct", _ZERO), "shock_pct"))
            reval_loss += loss
            pos_losses.append({"index": idx, "type": ptype, "loss": loss})
        factor_vol: float | None = None
        if "factor_covariance" in p and "factor_exposures" in p:
            matrix, exposures = p["factor_covariance"], p["factor_exposures"]
            if (not isinstance(exposures, list) or not exposures
                    or not isinstance(matrix, list) or len(matrix) != len(exposures)
                    or any(not isinstance(row, list) or len(row) != len(exposures) for row in matrix)):
                raise ContractError("INVALID_FACTOR_MATRIX", "factor_covariance dimensions must match factor_exposures")
            cov = [[float(to_decimal(v, "factor_covariance")) for v in row] for row in matrix]
            b = [float(to_decimal(v, "factor_exposures")) for v in exposures]
            cov, _ = checked_covariance(cov)
            variance = sum(b[i] * cov[i][j] * b[j] for i in range(len(b)) for j in range(len(b)))
            if not math.isfinite(variance):
                raise ContractError("NON_FINITE_NUMBER", "Factor variance must be finite")
            factor_vol = math.sqrt(max(0.0, variance))
        rev_shock: Decimal | None = None
        if "reverse_stress" in p:
            rs = p["reverse_stress"]
            cap_loss = to_decimal(rs["loss_cap"], "loss_cap")
            exp = to_decimal(rs["exposure"], "exposure")
            if exp == _ZERO:
                raise ContractError("ZERO_EXPOSURE", "reverse_stress exposure cannot be zero")
            rev_shock = cap_loss / abs(exp)
        return {
            "status": "ok",
            "counts": {"positions": len(pos_losses)},
            "units": {"loss": p.get("currency", "USD")},
            "total_loss": reval_loss,
            "position_losses": pos_losses,
            "factor_volatility": factor_vol,
            "reverse_stress_shock": rev_shock,
        }
    return _run_rm("rm_shocks", payload, _impl)


def rm_watch(payload: dict[str, Any]) -> dict[str, Any]:
    """Report observed faults and supplied holds. No session state changes occur here."""
    def _impl(p):
        now = parse_aware_datetime(p.get("current_time"), "current_time")
        last = parse_aware_datetime(p.get("last_event_time"), "last_event_time")
        limit = to_decimal(p.get("freshness_limit_seconds"), "freshness_limit_seconds")
        if limit <= 0:
            raise ContractError("INVALID_FRESHNESS_LIMIT", "freshness_limit_seconds must be positive")
        age = Decimal(str((now - last).total_seconds()))
        alerts = []

        def alert(kind, detail):
            alerts.append({"type": kind, "detail": detail})

        if age < 0:
            alert("FUTURE_INPUT", "Last event follows the monitoring time")
        if age > limit:
            alert("STALE_INPUT", f"Age {age}s exceeds limit {limit}s")
        if p.get("heartbeat_time") is not None:
            beat = parse_aware_datetime(p["heartbeat_time"], "heartbeat_time")
            if not 0 <= Decimal(str((now - beat).total_seconds())) <= limit:
                alert("BAD_HEARTBEAT", "Check heartbeat timing")

        def sequence(item):
            value = item.get("seq") if isinstance(item, dict) else item
            if not (type(value) is int or (isinstance(value, str) and value.isdecimal())):
                raise ContractError("INVALID_SEQUENCE", "Sequences must be nonnegative integers")
            if int(value) < 0:
                raise ContractError("INVALID_SEQUENCE", "Sequences must be nonnegative integers")
            return int(value)

        raw = p.get("sequences", [])
        if not isinstance(raw, list):
            raise ContractError("INVALID_SEQUENCE", "Supply sequences in arrival order")
        seqs = [sequence(s) for s in raw]
        if any(a >= b for a, b in zip(seqs, seqs[1:])):
            alert("OUT_OF_ORDER", "Non-increasing sequence")
        missing, overflow = [], False
        if seqs:
            start = sequence(p.get("expected_start_seq", seqs[0]))
            if start != seqs[0]:
                alert("START_MISMATCH", "Unexpected starting sequence")
            if max(seqs) - start > len(seqs) + 10000:
                overflow = True
                alert("SEQUENCE_GAP", "Sequence gap exceeds reporting capacity")
            else:
                missing = sorted(set(range(start, max(seqs) + 1)) - set(seqs))
                if missing:
                    alert("SEQUENCE_GAP", f"First missing sequence {missing[0]}")
        elif "expected_start_seq" in p:
            alert("NO_SEQUENCE", "Expected feed has no sequence observations")

        # Resolution and restart are separate authenticated records outside the worker.
        holds = _rows(p.get("existing_holds", []), "existing_holds")
        hold_ids = [_label(h, "hold_id", f"unidentified-{i}") for i, h in enumerate(holds)]
        for hold_id in dict.fromkeys(hold_ids):
            alert("UNCLOSED_HOLD", f"Hold {hold_id} requires external resolution")
        paused = bool(alerts)
        return {
            "status": "insufficient" if overflow else "ok",
            "counts": {"alerts": len(alerts), "missing_sequences": None if overflow else len(missing),
                       "active_holds": len(holds)},
            "units": {"age": "seconds"}, "next_owner": "QD" if paused else None,
            "paused": paused, "blocked": paused, "age_seconds": age,
            "missing_sequences": missing, "unresolved_hold_ids": hold_ids, "alerts": alerts,
            "first_failure": alerts[0] if alerts else None,
        }
    return _run_rm("rm_watch", payload, _impl)


def rm_tail(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute weighted VaR/ES (inverted CDF) and exact binomial forecast backtest."""
    def _impl(p: dict[str, Any]) -> dict[str, Any]:
        alpha = to_decimal(p.get("alpha"), "alpha")
        if not (_ZERO < alpha < _ONE):
            raise ContractError("INVALID_ALPHA", "alpha must be strictly between 0 and 1")
        var_val: Decimal | None = None
        es_val: Decimal | None = None
        if "losses" in p:
            losses = [to_decimal(x, "losses") for x in p["losses"]]
            if not losses:
                raise ContractError("EMPTY_LOSSES", "losses must be non-empty")
            raw_w = p.get("weights")
            weights = [to_decimal(w, "weights") for w in raw_w] if raw_w is not None else [_ONE] * len(losses)
            if len(weights) != len(losses) or any(w < _ZERO for w in weights) or sum(weights, _ZERO) <= _ZERO:
                raise ContractError("INVALID_WEIGHTS", "weights must be nonnegative with positive total")
            tot_w = sum(weights, _ZERO)
            pairs = sorted(zip(losses, [w / tot_w for w in weights]), key=lambda t: t[0])
            cum = _ZERO
            for loss_i, w_i in pairs:
                cum += w_i
                if cum >= alpha:
                    var_val = loss_i
                    break
            if var_val is None:
                var_val = pairs[-1][0]
            tail_excess = sum((w_i * max(_ZERO, loss_i - var_val) for loss_i, w_i in pairs), _ZERO)
            es_val = var_val + tail_excess / (_ONE - alpha)
        backtest: dict[str, Any] | None = None
        if "forecasts" in p:
            fcasts = p["forecasts"]
            if not fcasts:
                return {"status": "insufficient", "first_exception": make_exception("NO_MATURE_FORECASTS", "No mature forecasts supplied")}
            n_f = len(fcasts)
            exc = sum(1 for f in fcasts if to_decimal(f["realised"], "realised") > to_decimal(f["var"], "var"))
            p_hit = 1.0 - float(alpha)
            p_val = sum(math.comb(n_f, k) * (p_hit ** k) * ((1.0 - p_hit) ** (n_f - k)) for k in range(exc, n_f + 1))
            es_errs = [to_decimal(f["var"], "var") + max(_ZERO, to_decimal(f["realised"], "realised") - to_decimal(f["var"], "var")) / (_ONE - alpha) - to_decimal(f["es"], "es") for f in fcasts if "es" in f]
            backtest = {"observations": n_f, "strict_exceptions": exc, "upper_tail_pvalue": round(p_val, 10), "mean_es_score": (sum(es_errs, _ZERO) / Decimal(len(es_errs))) if es_errs else None}
        if var_val is None and backtest is None:
            return {"status": "insufficient", "first_exception": make_exception("MISSING_TAIL_INPUTS", "Provide losses or forecasts")}
        return {"status": "ok", "counts": {"losses": len(p.get("losses", [])), "forecasts": len(p.get("forecasts", []))}, "units": {"alpha": "fraction"}, "var": var_val, "es": es_val, "backtest": backtest}
    return _run_rm("rm_tail", payload, _impl)
