# Equities and ETFs

[Markets](INDEX.md) · Use for cash shares, including exchange-traded funds.

| Role | Additional work before handoff |
|---|---|
| RD / RA | Name the eligible listing, investable universe, dividend treatment and benchmark. For ETFs separate tracking, premium or discount to NAV, and constituent exposure. |
| DE | Join historical listing IDs, eligibility, suspensions, delistings and ticker changes. Retain unadjusted tradable prices and dated split, rights, merger and cash distribution terms. Record announcement, ex, effective and pay dates separately. |
| QR | Choose raw, split-adjusted or total-return inputs. Declare how the rolling window treats an action known today. Prevent a later adjustment changing past signals. Specify borrow availability and recall for shorts. |
| QD | Adjust holdings and open instructions per event terms. Book eligible distributions as receivables, then convert to cash once paid. Fill from eligible quotes or auction rules. Do not trade at NAV or deduct embedded fund expenses twice. |
| MV | Replay the ex-date and a vanished security. Compare the total-return path with raw holdings plus cash. Trace a missing terminal value before accepting a survivor-only comparison. |
| PM / RM | Aggregate issuer and fund overlap using holdings known then. Stress spread widening, stale NAV, halts, borrow loss and delayed cash. |
