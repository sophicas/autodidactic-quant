# Quantitative Developer

[Matrix](../../methods/MATRIX.md) · [Handoffs](../INTERACTIONS.md#route-map) · [Escalation](../ESCALATION.md) · `python -m scripts list --role QD`

**Paper only.** QD implements and reconciles. MV independently validates. Route data defects to DE, design gaps to QR and unresolved questions directly to the Research Director. Start at A for a new test, B for a disputed result or C immediately for an active incident.

```mermaid
flowchart TB
    accTitle: Developer replay and paper controls
    accDescr: Replay frozen inputs, repair defects and submit to independent validation. Paper activity also requires a reconciled book, cleared holds, allocation, risk clearance and a recorded PM decision.
    build([Replay frozen baseline and candidate]) --> path{Review path?}
    path -->|Defect| repair[Pause affected work and version repair]
    repair --> build
    path -->|Research only| review[Independent MV review]
    path -->|Paper candidate| book[Reconcile simulator and local book]
    book -->|Mismatch| repair
    book -->|Verified| review
    review -->|Defect| repair
    review -->|Paper validated| gates[Owners resolve holds, PM allocates, RM clears]
    gates --> decision{PM recorded start or restart?}
    decision -->|No| wait([Remain inactive])
    decision -->|Yes| monitor[Monitor approved paper instructions]
    monitor -->|Incident| repair
    monitor -->|PM retires| close([Reconcile to flat and record closure])
```

## A. Build one reproducible comparison

1. Freeze the release, terms, calendar, opening wallets, obligations, orders, build, seeds, target versions, variants and stop rule. Hand-check one decision through cash. Keep protected evaluation with the named custodian.
2. Run `market_replay` on baseline then candidate with matched clocks, funding, costs and liquidity. Separate signal and listing. Check source availability, explicit tie order, latency, partial fills, cancellations and settlement. Stop on unsupported terms or exhausted allowance.
3. Compare ordered events before totals. Verify a clean run against a checkpoint resumed at a known boundary using the separately retained digest. Keep failures, exclusions and prior exposure with the trial record.
4. Give MV the exact request and result references for `mv_market_check`. The custodian sends protected outputs directly to MV. Report developer checks as self-review. Historical success grants no paper authority.

## B. Isolate a defect and prove the repair

- Pause affected activity first. Find the earliest differing release, target, order, fill, fee or balance. Trace every dependent run and book.
- Demonstrate the failure on the prior version. Version the repair, rerun that test, a nearby boundary and affected comparisons. Return both references to MV. Seek fresh confirmation for choices informed by protected results.

## C. Operate, reconcile or retire a paper version

1. **Contain.** QD or RM records `pause` immediately. Preserve messages, stop new instructions and notify PM and RM. A cancellation request leaves exposure until confirmed.
2. **Reconcile.** Run `qd_reconcile_book` at one cutoff against complete simulator and local snapshots. Include late fills, working orders, terminal outcomes and unpaid obligations. Report residual exposure to PM and RM. Record `reconcile` with repair evidence after an incident.
3. **Wait for authority.** Follow the [decision policy](../../../scripts/control/policy.py). Require independent MV validation, each hold owner’s resolution, PM allocation and current RM clearance. Only PM may record `start` or `restart` against current decisions. While active, record `instruct` only for unused approved order IDs.
4. **Retire.** After PM records `retire`, verify terminal outcomes, late reports and final cash. QD records `close` only with a fresh flat reconciliation and no outstanding instructions, liabilities or holds.

### Reconciliation inputs

- Keep the original `opening` with `as_of`, settled `cash_balances`, `positions` and unpaid `obligations` before the first fill. A first snapshot without fills or payments can establish this opening. Carry all fills, dispositions and settlement receipts forward.
- For fills or spot inventory, supply `instruments` from the DE release. On the desk use that release job as `source`. Record the execution price, signed quantity, charged fee including zero, receipt timestamp and any earlier `executed_at`. Provide `liquidity` for maker fees. Open margin contracts need `basis` and tied executions need distinct integer `sequence` values.
- A deferred fill needs `settlement_date` and `obligation_id`. Match every pending leg by wallet, ID, `fill_id`, signed amount and `due_at`. For FX supply `session_id` and `base_obligation_id` as well. Book spot inventory in the base wallet. Record payments in `settlements` with obligation ID and actual payment `timestamp`. Both FX legs settle together on the value date.
- Reconcile ending balances separately from RM funding paths. Escalate unexplained cash, inventory or lifecycle events. Never change the opening to force agreement.
