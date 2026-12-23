"""Black-box tests for specs/dining-room-report.md: data and `render_html` (AC-1..10, 14..16, 20..27).

The web app criteria (AC-11, 13, 17, 18, 28) are in test_report_steps_api.py; AC-12 and AC-19, 19b, 19c are in
frontend/tests/report-steps.test.tsx, and AC-19d in frontend/tests/report-page.test.ts. All data is fictional.

`ReportReview` is looked up lazily so that a missing implementation fails tests one by one instead of
breaking collection of the whole suite.
"""
import base64
import copy
import dataclasses
import datetime as dt
import hashlib
import json
import math
import re
from collections import Counter

import pytest

import review_insights
from review_insights import (
    ActionPlan, CATEGORIES, CategoryStat, DraftIssue, DraftStrength, Evidence, InputError, Issue,
    Mention, PlanDraft, Report, Review, Strength, assemble_plan, build_report, render_html,
)
from helpers import (D, Node, blockquotes, by_id, categories, page_script, parse_html, report_data,
                     scripts)

END = D(2026, 11, 30)
START = D(2026, 11, 1)


# ====================================================================== builders
def rv(rating=5, text=None, mentions=(), date=START):
    mentions = tuple(mentions)
    if text is None:
        text = " ".join(m.quote for m in mentions)
    return review_insights.ReportReview(date, rating, text, mentions)


def fc(q="cold soup", cat="Food"):
    return Mention(cat, "complaint", q)


def fp(q="great broth", cat="Food"):
    return Mention(cat, "praise", q)


def stats_for(reviews, kind):
    cats = []
    for r in reviews:
        for m in r.mentions:
            if m.kind == kind and m.category not in cats:
                cats.append(m.category)
    out = []
    for c in cats:
        hits = [r for r in reviews if any(m.kind == kind and m.category == c for m in r.mentions)]
        quote = next(m.quote for m in hits[0].mentions if m.kind == kind and m.category == c)
        out.append(CategoryStat(c, len(hits), (quote,)))
    return tuple(sorted(out, key=lambda s: -s.count))


def mk(reviews, plan=None, name="Juniper Table", start=START, end=END):
    reviews = tuple(reviews)
    n = len(reviews)
    s = sum(r.rating for r in reviews)
    return Report(
        name, start, end, n,
        sum(r.rating >= 4 for r in reviews), sum(r.rating == 3 for r in reviews),
        sum(r.rating <= 2 for r in reviews), round(s / n, 2) if n else None,
        stats_for(reviews, "praise"), stats_for(reviews, "complaint"), plan, reviews=reviews)


def issue(title="Soup arrives cold", ids=(), action="Heat the bowls. Check the pot.", tier="priority",
          severity="major", quotes=("cold soup",), count=1, category="Food"):
    return Issue(title, severity, category, action, count, tuple(quotes), tier, evidence_ids=tuple(ids))


def strength(title="Loved broth", ids=(), promote="Put it on the sign.", quotes=("great broth",),
             count=1, category="Food"):
    return Strength(title, category, promote, count, tuple(quotes), evidence_ids=tuple(ids))


def plan(priority=(), watch=(), strengths=(), summary="Mostly good.", rtype="noodle shop"):
    return ActionPlan(rtype, "detected", summary, tuple(priority), tuple(watch), tuple(strengths))


def sample(with_plan=True):
    """Six reviews, three topics, one star-only review. Evidence ids are noted per mention."""
    reviews = (
        rv(1, "The soup was cold and the wait was long.",
           [fc("soup was cold"), fc("wait was long", "Wait time")]),          # 1, 2
        rv(5, "Great broth, kind staff.", [fp("Great broth"), fp("kind staff", "Service")]),  # 3, 4
        rv(4, "", []),
        rv(2, "Cold soup again, pricey too.",
           [fc("Cold soup again"), fc("pricey too", "Price/Value")]),          # 5, 6
        rv(3, "Loud room.", [fc("Loud room", "Other")]),                       # 7
        rv(5, "Noodles were perfect.", [fp("Noodles were perfect")]),          # 8
    )
    p = None
    if with_plan:
        p = plan(
            priority=(issue("Soup arrives cold", (1, 5), quotes=("Cold soup again", "soup was cold"),
                            count=2, severity="critical"),
                      issue("Long wait", (2,), "Add a host.", quotes=("wait was long",),
                            category="Wait time")),
            watch=(issue("Loud room", (7,), "Add felt pads.", "watch", "minor", ("Loud room",),
                         category="Other"),),
            strengths=(strength("Broth", (3, 8), quotes=("Great broth", "Noodles were perfect"), count=2),
                       strength("Staff", (4,), "Name them.", ("kind staff",), category="Service")))
    return mk(reviews, p)


# ====================================================================== oracle
def topic_order(report):
    first, total = [], Counter()
    for s in report.praise + report.complaints:
        if s.category not in first:
            first.append(s.category)
        total[s.category] += s.count
    return sorted(first, key=lambda c: (c == "Other", -total[c], first.index(c)))


def expected_guests(report):
    priority = report.plan.priority if report.plan else ()
    strengths = report.plan.strengths if report.plan else ()
    order = topic_order(report)
    used = {e for it in priority for e in it.evidence_ids}
    groups, k = {}, 0
    for i, r in enumerate(report.reviews):
        for m in r.mentions:
            k += 1
            groups.setdefault((i, m.category, m.kind), []).append((k, m.quote))
    out = []
    for (i, cat, kind), ms in groups.items():
        ids = {e for e, _ in ms}
        out.append({
            "review": i, "category": cat, "kind": kind,
            "quote": next((q for e, q in ms if e in used), ms[0][1]),
            "issues": [n for n, it in enumerate(priority) if ids & set(it.evidence_ids)],
            "strengths": [n for n, it in enumerate(strengths) if ids & set(it.evidence_ids)],
        })
    out.sort(key=lambda g: (order.index(g["category"]), g["kind"] != "complaint",
                            g["issues"][0] if g["issues"] else math.inf, g["review"]))
    return out


