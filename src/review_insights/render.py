"""Rendering a Report as one self-contained HTML document."""
from __future__ import annotations

import base64
import datetime
import re
from functools import lru_cache
from html import escape
from importlib import resources

from .models import ActionPlan, CategoryStat, Issue, Report, Strength

# Fonts (SIL Open Font License, texts in fonts/): file slug, family, weight range.
_FONTS = (
    ("bricolage-grotesque", "Bricolage Grotesque", "200 800"),
    ("literata", "Literata", "200 900"),
)

# Character ranges of each font subset, as in the fonts' own stylesheets.
_SUBSETS = (
    ("latin",
     "U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,"
     "U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD"),
    ("latin-ext",
     "U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,"
     "U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C4,U+2113,"
     "U+2C60-2C7F,U+A720-A7FF"),
    ("vietnamese",
     "U+0102-0103,U+0110-0111,U+0128-0129,U+0168-0169,U+01A0-01A1,U+01AF-01B0,U+0300-0301,"
     "U+0303-0304,U+0308-0309,U+0323,U+0329,U+1EA0-1EF9,U+20AB"),
)

_CSS = """
:root{
--paper:oklch(97% .011 90);--ink:oklch(38% .165 265);--ink-2:oklch(45% .15 265);--deep:oklch(25% .12 265);--rule:oklch(82% .05 265);
--red:oklch(68% .215 25);--red-screen:oklch(90% .055 25);
--yellow:oklch(87% .17 92);--yellow-screen:oklch(94.5% .07 95);
--green:oklch(76% .15 158);--green-screen:oklch(93.5% .045 158);
--blue-screen:oklch(92.5% .03 265);--blue-half:oklch(74% .075 265);--red-hover:oklch(72% .19 25);--blue-hover:oklch(87% .05 265);--green-hover:oklch(87% .09 158);
--display:"Bricolage Grotesque","Avenir Next","Segoe UI",sans-serif;--body:"Literata",Georgia,serif;
--s1:4px;--s2:8px;--s3:12px;--s4:16px;--s5:20px;--s6:24px;--s8:32px;--s10:40px;--s12:48px;--s16:64px;--s20:80px;
--r:2px;--ease:cubic-bezier(.22,1,.36,1);
--grain:url("data:image/svg+xml,%3Csvg xmlns='http%3A//www.w3.org/2000/svg' width='200' height='200'%3E%3Cfilter id='g'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='2' stitchTiles='stitch'/%3E%3CfeColorMatrix values='0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 0 0 0 9 -5.6'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url%28%23g%29'/%3E%3C/svg%3E")}
*{box-sizing:border-box}html,body{overflow-x:clip}html{background:var(--paper)}
body{margin:0;background:var(--paper);color:var(--ink);font:400 17px/26px var(--body);overflow-wrap:anywhere;-webkit-text-size-adjust:100%}
main{max-width:1184px;margin:0 auto;padding:var(--s12) var(--s8) var(--s20)}
h1,h2,h3,h4,p,ul,blockquote{margin:0;padding:0}ul{list-style:none}
h1,h2,h3,.avg{font-family:var(--display);font-weight:800;letter-spacing:-.02em;min-width:0;text-wrap:balance}
h1{font-size:80px;line-height:76px;letter-spacing:-.03em}
h1.long{font-size:60px;line-height:60px}
h2{font-size:52px;line-height:52px;letter-spacing:-.03em}
h3{text-wrap:pretty;font-size:20px;line-height:26px;letter-spacing:-.01em}
.small{font:600 16px/24px var(--body);letter-spacing:0;margin-bottom:var(--s1)}
.mis{position:relative;display:inline-block;max-width:100%;isolation:isolate}
.mis::after{content:attr(data-text);content:attr(data-text)/"";position:absolute;inset:0;z-index:-1;color:var(--red);transform:translate(3px,4px);pointer-events:none}
.top{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:var(--s8) var(--s16);align-items:end}
.meta{margin-top:var(--s4);color:var(--ink-2)}
.rate{position:relative;isolation:isolate;padding:var(--s10) 0 var(--s6)}
.rate::before{content:"";position:absolute;z-index:-1;width:232px;height:232px;right:0;top:-12px;border-radius:50%;background:var(--grain),var(--yellow)}
.avg{display:block;font-size:136px;line-height:112px;letter-spacing:-.05em;font-variant-numeric:tabular-nums;mix-blend-mode:multiply}
.rate p{margin-top:var(--s3)}
.sum{margin:var(--s10) 0 var(--s20)}
.split{display:flex;height:40px}
.p{background:var(--green)}.n{background:var(--blue-half)}.g{background:var(--red)}
.key{display:flex;flex-wrap:wrap;gap:var(--s1) var(--s8);margin-top:var(--s3)}.key li{display:flex;gap:var(--s2);align-items:center}.key i{flex:none;width:14px;height:14px}.key b{font-weight:600}
#empty-message{font-weight:600;border:2px dashed var(--blue-half);padding:var(--s4)}
summary{list-style:none;cursor:pointer}summary::-webkit-details-marker{display:none}
summary:focus-visible{outline:3px solid var(--deep);outline-offset:-3px}
summary:active{transform:translate(1px,1px)}
.head{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:var(--s4) var(--s8);align-items:end;margin-bottom:var(--s6)}
.mark{width:18px;height:18px;background:linear-gradient(currentColor,currentColor) center/18px 3px no-repeat,linear-gradient(currentColor,currentColor) center/3px 18px no-repeat}
[open]>summary .mark{background:linear-gradient(currentColor,currentColor) center/18px 3px no-repeat}
.body{display:grid;gap:var(--s5) var(--s10)}
blockquote::before{content:"\\201c"}blockquote::after{content:"\\201d"}
.topics .head{margin-bottom:var(--s4)}
.topic{border-top:1.5px solid var(--rule)}.topic:last-child{border-bottom:1.5px solid var(--rule)}
.topic>summary,.axis{display:grid;grid-template-columns:128px calc(44px + var(--bad-x,0)*.75em) minmax(0,var(--bad-fr)) minmax(0,var(--good-fr)) calc(44px + var(--good-x,0)*.75em) 18px;align-items:center;min-height:52px}
.topic>summary>:first-child{grid-column:1}.topic .bad{grid-column:3}.topic .good{grid-column:4}.topic .mark{grid-column:6}
.topic>summary{transition:background-color 140ms var(--ease)}.topic>summary:hover{background:var(--blue-screen)}
.axis{min-height:36px;font-weight:600}.axis span:first-child{grid-column:1/4;text-align:right;padding-right:var(--s2)}.axis span{white-space:nowrap}.axis span:last-child{grid-column:4/7;padding-left:var(--s2)}
.half{display:flex;align-items:center;gap:var(--s2);min-width:0;height:24px;font-weight:600;font-variant-numeric:tabular-nums;white-space:nowrap}.half i{height:24px;min-width:2px;flex:0 0 calc(var(--v)*100%)}
.half.bad{flex-direction:row-reverse;border-right:2px solid var(--ink)}.half.bad i{background:var(--red)}.half.good i{background:var(--green)}.zero{padding-inline:var(--s2)}
.topic .body{padding:var(--s1) 0 var(--s6) 128px;grid-template-columns:repeat(2,minmax(0,1fr))}
.muted{color:var(--ink-2)}footer{margin-top:var(--s10);max-width:72ch;font-size:15px;line-height:22px}
@media(max-width:860px){body{font-size:16px;line-height:25px}main{padding:var(--s6) var(--s4) var(--s12)}
h1{font-size:48px;line-height:46px}h1.long{font-size:36px;line-height:38px}h2{font-size:38px;line-height:38px}
.top,.head{grid-template-columns:minmax(0,1fr)}.top{gap:var(--s4)}.head{gap:var(--s2)}
.rate{padding:var(--s6) 0 0}.rate::before{width:160px;height:160px;left:96px;right:auto;top:0}.avg{font-size:104px;line-height:88px}
.sum{margin:var(--s6) 0 var(--s12)}
.topic>summary,.axis{grid-template-columns:96px calc(26px + var(--bad-x,0)*.75em) minmax(0,var(--bad-fr)) minmax(0,var(--good-fr)) calc(34px + var(--good-x,0)*.75em) 18px}.topic .body{padding:var(--s1) 0 var(--s4);grid-template-columns:minmax(0,1fr)}.topic>summary>:first-child{font-size:15px}}
@media(prefers-reduced-motion:reduce){summary{transition:none!important}}
@media print{@page{margin:.5in}*{-webkit-print-color-adjust:exact;print-color-adjust:exact}
html,body{background:none}body{font-size:9pt;line-height:1.35}main{padding:0;max-width:none}h1{font-size:30pt;line-height:1}h1.long{font-size:24pt;line-height:1.05}h2{font-size:20pt;line-height:1}h3{font-size:11pt;line-height:1.2}.small{font-size:9pt;line-height:1.3;margin:0}
.top{grid-template-columns:minmax(0,1fr) 150pt;gap:0 20pt}.rate{padding:14pt 0 0}.rate::before{width:86pt;height:86pt;right:0;top:0;left:auto;background:var(--yellow)}.avg{font-size:54pt;line-height:.85}.rate p{margin-top:4pt}.meta{margin-top:5pt}
.sum{margin:10pt 0 16pt}.split{height:14pt}.key{margin-top:4pt}.key i{width:8pt;height:8pt}
.head{grid-template-columns:5fr 7fr;margin-bottom:6pt;break-after:avoid}.topics .head{margin:0}.topics .head p{display:none}.mis::after{transform:translate(1.2pt,1.6pt)}.mark{display:none}
.topic{break-inside:avoid}.topic::details-content{content-visibility:visible;display:block;height:auto}.topic .body{padding:2pt 0 6pt 80pt;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 16pt}
.topic>summary>:first-child{font-size:inherit}.topic>summary,.axis{min-height:0;padding:2.5pt 0;grid-template-columns:80pt calc(26pt + var(--bad-x,0)*.75em) minmax(0,var(--bad-fr)) minmax(0,var(--good-fr)) calc(26pt + var(--good-x,0)*.75em)}.axis span:last-child{grid-column:4/6}.half,.half i{height:9pt}.half{line-height:9pt}footer{margin-top:8pt;font-size:8pt;line-height:1.3}}
"""


