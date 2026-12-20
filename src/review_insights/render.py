"""Rendering a Report as one self-contained HTML document."""
from __future__ import annotations

from html import escape

from .models import ActionPlan, CategoryStat, Issue, Report, Strength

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


_PLAN_CSS = """
.plan{margin:0 0 2.5rem}
.plan h2{font-size:1.7rem}
.plan .lead{background:var(--card);border:1px solid var(--line);border-left:.35rem solid var(--ink);
border-radius:.5rem;padding:1rem 1.2rem;margin:0 0 .4rem;font-size:1.1rem;line-height:1.6}
.plan .lead p{margin:0}
.plan .typeline{color:var(--muted);font-size:.9rem;margin:0 0 1.8rem}
.plan .typeline #restaurant-type{color:var(--ink);font-weight:600}
.plan section{margin-bottom:2.2rem}
.plan .sub{color:var(--muted);margin:0 0 1rem}
.plan .issue{background:var(--card);border:1px solid var(--line);border-left:.5rem solid var(--mid);
border-radius:.5rem;padding:1.1rem 1.25rem;margin-bottom:1rem}
.plan .issue[data-severity="critical"]{border-left-color:#b3261e;background:#fffaf9;border-color:#e8bcb6}
.plan .issue[data-severity="major"]{border-left-color:#c77700}
.plan .issue[data-severity="minor"]{border-left-color:var(--mid)}
.plan .issue-head{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem .8rem;margin-bottom:.4rem}
.plan .badge{display:inline-block;font-weight:700;font-size:.85rem;padding:.12rem .7rem;border-radius:1rem;color:#fff;background:var(--mid)}
.plan .issue[data-severity="critical"] .badge{background:#b3261e}
.plan .issue[data-severity="major"] .badge{background:#b86a00}
.plan .issue[data-severity="minor"] .badge{background:#6c7376}
.plan .issue-count{margin-left:auto;color:var(--muted);font-size:.95rem;white-space:nowrap}
.plan .issue-count b{font-family:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;font-size:1.9rem;line-height:1;color:var(--ink);margin-right:.2rem}
.plan .issue-title{font-size:1.25rem;line-height:1.3;margin:.1rem 0 .7rem;font-family:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif}
.plan .do{background:#fdf3d8;border:1px solid #ecd48a;border-radius:.4rem;padding:.7rem .9rem;margin:0 0 .5rem}
.plan .issue[data-severity="critical"] .do{background:#fbe4e1;border-color:#e3a8a1}
.plan .do .label{display:block;font-weight:700;font-size:.9rem;margin:0 0 .15rem}
.plan .issue-action{margin:0;font-weight:600;font-size:1.05rem}
.plan .none-msg{background:var(--good-bg);color:var(--good);border-radius:.5rem;padding:1rem 1.2rem;margin:0 0 1rem;font-weight:600}
.plan #watch-list .issue{background:transparent;border-width:1px;border-left-width:.25rem;padding:.7rem 1rem;margin-bottom:.6rem}
.plan #watch-list .issue-title{font-size:1.02rem;margin:0 0 .35rem}
.plan #watch-list .issue-count b{font-size:1.15rem}
.plan #watch-list .badge{font-size:.78rem}
.plan #watch-list .do{background:transparent;border-style:dashed;padding:.45rem .7rem}
.plan #watch-list .issue-action{font-weight:400;font-size:.95rem}
.plan .strength{background:var(--good-bg);border:1px solid #b9dccb;border-left:.5rem solid var(--good);
border-radius:.5rem;padding:1rem 1.25rem;margin-bottom:.9rem}
.plan .strength-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:.4rem .8rem}
.plan .strength-title{font-size:1.15rem;margin:0;font-family:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;color:var(--good)}
.plan .strength-promote{margin:.4rem 0 .3rem}
.plan .strength .issue-count{color:var(--good)}
.plan .strength blockquote{border-left-color:#9fcdb7}
.plan .empty-note{color:var(--muted)}
@media (max-width:30rem){.plan .issue-count{margin-left:0;width:100%}.plan .issue{padding:.9rem 1rem}}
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


def _count_label(count: int) -> str:
    noun = "review" if count == 1 else "reviews"
    return f'<span class="issue-count"><b>{count}</b>{noun}</span>'


def _quotes(quotes) -> str:
    return "".join(f"<blockquote>{_e(q)}</blockquote>" for q in quotes)


def _issue(i: Issue) -> str:
    return (
        f'<article class="issue" data-tier="{_e(i.tier)}" data-severity="{_e(i.severity)}" '
        f'data-category="{_e(i.category)}" data-count="{i.review_count}">'
        f'<div class="issue-head"><span class="badge">{_e(i.severity.capitalize())}</span>'
        f'<span class="cat">{_e(i.category)}</span>{_count_label(i.review_count)}</div>'
        f'<h3 class="issue-title">{_e(i.title)}</h3>'
        f'<div class="do"><span class="label">What to do</span>'
        f'<p class="issue-action">{_e(i.action)}</p></div>'
        f"{_quotes(i.quotes)}</article>"
    )


def _strength(s: Strength) -> str:
    return (
        f'<article class="strength" data-category="{_e(s.category)}" data-count="{s.review_count}">'
        f'<div class="strength-head"><h3 class="strength-title">{_e(s.title)}</h3>'
        f'<span class="cat">{_e(s.category)}</span>{_count_label(s.review_count)}</div>'
        f'<p class="strength-promote">{_e(s.promote)}</p>'
        f"{_quotes(s.quotes)}</article>"
    )


def _plan(plan: ActionPlan) -> str:
    source = "you told us" if plan.type_source == "given" else "detected from the reviews"
    if plan.priority:
        fix = "".join(_issue(i) for i in plan.priority)
        fix_intro = ('<p class="sub">Most serious first. Critical means food safety or a failure '
                     "of what this kind of restaurant is known for.</p>")
        none_msg = ""
    else:
        fix, fix_intro = "", ""
        none_msg = ('<p id="no-priority-message" class="none-msg">Nothing urgent to fix in this '
                    "period. Keep an eye on the watch list below.</p>")
    watch = "".join(_issue(i) for i in plan.watch) or (
        '<p class="empty-note">Nothing on the watch list.</p>')
    strengths = "".join(_strength(s) for s in plan.strengths) or (
        '<p class="empty-note">No clear strengths found in this period.</p>')
    return (
        '<div class="plan">'
        '<h2>Action plan</h2>'
        f'<div class="lead"><p id="summary-text">{_e(plan.summary)}</p></div>'
        f'<p class="typeline">Treated as: <span id="restaurant-type" '
        f'data-source="{_e(plan.type_source)}">{_e(plan.restaurant_type)}</span> '
        f"({source})</p>"
        f'<section><h2>Fix first</h2>{fix_intro}{none_msg}'
        f'<div id="priority-issues">{fix}</div></section>'
        '<section><h2>Keep an eye on</h2>'
        '<p class="sub">Less urgent, or mentioned by only one reviewer. Not a priority yet.</p>'
        f'<div id="watch-list">{watch}</div></section>'
        '<section><h2>Promote these strengths</h2>'
        '<p class="sub">What customers love. Tell more people about it.</p>'
        f'<div id="strengths">{strengths}</div></section>'
        "</div>"
    )


def render_html(report: Report) -> str:
    r = report
    avg = "N/A" if r.average_rating is None else f"{r.average_rating:.2f}"
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Review insights: {_e(r.restaurant_name)}</title>",
        f"<style>{_CSS}{_PLAN_CSS if r.plan is not None else ''}</style></head><body><main>",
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
    if r.plan is not None:
        parts.append(_plan(r.plan))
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
