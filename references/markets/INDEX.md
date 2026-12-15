# Choose the market for each leg

[Assignment matrix](../methods/MATRIX.md) · [Clocks](../methods/HORIZONS.md) · [Questions](../roles/ESCALATION.md)

Load one sheet per **instrument type**, including any benchmark, hedge, collateral or conversion that changes the answer. Each sheet adds role-specific checks to the common runbook. Confirm venue terms and historical effective dates for every study.

Inspect `python -m scripts describe market_replay --market CODE` for the exact terms and supported events. Keep one dated ledger for all legs. Indices are reference inputs. Use the actual proxy’s rules for fills. Require separate historical-only flags for expired terms and exclude them from new orders.

| Market | Code | Key distinction | Minimum test |
|---|---|---|---|
| [Equities and ETFs](EQUITIES.md) | `EQUITIES` | Price versus total return | Split and dividend reconciliation |
| [Index benchmarks](INDICES.md) | `INDICES` | Published level versus tradable proxy | Membership and publication replay |
| [Listed futures](FUTURES.md) | `FUTURES` | Continuous series versus expiring contracts | Roll and variation cash |
| [Listed options](OPTIONS.md) | `OPTIONS` | Premium, payoff and delivery | Exercise and assignment branch |
| [Crypto spot](CRYPTO_SPOT.md) | `CRYPTO_SPOT` | Venue book and currency balances | Gap recovery and fee currency |
| [Perpetual swaps](PERPETUALS.md) | `PERPETUALS` | Linear versus inverse settlement | Funding and maintenance at the boundary |
| [Prediction markets](PREDICTION.md) | `PREDICTION` | Closing, determination and payment | Shared outcome and disputed settlement |
| [Spot FX](FX.md) | `FX` | Two currencies and value dates | Conversion direction and cash availability |

**Multiple legs.** Keep each leg's clock and ledger. Evaluate the joint decision at the latest required input availability. Simulate feasible fills separately. Apply the same FX convention, align valuations, eliminate internal transfers, reconcile combined capital and stress missing or delayed legs before crediting offsets. A benchmark level cannot fill a hedge.

## Cash and collateral across markets

- **Reference rate.** Match currency, effective period, publication time, revision and day count. Separate a rate known when deciding from interest realised later. Use the source's actual compounding and holiday convention.
- **Funded cash.** Identify spendable, unsettled and pledged amounts, actual credited yield, borrowing rate, fees and withdrawal timing. Apply each cash flow once. The benchmark rate need not be attainable. A fund, bill or deposit with separate investment terms needs its own applicable sheet or admission check.

## Adding a market

Obtain point-in-time terms, price and quantity units, events, cash and settlement rules, historical availability and rights. Specify a normal trade, a boundary failure and an adverse exit. DE verifies the source, QR the comparison, QD the ledger, MV the independent calculation and RM any proposed exposure. Route material unresolved terms to RD. Keep work descriptive until the necessary checks pass.