_PLAN_CSS = """
h4{font:600 16px/24px var(--body);margin-bottom:var(--s1)}
.count b,.tag,.best{font-family:var(--display);font-weight:800;letter-spacing:-.02em;min-width:0;text-wrap:balance}
.lead{font-size:22px;line-height:34px;max-width:62ch;text-wrap:pretty}
.sum{display:grid;grid-template-columns:minmax(0,7fr) minmax(0,5fr);gap:var(--s8) var(--s16);align-items:end}
.key{display:grid}
.issue,.strength{background:var(--screen);border-top:1.5px solid var(--edge)}
.issue>summary,.strength>summary{display:grid;gap:0 var(--s4);align-items:center;min-height:68px;padding:var(--s2) var(--s6);transition:background-color 140ms var(--ease)}
.issue>summary:hover,.strength>summary:hover{background:var(--hover)}
.count{font-size:14px;line-height:18px}.count b{display:block;font-size:32px;line-height:30px;font-variant-numeric:tabular-nums;white-space:nowrap}
.tag{font-size:15px;line-height:20px;letter-spacing:0;padding:var(--s1) var(--s2);border-radius:var(--r);background:var(--yellow);color:var(--deep);white-space:nowrap}
.issue .body,.strength .body{padding:var(--s2) var(--s6) var(--s8) 112px}
.steps li{position:relative;padding:var(--s1) 0 var(--s1) var(--s8)}
.steps li::before{content:"";position:absolute;left:0;top:8px;width:18px;height:18px;border:2px solid currentColor;border-radius:var(--r);background:var(--paper)}
.said blockquote{padding:var(--s1) 0}
.fix{margin-bottom:var(--s20)}.fix .issue>summary{grid-template-columns:minmax(96px,max-content) minmax(0,1fr) auto 18px}.fix .issue .body{grid-template-columns:minmax(0,3fr) minmax(0,2fr);padding-left:136px}
.fix .issue[data-severity="critical"]{--screen:var(--red);--edge:var(--paper);--hover:var(--red-hover);color:var(--deep);border-top-width:4px}
.fix .issue[data-severity="critical"]>summary{min-height:112px;padding-block:var(--s4)}
.fix .issue[data-severity="critical"] h3{font-size:34px;line-height:38px}.fix .issue[data-severity="critical"] .count b{font-size:72px;line-height:60px}
.fix .issue[data-severity="critical"] .tag{background:var(--deep);color:var(--paper)}.fix .issue[data-severity="critical"] .body{background:var(--red-screen);padding-top:var(--s5)}
.fix .issue[data-severity="major"]{--screen:var(--yellow-screen);--edge:var(--yellow);--hover:var(--yellow)}
.fix .issue[data-severity="major"] .tag{outline:1.5px solid var(--yellow)}
.fix .issue[data-severity="minor"]{--screen:var(--blue-screen);--edge:var(--blue-half);--hover:var(--blue-hover)}
.fix .issue[data-severity="minor"] .tag{background:var(--paper);outline:1.5px solid var(--blue-half)}
.duo{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);margin-bottom:var(--s20)}
.plate{padding:var(--s8);position:relative;isolation:isolate}.plate p{margin-top:var(--s3)}
.watch .plate{background:var(--ink);color:var(--paper)}.watch{--screen:var(--blue-screen);--edge:var(--blue-half);--hover:var(--blue-hover)}
.love{--screen:var(--green-screen);--edge:var(--green);--hover:var(--green-hover);grid-template-columns:minmax(0,7fr) minmax(0,5fr)}
.love .plate{background:var(--green);color:var(--deep);order:2;display:flex;flex-direction:column;justify-content:space-between;gap:var(--s10)}
.best{font-size:40px;line-height:44px;hanging-punctuation:first}
.duo .issue:first-child,.duo .strength:first-child{border-top:0}.duo .issue>summary,.duo .strength>summary{grid-template-columns:minmax(64px,max-content) minmax(0,1fr) 18px}.duo .issue .body,.duo .strength .body{padding-left:104px}
.note{padding:var(--s4) var(--s6);background:var(--screen,var(--green-screen));font-weight:600}
@media(max-width:860px){
.lead{font-size:19px;line-height:29px}.sum{grid-template-columns:minmax(0,1fr);gap:var(--s6)}
.duo,.love,.fix .issue .body{grid-template-columns:minmax(0,1fr)}.fix,.duo{margin-bottom:var(--s12)}
.fix .issue>summary,.fix .issue[data-severity="critical"]>summary,.duo .issue>summary,.duo .strength>summary{grid-template-columns:minmax(56px,max-content) minmax(0,1fr) 18px;gap:0 var(--s3);padding:var(--s3) var(--s4);min-height:64px}
.fix .tag{grid-column:2;grid-row:2;justify-self:start;margin-top:var(--s2)}.fix .mark{grid-column:3;grid-row:1}.fix .count{grid-row:1/3;align-self:start}
.fix .issue[data-severity="critical"] h3{font-size:26px;line-height:29px}.fix .issue[data-severity="critical"] .count b{font-size:48px;line-height:42px}
.issue .body,.strength .body,.duo .issue .body,.duo .strength .body,.fix .issue .body,.fix .issue[data-severity="critical"] .body{padding:var(--s3) var(--s4) var(--s6)}
.plate{padding:var(--s5) var(--s4)}.love .plate{order:0;gap:var(--s5)}.best{font-size:30px;line-height:33px}}
@media print{
h4{font-size:9pt;line-height:1.3;margin:0}.sum{grid-template-columns:7fr 5fr;gap:20pt}.lead{font-size:10.5pt;line-height:1.45}.key{gap:0}
.fix,.duo{margin-bottom:12pt}.topic .body{display:none}.topic::details-content{content-visibility:hidden}
.fix details::details-content{content-visibility:visible;display:block;height:auto}
.fix .issue>summary,.fix .issue[data-severity="critical"]>summary{grid-template-columns:44pt minmax(0,1fr) auto;gap:0 8pt;min-height:0;padding:6pt 12pt 3pt}.fix .issue h3{font-size:11pt;line-height:1.2}.fix .issue[data-severity="critical"] h3{font-size:14pt;line-height:1.15}.count{font-size:7.5pt;line-height:1.1}.count b{font-size:16pt;line-height:1}.fix .issue[data-severity="critical"] .count b{font-size:24pt;line-height:.95}
.fix .count{grid-row:auto;align-self:center}.fix .tag{grid-column:3;grid-row:1;justify-self:end;margin:0;font-size:8.5pt;line-height:1.2}.fix .issue .body,.fix .issue[data-severity="critical"] .body{grid-template-columns:3fr 2fr;padding:4pt 12pt 7pt 64pt;gap:0 16pt}
.steps li{padding:1pt 0 1pt 14pt}.steps li::before{top:2.5pt;width:8pt;height:8pt;border-width:1pt}.said blockquote{padding:1pt 0}
.issue,.strength,.duo,.topics{break-inside:avoid}.duo{grid-template-columns:5fr 7fr}.love{grid-template-columns:7fr 5fr}.love .plate{order:2}.plate{padding:10pt 12pt}.plate p{margin-top:3pt}.best{font-size:15pt;line-height:1.1}
.duo .issue>summary,.duo .strength>summary{grid-template-columns:40pt minmax(0,1fr);min-height:0;padding:4pt 12pt;gap:0 8pt}.duo .body{display:none}.duo .count b{font-size:14pt}.note{padding:4pt 12pt}}
"""


