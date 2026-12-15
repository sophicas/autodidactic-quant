# Autodidactic Quant | Hybrid research team

**Operating model · 16 December 2026 · Paper trading only**

[Organisation](#organisation) · [Orchestration](#orchestration) · [Decisions](#decision-rights) · [Knowledge base](#shared-research-knowledge-base) · [Scope](#institutional-responsibilities-in-a-solo-lab) · [Methods](methods/MATRIX.md)

Autodidactic Quant is a personal research lab that discovers, tests and remembers quantitative ideas. Its job is to answer a question well enough to decide what to do next. A rejected hypothesis, a replicated result or a new test that catches an old mistake can each be a successful outcome.

**Keep the institutional separation of decisions and the simplicity of solo execution.** One person sets the objective. Nine functional roles share a research record. A proposal can be scientifically credible, add nothing to the portfolio and receive zero allocation. A paper system can also run correctly while the investment thesis fails.

## Organisation

The user sets the research objective, resource limits and paper-only boundary. The main Codex session is your Research Director (RD). You speak directly with RD, who sets priorities, [coordinates the work](roles/ORCHESTRATION.md) and delivers the checked results. Open a role below for its task loop, or see [handoffs](roles/INTERACTIONS.md), [decision rules](roles/STRUCTURE_RULES.md) and [tools](methods/MATRIX.md#choosing-a-tool).

| Division | Role | Owns | Hands over |
|---|---|---|---|
| Leadership | **[Research Director](roles/research-director/RUNBOOK.md)** | Priorities, research budget, assignments and decisions to continue, pivot or stop | A bounded question and stopping conditions to the research team |
| Research | **[Research Analyst](roles/research-analyst/RUNBOOK.md)** | Literature, market context, competing explanations and economic reasoning | A falsifiable hypothesis with sources and counterevidence |
| Research | **[Data Engineer](roles/data-engineer/RUNBOOK.md)** | Data origin, permitted use, historical availability, revisions and quality | A dated dataset specification, snapshot identifier and exceptions |
| Research | **[Quantitative Researcher](roles/quantitative-researcher/RUNBOOK.md)** | Formal signal, model, baselines and experiment design | Equations or rules, assumptions and planned comparisons |
| Research | **[Quantitative Developer](roles/quantitative-developer/RUNBOOK.md)** | Reproducible implementation, simulations, tests and paper operations | Versioned code, run results, reference calculations and event records |
| Independent review | **[Model Validator](roles/model-validator/RUNBOOK.md)** | Reproduction, critical tests, selection bias and the scope of the evidence | An evidence verdict, unresolved objections and defects routed to their owners |
| Independent review | **[Risk Manager](roles/risk-manager/RUNBOOK.md)** | Limits, exposure, stress, liquidity, cost sensitivity and reasons to pause | A risk decision and monitoring conditions for the proposed portfolio |
| Investment | **[Portfolio Manager](roles/portfolio-manager/RUNBOOK.md)** | Incremental value, position sizing, simulated allocation, attribution and retirement | A portfolio decision, expected behaviour and new research questions |
| Reporting | **[Performance & Reporting Analyst](roles/performance-reporting-analyst/RUNBOOK.md)** | Private presentation of released results | Report, chart coverage, omissions and evidence references for RD |

**One Director and eight specialist roles.** RD stays in the main session. Assign one subagent per needed specialist. Give each a bounded assignment and require the recipient to check the result. Independent review means authority to challenge or block. A separate model call can help find faults but cannot establish genuine independence. Record self-review wherever the author performs a check.

### Five questions for a solo run

| Question | Roles involved | Minimum output |
|---|---|---|
| What is worth finding out? | Director and Analyst | Brief and baseline |
| Could this decision have been made at the time? | Data Engineer, Researcher and Developer | Dated inputs and reproducible experiment |
| What would disprove the result? | Validator | Reproduction, challenge and verdict |
| What does it add after costs and risk? | Portfolio Manager and Risk Manager | Paired portfolio comparison and limits |
| Did the frozen rule behave as expected? | Developer, Portfolio Manager and Risk Manager | Reconciled paper record and attribution |

Stop at the question the study was designed to answer. A forecast study can finish at validation. A claim about trading profits requires execution and cost assumptions. A claim about a portfolio requires comparing it with the existing portfolio. Paper observation is optional and never sends real orders.

## Orchestration

Three loops share one record. Discovery selects a question. Experimentation checks the claim. Investment and learning compare alternatives, observe the approved version and return new questions to discovery. Risk informs the design early and can interrupt paper operation at any time.

```mermaid
flowchart TD
    accTitle: Hybrid Quant Team decision routes
    accDescr: Research leads to independent validation. After risk clearance the Portfolio Manager records a start or restart. The Developer operates the paper book. Risk and Development can pause it immediately.
    U[User objectives and limits] --> RD[Research Director · main Codex session]
    KB[(Research Knowledge Base)] <--> RD
    RD --> RA[Research Analyst]
    RA --> H[Hypothesis and baseline]
    H --> DE[Data Engineer]
    H --> QR[Quantitative Researcher]
    DE -->|Dated inputs| QR
    QR --> QD[Quantitative Developer]
    QD --> BT[Experiments and backtests]
    BT --> MV[Model Validator]
    MV -->|Data issue| DE
    MV -->|Method issue| QR
    MV -->|Code defect| QD
    MV -->|Rejected or inconclusive| RD
    MV -->|Research question answered| KB
    MV -->|Trading claim supported| PM[Portfolio Manager]
    PM --> PC[Compare portfolios after costs]
    PC -->|No added value| KB
    PC -->|Proposed allocation| RM[Risk Manager]
    RM -->|Resize within mandate| PM
    RM -->|Structural weakness| RD
    RM -->|Dated clearance| PM
    PM -->|Recorded start or restart| QD
    QD -->|Approved version| PT[Frozen paper run]
    QD -.->|Pause| PT
    RM -.->|Monitor and pause| PT
    PT --> PA[Reconcile and attribute performance]
    PA -->|Still authorised| PT
    PA -->|Review or retire| PM
    PA -->|New question| RD
    PA -->|Reconciled retirement| KB
    BT -.-> KB
    MV -.-> KB
    PA -.-> KB
    RD -->|Released results and user preferences| PRA[Performance and Reporting Analyst]
    PRA -->|Private report and gaps| RD
    RD -->|Checked summary and report| U
    classDef research fill:#E9F2FA,stroke:#346282,color:#142F49
    classDef reviewer fill:#E6F4EF,stroke:#237361,color:#154B40
    classDef decision fill:#142F49,stroke:#142F49,color:#FFFFFF
    classDef activity fill:#FAF8F2,stroke:#948261,color:#453C2C
    class RD,RA,DE,QR,QD,PRA research
    class MV,RM reviewer
    class PM decision
    class U,H,BT,PC,PT,PA,KB activity
```

Arrows show where responsibility moves. Every decision is recorded, including returns for repair. A loop back to research remains subject to the original budget and the evidence already seen.

At [results closeout](roles/ORCHESTRATION.md#results-closeout) RD collects the applicable owners' receipts from any loop and gives PRA the released subset. PRA uses standard charts unless the user specifies other views. Reporting can end at validation, including a rejection, without starting a portfolio or paper run.

### Loop A — Discovery

The Director checks earlier work before commissioning anything. An idea can come from the user, a paper, an open-source implementation, market behaviour, an unsuccessful experiment or a problem observed in an existing portfolio. The Analyst explains the mechanism and the strongest competing explanation. The Data Engineer checks feasibility while the Researcher defines a measurable prediction.

Choose one question and record the benchmark, scope, failure criteria and search budget. Ask the Portfolio Manager and Risk Manager about implementation constraints early if the claim involves trading. An unavailable dataset is a reason to defer a study. It is not evidence against the hypothesis.

### Loop B — Scientific experimentation

1. **Plan.** Define the universe, prediction horizon, decision time, baseline, cost assumptions and evaluation criteria. Identify previously inspected periods and reserve final evidence where possible.
2. **Build.** Version the inputs and code. Check the historical universe, economic units, publication delays and revisions. Fit transformations on past data only. Training outcomes must already be observable at each simulated decision.
3. **Explore.** Use development data for variants and rolling tests. Keep every material attempt, including failures. Compare simple alternatives before adding complexity.
4. **Challenge.** Reproduce a dated calculation independently of the main code path. Test an adverse assumption and verify that the relevant code actually ran. Recompute a past decision with later rows removed. Also check for revisions already embedded in those rows.
5. **Freeze and evaluate.** Record the selected version and any permitted refitting rule before opening the final period. Include the portfolio comparison in the plan when relevant. The Validator records what the evidence supports. A test that informed tuning is now development evidence.

The Director can end the search or commission a revised study. Rewriting a failed hypothesis does not restore an unseen test. If all available evidence has informed development, mark the conclusion provisional and identify the fresh observations needed.

### Loop C — Investment and learning

The Portfolio Manager compares the existing book with and without the candidate on the same dates, at the same risk budget and under the same accounting rules. Consider overlap, turnover, exposure, capacity and costs. The Risk Manager challenges the combined positions and the assumptions behind them. A candidate may be reduced, declined or cleared for paper observation.

The Developer reconciles the opening book. Independent validation, a funded proposal and current risk clearance precede the Portfolio Manager’s [recorded decision](roles/STRUCTURE_RULES.md#paper-custody). The Developer records only approved instructions. Reconcile fills, cash, positions, outstanding orders and obligations after each change. The Portfolio Manager attributes performance to market exposure, signal, sizing, costs and unexplained differences. Resolve discrepancies before drawing conclusions about the hypothesis.

The paper process keeps its frozen version while research explores changes separately. Any material change returns to the affected review. Paper fills cannot establish achievable live liquidity or market impact.

## Decision rights

| Decision | Owner | Boundary |
|---|---|---|
| Choose, defer or close a question | Research Director | The user sets scope and budget. The Director cannot overrule an evidence verdict or risk block. |
| Release a dataset for a specific study | Data Engineer | Quarantine uncertain origin, rights or timing. Document any restricted scope. |
| Judge a claim | Model Validator | Evaluate the frozen specification against the stated test. Keep objections and distinguish invalid evidence from negative results. |
| Set a paper allocation | Portfolio Manager | Zero is an acceptable allocation. Stay within the risk limits and approved scope. |
| Block or clear portfolio risk | Risk Manager | A limit breach stops the proposal. Reconcile disputed inputs before changing sizing. No retrospective relaxation to rescue a result. |
| Start or resume a paper run | Portfolio Manager | Record a signed start or restart against current evidence, scope and clearance. Every hold must be resolved. The Developer or Risk Manager can pause immediately. |
| Retire a strategy | Portfolio Manager | Stop new targets, resolve outstanding simulated orders and positions, disable future runs and preserve the final record. Inform the Director. |
| Present results | Performance & Reporting Analyst | RD checks the report before delivery. Decision owners retain their verdicts, holds and authority. |

### Where failed work goes

| Finding | First owner | Next action |
|---|---|---|
| Incorrect data or an unknown release time | Data Engineer | Correct or exclude affected observations and identify dependent runs. |
| Coding error or future information used by the simulator | Quantitative Developer | Reproduce the defect, fix it and add a regression test. Invalidate compromised results. |
| Unsound mathematical assumption or overfitting | Quantitative Researcher | Revisit the method and trial history. The Validator checks the revised design. |
| Weak economic explanation | Research Analyst | Look for contrary evidence or propose a distinct testable mechanism. |
| Valid test contradicts the claim | Research Director | Archive the rejection. Reopen only with a new rationale or new evidence. |
| Gross gains disappear after costs | Portfolio Manager and Researcher | Attribute the loss to turnover, timing or cost assumptions. Log a different trading rule as a new variant. |
| Excessive concentration or duplicated exposure | Portfolio Manager | Compare a smaller allocation and no allocation. Return changes to Risk. |
| Unexpected paper performance | Developer, then Portfolio Manager | Reconcile state first, explain performance second and send unresolved research questions to the Director. |

If two roles disagree, save both interpretations and the smallest test that could distinguish them. A disputed method goes back to validation. An unresolved risk breach keeps the run paused. The Director settles priorities and resources. Changing the user's objective or budget remains the user's decision.

### Review rhythm and recovery

- **Per experiment** record the inputs, changes, results and evidence viewed. Stop when the budget is reached or the premise fails.
- **Per paper run** check data freshness, version, pending orders and starting balances. Reconcile afterwards.
- **At a research review** compare outstanding questions and unresolved failures. At a portfolio review, compare observed behaviour with expectations and decide whether to retain, resize, pause or retire. Weekly and monthly reviews respectively are possible starting points for a daily strategy.
- **On a fault** pause affected activity immediately. Preserve the inputs and logs, reconstruct the state, identify other affected strategies and test the repair. Cancelling an outstanding simulated order does not undo earlier fills. Record who verified the recovery and what remains open.

## Shared research knowledge base

The [four kinds of memory](SELF_LEARNING_AGENT_ARCHITECTURE.md#four-kinds-of-memory) connect task checkpoints, recorded events, reviewed findings and procedures. Use the [local store](SELF_LEARNING_AGENT_ARCHITECTURE.md#using-the-local-store) only for material cleared to share.

## Where automation helps

Keep the evaluator, data boundaries, cost rules and final test outside the candidate's editable scope. Compare workflows on identical tasks and budgets using known faults detected, reproducibility, time and cost.

The [role folders](roles/INTERACTIONS.md#role-directory) contain the nine role loops. Choose [shared operations](methods/MATRIX.md#choosing-a-tool) by role.

**Scope today.** These are instructions for [Codex](../SKILL.md) to coordinate subagents during a task. The mandatory research notebook is separate from evaluation custody. It grants no execution authority. Use the [method matrix](methods/MATRIX.md) to match each task to the appropriate market rules, clocks and tests.

## Institutional responsibilities in a solo lab

The table explains how the original 31 institutional responsibilities fit into the nine roles. “Drop” refers to the institutional job. The last column identifies any useful work that remains. The project has no clients, external capital, fund administration or live market orders.

| Institutional responsibility | Solo treatment | What remains in practice |
|---|---|---|
| Asset owner or client | Combine | Write your objective, benchmark, time horizon and tolerance for simulated losses once. |
| Fund board | Drop | No delegated manager or investor vehicle to supervise. |
| CIO or strategy head | Combine | Choose the next question and allocate limited time, compute and simulated risk. |
| Investment committee | Drop | Replace meetings and votes with one dated decision and the strongest reason against it. |
| Product and investor relations | Drop | Keep a private result summary. No marketing or client reports. |
| COO and business management | Drop | Set a time and data budget. Skip staffing, procurement processes and departmental planning. |
| Research leadership | Combine | Prioritise one question, check earlier work and set a stopping rule. |
| Market specialist | Combine | Explain why the effect might exist and learn the instrument’s actual conventions. |
| Data sourcing | Combine | Record origin, use permissions, coverage, updates and price of access. |
| Data engineering and stewardship | Keep | Preserve a reproducible snapshot or retrieval recipe and check what was available when. |
| Quantitative researcher | Keep | Specify a falsifiable claim, implement the signal and record every material variant. |
| Research engineer | Combine | Reuse the same small, tested simulator for competing ideas. |
| Peer reviewer or model validator | Keep as a separate pass | Try to disprove the result with different tests. Label self-review honestly. |
| Model owner and implementation | Defer until a candidate is frozen | Save exact rules, versions and reference decisions before prospective observation. |
| Platform, security and reliability | Combine | Use version control, protect credentials, back up records and check fresh inputs. Add scheduling and alerts only for unattended runs. |
| Portfolio manager | Combine | Decide whether the idea improves the existing paper portfolio. Zero allocation is a valid outcome. |
| Portfolio construction | Keep | Convert a signal into positions subject to a simple, explicit sizing rule. Compare at equal risk. |
| Risk model researcher | Defer specialist models | Start with exposure, concentration, drawdown and stress checks. Add covariance or factor models when the portfolio needs them. |
| Treasury and financing | Conditional | Model borrowing, funding, margin or cash yield when material. No actual collateral movement. |
| Execution research | Keep | Specify tradable prices, delay, fees, spread, liquidity and plausible adverse assumptions. |
| Execution trader | Drop live duties | Define how paper orders are filled, missed or cancelled. No venue supervision. |
| Trading systems engineer | Defer | Build only the event handling a paper run needs. No broker routing or exchange infrastructure. |
| Independent risk | Keep checks | Set limits before testing. Flag breaches automatically if possible. One researcher cannot provide independent oversight. |
| Operational risk | Combine | Define what to do on stale data, duplicate events, broken tests or corrupted records. |
| Legal counsel | Drop dedicated role | Check source terms, code licences, privacy and intended use. Exclude unresolved inputs. |
| Compliance and surveillance | Drop institutional machinery | No client surveillance desk or fund filings in this design. Use permitted information and preserve an honest account of results. |
| Trade support | Conditional | During paper runs, reconcile intended changes, pending orders, simulated fills, positions and cash. |
| Accounting and valuation | Keep simple arithmetic | Recompute profit and loss from holdings, prices, cash flows and costs. Skip formal fund NAV administration. |
| Performance attribution | Keep | Separate market exposure, incremental signal, sizing and implementation costs. |
| Internal audit | Drop department | Keep a reproducible run and periodically reproduce a result from scratch. |
| External providers | Drop live services | No broker, custodian, administrator or fund auditor is required for a local simulation. Data suppliers remain relevant. |

A solo researcher can skip a client conflicts committee and still respect data permissions, protect privacy and keep failed trials visible.

### What to build only when needed

| Research question | Smallest useful setup | Add only when the question changes |
|---|---|---|
| Does this variable predict anything? | Dated inputs, future outcome, naive forecast, chronological evaluation and uncertainty. | A trading simulator once the claim concerns profits. |
| Can the prediction support a strategy? | Holdings, cash, costs, realistic timing and an investable benchmark. | Borrow constraints for shorts, funding for perpetuals, rolls for futures, expiry and settlement rules for event contracts. |
| Does it improve what I already have? | Baseline and candidate portfolios at the same budget and on identical dates. | More detailed factor, correlation and capacity models if exposures interact materially. |
| Does it run correctly as information arrives? | Frozen version, dated decisions, simulated ledger, reconciliation and a pause rule. | Scheduling, notifications and recovery testing if left unattended. |

A forecasting study can finish successfully without producing a strategy. A replication that exposes an error is also a useful result.
