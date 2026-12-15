# Self-learning architecture for the Hybrid Quant Team

[Team workflow](HYBRID_QUANT_TEAM.md#orchestration) · [Timing](#when-memory-changes) · [Retrieval](#how-much-to-load) · [Reuse by role](#3-what-each-role-can-reuse) · [Review a lesson](#from-a-recurring-problem-to-a-check) · [Corrections](#6-correct-the-record-and-recover-safely) · [Local store](#using-the-local-store)

**Working, episodic, semantic and procedural memory · Paper only**

A future study should be able to answer three questions. **What did we establish? What has already been tried or seen? Which check would catch a known mistake?** Each answer needs a source, a scope and a way to tell when it no longer applies.

Here, self-learning means using reviewed work to improve the next decision. A finding can save a repeated investigation. A failed attempt can reveal prior exposure. A verified defect can justify a regression test. None of these automatically changes a mandate, rewrites a runbook or authorises a paper action.

**Current boundary.** The [mandatory workflow](WORKFLOW.md) retrieves context and records released receipts for RD. Public calculator dispatch requires a private profile. RD checks permission to release each summary and decides what to pass on. The tool does not monitor chats, authenticate workers or access protected evaluation records. Initialise one external database per authorised audience and reuse it across studies.

## Four kinds of memory

```mermaid
flowchart TD
    accTitle: How the team learns from shared study records
    accDescr: Checkpoint working state and record released events. Independently reviewed findings and procedures can return to the next assignment. Withdrawal removes dependent material from reuse.
    A[Nine-role research team] --> W[Working memory]
    W --> E[Record a permitted event]
    E --> H[(Episodic memory)]
    H --> Q{Reusable insight?}
    Q -->|No| K[Retain as research history]
    Q -->|Yes| V{Independent review}
    V -->|Rejected or pending| K
    V -->|Verified finding| S[(Semantic memory)]
    V -->|Verified method| P[(Procedural memory)]
    P --> T[Reviewed checks and regression tests]
    H -->|History on request| R[Selective retrieval]
    S --> R
    P --> R
    R --> W
    M[Corrections and maintenance] --> H
    M --> S
    M --> P
```

| Memory | What it preserves | How it returns |
|---|---|---|
| Working | One current checkpoint per study and task, including the remaining allowance and next check | Resume only the latest valid checkpoint. A withdrawn checkpoint signals a gap. |
| Episodic | Dated accounts of attempts, failures, decisions and corrections | Inspect the study timeline or explicitly search prior events. A failed run stays a failed run. |
| Semantic | Reviewed findings with conditions, evidence and reasons to reconsider | Retrieve only accepted findings for the relevant scope. |
| Procedural | Reviewed methods and pointers to verified checks | Retrieve the procedure, inspect its test and verify applicability. Retrieved text is never executed. |

## 1. Where learning enters the workflow

The main session acts as Research Director (RD), assigns one subagent per needed specialist and follows the [dispatch loop](roles/ORCHESTRATION.md#dispatch-loop) for the [shortest valid route](roles/ORCHESTRATION.md#choose-the-shortest-route). RD decides whether earlier work answers a new question. An existing assignment or correction resumes at the first affected owner. A paper incident goes straight to Development, Risk and Portfolio.

These are the seven connections involving KB in the [original flowchart](HYBRID_QUANT_TEAM.md#orchestration). The diagram omits the rest of the team for clarity. Dotted arrows preserve evidence while work proceeds. Solid arrows capture a decision or connect RD to prior work.

```mermaid
flowchart LR
    accTitle: Research knowledge in the Hybrid Quant Team
    accDescr: The Director consults prior work and records dispositions. Experiments, validation and attribution supply evidence. Research answers, declined allocations and retirement close different decisions.
    BT[Experiments and backtests] -.->|Attempts| KB[(Research Knowledge Base)]
    MV[Model Validator] -.->|Review findings| KB
    PA[Reconciliation and attribution] -.->|Reconciled observations| KB
    MV -->|Research question answered| KB
    PC[Portfolio comparison] -->|No added value| KB
    PA -->|Retired| KB
    KB <--> RD[Research Director]
```

| Point in the workflow | What to preserve | How it can change later work |
|---|---|---|
| **Discovery · RD ↔ KB** | Question, alternatives, prior exposure, budget, disposition and conditions for reopening | Reuse a sufficient scoped answer, identify a missing check or commission a distinct question. |
| **Experimentation · BT, MV** | All attempts, including failures and retries, selected version, review findings, objections and permitted evidence references | Reconstruct the search and verify repairs. A completed research-only answer ends here. |
| **Portfolio comparison · PC** | Funded alternative, unchanged book, assumptions and reason for declining | Revisit the allocation when relevant conditions change. Zero allocation leaves the scientific verdict intact. |
| **Paper observation · PA** | Reconciled events, attribution, restrictions and confirmed closing state on retirement | Distinguish a fault from an economic question. Return a new question to RD through the existing route. |

Every assignment still ends at the requested decision. An experiment plan stops at the Quantitative Researcher. A supported trading claim reaches Portfolio only when that work was requested. If storage is unavailable, RD reports the blocker and holds dependent work. Missing evidence that affects a decision remains a hold.

## 2. Keep the study record separate from reusable knowledge

| Information | Who controls it | What a later assignment may use |
|---|---|---|
| **Current work** | RD tracks the latest accepted version, dependencies, owner, budget, holds and next check. | Resume from a verified handoff. An unfinished task or late receipt cannot replace an accepted version. |
| **Study evidence** | Each owner supplies versioned inputs, attempts and decisions. The named custodian controls protected evaluation. | Authorised evidence and its provenance, including failed work and uncertainty. The study remains the source of truth. |
| **Reusable findings and checks** | The specialist proposes a use. A separate reviewer checks new guidance. The recipient verifies applicability. | A short, scoped finding, diagnostic or verified check linked to the supporting work and any superseding decision. |

Use the [existing handoff fields](roles/INTERACTIONS.md#how-a-handoff-works). Identify the question, version, parents, owner, decision time and zone, intended use, result, evidence locator, restrictions and next check. Preserve a returned or failed attempt with its status. Only an accepted conclusion may be presented as an answer.

Link only the versions relevant to the decision. A comparison depends on the hypothesis, release, instrument terms, calendar, plan and build. A portfolio change also depends on the funded proposal and dated account state. Record which earlier findings influenced a choice so that later corrections reach the studies that used them.

For reuse, add **when it applies**, **what to check**, **what would invalidate it** and **who reviewed it**. Keep source material read-only and raw data, study outputs and restricted records outside the skill. If retention is prohibited, keep only permitted metadata or withhold the item.

### When memory changes

**Record a material event as it happens. Review reusable lessons when a decision closes. Reorganise only the affected records.** A chat session may contain several decisions or end halfway through one. The study ID and version connect the work across sessions.

| Trigger | Immediate work | Work that can wait |
|---|---|---|
| Ordinary turn or repeated tool output | Keep only what the current step needs. Skip a durable write if nothing material changed. | No reflection call. |
| Attempt, access, handoff or decision | Append the permitted facts, IDs and status once. Update the task checkpoint. Preserve failures, retries and all actual protected access in their proper records. | Summarising, grouping and proposing advice. |
| Correction, revoked permission, hold or breach | Apply the restriction immediately. Exclude affected derivatives and cached copies from reuse. Follow [recovery rules](#6-correct-the-record-and-recover-safely). | Root-cause analysis and improved wording. |
| Question answered, defect verified, proposal declined or incident resolved | Record the disposition. Check only new evidence for a reusable finding, a testable repair or a conflict. Skip lesson writing if none exists. | Independent review of proposed guidance. Pending guidance stays out of normal retrieval. |
| Context pressure, interruption or session end | Save outstanding changes and a compact resume point with version, accepted work, unresolved items, limits and next check. | No global rewrite. Resume from the last durable checkpoint even if there was no clean shutdown. |
| Duplicate guidance, contradictions, changed evidence or a growing review backlog | Group affected items by scope and source. Preserve contrary evidence and links to the originals. | Consolidate the changed group at the next authorised review. Skip unchanged groups. |

Parallel workers return separate receipts. RD reconciles versions and dependencies. A retry of the same write keeps the same event ID. A new experiment attempt gets a new ID. Advance the consolidation checkpoint only after the reviewed changes are saved. No background service is assumed.

**Working context has its own limit.** Reserve room for the next operation, its result and the answer. If space runs short, drop reproducible tool output first, then condense completed work to decisions and locators. Reload current constraints and verify versions when resuming. A context summary cannot establish a new research finding.

## 3. What each role can reuse

RD selects the applicable [method rules](methods/MATRIX.md) and passes a short, authorised selection of prior work with the assignment. The [role runbooks](roles/INTERACTIONS.md#role-directory) govern the decisions. The KB has no agent or approval power.

| Role | Consult before deciding | Record for RD | Check before reuse |
|---|---|---|---|
| [RD · Research Director](roles/research-director/RUNBOOK.md) | Related questions, prior access, costs, reasons work stopped | Brief or disposition, remaining allowance and reopening condition | Match mechanism, instrument aliases, benchmark, horizon, windows and user authority. |
| [RA · Research Analyst](roles/research-analyst/RUNBOOK.md) | Primary sources, contrary findings and rival mechanisms | Sourced hypothesis, baseline, falsifier and limits on transfer | Trace shared sources. Repeated reporting adds no independent evidence. |
| [DE · Data Engineer](roles/data-engineer/RUNBOOK.md) | Release history, rights, revisions and availability defects | Dated release or withdrawal, exclusions and affected versions | Recheck usable time, calendar, permissions and source version at the requested cutoff. |
| [QR · Quantitative Researcher](roles/quantitative-researcher/RUNBOOK.md) | Earlier designs, trial families, dependence and known exposure | Prespecified comparison, uncertainty plan, selection and stopping rules | Verify an eligible DE release and mature outcomes. Count related searches before confirmation. |
| [QD · Quantitative Developer](roles/quantitative-developer/RUNBOOK.md) | Reference calculations, reproducible failures and tested repairs | Build identity, attempts, trace, regression evidence and reconciled state | Replay the relevant path on the current build and inputs. |
| [MV · Model Validator](roles/model-validator/RUNBOOK.md) | Frozen plan, full search, access history, objections and authorised evidence | Scoped verdict, limitations, affected versions and permitted repair request | Reconstruct independently in fresh context. Check actual access and reviewer independence. |
| [PM · Portfolio Manager](roles/portfolio-manager/RUNBOOK.md) | Supported scope, prior comparisons, funding and attribution | Funded comparison, decline, exposure proposal or explicit paper decision | Rebuild against the current book and costs. Revisit any changed size or funding source. |
| [RM · Risk Manager](roles/risk-manager/RUNBOOK.md) | Applicable limits, previous breaches, open restrictions and stresses | Scoped clearance, block, pause or release of a named restriction | Recalculate reachable exposure, liquidity and exit capacity. Previous clearance cannot transfer to a new proposal. |
| [PRA · Performance & Reporting Analyst](roles/performance-reporting-analyst/RUNBOOK.md) | Current audience release, decisions and requested views | Private report locator and coverage gaps | Recheck parent versions and access. Withhold superseded reports. Keep detailed outputs outside shared memory. |

For new experiments DE and QR may work in parallel from one accepted hypothesis. QR supplies provisional clocks and verifies the released data before finalising the plan. A changed hypothesis reopens both branches. A previous study cannot substitute for this check.

## 4. Retrieve only what can inform this decision

1. **Check access first.** Verify the recipient, purpose, version, current permissions and custodian’s access record before each lookup or reuse. Restrict the search itself, including titles, counts, snippets, rankings and caches. A matching hash identifies content. A caller-supplied flag cannot establish permission. Withhold material if rights are unclear.
2. **Recover obligations separately.** Carry forward current restrictions, withdrawals, previously inspected periods and outstanding objections from the authoritative records. Never omit these to fit a relevance limit. An empty search cannot establish a clean history or lift a hold.
3. **Compare scope.** Match the claim, mechanism, instrument aliases, population, benchmark, costs and decision threshold. Check [each material leg](markets/INDEX.md), venue terms and effective dates. Compare [observation, decision, fill and outcome clocks](methods/HORIZONS.md) and the [evidence stage](methods/MATRIX.md#sample-adequacy). Overlapping events and label windows can connect studies with different names.
4. **Choose the permitted use.** A current answer to the same question can be reused within its limits. A related result can suggest a check or a rival explanation. Conflicting findings travel together with the differences that could explain them. A withdrawn finding stays available for audit only.
5. **Keep the assignment small.** Send the applicable instruction, scope, evidence locator, exceptions and acceptance test. Fetch a permitted slice only when it can change the decision. Record which references the worker actually received, what influenced the decision and any conflict found. A fresh conversation still inherits the study’s exposure history.

**Protected evaluation has a separate path.** Freeze the plan, selection, build, inputs, evaluator, costs and permitted refits before access. The named custodian sends protected outputs directly to MV. Keep values, rankings, result-dependent hints and revealing failure descriptions out of shared retrieval, author prompts, repair notes and logs accessible to candidate builders. Use a reproducible development case for repair.

MV releases only the authorised decision and evidence for its recipient. Record inherited context, actual viewers, access times and influence on selection in the restricted study record. If access is uncertain or results informed a revision, classify the affected comparison as exploratory and seek fresh confirmation. Splitting work across agents sharing files cannot guarantee isolation.

### How much to load

First resolve the current assignment and mandatory restrictions by exact ID. Then search approved, in-scope summaries for the specific decision. Return short matches with scope, date, status and source references. Expand only the evidence needed to decide, including material counterevidence. Stop when the acceptance check is answerable. If a required fact is missing, request it or hold the decision.

Test **0, 256 and 1,024 tokens of optional guidance per assignment** before selecting defaults. These are trial settings. Never truncate required evidence or controls to meet them. When a precise source excerpt fits, use it directly. When several sources compete for space, use a reviewed synthesis and check decisive details against the originals. Reuse references within an unchanged assignment. Recheck rights and version before each read.

**Stored memory has a separate budget.** Keep one permitted copy of large evidence and link to it. Evict derived caches first, then rebuildable indexes. Retire superseded advice from active search while preserving required history under the applicable retention policy. If required evidence cannot be retained, flag the gap and stop dependent reuse.

## 5. Decide what deserves to be learned

Preserve the event before interpreting it. A negative result may be good evidence. A software failure may say nothing about the hypothesis. Apply the [four verdicts](roles/STRUCTURE_RULES.md#4-use-distinct-decisions) before drawing a research conclusion.

| Outcome | Decision to retain | Appropriate next use |
|---|---|---|
| **Invalid** | First material defect and affected evidence | Return data to DE, method or selection to QR, implementation to QD. MV rechecks the repair. |
| **Inconclusive** | Missing coverage, maturity, precision or fresh evidence | RD can defer or close. Record what would resolve the gap. |
| **Rejected** | The valid comparison and the prespecified condition it failed | Close that claim. A new investigation needs a distinct rationale. |
| **Supported** | Effect, uncertainty, scope, objections and permitted use | Reuse only within that scope. Portfolio value, risk clearance and activation remain separate decisions. |
| **Stopped for resources** | Work completed, remaining uncertainty and cost to resume | RD decides whether new work fits the budget. No scientific verdict follows from a stop alone. |

### From a recurring problem to a check

Any assigned worker may propose a lesson. RD sends it to a separate reviewer with the relevant expertise and permitted evidence. MV reviews challenges to a research claim. For a workflow check, the receiving specialist can review it if independent of its author. Record the reviewer, evidence, scope, objections and outcome. Self-review leaves new guidance pending. This review can wait without delaying the original answer.

```mermaid
flowchart TD
    accTitle: Review a proposed lesson before reuse
    accDescr: Keep the original event. Verify the cause and test a proposed check or advisory against contrary evidence. Unresolved or superseded guidance stays out of active use.
    Event[Preserve the original receipt] --> Cause{Cause and scope verified?}
    Cause -->|No| Hold[Keep for investigation]
    Cause -->|Yes| Kind{Can a test detect it reliably?}
    Kind -->|Yes| Test[Reproduce the fault and test a clean case]
    Kind -->|No| Advice[State the trigger, limits and counterevidence]
    Test --> Review{Verified for this use?}
    Advice --> Review
    Review -->|No| Hold
    Review -->|Yes| Use[Link the scoped guidance to its evidence]
    Use -->|Evidence changes| Withdraw[Withdraw and trace affected decisions]
    Withdraw --> Cause
```

- **Locate the first failure.** Separate a source revision, a methodological error, a code defect and an unreconciled event. Link downstream symptoms to their cause. Compare with earlier reports before adding a duplicate.
- **Test a repeatable defect.** Demonstrate failure on the old path, success after repair and correct behaviour on a clean boundary. A pattern in code can prompt inspection. A reproducible test must cover the behaviour that actually failed. MV rechecks any affected claim independently.
- **Keep judgement conditional.** Record the trigger, supporting and contrary evidence, exceptions and the observation that would change the advice. The receiving specialist must be able to explain why it applies. Unresolved advice remains a question.
- **Separate review from implementation.** A specialist can propose a verified check for the shared tools or a runbook. It becomes mandatory only through an authorised, tested change to the relevant procedure. A required check that fails to run leaves the decision on hold. Retrieval frequency and profitable backtests confer no authority.

### After a lesson is used

At the next relevant handoff, the recipient reports whether the guidance changed a decision, caught a confirmed defect, raised a false alarm or duplicated an existing check. Link that assessment to the version used. If a check now runs reliably in code, keep its rationale with the test and drop the repeated prompt reminder.

Conflicting evidence or repeated false alarms trigger review. The responsible specialist can propose narrowing, replacing or retiring the advice. Apply the same independent check to a replacement. Preserve the original rationale and effective dates. Retiring advice cannot silently disable a required test or lift an open restriction.

## 6. Correct the record and recover safely

Preserve the old decision and attach a dated replacement or withdrawal. Trace the affected release, plan, build, trials, verdict, proposal and any active paper version. Include later studies that relied on the withdrawn finding. Suspend dependent reuse, including cached summaries. Follow the [change review rules](roles/STRUCTURE_RULES.md#5-reopen-the-decisions-a-change-affects). Missing links leave the affected scope unresolved.

**Active exposure comes first.** If invalid evidence affects a running version, a binding limit is breached or critical state is unknown, alert QD, RM and PM immediately. QD or RM pauses affected instructions. Verify containment before investigating. QD reconciles orders, fills, holdings and cash. MV rechecks affected evidence. RM rechecks limits and identifies each restriction lifted or retained. Only PM can authorise a verified [start or restart](roles/STRUCTURE_RULES.md#pause-and-restart). A prior approval found in the KB cannot resume anything.

Repeat only affected reviews. Record the replacement receipts and who verified them before restoring use. For unresolved choices follow [specialist → RD → user](roles/ESCALATION.md). Continue independent work within budget.

## 7. What the team can verify today

The [shared tools](methods/MATRIX.md#choosing-a-tool) in the [operation registry](../scripts/registry.toml) operate on supplied inputs. They can check parts of this design without a knowledge base. Select only the operation required by the assignment.

| Decision | Existing operations | What still needs review |
|---|---|---|
| Is this work related or already exposed? | `rd_scope_diff`, `rd_exposure`, `ra_source_families` | Completeness of prior work, access history and transfer of the claim |
| Can this receipt be used? | `manifest`, `handoff_check`, `evidence_slice` | Actual permissions, correct parents, decisive result and recipient acceptance |
| Was the search accounted for? | `qr_trial_family`, `mv_selection_audit` | Omitted attempts, independence and valid inference |
| What changes after a correction? | `release_delta`, `impact` | Completeness of dependencies, containment and renewed decisions |

RD checks the decision separately from the calculation status. Inspect exceptions, limits, holds, units, counts and the authorised locator. An `ok` result can contain a breach or a pause. Missing decisions cannot advance. Role filters aid discovery and provide no access control. The [handoff checker](../scripts/core/handoff_check.py) disables activation, and [historical replay has limited coverage](methods/MATRIX.md#performance-and-limits). Neither is a paper execution service.

### Using the local store

Use `python -m scripts.memory --store PATH` followed by a command below. Supply an absolute path ending in `.sqlite3` in an existing private directory outside this skill. The Python installation needs SQLite with FTS5. Each store belongs to **one authorised sharing group**. Keep it under RD’s control. The current mandate, custody records and authoritative holds take precedence on every read and write.

| Command | Purpose |
|---|---|
| `init` | Create a new store. Refuse to overwrite an existing file. |
| `resume --scope S --study ID` | Recover task checkpoints, all open holds and prior exposure notices for the scope. |
| `write --scope S --input FILE` | Save one released UTF-8 JSON record from outside the skill. Use `-` for standard input. |
| `recall --scope S --query TEXT` | Search accepted guidance. Narrow with `--layer semantic` or `--layer procedural`. Request `--layer event` separately for episodic evidence. |
| `pending --scope S` | Group unreviewed proposals by topic for RD. |
| `get --scope S --id ID` | Inspect one available record, including review status and feedback for a proposal. Use for review and provenance, never as an approval shortcut. |
| `history --scope S --study ID` | Inspect the timeline and withdrawal markers without recovering withdrawn text. |
| `affected --scope S --id ID` | List newly invalidated records across studies by withdrawal ID. Notify the affected owners. |

Use a stable scope ID for compatible authorised work. Match purpose, market, clock and evidence permissions before sharing. A scope is a search filter. Anyone with file access can read the database. Use separate files for incompatible audiences. Exclude raw data, protected findings, secrets and private records even from summaries. Only record an exposure notice if its existence and wording are cleared.

**Search limits.** All query terms must match. Exact topic matches come first, then recent entries. The tool checks up to 50 candidates and packs whole results into `--bytes` (default 1,024 UTF-8 bytes). A truncated response means material was omitted. Narrow the query or raise the allowance if needed. This byte limit differs from a model token count. Controls are returned separately even at zero allowance. For history, pending and affected, pass the returned cursor to `--after` until it is null. Start each new review from the first page.

### Record fields

Every write needs `id`, `kind`, `study`, `version`, `role`, `actor`, `summary`, `evidence` and `visibility`. Use the responsible role ID and a stable actor ID. RD must verify the actor and clearance first. The only allowed visibility is `released`. Evidence and check references are opaque IDs resolved against the study, never commands or file contents. The store timestamps receipt in UTC. Preserve decision time and original provenance in the source record.

| Kind | Additional fields | Rule |
|---|---|---|
| `event` | `topic`, `outcome`, `parents` | Record what happened, including negative outcomes. Use an empty parent list only for independent work. |
| `checkpoint` | `task`, `previous`, `parents`, `next`, `remaining` | Use null for the first checkpoint and the current head ID for the next. Include all relied-on sources even when replacing a checkpoint. |
| `semantic` | `topic`, `parents`, `conditions`, `invalidate` | Propose a finding with at least one supporting event or accepted lesson. |
| `procedural` | Same as semantic plus `check` | Identify the verified check. Changes to shared code still require separate review and tests. |
| `review` | `target`, `decision` | An independent reviewer records `accept` or `reject` on the same study and version. Record reasons in the summary. |
| `feedback` | `target`, `effect` | For an accepted lesson record `helped`, `missed`, `false_alarm`, `duplicate` or `neutral`. Feedback never promotes a lesson. |
| `exposure`, `hold` | None | Record only the shareable restriction. Exposure persists across sessions. |
| `resolve` | `target` | Mirror an authoritative release from the same hold owner role and study. This cannot lift operational restrictions. |
| `withdraw` | `target` | Withdraw an event, checkpoint or lesson. All dependent items lose eligibility in the same transaction. Holds and exposure survive. |

IDs, topic and outcome use up to 120 ASCII letters, digits, dots, colons, underscores or hyphens, starting with a letter or digit. Free text fields (`summary`, `conditions`, `invalidate`, `next`, `remaining`) allow 480 characters each. Parent lists contain up to 64 distinct in-scope IDs. Each ID identifies one immutable write across the file. Repeating the same write is safe. A changed payload needs a new ID.

**Consolidation.** Compare pending items with accepted guidance on the same topic. Reject duplicates with reasons. To merge findings, propose a new lesson citing the still-valid underlying events, obtain a fresh review and withdraw superseded advice. A withdrawn parent invalidates all its dependants. Do not make the replacement depend on a record being retired. Review affected studies before reuse. Withdrawal suppresses records while keeping the audit history. It does not erase bytes, so exclude anything that cannot be retained under this policy.

### How to evaluate the proposed design

Compare the same assignments **with and without optional guidance**. Hold the model, routing, evidence and required controls fixed. First vary retrieval allowance. Then compare direct excerpts, reviewed summaries and a combination under the same allowance. Separately compare per-turn, session-end and decision-based consolidation on identical event sequences, including interrupted and resumed work. Keep evaluation tasks separate from the material used to write the guidance.

- Count input and output tokens across all workers, retrieval, review and consolidation per correct, completed decision. Track cached inputs separately, plus latency, peak context and storage growth.
- Measure missed evidence, incorrect use of retrieved material, repeated defects caught and false alarms. Prefer the least costly approach that preserves decision quality and passes the controls below.
- Check that a superseded release stops dependent reuse, an unrelated study can proceed and a new agent inherits prior exposure.
- Treat leakage of protected information, loss of a binding hold or reuse of a stale approval as a failed design check. Retain adverse results and review the cause before widening use.

The role boundaries and retrieval budgets are local design choices. Measure their effects on assignments before changing defaults.