# ====================================================================== dom helpers
def squash(s):
    return " ".join(s.split())


def has_class(n, name):
    return name in (n.attrs.get("class") or "").split()


def cls(node, name):
    return [n for n in node.walk() if has_class(n, name)]


def text_of(root, id_):
    n = by_id(root, id_)
    assert n is not None, f"missing id={id_}"
    return squash(n.text())


def visible(node):
    out = []
    for c in node.children:
        if isinstance(c, str):
            out.append(c)
        elif c.tag not in ("style", "script"):
            out.append(visible(c))
    return "".join(out)


def spaced(node):
    """Visible text with a space between elements."""
    out = []
    for c in node.children:
        if isinstance(c, str):
            out.append(c)
        elif c.tag not in ("style", "script"):
            out.append(spaced(c))
    return " ".join(out)


def checkboxes(node):
    return [n for n in node.walk() if n.tag == "input" and n.attrs.get("type") == "checkbox"]


def step_boxes(node):
    return [n for n in node.walk() if "data-step" in n.attrs]


def raw_data_text(html):
    root = parse_html(html)
    (node,) = [n for n in scripts(root) if n.attrs.get("id") == "report-data"]
    return node.text()


def style_text(html):
    return "\n".join(n.text() for n in parse_html(html).walk() if n.tag == "style")


# ====================================================================== contract: data types
def test_contract_report_review_type():
    cls_ = review_insights.ReportReview
    assert [f.name for f in dataclasses.fields(cls_)] == ["date", "rating", "text", "mentions"]
    r = cls_(START, 4, "ok", ())
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.rating = 1


@pytest.mark.parametrize("type_,name", [(Report, "reviews"), (Issue, "evidence_ids"),
                                        (Strength, "evidence_ids")])
def test_contract_new_last_field_defaults_empty_and_not_compared(type_, name):
    last = dataclasses.fields(type_)[-1]
    assert last.name == name and last.default == () and last.compare is False


def test_contract_evidence_ids_do_not_affect_equality():
    assert issue(ids=(1,)) == issue(ids=(2, 3))
    assert strength(ids=(1,)) == strength(ids=())


# ====================================================================== AC-1 / AC-2
class Ex:
    """One-at-a-time extractor."""

    def __init__(self, replies=None):
        self.replies, self.calls = replies or {}, []

    def extract(self, text):
        self.calls.append(text)
        return list(self.replies.get(text, []))


class BatchEx:
    def __init__(self, replies=None):
        self.replies, self.calls = replies or {}, []

    def extract_batch(self, texts):
        self.calls.append(list(texts))
        return [list(self.replies.get(t, [])) for t in texts]


def test_ac1_reviews_hold_every_in_period_review_in_input_order():
    replies = {"late one": [fc("late one"), fp("one", "Service")], "early one": [fp("early one")]}
    reviews = [Review(D(2026, 11, 20), 2, "late one"), Review(D(2026, 1, 1), 1, "outside"),
               Review(D(2026, 11, 25), 4, ""), Review(D(2026, 11, 5), 5, "early one")]
    rep = build_report(reviews, Ex(replies), end_date=END)
    assert len(rep.reviews) == 3 == rep.total
    assert isinstance(rep.reviews, tuple)
    assert all(isinstance(r, review_insights.ReportReview) for r in rep.reviews)
    assert [(r.date, r.rating, r.text) for r in rep.reviews] == [
        (D(2026, 11, 20), 2, "late one"), (D(2026, 11, 25), 4, ""), (D(2026, 11, 5), 5, "early one")]
    assert rep.reviews[0].mentions == (fc("late one"), fp("one", "Service"))
    assert rep.reviews[1].text == "" and rep.reviews[1].mentions == ()
    assert rep.reviews[2].mentions == (fp("early one"),)


def test_ac1_build_report_does_not_mutate_input():
    reviews = [Review(START, 2, "a")]
    before = copy.deepcopy(reviews)
    build_report(reviews, Ex({"a": [fc("a")]}), end_date=END)
    assert reviews == before


@pytest.mark.parametrize("batch", [False, True], ids=["single", "batch"])
def test_ac2_reviews_and_call_counts_same_at_any_concurrency(batch):
    replies = {f"text {i}": [fc(f"text {i}"), fp(f"{i}", "Service")] for i in range(40)}
    reviews = [Review(START, 1 + i % 5, "" if i % 7 == 0 else f"text {i}") for i in range(40)]
    written = sum(1 for r in reviews if r.text)
    results = []
    for c in (1, 4, 16):
        ex = (BatchEx if batch else Ex)(replies)
        rep = build_report(reviews, ex, end_date=END, batch_size=5, concurrency=c)
        results.append(rep.reviews)
        assert len(ex.calls) == (math.ceil(written / 5) if batch else written)
    assert results[0] == results[1] == results[2]
    assert [r.text for r in results[0]] == [r.text for r in reviews]
    assert [r.mentions for r in results[0]] == [tuple(replies.get(r.text, [])) for r in reviews]


