# Assigning work to the Hybrid Quant Team

[Matrix](../methods/MATRIX.md) · [Routes](INTERACTIONS.md#route-map) · [Questions](ESCALATION.md) · [Decision rights](STRUCTURE_RULES.md)

The main Codex session is the [Research Director (RD)](research-director/RUNBOOK.md). Perform every RD step in this session, including prioritisation, dispatch, receipt checks, memory, escalation and delivery. Never delegate RD or create a separate coordinator. Assign one subagent per needed specialist from RA, DE, QR, QD, MV, PM, RM and PRA.

## Choose the shortest route

| Request | Route | Stop when |
|---|---|---|
| New idea | RD frames the brief → RA | Sourced hypothesis answers the request |
| Data feasibility | DE | Coverage and timing are known, or a specific dependency is missing |
| Experiment | On the same accepted hypothesis, DE and QR in parallel → QD → MV | MV answers the scoped question. A plan-only request stops at QR. |
| Allocation | PM compares funded books → RM checks the exact proposal → PM | Decline, resize or record an allocation. Paper stays inactive. |
| Paper start | QD reconciles → MV supports a scoped claim → PM allocates → RM clears → PM records start → QD operates | The [custody record](STRUCTURE_RULES.md#paper-custody) identifies the current approved version or the blocker. |
| Paper incident | QD and RM immediately, notify PM | [Recovery checks](STRUCTURE_RULES.md#pause-and-restart) complete or the hold and remaining exposure are explicit |
| Correction | First affected owner → dependent reviewers | Replacement evidence verified, restrictions carried forward or lifted by their owner |
| Existing results or chart request | RD checks release → PRA → lead | Requested views match current evidence or the missing input is identified |

## Dispatch loop

1. Check the user's end point, permissions, budget and last accepted version. Select the [market](../markets/INDEX.md) for each leg, clocks and evidence use. [Begin the task](../WORKFLOW.md) before each assignment. No worker is needed for a diagram's activity or storage nodes.
2. Give each subagent its runbook, the applicable market and clock rules, operation ID if known, approved inputs, exclusions and acceptance check. Use fresh context for validation. Queue work if slots are full. Do not repurpose the author as validator. If delegation is unavailable, disclose self-review.
3. Parallel workers use separate outputs. QR gives DE provisional timing and must verify a released record before finalising the plan. A changed hypothesis invalidates both branches.
4. Match the [handoff](../methods/MATRIX.md#versioned-handoff) to its parents. Inspect the decisive calculation and `dispatch.outcome`. Missing, blocked or incompatible evidence stops the affected route. `review_required` sends it to the recipient. No calculator authorises paper activity. Track one row per task with version, owner, dependencies, state, remaining allowance, evidence, holds and next check. A late receipt cannot replace a newer version.
5. Ask the recipient to accept, return a specific defect, or identify a missing dependency. On repair give the owner the smallest permitted failing case and expected result. Repeat only affected checks. Stop retries without new evidence or remaining allowance.
6. Resolve escalations as RD using the [question hierarchy](ESCALATION.md). Continue independent work. Close with the scoped result, limitations and outstanding holds. Distinguish requested actions from verified completion.

## Results closeout

When delivering final experiment, validation, portfolio or paper results, assign one [Performance & Reporting Analyst](performance-reporting-analyst/RUNBOOK.md) after the last relevant decision. Include rejected, inconclusive and blocked work. Report a permitted blocker alone if no figures can be released. Skip routine updates, plans, ordinary questions and reports the user declines. Contain incidents first. Never wait for a report to issue a warning or pause.

1. Send PRA the user's request, the versioned decisions, restrictions and only evidence released for this audience. For paper attribution require QD reconciliation and PM's explanation. A report request alone authorises no fresh trial, protected access or change of state.
2. Use `final_report` for the [26 standard charts](performance-reporting-analyst/RUNBOOK.md#defaults-and-user-preferences) where evidence permits. Include released comparison families and dated windows for the confidence views. Append extra requests to the current selection unless the user asks for exclusions or “only” views. Pass file paths and changed IDs to PRA. Return unavailable items with reasons. Refer data defects to their owners and presentation errors to PRA. Supersede affected reports when evidence changes.
3. Check the artifact against the decision, source version, decisive figures, holds and requested coverage. Deliver a short answer with a private file link and material gaps. If rendering fails, relay the verified outcome and identify the missing deliverable.

## Research memory

RD runs the [mandatory workflow](../WORKFLOW.md) for a single authorised audience. Retrieve before work and commit before handoff, including plans, negative results, incidents, corrections, the last decision and PRA delivery. If unavailable, stop the affected work and identify the gap. Never delay warnings, pauses or containment for storage. Record the incident as soon as safe. Keep the full store under RD control.

1. Resume the study and check actual permissions, versions, prior access and holds. Search for relevant reviewed guidance. Give each worker only permitted references and the evidence needed for its decision.
2. Use the released handoff as the input to `scripts.workflow record`. The command checks context and commits the event, optional controls and proposed lesson, then advances the task checkpoint atomically. Verify the returned IDs before accepting the receipt. A calculator event alone does not record the owner's scientific verdict. Keep sensitive details with the custodian.
3. Verify the released content, audience and independent reviewer against current grants. On withdrawal page through `affected` across studies, invalidate dependent receipts and alert QD and RM to pause affected books. Track unresolved propagation until all owners reconcile. See the [custody integration status](../../issue.md#self-learning-and-custody).
4. Recheck source versions, rights, holds and exposure on every reuse, including cached and resumed work. Withhold material on revocation or uncertainty. No memory operation lifts a desk hold.

## What to send

Name the role, decision, version, applicable rules, approved inputs, exclusions, budget and recipient. State the observable acceptance test. Require the result, locator, exceptions, actual access and next owner.

## Keep final evidence out of the search

The named custodian runs the frozen evaluator and sends protected results directly to MV. Keep them out of prompts, caches, logs and repair notes seen by authors. Record inherited context and actual access. Separate subagents sharing files cannot guarantee isolation. Unverified freshness limits the claim to exploration.
