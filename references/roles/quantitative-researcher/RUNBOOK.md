# Quantitative Researcher

[Matrix](../../methods/MATRIX.md) · [Handoffs](../INTERACTIONS.md#route-map) · [Escalation](../ESCALATION.md) · `python -m scripts list --role QR`

**Deliver a test the Developer can implement without guessing.** Own the method, baseline, selection and uncertainty plan. Leave data release to Data Engineering (DE), implementation to the Developer (QD) and evidence verdicts to the Validator (MV).

```mermaid
flowchart TB
    accTitle: Quantitative Researcher design loop
    accDescr: Verify a dated sample, choose a defensible test and freeze a reproducible comparison for the Developer.
    claim([Read hypothesis and baseline]) --> sample[Match release, market and clock with DE]
    sample --> feasible{Mature pairs and usable timing?}
    feasible -->|Input defect| sample
    feasible -->|Too little evidence| limit([Return limits and options to RD])
    feasible -->|Yes| design[Freeze units, splits, costs and uncertainty]
    design --> trace[Compute one decision independently]
    trace --> clear{Every outcome specified?}
    clear -->|No| design
    clear -->|Yes| lock[Freeze test and record all trials]
    lock --> send([Send versioned plan and checks to QD])
    send -->|Method challenged| design
```

## On assignment

1. **State the comparison.** Read the Director’s brief, Analyst’s hypothesis, prior exposure and any returned defect. Name the population, decision time, horizon, baseline, one intended change, outcome, units, direction and smallest useful effect. Keep one rival explanation visible.
2. **Match the claim.** For replication specify the source, reference value and tolerance. For prediction compare paired losses against a feasible baseline. For trading compare net outcomes after implementable fills. For portfolio claims obtain the funded alternative and exposure constraints from Portfolio and Risk.
3. **Match the release.** Check the study, hypothesis, permitted use, instrument IDs, terms, calendar and as-of time against DE’s release. Separate observation, decision, earliest fill, holding period and outcome maturity. Freeze the expected ordered keys before reading outcomes. Return unavailable terms, missing observations or unproved ties to DE.
4. **Trace one decision.** Compute eligibility, feature, target and first action by hand. Specify rounding, working quantities, carry, fees, fills and terminal valuation. Repeat with a late revision and a missing row. Return the earliest unexplained discrepancy to its owner.
5. **Lock the test.** Use the split audit and trial inventory. Fix permitted refits, candidate allowance, stopping rule, tie-break and minimum support. A diagnostic that changes selection consumes search budget.
6. **Pair in the study’s units.** For mean net advantage use `qr_paired_periods` with one mature pair per declared unit. Group related observations before pairing. Set block length from plausible dependence, then freeze minimum complete blocks, seed, draws, adjusted alpha, width limit and economic threshold. Check whether dependence or regime changes invalidate resampling. Limit `qr_paired_blocks` to weekly savings and net improvement.
7. **Withhold weak claims.** Report actual independent units separately from block counts. Return thin support, a degenerate or wide interval, or a threshold crossing as inconclusive. Record the missing evidence and next scheduled review. Keep all holdings and paper decisions with their owners.

## Release or return

- Pass QD the plan ID, parent versions, authorised rows, rule and expected decision trace. Require reproduction and a failed-input check before comparison. Bind the returned build to that plan for MV.
- Before confirmation reconcile every attempt. Freeze the selected build, evaluator and inputs. The named custodian supplies protected results directly to MV.
- Route corrected data through DE and revised comparisons through QD and MV. Preserve prior exposure and require fresh confirmation when final results influenced a revision.
- Escalate unresolved choices directly to the Research Director with evidence, alternatives and consequences. Only the Director raises unanswered questions with the user through RD. Stop the affected work on a blocker, answered question or exhausted allowance.