# ====================================================================== AC-3
def test_ac3_evidence_ids_kept_after_kind_filter_in_draft_order():
    evidence = [Evidence(1, "complaint", "Food", "a"), Evidence(2, "praise", "Food", "b"),
                Evidence(3, "complaint", "Food", "c")]
    draft = PlanDraft("cafe", "s", (DraftIssue("t", "critical", "Food", "act", (3, 1, 2)),),
                      (DraftStrength("u", "Food", "p", (3, 2, 1)),))
    p = assemble_plan(draft, evidence, [0, 1, 2], [START] * 3, None)
    assert p.priority[0].evidence_ids == (3, 1)
    assert p.strengths[0].evidence_ids == (2,)


def test_ac3_watch_issues_have_evidence_ids_too():
    evidence = [Evidence(1, "complaint", "Food", "a"), Evidence(2, "complaint", "Food", "b")]
    draft = PlanDraft("cafe", "s", (DraftIssue("t", "major", "Food", "act", (2,)),), ())
    p = assemble_plan(draft, evidence, [0, 1], [START] * 2, None)
    assert p.watch[0].evidence_ids == (2,)


class Planner(BatchEx):
    """Cites, for each title, the mentions whose quote is listed for it."""

    def __init__(self, replies, issues, strengths):
        super().__init__(replies)
        self.issues, self.strength_specs = issues, strengths

    def plan(self, evidence, restaurant_type):
        def ids(quotes):
            return tuple(e.id for e in evidence if e.quote in quotes)

        return PlanDraft(
            "cafe", "sum",
            tuple(DraftIssue(t, "critical", "Food", "Fix it.", ids(q)) for t, q in self.issues),
            tuple(DraftStrength(t, "Food", "Say so.", ids(q)) for t, q in self.strength_specs))


def built():
    """A report produced by the real pipeline, with mentions split so ids span reviews."""
    replies = {
        "r0": [fc("c0a"), fc("c0b"), fp("p0")],
        "r1": [fp("p1a"), fp("p1b", "Service")],
        "r2": [fc("c2a", "Service"), fc("c2b")],
        "r3": [fc("c3")],
    }
    reviews = [Review(D(2026, 11, d), rating, t) for d, rating, t in
               ((2, 1, "r0"), (9, 5, "r1"), (3, 2, "r2"), (4, 4, ""), (20, 3, "r3"))]
    ex = Planner(replies, [("Cold", {"c0b", "c2b", "c3"}), ("Slow", {"c0a", "c2a"})],
                 [("Broth", {"p0", "p1a"}), ("Staff", {"p1b"})])
    return build_report(reviews, ex, end_date=END, planner=ex)


def test_contract_evidence_id_counts_mentions_over_reviews_in_order():
    rep = built()
    flat = [m.quote for r in rep.reviews for m in r.mentions]
    for item in rep.plan.priority + rep.plan.watch + rep.plan.strengths:
        want = {"Cold": {"c0b", "c2b", "c3"}, "Slow": {"c0a", "c2a"},
                "Broth": {"p0", "p1a"}, "Staff": {"p1b"}}[item.title]
        assert {flat[k - 1] for k in item.evidence_ids} == want, item.title


# ====================================================================== AC-4 / AC-5
def test_ac4_two_food_complaints_and_one_praise_make_two_guests():
    rep = mk([rv(2, "x", [fc("a"), fc("b"), fp("c")])])
    guests = report_data(render_html(rep))["guests"]
    assert [(g["review"], g["category"], g["kind"], g["quote"]) for g in guests] == [
        (0, "Food", "complaint", "a"), (0, "Food", "praise", "c")]


def test_ac5_quote_is_first_mention_that_supports_a_priority_issue():
    rep = mk([rv(2, "x", [fc("unused first"), fc("used second")])],
             plan(priority=(issue(ids=(2,), quotes=("used second",)),)))
    (g,) = report_data(render_html(rep))["guests"]
    assert g["quote"] == "used second" and g["issues"] == [0]


def test_ac5_first_mention_kept_when_it_supports_an_issue():
    rep = mk([rv(2, "x", [fc("first"), fc("second")])],
             plan(priority=(issue("A", ids=(2,)), issue("B", ids=(1,)))))
    (g,) = report_data(render_html(rep))["guests"]
    assert g["quote"] == "first" and g["issues"] == [0, 1]


def test_ac5_watch_issue_does_not_change_the_quote():
    rep = mk([rv(2, "x", [fc("first"), fc("second")])],
             plan(watch=(issue("W", ids=(2,), tier="watch"),)))
    (g,) = report_data(render_html(rep))["guests"]
    assert g["quote"] == "first" and g["issues"] == []


# ====================================================================== contract: guests
def test_contract_guests_match_spec_rules():
    rep = sample()
    data = report_data(render_html(rep))
    assert data["guests"] == expected_guests(rep)


def test_contract_guests_order_within_table():
    """Complaints before praise, then lowest issue index (none last), then review."""
    rep = mk([rv(2, mentions=[fc("none")]), rv(2, mentions=[fc("second")]),
              rv(5, mentions=[fp("praise")]), rv(2, mentions=[fc("first")]),
              rv(2, mentions=[fc("second too")])],
             plan(priority=(issue("A", ids=(4,)), issue("B", ids=(2, 5)))))
    guests = report_data(render_html(rep))["guests"]
    assert [g["review"] for g in guests] == [3, 1, 4, 0, 2]
    assert [g["issues"] for g in guests] == [[0], [1], [1], [], []]


def test_contract_guest_tables_in_topic_order():
    rep = sample()
    got = [g["category"] for g in report_data(render_html(rep))["guests"]]
    order = topic_order(rep)
    assert order[0] == "Food" and order[-1] == "Other"
    assert got == sorted(got, key=order.index)


def test_contract_pipeline_report_guests():
    rep = built()
    assert report_data(render_html(rep))["guests"] == expected_guests(rep)


