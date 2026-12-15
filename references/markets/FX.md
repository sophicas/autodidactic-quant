# Spot foreign exchange

[Markets](INDEX.md) · Distinguish deliverable spot from a rolling broker position.

| Role | Additional work before handoff |
|---|---|
| RD / RA | Name base and quote currencies, reporting currency, settlement type and exposure or carry hypothesis. |
| DE | Record executable side, venue, timestamps, pair precision, holiday calendars, value dates, fixing availability, funding terms, account conversion and settlement status. |
| QR | Define bid/ask inversion, synchronisation limits, rollover cutoffs and return denominator. Use product-specific value dates. Never assume identical holiday treatment across currencies. |
| QD | A purchase of q base at ask a creates +q base and −qa quote before fees. Selling uses bid. Invert a bid/ask pair as 1/ask and 1/bid. Revalue balances once. Apply dated financing only for the correct product and rollover interval. |
| MV | Reconcile both legs and third-currency fees. Check a holiday shift and an asymmetric quote. Compare conversion paths at the same timestamp. |
| PM / RM | Aggregate each currency across pairs. Stress gaps, missed settlement, unavailable proceeds, conversion spreads and separate funding needs before offsetting positions. |
