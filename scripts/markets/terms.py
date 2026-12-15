"""Strict input rules for the supported historical contract profiles."""

import re
from datetime import timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import NamedTuple

from scripts.core.contracts import ContractError, parse_aware_datetime, to_decimal
from .schema import COMMON, TERMS


ZERO = Decimal(0)
ONE = Decimal(1)
SPOT = {"CRYPTO_SPOT", "FX"}
MARGIN = {"FUTURES", "PERPETUALS"}


class Incomplete(ContractError):
    """A historical record or approved term is absent."""


class Wallet(NamedTuple):
    account: str
    venue: str
    collateral_pool: str
    settlement_account: str


def fields(row, required=(), allowed=None):
    if not isinstance(row, dict):
        raise ContractError("OBJECT_REQUIRED", "Expected a JSON object")
    if any(not isinstance(k, str) for k in row):
        raise ContractError("INVALID_KEY", "Keys must be strings")
    missing = set(required) - row.keys()
    if missing:
        raise ContractError("MISSING_FIELD", "Missing " + ", ".join(sorted(missing)))
    if allowed is not None:
        unknown = row.keys() - set(allowed)
        if unknown:
            raise ContractError("UNSUPPORTED_FIELD", "Unexpected " + ", ".join(sorted(unknown)))


def rows(container, key):
    data = container.get(key, [])
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise ContractError("INVALID_ROWS", f"{key} requires a list of objects")
    return data


def text(value, key):
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        raise ContractError("INVALID_ID", f"{key} requires a nonempty trimmed string")
    return value


def flag(row, key, default=False):
    value = row.get(key, default)
    if type(value) is not bool:
        raise ContractError("NOT_BOOLEAN", f"{key} must be a boolean")
    return value


def number(value, key, *, positive=False, unsigned=False, rate=False):
    value = to_decimal(value, key)
    if len(value.as_tuple().digits) > 80 or abs(value.as_tuple().exponent) > 100:
        raise ContractError("INVALID_SCALE", f"Unrepresentable scale for {key}")
    if (positive and value <= 0) or (unsigned and value < 0) or (rate and not 0 <= value <= 1):
        raise ContractError("INVALID_VALUE", f"Invalid {key}")
    return value


def integer(value, key, minimum=0, maximum=None):
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise ContractError("INVALID_INTEGER", f"Invalid integer {key}")
    return value


def time(value, key="timestamp"):
    if isinstance(value, str) and re.search(r"[.,]\d{6}\d+", value):
        raise ContractError(
            "TIME_PRECISION", "Use microsecond precision and sequence for sub-tick ordering"
        )
    return parse_aware_datetime(value, key).astimezone(timezone.utc)


def wallet(row, terms=None):
    venue = terms["venue"] if terms else text(row.get("venue"), "venue")
    if row.get("venue", venue) != venue:
        raise ContractError("VENUE_MISMATCH", "Instrument and wallet venues differ")
    return Wallet(
        text(row.get("account"), "account"),
        venue,
        text(row.get("collateral_pool", "default"), "collateral_pool"),
        text(row.get("settlement_account", "default"), "settlement_account"),
    )


def rounded(value, terms, key):
    return value.quantize(ONE.scaleb(-terms[key]), rounding=ROUND_HALF_UP) if key in terms else value


def market_price(terms, value, field="price", *, grid=False):
    price = number(value, field)
    market = terms["market"]
    if market == "PREDICTION":
        if not 0 <= price <= 1:
            raise ContractError("BINARY_PRICE", "Price outside [0,1]")
    elif market != "FUTURES" and (price < 0 or (not price and market != "OPTIONS")):
        raise ContractError("BAD_PRICE", f"Invalid price for {market}")
    if grid:
        if price % terms["tick_size"]:
            raise ContractError("PRICE_INCREMENT", f"{field} outside the tick grid")
        if price < terms.get("min_price", price) or price > terms.get("max_price", price):
            raise ContractError("PRICE_LIMIT", f"{field} outside the executable range")
    return price


def quantity(terms, value):
    q = number(value, "quantity")
    if q % terms["lot_size"]:
        raise ContractError("QUANTITY_INCREMENT", "Quantity outside the lot grid")
    return q


