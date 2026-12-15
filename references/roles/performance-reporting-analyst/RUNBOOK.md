# Performance & Reporting Analyst (PRA)

[Dispatch](../ORCHESTRATION.md#results-closeout) · [Routes](../INTERACTIONS.md#route-map) · [Tools](../../methods/MATRIX.md#choosing-a-tool)

Decide which released findings can be shown and how to present them. Stay independent of strategy design and preserve the owners' verdicts. Never open protected results, run a new trial, sign decisions, lift holds or start a paper book.

```mermaid
flowchart TD
    RD[RD supplies decisions, release and preferences] --> Check{Current and authorised?}
    Check -->|No| Gap[Return permitted blocker to RD]
    Check -->|Yes| Build[Render supported views]
    Build --> Match{Matches decisions and request?}
    Match -->|Presentation defect| Build
    Match -->|Evidence defect| Gap
    Match -->|Yes| Return[Private report and compact receipt to RD]
```

## First check and stop

Check audience, parent versions, evidence digest, approved window, benchmark, units, costs, restrictions and user exclusions. Match net paths and comparison series by interval, currency and start. Keep development, validation and paper periods separate. Require QD reconciliation and PM attribution before showing paper comparisons or attributing returns. A matching digest alone grants no access.

Report the scoped decision, why it succeeded or failed, sample and uncertainty, limitations and all holds. Include available charts for rejected work. For a blocked or unfinished study without releasable numbers, give the permitted explanation alone. Preserve the distinction between a scientific verdict and an operational hold. Never invent missing data or treat an omitted view as zero.

Fix presentation defects within budget. Route evidence defects through RD to the owner, unresolved choices directly to RD. Repeat only on corrected evidence or a changed request. Stop when RD can verify the decision, decisive values, units, labels, requested coverage and gaps against the accepted versions, or identify the blocker.

## Generate privately

Use approved paths outside the package. Use the existing full JSON written by `--output` when the entire file is cleared. Avoid pasting arrays, HTML or `--full` into chat.

```text
python -m scripts run final_report --role PRA --input ../study/spec.json --source ../study/performance.json --html ../study/report-v1.html
```

For a full `replay` result add `"schedule":"daily"` or `"schedule":"weekly"` to the spec. Use a separate report for each requested schedule. For a released extract omit `--source` and provide decimal `returns` net of costs plus `frequency`. Omit both for narrative or panel-only reporting. Use a new filename each time. HTML includes underlying plotted data in tables, even when collapsed. Only pass data cleared for that audience.

Minimal illustrative spec for an existing performance file

```json
{
  "title": "Weekly allocation review",
  "version": "study-03 / build-2",
  "evidence": "MV-07 and PM-02, weekly test period",
  "verdict": "rejected",
  "summary": "Net returns fell below the agreed baseline.",
  "uncertainty": "The window contains one stress event.",
  "limitations": "One market. No paper results.",
  "holds": ["No allocation"]
}
```

Use `supported`, `rejected`, `inconclusive`, `blocked`, `unfinished` or `declined`. Use `holds: []` when clear. A rendered negative outcome or active hold returns exit 2. Keep the report and relay the block. Exit 1 indicates invalid input or I/O failure. Send RD only the private locator, compact receipt, material omissions and next check. Keep artifacts out of shared memory.

## Defaults and user preferences

Use the built-in black terminal layout with muted orange headings for all HTML reports unless the user requests another style. Keep the chart index, desktop panel pairs, narrow-screen single column and underlying values available. Monthly returns use green for gains, red for losses and grey for zero. Comparison series use distinct colours. Correlations use blue and purple.

For an optional price panel use kind `candlestick` with aligned `open`, `high`, `low` and `close` series in chronological order. Green indicates a close above the open, red below and grey unchanged. Use released OHLC observations at the requested frequency. Never infer intraperiod highs and lows from closing returns.

The standard report covers 26 charts when the inputs are available. Omit `charts` and `metrics` to show all available standard views and supplied extras. Keep the decision and restrictions visible. Respect requested formats. If a requested view cannot be rendered, provide the permitted data or explain the gap.

### Adding views

Reuse the saved spec and released source files. For “also show” requests, append IDs in `add_charts` or supply a small `--add-panels extras.json` file for new views. Repeat the flag for additional files. Both preserve the current selection, including an explicit `charts` list. Give each extra panel a unique ID. A collision with an existing panel fails. Keep these file references with the study for later additions. Optional `chart_notes` maps chart IDs to brief released explanations. Notes appear only for rendered charts.

```text
python -m scripts run final_report --input ../study/spec.json --confidence ../study/confidence.json --add-panels ../study/extras.json --html ../study/report-v2.html
```

Omit optional files when absent. Each extras file maps IDs directly to panels. An illustrative `extras.json` contains only the requested addition.

```json
{"fill_rate":{"title":"Fill rate","unit":"%","kind":"line","labels":["Jan","Feb"],"series":{"Filled":[98,96]}}}
```

For “only” or exclusions set ordered `charts` or `metrics` lists, using `[]` to suppress a group. Clear any additions that would reintroduce excluded views. These lists select whole views. Remove excluded series from the input too.

### Confidence evidence

Pass `--confidence confidence.json` or embed the same object in `confidence`. Use full released v1 `qr_paired_periods` receipts from `--output`. Map each comparison name to its receipt under `comparisons` and each window end date (YYYY-MM-DD) to its receipt under `rolling`. Within each set verify common horizon, units, alpha, threshold and precision rule. Check the planned family and calendar against the owner’s release before reporting.

| Standard ID | Interpretation |
|---|---|
| confidence_forest | Show the estimated mean difference, interval at the study's confidence level and economic threshold for each named comparison with bounds. |
| pass_rate | Count supported, rejected and inconclusive comparisons across the complete named family. The denominator includes all three outcomes. Individual returns and rolling windows do not enter this count. |
| rolling_confidence | Show the estimate and pointwise interval for each dated window. Overlapping windows share observations. These intervals do not establish simultaneous confidence or independent replications. |

Identify missing receipts and withheld intervals. Never infer tests from the return path, count a missing result as a failure or present a partial family as complete. These figures describe comparison results. They cannot replace validation or authorise paper activity.

### Performance and owner panels

| View IDs | Inputs and conventions |
|---|---|
| equity, excess, gross_net | Growth of one unit. Supply aligned decimal benchmark_returns and gross_returns for comparisons. Excess is the difference between compounded returns in percentage points. |
| drawdown, duration, distribution | Include opening wealth for peaks. Duration counts intervals. Histogram uses net interval returns. |
| volatility, sharpe, sortino | The default is 20 intervals. A requested rolling view needs a full window. Prespecify an integer from 2 through the available return count. Never shorten it silently. Use native-period sample volatility and ratios, matched cash_returns or zero-rate sensitivity. Inline mar defaults to zero. Undefined ratios remain gaps. |
| monthly | Supply dates as increasing YYYY-MM-DD interval ends for daily or monthly data. Check completeness and disclose partial months. |
| Metric IDs | total_return, max_drawdown, volatility, sharpe, sortino, cagr, turnover, fees. CAGR requires a measured source span. Turnover and fees require recorded fills. |

Use released owner calculations for the following panels. Supply only applicable groups and explain missing material evidence. Each entry in `panels` needs a unit, ordered text labels and named numeric columns of equal length. Standard IDs supply title and kind. Custom IDs require both. Use line, bar, heatmap, table or candlestick. Line and bar allow six series. Use `data` for extra named scalar values with units.

| Evidence | Standard panel IDs |
|---|---|
| MV robustness | in_out_sample, sensitivity, walk_forward |
| QD trading costs | turnover, costs |
| PM and RM portfolio | allocation, correlation, risk_contribution |
| PM attribution | strategy_attribution, asset_attribution, factor_attribution |
| Reconciled paper operations | paper_comparison, slippage |

Example fields to merge for a narrow user request

```json
{
  "charts": ["drawdown", "slippage"],
  "metrics": ["max_drawdown", "Filled orders"],
  "data": {"Filled orders": 38},
  "panels": {
    "slippage": {"unit": "bp", "labels": ["Jan", "Feb"], "series": {"Realised": [2, 3]}}
  }
}
```
