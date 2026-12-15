# Crypto spot

[Markets](INDEX.md) · Treat each venue and pair separately.

| Role | Additional work before handoff |
|---|---|
| RD / RA | Specify asset, network, base, quote and venue. Identify whether the result depends on transfers, cross-venue convergence or stablecoin parity. |
| DE | Capture product status, tick and size increments, minimum order, fee tier, maintenance intervals, timestamps, snapshot and ordered updates. Detect missing sequence ranges under the feed's rules. |
| QR | Fix the continuous-market day boundary, stale quote rule and time-alignment tolerance. Segment outages. Preserve genuine zero-activity periods. |
| QD | Reconcile snapshot and deltas using the feed's absolute or incremental semantics. Charge maker or taker fees in the specified currency. Simulate reserved balances, partial fills and transfer delays. No implicit short inventory. |
| MV | Replay a snapshot, duplicate update, gap and resynchronisation. Verify a round trip and whether fee currency changed inventory. |
| PM / RM | Track cash and inventory by venue. Shock stablecoin value, unavailable withdrawals, fee-tier change and stranded inventory. Test each venue independently before aggregating. |