_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")

_SEVERITY_WORDS = {"critical": "Urgent", "major": "Important", "minor": "Minor"}

# End punctuation, any closing quotes or brackets, then the space to split on.
_SENTENCE_END = re.compile(r"""[.!?]["'\u2019\u201d\u00bb)\]}]*(\s+)""")
_OPENERS = "\"'\u2018\u201c\u00ab([{"
_INNER_DOTS = re.compile(r"(?<![^\W\d_])(?:[^\W\d_]\.){2,}$")
_TITLES = {"Mr.", "Mrs.", "Ms.", "Dr.", "St."}


def _e(value) -> str:
    return escape(str(value), quote=True)


def _reviews(count: int) -> str:
    return "review" if count == 1 else "reviews"


def _sentences(text: str) -> list[str]:
    pieces, start = [], 0
    for match in _SENTENCE_END.finditer(text):
        following = text[match.end():].lstrip(_OPENERS)
        if not following[:1].isupper():
            continue
        if text[match.start()] == ".":
            word = text[:match.start() + 1].split()[-1].lstrip(_OPENERS)
            if word in _TITLES or _INNER_DOTS.search(word):
                continue
        pieces.append(text[start:match.start(1)])
        start = match.end()
    pieces.append(text[start:])
    return [p.strip() for p in pieces if p.strip()]