# ====================================================================== AC-6 / AC-7
@pytest.mark.parametrize("make", [sample, built], ids=["sample", "pipeline"])
def test_ac6_distinct_reviews_among_item_guests_equal_review_count(make):
    rep = make()
    guests = report_data(render_html(rep))["guests"]
    for field, items in (("issues", rep.plan.priority), ("strengths", rep.plan.strengths)):
        assert items
        for n, item in enumerate(items):
            assert len({g["review"] for g in guests if n in g[field]}) == item.review_count, item.title


def assert_category_elements(rep):
    html = render_html(rep)
    root = parse_html(html)
    data = report_data(html)
    guests, k = data["guests"], data["per_face"]
    want = Counter((g["category"], g["kind"]) for g in guests)
    cats = categories(by_id(root, "topics"))
    assert sorted((c.attrs["data-category"], c.attrs["data-kind"]) for c in cats) == sorted(want)
    assert len(categories(root)) == len(cats)
    for c in cats:
        key = (c.attrs["data-category"], c.attrs["data-kind"])
        assert int(c.attrs["data-count"]) == want[key], key
        seats = cls(c, "seat")
        assert all(s.tag == "button" for s in seats)
        assert len(seats) == math.ceil(want[key] / k), key
        chunks = [[int(x) for x in s.attrs["data-guests"].split()] for s in seats]
        assert all(1 <= len(ch) <= k for ch in chunks), chunks
        assert [x for ch in chunks for x in ch] == [
            i for i, g in enumerate(guests) if (g["category"], g["kind"]) == key]
    return root


@pytest.mark.parametrize("make", [sample, built], ids=["sample", "pipeline"])
def test_ac7_category_count_and_seat_guests(make):
    assert_category_elements(make())


# ====================================================================== contract: topics
def test_contract_topic_elements():
    rep = sample()
    root = parse_html(render_html(rep))
    topics = cls(by_id(root, "topics"), "topic")
    assert [t.attrs["data-category"] for t in topics] == topic_order(rep)
    food = topics[0]
    assert [(c.attrs["data-kind"], c.attrs["data-category"]) for c in categories(food)] == [
        ("complaint", "Food"), ("praise", "Food")]
    for t in topics:
        assert {c.attrs["data-category"] for c in categories(t)} == {t.attrs["data-category"]}


def test_contract_price_and_other_display_names():
    rep = mk([rv(2, "q1", [fc("q1", "Price/Value")]), rv(2, "q2", [fc("q2", "Other")])])
    root = parse_html(render_html(rep))
    topics = {t.attrs["data-category"]: spaced(t) for t in cls(by_id(root, "topics"), "topic")}
    assert set(topics) == {"Price/Value", "Other"}
    assert re.search(r"\bPrice\b", topics["Price/Value"]) and "Price/Value" not in topics["Price/Value"]
    assert "Everything else" in topics["Other"] and not re.search(r"\bOther\b", topics["Other"])
    assert sorted(c.attrs["data-category"] for c in categories(root)) == ["Other", "Price/Value"]


# ====================================================================== contract: report-data
def test_contract_report_data_shape_and_values():
    rep = sample()
    html = render_html(rep)
    data = report_data(html)
    assert set(data) == {"start", "days", "total", "sum", "per_face", "steps", "id", "reviews", "guests"}
    assert (data["start"], data["days"], data["total"], data["sum"], data["per_face"]) == (
        "2026-11-01", 30, 6, 20, 1)
    assert data["steps"] == 3
    for key in ("days", "total", "sum", "per_face", "steps"):
        assert type(data[key]) is int, key
    assert data["reviews"] == [{"date": r.date.isoformat(), "rating": r.rating, "text": r.text}
                               for r in rep.reviews]
    assert all(set(g) == {"review", "category", "kind", "quote", "issues", "strengths"}
               for g in data["guests"])


def test_contract_report_data_id():
    ids = []
    for rep in (sample(), sample(), sample(False), mk([rv(5)]), mk([rv(4)])):
        ids.append(report_data(render_html(rep))["id"])
    assert all(re.fullmatch(r"[0-9a-f]{16}", i) for i in ids), ids
    assert ids[0] == ids[1]
    assert len(set(ids[1:])) == 4, ids


# ====================================================================== page rules / AC-10 / AC-16
def variants():
    return {
        "plan": sample(), "no_plan": sample(False), "empty": mk([]),
        "star_only": mk([rv(4, "")]),
        "vietnamese": mk([rv(5, "Ph\u1edf ngon", [fp("Ph\u1edf ngon")])], name="Qu\u00e1n Xanh"),
        "busy": mk([rv(5, mentions=[fp("yum")]) for _ in range(61)]),
    }


@pytest.mark.parametrize("name", ["plan", "no_plan", "empty", "star_only", "vietnamese", "busy"])
def test_contract_two_scripts_and_doctype(name):
    html = render_html(variants()[name])
    assert html.startswith("<!DOCTYPE html>")
    found = scripts(parse_html(html))
    assert len(found) == 2
    first, second = found
    assert first.attrs == {"type": "application/json", "id": "report-data"}
    assert "src" not in second.attrs and second.attrs.get("type") in (None, "text/javascript", "module")
    assert second.text().strip()


EXPECTED_DIRECTIVES = {
    "default-src": ["'none'"], "style-src": ["'unsafe-inline'"], "font-src": ["data:"],
    "img-src": ["data:"], "base-uri": ["'none'"], "form-action": ["'none'"],
}


