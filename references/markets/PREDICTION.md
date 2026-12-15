# Prediction markets

[Markets](INDEX.md) · Apply the actual payout rules for each event.

| Role | Additional work before handoff |
|---|---|
| RD / RA | Distinguish forecasting accuracy from tradable profit. Name the event, official source, time zone, resolution wording, revision rules and alternative interpretations. |
| DE | Preserve event family, rule versions, outcome set, bid sizes, quote units, trading cutoff, determination, dispute, void and payment timestamps. Retain unresolved events. |
| QR | Group related outcomes by event across splits. Forecast before the cutoff. Score binary probabilities with mean squared probability error, compare with a known-at-time forecast and report calibration counts. Assess profit separately at achievable prices. |
| QD | For a complementary unit binary book only, YES ask = 1 − best NO bid, with corresponding size. For a fully paid long, net result = quantity × (payout − fill price) − charges. Preserve locked cash until release. |
| MV | Recheck settlement against the recorded version. Test unit conversions, ties, delays, voids and partial fills. Do not score unresolved events as losses or delete them silently. |
| PM / RM | Enumerate compatible joint outcomes. Limit aggregate event loss and locked collateral. Recognise offsets only when settlement and collateral rules support them. |