def _steps(css_class: str, text: str) -> str:
    items = " ".join(f"<li>{_e(s)}</li>" for s in _sentences(text))
    return f'<ul class="{css_class} steps">{items}</ul>'


def _quotes(quotes) -> str:
    return "".join(f"<blockquote>{_e(q)}</blockquote>" for q in quotes)


def _summary_row(count: int, css_class: str, title: str, tag: str = "") -> str:
    return (
        f'<summary><span class="count"><b>{count}</b> {_reviews(count)}</span> '
        f'<h3 class="{css_class}">{_e(title)}</h3> {tag}'
        '<span class="mark" aria-hidden="true"></span></summary>'
    )


def _details_body(label: str, steps: str, quotes) -> str:
    return (
        f'<div class="body"><div><h4>{label}</h4>{steps}</div>'
        f'<div class="said"><h4>What customers said</h4>{_quotes(quotes)}</div></div>'
    )


def _issue(i: Issue, *, urgent_list: bool, is_open: bool) -> str:
    tag = ""
    if urgent_list:
        word = _SEVERITY_WORDS.get(i.severity, i.severity.capitalize())
        tag = f'<span class="tag">{_e(word)}</span> '
    return (
        f'<details class="issue" data-tier="{_e(i.tier)}" data-severity="{_e(i.severity)}" '
        f'data-category="{_e(i.category)}" data-count="{i.review_count}"{" open" if is_open else ""}>'
        + _summary_row(i.review_count, "issue-title", i.title, tag)
        + _details_body("What to do", _steps("issue-action", i.action), i.quotes)
        + "</details>\n"
    )


