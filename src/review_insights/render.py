"""Rendering a Report as one self-contained HTML document."""
from __future__ import annotations

from html import escape

from .models import CategoryStat, Report

_CSS = """
:root{--ink:#1d2a2e;--muted:#5d6b6f;--paper:#f3f5f4;--card:#ffffff;--line:#d9dfdd;
--good:#1f6f54;--good-bg:#e3f1ea;--mid:#8a8f91;--bad:#a8402c;--bad-bg:#f8e6e1}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);
font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
main{max-width:62rem;margin:0 auto;padding:2.5rem 1.25rem 4rem}
h1,h2,.num{font-family:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif}
h1{font-size:2.4rem;line-height:1.15;margin:0 0 .25rem}
h2{font-size:1.5rem;margin:0 0 .25rem}
.period{color:var(--muted);margin:0 0 2rem}
.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(9rem,1fr));gap:.75rem;margin-bottom:1rem}
.stat{background:var(--card);border:1px solid var(--line);border-radius:.5rem;padding:.9rem 1rem}
.stat .num{display:block;font-size:2.2rem;line-height:1.1}
.stat .label{color:var(--muted);font-size:.9rem}
.stat.avg{background:var(--ink);color:#fff;border-color:var(--ink)}
.stat.avg .label{color:#c9d3d1}
.stat.pos{border-left:.35rem solid var(--good)}
.stat.neu{border-left:.35rem solid var(--mid)}
.stat.neg{border-left:.35rem solid var(--bad)}
.split{display:flex;height:.7rem;border-radius:.35rem;overflow:hidden;background:var(--line);margin-bottom:2.5rem}
.split span{display:block;height:100%}
.split .p{background:var(--good)}.split .n{background:var(--mid)}.split .g{background:var(--bad)}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(18rem,1fr));gap:2rem;margin-top:2rem}
.col>p.hint{color:var(--muted);margin:0 0 1rem}
.category{background:var(--card);border:1px solid var(--line);border-radius:.5rem;padding:1rem 1.1rem;margin-bottom:.9rem}
.category h3{display:flex;justify-content:space-between;align-items:baseline;gap:1rem;margin:0 0 .4rem;font-size:1.05rem}
.category h3 .count{font-weight:600;border-radius:1rem;padding:.05rem .65rem;font-size:.9rem}
.praise-col .category{border-top:.25rem solid var(--good)}
.praise-col .count{background:var(--good-bg);color:var(--good)}
.complaint-col .category{border-top:.25rem solid var(--bad)}
.complaint-col .count{background:var(--bad-bg);color:var(--bad)}
blockquote{margin:.5rem 0 0;padding:.1rem 0 .1rem .85rem;border-left:2px solid var(--line);color:#34444a;font-style:italic}
.bar{height:.4rem;border-radius:.2rem;background:var(--line);margin:.2rem 0 .5rem;overflow:hidden}
.bar i{display:block;height:100%}
.praise-col .bar i{background:var(--good)}.complaint-col .bar i{background:var(--bad)}
.none{color:var(--muted)}
#empty-message{background:var(--card);border:1px dashed var(--mid);border-radius:.5rem;padding:1.5rem;text-align:center;color:var(--muted)}
footer{margin-top:3rem;color:var(--muted);font-size:.85rem}
@media (max-width:30rem){h1{font-size:1.9rem}}
@media print{body{background:#fff}.category,.stat{break-inside:avoid}}
"""


def _e(value) -> str:
    return escape(str(value), quote=True)


def _pct(part: int, whole: int) -> str:
    return f"{part * 100 / whole:.2f}" if whole else "0"


def _category(kind: str, stat: CategoryStat, top: int) -> str:
    noun = "review" if stat.count == 1 else "reviews"
    quotes = "".join(f"<blockquote>{_e(q)}</blockquote>" for q in stat.quotes)
    width = f"{stat.count * 100 / top:.2f}" if top else "0"
    return (
        f'<div class="category" data-kind="{kind}" data-category="{_e(stat.category)}" '
        f'data-count="{stat.count}">'
        f'<h3><span>{_e(stat.category)}</span><span class="count">{stat.count} {noun}</span></h3>'
        f'<div class="bar"><i style="width:{width}%"></i></div>'
        f"{quotes}</div>"
    )


def _column(kind: str, title: str, hint: str, none_text: str, stats) -> str:
    top = max((s.count for s in stats), default=0)
    body = "".join(_category(kind, s, top) for s in stats) or f'<p class="none">{_e(none_text)}</p>'
    return (
        f'<section class="col {kind}-col"><h2>{_e(title)}</h2>'
        f'<p class="hint">{_e(hint)}</p>{body}</section>'
    )


def render_html(report: Report) -> str:
    r = report
    avg = "N/A" if r.average_rating is None else f"{r.average_rating:.2f}"
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Review insights: {_e(r.restaurant_name)}</title>",
        f"<style>{_CSS}</style></head><body><main>",
        f'<header><h1 id="restaurant-name">{_e(r.restaurant_name)}</h1>',
        f'<p class="period">Reviews from <span id="period">{r.period_start.isoformat()} to '
        f"{r.period_end.isoformat()}</span></p></header>",
        '<section class="summary" aria-label="Summary">',
        f'<div class="stat"><span class="num" id="count-total">{r.total}</span>'
        '<span class="label">reviews in this period</span></div>',
        f'<div class="stat pos"><span class="num" id="count-positive">{r.positive}</span>'
        '<span class="label">positive (4-5 stars)</span></div>',
        f'<div class="stat neu"><span class="num" id="count-neutral">{r.neutral}</span>'
        '<span class="label">neutral (3 stars)</span></div>',
        f'<div class="stat neg"><span class="num" id="count-negative">{r.negative}</span>'
        '<span class="label">negative (1-2 stars)</span></div>',
        f'<div class="stat avg"><span class="num" id="avg-rating">{avg}</span>'
        '<span class="label">average rating out of 5</span></div>',
        "</section>",
    ]
    if r.total == 0:
        parts.append(
            '<p id="empty-message">No reviews in this period. '
            "Try a longer period or a later end date.</p>"
        )
    else:
        parts.append(
            '<div class="split" role="img" aria-label="Share of positive, neutral and negative reviews">'
            f'<span class="p" style="width:{_pct(r.positive, r.total)}%"></span>'
            f'<span class="n" style="width:{_pct(r.neutral, r.total)}%"></span>'
            f'<span class="g" style="width:{_pct(r.negative, r.total)}%"></span></div>'
        )
    parts.append('<div class="cols">')
    parts.append(
        _column("praise", "What customers praise", "Keep doing these.",
                "No praise found in this period.", r.praise)
    )
    parts.append(
        _column("complaint", "What customers complain about", "Fix these first.",
                "No complaints found in this period.", r.complaints)
    )
    parts.append("</div>")
    parts.append(
        "<footer>Counts are the number of reviews that mention a topic. "
        "Topics and quotes were picked out by an AI model, so skim the original reviews "
        "before acting on a single quote.</footer>"
    )
    parts.append("</main></body></html>")
    return "\n".join(parts) + "\n"