def parse_terms(raw):
    fields(raw, {"instrument", "market", "venue", "currency"})
    market = text(raw["market"], "market").upper()
    if market not in TERMS:
        raise ContractError("UNKNOWN_MARKET", f"Unsupported product {market}")
    fields(raw, allowed=COMMON | TERMS[market][1])
    t = dict(sorted(raw.items()), market=market)
    for key in (
        "instrument",
        "venue",
        "currency",
        "fee_currency",
        "base_asset",
        "event_family",
        "rule_version",
        "underlying",
        "style",
        "right",
        "delivery",
    ):
        if key in t:
            text(t[key], key)
    if market != "INDICES":
        fields(t, {"tick_size", "lot_size"})
    else:
        fields(t, allowed={"instrument", "market", "venue", "currency", "open_at", "close_at"})
    for key in ("open_at", "close_at", "notice_at", "expires_at"):
        if key in t:
            t[key] = time(t[key], key)
    for key in (
        "lot_size",
        "tick_size",
        "min_quantity",
        "initial_margin",
        "maintenance_margin",
        "short_margin",
        "multiplier",
        "strike",
    ):
        if key in t:
            t[key] = number(t[key], key, positive=True)
    for key in ("min_price", "max_price"):
        if key in t:
            t[key] = market_price(t, t[key], key)
    for key in ("fee_rate", "tax_rate", "maker_fee_rate", "taker_fee_rate", "liquidation_fee_rate"):
        if key in t:
            t[key] = number(t[key], key, rate=True)
    for key in ("fee_decimals", "settlement_decimals"):
        if key in t:
            integer(t[key], key, maximum=30)
    if "min_price" in t and "max_price" in t and t["max_price"] < t["min_price"]:
        raise ContractError("INVALID_BAND", "Maximum price below minimum")
    if market in SPOT:
        fields(t, {"base_asset"})
    if "fee_currency" in t:
        if market == "CRYPTO_SPOT" and t["fee_currency"] not in {t["currency"], t["base_asset"]}:
            raise ContractError("FEE_CURRENCY", "Spot crypto fees require quote or base currency")
        if market not in SPOT and t["fee_currency"] != t["currency"]:
            raise ContractError("FEE_CURRENCY", "Use the contract settlement currency")
    if market in SPOT:
        if t["base_asset"] == t["currency"]:
            raise ContractError("BAD_PAIR", "The two currencies must differ")
    if market in MARGIN:
        fields(t, {"initial_margin", "maintenance_margin", "multiplier"})
        if t["maintenance_margin"] > t["initial_margin"]:
            raise ContractError("BAD_MARGIN", "Maintenance exceeds initial margin")
    if market in {"FUTURES", "OPTIONS"}:
        fields(t, {"expires_at", "delivery"})
        if t["delivery"] not in {"cash", "physical"}:
            raise ContractError("DELIVERY", "Require cash or physical delivery")
        t.setdefault("close_at", t["expires_at"])
        if t["close_at"] > t["expires_at"]:
            raise ContractError("BAD_EXPIRY", "Trading cannot extend beyond expiry")
    if "open_at" in t and "close_at" in t and t["open_at"] >= t["close_at"]:
        raise ContractError("BAD_SESSION", "Invalid trading window")
    if "settlement_times" in t:
        if not isinstance(t["settlement_times"], list):
            raise ContractError("SETTLEMENT_CALENDAR", "Require a list of settlement times")
        times = [time(x, "settlement_time") for x in t["settlement_times"]]
        if times != sorted(set(times)) or any(x >= t["expires_at"] for x in times):
            raise ContractError("SETTLEMENT_CALENDAR", "Require ordered settlements before expiry")
        t["settlement_times"] = times
    if market == "FUTURES" and t["delivery"] == "cash" and "notice_at" in t:
        raise ContractError("BAD_NOTICE", "Notice deadlines require physical delivery")
    if market == "FUTURES" and t["delivery"] == "physical":
        fields(t, {"notice_at"})
        if t["notice_at"] > t["expires_at"]:
            raise ContractError("BAD_NOTICE", "Notice must precede or coincide with expiry")
    elif market == "OPTIONS":
        fields(t, {"right", "style", "underlying", "strike", "multiplier"})
        if t["right"] not in {"call", "put"} or t["style"] not in {"american", "european"}:
            raise ContractError("OPTION_TERMS", "Unsupported right or style")
    elif market == "PREDICTION":
        fields(t, {"event_family", "rule_version", "close_at"})
        flag(t, "complementary")
    elif market == "PERPETUALS":
        fields(t, {"funding_times", "inverse"})
        flag(t, "inverse")
        if not isinstance(t["funding_times"], list):
            raise ContractError("FUNDING_CALENDAR", "Require a funding_times array")
        times = [time(f, "funding_time") for f in t["funding_times"]]
        if times != sorted(set(times)):
            raise ContractError("FUNDING_CALENDAR", "Require unique ordered funding times")
        t["funding_times"] = times
    elif market == "FX":
        if not isinstance(t.get("value_dates"), dict) or not t["value_dates"]:
            raise ContractError("VALUE_DATES", "Supply joint-calendar FX value dates")
        fields(t["value_dates"])
        t["value_dates"] = {
            text(session, "session"): time(ts, "value_date")
            for session, ts in sorted(t["value_dates"].items())
        }
    return t


def instrument_table(payload):
    fields(payload, {"instruments"})
    specs = rows(payload, "instruments")
    table = {}
    for row in specs:
        t = parse_terms(row)
        if t["instrument"] in table:
            raise ContractError("DUPLICATE_INSTRUMENT", "Use a distinct ID per listing and contract")
        table[t["instrument"]] = t
    if not table:
        raise ContractError("NO_INSTRUMENTS", "Require a nonempty instrument table")
    for t in table.values():
        if t["market"] == "OPTIONS":
            u = table.get(t["underlying"])
            if u is None or u["market"] not in {"INDICES", "EQUITIES"} or u["currency"] != t["currency"]:
                raise ContractError("UNDERLYING", "Require a registered same-currency equity or index")
            if t["delivery"] == "physical" and (u["market"] != "EQUITIES" or u["venue"] != t["venue"]):
                raise ContractError("PHYSICAL_DELIVERY", "Physical delivery requires same-venue shares")
    return table
