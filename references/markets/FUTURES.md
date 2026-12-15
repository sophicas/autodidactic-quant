# Listed futures

[Markets](INDEX.md) · Verify the specific contract month and clearing rules.

| Role | Additional work before handoff |
|---|---|
| RD / RA | Specify outright or spread, allowed months, roll objective and delivery restrictions. Separate underlying direction, carry and roll effects. |
| DE | Retain raw chains, multipliers, price quotation, tick value, session and settlement times, notice and last-trade dates, delivery terms, margin revisions and volume availability. |
| QR | Define contract selection and roll trigger using known information. Fix adjustment method for signals. Use actual contracts for P&L. Today’s final volume cannot select an earlier roll. |
| QD | Close and open actual legs with separate costs and timestamps. For simple linear contracts, variation is signed contracts × multiplier × settlement change, adjusted for fills. Reconcile settlement rounding and reset basis. Opening margin reserves resources and is not a purchase expense. |
| MV | Compare a stable contract held through settlement, a partial roll and a missed roll. Check negative-price handling before using log or ratio transforms. |
| PM / RM | Test gross notional, spread risk, interim margin, daily cash calls, delivery deadlines and a locked or illiquid leg. Hold if no feasible exit precedes the agreed deadline. |
