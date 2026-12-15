# Rules for the hybrid research team

[Question hierarchy](ESCALATION.md) · [Team diagram](../HYBRID_QUANT_TEAM.md#orchestration) · [Role directory and handoffs](INTERACTIONS.md)

These are operating rules for one person's quantitative research lab. The [Research Director](ORCHESTRATION.md) is the main session and assigns one subagent per needed specialist. The rules describe responsibilities and evidence standards. They cannot enforce software permissions, confer independence or authorise real orders.

## 1. Follow the scope of the question

The user sets the objective, permissions, limits and budget. The Director allocates work within them. Keep the original question visible throughout. A promising side result becomes a separate question.

| Claim | Minimum evidence | Where the work can end |
|---|---|---|
| A result can be reproduced | Specified inputs, matching method, reference output and documented differences | Validator reports the scope of the replication. |
| A variable predicts an outcome | Dated observations, proper horizon, baseline, untouched evaluation and uncertainty | Validator reports the evidence. No simulated portfolio is required. |
| A rule improves net trading outcomes | The preceding evidence as applicable, plus implementable timing, costs, exposure and comparable paths | Return invalid runs for repair. Rejected or inconclusive claims go to the Director. Supported trading claims go to Portfolio. |
| A rule should change the paper portfolio | Funded comparison against no change, marginal benefit, combined risk and implementation checks | Portfolio can decline. A proposed change needs Risk clearance before paper activation. |
| A frozen rule behaves as intended | Dated prospective decisions and reconciled simulated events under the approved version | Continue, investigate, resize or retire. Paper results cannot establish live fills or capacity. |

## 2. Separate ownership from review

- **Direction.** The Director can close a project for lack of time or feasibility. That does not turn it into a negative scientific result.
- **Construction.** The Analyst explains the mechanism. The Data Engineer owns release quality. The Researcher specifies the experiment. The Developer implements it. Neither the candidate nor its author may quietly change the benchmark, evaluator or test window to improve the result.
- **Challenge.** The Validator owns the evidence verdict. The Risk Manager owns risk clearance and can pause paper activity. The Director cannot waive either decision.
- **Use.** Portfolio chooses whether to allocate, including zero, and authorises a paper start or restart. The Developer operates the frozen version and may pause immediately. Clearing risk never forces activation.
- **Overlap.** People can hold more than one role. Label a check by the same author as self-review. A separate assistant can supply a useful challenge, but its agreement alone adds no statistical evidence. Where independence matters, name the actual reviewer and what they could access.

## 3. Protect the test

Before inspecting final results, fix the question, universe, information cutoff, baseline, metrics, acceptable uncertainty, material cost assumptions, trial budget and stopping conditions. Define what may be refitted at each date. Leave room for exploration on development data.

1. Use only information actually available by the decision time. Verify releases, later revisions, time zones, instrument membership, missing data and trading calendars. A label whose outcome has not yet occurred cannot train today's model.
2. Apply the same price, fee, cash and timing conventions to the candidate and benchmark unless a documented difference is intrinsic to the hypothesis. Check event ordering on a dated record.
3. Retain the full set of attempted variants, discarded results and reasons for exclusions. Record who inspected which data and whether the results influenced selection. Do not present the best result found afterwards as the candidate selected beforehand.
4. Freeze the selected rule, plan, evaluator, input versions and reference calculation. Keep protected evaluation data and rules outside the candidate's editable scope. If separation cannot be verified, disclose that limitation. A previously consulted period cannot become unseen through relabelling.
5. If a revision uses information from the final test, seek new confirmation. Replaying old data can check a repair, but the old period cannot independently confirm the revised claim.

## 4. Use distinct decisions

| Evidence verdict | Meaning | Route |
|---|---|---|
| **Invalid** | A material input, method or implementation fault makes the run unreliable. | Return the defect to its owner. Identify affected runs and repeat the relevant checks. |
| **Inconclusive** | The question cannot be settled with the evidence available, including inadequate coverage, precision or fresh data. | Director defers or closes the question and records what evidence is missing. |
| **Rejected** | A valid, sufficiently informative test contradicts the stated claim under the declared criteria. | Director closes the claim. Further research needs a new rationale. |
| **Supported** | The stated criteria pass within the declared scope and uncertainty limits. | Complete a research-only answer or send the scoped trading claim to Portfolio. |

An invalid comparison cannot reject a hypothesis. A supported finding can still fail the portfolio comparison. A risk block concerns the proposed exposure and does not reverse the evidence verdict. Keep the reason for each outcome explicit.

For a disputed result, identify the smallest test that could resolve the disagreement. Prefer a dated counterexample or independent calculation over a vote. If the dispute remains, keep both interpretations and the applicable hold. Only the user can change the objective or budget, and any such change applies prospectively.

## 5. Reopen the decisions a change affects

| Change | Minimum review before reuse |
|---|---|
| Corrected source, timestamp or universe | Data Engineer identifies impacted releases. Researcher and Developer rebuild dependent comparisons. Validator checks the correction and any exposed test. |
| Signal, baseline, outcome, selection criterion or cost assumption | Researcher versions the plan. Developer reruns it. Validator checks scope, specification changes and the need for fresh data. |
| Implementation-only correction | Developer reproduces failure and shows the corrected reference result. Validator checks affected evidence. Revisit portfolio and risk decisions if positions or economics changed. |
| New size or funding source within scope | Portfolio recomputes the funded alternative. Risk reviews the new combined exposure. |
| New market, changed objective or wider permissions | Director checks user authority and reopens the affected research, data, implementation and risk reviews. |

Identify the version, reason, affected decisions, responsible reviewer and justification for any decision carried forward. Preserve the previous conclusion in context.

**If a defect undermines evidence for an active paper version**, alert the Developer, Risk Manager and Portfolio Manager immediately. The Developer or Risk Manager pauses affected instructions while the responsible owner investigates. Resume only after the affected reviews and the restart checks below. An unrelated development experiment can continue separately.

## Paper custody

Use the [offline custodian](../../scripts/control/desk.py) for protected calculations and signed decisions. `python -m scripts.control describe` lists commands and required fields. Add `--topic` with `scope`, `validation`, `funding`, `risk`, `decisions`, `desk` or `worker` to load only the needed contract. Install [control dependencies](../../requirements-control.txt) separately. Windows requires Python 3.13+ for private directory creation. Keep the trusted installation, seed and new private desk directory under a separate operator account outside worker workspaces. Use distinct private keys per actor. Verify public identities and role assignments independently. If the workers share that account, can edit trusted code or can read the keys, withhold protected work and paper activity.

1. The operator creates one desk per study, pins the [portfolio scope](../methods/MATRIX.md#versioned-handoff) and grants each named actor only the permitted actions, partitions and expiry. Use `freeze` for operator-owned inputs, never a worker-supplied path. Keep full results private. A worker signs a request with `seal`, the operator calls `submit` and only its recipient uses `open`. Refresh `inspect` before a decision. Never pass private seeds in arguments or chat.
2. The custodian binds the protected replay to a current DE release, then binds both MV’s reconstruction and the paired comparison to that replay. Use the same dated observation IDs. Register any previously viewed periods, including work outside this desk, before relying on freshness. Release only approved fields to MV. MV signs a scoped trading verdict only after matching terms, event accounting, net outcomes and uncertainty. QD reconciles the local and simulator books. PM checks sizing, settlement and funding. RM verifies the same orders, dated limits, cash, stress and exit with an expiry.
3. PM signs `start` against the current parent IDs and restrictions. QD may record each approved paper order ID once. No broker connection exists. `revoke` withdraws a grant. `revise` supersedes the scope, invalidates dependent jobs and requires new grants. Preserve exposure and open orders. A prior result may inform a repair but cannot become unseen again.

## Pause and restart

1. **Contain.** QD or RM immediately records a separate hold ID and reason. Pause wins against a concurrent start. Preserve pending orders, late fills, balances and obligations. Reconcile errors even if the process has restarted.
2. **Repair.** QD supplies a new matched snapshot and repair record. MV rechecks the affected claim. Each hold owner records `resolve` for their own hold. A monitor, memory entry or cleared flag cannot release it.
3. **Restart.** PM reconfirms the funded book. RM supplies fresh clearance. Only a new signed PM `restart` permits further instructions. Otherwise stay paused.
4. **Retire.** PM orders retirement. QD reconciles prior fills, terminal order states, remaining inventory, debt, locked cash and obligations. Record `close` only after the final book is flat.

## Maintaining the role guides

Keep one `RUNBOOK.md` and its Mermaid loop per role. Include the decision, first check, repeat and stop conditions, handoff and recipient test. Keep reusable operations in the shared package. When a route changes, verify both ends against the [route map](INTERACTIONS.md#route-map) and team chart.