@pytest.mark.parametrize("name", ["plan", "empty", "vietnamese"])
def test_ac10_csp_directives_and_script_hash(name):
    html = render_html(variants()[name])
    root = parse_html(html)
    nodes = list(root.walk())
    metas = [n for n in nodes if n.tag == "meta"
             and (n.attrs.get("http-equiv") or "").lower() == "content-security-policy"]
    assert len(metas) == 1
    first_code = min(i for i, n in enumerate(nodes) if n.tag in ("style", "script"))
    assert nodes.index(metas[0]) < first_code
    parts = [p.split() for p in metas[0].attrs["content"].split(";") if p.strip()]
    got = {p[0]: p[1:] for p in parts}
    assert len(got) == len(parts), "duplicate directive"
    digest = base64.b64encode(hashlib.sha256(page_script(html).encode("utf-8")).digest()).decode()
    assert got == dict(EXPECTED_DIRECTIVES, **{"script-src": [f"'sha256-{digest}'"]})


def test_ac10_page_script_identical_in_every_report():
    all_scripts = {name: page_script(render_html(r)) for name, r in variants().items()}
    assert len(set(all_scripts.values())) == 1, [n for n in all_scripts]


@pytest.mark.parametrize("name", ["plan", "no_plan", "empty", "busy"])
def test_ac10_render_is_deterministic_and_does_not_mutate(name):
    rep = variants()[name]
    before = repr(rep)
    assert render_html(rep) == render_html(rep)
    assert repr(rep) == before


def test_ac16_page_script_has_no_forbidden_calls():
    script = page_script(render_html(sample()))
    for pattern in (r"\binnerHTML\b", r"\bouterHTML\b", r"\binsertAdjacentHTML\b",
                    r"\bdocument\s*\.\s*write", r"\beval\s*\(", r"\bFunction\s*\("):
        assert not re.search(pattern, script), pattern


@pytest.mark.parametrize("name", ["plan", "no_plan", "empty", "busy"])
def test_ac16_no_inline_event_handlers(name):
    root = parse_html(render_html(variants()[name]))
    assert [(n.tag, a) for n in root.walk() for a in n.attrs if a.startswith("on")] == []


def test_contract_no_src_href_or_css_url_except_data():
    """Literal reading of "No src, href or CSS url() except data:" (fragment refs like #x count too)."""
    html = render_html(sample())
    root = parse_html(html)
    bad = [(n.tag, a, v[:60]) for n in root.walk() for a, v in n.attrs.items()
           if a in ("src", "href", "xlink:href", "srcset") and not (v or "").startswith("data:")]
    assert bad == []
    css = style_text(html) + "\n".join(n.attrs.get("style") or "" for n in root.walk())
    urls = re.findall(r"""url\(\s*["']?([^"')]*)""", css)
    assert [u[:60] for u in urls if not u.startswith("data:")] == []


# ====================================================================== AC-9 / checkboxes
def test_ac9_step_numbers_run_over_priority_issues_in_page_order():
    rep = mk([rv(1, mentions=[fc()])], plan(
        priority=(issue("A", action="One. Two."), issue("B", action="Three. Four. Five."),
                  issue("C", action="Six.")),
        watch=(issue("W", action="Seven. Eight.", tier="watch"),),
        strengths=(strength(promote="Nine. Ten."),)))
    html = render_html(rep)
    root = parse_html(html)
    assert [n.attrs["data-step"] for n in step_boxes(root)] == ["0", "1", "2", "3", "4", "5"]
    assert report_data(html)["steps"] == 6
    pri = cls(by_id(root, "priority-issues"), "issue")
    assert [[b.attrs["data-step"] for b in step_boxes(i)] for i in pri] == [
        ["0", "1"], ["2", "3", "4"], ["5"]]
    for item in pri:
        (ul,) = cls(item, "issue-action")
        assert ul.tag == "ul"
        lis = [c for c in ul.children if isinstance(c, Node)]
        assert lis and all(li.tag == "li" for li in lis)
        for li in lis:
            (label,) = [c for c in li.children if isinstance(c, Node)]
            assert label.tag == "label"
            (box,) = [n for n in label.walk() if n.tag == "input"]
            assert box.attrs.get("type") == "checkbox" and "data-step" in box.attrs
    assert [squash(li.text()) for li in cls(pri[1], "issue-action")[0].children
            if isinstance(li, Node)] == ["Three.", "Four.", "Five."]
    for section in ("watch-list", "strengths"):
        assert checkboxes(by_id(root, section)) == [] and step_boxes(by_id(root, section)) == []


# ====================================================================== required elements
def test_contract_required_elements_with_plan():
    html = render_html(sample())
    root = parse_html(html)
    assert by_id(root, "restaurant-name").text() == "Juniper Table"
    assert text_of(root, "period") == "November 1, 2026 to November 30, 2026"
    assert [t.attrs.get("datetime") for t in by_id(root, "period").walk() if t.tag == "time"] == [
        "2026-11-01", "2026-11-30"]
    assert [text_of(root, i) for i in ("avg-rating", "count-total", "count-positive",
                                       "count-neutral", "count-negative")] == ["3.33", "6", "3", "1", "2"]
    assert text_of(root, "summary-text") == "Mostly good."
    rt = by_id(root, "restaurant-type")
    assert squash(rt.text()) == "noodle shop" and rt.attrs["data-source"] == "detected"
    assert by_id(root, "no-priority-message") is None
    pri = cls(by_id(root, "priority-issues"), "issue")
    assert [(i.attrs["data-tier"], i.attrs["data-severity"], i.attrs["data-category"],
             i.attrs["data-count"]) for i in pri] == [
        ("priority", "critical", "Food", "2"), ("priority", "major", "Wait time", "1")]
    assert "Urgent" in pri[0].text() and "Important" in pri[1].text()
    assert len(cls(by_id(root, "watch-list"), "issue")) == 1
    assert len(cls(by_id(root, "strengths"), "strength")) == 2


