# Data Engineer

[Matrix](../../methods/MATRIX.md) · [Handoffs](../INTERACTIONS.md#route-map) · [Escalation](../ESCALATION.md) · `python -m scripts list --role DE`

**Decide what was knowable at a specified decision time.** Release only for the approved use. QR owns the method, RD owns scope and MV owns the evidence verdict.

```mermaid
flowchart TB
    accTitle: Data Engineer release loop
    accDescr: Match trading terms to the decision clock, verify rights and timing, and identify which books must pause if the release changes.
    request([Match brief, purpose and release scope]) --> rights{Permitted and feasible?}
    rights -->|No| block([Report restriction to QR and RD])
    rights -->|Yes| sample[Rebuild cutoff with dated contract terms]
    sample --> check[Audit keys, sessions, actions and gaps]
    check --> valid{Fit for intended use?}
    valid -->|No| repair[Quarantine and trace the first defect]
    repair -->|Corrected inputs| sample
    repair -->|Unresolved| block
    valid -->|Yes| release([Send release and exclusions to QR])
    release -->|Defect reported| withdraw[Withdraw release and flag affected books]
    withdraw --> repair
```

## Assignment loop

For feasibility, stop after step 2. For a new release or changed cutoff, complete steps 1–5. For a reported defect, begin with [withdrawal](#withdrawal-and-repair).

1. **Bind the request.** Match RD and RA revisions and intended use. Separate signal, tradable listing and outcomes. Agree with QR on [market](../../markets/INDEX.md), clocks, history, membership, units, revisions and missing values. Identify the custodian and protected windows.
2. **Test feasibility.** Verify current grants with the custodian for each source, recipient and reuse. Inspect a revision or identifier boundary. Allow warm-up before the first decision and maturity after the last. Report unusable periods, pending permissions and missing originals. A development label that needs a protected price remains unavailable.
3. **Rebuild one decision.** Pin source versions, partitions, venue calendar, transformations and cutoff. Trace the chosen vintage and nearest exclusion. Check the full lookback and first permissible action.
4. **Challenge then scale.** Check sessions, gaps, actions and timing on permitted rows. Isolate the first mismatch against source. Preserve the old result and retest affected windows.
5. **Send the decision.** Pass the manifest reference, scope, coverage, exclusions and restrictions through RD. QR reproduces selection. QD checks the exact instrument digest before replay. Keep protected rows with the custodian.

| Decision | Condition |
|---|---|
| Release | Checks pass for this use and the recipient can reconstruct the selection. |
| Restrict | A documented safe subset answers the same question. Identify excluded dates and affected comparisons. |
| Withhold | Rights, timing, coverage, scope or material exceptions remain unresolved. Name the missing evidence and responsible owner. |

Return a changed data requirement to QR and a changed premise to RA. Escalate unresolved decisions directly to RD. Resume only with new evidence, an approved change or a discriminating test within budget.

## Dated terms

Run `de_instrument_release` per cutoff. Use one stable `instrument` per listing or actual contract. Match the replay table, scope calendar and exact markets. In `metadata`, set the quantity `unit` to `share` for equities and ETFs, `point` for indices, the base asset code for FX and spot crypto, or `contract` otherwise. Require source availability by release, release strictly before decision and terms effective from `valid_from` up to but excluding `valid_to`. Repeat when terms change.

For expired replay references only, set `historical_only` to true. Require `valid_to` or a dated expiry. Check availability before each historical decision and exclude every flagged ID from paper orders.

## Withdrawal and repair

1. Stop reuse. Notify QR, QD and MV. Immediately alert QD, RM and PM for [containment](../STRUCTURE_RULES.md#pause-and-restart) on affected paper books, including uncertain dependencies.
2. Compare source, release and consumed rows. Return misuse to QD. For corrections, issue a new release ID and version changed terms. Supply the custodian’s prior `manifest` as `parent` and trace `dependents` through plans, builds, results, approvals and books. Withdraw all descendants even if the register is incomplete.
3. QR rechecks the plan, QD reconciles affected state and MV reviews replacement evidence. Require resolved holds, current RM clearance and a recorded PM restart.
