"""Read-only confidence views from v1 paired-period receipts."""
from datetime import date
from decimal import Decimal
from math import isfinite

from scripts.core.contracts import ContractError
from scripts.core.scope import digest
from .render import esc, GAIN, LOSS, FLAT, COLORS

VIEWS = {
    "confidence_forest": "Confidence intervals by comparison",
    "pass_rate": "Statistical pass rate",
    "rolling_confidence": "Rolling confidence intervals",
}
OUTCOMES = {"support": ("Passed", GAIN), "reject": ("Rejected", LOSS),
            "inconclusive": ("Inconclusive", "#e8a55d")}


def check(ok, reason):
    if not ok:
        raise ContractError("INVALID_CONFIDENCE", reason, next_owner="PRA")


def read_group(group, rolling=False):
    check(isinstance(group, dict), "Expected a label to receipt mapping")
    rule, rows, seen = None, [], set()
    for label, result in group.items():
        check(isinstance(label, str) and label.strip(), "Missing comparison label")
        if rolling:
            check(date.fromisoformat(label).isoformat() == label and (not rows or label > rows[-1][0]),
                  "Use increasing ISO window end dates")
        checksum = result["dispatch"]["evidence_digest"]
        check(result["operation"] == "qr_paired_periods" and result["output_version"] == 1
              and result["activation_allowed"] is False and result["status"] in ("ok", "insufficient")
              and checksum == digest({k: v for k, v in result.items() if k != "dispatch"}),
              "Use intact full paired-period results, including negative outcomes")
        identity = digest({k: v for k, v in result.items() if k not in ("dispatch", "artifact_locator")})
        check(identity not in seen, "Repeated comparison receipt")
        seen.add(identity)
        alpha, target, width = (Decimal(result[k]) for k in ("alpha", "threshold", "max_width"))
        n = result["counts"]["paired"]
        current = (alpha, target, width, result["horizon"], result["units"]["period"],
                   result["units"]["effect"], result["block_length"], result["counts"]["min_blocks"],
                   n if rolling else None)
        check(rule is None or current == rule, "Inconsistent comparison units, window size or decision rule")
        rule = current
        mean = Decimal(result["mean_delta"])
        interval = result.get("interval")
        lo, hi = map(Decimal, interval) if interval is not None else (None, None)
        verdict = result["verdict"]
        check(verdict in OUTCOMES and 0 < alpha < 1 and width > 0 and
              all(isfinite(float(x)) for x in (target, width, mean, lo, hi) if x is not None),
              "Invalid paired comparison")
        if interval is None:
            check(verdict == "inconclusive" and result["status"] == "insufficient",
                  "Missing interval for a decided test")
        else:
            check(lo <= hi, "Reversed confidence bounds")
            expected = "inconclusive"
            if result["precision_met"]:
                expected = "support" if lo > target else "reject" if hi <= target else "inconclusive"
            check(verdict == expected, "Recorded verdict disagrees with the interval")
        rows.append((label, float(mean), float(lo) if lo is not None else None,
                     float(hi) if hi is not None else None, verdict, n))
    return rows, rule


