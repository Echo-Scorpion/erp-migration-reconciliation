"""Self-contained, escaped HTML primitives for the offline evidence viewer."""

from __future__ import annotations

from html import escape

CSS = """
:root{--bg:#f3f5f3;--ink:#152e35;--muted:#45616a;--line:#d1dddc;--green:#096353;--light:#e0f2e9;--paper:white;--warn:#82400d;--accent:#bd632f}
*{box-sizing:border-box}body{background:var(--bg);font:16px/1.5 system-ui,sans-serif;color:var(--ink);margin:0}
header{background:#123039;color:white}header>div,main{max-width:1140px;margin:auto;padding:1.3rem 4%}
header>div{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:.6em}
header strong{display:flex;gap:.75em;align-items:center;font-size:1.1rem}
header strong:before{content:'';display:inline-block;height:22px;width:19px;border:2px solid #8dddc3;border-top-width:6px;box-shadow:5px -4px 0 -2px #123039,5px -4px 0 0 #8dddc3}
header span{color:#b3d7d5;font-size:.9rem}h1,h2,h3,p{margin:.3em 0 .75em;line-height:1.32}
h1{font-weight:680;font-size:clamp(1.6rem,3.2vw,2.4rem);letter-spacing:-.035em}
h2{font-size:1.3rem;letter-spacing:-.018em}h3{font-size:1rem}
a{color:var(--green);text-underline-offset:.2em}
p,li,small{max-width:80ch}p,li{line-height:1.58}p,small,.soft{color:var(--muted)}small{font-size:.87rem}
.kicker{font-weight:700;letter-spacing:.13em;color:var(--green);font-size:.78rem;text-transform:uppercase;margin:.6em 0}
.card,details{background:var(--paper);border:1px solid var(--line);border-radius:10px;margin:0 0 1.2em;padding:1.35em;min-width:0}
.card>:last-child,details>:last-child{margin-bottom:0}.top{border-top:4px solid var(--green)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,20em),1fr));gap:1.2rem}
.space{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:.65em}
.scroller{overflow:auto;max-width:100%;margin:.45em 0 1.1em}table{width:100%;border-collapse:collapse;text-align:left;font-size:.93rem;font-variant-numeric:tabular-nums}
th,td{padding:.55em .8em;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}
th{font-size:.84rem;background:#edf3f1;color:#304e58;font-weight:630}td{white-space:pre-wrap}
td.n{text-align:right}th:first-child{border-radius:5px 0 0 0}
.lite{background:#e8efed;padding:.85em 1em;border-radius:6px;margin:1em 0}
.good,.warn,.unknown{display:inline-flex;align-items:center;font-size:.84rem;font-weight:700;line-height:1.5;padding:.25em .72em;border-radius:5px}
.good{background:var(--light);color:#095747}.warn{color:var(--warn);background:#fff0d7}.unknown{background:#e9e7fa;color:#413686}
code,pre{font: .91em/1.55 ui-monospace,Consolas,monospace;overflow-wrap:anywhere;white-space:pre-wrap}
button,select,input,textarea{font:inherit;padding:.61em .95em;border-radius:6px;max-width:100%;border:1px solid #779390;color:var(--ink);background:white}
button{min-height:44px;background:var(--green);color:white;border-color:var(--green);font-weight:600;cursor:pointer}
button:hover{background:#084c42}button:disabled{opacity:.62;cursor:default}button.secondary{background:white;color:var(--green)}
summary{font-weight:660;cursor:pointer;overflow-wrap:anywhere}details[open]>summary{margin-bottom:1em}
a:focus-visible,button:focus-visible,select:focus-visible,summary:focus-visible,input:focus-visible,textarea:focus-visible,.scroller:focus-visible{outline:3px solid #c15a19;outline-offset:3px}
label{font-size:.95em;font-weight:600;display:flex;flex-direction:column;gap:.4em}
[hidden]{display:none!important}.long{overflow-wrap:anywhere}
@media(max-width:650px){.card,details{padding:1em}th,td{padding:.45em .5em}table{font-size:.88rem}header>div,main{padding:1rem 4%}
body{font-size:15px}
.scroller table{display:block;width:auto}
.scroller thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.scroller tbody{display:grid;gap:.7rem}
.scroller tr{display:block;border:1px solid var(--line);border-radius:6px;overflow:hidden}
.scroller td{display:grid;grid-template-columns:minmax(6.8em,40%) minmax(0,1fr);gap:.6em;padding:.36em .65em}
.scroller td:first-child{background:#edf3f1;font-weight:680}
.scroller td:last-child{border-bottom:0}
.scroller td:before{content:attr(data-heading);font-weight:600;color:#355761}
.scroller td span{min-width:0;overflow-wrap:anywhere}}
@media print{header{color:black;background:none}button,.controls{display:none}.scroller{overflow:visible}.card,details{break-inside:avoid}*{color:black!important}}
"""


