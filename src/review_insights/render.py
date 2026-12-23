"""Rendering a Report as one self-contained HTML document: the dining room."""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import re
from functools import lru_cache
from html import escape
from importlib import resources

from .errors import InputError
from .models import ActionPlan, Issue, Report, Strength

# Fonts (SIL Open Font License, texts in fonts/): file slug, family, weight range.
_FONTS = (
    ("fraunces-soft", "Fraunces Soft", None),
    ("hanken-grotesk", "Hanken Grotesk", "100 900"),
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

_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")

_SEVERITY_WORDS = {"critical": "Urgent", "major": "Important", "minor": "Minor"}
_SEVERITY_CLASSES = {"critical": "crit", "major": "maj"}

_KINDS = ("complaint", "praise")
_MOODS = {"complaint": ("u", "Unhappy", "unhappy"), "praise": ("h", "Happy", "happy")}

_TOPIC_NAMES = {"Price/Value": "Price", "Other": "Everything else"}
_TOPIC_COLORS = {
    "Food": "rose", "Service": "lilac", "Wait time": "sky", "Price/Value": "butter",
    "Atmosphere": "peach", "Cleanliness": "aqua", "Other": "sand",
}
_DISH_COLORS = ("butter", "aqua", "rose", "sky", "peach", "sand", "lilac")

_MAX_FACES = 60  # per table row, and in each issue's crowd
_MAX_CHAIRS = 20

# Guest drawings. The mouths are repeated in report.js.
_MOUTHS = {
    "u": "M8.6 20c1.5-2.5 5.3-2.5 6.8 0M6.8 10.6l3 1.3M17.2 10.6l-3 1.3",
    "h": "M8 17.6c1.6 3 6.4 3 8 0",
}
_HAIR = (
    "",
    "M2 15.5C1 7 6 3 12 3s11 4 10 12.5c-2.5-1-5-3.5-6-6-3.5 3.5-9 5.5-14 6z",
    "M9 3.2a3 3 0 1 0 6 0a3 3 0 1 0-6 0M2.6 12.5a9.5 9.5 0 0 1 18.8 0c-5-3.6-13.8-3.6-18.8 0z",
    "M6 7.5 6.5 2.5l3 2.5L12 .5l2.5 4.5 3-2.5.5 5a9.8 9.8 0 0 0-12 0z",
    "M2.6 10a9.5 9.5 0 0 1 18.8 0zM3 8.8h18a1.5 1.5 0 0 1 0 3H3a1.5 1.5 0 0 1 0-3z",
)

# Strength drawings, chosen by category (what sits under the lid).
_BOWL = (
    '<path class="bowl" d="M38 128h84c0 22-16 34-42 34s-42-12-42-34z"/>'
    '<ellipse class="soup" cx="80" cy="128" rx="42" ry="10"/>'
    '<path class="nood" d="M50 126c6-7 12 5 18-2s12 6 18-1 12 6 18 0 8 2 8 4'
    'M58 131c6-5 10 3 16-1s12 4 20-1"/><path class="stick" d="m92 126 34-34m-28 36 36-30"/>'
)
_DRAWINGS = {
    "Food": _BOWL,
    "Service": (  # a service bell
        '<path class="bowl" d="M44 152a36 34 0 0 1 72 0z"/>'
        '<rect class="soup" x="38" y="152" width="84" height="10" rx="5"/>'
        '<circle class="soup" cx="80" cy="114" r="5"/>'
        '<path class="nood" d="M56 146a25 23 0 0 1 14-18"/>'
    ),
    "Wait time": (  # a clock
        '<circle class="bowl" cx="80" cy="128" r="32"/><circle class="soup" cx="80" cy="128" r="24"/>'
        '<path class="nood" d="M80 112v16l12 8"/>'
    ),
    "Price/Value": (  # a price tag
        '<path class="bowl" d="M44 130l28-18h40a6 6 0 0 1 6 6v36a6 6 0 0 1-6 6H72l-28-18z"/>'
        '<circle class="soup" cx="62" cy="136" r="5"/><path class="nood" d="M82 128h24M82 142h16"/>'
    ),
    "Cleanliness": (  # sparkles
        '<path class="bowl" d="M72 98c4 22 10 28 32 32-22 4-28 10-32 32-4-22-10-28-32-32 '
        '22-4 28-10 32-32z"/><path class="soup" d="M112 100c2 9 5 12 14 14-9 2-12 5-14 14'
        '-2-9-5-12-14-14 9-2 12-5 14-14z"/>'
    ),
    "Atmosphere": (  # a candle
        '<rect class="bowl" x="66" y="124" width="28" height="38" rx="5"/>'
        '<path class="soup" d="M80 92c10 12 10 26 0 28-10-2-10-16 0-28z"/>'
        '<path class="nood" d="M66 134c6 4 8-4 14 0s8-4 14 0"/>'
    ),
    "Other": (  # a heart
        '<path class="bowl" d="M80 162c-52-30-40-68-16-64 8 1 13 6 16 12 3-6 8-11 16-12 '
        '24-4 36 34-16 64z"/><path class="nood" d="M58 116c-6 3-7 11-4 17"/>'
    ),
}
_DISH_SVG = (
    '<svg viewBox="0 0 160 184" aria-hidden="true">'
    '<ellipse class="plate" cx="80" cy="162" rx="72" ry="13"/><g class="food">{}</g>'
    '<g class="steam"><path d="M64 100c-7-9 7-15 0-25"/><path d="M80 94c-7-9 7-15 0-25"/>'
    '<path d="M96 100c-7-9 7-15 0-25"/></g><g class="lid">'
    '<path class="dome" d="M18 158a62 66 0 0 1 124 0z"/>'
    '<path class="shine" d="M34 142a47 50 0 0 1 26-36"/>'
    '<rect class="rim" x="12" y="154" width="136" height="9" rx="4.5"/>'
    '<circle class="knob" cx="80" cy="86" r="8"/></g></svg>'
)

# End punctuation, any closing quotes or brackets, then the space to split on.
_SENTENCE_END = re.compile(r"""[.!?]["'\u2019\u201d\u00bb)\]}]*(\s+)""")
_OPENERS = "\"'\u2018\u201c\u00ab([{"
_INNER_DOTS = re.compile(r"(?<![^\W\d_])(?:[^\W\d_]\.){2,}$")
_TITLES = {"Mr.", "Mrs.", "Ms.", "Dr.", "St."}
_SURROGATE = re.compile("[\ud800-\udfff]")
# The parts of report.css that only a report with a plan carries.
_PLAN_CSS = re.compile(r"/\*\[plan\*/(.*?)/\*plan\]\*/", re.DOTALL)


def _e(value) -> str:
    return escape(str(value), quote=True)


def _plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else many or one + 's'}"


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


