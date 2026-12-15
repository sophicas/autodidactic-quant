# From ticks to years

[Matrix](MATRIX.md) · [Market sheets](../markets/INDEX.md) · [Sample checks](MATRIX.md#sample-adequacy)

**Clock ownership.** QR names the clocks. DE confirms the historical calendar and availability. QD verifies the first action. MV challenges a boundary. RM sets monitoring according to exposure.

## Keep clocks separate

Specify observation frequency, usable time after processing, decision cutoff, earliest realistic fill, holding or prediction horizon, outcome availability, refit dates, risk checks and reporting grid. Store UTC time plus historical venue zone, session ID and sequence. Use actual calendar dates for scheduled decisions and elapsed time for latency. A tick model can trade daily. An annual rebalance may still require intraday margin checks.

| Clock | Construct the permissible input and action | Review |
|---|---|---|
| Tick, message, trade or quote | Rebuild snapshot and sequenced changes. Separate event, receipt and strategy time. Process only events available before the decision. Apply processing and routing delay before considering depth. | Replay gaps, out-of-order packets, ties, queue uncertainty and partial fills. Cluster by episode or session. |
| Subsecond to minute | Declare interval closure, origin and label. Assign a shared endpoint to one interval only. A completed bar can be used only after receipt and computation. | Delay the last event. Reject fills inferred from a high or low without a feasible path. |
| Minutes to hours | Align to sessions, breaks and early closes. Declare handling of partial bars, auctions, halts, overnight holds and funding boundaries. | Rebuild one irregular session. Group all overlapping labels and related instruments when splitting. |
| Daily | Name the venue close or continuous-market boundary, official publication and tradable next event. Keep overnight gaps and applicable carry. | A closing signal cannot use the same auction if its order cutoff has passed. |
| Weekly | Select the final scheduled session or explicitly named weekday and fallback. Keep the target between checks. | Use the published session calendar. Missing prices cannot change the scheduled week-end. |
| Monthly | Select a venue month-end and reconcile cross-market closures. Use only then-available accounts and constituents. | Compare announcement, effective date and any subsequent revision. Count distinct months. |
| Quarterly or half-yearly | Fix fiscal versus calendar period, publication lag, rebalance and maturity. Keep real valuations between decisions. | Restated accounts cannot overwrite old inputs. Collapse overlapping horizons into appropriate dependence groups. |
| Yearly or multi-year | Define decision anniversary, holiday fallback, required trailing years and next outcome. Split studies on completed origins. | Separate annual decisions from more frequent marks. With few origins prioritise path cases and scenarios over inference. |
| Event-triggered, any scale | Fix trigger source, revision rule, known time, reaction delay, end condition and grouping ID. | Count genuinely distinct events and unresolved outcomes. Do not force irregular arrivals into an annualisation formula. |

## Match the operation

Select `tick`, `subsecond`, `minute`, `intraday`, `daily`, `weekly`, `monthly`, `quarterly`, `half_yearly`, `yearly`, `multi_year` or `event`. Use `qr_paired_periods` with the exact dated calendar, ordered pairs, unit, block length, minimum blocks and precision rule. Keep `qr_paired_blocks`, `mv_paired_bounds` and `mv_boundary_cases` on their weekly designs. Never relabel events or sparse annual observations as weeks.

For replay use microsecond timestamps and an explicit sequence for ties. If finer ordering matters and the feed cannot establish it, block the comparison. A bar alone supplies no intrabar order.

## Build and test the calendar

1. Generate expected sessions independently of available rows. Map local time with historical offsets. Reject ambiguous local times without a stored offset or sequence. Keep the original zone.
2. Assign each event once. Require evidence of order for ties. Record the latest usable vintage of every input, then the earliest feasible action under venue rules. Never align markets by date string alone.
3. At each fit origin require all training outcomes to be known. Purge overlaps with scoring and reserved observations. Carry warm-up state across a boundary only when the plan permits it. Keep one score per declared origin.
4. Return first and last usable times, incomplete buckets, blocked origins, next eligible fills, calendar revision and exception IDs. Rebuild after a clock, release, venue rule, horizon or time-zone change.

Check ambiguous local times in UTC and verify the schedule against dated venue notices. A generic calendar cannot establish historical trading status.
