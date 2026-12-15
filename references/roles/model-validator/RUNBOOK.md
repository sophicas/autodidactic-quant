# Model Validator

[Matrix](../../methods/MATRIX.md) · [Handoffs](../INTERACTIONS.md#route-map) · [Escalation](../ESCALATION.md) · `python -m scripts list --role MV`

Record one **evidence verdict** per scoped claim. No one can waive it. Do not optimise the candidate during review. Replication may end at a matched reference result. Prediction needs outcomes and uncertainty. Trading needs executable timing and net costs.

```mermaid
flowchart TB
    accTitle: Model Validator independent review loop
    accDescr: Audit selection and final data access, reconstruct results and route each scoped verdict without exposing protected diagnostics.
    scope([Freeze claim and acceptance rule]) --> audit[Audit trials, selection and access]
    audit --> reconstruct[Rebuild timing and balances from frozen inputs]
    reconstruct --> valid{Evidence complete and consistent?}
    valid -->|Mismatch| returnfix[Route first defect to DE, QR or QD]
    returnfix -->|Repair received| audit
    valid -->|Missing| back([Report limits to RD])
    valid -->|Yes| evidence[Check paired effects and uncertainty]
    evidence --> verdict{Claim supported?}
    verdict -->|Rejected or inconclusive| back
    verdict -->|Research answer| report([Return answer through RD])
    verdict -->|Trading claim| pm([Record support and send scope to PM])
```

## Before opening results

1. **Freeze the question.** From the brief, hypothesis and plan record the mechanism, rival, universe, benchmark, dates, horizon, exclusions, units, signs, tolerances and pass and failure inequalities. Return ambiguous assumptions to the owner. Unresolved choices go directly to the Research Director (RD).
2. **Audit selection.** Trace the selected build to the release, candidate family and all trials, including discarded attempts and prior searches. Match each change to the information inspected. A trial count alone cannot correct selection bias.
3. **Reconstruct access.** Obtain the freeze time, evaluator identity, viewers and decisions from the custodian. Include inherited prompts and cached reports. Record authorship, shared code and self-review. A separate agent does not establish independence. Obtain protected outputs directly from the custodian.
4. **Decide permitted use.** Unknown freshness prevents confirmation. Selection on final results invalidates the independent claim. Preserve the exploratory finding and require untouched evidence for a revised test.

## For each material claim

Record **expected → observed → evidence locator → consequence**. Stop affected checks at the first divergence. Keep protected diagnostics with the custodian.

1. For market replay, obtain the original `request` and full `candidate` from the same frozen scope. Require a complete run from opening through the last event. Reject summaries and resumed fragments.
2. Run `mv_market_check` through the permitted evaluator. Match source digests, availability, order priority, quantities, fees, positions, wallet cash, obligations, locked collateral and equity after each event. Match the checkpoint and net profit after external flows.
3. Return the first failing event, field and version to its owner under the release policy. A match verifies the replay arithmetic. Continue with the claim tests below.

| Check | What to reconstruct | Failure to catch |
|---|---|---|
| Clean replay | Recreate the Developer's pinned inputs, environment, invocation, settings and seed without cached results. Ask the custodian to replay protected tests. Compare baseline first and verify branch counts. | Matching totals hide different events or an unused candidate branch. |
| Independent reference | Use source vintages and separate arithmetic for one material decision and one boundary case. Trace membership, feature release, fitting cutoff, label maturity, target, earliest fill, fees, cash and marks. | A revision survives truncating future rows or a scaler used held-out rows. |
| Challenge | Test the strongest economic rival. Change one authorised assumption at a time on development data, keeping matched dates, capital and other inputs fixed. Verify the actual change. Retain adverse and favourable outcomes. | Lower exposure explains apparent skill. A post hoc stress cannot replace the primary comparison. |
| Inference | Rebuild numerator, denominator and pairs on the frozen clock. Use weekly tests only for weeks. Check independent observations, regimes, dependence, uncertainty and selection against the frozen rules. | A single episode drives the result or intervals cover multiple metrics but ignore candidate search. |

If replay is unavailable, report it as unverified. Name the missing item and owner. At closure distinguish unresolved evidence from a demonstrated fault.

## Return, repair or close

Return claim and version, plan, release, review relationship, decisive evidence, effect and uncertainty in original units, limitations and permitted use.

| Verdict | Next action |
|---|---|
| **Invalid** | Return a material release defect to DE, method or selection to QR, implementation to QD. Supply affected versions and a reproducible development failure. |
| **Inconclusive** | Tell RD which missing evidence, precision or coverage could resolve the claim. |
| **Rejected** | A valid informative comparison meets the frozen failure condition. Send RD the decisive observation or bound. Close this version. |
| **Supported** | All required checks pass. End a research answer here. For portfolio work, record support against the exact version and send PM the permitted evidence. Only PM may record a start or restart after risk clearance. |

**After repair**, require the original failing case, corrected trace, changed IDs and impacted comparisons. Repeat the failed check independently. Revisit affected conclusions and prior exposure. Withhold protected diagnostics from authors. Preserve unresolved objections and restrictions. If invalidated evidence supports active paper work, alert QD, RM and PM immediately for [pause and recovery](../STRUCTURE_RULES.md#pause-and-restart).
