"""Offline terminal report. All author-supplied text is escaped."""
from html import escape
from math import ceil, floor, log10

COLORS = ("#67bcb6", "#8daee4", "#d9a361", "#ad9bd9", "#d78279", "#99bd89")
GAIN, LOSS, FLAT = "#61bd91", "#df807c", "#929ca7"
SIGNED = {"strategy_attribution", "asset_attribution", "factor_attribution", "walk_forward"}


def direction(value):
    return GAIN if value > 0 else LOSS if value < 0 else FLAT

STYLE = """
*{box-sizing:border-box}
:root{color-scheme:dark;--bg:#050505;--ink:#d3d6db;--accent:#e8a55d;--muted:#a2aab4;--rule:#2a2e34}
body{margin:0 auto;max-width:1760px;padding:0 18px 24px;background:var(--bg);color:var(--ink);
font:14px/1.45 Consolas,"Liberation Mono",monospace;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
a,summary{color:var(--accent);cursor:pointer;text-decoration:none}
a:hover,summary:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
header,.bar,.head,.meta,.legend{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header,.bar,.head,.label,.metrics dt,summary,.legend{text-transform:uppercase}
header{border-bottom:1px solid var(--accent);font-weight:bold;color:var(--accent);letter-spacing:.05em}
.brand{background:var(--accent);color:#080604;font-weight:bold}
.bar{background:#21180f;color:var(--accent);border-left:3px solid var(--accent);font-weight:bold}
.brand{font-size:20px;padding:4px 12px}
.version{margin-left:auto;color:var(--ink)}
.head{padding:15px 0 8px}
h1,h2,p,dl,dd{margin:0}
h1{font-size:clamp(19px,2vw,29px);line-height:1.15;letter-spacing:-.025em}
.verdict{margin-left:auto;background:#351b0a;border:1px solid #a9600b;color:#ffb644;padding:2px 12px}
.rejected,.blocked{color:#ff8a7a;background:#310d08;border-color:#9f3725}
.supported{color:#85dfae;background:#08291a;border-color:#357157}
.lead{font:16px/1.45 "Segoe UI",sans-serif;max-width:110ch}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(143px,1fr));margin:15px 0 10px;
border:1px solid var(--rule);background:var(--rule);gap:1px}
.metrics div{background:#0c0e11;padding:9px 12px;min-width:0}
.metrics dt,.label{color:var(--accent);font-size:13px;font-weight:bold}
.metrics dd{font-size:22px;font-weight:bold;margin-top:3px}
.notes{display:grid;grid-template-columns:1fr 1fr;gap:6px 24px;font-size:13px;color:#d5d3cf}
.notes b{margin-right:9px}
.meta,footer{color:var(--muted);font-size:13px}
.meta{padding:6px 0 12px}
.bar{padding:5px 10px;justify-content:space-between;letter-spacing:.035em}
.bar a{color:inherit}
nav{border-bottom:1px solid var(--rule)}
nav summary{padding:8px 10px}
.links{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:5px;padding:6px 10px 14px}
.links a{color:var(--ink)}
.links b{color:var(--accent)}
main{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;padding:10px 0}
article{min-width:0;border:1px solid var(--rule);padding:0 14px 10px;display:flex;flex-direction:column;scroll-margin-top:6px}
article:only-child,article:last-child:nth-child(odd){grid-column:1/-1}
article:target{border-color:var(--accent)}
h2{display:flex;gap:10px;align-items:center;padding:7px 0;border-bottom:1px solid var(--rule);
color:var(--accent);font-size:16px;text-transform:uppercase;line-height:1.2}
h2 a{margin-left:auto;color:var(--muted);font-size:12px}
.num{background:#2a1e11;color:var(--accent);padding:2px 5px;font-size:14px}
.unit{font-size:13px;color:var(--muted);padding:7px 0}
.note{border-left:2px solid var(--accent);padding-left:9px;margin:9px 0;font-size:13px}
.legend{gap:5px 18px;font-size:13px;margin-bottom:4px}
.legend span:before{content:"";display:inline-block;width:17px;border-top:3px solid;margin:0 6px 4px 0}
svg{display:block;width:100%;max-height:355px;margin:auto 0}
svg.interval{max-height:none}
svg.rolling{max-height:380px}
svg text{font:15px Consolas,monospace;fill:#a6afb9}
svg .grid{stroke:#25292e;stroke-width:1}
svg .zero{stroke:#766956}
svg [fill]:hover{opacity:.8}
article summary{padding-top:8px;font-size:12px}
.scroll{overflow:auto;max-height:360px;scrollbar-color:#785026 #151310}
.matrix{margin:auto 0}
table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:13px}
td,th{padding:6px;text-align:right;border-bottom:1px solid #272521}
th{color:var(--accent);background:#100e0c}
thead th{position:sticky;top:0}
th:first-child{text-align:left;position:sticky;left:0}
thead th:first-child{z-index:1}
.matrix table{border-spacing:2px;border-collapse:separate}
.matrix td,.matrix th{padding:9px 4px;text-align:center;border:0}
.matrix td{font-weight:bold}
tbody tr:hover{background:#241c11}
.gaps{border-left:3px solid var(--accent);padding:0 15px;margin:12px 0}
footer{border-top:1px solid var(--accent);padding-top:10px}
@media(max-width:1230px){.metrics{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media(max-width:1060px){main{grid-template-columns:minmax(0,1fr)}}
@media(max-width:640px){body{padding:0 8px 12px}.metrics,.notes{grid-template-columns:1fr 1fr}.notes{display:block}
.notes p{margin-top:6px}.metrics dd{font-size:18px}.version{margin:0 0 5px}header{gap:6px;font-size:12px}
article{padding:0 7px 8px}h2{font-size:14px}.verdict{margin-left:0}svg text{font-size:18px}
svg .minor{display:none}}
@media print{*{print-color-adjust:exact}body{padding:0}main{display:block}article,.metrics{break-inside:avoid;margin-bottom:10px}
nav,details,h2 a{display:none}.matrix{max-height:none;overflow:visible}.matrix table{font-size:10px}}
"""