def test_contract_empty_priority_has_message_inside_priority_issues():
    root = parse_html(render_html(mk([rv(5, mentions=[fp()])], plan(strengths=(strength(),)))))
    section = by_id(root, "priority-issues")
    assert section is not None and by_id(section, "no-priority-message") is not None
    assert step_boxes(root) == []


def test_contract_without_script_advice_and_seats_are_not_hidden():
    """Static markup must not rely on the script to reveal advice, quotes or seats."""
    root = parse_html(render_html(sample()))

    def hidden(n):
        while n is not None:
            if "hidden" in n.attrs:
                return True
            n = n.parent
        return False

    pri = cls(by_id(root, "priority-issues"), "issue")
    others = cls(by_id(root, "strengths"), "strength")
    quotes = [q for item in pri + others for q in blockquotes(item)]
    seats = cls(root, "seat")
    assert len(pri) == 2 and len(others) == 2 and len(quotes) == 6 and seats
    assert [n.tag for n in pri + others + quotes + seats if hidden(n)] == []
    assert [squash(q.text()) for q in blockquotes(pri[0])] == ["Cold soup again", "soup was cold"]


# ====================================================================== AC-14
@pytest.mark.parametrize("total,n", [(2, 1), (1, 2), (0, 1), (1, 0)])
def test_ac14_total_and_reviews_mismatch_is_input_error(total, n):
    rep = dataclasses.replace(mk([rv(5) for _ in range(n)]), total=total,
                              reviews=tuple(rv(5) for _ in range(n)))
    with pytest.raises(InputError):
        render_html(rep)


# ====================================================================== AC-15
PAYLOADS = {
    "script_breakout": "</script><script>alert(1)</script>",
    "comment": "<!--",
    "attribute": '"onmouseover=',
    "line_separator": "one\u2028two",
    "paragraph_separator": "one\u2029two",
    "entities": "a < b > c & d",
}
FIELDS = ("review", "name", "title", "step", "quote")


def hostile(field, value):
    v = {f: f"plain {f}" for f in FIELDS}
    v[field] = value
    rep = mk([rv(2, v["review"], [fc(v["quote"])])],
             plan(priority=(issue(v["title"], (1,), v["step"], quotes=(v["quote"],)),)),
             name=v["name"])
    return rep


def shape(html):
    root = parse_html(html)
    return Counter((n.tag, tuple(sorted(a for a in n.attrs))) for n in root.walk())


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("payload", list(PAYLOADS))
def test_ac15_hostile_text_adds_no_element_and_round_trips(field, payload):
    value = f"x {PAYLOADS[payload]} y"
    html = render_html(hostile(field, value))
    root = parse_html(html)
    assert len(scripts(root)) == 2
    assert shape(html) == shape(render_html(hostile(field, "x plain y")))
    raw = raw_data_text(html)
    assert [c for c in ("<", ">", "&", "\u2028", "\u2029") if c in raw] == []
    data = report_data(html)
    if field == "review":
        assert data["reviews"][0]["text"] == value
    elif field == "quote":
        assert data["guests"][0]["quote"] == value
        assert blockquotes(by_id(root, "priority-issues"))[0].text().strip() == value
    elif field == "name":
        assert by_id(root, "restaurant-name").text() == value
    elif field == "title":
        (item,) = cls(by_id(root, "priority-issues"), "issue")
        assert cls(item, "issue-title")[0].text().strip() == value
    else:
        (ul,) = cls(by_id(root, "priority-issues"), "issue-action")
        assert squash(ul.text()) == squash(value)


# ====================================================================== AC-20 / AC-21 / AC-26
@pytest.mark.parametrize("p", [None, plan()], ids=["no_plan", "plan"])
def test_ac20_no_reviews(p):
    html = render_html(mk([], p))
    root = parse_html(html)
    assert by_id(root, "empty-message") is not None
    assert text_of(root, "avg-rating") == "N/A" and text_of(root, "count-total") == "0"
    for i in ("topics", "timeline", "next-rating"):
        assert by_id(root, i) is None, i
    data = report_data(html)
    assert (data["total"], data["sum"], data["steps"], data["reviews"], data["guests"]) == (0, 0, 0, [], [])


def test_ac21_no_plan_has_topics_but_no_advice():
    html = render_html(sample(False))
    root = parse_html(html)
    assert cls(by_id(root, "topics"), "topic")
    for i in ("summary-text", "priority-issues", "watch-list", "strengths", "restaurant-type",
              "no-priority-message"):
        assert by_id(root, i) is None, i
    assert step_boxes(root) == []
    data = report_data(html)
    assert data["steps"] == 0
    assert data["guests"] and all(g["issues"] == [] and g["strengths"] == [] for g in data["guests"])


def test_ac26_all_star_only():
    html = render_html(mk([rv(5, ""), rv(4, ""), rv(2, "")]))
    root = parse_html(html)
    assert by_id(root, "topics") is None
    assert text_of(root, "seat-note").startswith("0 of 3 reviewers have a seat.")
    assert text_of(root, "avg-rating") == "3.67"
    assert by_id(root, "empty-message") is None and by_id(root, "timeline") is not None


def test_contract_seat_note_counts_distinct_reviews():
    rep = mk([rv(2, mentions=[fc("a"), fp("b", "Service")]), rv(5, ""),
              rv(4, "nothing on topic"), rv(5, mentions=[fp("c")])])
    note = text_of(parse_html(render_html(rep)), "seat-note")
    lead = "2 of 4 reviewers have a seat."
    assert note.startswith(lead), note
    rest = note[len(lead):]
    assert "star" in rest.lower(), "expected the sentence about the reviews without a seat"