def _strength(s: Strength) -> str:
    return (
        f'<details class="strength" data-category="{_e(s.category)}" data-count="{s.review_count}">'
        + _summary_row(s.review_count, "strength-title", s.title)
        + _details_body("How to use it", _steps("strength-promote", s.promote), s.quotes)
        + "</details>\n"
    )


def _featured(plan: ActionPlan) -> str:
    quotes = plan.strengths[0].quotes if plan.strengths else ()
    short = [q for q in quotes if len(q) <= 80]
    if not short:
        return ""
    return f'<blockquote id="featured-quote" class="best">{_e(max(short, key=len))}</blockquote>'


def _plan_sections(plan: ActionPlan) -> str:
    if plan.priority:
        intro = ("<p>Most serious at the top. Urgent means food safety, or a problem with what "
                 "you\u2019re known for, even if few people mention it.</p>")
        none_msg = ""
    else:
        intro = ""
        none_msg = ('<p id="no-priority-message" class="note">Nothing urgent to fix in this '
                    "period.</p>")
    fix = "".join(_issue(i, urgent_list=True, is_open=n == 0) for n, i in enumerate(plan.priority))
    watch = "".join(_issue(i, urgent_list=False, is_open=False) for i in plan.watch) or (
        '<p class="note">Nothing on the watch list.</p>')
    strengths = "".join(_strength(s) for s in plan.strengths) or (
        '<p class="note">No clear strengths found in this period.</p>')
    return (
        f'<section class="fix"><header class="head"><h2>Fix first</h2>{intro}</header>{none_msg}'
        f'<div id="priority-issues">{fix}</div></section>\n'
        '<section class="duo watch"><header class="plate"><h2>Keep an eye on</h2>'
        "<p>Smaller things, no rush</p></header>"
        f'<div id="watch-list">{watch}</div></section>\n'
        '<section class="duo love"><header class="plate"><div><h2>What customers love</h2>'
        f"<p>Protect these, and tell more people</p></div>{_featured(plan)}</header>"
        f'<div id="strengths">{strengths}</div></section>\n'
    )


