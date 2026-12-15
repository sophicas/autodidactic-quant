# Autodidactic Quant

Autodidactic Quant is a Python toolkit and operating guide for systematic research. It helps a small research team frame quant questions, check data and timing, design and validate experiments, simulate markets, assess portfolio risk, and retain reviewed research history. It supports research and paper trading; live trading is outside its scope.

![Quant workflow diagram](https://raw.githubusercontent.com/sophicas/autodidactic-quant/5f10bbb124a2bd2a2c26689e201cb71fa12f0845/references/diagrams/quant-flow.svg)

## Research workflow

The Research Director (RD) frames the question, checks scope and prior exposure, and chooses the shortest route. For an experiment, the Research Analyst shapes a falsifiable hypothesis; Data Engineering (DE) and Quantitative Research (QR) establish usable inputs and a prespecified comparison; Quantitative Development (QD) implements it; and the Model Validator (MV) reviews the evidence. A supported trading claim may proceed to Portfolio Management (PM), with Risk Management (RM) reviewing the proposed exposure. Only a recorded PM decision can start or restart a paper book.

```mermaid
flowchart TD
    U[User objective and limits] --> RD[Research Director]
    RD -->|Frame question and check scope, exposure, budget| RA[Research Analyst]
    RA --> H[Hypothesis, baseline and falsifier]
    H --> DE[Data Engineering]
    H --> QR[Quantitative Research]
    DE -->|Dated, usable release| QR
    QR -->|Frozen comparison and criteria| QD[Quantitative Development]
    QD --> EXP[Reproducible experiment]
    EXP --> MV[Model Validation]
    MV -->|Data defect| DE
    MV -->|Method defect| QR
    MV -->|Implementation defect| QD
    MV -->|Rejected, inconclusive or research answer| RD
    MV -->|Supported trading claim| PM[Portfolio Management]
    PM --> CMP[Compare funded portfolios after costs]
    CMP --> RM[Risk Management]
    RM -->|Resize or decline| PM
    RM -->|Clear exact proposal| PM
    PM -->|Recorded paper decision| QD
    QD --> PAPER[Paper-only operation]
    QD -. Pause .-> PAPER
    RM -. Monitor and pause .-> PAPER
    PAPER --> RD
```

Each handoff uses independent checks, current evidence and an owner decision.

## Research memory

The private memory system keeps current task state separate from study history and reviewed reusable knowledge. RD retrieves the relevant context and restrictions before work, then records released decisions and receipts. Potential lessons are independently reviewed before reuse; withdrawals invalidate dependent material. Custody records govern paper-book authority.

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

Use one private store per authorized sharing group. Keep memory databases, study artifacts, raw data, and protected evaluation results outside the repository. See the [Research Workflow](references/WORKFLOW.md) and [memory architecture](references/MEMORY_ARCHITECTURE.md).

## How the project is split

- **`scripts/`** contains the Python CLI, registered operations, data checks, research calculations, validation, replay, portfolio/risk controls, reporting, workflow, and memory implementation.
- **`references/roles/`** contains the role runbooks and team handoffs.
- **`references/markets/`** contains market-specific assumptions and checks.
- **`references/methods/`** contains shared research methods, clocks, sample standards, and tool selection.
- **`SKILL.md`** connects the project to AI agents that support skill files; `scripts/` and `references/` support standalone use.

## Roles

| Role | Responsibility |
|---|---|
| **RD — Research Director** | Scope, priority, budget, dispatch, handoffs, and closeout |
| **RA — Research Analyst** | Mechanism, sources, rival explanations, and falsifiers |
| **DE — Data Engineer** | Provenance, availability, point-in-time releases, and coverage |
| **QR — Quantitative Researcher** | Model, baseline, experiment design, and inference |
| **QD — Quantitative Developer** | Implementation, reproducibility, replay, and paper operations |
| **MV — Model Validator** | Independent reconstruction, challenge, and evidence verdict |
| **PM — Portfolio Manager** | Funded comparison, allocation, attribution, and retirement |
| **RM — Risk Manager** | Exposure, limits, stress, clearance, and pause authority |
| **PRA — Performance & Reporting Analyst** | Audience-cleared reports, charts, and coverage gaps |

RD is the coordinating role. Specialist roles own their decisions and acceptance checks; consult the [team guide](references/TEAM_GUIDE.md), [role interactions](references/roles/INTERACTIONS.md) and [orchestration](references/roles/ORCHESTRATION.md).

## Market split

Market sheets describe the rules that differ by instrument. Load one for each instrument leg, including benchmarks, hedges, collateral, and conversions when relevant.

| Market code | Scope |
|---|---|
| `EQUITIES` | Shares and ETFs: corporate actions, total return, and executable proxy |
| `INDICES` | Published index levels: membership, methodology, and tradable proxy distinctions |
| `FUTURES` | Listed contracts: expiry, rolls, margin, and variation cash |
| `OPTIONS` | Listed options: premium, exercise, assignment, and delivery |
| `CRYPTO_SPOT` | Spot crypto: venue books, balances, fees, and feed recovery |
| `PERPETUALS` | Perpetual swaps: funding, margin, and linear/inverse settlement |
| `PREDICTION` | Event contracts: close, determination, and settlement |
| `FX` | Spot FX: two currency legs, conversion, and value dates |

Multi-leg studies keep each leg's terms, clock, and ledger, then reconcile the combined decision and exposure. See the [market index](references/markets/INDEX.md).

## Methods

The [method matrix](references/methods/MATRIX.md) selects the appropriate operation and evidence standard by role, market, and horizon. Shared methods cover point-in-time availability, versioned handoffs, sample adequacy, dependence-aware comparisons, uncertainty, costs, and performance. The [horizon guide](references/methods/HORIZONS.md) distinguishes observation, decision, execution, and outcome clocks. Freeze criteria and selection rules before protected evaluation; keep development results distinct from fresh out-of-sample and prospective paper evidence.