# ====================================================================== AC-22
def row_report(*rows):
    """rows: (category, kind, count). One review per mention."""
    return mk([rv(5 if kind == "praise" else 1, "t", [Mention(cat, kind, "q")])
               for cat, kind, count in rows for _ in range(count)])


@pytest.mark.parametrize("count,per_face,faces", [
    (59, 1, 59), (60, 1, 60), (61, 2, 31), (120, 2, 60), (121, 3, 41)])
def test_ac22_faces_per_row(count, per_face, faces):
    rep = row_report(("Food", "praise", count))
    root = assert_category_elements(rep)
    assert report_data(render_html(rep))["per_face"] == per_face
    assert len(cls(root, "seat")) == faces
    (c,) = categories(root)
    assert c.attrs["data-count"] == str(count)
    note = by_id(root, "scale-note")
    if per_face == 1:
        assert note is None
    else:
        assert squash(note.text()) == f"Each face is up to {per_face} guests."


def test_ac22_same_per_face_for_every_row():
    rep = row_report(("Food", "praise", 121), ("Food", "complaint", 4), ("Service", "praise", 1))
    root = assert_category_elements(rep)
    assert report_data(render_html(rep))["per_face"] == 3
    got = {(c.attrs["data-category"], c.attrs["data-kind"]): (c.attrs["data-count"], len(cls(c, "seat")))
           for c in categories(root)}
    assert got == {("Food", "praise"): ("121", 41), ("Food", "complaint"): ("4", 2),
                   ("Service", "praise"): ("1", 1)}


def test_ac22_limit_is_per_row_not_per_topic():
    rep = row_report(("Food", "praise", 60), ("Food", "complaint", 60))
    assert report_data(render_html(rep))["per_face"] == 1


# ====================================================================== AC-8 / AC-23 / AC-24
def ratings_report(total_sum, n):
    base, extra = divmod(total_sum, n)
    return mk([rv(base + (i < extra), "") for i in range(n)])


def next_rating(s, n):
    root = parse_html(render_html(ratings_report(s, n)))
    node = by_id(root, "next-rating")
    if node is None:
        return root, None
    return root, (node.attrs["data-target"], node.attrs["data-guests"], node)


def assert_next(s, n, target, guests):
    _, got = next_rating(s, n)
    assert got is not None, "next-rating missing"
    assert got[:2] == (target, str(guests))
    noun = "happy guest" if guests == 1 else "happy guests"
    want = f"{guests} {noun} would bring this report\u2019s average to {target}".replace("\u2019", "'")
    assert want in squash(visible(got[2])), squash(visible(got[2]))
    return got[2]


@pytest.mark.parametrize("s,n,target,guests", [
    (586, 150, "4.0", 14),
    (9, 2, "4.6", 1),
    (4, 1, "4.1", 1),
    (8, 2, "4.1", 1),       # average exactly on a tenth moves to the next one
    (1, 1, "1.1", 1),
])
def test_ac8_next_rating(s, n, target, guests):
    assert_next(s, n, target, guests)


