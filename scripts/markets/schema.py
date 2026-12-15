"""Fields shared by discovery and the strict market-replay parser."""

DESCRIPTION = (
    "Replay independent dated targets on one ordered multi-market event stream. "
    "Use raw contract terms and executable liquidity. Results are historical only."
)
INPUT_FIELDS = [
    "version",
    "base_currency",
    "instruments",
    "opening",
    "events",
    "max_rate_age_seconds",
    "max_mark_age_seconds",
    "final",
    "stop_after",
    "checkpoint",
    "checkpoint_digest",
    "artifact_locator",
]
REQUIRED_FIELDS = INPUT_FIELDS[:5]
WALLET = {"account", "venue", "collateral_pool", "settlement_account"}
COMMON = {
    "instrument",
    "market",
    "venue",
    "currency",
    "lot_size",
    "tick_size",
    "fee_rate",
    "tax_rate",
    "min_price",
    "max_price",
    "min_quantity",
    "open_at",
    "close_at",
    "fee_currency",
    "fee_decimals",
}
TERMS = {
    "EQUITIES": (
        "Raw shares or ETF units. Optional short_margin cash/share plus dated borrow event to short.",
        {"short_margin"},
    ),
    "INDICES": (
        "Reference only. Published level, methodology_version and dated constituent weights. No trades.",
        set(),
    ),
    "FUTURES": (
        "Require multiplier, expires_at, initial_margin and maintenance_margin per contract, "
        "delivery cash or physical. Optional settlement_decimals. Require settlement_times list for holdings "
        "across UTC dates, [] for no scheduled settlements. Real contract IDs only. "
        "Exit physically delivered contracts before the supplied notice deadline.",
        {
            "multiplier",
            "expires_at",
            "initial_margin",
            "maintenance_margin",
            "delivery",
            "settlement_decimals",
            "notice_at",
            "settlement_times",
        },
    ),
    "OPTIONS": (
        "Require underlying instrument ID, right call/put, style american/european, strike, "
        "multiplier (deliverable units per contract), expires_at, delivery cash/physical. "
        "Optional short_margin cash/contract. Physical delivery requires same-venue equity.",
        {"underlying", "right", "style", "strike", "multiplier", "expires_at", "delivery", "short_margin"},
    ),
    "CRYPTO_SPOT": (
        "Require base_asset. Currency is quote. Optional fee_currency in base or quote, "
        "maker_fee_rate, taker_fee_rate. Snapshot and numbered absolute/incremental L1 updates.",
        {"base_asset", "maker_fee_rate", "taker_fee_rate"},
    ),
    "PERPETUALS": (
        "Require multiplier, inverse boolean, initial_margin and maintenance_margin per contract, "
        "funding_times list of ISO instants. Currency is collateral. Multiplier is quote face for inverse "
        "and base units for linear. Optional liquidation_fee_rate. No assumed cross-wallet collateral.",
        {
            "multiplier",
            "inverse",
            "initial_margin",
            "maintenance_margin",
            "funding_times",
            "liquidation_fee_rate",
        },
    ),
    "PREDICTION": (
        "Require event_family, rule_version and close_at. Fully paid unit outcome prices in [0,1]. "
        "Optional complementary=true for a YES contract supporting NO bid/ask conversion.",
        {"event_family", "rule_version", "complementary"},
    ),
    "FX": (
        "Require base_asset and value_dates mapping approved joint-calendar session_id to UTC-offset "
        "settlement timestamp. Both currency legs settle together. Fees in currency unless specified.",
        {"base_asset", "value_dates"},
    ),
}
MARKETS = tuple(TERMS)
TRADING = "EQUITIES FUTURES OPTIONS CRYPTO_SPOT PERPETUALS PREDICTION FX"
ALL = " ".join(MARKETS)
EVENTS = {
    "target": (
        TRADING,
        "instrument account order_id version target_quantity order_type",
        "market requires price_bound, limit requires limit_price. Optional latency_us, inputs "
        "(past event IDs), group_id and queue_ahead for limits. Target is absolute signed units.",
    ),
    "quote": (
        TRADING,
        "instrument bid ask bid_size ask_size",
        "Fresh executable L1 depth. Optional price_source=book or auction. Spot crypto requires "
        "feed_seq and book_update snapshot/absolute/incremental. FX requires session_id. "
        "Prediction optional side=NO for a complementary book.",
    ),
    "trade": (
        TRADING,
        "instrument price size aggressor",
        "Resting limit at printed price. Aggressor buy/sell. Queue ahead consumes volume first. FX requires session_id.",
    ),
    "mark": (
        TRADING,
        "instrument price",
        "Independent valuation mark. Optional as_of, defaults to source_time or timestamp.",
    ),
    "rate": (
        ALL,
        "currency rate",
        "Base currency per unit. Optional as_of, defaults to source_time or timestamp.",
    ),
    "index": (
        "INDICES",
        "instrument price methodology_version weights effective_at return_convention",
        "Weights map constituent IDs to fractions. Timestamp is publication. Use price, gross_total or net_total.",
    ),
    "halt": (TRADING, "instrument", "Suspend fills."),
    "resume": (TRADING, "instrument", "Resume after halt. Require a fresh snapshot."),
    "gap": (TRADING, "instrument", "Invalidate feed. Require a fresh book snapshot."),
    "cancel": (TRADING, "order_id", "Cancellation requested. Exposure still exists."),
    "cancel_ack": (TRADING, "order_id", "Release only outstanding leaves."),
    "reject": (TRADING, "order_id", "Venue rejects remaining quantity."),
    "split": ("EQUITIES", "instrument ratio", "New shares per old. Off-grid adjustments fail."),
    "dividend": ("EQUITIES", "instrument amount_per_share due_at", "Optional withholding_rate."),
    "delist": ("EQUITIES", "instrument cash_per_share due_at", "Cash terms required."),
    "borrow": ("EQUITIES", "account instrument quantity", "Maximum authorised short inventory."),
    "recall": ("EQUITIES", "account instrument deadline", "Withdraw borrow and cover by deadline."),
    "variation": ("FUTURES", "instrument price", "Pay variation and reset basis."),
    "expiry": (
        "FUTURES OPTIONS",
        "instrument price",
        "Final futures price or official option underlying settlement price.",
    ),
    "exercise": (
        "OPTIONS",
        "account instrument quantity price",
        "Early long exercise, price is underlying.",
    ),
    "assignment": (
        "OPTIONS",
        "account instrument quantity price",
        "Early short assignment, price is underlying.",
    ),
    "option_adjust": (
        "OPTIONS",
        "instrument strike multiplier price",
        "Replace deliverable and option mark after cancelling working orders.",
    ),
    "funding": (
        "PERPETUALS",
        "instrument rate",
        "Apply signed funding on the current mark at a scheduled time.",
    ),
    "liquidation": (
        "PERPETUALS FUTURES",
        "account instrument bid ask bid_size ask_size",
        "Executable close of a whole position in a maintenance breach.",
    ),
    "dispute": ("PREDICTION", "instrument rule_version", "Suspend the event family pending resolution."),
    "resolve": (
        "PREDICTION",
        "instrument rule_version payout due_at",
        "Payout per unit under dated terms.",
    ),
    "void": ("PREDICTION", "instrument rule_version payout due_at", "Supply the contract refund per unit."),
    "settle": (ALL, "obligation_id", "Post all matured legs once."),
    "cash_flow": (
        ALL,
        "account venue currency amount reason",
        "Signed external, interest, borrow_fee, tax or financing.",
    ),
    "transfer": (
        ALL,
        "account venue currency amount destination due_at",
        "Positive quantity to a named destination wallet.",
    ),
}
OPTIONAL = {
    "target": "price_bound limit_price latency_us inputs group_id queue_ahead",
    "trade": "session_id",
    "quote": "price_source feed_seq book_update session_id side",
    "rate": "as_of",
    "mark": "as_of",
    "dividend": "withholding_rate",
}
BASE_EVENT = {"kind", "timestamp", "event_id", "sequence", "source_time", "received_at", "ready_at"}


