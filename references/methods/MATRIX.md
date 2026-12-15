# Hybrid Quant Team | Assignment matrix

[Dispatch](../roles/ORCHESTRATION.md) · [Questions](../roles/ESCALATION.md) · [Role directory](../roles/INTERACTIONS.md#role-directory)

Choose the decision owner first. Open that runbook, the [market rules](../markets/INDEX.md) for each leg and the relevant [clock](HORIZONS.md). Include the benchmark, hedge, collateral and currency conversion when material. Identify venue, effective terms, units and rights. Follow the mandate and dated contract facts. Return an infeasible plan to its owner.

## Choosing a tool

The Research Director (RD) [begins the task](../WORKFLOW.md) and sets `AQ_WORKFLOW` before the examples below. Public runs require this profile or an explicit `--workflow FILE`. Discovery does not touch the store. The isolated custody evaluator reads no research memory.

Run from the project root with Python 3.11 or later. Use `python -m scripts list --role ID` for discovery and `python -m scripts describe NAME` for inputs and limits. Add `--market CODE` for each leg, `--horizon CLOCK` and `--input-version 1` to discover, describe or run compatible operations. Run `python -m scripts run NAME --input FILE` on approved JSON. Use `--output PATH` to preserve a full result in a new study file. Reserve `--full` for inspection. Keep study files outside this package.

| ID | Decide | First check |
|---|---|---|
| RD | Is the next question worth pursuing? | Remaining budget, prior exposure and unresolved authority |
| RA | Does evidence transfer to this question? | Source families, contrary findings and claim scope |
| DE | Was the input available? | Dated versions, expected keys, stale or missing records |
| QR | What comparison can answer the claim? | Eligible training rows, matched outcomes and trial family |
| QD | Did implementation follow the plan? | Event order, feasible fills, cash and working quantities |
| MV | What survives independent review? | Reconstruct selection, events, balances and uncertainty |
| PM | Does the funded alternative improve the book? | Settlement cash, capacity, net benefit and constraints |
| RM | Can the book enter, hold and exit? | Reachable exposures, binding limits and exit under stress |
| [PRA](../roles/performance-reporting-analyst/RUNBOOK.md) | Which results and charts can be shown? | Audience release, version, owner decisions, units and requested views |

For a private report run `python -m scripts run final_report --input spec.json --html report.html` with study paths outside the package. Supply released paired comparisons with `--confidence confidence.json`. Append requested views with `--add-panels extras.json`. Pass the compact receipt and locator. See the [reporting runbook](../roles/performance-reporting-analyst/RUNBOOK.md#defaults-and-user-preferences) for the 26 standard charts and overrides.

**Read the decision first.** Exit 1 indicates an invalid request or I/O failure. Exit 2 or `dispatch.outcome=blocked` stops the affected path. A successful calculation returns `review_required`. Without an explicit decision, hold. Pass only scope, counts, units, result, blockers, next owner, evidence digest and an authorised locator. A digest identifies content and a role filter helps discovery. Both require separate [custody checks](../roles/STRUCTURE_RULES.md#paper-custody).

## Versioned handoff

Use `handoff_check` with a receipt and an independently pinned expectation. Carry question ID, sender, recipient, artifact locator, revision, parent IDs and versions, outstanding holds, `intended_use` (research, replay or paper) and the required `purpose`. Set `scope_record.version` to 1. Include study, hypothesis, markets, horizon and timezone-aware `as_of`. Add only the bindings needed for this handoff.

| Purpose | Required decision inputs |
|---|---|
| `brief` | Separate `signal` and `tradable_instrument`. Send the same hypothesis revision to DE and QR. |
| `data` | Release, terms and calendar IDs. DE publishes `de_instrument_release` with stable instrument IDs and known times. |
| `experiment` | Data bindings plus plan and build. Freeze comparison, costs, timing, selection and inference before access. |
| `portfolio` | Experiment bindings plus proposal and book. The desk also pins the evaluation and risk mandate before decisions. |

Have the recipient match purpose, use, scope and each `current_versions` entry. Replace changed inputs through a new revision, trace dependents and reopen affected decisions. A receipt validates structure only.

## Sample adequacy

1. Fix the economic decision threshold, uncertainty method, precision or power target, review dates, multiplicity adjustment and stopping rule before seeing results. Use development data for planning. Route unresolved choices through RD.
2. Count exclusions once. Separate warm-up, duplicates, unavailable inputs, unmatched pairs, immature outcomes and prior exposure. Identify dependence from overlapping labels, common dates, event families and shared shocks. Count independent units, completed horizons, regimes and stressed periods separately from price rows.
3. **No mature outcome** permits a mechanics check only. State when an outcome becomes available. **Short or dependent history** permits paired observations, sensitivity checks and break-even costs. If plausible dependence leaves too little precision, report the gap and withhold support. Do not keep extending the test until it passes.
4. **Long history** requires checks for membership, contract, cost and regime changes. Compare fixed subperiods. Keep pairing and time dependence intact during resampling. Count actual decisions separately from valuation dates. A long price series alone cannot establish precision.
5. Distinguish fitting, development walk-forward, protected out-of-sample evaluation and prospective paper records. Freeze selection, inputs, evaluator, costs, windows and refit policy before protected access. The custodian delivers results to MV. If selection used the results or access is uncertain, record development evidence and seek fresh confirmation.

## Performance and limits

For a trading claim, align net wealth, benchmark, effective cash rate, costs, flows and valuation times. Include opening wealth in drawdown and report peak, trough and recovery. Use native-period excess returns and sample volatility for Sharpe. Flag missing cash rates, zero dispersion, stale marks and inadequate history. Do not annualise irregular or dependent returns by default. Report paired net changes, turnover, fees and out-of-sample coverage. For a forecast or replication, use its prespecified loss or reproduction criterion.

Use `market_replay` on the [eight profiles](../markets/INDEX.md). MV independently checks the complete original request and full trace with `mv_market_check` before evaluating the claim. Preserve the old `replay` command for daily and weekly long-or-flat equity regression. Withhold unsupported paths and ask RD about missing terms. Send active incidents directly to QD, RM and PM.
