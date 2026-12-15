# Listed options

[Markets](INDEX.md) · Add the underlying or settlement leg's own sheet.

| Role | Additional work before handoff |
|---|---|
| RD / RA | Separate a view on underlying direction, volatility, skew or time decay. Name the hedge policy and alternative. |
| DE | Key by underlying, expiry, strike, call/put, exercise style, multiplier, deliverable and settlement convention. Match simultaneous underlying and option quotes, size, dividends, rates and adjustment notices. |
| QR | Freeze maturity and strike selection, stale and crossed quote rules, surface construction and hedge clock. European pricing assumptions need justification for early-exercise rights. Flag impossible quotes and failed implied-volatility solves. |
| QD | Use appropriate bid/ask and depth. Debit premium once. Branch on expiry, assignment, early exercise, adjusted deliverable and cash versus physical settlement. Value resulting underlying positions separately. |
| MV | Hand-calculate intrinsic value and reconcile exercise and cash flows. Compare delta against a small independent bump. Test a spread with one leg unavailable. |
| PM / RM | Aggregate signed delta, gamma and vega with shock units. Fully reprice large joint moves in spot, volatility, time and liquidity. Check margin, assignment cash, exercise deadlines and hedge failures. |