def esc(value):
    return escape(str(value), quote=True)


def table(headers, rows, caption):
    head = "".join(f"<th scope='col'>{esc(x)}</th>" for x in headers)
    body = "".join(
        "<tr>"
        + "".join(
            f"<td data-heading='{esc(h)}'><span>{esc(value)}</span></td>"
            for h, value in zip(headers, row, strict=True)
        )
        + "</tr>"
        for row in rows
    )
    if not body:
        return "<p>No rows.</p>"
    return (
        f"<div class='scroller' tabindex='0' role='region' aria-label='{esc(caption)}'>"
        f"<table aria-label='{esc(caption)}'><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def shell(title, sub, body, script="", extra=""):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{esc(title)}</title><style>{CSS}{extra}</style></head>
<body><header><div><strong>{esc(title)}</strong><span>{esc(sub)}</span></div></header>
<main>{body}</main><script>{script}</script></body></html>"""


def amount(n, scale):
    if n is None:
        return "Unknown"
    whole, frac = divmod(abs(n), 10**scale)
    return ("−" if n < 0 else "") + str(whole) + (f".{frac:0{scale}d}" if scale else "")


def summary(part, *, limited=False):
    d = part["decision"]
    scale = part.get("scale", 0)
    status = d["status"]
    kind = {"match": "good", "review": "warn", "snapshot_only": "unknown"}[status]
    text = {"match": "Match", "review": "Review", "snapshot_only": "Snapshot only"}[status]
    if limited and status == "match":
        kind, text = "unknown", "Stock views agree"
    html = f"<div class='space'><h3>Stock comparison</h3><span class='{kind}'>{text}</span></div>"
    html += f"<p>Expected <b>{amount(d['expected_total_ea'], scale)} EA</b> · Observed <b>{amount(d['observed_total_ea'], scale)} EA</b></p>"
    if part["first"]:
        html += f"<h3>First difference · {esc(d['first_divergence'])}</h3>"

        def entries():
            for name in ("source", "target"):
                e = part["first"][name]
                if e is None:
                    yield name.title(), "No next event", "—", "—", "—", "—"
                else:
                    yield (
                        name.title(),
                        e["event"],
                        e["lot"],
                        (e["src"] or "Outside") + " → " + (e["dst"] or "Outside"),
                        amount(e["ea"], scale),
                        e["at"],
                    )

        html += table(
            ["Journal", "Event", "Lot", "Movement", "EA", "UTC"],
            entries(),
            "First unequal journal entries",
        )
    elif status == "snapshot_only":
        html += "<p>Target history unavailable. The first divergent movement is unknown.</p>"
    else:
        html += "<p>Journals agree through the cutoff. No divergent event.</p>"
    if part["findings"]:
        html += table(
            ["Lot", "Location", "Expected EA", "Replayed EA", "Observed EA"],
            (
                (
                    x["lot"],
                    x["location"],
                    amount(x["expected_ea"], scale),
                    amount(x["replayed_ea"], scale),
                    amount(x["observed_ea"], scale),
                )
                for x in part["findings"]
            ),
            "Balance differences",
        )
    elif status == "review":
        html += "<p>Closing balances agree. The movement histories differ.</p>"
    else:
        html += "<p>No difference in the available closing balances.</p>"
    return html