def _quotes(quotes) -> str:
    return "".join(f'<blockquote dir="auto">{_e(q)}</blockquote>' for q in quotes)


def _date_words(day: datetime.date) -> str:
    return f"{_MONTHS[day.month - 1]} {day.day}, {day.year}"


def _date(day: datetime.date) -> str:
    return f'<time datetime="{day.isoformat()}">{_date_words(day)}</time>'


# ---------------------------------------------------------------- guests and tables

def _topic_order(report: Report) -> list[str]:
    counts: dict[str, int] = {}
    for stats in (report.praise, report.complaints):
        for stat in stats:
            counts[stat.category] = counts.get(stat.category, 0) + stat.count
    return sorted(counts, key=lambda c: (c == "Other", -counts[c]))


def _guests(report: Report, order: list[str]) -> list[dict]:
    """One guest per distinct (review, category, kind), in table order."""
    priority = report.plan.priority if report.plan else ()
    strengths = report.plan.strengths if report.plan else ()
    issue_ids = [set(i.evidence_ids) for i in priority]
    strength_ids = [set(s.evidence_ids) for s in strengths]

    found: dict[tuple[int, str, str], list[tuple[int, str]]] = {}
    evidence_id = 0
    for index, review in enumerate(report.reviews):
        for mention in review.mentions:
            evidence_id += 1
            key = (index, mention.category, mention.kind)
            found.setdefault(key, []).append((evidence_id, mention.quote))

    guests = []
    for (index, category, kind), mentions in found.items():
        ids = {i for i, _ in mentions}
        quote = next(
            (q for i, q in mentions if any(i in wanted for wanted in issue_ids)), mentions[0][1])
        guests.append({
            "review": index, "category": category, "kind": kind, "quote": quote,
            "issues": [n for n, wanted in enumerate(issue_ids) if ids & wanted],
            "strengths": [n for n, wanted in enumerate(strength_ids) if ids & wanted],
        })

    place = {c: n for n, c in enumerate(order)}
    guests.sort(key=lambda g: (
        place.get(g["category"], len(place)),
        _KINDS.index(g["kind"]) if g["kind"] in _KINDS else len(_KINDS),
        g["issues"][0] if g["issues"] else len(priority),
        g["review"],
    ))
    return guests


