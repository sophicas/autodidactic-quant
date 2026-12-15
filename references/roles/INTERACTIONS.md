# How the nine roles work together

[Dispatch loop](ORCHESTRATION.md) · [Method matrix](../methods/MATRIX.md) · [Question hierarchy](ESCALATION.md) · [Original flowchart](../HYBRID_QUANT_TEAM.md#orchestration) · [Decision rules](STRUCTURE_RULES.md)

**Start with the decision you need.** For a new question, begin with the Research Director. For a failed run, find the first broken assumption, input or calculation and send it to its owner. For an unexpected paper result, reconcile the simulated state before interpreting the signal.

## Role directory

The main session performs the RD role and assigns one subagent per needed specialist. Open the role name for its working loop. Use [role-filtered discovery](../methods/MATRIX.md#choosing-a-tool) for recurring work.

| ID | Role | Decision or deliverable |
|---|---|---|
| RD | [Research Director](research-director/RUNBOOK.md) | Which question deserves research time, and when should work stop? |
| RA | [Research Analyst](research-analyst/RUNBOOK.md) | What mechanism and competing explanation can be tested? |
| DE | [Data Engineer](data-engineer/RUNBOOK.md) | Which observations were usable at each decision time? |
| QR | [Quantitative Researcher](quantitative-researcher/RUNBOOK.md) | What exact rule, comparison and uncertainty test answer the question? |
| QD | [Quantitative Developer](quantitative-developer/RUNBOOK.md) | Does the implementation reproduce the rule and reconcile every simulated event? |
| MV | [Model Validator](model-validator/RUNBOOK.md) | How much of the stated claim does the evidence support? |
| PM | [Portfolio Manager](portfolio-manager/RUNBOOK.md) | Does portfolio value improve after costs, and should the paper allocation change? |
| RM | [Risk Manager](risk-manager/RUNBOOK.md) | Does the combined book meet its limits, and when must it pause? |
| PRA | [Performance & Reporting Analyst](performance-reporting-analyst/RUNBOOK.md) | Which released results and limitations belong in the requested report? |

**RD** speaks directly with the user, manages handoffs and checks receipts. **PRA** presents evidence. The **PA** activity below remains with Development and Portfolio.

The other symbols in the chart are the user (**U**), the hypothesis and baseline (**H**), experiments and backtests (**BT**), portfolio comparison after costs (**PC**), the frozen paper run (**PT**), reconciliation and performance attribution (**PA**), and the [shared knowledge base](../HYBRID_QUANT_TEAM.md#shared-research-knowledge-base) (**KB**). These are not extra staff.

## How a handoff works

The sender supplies the work and its limits. The recipient checks that it answers the requested question and either accepts it, returns a specific defect or identifies the missing dependency. Acceptance means the next step can start. It confers no later approval.

A receipt carries evidence to the next owner. Use the [versioned handoff](../methods/MATRIX.md#versioned-handoff) for dependent decisions. Only the [custodian](STRUCTURE_RULES.md#paper-custody) records authority.

| Field | What the recipient needs |
|---|---|
| Identity | Question ID, version, parent or input references, responsible role and decision time with time zone |
| Claim and evidence | What was asked, what changed, result, reproducible inputs and exact evidence location |
| Boundaries | Allowed scope, uncertainty, known defects, protected data already inspected and any active restrictions |
| Next action | Decision, receiving role, acceptance test, remaining budget where relevant and what to do if the test fails |

## Route map

Each row corresponds to one connection in the [team diagram](../HYBRID_QUANT_TEAM.md#orchestration). The two-way RD and KB connection occupies one row. Dotted arrows represent monitoring or recording. The [self-learning design](../SELF_LEARNING_AGENT_ARCHITECTURE.md#1-where-learning-enters-the-workflow) describes the purpose of each KB route. RD records only released material in the mandatory [local store](../SELF_LEARNING_AGENT_ARCHITECTURE.md#using-the-local-store). Storage cannot grant approval.

### Discovery and experiment design

| From | To | What moves and when | Acceptance or return |
|---|---|---|---|
| U | RD | Objective, allowed assets, budget and constraints | Director restates the desired decision and clarifies material ambiguities with the user. |
| KB | RD | Retrieve scoped research history and reviewed guidance. Record dispositions and reopening conditions. | Verify the evidence, restrictions, prior exposure and current applicability. |
| RD | RA | Research brief with scope, baseline, budget, stop rule, data boundaries and named evaluation custodian | Analyst can distinguish the intended question from a broader search. |
| RA | H | Mechanism, alternatives, evidence, expected direction and potential falsifier | Analyst issues one version of the hypothesis and baseline. |
| H | DE | Universe, historical depth, required fields, release timing and rights questions | Engineer reports feasibility and any unusable period. |
| H | QR | Same hypothesis version, benchmark, horizon and decision criteria | Researcher drafts a formal test without inspecting reserved data. |
| DE | QR | Dated inputs, scope of release, exceptions and sample lineage | Researcher can reconstruct what was known on a sample date. Otherwise return the defect. |
| QR | QD | Experiment plan, eligible inputs, rule, comparisons, test windows, costs and expected outputs | Developer can implement it without choosing a new scientific assumption. |

**Parallel work.** DE and QR can start as soon as H is agreed. QR gives DE the provisional cutoff, lookback, intended fill time and required precision while DE checks feasibility. If the brief leaves development and reserved periods pending, no dataset is released for testing until the Director resolves them. The experiment cannot rely on unavailable data. If the available fields change the question, RD and RA issue a revised brief and both branches use it. PM and RM may flag costs or feasibility issues early without pre-approving the study.

### Experiments and validation

| From | To | What moves and when | Acceptance or return |
|---|---|---|---|
| QD | BT | Versioned implementation, reference tests, evaluation configuration and inputs | Reproduce the baseline before comparing candidates. Retain failures and unsuccessful variants. |
| BT | MV | Run record, development trials, frozen selection, protected results from the named evaluation custodian and known limitations | Validator can trace the selected run to its plan and determine what data were seen. |
| MV | DE | Data or vintage defect | Correct or withdraw the release, identify affected runs and rebuild from the last sound input. |
| MV | QR | Design or selection defect | Repair the design, acknowledge prior exposure and specify fresh evidence where required. |
| MV | QD | Implementation or timing defect | Demonstrate the defect, supply a regression check and rerun affected comparisons. |
| MV | RD | Rejected or inconclusive claim, decisive evidence and limits | Director closes the claim, defers it or commissions a distinct question. No retuning on the final period. |
| MV | KB | Research question answered | Return the scoped answer through RD. Record the permitted outcome. A reusable lesson needs separate review. |
| MV | PM | Supported trading claim, scope, limitations and any preplanned portfolio results authorised for release | Manager verifies applicability before comparing the portfolio. No implied allocation. |
| BT | KB | Trial record, dotted route | Preserve released attempt IDs, including failures. Protected results stay with the custodian. |
| MV | KB | Validation findings, dotted route | Link the permitted verdict and scope. Withhold protected diagnostics. |

**Custody of final results.** The Director names an existing operator for the protected evaluation. This duty belongs to BT and can be assigned to someone already on the team. QD submits the frozen candidate. The operator runs the fixed evaluator and passes the protected outputs directly to MV. Where one person performs both duties, record self-review and who saw what. If preservation of the test cannot be established, the result stays exploratory.

**Re-entry.** A repaired data release returns through QR and QD. A revised method returns through QD. A code repair returns through BT. MV reviews the replacement evidence in each case. A successful rerun cannot restore the independence of a final period used to choose the repair. If withdrawn evidence affects an active paper version, [pause that version and repeat the affected reviews](STRUCTURE_RULES.md#pause-and-restart).

### Portfolio construction and paper operation

| From | To | What moves and when | Acceptance or return |
|---|---|---|---|
| PM | PC | Current book and funded alternative, including target size, costs and risk budget | Both paths share dates, inputs and accounting. Report displaced positions and net trades. |
| PC | KB | No added value | Keep the existing allocation. State why the incremental comparison failed. |
| PC | RM | Specific funded proposal, exposure changes, assumptions and fallback | Risk can reproduce the before, during and after states. |
| RM | PM | A smaller or different size may fit within mandate | PM recomputes the whole comparison and sends the proposal back through PC. Label an unplanned comparison exploratory. |
| RM | RD | Structural weakness that sizing cannot resolve | Director reconsiders the premise or asks the user about scope. Block remains binding. |
| RM | PM | Dated clearance for the exact funded book, limits, restrictions and expiry | PM verifies all parent decisions, evidence versions and open holds. Remain inactive. |
| PM | QD | Explicit signed start or restart decision | QD verifies the recorded state, exact version and approved order IDs. |
| QD | PT | An authorised paper instruction | Recheck authority and unused order ID before each instruction. |
| QD | PT | Immediate pause, dotted route | Preserve pending work and reconcile late reports. Only the hold owner can resolve it. |
| RM | PT | Ongoing monitoring and pause authority, dotted route | Stop affected simulated instructions on a breach. Follow the [recovery rule](STRUCTURE_RULES.md#pause-and-restart). |
| PT | PA | QD supplies intended changes, outstanding orders, simulated fills, positions and cash | QD reconciles the ledger. PM then compares the observed path with expectations. |
| PA | PT | Continue the same version | Reconciled state and still-current authority. A healthy observation cannot restart a pause. |
| PA | PM | Allocation or retirement review | Recompute size and risk after a change. Only PM can order retirement. |
| PA | RD | New research question | Director separates a new hypothesis from a repair to the running system. |
| PA | KB | Retirement | PM closes the allocation. QD resolves simulated orders and holdings and confirms shutdown. |
| PA | KB | Attribution findings, dotted route | Record the reconciled finding and any follow-up question. |

The chart compresses **PT** and **PA** into activity nodes. QD operates the simulator and confirms state. PM controls activation and explains the outcome. RM can interrupt without waiting for the Director. Those responsibilities apply inside the existing nodes.

### Reporting

Use [results closeout](ORCHESTRATION.md#results-closeout) at the requested endpoint, including a negative decision. RD handles these routes once per deliverable.

| From | To | What moves and when | Acceptance or return |
|---|---|---|---|
| RD | PRA | Current, audience-cleared evidence and decisions, requested data, charts and exclusions | Check scope, dates, versions and holds. Withhold unsupported views and name the gap. |
| PRA | RD | Private artifact, compact receipt and omissions | Compare decisive values with source receipts. Return chart defects to PRA and evidence defects to their owners. |
| RD | U | Checked report, outcome, limitations and open restrictions | Identify incomplete requests. Never imply approval from a rendered result. |