@pytest.mark.parametrize("s,n", [(s, n) for n in (1, 2, 3, 7, 10) for s in range(n, 5 * n + 1, 3)])
def test_ac8_next_rating_formula(s, n):
    t = (10 * s) // n + 1
    _, got = next_rating(s, n)
    if t >= 50:
        assert got is None
    else:
        need = -(-(t * n - 10 * s) // (50 - t))
        assert got[:2] == (f"{t // 10}.{t % 10}", str(need))


def test_ac23_average_4_89_targets_4_9():
    assert_next(489, 100, "4.9", 10)


@pytest.mark.parametrize("s,n", [(490, 100), (495, 100), (500, 100), (5, 1)])
def test_ac23_no_next_rating_from_4_90(s, n):
    _, got = next_rating(s, n)
    assert got is None


@pytest.mark.parametrize("s,n,guests", [(488, 100, 20), (532, 109, 21), (1020, 209, 41)])
def test_ac24_guest_numbers_around_the_chair_limit(s, n, guests):
    assert_next(s, n, "4.9", guests)


@pytest.mark.parametrize("s,n,guests,per_chair", [(532, 109, 21, 2), (1020, 209, 41, 3)])
def test_ac24_line_says_guests_per_chair_over_20(s, n, guests, per_chair):
    # The wording and chair markup are not contracted: only the word "chair" and the number.
    node = assert_next(s, n, "4.9", guests)
    text = squash(visible(node))
    assert re.search(r"chair", text, re.I), text
    assert re.search(rf"(?<![\d.]){per_chair}(?![\d.])", text), text


# ====================================================================== AC-23 / Clarification 2
@pytest.mark.parametrize("s,n,shown,target,guests", [
    (1468, 300, "4.89", "4.9", 20),     # 4.8933 is shown below the target
    (1469, 300, "4.90", None, None),    # 4.8967 is shown as 4.90, so the target would be 5.0
    (1198, 300, "3.99", "4.0", 2),      # 3.9933
    (1199, 300, "4.00", "4.1", 35),     # 3.9967 is shown as 4.00
    (11984, 3000, "3.99", "4.0", 16),   # 3.99467, just under the rounding boundary
    (11986, 3000, "4.00", "4.1", 349),  # 3.99533, just over it
])
def test_ac23_target_is_above_the_displayed_average(s, n, shown, target, guests):
    root, got = next_rating(s, n)
    assert text_of(root, "avg-rating") == shown
    if target is None:
        assert got is None
    else:
        assert_next(s, n, target, guests)


# ====================================================================== AC-24 chairs
@pytest.mark.parametrize("s,n,guests,chairs", [
    (44, 9, 1, [1]),
    (493, 101, 19, [1] * 19),
    (488, 100, 20, [1] * 20),
    (532, 109, 21, [2] * 10 + [1]),
    (535, 110, 40, [2] * 20),
    (1020, 209, 41, [3] * 13 + [2]),
    (4414, 909, 401, [21] * 19 + [2]),
], ids=["n1", "n19", "n20", "n21", "n40", "n41", "n401"])
def test_ac24_chairs_add_up_to_exactly_n(s, n, guests, chairs):
    node = assert_next(s, n, "4.9", guests)
    found = cls(node, "chair")
    assert [c.attrs.get("data-guests") for c in found] == [str(g) for g in chairs]
    assert sum(int(c.attrs["data-guests"]) for c in found) == guests
    root, _ = next_rating(s, n)
    assert len(cls(root, "chair")) == len(chairs), "chairs outside next-rating"


# ====================================================================== AC-25 bars
def bar_days(days):
    return 1 if days <= 31 else 7 if days <= 182 else math.ceil(days / 26)


def bars(html):
    root = parse_html(html)
    found = cls(by_id(root, "timeline"), "bin")
    assert len(cls(root, "bin")) == len(found), "bars outside the timeline"
    return [(int(b.attrs["data-low"]), int(b.attrs["data-high"])) for b in found]


def period_report(days, dated_ratings):
    """dated_ratings: (day offset, rating), in the order given."""
    return mk([rv(rating, "", date=START + dt.timedelta(days=d)) for d, rating in dated_ratings],
              start=START, end=START + dt.timedelta(days=days - 1))


@pytest.mark.parametrize("days,count", [(1, 1), (31, 31), (32, 5), (182, 26), (183, 23), (3650, 26)])
def test_ac25_bar_count_and_each_bar_counts_its_own_days(days, count):
    size = bar_days(days)
    dated, want = [], []
    for i in range(count):
        first = i * size
        last = min(first + size, days) - 1
        low, high = i % 3 + 1, i % 4 + 1
        # low ratings on the bar's first day, high ratings on its last day
        dated += [(first, 1 + i % 3)] * low + [(last, 4 + i % 2)] * high
        want.append((low, high))
    rep = period_report(days, dated[::-1])  # input order must not matter
    got = bars(render_html(rep))
    assert len(got) == count
    assert got == want
    assert sum(a + b for a, b in got) == rep.total


@pytest.mark.parametrize("days,size", [(31, 1), (32, 7), (182, 7), (183, 8), (3650, 141)])
def test_ac25_first_day_last_day_and_the_day_after(days, size):
    # first and last day of the second bar, then the day after it
    rep = period_report(days, [(size, 5), (2 * size - 1, 2), (2 * size, 1)])
    got = bars(render_html(rep))
    want = [(0, 0)] * len(got)
    for day, low, high in ((size, 0, 1), (2 * size - 1, 1, 0), (2 * size, 1, 0)):
        a, b = want[day // size]
        want[day // size] = (a + low, b + high)
    assert got == want
    assert got[0] == (0, 0) and got[2] == (1, 0)


@pytest.mark.parametrize("rating,bar", [(1, (1, 0)), (2, (1, 0)), (3, (1, 0)), (4, (0, 1)), (5, (0, 1))])
def test_ac25_three_stars_is_low_and_four_is_high(rating, bar):
    assert bars(render_html(period_report(1, [(0, rating)]))) == [bar]


@pytest.mark.parametrize("days", [1, 31, 32, 182, 183, 3650])
def test_ac25_period_length_and_timeline(days):
    end = START + dt.timedelta(days=days - 1)
    rep = mk([rv(5, "", date=START), rv(1, "", date=end)], start=START, end=end)
    html = render_html(rep)
    root = parse_html(html)
    data = report_data(html)
    assert (data["days"], data["start"]) == (days, "2026-11-01")
    assert [r["date"] for r in data["reviews"]] == [START.isoformat(), end.isoformat()]
    timeline = by_id(root, "timeline")
    assert timeline is not None
    buttons = [squash(n.text()) for n in timeline.walk() if n.tag == "button"]
    assert "Replay the reviews" in buttons, buttons


# ====================================================================== AC-27 and size
def test_ac27_english_report_has_two_font_faces():
    css = style_text(render_html(sample()))
    assert len(re.findall(r"@font-face\s*\{", css)) == 2
    assert "Fraunces" in css and "Hanken" in css
    assert "Bricolage" not in css and "Literata" not in css


def test_ac27_vietnamese_review_text_adds_faces():
    rep = mk([rv(5, "The Ph\u1edf was lovely", [])])
    assert len(re.findall(r"@font-face\s*\{", style_text(render_html(rep)))) > 2


def test_contract_size_of_a_sample_sized_report():
    """The noodle shop sample is not readable by the tester: 150 reviews, 91 written, stand in for it.
    The review data itself is left out of the count."""
    cats = ["Food", "Service", "Wait time", "Price/Value", "Atmosphere"]
    reviews = []
    for i in range(150):
        if i < 91:
            m = [Mention(cats[i % 5], "complaint" if i % 3 == 0 else "praise", f"remark {i}")]
            reviews.append(rv(2 if i % 3 == 0 else 5, f"A short remark number {i}.", m))
        else:
            reviews.append(rv(4, ""))
    p = plan(priority=[issue(f"Issue {i}", (i * 3 + 1,), "Do this. Then that. Then check.")
                       for i in range(6)],
             watch=[issue(f"Watch {i}", tier="watch") for i in range(5)],
             strengths=[strength(f"Strength {i}") for i in range(6)])
    html = render_html(mk(reviews, p, name="Sample Noodle Shop"))
    assert len(html.encode("utf-8")) - len(raw_data_text(html).encode("utf-8")) < 260_000
