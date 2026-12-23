"""Black-box tests for the Amendment 6 rules that specs/dining-room-report.md keeps.

Kept: escaping (AC-91), dates (AC-94), step splitting (AC-90), topic order (AC-92, order part),
severity words (AC-89), footer, empty states, self-contained page, font embedding rule.
"""
import base64
import locale
import os
import re
import shutil
import subprocess
import sys
import zipfile
from collections import Counter
from pathlib import Path

import pytest

from review_insights import ActionPlan, CategoryStat, Issue, Strength, render_html
from helpers import D, Node, blockquotes, by_id, categories, make_report, parse_html, scripts

ROOT = Path(__file__).resolve().parent.parent
XSS_S = "<script>alert(1)</script>"
XSS_A = '"onmouseover='


# ---------------------------------------------------------------- helpers
def squash(s):
    return " ".join(s.split())


def iss(title, severity="major", count=2, action="Do the thing.", quotes=("q one",), tier="priority",
        category="Food"):
    return Issue(title, severity, category, action, count, tuple(quotes), tier)


def strg(title, count=2, promote="Tell people.", quotes=("good one",), category="Service"):
    return Strength(title, category, promote, count, tuple(quotes))


def plan_of(priority=None, watch=None, strengths=None, **kw):
    if priority is None:
        priority = (iss("Alpha", "critical", 5), iss("Bravo", "major", 1), iss("Charlie", "minor", 2))
    if watch is None:
        watch = (iss("Delta", "minor", 1, tier="watch"), iss("Echo", "major", 1, tier="watch"))
    if strengths is None:
        strengths = (strg("Foxtrot", 5), strg("Golf", 1))
    base = dict(restaurant_type="noodle shop", type_source="detected", summary="Summary here.")
    base.update(kw)
    return ActionPlan(priority=tuple(priority), watch=tuple(watch), strengths=tuple(strengths), **base)


def C(category, count, *quotes):
    return CategoryStat(category, count, tuple(quotes) or (f"{category} {count} quote",))


PRAISE = (C("Food", 3), C("Service", 1))
COMPLAINTS = (C("Wait time", 2), C("Service", 4), C("Other", 9))


def page(plan=None, **kw):
    kw.setdefault("praise", PRAISE)
    kw.setdefault("complaints", COMPLAINTS)
    return render_html(make_report(plan=plan, **kw))


def tree(plan=None, **kw):
    return parse_html(page(plan, **kw))


def has_class(node, name):
    return name in (node.attrs.get("class") or "").split()


def cls(node, name):
    return [n for n in node.walk() if has_class(n, name)]


def rows(root, section_id, klass):
    section = by_id(root, section_id)
    assert section is not None, section_id
    return cls(section, klass)


def elements(node):
    return [c for c in node.children if isinstance(c, Node)]


def text_nodes(node):
    """Visible text nodes (no style/script content)."""
    for c in node.children:
        if isinstance(c, str):
            if c.strip():
                yield squash(c)
        elif c.tag not in ("style", "script"):
            yield from text_nodes(c)


def visible(root):
    return " ".join(text_nodes(root))


def position(root, node):
    for k, n in enumerate(root.walk()):
        if n is node:
            return k
    raise AssertionError("node not in tree")


def css_of(html):
    root = parse_html(html)
    parts = [n.text() for n in root.walk() if n.tag == "style"]
    parts += [n.attrs["style"] or "" for n in root.walk() if "style" in n.attrs]
    return "\n".join(parts)


