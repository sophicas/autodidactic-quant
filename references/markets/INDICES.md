# Index benchmarks

[Markets](INDEX.md) · Pair with the instrument actually simulated.

| Role | Additional work before handoff |
|---|---|
| RD / RA | Choose the named series, currency, price, gross total or net total return, and whether it is a signal, reference or replication target. |
| DE | Capture dated methodology, rebalance announcements, effective membership, weights, divisor adjustments, tax convention, close, publication and revision times. Current members cannot reconstruct the historical universe. |
| QR | Match performance conventions. Define which released value can enter each decision. For a reconstruction, specify weights available before the return interval and action treatment. |
| QD | Keep index-level observations out of the execution ledger. Implement an ETF, futures contract or feasible basket under its own market sheet. Align implementation lag, distributions, tracking costs and rolls. |
| MV | Reconstruct a rebalance date and a publication delay. Separate methodology changes, timing, tracking difference and costs. |
| PM / RM | Evaluate the actual proxy's holdings, basis, liquidity, currency and margin. Show tracking error from the matched active return series. |