def esc(value):
    return escape(str(value))


def table(labels, series, heat=False, key=""):
    cls = "scroll matrix" if heat else "scroll"
    rows = [f'<div class="{cls}"><table><thead><tr><th>Label</th>']
    rows.extend(f"<th>{esc(k)}</th>" for k in series)
    rows.append("</tr></thead><tbody>")
    scale = max((abs(x) for col in series.values() for x in col if x is not None), default=0) or 1
    for i, label in enumerate(labels):
        rows.append(f"<tr><th>{esc(label)}</th>")
        for col in series.values():
            x = col[i]
            if x is None:
                rows.append("<td>—</td>")
            elif heat:
                rgb = "50,163,111" if x > 0 else "193,72,80" if x < 0 else "95,104,114"
                if key == "correlation":
                    rgb = "79,137,192" if x >= 0 else "172,116,187"
                alpha = .19 + .36 * abs(x)/scale
                short = f"{x:.2f}" if len(series) <= 6 else f"{x:.1f}"
                if x and float(short) == 0:
                    short = f"{x:.2g}"
                rows.append(f'<td title="{esc(x)}" style="color:#f0f2f4;background:rgba({rgb},{alpha:.3f})">{short}</td>')
            else:
                rows.append(f"<td>{esc(x)}</td>")
        rows.append("</tr>")
    return "".join(rows) + "</tbody></table></div>"


def bounds(values, kind):
    lo, hi = min(values), max(values)
    if kind == "bar" or lo == hi:
        lo, hi = min(lo, 0), max(hi, 0)
    span = hi-lo or 1
    base = 10**floor(log10(span/4))
    step = next(m*base for m in (1, 2, 2.5, 5, 10) if m*base >= span/4)
    low = floor(lo/step)
    high = max(low+1, ceil(hi/step))
    return [i*step for i in range(low, high+1)]