def interval_panel(rows, rule, rolling):
    alpha, target, width, horizon, period, unit, block, _, window = rule
    heading = VIEWS["rolling_confidence" if rolling else "confidence_forest"]
    description = (f"{float(1-alpha):.4%}".rstrip("%").rstrip("0").rstrip(".") +
                   f"% pointwise · candidate minus baseline ({unit}) · {horizon} · "
                   f"threshold {target} · max width {width} · block length {block}")
    if rolling:
        description += f" · {window} periods per window. Overlapping windows are descriptive."
    missing = sum(row[2] is None for row in rows)
    if missing:
        description += f" {missing} unavailable intervals. See data for details."
    out = [f'<p class="unit">{esc(description)}</p>']
    data = ['<details><summary>View data</summary><div class="scroll"><table><thead><tr>',
            '<th>Window end</th>' if rolling else '<th>Comparison</th>',
            '<th>Pairs</th><th>Mean</th><th>Lower</th><th>Upper</th><th>Result</th></tr></thead><tbody>']
    for label, mean, lo, hi, verdict, n in rows:
        cells = "".join(f"<td>{x:.8g}</td>" if x is not None else "<td>—</td>" for x in (mean, lo, hi))
        data.append(f"<tr><th>{esc(label)}</th><td>{n}</td>{cells}<td>{OUTCOMES[verdict][0]}</td></tr>")
    data.append("</tbody></table></div></details>")
    target = float(target)
    values = [target] + [x for row in rows for x in row[1:4] if x is not None]
    low, high = min(values), max(values)
    pad = (high-low or 1)*.09
    low, high = low-pad, high+pad
    def scale(x):
        return (x-low)/(high-low)
    height = 290 if rolling else max(180, 68+len(rows)*34)
    bottom = height-40
    chart_class = "rolling" if rolling else "interval"
    out.append(f'<svg class="{chart_class}" viewBox="0 0 690 {height}" aria-hidden="true">')
    for i in range(5):
        tick = low+(high-low)*i/4
        if rolling:
            x, y = 78, bottom-(bottom-22)*i/4
            out.append(f'<path class="grid" d="M86 {y}H640"/>')
        else:
            x, y = 140+i*100, bottom+21
            out.append(f'<path class="grid" d="M{x} 14V{bottom}"/>')
        anchor = "end" if rolling else "middle"
        out.append(f'<text x="{x}" y="{y+4}" text-anchor="{anchor}">{tick:.3g}</text>')
    threshold = f"M86 {bottom-(bottom-22)*scale(target)}H640" if rolling else f"M{140+400*scale(target)} 14V{bottom}"
    out.append(f'<path stroke="#e8a55d" stroke-dasharray="5 4" d="{threshold}"/>')
    prev = None
    for i, (label, mean, lo, hi, verdict, _) in enumerate(rows):
        status, color = OUTCOMES[verdict]
        if rolling:
            x = 86+554*i/max(1,len(rows)-1)
            if i in {round(j*(len(rows)-1)/3) for j in range(4)}:
                out.append(f'<text x="{x}" y="{bottom+24}" text-anchor="middle">{esc(label)}</text>')
        else:
            y = 30+i*34
            out.append(f'<text x="10" y="{y+5}">{esc(label[:13])}</text>'
                       f'<text x="561" y="{y+5}" style="fill:{color}">{status}</text>')
        if lo is None:
            prev = None
            continue
        if rolling:
            y, a, b = [bottom-(bottom-22)*scale(v) for v in (mean, lo, hi)]
            if prev:
                px, py, pa, pb = prev
                out.append(f'<path fill="{COLORS[1]}" opacity=".22" d="M{px} {pa}L{x} {a}L{x} {b}L{px} {pb}Z"/>'
                           f'<path stroke="{COLORS[0]}" stroke-width="2" d="M{px} {py}L{x} {y}"/>')
            prev = x, y, a, b
            line = f"M{x} {a}V{b}"
            color = COLORS[0]
        else:
            x, a, b = [140+400*scale(v) for v in (mean, lo, hi)]
            line = f"M{a} {y}H{b}M{a} {y-5}v10M{b} {y-5}v10"
        out.append(f'<g><title>{esc(label)} · {mean:.5g} [{lo:.5g}, {hi:.5g}] · {status}</title>'
                   f'<path d="{line}" stroke="{color}" stroke-width="{1 if rolling else 2}"/>'
                   f'<circle cx="{x}" cy="{y}" r="4" fill="{color}"/></g>')
    out.append('</svg><p class="unit">Dots show means. The dashed line marks the threshold.</p>')
    return heading, "".join(out+data)


def pass_panel(rows):
    n = len(rows)
    counts = {key: sum(row[4] == key for row in rows) for key in OUTCOMES}
    passed = counts["support"]
    out = [f'<p class="unit">{passed} of {n} comparisons passed ({passed/n:.1%}). '
           'Includes inconclusive results. Rolling windows are excluded.</p>',
           '<svg viewBox="0 0 690 205" aria-hidden="true">']
    data = ['<details><summary>View data</summary><table><tr><th>Decision</th><th>Count</th><th>Share</th></tr>']
    for i, (key, count) in enumerate(counts.items()):
        label, color = OUTCOMES[key]
        y = 40+i*60
        out.append(f'<text x="10" y="{y+5}">{label}</text><rect x="140" y="{y-12}" width="385" height="24" fill="#202226"/>'
                   f'<rect x="140" y="{y-12}" width="{385*count/n}" height="24" fill="{color}"/>'
                   f'<text x="675" y="{y+5}" text-anchor="end">{count} / {n} · {count/n:.1%}</text>')
        data.append(f'<tr><th>{label}</th><td>{count}</td><td>{count/n:.1%}</td></tr>')
    return VIEWS["pass_rate"], "".join(out+["</svg>"]+data+["</table></details>"])


def confidence_panels(bundle):
    check(isinstance(bundle, dict) and not set(bundle)-{"comparisons", "rolling"}, "Unknown confidence fields")
    rows, rule = read_group(bundle.get("comparisons", {}))
    rolling, rolling_rule = read_group(bundle.get("rolling", {}), True)
    panels = {}
    if rows:
        if any(row[2] is not None for row in rows):
            panels["confidence_forest"] = interval_panel(rows, rule, False)
        panels["pass_rate"] = pass_panel(rows)
    if any(row[2] is not None for row in rolling):
        panels["rolling_confidence"] = interval_panel(rolling, rolling_rule, True)
    return panels