def _category(kind: str, stat: CategoryStat) -> str:
    return (
        f'<div class="category" data-kind="{kind}" data-category="{_e(stat.category)}" '
        f'data-count="{stat.count}">{_quotes(stat.quotes)}</div>'
    )


def _length(value: float) -> str:
    """Three decimals, or more where rounding would distort a short bar by over 0.5%."""
    places = 3
    while abs(round(value, places) - value) > value * 0.005:
        places += 1
    return f"{value:.{places}f}"


def _half(css_class: str, count: int, scale: float) -> str:
    if not count:
        return f'<span class="half {css_class}"><span class="zero">0</span></span>'
    return (
        f'<span class="half {css_class}"><i style="--v:{_length(count / scale)}"></i>'
        f"<span>{count}</span></span>"
    )


def _topics(report: Report) -> str:
    topics: dict[str, dict[str, list[CategoryStat]]] = {}
    for kind, stats in (("praise", report.praise), ("complaint", report.complaints)):
        for stat in stats:
            sides = topics.setdefault(stat.category, {"complaint": [], "praise": []})
            sides[kind].append(stat)
    if not topics:
        return ""
    counts = {
        name: {kind: sum(s.count for s in stats) for kind, stats in sides.items()}
        for name, sides in topics.items()
    }
    order = sorted(
        topics,
        key=lambda c: (c == "Other", -(counts[c]["complaint"] + counts[c]["praise"])),
    )
    # Each side's column is as wide as its largest count, so all bars share one scale.
    # The floor leaves room for the labels when one side has few or no counts.
    largest = {k: max(c[k] for c in counts.values()) for k in ("complaint", "praise")}
    floor = max(*largest.values(), 1) * 0.15
    bad, good = (max(largest[k], floor) for k in ("complaint", "praise"))

    # Digits past two, per side, so the count columns can make room for them.
    extra = "".join(
        f";--{side}-x:{len(str(largest[k])) - 2}"
        for side, k in (("bad", "complaint"), ("good", "praise"))
        if largest[k] >= 100
    )
    opened = " open" if report.plan is None else ""
    rows = []
    for name in order:
        sides, n = topics[name], counts[name]
        columns = []
        for kind, heading in (("complaint", "Complaints"), ("praise", "Praise")):
            body = "".join(_category(kind, s) for s in sides[kind]) or (
                '<p class="muted">None in these reviews</p>')
            columns.append(f'<div><h3 class="small">{heading}</h3>{body}</div>')
        label = f"{name}: {n['complaint']} complaints, {n['praise']} praise"
        rows.append(
            f'<details class="topic" data-category="{_e(name)}"{opened}>'
            f'<summary aria-label="{_e(label)}"><span>{_e(name)}</span> '
            f'{_half("bad", n["complaint"], bad)} {_half("good", n["praise"], good)}'
            '<span class="mark" aria-hidden="true"></span></summary>'
            f'<div class="body">{"".join(columns)}</div></details>\n'
        )
    return (
        f'<section id="topics" class="topics" style="--bad-fr:{bad:.2f}fr;--good-fr:{good:.2f}fr{extra}">'
        '<header class="head"><h2>Topic by topic</h2><p>How many reviews complain about or praise '
        "each topic. Open one to read what people said.</p></header>"
        '<div class="axis" aria-hidden="true"><span>Complaints</span><span>Praise</span></div>\n'
        + "".join(rows)
        + "</section>\n"
    )


