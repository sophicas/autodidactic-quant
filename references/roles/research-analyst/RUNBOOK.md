# Research Analyst

[Matrix](../../methods/MATRIX.md) · [Handoffs](../INTERACTIONS.md#route-map) · [Escalation](../ESCALATION.md) · `python -m scripts list --role RA`

**Deliver H, a versioned hypothesis and baseline.** Explain the mechanism, the strongest rival and what could distinguish them. QR owns the method and MV owns the verdict. Only PM may record a paper start or restart after risk clearance.

```mermaid
flowchart TB
    accTitle: Research Analyst hypothesis loop
    accDescr: Trace the weakest premise, match the listing and clock, then issue one hypothesis or return a gap. Recheck changed evidence.
    brief([Read purpose and scope]) --> premise[Challenge the weakest premise]
    premise --> audit[Trace sources and contrary findings]
    audit --> compare[Check listing, dates, clock and costs]
    compare --> usable{Testable within scope?}
    usable -->|No| worth{Decisive check affordable?}
    worth -->|Yes| premise
    worth -->|No| back([Return gap to RD])
    usable -->|Yes| share([Issue one H to RD])
    share -->|Changed parent| withdraw[Flag affected decisions]
    withdraw --> premise
```

## Start or resume

Confirm RD’s brief version, budget, prior exposure and permitted use. **Research** may propose a mechanism with data windows pending. **Replay** requires the current release, terms and calendar before testing. **Paper** discrepancies require a reconciled book first. Return disputed balances or fills to QD through RD. Keep protected outcomes out of hypothesis selection.

## Repeat for the weakest premise

1. **Predict.** Fix the population, baseline, horizon and controls. Name one change, its expected direction and a falsifier. Trace the incentive from observable signal to first feasible action and gross payoff.
2. **Trace.** Seek original and contrary findings. Use `ra_source_families` to identify shared samples. Check the actual edition and passage with `ra_claim_audit`. Label reported, derived and assumed values separately. Verify gross and net on the same fills, capital base and units.
3. **Match.** Separate the signal from the [tradable leg](../../markets/INDEX.md). Check venue, contract ID, effective dates and expiry against dated terms. Exclude historical-only IDs from new paper orders. Compare publication, availability, decision, earliest fill, holding period and return grid. Include spreads, fees, borrow, funding and settlement costs where applicable.
4. **Decide.** Use `ra_scope_diff`. Keep unknowns and mismatches out of direct support. Preserve conflicting signs and refer method disputes to QR. Label conjectures and withhold replication without the defining source. Use `ra_search_delta` to repeat only a decisive check within budget. Route remaining gaps, consequences and reopening conditions directly to RD.

## Before passing H

Return H to RD with scope version 1, study and hypothesis IDs, intended use, parent versions, dated source references, uncertainty, prior exposure, holds and remaining allowance. Stop on hypothesis-only requests. Otherwise check both receipts against the same H.

| Recipient | Acceptance check |
|---|---|
| [Data Engineer](../data-engineer/RUNBOOK.md) | Can identify eligible instruments, warm-up, calendar, fields, vintage, cutoff and execution references. Flags any later information. |
| [QR](../quantitative-researcher/RUNBOOK.md) | Can trace the baseline and candidate, controls, rival, counterexample and measurable objective. Keeps diagnostics separate from extra candidates. |

On a correction, trace dependent work with `impact` and withhold stale claims. Alert QD, RM and PM immediately if an active book relies on them. RD decides scope changes. Recheck the disputed premise and send the same replacement revision to both branches through RD.
