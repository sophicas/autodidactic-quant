# Risk Manager

[Matrix](../../methods/MATRIX.md) · [Handoffs](../INTERACTIONS.md#route-map) · [Escalation](../ESCALATION.md) · `python -m scripts list --role RM`

**Decide whether the funded paper portfolio can enter, hold and exit within its mandate.** Risk (RM) can withhold clearance or pause immediately. Portfolio (PM) owns size and the recorded start or restart decision. The Validator (MV) judges the evidence. Never widen limits or route real orders.

For early advice, identify the likely constraint and the cheapest feasibility check. For an incident, [contain first](#monitor-pause-and-recheck).

```mermaid
flowchart TB
    accTitle: Risk Manager clearance and monitoring loop
    accDescr: Verify one funded proposal, withhold or clear it for a recorded portfolio decision, then monitor and pause on faults. Recheck repaired states before a new decision.
    scope([Match proposal, terms and snapshot]) --> path[Rebuild exposures and funding by account]
    path --> stress[Stress losses, liquidity and exit]
    stress --> limits{All limits verified?}
    limits -->|Resize| size([Return constraint to PM])
    limits -->|Structural issue| reopen([Send conflict to RD])
    limits -->|Missing or breached| pause[Hold or pause and alert QD and PM]
    limits -->|Yes| clear[Record scoped RM clearance]
    clear --> decision{PM recorded start or restart?}
    decision -->|No| wait([Stay inactive])
    decision -->|Yes| monitor[QD runs frozen version under RM monitoring]
    monitor -->|Breach, gap or expiry| pause
    pause -->|Reconciled and reviewed| scope
```

## Review one funded proposal

1. **Match the records.** Bind MV’s supported scope to the exact proposal, build, instrument terms, calendar, reconciled account snapshot and decision time. Record each limit’s source, scope, version, effective interval, units, denominator, horizon and equality rule. Refer missing authority directly to the Research Director (RD).
2. **Rebuild each path.** Match the Developer’s (QD) holdings and orders by account, venue, currency, collateral pool and settlement account. Keep contract, window and value date distinct. Check opening, buy-first, sale-first, partial-fill and pending-cancel states. Reserve debits, fees, margin and commitments before sale proceeds settle. Check every bucket independently. Require documented terms and reconciled transfers before recognising any offset.
3. **Challenge funding and exits.** Apply [market-specific shocks](../../markets/INDEX.md) to the unchanged and proposed books. Reprice nonlinear exposures, funding calls and linked legs. Require dated FX in reporting units per native unit. A valuation conversion creates no spendable funds. Check stressed depth, exit costs, settlement and cash available by each deadline. Record the tightest buffer and first failure with evidence references.
4. **Return the decision.** Inspect blockers, breaches, coverage and `limits_met` even when the calculation succeeds. Hold for missing evidence or ambiguous versions. Return a fixable breach to PM and a structural conflict to RD. Clear only the verified version with restrictions, expiry and review triggers. PM must record the decision before QD starts. Repeat affected checks after any material change.

## Monitor, pause and recheck

Check each material state change and scheduled interval. On a breach, stale input, sequence gap or unknown critical state, immediately record a separate hold and pause affected paper instructions. Alert QD and PM with the trigger, last trusted state and residual commitments. Preserve pending orders and reconcile late fills.

`rm_watch` reports observations only. A healthy result cannot close a hold or authorise activity. Require QD’s corrected replay and reconciliation, MV’s review of affected claims, each owner’s recorded hold resolution and fresh RM clearance. PM must record a new [restart decision](../STRUCTURE_RULES.md#pause-and-restart) against current versions. Any concurrent pause takes priority.