URL_RE = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*?))\s*\)""", re.I)


def css_urls(css):
    return [next((g for g in m.groups() if g is not None), "") for m in URL_RE.finditer(css)]


def strip_data_urls(css):
    return URL_RE.sub(lambda m: "url(DATA)" if "data:" in m.group(0)[:12].lower() else m.group(0), css)


def font_faces(html):
    return re.findall(r"@font-face\s*\{", css_of(html))


def font_blocks(html):
    # data URIs contain ';' but never '}', so a block ends at the first '}'
    return re.findall(r"@font-face\s*\{([^}]*)\}", css_of(html))


def font_bytes(html):
    out = []
    for block in font_blocks(html):
        for url in css_urls(block):
            assert url.startswith("data:")
            header, payload = url.split(",", 1)
            assert header.endswith(";base64"), header
            out.append(base64.b64decode(payload, validate=True))
    return out


# ================================================================ Page order / footer
def test_contract_each_id_appears_once():
    root = tree(plan_of())
    ids = Counter(n.attrs["id"] for n in root.walk() if "id" in n.attrs)
    assert [i for i, k in ids.items() if k > 1] == []


def footer_of(root):
    found = [n for n in root.walk() if n.tag == "footer"]
    # section headers may not be footers; exactly one page footer is expected
    assert len(found) == 1
    return found[0]


@pytest.mark.parametrize("source,says,not_says", [
    ("detected", "worked out from your reviews", "you told us"),
    ("given", "you told us", "worked out from your reviews"),
])
def test_contract_footer_holds_restaurant_type_and_source_wording(source, says, not_says):
    root = tree(plan_of(restaurant_type="ramen bar", type_source=source))
    footer = footer_of(root)
    rt = by_id(footer, "restaurant-type")
    assert rt is not None
    assert rt.text().strip() == "ramen bar" and rt.attrs["data-source"] == source
    text = squash(footer.text())
    assert says in text and not_says not in text
    assert re.search(r"\bAI\b", text), "footer must hold the AI note"
    assert position(root, footer) > position(root, by_id(root, "topics"))


def test_contract_footer_without_plan_has_ai_note_but_no_type():
    root = tree(None)
    text = squash(footer_of(root).text())
    assert re.search(r"\bAI\b", text)
    assert "you told us" not in text and "worked out from your reviews" not in text
    assert by_id(root, "restaurant-type") is None


# ================================================================ kept row content
def test_contract_rows_keep_titles_text_and_quotes():
    plan = plan_of(
        priority=(iss("Title priority", action="Action priority.", quotes=("quote p1", "quote p2")),),
        watch=(iss("Title watch", "minor", 1, "Action watch.", ("quote w1",), "watch"),),
        strengths=(strg("Title strength", 2, "Promote strength.", ("quote s1",)),))
    root = tree(plan)
    for section, klass, title, body, part, quotes in (
            ("priority-issues", "issue", "Title priority", "Action priority.", "issue-action",
             ["quote p1", "quote p2"]),
            ("watch-list", "issue", "Title watch", "Action watch.", "issue-action", ["quote w1"]),
            ("strengths", "strength", "Title strength", "Promote strength.", "strength-promote",
             ["quote s1"])):
        (row,) = rows(root, section, klass)
        assert title in squash(row.text())
        assert [squash(b.text()) for b in blockquotes(row)] == quotes
        assert squash(cls(row, part)[0].text()) == body


# ================================================================ AC-89 severity words
WORDS = ("Urgent", "Important", "Minor")


@pytest.mark.parametrize("severity,word", [("critical", "Urgent"), ("major", "Important"), ("minor", "Minor")])
def test_ac89_priority_severity_word(severity, word):
    root = tree(plan_of(priority=(iss("Zulu", severity),)))
    (row,) = rows(root, "priority-issues", "issue")
    assert row.attrs["data-severity"] == severity
    text = squash(row.text())
    assert [w for w in WORDS if w in text] == [word]


@pytest.mark.parametrize("severity", ["critical", "major", "minor"])
def test_ac89_watch_issue_has_no_severity_word(severity):
    root = tree(plan_of(watch=(iss("Zulu", severity, 1, tier="watch"),)))
    (row,) = rows(root, "watch-list", "issue")
    assert row.attrs["data-severity"] == severity
    text = squash(row.text())
    assert [w for w in WORDS if w in text] == []


def test_ac89_strengths_have_no_severity_word():
    root = tree(plan_of())
    for row in rows(root, "strengths", "strength"):
        assert [w for w in WORDS if w in row.text()] == []


# ================================================================ AC-90 steps
def step_list(text, kind):
    """Render `text` as an issue action or strength promote; return (ul, [li texts])."""
    if kind == "issue":
        root = tree(plan_of(priority=(iss("T", action=text),), watch=(), strengths=()))
        (ul,) = cls(by_id(root, "priority-issues"), "issue-action")
    else:
        root = tree(plan_of(priority=(), watch=(), strengths=(strg("T", promote=text),)))
        (ul,) = cls(by_id(root, "strengths"), "strength-promote")
    assert ul.tag == "ul"
    for child in ul.children:
        if isinstance(child, str):
            assert not child.strip(), "stray text directly inside <ul>"
        else:
            assert child.tag == "li"
    return ul, [squash(li.text()) for li in elements(ul)]


STEP_CASES = {
    # AC-90 verbatim
    "two": ("Warm each bowl. Ladle the soup last.", ["Warm each bowl.", "Ladle the soup last."]),
    "quote_before_dot": ("Quote 'the real thing'. Add a video.",
                         ["Quote 'the real thing'.", "Add a video."]),
    "quote_after_dot": ("Say 'Welcome back.' Then seat them.",
                        ["Say 'Welcome back.'", "Then seat them."]),
    "pm": ("Open at 5 p.m. Friday and Saturday.", ["Open at 5 p.m. Friday and Saturday."]),
    "dr": ("Ask Dr. Lee about it.", ["Ask Dr. Lee about it."]),
    "no_terminator": ("Add a host", ["Add a host"]),
    # the rest of the abbreviation list, each followed by a capital
    "am": ("Open at 7 a.m. Monday to Friday.", ["Open at 7 a.m. Monday to Friday."]),
    "eg": ("Pick one dish, e.g. Pho, for the sign.", ["Pick one dish, e.g. Pho, for the sign."]),
    "ie": ("Staff the peak, i.e. Friday night.", ["Staff the peak, i.e. Friday night."]),
    "eg_bracket": ("Name a deal (e.g. Lunch set) on signs.", ["Name a deal (e.g. Lunch set) on signs."]),
    "mr": ("Thank Mr. Tran by name.", ["Thank Mr. Tran by name."]),
    "mrs": ("Thank Mrs. Tran by name.", ["Thank Mrs. Tran by name."]),
    "ms": ("Thank Ms. Tran by name.", ["Thank Ms. Tran by name."]),
    "st": ("Put a sign on St. James Road.", ["Put a sign on St. James Road."]),
    "abbrev_then_real_end": ("Ask Dr. Lee at 5 p.m. Then log it.",
                             None),  # see test_ac90_abbreviation_ending_a_sentence
    "abbrev_and_split": ("Ask Dr. Lee now. Then call Ms. Kim.", ["Ask Dr. Lee now.", "Then call Ms. Kim."]),
    # words that merely end like an abbreviation do end a sentence
    "items": ("Check the Items. Then go.", ["Check the Items.", "Then go."]),
    "best": ("Keep what is best. Then go.", ["Keep what is best.", "Then go."]),
    # ! and ?
    "bang": ("Act now! Call the guest.", ["Act now!", "Call the guest."]),
    "question": ("Is it hot? Check it.", ["Is it hot?", "Check it."]),
    "interrobang": ("Really?! Check it.", ["Really?!", "Check it."]),
    "three": ("One. Two! Three?", ["One.", "Two!", "Three?"]),
    # closing quotes and brackets
    "close_double": ('Say "Welcome." Then seat them.', ['Say "Welcome."', "Then seat them."]),
    "close_curly_double": ("Say \u201cWelcome.\u201d Then sit.", ["Say \u201cWelcome.\u201d", "Then sit."]),
    "close_curly_single": ("Say \u2018Hi!\u2019 Then sit.", ["Say \u2018Hi!\u2019", "Then sit."]),
    "close_paren": ("Log it (every hour.) Then sign.", ["Log it (every hour.)", "Then sign."]),
    "close_square": ("Log it [hourly?] Then sign.", ["Log it [hourly?]", "Then sign."]),
    # opening quotes and brackets before the capital
    "open_double": ('Do it. "Then" sit.', ["Do it.", '"Then" sit.']),
    "open_single": ("Do it. 'Then' sit.", ["Do it.", "'Then' sit."]),
    "open_curly_double": ("Do it. \u201cThen\u201d sit.", ["Do it.", "\u201cThen\u201d sit."]),
    "open_curly_single": ("Do it. \u2018Then\u2019 sit.", ["Do it.", "\u2018Then\u2019 sit."]),
    "open_paren": ("Do it. (Then sit.)", ["Do it.", "(Then sit.)"]),
    "open_square": ("Do it. [Then] sit.", ["Do it.", "[Then] sit."]),
    # not boundaries
    "lowercase_next": ("Use approx. ten cups.", ["Use approx. ten cups."]),
    "digit_next": ("Wait. 5 minutes only.", ["Wait. 5 minutes only."]),
    "no_space": ("Done.Next one.", ["Done.Next one."]),
    "decimal": ("Charge $4.50 Monday.", ["Charge $4.50 Monday."]),
    "comma": ("First, Second; Third: Fourth", ["First, Second; Third: Fourth"]),
    # unicode
    "vietnamese": ("\u1ea4m b\u00e1t tr\u01b0\u1edbc. \u0110\u1ed5 n\u01b0\u1edbc sau.",
                   ["\u1ea4m b\u00e1t tr\u01b0\u1edbc.", "\u0110\u1ed5 n\u01b0\u1edbc sau."]),
    "accented_capital": ("Check the menu. \u00c9clairs go first.",
                         ["Check the menu.", "\u00c9clairs go first."]),
    "accented_lowercase": ("Check the menu. \u00e9clairs go first.",
                           ["Check the menu. \u00e9clairs go first."]),
    "emoji": ("Serve ph\u1edf \U0001f35c. Smile.", ["Serve ph\u1edf \U0001f35c.", "Smile."]),
    # whitespace
    "messy_space": ("  Warm   each\nbowl.\n\n\tLadle  last.  ", ["Warm each bowl.", "Ladle last."]),
}


@pytest.mark.parametrize("kind", ["issue", "strength"])
@pytest.mark.parametrize("name", [k for k, v in STEP_CASES.items() if v[1] is not None])
def test_ac90_steps(name, kind):
    text, expected = STEP_CASES[name]
    ul, items = step_list(text, kind)
    assert items == expected
    assert squash(ul.text()) == squash(text)


@pytest.mark.parametrize("kind", ["issue", "strength"])
def test_ac90_abbreviation_ending_a_sentence(kind):
    # AMBIGUOUS in real English, literal in the spec: "p.m." never ends a sentence.
    ul, items = step_list("Ask at 5 p.m. Then log it.", kind)
    assert items == ["Ask at 5 p.m. Then log it."]
    assert squash(ul.text()) == "Ask at 5 p.m. Then log it."


def test_ac90_other_inner_dot_abbreviation_does_not_split():
    # AMBIGUOUS: "abbreviations with inner dots (p.m., a.m., e.g., i.e.)" is read as a class,
    # so "U.S." (not listed) does not end a sentence either.
    _, items = step_list("Hire a U.S. Navy cook.", "issue")
    assert items == ["Hire a U.S. Navy cook."]


@pytest.mark.parametrize("kind", ["issue", "strength"])
@pytest.mark.parametrize("text", ["", "   \n "])
def test_ac90_empty_text_does_not_crash(kind, text):
    # The spec does not say whether this is zero items or one empty item.
    ul, items = step_list(text, kind)
    assert items in ([], [""])
    assert squash(ul.text()) == ""


def test_ac90_long_single_word_step_preserved():
    word = "w" * 200
    _, items = step_list(word + ". Then go.", "issue")
    assert items == [word + ".", "Then go."]


def test_ac90_steps_apply_to_watch_issues():
    root = tree(plan_of(watch=(iss("W", "minor", 1, "One. Two.", tier="watch"),)))
    (ul,) = cls(by_id(root, "watch-list"), "issue-action")
    assert [squash(li.text()) for li in elements(ul)] == ["One.", "Two."]


# ================================================================ AC-91 escaping
def assert_no_injection(html):
    assert XSS_S not in html
    root = parse_html(html)
    # XSS_A may appear inside the report-data JSON (as \"onmouseover=), never in the markup
    assert XSS_A not in re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S)
    assert len(scripts(root)) == 2
    assert [a for n in root.walk() for a in n.attrs if a.startswith("on")] == []
    return root


@pytest.mark.parametrize("text", [
    XSS_S,
    XSS_A + "alert(1)",
    f"Add {XSS_S}. Then {XSS_A}x. Done.",
    "Add <script>alert(1). Then()</script> now.",     # payload spans a sentence split
    f'Say "hi." {XSS_A}alert(1)',                     # the quote opens the second sentence
    f"One. {XSS_S}",
    f"{XSS_S}. Two & <b>three</b>.",
])
@pytest.mark.parametrize("kind", ["issue", "strength"])
def test_ac91_step_text_escaped(text, kind):
    if kind == "issue":
        plan = plan_of(priority=(iss("T", action=text),), watch=(), strengths=())
        part = "issue-action"
    else:
        plan = plan_of(priority=(), watch=(), strengths=(strg("T", promote=text),))
        part = "strength-promote"
    root = assert_no_injection(page(plan))
    (ul,) = cls(root, part)
    assert squash(ul.text()) == squash(text)
    # priority steps hold <label><input type="checkbox"> (dining room spec)
    allowed = {"ul", "li"} | ({"label", "input", "span"} if kind == "issue" else set())
    assert {n.tag for n in ul.walk()} <= allowed


@pytest.mark.parametrize("word", [
    XSS_S, XSS_A, "<script>x", '"><b>x', "</style><b>", "a'\\b\"c",
])
def test_ac91_first_name_word_escaped(word):
    name = word + " Diner"
    html = page(plan_of(), restaurant_name=name)
    root = assert_no_injection(html)
    heading = by_id(root, "restaurant-name")
    assert heading.text() == name
    assert [n for n in root.walk() if n.tag == "b" and n.text() == "x"] == []


# ================================================================ AC-92 topics
def topics_of(root):
    section = by_id(root, "topics")
    assert section is not None
    return cls(section, "topic")


def topic_names(praise, complaints):
    return [t.attrs["data-category"] for t in topics_of(tree(praise=praise, complaints=complaints))]


def test_ac92_order_counts_and_category_elements():
    root = tree(plan_of())
    topics = topics_of(root)
    assert [t.attrs["data-category"] for t in topics] == ["Service", "Food", "Wait time", "Other"]
    service = categories(topics[0])
    assert [(c.attrs["data-kind"], c.attrs["data-category"], c.attrs["data-count"]) for c in service] == [
        ("complaint", "Service", "4"), ("praise", "Service", "1")]


def test_ac92_category_elements_only_exist_for_stats_and_only_in_topics():
    root = tree(plan_of())
    got = [(c.attrs["data-category"], c.attrs["data-kind"]) for c in categories(root)]
    assert got == [("Service", "complaint"), ("Service", "praise"), ("Food", "praise"),
                   ("Wait time", "complaint"), ("Other", "complaint")]
    assert len(categories(by_id(root, "topics"))) == 5


@pytest.mark.parametrize("praise,complaints,expected", [
    # ties keep first appearance in praise (not canonical order)
    ((C("Atmosphere", 2), C("Food", 2)), (), ["Atmosphere", "Food"]),
    # ties among complaint-only topics keep complaint order
    ((), (C("Price/Value", 2), C("Service", 2)), ["Price/Value", "Service"]),
    # praise appearance comes before complaint appearance
    ((C("Cleanliness", 2),), (C("Food", 2),), ["Cleanliness", "Food"]),
    # a topic in both lists takes its first appearance from praise
    ((C("Service", 1),), (C("Food", 2), C("Service", 1)), ["Service", "Food"]),
    # the combined total decides, not either side alone
    ((C("Food", 3), C("Service", 2)), (C("Service", 2),), ["Service", "Food"]),
    # Other is last even with the highest total, wherever it appears
    ((C("Other", 50), C("Food", 1)), (C("Service", 1),), ["Food", "Service", "Other"]),
    ((C("Food", 1),), (C("Other", 50), C("Service", 1)), ["Food", "Service", "Other"]),
    # Other alone
    ((C("Other", 1),), (), ["Other"]),
    ((), (C("Other", 1),), ["Other"]),
])
def test_ac92_topic_order_ties_and_other(praise, complaints, expected):
    assert topic_names(praise, complaints) == expected


@pytest.mark.parametrize("praise,complaints,kind", [
    ((C("Food", 3),), (), "praise"),
    ((), (C("Food", 3),), "complaint"),
], ids=["praise_only", "complaints_only"])
def test_ac92_only_one_list_has_entries(praise, complaints, kind):
    root = tree(praise=praise, complaints=complaints)
    (topic,) = topics_of(root)
    (only,) = categories(topic)
    assert (only.attrs["data-kind"], only.attrs["data-count"]) == (kind, "3")


def test_ac92_topic_order_is_stable_across_hash_seeds():
    code = (
        "import sys, datetime as d\n"
        "from review_insights import Report, ReportReview, Mention, CategoryStat as C, render_html\n"
        "names=['Cleanliness','Atmosphere','Wait time','Food','Service','Price/Value','Other']\n"
        "r=Report('X', d.date(2026,1,1), d.date(2026,1,2), 7,7,0,0,5.0,"
        " tuple(C(n,1,('q',)) for n in names), (), reviews=tuple(ReportReview(d.date(2026,1,1), 5, 'q',"
        " (Mention(n,'praise','q'),)) for n in names))\n"
        "sys.stdout.buffer.write(render_html(r).encode())\n")
    outs = []
    for seed in ("1", "2", "3"):
        env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONPATH=str(ROOT / "src"),
                   PYTHONDONTWRITEBYTECODE="1")
        outs.append(subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                                   check=True).stdout)
    assert outs[0] == outs[1] == outs[2]
    got = [t.attrs["data-category"] for t in topics_of(parse_html(outs[0].decode()))]
    assert got == ["Cleanliness", "Atmosphere", "Wait time", "Food", "Service", "Price/Value", "Other"]


# ================================================================ AC-93 (kept part)
@pytest.mark.parametrize("plan", [None, plan_of()], ids=["no_plan", "plan"])
def test_ac93_no_topics_when_both_lists_empty(plan):
    root = tree(plan, praise=(), complaints=())
    assert by_id(root, "topics") is None
    assert cls(root, "topic") == [] and categories(root) == []


# ================================================================ AC-94 period
def period_parts(start, end):
    root = tree(period_start=start, period_end=end)
    period = by_id(root, "period")
    times = [n for n in period.walk() if n.tag == "time"]
    return squash(period.text()), [(t.attrs.get("datetime"), squash(t.text())) for t in times]


def test_ac94_exact_period():
    text, times = period_parts(D(2026, 11, 1), D(2026, 11, 30))
    # The mockup prints a lead-in ("Reviews from ...") which must be outside id="period".
    assert text == "November 1, 2026 to November 30, 2026"
    assert times == [("2026-11-01", "November 1, 2026"), ("2026-11-30", "November 30, 2026")]


MONTHS = ("January February March April May June July August September October November "
          "December").split()


@pytest.mark.parametrize("month", range(1, 13))
def test_ac94_month_names_and_no_leading_zero(month):
    text, times = period_parts(D(2026, month, 1), D(2026, month, 9))
    name = MONTHS[month - 1]
    assert text == f"{name} 1, 2026 to {name} 9, 2026"
    assert [t[0] for t in times] == [f"2026-{month:02d}-01", f"2026-{month:02d}-09"]


@pytest.mark.parametrize("start,end,expected", [
    (D(2025, 12, 31), D(2026, 1, 1), "December 31, 2025 to January 1, 2026"),
    (D(2026, 9, 10), D(2026, 9, 10), "September 10, 2026 to September 10, 2026"),
])
def test_ac94_year_boundary_and_single_day(start, end, expected):
    text, times = period_parts(start, end)
    assert text == expected
    assert [t[0] for t in times] == [start.isoformat(), end.isoformat()]


def test_ac94_month_names_stay_english_in_other_locale():
    old = locale.setlocale(locale.LC_TIME)
    for candidate in ("fr_FR.UTF-8", "de_DE.UTF-8", "es_ES.UTF-8"):
        try:
            locale.setlocale(locale.LC_TIME, candidate)
            break
        except locale.Error:
            continue
    else:
        pytest.skip("no non-English locale installed")
    try:
        text, _ = period_parts(D(2026, 3, 1), D(2026, 5, 2))
    finally:
        locale.setlocale(locale.LC_TIME, old)
    assert text == "March 1, 2026 to May 2, 2026"


# ================================================================ AC-96 empty states
def added_text(empty_plan, full_plan):
    a = Counter(text_nodes(tree(empty_plan)))
    b = Counter(text_nodes(tree(full_plan)))
    return list((a - b).elements())


def test_ac96_empty_priority_message_no_explanation():
    root = tree(plan_of(priority=()))
    assert by_id(root, "no-priority-message") is not None
    assert not re.search(r"\bUrgent\b", visible(root)), "severity explanation must be absent"


def test_ac96_non_empty_priority_has_no_message():
    assert by_id(tree(plan_of()), "no-priority-message") is None


@pytest.mark.parametrize("field", ["watch", "strengths"])
def test_ac96_empty_watch_or_strengths_shows_a_note(field):
    new = added_text(plan_of(**{field: ()}), plan_of())
    assert any(re.search(r"[A-Za-z]{3,}", t) for t in new), new


@pytest.mark.parametrize("plan", [None, plan_of(priority=(), watch=(), strengths=())],
                         ids=["no_plan", "plan"])
def test_ac96_zero_total(plan):
    root = tree(plan, total=0, positive=0, neutral=0, negative=0, average_rating=None,
                praise=(), complaints=())
    assert by_id(root, "empty-message") is not None
    assert by_id(root, "avg-rating").text().strip() == "N/A"
    assert by_id(root, "count-total").text().strip() == "0"
    assert (by_id(root, "no-priority-message") is not None) is (plan is not None)


def test_ac96_non_zero_total_has_no_empty_message():
    assert by_id(tree(plan_of()), "empty-message") is None
    assert by_id(tree(None, total=1, praise=(), complaints=()), "empty-message") is None


# ================================================================ AC-97 self-contained / print
HOSTILE = "http://evil.example/x url(https://evil.example/y) @import '//e'"


def hostile_plan():
    return plan_of(summary=HOSTILE,
                   priority=(iss(HOSTILE, action=HOSTILE, quotes=(HOSTILE,)),),
                   strengths=(strg(HOSTILE, promote=HOSTILE, quotes=(HOSTILE,)),))


@pytest.mark.parametrize("plan", [None, plan_of(), hostile_plan()], ids=["no_plan", "plan", "hostile"])
def test_ac97_nothing_loaded_from_outside(plan):
    html = page(plan, restaurant_name="Qu\u00e1n Ph\u1edf")
    root = parse_html(html)
    assert len(scripts(root)) == 2
    assert [n for n in scripts(root) if "src" in n.attrs] == []
    assert [n.tag for n in root.walk() if n.tag in ("iframe", "object", "embed")] == []
    for n in root.walk():
        for attr in ("src", "href", "srcset", "xlink:href"):
            value = n.attrs.get(attr)
            if value is not None:
                assert value.startswith(("#", "data:")), (n.tag, attr, value[:80])
    css = css_of(html)
    urls = css_urls(css)
    assert urls, "expected embedded font url()s"
    assert [u[:60] for u in urls if not u.startswith("data:")] == []
    bare = strip_data_urls(css)
    assert "@import" not in bare.lower()
    assert not re.search(r"https?:", re.sub(r"/\*.*?\*/", "", bare, flags=re.S), re.I)


@pytest.mark.parametrize("plan", [None, plan_of()], ids=["no_plan", "plan"])
def test_ac97_has_print_rule_and_reduced_motion(plan):
    css = strip_data_urls(css_of(page(plan)))
    assert re.search(r"@media[^{]*\bprint\b[^{]*\{", css)
    assert "prefers-reduced-motion" in css


@pytest.mark.parametrize("plan", [None, plan_of()], ids=["no_plan", "plan"])
def test_contract_deterministic(plan):
    assert page(plan) == page(plan)


# ================================================================ AC-98 fonts
def big_english(plan=True):
    text = "Keep the broth at a rolling boil and check it with a probe. " * 4
    quote = "The soup was not hot when it reached the table and we waited a long time."
    quotes = (quote, quote + " Again.", quote + " Twice.")
    p = plan_of(
        summary=text,
        priority=[iss(f"Issue number {i}", "critical", 9, text, quotes) for i in range(6)],
        watch=[iss(f"Watch number {i}", "minor", 1, text, quotes, "watch") for i in range(5)],
        strengths=[strg(f"Strength number {i}", 9, text, quotes) for i in range(6)])
    names = ["Food", "Service", "Wait time", "Price/Value", "Cleanliness", "Atmosphere", "Other"]
    stats = tuple(CategoryStat(n, 5, quotes) for n in names)
    return render_html(make_report(plan=p if plan else None, praise=stats, complaints=stats))


@pytest.mark.parametrize("plan", [True, False], ids=["plan", "no_plan"])
def test_ac98_english_two_faces(plan):
    html = big_english(plan)
    assert len(font_faces(html)) == 2
    families = sorted(re.search(r"font-family\s*:\s*['\"]?([^;'\"]+)", b).group(1).strip()
                      for b in font_blocks(html))
    assert "Fraunces" in families[0] and "Hanken" in families[1], families
    fonts = font_bytes(html)
    assert len(fonts) == 2 and all(f[:4] == b"wOF2" for f in fonts)
    assert fonts[0] != fonts[1]


@pytest.mark.parametrize("name", [
    "Pho Corner", "Caf\u00e9 Ren\u00e9", "Joe\u2019s \u201cPlace\u201d \u2013 Grill",
    "Noodle \U0001f35c", "\uc7a5\uc548 Soup",
])
def test_ac98_latin_or_unrelated_characters_keep_two_faces(name):
    assert len(font_faces(page(plan_of(), restaurant_name=name))) == 2


@pytest.mark.parametrize("name", ["Qu\u00e1n Ph\u1edf", "\u0141\u00f3d\u017a Kitchen"],
                         ids=["vietnamese", "latin_ext"])
def test_ac98_extended_name_adds_faces(name):
    html = page(None, restaurant_name=name)
    assert len(font_faces(html)) > 2
    fonts = font_bytes(html)
    assert len(fonts) == len(font_faces(html)) and all(f[:4] == b"wOF2" for f in fonts)


@pytest.mark.parametrize("where", ["quote", "summary", "title", "action", "strength_quote", "type"])
@pytest.mark.parametrize("ch", ["\u1edf", "\u0141"], ids=["vietnamese", "latin_ext"])
def test_ac98_extended_text_anywhere_adds_faces(where, ch):
    word = f"ab{ch}"
    kw, plan = {}, plan_of()
    if where == "quote":
        kw["praise"], plan = (C("Food", 1, word),), None
    elif where == "summary":
        plan = plan_of(summary=word)
    elif where == "title":
        plan = plan_of(priority=(iss(word),))
    elif where == "action":
        plan = plan_of(priority=(iss("T", action=word),))
    elif where == "strength_quote":
        plan = plan_of(strengths=(strg("S", quotes=(word,)),))
    else:
        plan = plan_of(restaurant_type=word)
    assert len(font_faces(page(plan, **kw))) > 2


def _build_python():
    """An interpreter with pip and a setuptools new enough for pyproject metadata, or None."""
    candidates = [sys.executable]
    for minor in range(15, 9, -1):
        for found in (shutil.which(f"python3.{minor}"), f"/opt/homebrew/bin/python3.{minor}",
                      f"/usr/local/bin/python3.{minor}"):
            if found and os.path.exists(found):
                candidates.append(found)
    probe = "import setuptools, pip, sys; sys.exit(int(setuptools.__version__.split('.')[0]) < 64)"
    for exe in dict.fromkeys(candidates):
        if subprocess.run([exe, "-c", probe], capture_output=True).returncode == 0:
            return exe
    return None


def test_ac98_wheel_includes_fonts_licenses_css_and_script(tmp_path):
    exe = _build_python()
    if exe is None:
        pytest.skip("cannot build a wheel offline: no interpreter here has pip and setuptools>=64")
    project = tmp_path / "project"
    project.mkdir()
    ignore = shutil.ignore_patterns("__pycache__", "*.egg-info", "build", "dist", "*.pyc")
    for item in ROOT.iterdir():
        if item.is_file() and not item.name.startswith(".") and item.suffix != ".html":
            shutil.copy2(item, project / item.name)
    shutil.copytree(ROOT / "src", project / "src", ignore=ignore)
    dist = tmp_path / "dist"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "ANTHROPIC_API_KEY")}
    env.update(PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONDONTWRITEBYTECODE="1")
    run = subprocess.run(
        [exe, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--no-index",
         "--no-cache-dir", "--ignore-requires-python", "-w", str(dist), str(project)],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=300)
    if run.returncode != 0:
        output = run.stdout + run.stderr
        if "BackendUnavailable" in output or "Cannot import 'hatchling" in output:
            pytest.skip("cannot build a wheel offline: the build backend is not installed")
        pytest.fail("wheel build failed:\n" + output[-4000:])
    (wheel,) = dist.glob("*.whl")
    with zipfile.ZipFile(wheel) as z:
        inside = {n: z.read(n) for n in z.namelist() if n.startswith("review_insights/")}

    shipped = [data for n, data in inside.items() if n.endswith(".woff2")]
    assert len(shipped) >= 2
    embedded = font_bytes(page(None, restaurant_name="Qu\u00e1n Ph\u1edf \u0141\u00f3d\u017a"))
    assert len(embedded) > 2
    assert [len(f) for f in embedded if f not in shipped] == [], "embedded font not in the wheel"

    names = {n.rsplit("/", 1)[-1] for n in inside}
    assert {"report.css", "report.js"} <= names, sorted(names)

    licenses = [(n, data.decode("utf-8", "replace")) for n, data in inside.items()
                if not n.endswith((".py", ".pyc", ".woff2"))
                and b"sil open font license" in data.lower()]
    assert licenses, "no SIL Open Font License text in the wheel"
    combined = " ".join(n + " " + text for n, text in licenses).lower()
    assert "fraunces" in combined and "hanken" in combined


# ================================================================ AC-99 name
@pytest.mark.parametrize("plan", [None, plan_of()], ids=["no_plan", "plan"])
@pytest.mark.parametrize("name", [
    "Nobu",
    "The Golden Dragon Palace",
    "Supercalifragilistic Diner",
    "x" * 200,
])
def test_ac99_name_text_exact(name, plan):
    assert by_id(tree(plan, restaurant_name=name), "restaurant-name").text() == name