def _guest_svg(mouth: str, review: int) -> str:
    """The same review always gets the same hair, wherever it sits.

    Head and body are drawn by the style sheet, which keeps a full room small.
    """
    hair = _HAIR[(review * 3 + 1 + review // 5) % 5]
    hair = f'<path class="hair" d="{hair}"/>' if hair else ""
    return (
        f'<svg class="g t{(review * 7 + 3) % 5}" viewBox="0 0 24 32">{hair}'
        f'<path class="eye" d="M8.6 14.2h0M15.4 14.2h0"/><path class="mo" d="{_MOUTHS[mouth]}"/></svg>'
    )


def _topics(report: Report, order: list[str], guests: list[dict], per_face: int) -> str:
    rows: dict[tuple[str, str], list[int]] = {}
    for n, guest in enumerate(guests):
        rows.setdefault((guest["category"], guest["kind"]), []).append(n)

    tables = []
    for category in order:
        name = _TOPIC_NAMES.get(category, category)
        halves, counts, widest = {}, {}, 0
        for kind in _KINDS:
            mood, label, word = _MOODS[kind]
            row = rows.get((category, kind), [])
            counts[kind] = len(row)
            seats = []
            for at in range(0, len(row), per_face):
                share = row[at:at + per_face]
                who = (f"{label} guest" if len(share) == 1 else f"{len(share)} {word} guests")
                seats.append(
                    f'<button type="button" class="seat" data-guests="{" ".join(map(str, share))}" '
                    f'aria-label="{_e(who)}, {_e(name)}" disabled>'
                    f'{_guest_svg(mood, guests[share[0]]["review"])}</button>'
                )
            widest = max(widest, len(seats))
            attributes = (
                f' class="category seats {mood}" data-kind="{kind}" data-category="{_e(category)}" '
                f'data-count="{len(row)}"' if row else f' class="seats {mood}"')
            halves[kind] = f"<div{attributes}>{''.join(seats)}</div>"
        ware = "ware" if widest >= 7 else "ware no"
        tables.append(
            f'<div class="tbl topic {_TOPIC_COLORS.get(category, "sand")}" '
            f'data-category="{_e(category)}" data-name="{_e(name)}" style="--n:{widest}">'
            f'{halves["complaint"]}<button type="button" class="top" disabled><span class="nm">'
            f'<b>{_e(name)}</b><span class="ct"><span class="cu">{counts["complaint"]}</span> unhappy, '
            f'<span class="ch">{counts["praise"]}</span> happy</span></span>'
            f'<i class="{ware}"></i></button>{halves["praise"]}</div>\n'
        )
    return f'<div class="floor" id="topics"><i class="glow so"></i>{"".join(tables)}</div>\n'


def _timeline(report: Report, days: int) -> str:
    size = 1 if days <= 31 else 7 if days <= 182 else -(-days // 26)
    bars = [[0, 0] for _ in range(-(-days // size))]  # [3 stars or fewer, 4 or 5]
    for review in report.reviews:
        day = min(max((review.date - report.period_start).days, 0), days - 1)
        bars[day // size][review.rating >= 4] += 1
    tallest = max(1, max(sum(b) for b in bars))
    columns = "".join(
        f'<i class="bin" data-low="{bar[0]}" data-high="{bar[1]}">' + "".join(
            f'<b class="{css}" style="height:{count / tallest * 100:.1f}%"></b>'
            for css, count in (("i-sad", bar[0]), ("i-happy", bar[1])) if count
        ) + "</i>"
        for bar in bars
    )
    return (
        '<div class="time so" id="timeline">'
        '<button class="btn" id="play" type="button">Replay the reviews</button><div class="track">'
        f'<div class="weeks{" many" if len(bars) > 20 else ""}" data-size="{size}" aria-hidden="true">'
        f'{columns}</div><i class="hand"></i><input type="range" id="day" min="0" max="{days - 1}" '
        f'value="{days - 1}" aria-label="Show reviews up to this day"></div><p class="when"></p></div>\n'
    )


_CONTROLS = (
    '<div class="bar so"><p class="lede">Every guest has something to say. Pick one.</p>'
    '<label class="find"><span>Find a word</span>'
    '<input type="search" id="word" autocomplete="off" spellcheck="false"></label>'
    '<fieldset class="pick" aria-label="Which guests to show">'
    '<label><input type="radio" name="who" value="all" checked>Everyone</label>'
    '<label><input type="radio" name="who" value="complaint"><i class="i-sad"></i>Unhappy</label>'
    '<label><input type="radio" name="who" value="praise"><i class="i-happy"></i>Happy</label>'
    '</fieldset></div>\n<p class="found so" role="status" hidden></p>\n'
)

_CARD = (
    '<div class="voice so"><div class="face"></div><div class="talk">'
    '<p class="say" dir="auto" tabindex="0" aria-live="polite"></p><p class="who">'
    '<span class="stars" aria-hidden="true"></span><span class="meta"></span>'
    '<button class="twin" type="button" hidden></button></p></div><div class="acts">'
    '<button class="btn ghost" id="all" type="button" hidden>Show everyone</button>'
    '<button class="btn ghost" id="next" type="button">Next guest</button>'
    '<button class="btn" id="todo" type="button" hidden>What to do about it</button></div></div>\n'
)


def _room(report: Report, order: list[str], guests: list[dict], per_face: int, days: int) -> str:
    average = "N/A" if report.average_rating is None else f"{report.average_rating:.2f}"
    split = "".join(
        f'<li><i class="{css}"></i><span><b id="count-{key}">{count}</b> {key} ({stars})</span></li>'
        for css, key, count, stars in (
            ("i-happy", "positive", report.positive, "4 or 5 stars"),
            ("i-mid", "neutral", report.neutral, "3 stars"),
            ("i-sad", "negative", report.negative, "1 or 2 stars"),
        )
    )
    long = ' class="long"' if len(report.restaurant_name) > 40 else ""
    parts = [
        '<header class="room"><div class="w"><div class="head"><div>'
        f'<h1 id="restaurant-name"{long}>{_e(report.restaurant_name)}</h1>'
        f'<p><span id="count-total">{report.total}</span> '
        f'{"review" if report.total == 1 else "reviews"}, <span id="period">'
        f"{_date(report.period_start)} to {_date(report.period_end)}</span></p>"
        f'<ul class="split">{split}</ul></div>'
        f'<div><span class="fig" id="avg-rating">{average}</span><p>average stars</p></div></div>\n'
    ]
    if report.total == 0:
        parts.append('<p id="empty-message">No reviews in this period. '
                     "Try a longer period or a later end date.</p>\n")
    if guests:
        parts.append(_CONTROLS)
    if order:
        parts.append(_topics(report, order, guests, per_face))
    if report.total:
        parts.append(_timeline(report, days))
    if guests:
        parts.append(_CARD)
    if per_face > 1:
        parts.append(f'<p class="note" id="scale-note">Each face is up to {per_face} guests.</p>\n')
    seated = len({g["review"] for g in guests})
    more = " Someone who mentioned two topics sits at both tables." if guests else ""
    bars = (' <span class="so">In the bars, red is 3 stars or fewer and green is 4 or 5.</span>'
            if report.total else "")
    parts.append(
        f'<p class="note" id="seat-note">{seated} of {report.total} reviewers have a seat. '
        f"The rest left only stars or mentioned none of these topics.{more}{bars}</p></div></header>\n"
    )
    return "".join(parts)


# ---------------------------------------------------------------- next rating

def _next_rating(report: Report) -> str:
    total = len(report.reviews)
    stars = sum(r.rating for r in report.reviews)
    if total == 0:
        return ""
    average = stars / total if report.average_rating is None else report.average_rating
    shown = f"{average:.2f}"  # rounded as avg-rating is
    target = 10 * stars // total + 1  # in tenths
    if int(shown.replace(".", "")) >= 10 * target:  # the page already shows it
        target += 1
    if target >= 50:
        return ""
    needed = -(-(target * total - 10 * stars) // (50 - target))
    per_chair = -(-needed // _MAX_CHAIRS) if needed > _MAX_CHAIRS else 1
    chairs = -(-needed // per_chair)
    goal = f"{target // 10}.{target % 10}"
    seats = "".join(
        f'<i class="chair" data-guests="{min(per_chair, needed - n * per_chair)}">'
        f"{_guest_svg('h', n)}</i>"
        for n in range(chairs)
    )
    each = ""
    if per_chair > 1:
        each = (f'<p class="each">Each chair is {per_chair} guests; '
                f"the last one completes {needed}.</p>")
    heading = (f"{needed} happy {'guest' if needed == 1 else 'guests'} would bring this "
               f"report's average to {goal}")
    columns = min(chairs, 14) if chairs <= 14 else -(-chairs // 2)
    return (
        f'<div class="wait" id="next-rating" data-target="{goal}" data-guests="{needed}" '
        f'data-per="{per_chair}"><b class="fig" id="goal">{shown}</b>'
        f'<h2>{_e(heading)}</h2><div class="row"><div class="chairs" style="--c:{columns}" '
        f'aria-hidden="true">{seats}</div><input class="so" type="range" min="0" max="{chairs}" '
        f'value="0" aria-label="More 5-star reviews"></div>{each}<output class="so"></output></div>'
    )


# ---------------------------------------------------------------- the plan

def _steps(css_class: str, text: str, first: int | None = None) -> str:
    """A step list; with ``first`` set, each step gets a checkbox numbered from it."""
    items = []
    for n, sentence in enumerate(_sentences(text)):
        item = _e(sentence)
        if first is not None:
            item = (f'<label><input type="checkbox" data-step="{first + n}">'
                    f"<span>{item}</span></label>")
        items.append(f"<li>{item}</li>")
    return f'<ul class="{css_class} steps">{" ".join(items)}</ul>'


def _issue_attributes(issue: Issue) -> str:
    return (f'data-tier="{_e(issue.tier)}" data-severity="{_e(issue.severity)}" '
            f'data-category="{_e(issue.category)}" data-count="{issue.review_count}"')


def _crowd(number: int, reviews: list[int]) -> str:
    if not reviews:
        return ""
    faces = "".join(_guest_svg("u", r) for r in reviews[:_MAX_FACES])
    rest = len(reviews) - _MAX_FACES
    if rest > 0:
        faces += f'<span class="rest">+{rest} more</span>'
    one = len(reviews) == 1
    return (
        f'<div class="crowd"><div class="faces" aria-hidden="true">{faces}</div>'
        '<p class="handled" hidden>All steps done, so '
        f'{"this guest is" if one else "these guests are"} marked as handled in the room. '
        "Your Google rating only moves when new reviews come in.</p>"
        f'<button class="btn so" type="button" data-show="{number}">'
        f'See {"this guest" if one else "these guests"} in the room</button></div>'
    )


def _priority(plan: ActionPlan, guests: list[dict]) -> tuple[str, int]:
    """(the Fix first section, number of step checkboxes)."""
    steps = 0
    rows = []
    for n, issue in enumerate(plan.priority):
        word = _SEVERITY_WORDS.get(issue.severity, issue.severity.capitalize())
        css = _SEVERITY_CLASSES.get(issue.severity, "min")
        linked = sorted({g["review"] for g in guests if n in g["issues"]})
        rows.append(
            f'<button class="tab {css} so" type="button" data-word="{_e(word)}" '
            f'aria-expanded="false" aria-controls="p{n}"><span class="ring">'
            '<svg viewBox="0 0 48 48" aria-hidden="true"><circle cx="24" cy="24" r="21"/>'
            '<circle class="go" cx="24" cy="24" r="21" pathLength="1"/></svg>'
            f'<span class="fig">{issue.review_count}</span></span><span><b>{_e(issue.title)}</b>'
            f"<small>{_e(word)}</small></span></button>\n"
            f'<section class="panel issue {css}" id="p{n}" {_issue_attributes(issue)}>'
            f'<h3 class="issue-title">{_e(issue.title)}</h3><p class="why">{_e(word)}. Mentioned in '
            f'{_plural(issue.review_count, "review")}.</p>'
            f'{_steps("issue-action", issue.action, steps)}'
            f'<div class="quotes"><h4>What guests said</h4>{_quotes(issue.quotes)}</div>'
            f"{_crowd(n, linked)}</section>\n"
        )
        steps += len(_sentences(issue.action))

    if plan.priority:
        intro = ('<p><span class="so"><span class="tally"></span>. </span>Urgent means food safety, '
                 "or a problem with what you\u2019re known for, even if few people mention it.</p>")
        body = (f'<div class="desk" id="priority-issues" style="--rows:{len(plan.priority)}">'
                f'{"".join(rows)}</div>')
    else:
        intro = ""
        body = ('<div id="priority-issues"><p id="no-priority-message">Nothing urgent to fix in this '
                "period.</p></div>")
    unsaved = ""
    if steps:
        unsaved = ('<p id="unsaved-note" role="status" hidden>'
                   "Your ticks won\u2019t be kept in this tab.</p>")
    return (f'<section class="w fix"><div class="fixhead"><h2>Fix these first</h2>{intro}</div>'
            f"{unsaved}{body}</section>\n"), steps


def _strengths(strengths: tuple[Strength, ...], guests: list[dict]) -> str:
    dishes, pops = [], []
    for n, s in enumerate(strengths):
        color = _DISH_COLORS[n % len(_DISH_COLORS)]
        drawing = _DISH_SVG.format(_DRAWINGS.get(s.category, _DRAWINGS["Other"]))
        dishes.append(
            f'<li class="cl {color}"><button class="dish" type="button" aria-expanded="false" '
            f'aria-controls="d{n}">{drawing}<span class="fig">{s.review_count}</span>'
            f"<b>{_e(s.title)}</b></button></li>"
        )
        show = ""
        if any(n in g["strengths"] for g in guests):
            show = (f'<button class="btn so" type="button" data-love="{n}">'
                    "See these guests in the room</button>")
        pops.append(
            f'<section class="pop strength {color}" id="d{n}" data-category="{_e(s.category)}" '
            f'data-count="{s.review_count}"><div><h3 class="strength-title">{_e(s.title)}</h3>'
            f'<p class="why">Mentioned in {_plural(s.review_count, "review")}.</p>'
            f'<h4>How to use it</h4>{_steps("strength-promote", s.promote)}</div>'
            f'<div><h4>What guests said</h4>{_quotes(s.quotes)}{show}</div></section>\n'
        )
    if strengths:
        many = " many" if len(strengths) > 6 else ""
        inside = (f'<ul class="pass so{many}">{"".join(dishes)}</ul>'
                  f'<div class="pops{many}">{"".join(pops)}</div>')
    else:
        inside = '<p class="none">No clear strengths found in this period.</p>'
    return (
        '<section class="love"><div class="w"><div class="lovehead"><h2>What they\u2019d order again</h2>'
        '<p class="so">Lift a lid to see how to use each one. The number is how many reviews '
        f'mention it.</p></div><div id="strengths">{inside}</div></div></section>\n'
    )


def _watch(watch: tuple[Issue, ...]) -> str:
    rows = "".join(
        f'<details class="issue" {_issue_attributes(i)}><summary>'
        f'<h3 class="issue-title">{_e(i.title)}</h3>'
        f'<span>{_plural(i.review_count, "review")}</span></summary>'
        f'<div>{_steps("issue-action", i.action)}{_quotes(i.quotes)}</div></details>\n'
        for i in watch
    ) or '<p class="none">Nothing on the watch list.</p>'
    return (
        '<div class="watchbg"><section class="w watch"><div><h2>Keep an eye on</h2>'
        f'<p>Smaller things, no rush.</p></div><div id="watch-list">{rows}</div></section></div>\n'
    )


# ---------------------------------------------------------------- the page

def _data(report: Report, guests: list[dict], days: int, per_face: int, steps: int) -> str:
    def encode(value: dict) -> str:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        for char in "<>&\u2028\u2029":
            text = text.replace(char, f"\\u{ord(char):04x}")
        return _SURROGATE.sub(lambda m: f"\\u{ord(m[0]):04x}", text)

    head = {
        "start": report.period_start.isoformat(), "days": days, "total": report.total,
        "sum": sum(r.rating for r in report.reviews), "per_face": per_face, "steps": steps,
    }
    body = {
        "reviews": [{"date": r.date.isoformat(), "rating": r.rating, "text": r.text}
                    for r in report.reviews],
        "guests": guests,
    }
    digest = hashlib.sha256(encode({**head, **body}).encode("utf-8")).hexdigest()[:16]
    return encode({**head, "id": digest, **body})


@lru_cache(maxsize=None)
def _asset(filename: str) -> str:
    return (resources.files(__package__) / filename).read_text(encoding="utf-8")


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
                data = _font_data(f"{slug}-{subset}.woff2")
            except OSError:
                continue  # the page falls back to system fonts
            weights = f"font-weight:{weight};" if weight else ""
            rules.append(
                f'@font-face{{font-family:"{family}";src:url(data:font/woff2;base64,{data}) '
                f'format("woff2");{weights}unicode-range:{ranges}}}\n'
            )
    return "".join(rules)


def _style(with_plan: bool) -> str:
    return _PLAN_CSS.sub(r"\1" if with_plan else "", _asset("report.css"))


def render_html(report: Report) -> str:
    if len(report.reviews) != report.total:
        raise InputError(
            f"report.reviews has {len(report.reviews)} entries but report.total is {report.total}")
    days = (report.period_end - report.period_start).days + 1
    order = _topic_order(report)
    guests = _guests(report, order)
    rows: dict[tuple[str, str], int] = {}
    for g in guests:
        key = (g["category"], g["kind"])
        rows[key] = rows.get(key, 0) + 1
    per_face = max(1, -(-max(rows.values(), default=0) // _MAX_FACES))

    plan = report.plan
    steps = 0
    body = [_room(report, order, guests, per_face, days), "<main>"]
    wait = _next_rating(report)
    lead = f'<p class="lead" id="summary-text">{_e(plan.summary)}</p>' if plan else ""
    if lead or wait:
        one = "" if lead and wait else " one"
        body.append(f'<section class="w gist{one}">{lead}{wait}</section>\n')
    if plan:
        fix, steps = _priority(plan, guests)
        body += [fix, _strengths(plan.strengths, guests), _watch(plan.watch)]
    note = ("An AI picked the topics and quotes, so read the original reviews before acting "
            "on a single comment.")
    if plan:
        source = "you told us" if plan.type_source == "given" else "worked out from your reviews"
        note += (f' Restaurant type: <span id="restaurant-type" data-source="{_e(plan.type_source)}">'
                 f"{_e(plan.restaurant_type)}</span>, {source}.")
    body.append(f'</main>\n<footer class="w"><p>{note}</p></footer>\n')

    markup = _SURROGATE.sub("\ufffd", "".join(body))
    data = _data(report, guests, days, per_face, steps)
    script = _asset("report.js")
    digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
    title = _SURROGATE.sub("\ufffd", _e(report.restaurant_name))
    policy = (f"default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; "
              "font-src data:; img-src data:; base-uri 'none'; form-action 'none'")
    return "".join((
        "<!DOCTYPE html>\n",
        '<html lang="en"><head><meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">\n',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Review insights: {title}</title>\n",
        f"<style>{_font_css(markup + data)}{_style(plan is not None)}</style></head><body>\n",
        markup,
        f'<script type="application/json" id="report-data">{data}</script>\n',
        f"<script>{script}</script></body></html>\n",
    ))