def market_schema(market=None):
    """Return only the requested products' terms and applicable events."""
    if isinstance(market, (list, tuple)):
        selected = tuple(dict.fromkeys(code.upper() for code in market)) or MARKETS
    else:
        selected = MARKETS if market is None else (market.upper(),)
    if any(key not in TERMS for key in selected):
        raise ValueError("Unknown market")
    return {
        "required": list(REQUIRED_FIELDS),
        "optional": INPUT_FIELDS[len(REQUIRED_FIELDS) :],
        "time": "ISO 8601 with UTC offset, up to microseconds. Ordered by timestamp. Equal timestamps require increasing "
        "integer sequence. Optional source_time <= received_at <= ready_at <= timestamp.",
        "units": "Prices in quoted units, signed quantities in shares, contracts or base assets. "
        "Rates as fractions. Exact decimals returned as strings. Distinct instrument ID per listing.",
        "instruments": "Rows require instrument, market, venue, currency. Trades require positive tick_size, "
        "lot_size. Optional min_price, max_price, min_quantity, open_at, close_at, fee_rate, "
        "tax_rate, fee_decimals. Fee and tax default to zero. Fees on absolute notional.",
        "terms": {key: TERMS[key][0] for key in selected},
        "wallet": "Use account and venue, optional collateral_pool and settlement_account default to "
        "'default'. Instruments imply venue. Each wallet has distinct cash and collateral.",
        "opening": "timestamp, cash[{wallet fields,currency,amount}]. Optional positions[{wallet fields,"
        "instrument,quantity,basis for futures/perpetuals}], marks[{instrument,price,as_of?}], "
        "rates[{currency,rate,as_of?}], obligations[{obligation_id,due_at,legs:[cash rows]}], "
        "orders[{order_id,wallet fields,instrument,signed_quantity,order_type,limit_price,"
        "timestamp,sequence?,pending_cancel?,queue_ahead?}], borrows[{wallet fields,instrument,quantity}]. "
        "Spot FX and crypto inventory is base-asset cash. Supply rates for all valued currencies.",
        "events": {
            kind: f"{fields}. {help_text}"
            for kind, (assets, fields, help_text) in EVENTS.items()
            if set(selected).intersection(assets.split())
        },
        "event_keys": "Every event requires kind, event_id and timestamp. For new obligations, settle by "
        "obligation_id equal to triggering event_id, or execution_id for FX, or event_id:position index "
        "for corporate distributions. Use the emitted IDs.",
        "execution": "Submission FIFO, subsequent executable quotes and passive prints only. Delayed prints and "
        "quotes must originate after eligibility. Protected market IOC, crossing "
        "limits persist until filled or cancelled. No inferred liquidity. Quote updates carry newly "
        "executable quantity. Price bounds and dated collateral terms required.",
        "controls": "Optional max_rate_age_seconds and max_mark_age_seconds restrict valuation at every step. "
        "stop_after is a positive event count. Use final=false for a partial chunk. Resume with "
        "the same terms and opening, prior checkpoint, independently retained checkpoint_digest "
        "and remaining events. Overlap must match prior event digests in order up to the boundary. "
        "Every checkpoint is historical only. A digest alone does not authenticate the producer.",
        "result": "Historical status and complete flag, opening_state, ending_state, trace, checkpoint and digest. "
        "net_pnl is the change in chunk equity less external flows translated at event-time rates. "
        "Replay the entire request for independent validation. Errors return no partial checkpoint.",
        "limits": "No live trading, bar-path inference, inferred contract rules, automatic margin transfer, "
        "naked shorts without terms, general physical futures delivery or unpriced terminal positions.",
    }
