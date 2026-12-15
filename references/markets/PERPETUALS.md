# Perpetual swaps

[Markets](INDEX.md) · Use the dated venue formula and collateral mode.

| Role | Additional work before handoff |
|---|---|
| RD / RA | Specify contract type, quote, collateral and settlement asset. Separate price exposure from basis and funding income. |
| DE | Capture index, mark, last trade, order book, rate forecasts versus final rates, funding instants, multiplier, caps, margin tiers, maintenance mode, liquidation and fee terms. |
| QR | Fix the observation clock, position eligibility at funding and treatment of rate revisions. Test carry net of both legs, execution, financing and missed hedges. |
| QD | For signed base units q, linear price P&L is q × (exit − entry). For signed inverse USD face F, coin P&L is F × (1/entry − 1/exit). Convert collateral separately. If positive funding charges longs, signed funding cash is −rate × signed value at the funding mark, q × mark or F / mark respectively. |
| MV | Reverse direction and funding sign. Test fills just before and after funding. Distinguish mark-based margin triggers from executable prices. Never infer intra-bar ordering from a close. |
| PM / RM | Recompute available collateral, tier changes and liquidation path for isolated and cross-margin terms. Stress collateral devaluation, basis divergence, funding jumps and one-sided fills. |