def plot(labels, series, kind, chart_id=""):
    ticks = bounds([v for col in series.values() for v in col if v is not None], kind)
    n = len(labels)
    step = 550 / n

    def y(v):
        return 244 - 218 * (v - ticks[0]) / (ticks[-1] - ticks[0])

    out = ['<div class="legend">']
    colors = {"drawdown": (LOSS,), "duration": (COLORS[2],), "volatility": (COLORS[3],),
              "excess": (COLORS[1],), "gross_net": (COLORS[1], COLORS[0]),
              "costs": (COLORS[2], COLORS[1], COLORS[3]), "slippage": (COLORS[2],)}.get(chart_id, COLORS)
    signed = chart_id in SIGNED and kind == "bar" and len(series) == 1
    items = series.items()
    if kind == "candlestick" or signed:
        items = [("Up" if kind == "candlestick" else "Positive", []),
                 ("Down" if kind == "candlestick" else "Negative", []), ("Flat", [])]
        colors = (GAIN, LOSS, FLAT)
    for j, (key, col) in enumerate(items):
        last = f" · {col[-1]:.5g}" if kind == "line" and col[-1] is not None else ""
        out.append(f'<span style="color:{colors[j]}">{esc(key)}{last}</span>')
    out.append('</div><svg viewBox="0 0 690 292" aria-hidden="true">')
    for v in ticks:
        cls = "grid" if v else "zero"
        out.append(f'<path d="M86 {y(v)}h550" class="{cls}"/>'
                   f'<text x="78" y="{y(v)+5}" text-anchor="end">{v:.4g}</text>')
    # Evenly spaced ticks include the final interval. Full labels remain in the table.
    count = min(n, 5)
    for j in range(count):
        i = round(j*(n-1)/max(1, count-1))
        label = str(labels[i])
        short = label if len(label) <= 12 else label[:11]+"…"
        x = 86+step*(i+.5)
        cls = "minor" if count == 5 and j in (1, 3) else "tick"
        out.append(f'<path d="M{x} 26V244" class="grid"/>'
                   f'<text class="{cls}" x="{x}" y="271" text-anchor="middle">{esc(short)}</text>')
    if kind == "candlestick":
        for i, (op, high, low, close) in enumerate(zip(*(series[k] for k in ("open", "high", "low", "close")))):
            color = direction(close-op)
            x, width = 86 + step*(i+.5), min(30, .62*step)
            out.append(f'<g><title>{esc(labels[i])} · O {op} H {high} L {low} C {close}</title>'
                       f'<path d="M{x} {y(high)}V{y(low)}" stroke="{color}" stroke-width="1.4"/>'
                       f'<rect x="{x-width/2}" y="{min(y(op), y(close))}" width="{width}" '
                       f'height="{max(1, abs(y(op)-y(close)))}" fill="{color}"/></g>')
        return "".join(out) + "</svg>"
    for j, (key, col) in enumerate(series.items()):
        color = colors[j]
        path = []
        for i, v in enumerate(col):
            if v is None:
                continue
            x = 86 + step*(i+.5)
            tip = f"<title>{esc(key)} · {esc(labels[i])} · {v:.6g}</title>"
            if kind == "bar":
                if signed:
                    color = direction(v)
                w = .74*step/len(series)
                left = x + w*(j-len(series)/2)
                out.append(f'<rect x="{left}" y="{min(y(v),y(0))}" width="{w}" '
                           f'height="{abs(y(v)-y(0))}" fill="{color}">{tip}</rect>')
            else:
                start = i == 0 or col[i-1] is None
                path.append(f'{"M" if start else "L"}{x:.3f},{y(v):.3f}')
                if n < 30 or start or i+1 == n or col[i+1] is None:
                    out.append(f'<circle cx="{x}" cy="{y(v)}" r="3" fill="{color}">{tip}</circle>')
        if path:
            out.append(f'<path d="{" ".join(path)}" stroke="{color}" stroke-width="2.2" fill="none"/>')
    return "".join(out) + "</svg>"


def panel(title, unit, labels, series, kind="line", *, chart_id=""):
    body = table(labels, series, kind == "heatmap", chart_id)
    if kind in ("line", "bar", "candlestick"):
        body = plot(labels, series, kind, chart_id) + f"<details><summary>View data</summary>{body}</details>"
    return esc(title), f'<p class="unit">{esc(unit)}</p>{body}'


def document(spec, cards, figures, gaps, note, source_id):
    title = esc(spec["title"])
    verdict = esc(spec["verdict"])
    out = ["<!doctype html><html lang=en><head><meta charset=utf-8>",
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           f"<title>{title}</title><style>{STYLE}</style></head><body>",
           '<header id="top"><span class="brand">AQ</span> Portfolio analytics / Research report',
           f'<span class="version">{esc(spec["version"])}</span></header>',
           f'<div class="head"><h1>{title}</h1><b class="verdict {verdict}">{verdict.upper()}</b></div>',
           f'<p class="lead">{esc(spec["summary"])}</p>']
    if cards:
        out.append('<dl class="metrics">')
        for name, value in cards:
            out.append(f'<div><dt>{esc(name)}</dt><dd>{esc(value)}</dd></div>')
        out.append('</dl>')
    out.append('<section class="notes">')
    for field in ("uncertainty", "limitations", "holds"):
        value = spec[field] if field != "holds" else " · ".join(spec[field]) or "None reported"
        out.append(f'<p><b class="label">{field.title()}</b>{esc(value)}</p>')
    out.append(f'</section><p class="meta">{esc(note)}</p>')
    if figures:
        out.append(f'<div class="bar" id="index">Chart monitor / {len(figures):02} views'
                   '<a href="#evidence">Evidence ↓</a></div>')
        out.append('<nav><details><summary>Chart index</summary><div class="links">')
        for i, (name, _) in enumerate(figures, 1):
            out.append(f'<a href="#c{i}"><b>{i:02}</b> {name}</a>')
        out.append('</div></details></nav><main>')
        for i, (name, body) in enumerate(figures, 1):
            out.append(f'<article id="c{i}"><h2><span class="num">{i:02}</span>{name}'
                       f'<a href="#index">Index ↑</a></h2>{body}</article>')
        out.append('</main>')
    if gaps:
        out.append('<section class="gaps"><h2>Unavailable evidence</h2>' +
                   "".join(f"<p>{esc(item)}</p>" for item in gaps) + "</section>")
    out.append(f'<footer id="evidence">Evidence · {esc(spec["evidence"])}<br>SHA-256 · {source_id}'
               '<p>For review only. No paper activation or trading authority. &nbsp; <a href="#top">Top ↑</a></p></footer></body></html>')
    return "".join(out)