def _date(day: datetime.date) -> str:
    return (f'<time datetime="{day.isoformat()}">'
            f"{_MONTHS[day.month - 1]} {day.day}, {day.year}</time>")


def _heading(name: str) -> str:
    size = ' class="long"' if len(name) > 40 else ""
    first = re.match(r"(\s*)(\S+)(.*)", name, re.DOTALL)
    if first and len(first[2]) <= 14:
        lead_space, word, rest = first.groups()
        inner = (f'{_e(lead_space)}<span class="mis" data-text="{_e(word)}">{_e(word)}</span>'
                 f"{_e(rest)}")
    else:
        inner = _e(name)
    return f'<h1 id="restaurant-name"{size}>{inner}</h1>'


def _body(r: Report) -> str:
    avg = "N/A" if r.average_rating is None else f"{r.average_rating:.2f}"
    parts = [
        f'<header class="top"><div>{_heading(r.restaurant_name)}'
        f'<p class="meta">Reviews from <span id="period">{_date(r.period_start)} to '
        f"{_date(r.period_end)}</span></p></div>"
        f'<div class="rate"><span class="avg" id="avg-rating">{avg}</span>'
        f'<p>average stars from <span id="count-total">{r.total}</span> {_reviews(r.total)}</p>'
        "</div></header>\n",
        '<section class="sum" aria-label="Summary">',
    ]
    if r.plan is not None:
        parts.append(f'<p class="lead" id="summary-text">{_e(r.plan.summary)}</p>')
    if r.total == 0:
        bar = ('<p id="empty-message">No reviews in this period. '
               "Try a longer period or a later end date.</p>")
    else:
        bar = (
            '<div class="split" aria-hidden="true">'
            f'<span class="p" style="flex:{r.positive}"></span>'
            f'<span class="n" style="flex:{r.neutral}"></span>'
            f'<span class="g" style="flex:{r.negative}"></span></div>'
        )
    keys = "".join(
        f'<li><i class="{css}"></i><span><b id="count-{key}">{count}</b> {key} ({stars})</span></li>'
        for css, key, count, stars in (
            ("p", "positive", r.positive, "4 or 5 stars"),
            ("n", "neutral", r.neutral, "3 stars"),
            ("g", "negative", r.negative, "1 or 2 stars"),
        )
    )
    parts.append(f'<div>{bar}<ul class="key">{keys}</ul></div></section>\n')
    if r.plan is not None:
        parts.append(_plan_sections(r.plan))
    parts.append(_topics(r))
    note = ("An AI picked the topics and quotes, so read the original reviews before acting "
            "on a single comment.")
    if r.plan is not None:
        source = ("you told us" if r.plan.type_source == "given"
                  else "worked out from your reviews")
        note = (
            f'Restaurant type: <span id="restaurant-type" data-source="{_e(r.plan.type_source)}">'
            f"{_e(r.plan.restaurant_type)}</span>, {source}. {note}"
        )
    parts.append(f'<footer class="muted">{note}</footer>')
    return "".join(parts)


@lru_cache(maxsize=None)
def _font_data(filename: str) -> str:
    data = (resources.files(__package__) / "fonts" / filename).read_bytes()
    return base64.b64encode(data).decode("ascii")


@lru_cache(maxsize=None)
def _range_pattern(ranges: str) -> re.Pattern:
    spans = []
    for item in ranges.split(","):
        low, _, high = item[2:].partition("-")
        spans.append(f"\\U{int(low, 16):08x}-\\U{int(high or low, 16):08x}")
    return re.compile(f"[{''.join(spans)}]")


def _font_css(text: str) -> str:
    """@font-face rules: Latin always, other subsets only when the text needs them."""
    latin = _range_pattern(_SUBSETS[0][1])
    others = latin.sub("", text)
    rules = []
    for subset, ranges in _SUBSETS:
        if subset != "latin" and not _range_pattern(ranges).search(others):
            continue
        for slug, family, weight in _FONTS:
            try:
                data = _font_data(f"{slug}-{subset}-wght-normal.woff2")
            except OSError:
                continue  # the page falls back to system fonts
            rules.append(
                f'@font-face{{font-family:"{family}";src:url(data:font/woff2;base64,{data}) '
                f'format("woff2");font-weight:{weight};unicode-range:{ranges}}}\n'
            )
    return "".join(rules)


def render_html(report: Report) -> str:
    body = _body(report)
    plan_css = _PLAN_CSS if report.plan is not None else ""
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Review insights: {_e(report.restaurant_name)}</title>",
        f"<style>{_font_css(body)}{_CSS}{plan_css}</style></head><body><main>",
        body,
        "</main></body></html>",
    ]
    return "\n".join(parts) + "\n"
