"""Amendment 3: action plan (AC-60 .. AC-77)."""
import datetime as dt
import json
import sys
import types

import pytest

import review_insights
from review_insights import (
    CATEGORIES, ClaudeExtractor, ExtractionError, InputError, Mention, build_report, main,
    render_html,
)
from review_insights import extractor as extractor_mod
from helpers import D, M, R, FakeExtractor, blockquotes, by_id, categories, make_report, parse_html

from review_insights import (  # noqa: E402
    ActionPlan, DraftIssue, DraftStrength, Evidence, Issue, PlanDraft, Strength, assemble_plan,
    parse_plan_response,
)

END = D(2026, 11, 30)
H = "date,rating,text\n"
NOT_ENOUGH = "Not enough review text to make recommendations."


# ---------------------------------------------------------------- helpers
def plan_json(**over):
    obj = {"restaurant_type": "sushi restaurant", "summary": "Fish quality is the issue.",
           "issues": [{"title": "Fish not fresh", "severity": "critical", "category": "Food",
                       "action": "Check delivery temps", "evidence_ids": [1, 2]}],
           "strengths": [{"title": "Friendly staff", "category": "Service",
                          "promote": "Mention staff on the menu", "evidence_ids": [3]}]}
    obj.update(over)
    return json.dumps(obj)


def issue_obj(**over):
    o = {"title": "T", "severity": "major", "category": "Food", "action": "A", "evidence_ids": [1]}
    o.update(over)
    return o


def strength_obj(**over):
    o = {"title": "S", "category": "Food", "promote": "P", "evidence_ids": [1]}
    o.update(over)
    return o


def parse_issues(*issues, n=3):
    return parse_plan_response(plan_json(issues=list(issues), strengths=[]), n).issues


def parse_strengths(*ss, n=3):
    return parse_plan_response(plan_json(issues=[], strengths=list(ss)), n).strengths


class World:
    """Builds evidence/review_of/date_of for assemble_plan tests."""

    def __init__(self):
        self.evidence, self.review_of, self.date_of = [], [], []
        self._next_review = 0

    def add(self, kind, quote=None, review=None, date=None, category="Food"):
        if review is None:
            review = self._next_review
            self._next_review += 1
        else:
            self._next_review = max(self._next_review, review + 1)
        eid = len(self.evidence) + 1
        self.evidence.append(Evidence(eid, kind, category, quote or f"q{eid}"))
        self.review_of.append(review)
        self.date_of.append(date or D(2026, 11, 1))
        return eid

    def many(self, kind, count, **kw):
        return tuple(self.add(kind, **kw) for _ in range(count))

    def assemble(self, draft, rtype=None):
        return assemble_plan(draft, self.evidence, self.review_of, self.date_of, rtype)


def draft(issues=(), strengths=(), rtype="cafe", summary="sum"):
    return PlanDraft(rtype, summary, tuple(issues), tuple(strengths))


def DI(title, severity, ids, category="Food", action="do it"):
    return DraftIssue(title, severity, category, action, tuple(ids))


def DS(title, ids, category="Food", promote="promote it"):
    return DraftStrength(title, category, promote, tuple(ids))


def issues_world(specs):
    """specs: list of (title, severity, count). Each issue gets `count` distinct complaint reviews."""
    w = World()
    issues = [DI(t, s, w.many("complaint", c)) for t, s, c in specs]
    return w, draft(issues)


def titles(items):
    return [i.title for i in items]


# ---------------------------------------------------------------- fake SDK
class FakeSDK:
    def __init__(self, reply="{}", raises=None, stop_reason=None, reply_fn=None):
        self.reply, self.raises, self.stop_reason, self.reply_fn = reply, raises, stop_reason, reply_fn
        self.create_calls = []
        outer = self

        class Anthropic:
            def __init__(self, api_key=None, **kw):
                self.messages = self

            def create(self, **kwargs):
                outer.create_calls.append(kwargs)
                if outer.raises:
                    raise outer.raises
                reply = outer.reply_fn(kwargs) if outer.reply_fn else outer.reply
                blk = types.SimpleNamespace(type="text", text=reply)
                resp = types.SimpleNamespace(content=[blk])
                if outer.stop_reason is not None:
                    resp.stop_reason = outer.stop_reason
                return resp

        self.module = types.ModuleType("anthropic")
        self.module.Anthropic = Anthropic


@pytest.fixture
def sdk(monkeypatch):
    def make(**kw):
        f = FakeSDK(**kw)
        monkeypatch.setitem(sys.modules, "anthropic", f.module)
        return f
    return make


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from _strings(v)
    elif hasattr(o, "__dict__"):
        yield from _strings(vars(o))


def prompt_of(call):
    kw = {k: v for k, v in call.items() if k in ("messages", "system")}
    return "\n".join(_strings(kw))


EVIDENCE = [Evidence(1, "complaint", "Food", "the tuna smelled off"),
            Evidence(2, "praise", "Service", "waiter was lovely"),
            Evidence(3, "complaint", "Wait time", "waited forty minutes")]


# ================================================================ AC-60 .. AC-62 parse_plan_response
def test_ac60_valid_object_returns_plandraft():
    d = parse_plan_response(plan_json(), 3)
    assert isinstance(d, PlanDraft)
    assert d.restaurant_type == "sushi restaurant"
    assert d.summary == "Fish quality is the issue."
    assert d.issues == (DraftIssue("Fish not fresh", "critical", "Food", "Check delivery temps", (1, 2)),)
    assert d.strengths == (DraftStrength("Friendly staff", "Service", "Mention staff on the menu", (3,)),)


@pytest.mark.parametrize("fence", ["```\n{}\n```", "```json\n{}\n```", "  \n```json\n{}\n```\n  "])
def test_ac60_fenced_reply(fence):
    d = parse_plan_response(fence.replace("{}", plan_json()), 3)
    assert d.summary == "Fish quality is the issue."
    assert len(d.issues) == 1


def test_ac60_surrounding_whitespace():
    assert parse_plan_response("\n  " + plan_json() + "  \n", 3).restaurant_type == "sushi restaurant"


def test_ac60_empty_lists_ok():
    d = parse_plan_response(plan_json(issues=[], strengths=[]), 1)
    assert d.issues == () and d.strengths == ()


def test_ac60_returned_tuples():
    d = parse_plan_response(plan_json(), 3)
    assert isinstance(d.issues, tuple) and isinstance(d.strengths, tuple)
    assert isinstance(d.issues[0].evidence_ids, tuple)


@pytest.mark.parametrize("raw", [
    "not json", "", "[]", '"str"', "42", "null",
    json.dumps({"restaurant_type": "x", "issues": [], "strengths": []}),           # no summary
    json.dumps({"summary": "s", "issues": [], "strengths": []}),                    # no type
    json.dumps({"restaurant_type": "x", "summary": 5, "issues": [], "strengths": []}),
    json.dumps({"restaurant_type": 5, "summary": "s", "issues": [], "strengths": []}),
    json.dumps({"restaurant_type": "x", "summary": "s", "strengths": []}),          # no issues
    json.dumps({"restaurant_type": "x", "summary": "s", "issues": {}, "strengths": []}),
    json.dumps({"restaurant_type": "x", "summary": "s", "issues": "no", "strengths": []}),
    json.dumps({"restaurant_type": "x", "summary": "s", "issues": []}),             # no strengths
    json.dumps({"restaurant_type": "x", "summary": "s", "issues": [], "strengths": None}),
    json.dumps({"restaurant_type": "x", "summary": "s", "issues": [], "strengths": {"a": 1}}),
])
def test_ac61_extraction_errors(raw):
    with pytest.raises(ExtractionError):
        parse_plan_response(raw, 3)


def test_ac61_missing_summary_explicit():
    with pytest.raises(ExtractionError):
        parse_plan_response('{"restaurant_type":"x","issues":[],"strengths":[]}', 2)


def test_ac61_issues_not_a_list_explicit():
    with pytest.raises(ExtractionError):
        parse_plan_response('{"restaurant_type":"x","summary":"s","issues":"oops","strengths":[]}', 2)


def test_ac62_drop_unknown_severity():
    assert parse_issues(issue_obj(severity="urgent")) == ()


@pytest.mark.parametrize("sev", ["Critical", "MAJOR", "", None, 1, "high"])
def test_ac62_drop_inexact_severity(sev):
    assert parse_issues(issue_obj(severity=sev)) == ()


@pytest.mark.parametrize("sev", ["critical", "major", "minor"])
def test_ac62_keep_valid_severity(sev):
    out = parse_issues(issue_obj(severity=sev))
    assert [i.severity for i in out] == [sev]


@pytest.mark.parametrize("field", ["title", "action"])
@pytest.mark.parametrize("val", ["", "   ", None, 5, ["x"]])
def test_ac62_drop_issue_bad_title_or_action(field, val):
    assert parse_issues(issue_obj(**{field: val})) == ()


@pytest.mark.parametrize("field", ["title", "action"])
def test_ac62_drop_issue_missing_title_or_action(field):
    o = issue_obj()
    del o[field]
    assert parse_issues(o) == ()


def test_ac62_drop_non_object_issue():
    out = parse_issues("str", 5, None, ["x"], issue_obj(title="ok"))
    assert titles(out) == ["ok"]


@pytest.mark.parametrize("ids", [[0], [4], ["2"], [True], [0, 4, "2", True, 1.0, None], [], [False]])
def test_ac62_drop_issue_without_valid_ids(ids):
    assert parse_issues(issue_obj(evidence_ids=ids), n=3) == ()


def test_ac62_drop_issue_missing_or_nonlist_ids():
    o = issue_obj()
    del o["evidence_ids"]
    assert parse_issues(o, issue_obj(evidence_ids=2)) == ()


def test_ac62_invalid_ids_removed_valid_kept():
    out = parse_issues(issue_obj(evidence_ids=[0, 2, 4, "1", True, 3]), n=3)
    assert out[0].evidence_ids == (2, 3)


def test_ac62_id_boundaries():
    out = parse_issues(issue_obj(evidence_ids=[1, 3]), n=3)
    assert out[0].evidence_ids == (1, 3)
    assert parse_issues(issue_obj(evidence_ids=[3]), n=2) == ()
    assert parse_issues(issue_obj(evidence_ids=[-1]), n=2) == ()


def test_ac62_duplicate_ids_keep_first():
    out = parse_issues(issue_obj(evidence_ids=[2, 1, 2, 3, 1]), n=3)
    assert out[0].evidence_ids == (2, 1, 3)


def test_ac62_strength_duplicate_ids_keep_first():
    out = parse_strengths(strength_obj(evidence_ids=[3, 3, 1, 3]), n=3)
    assert out[0].evidence_ids == (3, 1)


def test_ac62_unknown_category_to_other():
    out = parse_issues(issue_obj(category="Parking"))
    assert out[0].category == "Other"
    assert parse_strengths(strength_obj(category="Parking"))[0].category == "Other"


def test_ac62_missing_or_nonstring_category_to_other():
    o = issue_obj()
    del o["category"]
    assert parse_issues(o)[0].category == "Other"
    assert parse_issues(issue_obj(category=5))[0].category == "Other"
    s = strength_obj()
    del s["category"]
    assert parse_strengths(s)[0].category == "Other"


@pytest.mark.parametrize("cat", CATEGORIES)
def test_ac62_known_category_kept(cat):
    assert parse_issues(issue_obj(category=cat))[0].category == cat
    assert parse_strengths(strength_obj(category=cat))[0].category == cat


def test_ac62_category_exact_match_only():
    assert parse_issues(issue_obj(category="food"))[0].category == "Other"


def test_ac62_drop_strength_empty_promote():
    assert parse_strengths(strength_obj(promote="")) == ()
    assert parse_strengths(strength_obj(promote="  ")) == ()


@pytest.mark.parametrize("field", ["title", "promote"])
@pytest.mark.parametrize("val", ["", None, 7, []])
def test_ac62_drop_strength_bad_fields(field, val):
    assert parse_strengths(strength_obj(**{field: val})) == ()


@pytest.mark.parametrize("field", ["title", "promote"])
def test_ac62_drop_strength_missing_fields(field):
    s = strength_obj()
    del s[field]
    assert parse_strengths(s) == ()


@pytest.mark.parametrize("ids", [[0], [4], ["2"], [True], []])
def test_ac62_drop_strength_without_valid_ids(ids):
    assert parse_strengths(strength_obj(evidence_ids=ids), n=3) == ()


def test_ac62_drop_non_object_strength():
    out = parse_strengths(3, "x", strength_obj(title="ok"))
    assert [s.title for s in out] == ["ok"]


def test_ac62_strings_stripped():
    raw = plan_json(restaurant_type="  cafe  ", summary="\n sum \t",
                    issues=[issue_obj(title="  T ", action=" A  ")],
                    strengths=[strength_obj(title=" S ", promote="  P ")])
    d = parse_plan_response(raw, 3)
    assert d.restaurant_type == "cafe" and d.summary == "sum"
    assert d.issues[0].title == "T" and d.issues[0].action == "A"
    assert d.strengths[0].title == "S" and d.strengths[0].promote == "P"


def test_ac62_empty_type_and_summary_allowed():
    d = parse_plan_response(plan_json(restaurant_type="", summary=""), 3)
    assert d.restaurant_type == "" and d.summary == ""


def test_ac62_order_preserved():
    issues = [issue_obj(title=f"i{k}", severity=s) for k, s in enumerate(["minor", "critical", "major"])]
    strengths = [strength_obj(title=f"s{k}") for k in range(3)]
    d = parse_plan_response(plan_json(issues=issues, strengths=strengths), 3)
    assert titles(d.issues) == ["i0", "i1", "i2"]
    assert [s.title for s in d.strengths] == ["s0", "s1", "s2"]


def test_ac62_dropped_items_do_not_disturb_order():
    issues = [issue_obj(title="a"), issue_obj(title="bad", severity="urgent"), issue_obj(title="c")]
    assert titles(parse_issues(*issues)) == ["a", "c"]


# ================================================================ AC-63 ClaudeExtractor.plan
def test_ac63_constants():
    assert extractor_mod.MAX_TOKENS_PLAN == 16000


def test_ac63_exports():
    for name in ["Evidence", "DraftIssue", "DraftStrength", "PlanDraft", "Issue", "Strength",
                 "ActionPlan", "parse_plan_response", "assemble_plan"]:
        assert hasattr(review_insights, name), name


def test_ac63_plan_returns_parsed_draft_and_one_call(sdk):
    f = sdk(reply=plan_json())
    d = ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, None)
    assert len(f.create_calls) == 1
    assert d == parse_plan_response(plan_json(), 3)


def test_ac63_fenced_reply(sdk):
    sdk(reply="```json\n" + plan_json() + "\n```")
    assert ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, None).summary == "Fish quality is the issue."


def test_ac63_max_tokens_and_model(sdk):
    f = sdk(reply=plan_json())
    ClaudeExtractor(api_key="sk-test", model="my-model").plan(EVIDENCE, None)
    assert f.create_calls[0]["max_tokens"] == 16000
    assert f.create_calls[0]["model"] == "my-model"


def test_ac63_prompt_contents(sdk):
    f = sdk(reply=plan_json())
    ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, None)
    p = prompt_of(f.create_calls[0])
    for e in EVIDENCE:
        assert e.quote in p
    for i in ("1", "2", "3"):
        assert i in p
    for w in ("critical", "major", "minor", "praise", "complaint"):
        assert w in p
    for c in CATEGORIES:
        assert c in p


def test_ac63_prompt_each_quote_next_to_distinct_ids(sdk):
    ev = [Evidence(i, "complaint", "Food", f"UNIQUEQUOTE{i:03d}") for i in range(1, 13)]
    f = sdk(reply=plan_json())
    ClaudeExtractor(api_key="sk-test").plan(ev, None)
    p = prompt_of(f.create_calls[0])
    for e in ev:
        assert e.quote in p
        assert str(e.id) in p


def test_ac63_prompt_includes_given_type(sdk):
    f = sdk(reply=plan_json())
    ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, "sushi restaurant")
    assert "sushi restaurant" in prompt_of(f.create_calls[0])


def test_ac63_prompt_given_type_exact_text_only_when_given(sdk):
    f = sdk(reply=plan_json())
    ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, None)
    ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, "zzq-unique-type")
    assert "zzq-unique-type" not in prompt_of(f.create_calls[0])
    assert "zzq-unique-type" in prompt_of(f.create_calls[1])


def test_ac63_cut_off(sdk):
    sdk(reply=plan_json(), stop_reason="max_tokens")
    with pytest.raises(ExtractionError) as ei:
        ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, None)
    assert "cut off" in str(ei.value).lower()


def test_ac63_other_stop_reason_parsed(sdk):
    sdk(reply=plan_json(), stop_reason="end_turn")
    assert ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, None).restaurant_type == "sushi restaurant"


def test_ac63_sdk_error_wrapped(sdk):
    sdk(raises=RuntimeError("boom"))
    with pytest.raises(ExtractionError):
        ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, None)


def test_ac63_unparseable_reply(sdk):
    sdk(reply="not json")
    with pytest.raises(ExtractionError):
        ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, None)


@pytest.mark.parametrize("rtype", [None, "sushi restaurant"])
def test_ac63_empty_evidence_input_error_no_call(sdk, rtype):
    f = sdk(reply=plan_json())
    with pytest.raises(InputError):
        ClaudeExtractor(api_key="sk-test").plan([], rtype)
    assert f.create_calls == []


def test_ac63_ids_beyond_len_dropped_via_plan(sdk):
    sdk(reply=plan_json(issues=[issue_obj(evidence_ids=[1, 9])], strengths=[]))
    d = ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, None)
    assert d.issues[0].evidence_ids == (1,)


# ================================================================ AC-64 .. AC-70 assemble_plan
def test_ac64_single_critical_is_priority():
    w = World()
    ids = w.many("complaint", 1)
    plan = w.assemble(draft([DI("Raw fish", "critical", ids)]))
    assert isinstance(plan, ActionPlan)
    assert len(plan.priority) == 1 and plan.watch == ()
    iss = plan.priority[0]
    assert isinstance(iss, Issue)
    assert iss.tier == "priority" and iss.review_count == 1 and iss.severity == "critical"
    assert iss.title == "Raw fish" and iss.category == "Food" and iss.action == "do it"


def test_ac65_major_two_reviews_priority_one_review_watch():
    w = World()
    a = w.many("complaint", 2)
    b = w.many("complaint", 1)
    plan = w.assemble(draft([DI("A", "major", a), DI("B", "major", b)]))
    assert titles(plan.priority) == ["A"] and plan.priority[0].review_count == 2
    assert plan.priority[0].tier == "priority"
    assert titles(plan.watch) == ["B"] and plan.watch[0].tier == "watch"
    assert plan.watch[0].review_count == 1


def test_ac65_minor_alone_one_review_watch():
    w, d = issues_world([("m", "minor", 1)])
    plan = w.assemble(d)
    assert plan.priority == () and titles(plan.watch) == ["m"]


def test_ac66_minor_fill_after_critical_and_majors():
    w, d = issues_world([("crit", "critical", 1), ("maj1", "major", 2), ("maj2", "major", 3),
                         ("min4", "minor", 4), ("min3", "minor", 3), ("min2", "minor", 2),
                         ("min1", "minor", 1)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["crit", "maj2", "maj1", "min4", "min3"] or \
        titles(plan.priority) == ["crit", "maj1", "maj2", "min4", "min3"]
    # sort: major by count desc -> maj2 (3) before maj1 (2)
    assert titles(plan.priority) == ["crit", "maj2", "maj1", "min4", "min3"]
    assert titles(plan.watch) == ["min2", "min1"]
    assert all(i.tier == "priority" for i in plan.priority)
    assert all(i.tier == "watch" for i in plan.watch)


def test_ac66_five_or_more_critical_major_no_minor_in_priority():
    w, d = issues_world([("c1", "critical", 1), ("c2", "critical", 1), ("m1", "major", 2),
                         ("m2", "major", 2), ("m3", "major", 2), ("min", "minor", 5)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["c1", "c2", "m1", "m2", "m3"]
    assert titles(plan.watch) == ["min"]


def test_ac66_more_than_five_critical_major_all_kept_no_limit():
    w, d = issues_world([(f"c{i}", "critical", 1) for i in range(4)]
                        + [(f"m{i}", "major", 2) for i in range(4)] + [("min", "minor", 9)])
    plan = w.assemble(d)
    assert len(plan.priority) == 8
    assert all(i.severity != "minor" for i in plan.priority)
    assert titles(plan.watch) == ["min"]


def test_ac66_four_critical_major_adds_exactly_one_minor():
    w, d = issues_world([("c1", "critical", 1), ("c2", "critical", 1), ("m1", "major", 2),
                         ("m2", "major", 2), ("n3", "minor", 3), ("n2", "minor", 2)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["c1", "c2", "m1", "m2", "n3"]
    assert titles(plan.watch) == ["n2"]


def test_ac66_zero_critical_major_minors_fill_up_to_five():
    w, d = issues_world([("a", "minor", 3), ("b", "minor", 2), ("c", "minor", 2),
                         ("d", "minor", 1), ("e", "minor", 1), ("f", "minor", 1)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["a", "b", "c"]
    assert titles(plan.watch) == ["d", "e", "f"]


def test_ac66_many_minors_cap_at_five():
    w, d = issues_world([(f"n{c}", "minor", c) for c in (7, 6, 5, 4, 3, 2)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["n7", "n6", "n5", "n4", "n3"]
    assert titles(plan.watch) == ["n2"]


def test_ac66_minor_count_one_never_fills():
    w, d = issues_world([("c", "critical", 1), ("n1", "minor", 1)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["c"] and titles(plan.watch) == ["n1"]


def test_ac66_watch_contains_major_count1_and_unadded_minors_sorted():
    w, d = issues_world([("min1", "minor", 1), ("maj1", "major", 1), ("min2", "minor", 2),
                         ("crit", "critical", 1)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["crit", "min2"]
    assert titles(plan.watch) == ["maj1", "min1"]


def test_ac67_issue_citing_only_praise_dropped():
    w = World()
    p = w.many("praise", 2)
    c = w.many("complaint", 1)
    plan = w.assemble(draft([DI("only praise", "critical", p), DI("real", "major", c)]))
    assert titles(plan.priority) + titles(plan.watch) == ["real"]


def test_ac67_strength_citing_only_complaints_dropped():
    w = World()
    c = w.many("complaint", 2)
    p = w.many("praise", 1)
    plan = w.assemble(draft(strengths=[DS("bad", c), DS("good", p)]))
    assert [s.title for s in plan.strengths] == ["good"]
    assert isinstance(plan.strengths[0], Strength)


def test_ac67_mixed_issue_keeps_only_complaints():
    w = World()
    c1 = w.add("complaint", "c-one")
    p1 = w.add("praise", "p-one")
    c2 = w.add("complaint", "c-two")
    plan = w.assemble(draft([DI("mixed", "major", [c1, p1, c2])]))
    iss = plan.priority[0]
    assert iss.review_count == 2
    assert "p-one" not in iss.quotes and set(iss.quotes) == {"c-one", "c-two"}


def test_ac67_mixed_strength_keeps_only_praise():
    w = World()
    p1 = w.add("praise", "p-one")
    c1 = w.add("complaint", "c-one")
    plan = w.assemble(draft(strengths=[DS("mixed", [p1, c1])]))
    assert plan.strengths[0].review_count == 1 and plan.strengths[0].quotes == ("p-one",)


def test_ac67_filtering_changes_tier():
    # major cites 2 complaint + 1 praise from 3 reviews; after filtering only 1 review remains -> watch
    w = World()
    c = w.add("complaint")
    p1 = w.add("praise")
    p2 = w.add("praise")
    plan = w.assemble(draft([DI("m", "major", [c, p1, p2])]))
    assert plan.priority == () and plan.watch[0].review_count == 1


def test_ac67_three_ids_same_review_count_one():
    w = World()
    ids = [w.add("complaint", review=0, quote=f"q{i}") for i in range(3)]
    plan = w.assemble(draft([DI("m", "major", ids)], [DS("s", [w.add("praise", review=1), w.add("praise", review=1)])]))
    assert plan.watch[0].review_count == 1 and plan.priority == ()
    assert len(plan.watch[0].quotes) == 1
    assert plan.strengths[0].review_count == 1 and len(plan.strengths[0].quotes) == 1


def test_ac67_quotes_at_most_three_newest_first():
    w = World()
    ids = [w.add("complaint", f"q{k}", date=D(2026, 11, k + 1)) for k in range(5)]
    plan = w.assemble(draft([DI("m", "major", ids)]))
    iss = plan.priority[0]
    assert iss.review_count == 5
    assert iss.quotes == ("q4", "q3", "q2")


def test_ac67_quotes_ties_by_evidence_id():
    w = World()
    ids = [w.add("complaint", f"q{k}", date=D(2026, 11, 5)) for k in range(4)]
    plan = w.assemble(draft([DI("m", "major", [ids[3], ids[1], ids[0], ids[2]])]))
    assert plan.priority[0].quotes == ("q0", "q1", "q2")


def test_ac67_quotes_ties_by_evidence_id_not_draft_order_mixed_dates():
    w = World()
    a = w.add("complaint", "old", date=D(2026, 11, 1))
    b = w.add("complaint", "new-b", date=D(2026, 11, 9))
    c = w.add("complaint", "new-c", date=D(2026, 11, 9))
    plan = w.assemble(draft([DI("m", "major", [a, c, b])]))
    assert plan.priority[0].quotes == ("new-b", "new-c", "old")


def test_ac67_one_quote_per_review_first_by_order():
    w = World()
    a1 = w.add("complaint", "r0-first", review=0, date=D(2026, 11, 3))
    a2 = w.add("complaint", "r0-second", review=0, date=D(2026, 11, 3))
    b = w.add("complaint", "r1", review=1, date=D(2026, 11, 2))
    plan = w.assemble(draft([DI("m", "major", [a2, a1, b])]))
    assert plan.priority[0].quotes == ("r0-first", "r1")
    assert plan.priority[0].review_count == 2


def test_ac67_no_duplicate_quote_strings():
    w = World()
    ids = [w.add("complaint", "same", date=D(2026, 11, 5)),
           w.add("complaint", "same", date=D(2026, 11, 4)),
           w.add("complaint", "other", date=D(2026, 11, 3))]
    plan = w.assemble(draft([DI("m", "major", ids)]))
    iss = plan.priority[0]
    assert iss.review_count == 3
    assert iss.quotes == ("same", "other")


def test_ac67_strength_quotes_rules():
    w = World()
    ids = [w.add("praise", f"p{k}", date=D(2026, 11, k + 1)) for k in range(4)]
    plan = w.assemble(draft(strengths=[DS("s", ids)]))
    assert plan.strengths[0].quotes == ("p3", "p2", "p1")
    assert plan.strengths[0].review_count == 4


def test_ac67_quotes_are_tuples():
    w, d = issues_world([("m", "critical", 2)])
    plan = w.assemble(d)
    assert isinstance(plan.priority[0].quotes, tuple)


def test_ac67_item_fields_carried_over():
    w = World()
    p = w.add("praise", "yum")
    c = w.add("complaint", "bad")
    plan = w.assemble(draft([DI("Title X", "critical", [c], category="Cleanliness", action="Act X")],
                            [DS("Str X", [p], category="Atmosphere", promote="Promo X")],
                            summary="Summary X"))
    i = plan.priority[0]
    assert (i.title, i.severity, i.category, i.action) == ("Title X", "critical", "Cleanliness", "Act X")
    s = plan.strengths[0]
    assert (s.title, s.category, s.promote) == ("Str X", "Atmosphere", "Promo X")
    assert plan.summary == "Summary X"


def test_ac68_priority_sorted_severity_then_count():
    w, d = issues_world([("maj5", "major", 5), ("crit1", "critical", 1), ("maj2", "major", 2),
                         ("crit3", "critical", 3), ("min4", "minor", 4)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["crit3", "crit1", "maj5", "maj2", "min4"]


def test_ac68_ties_keep_draft_order():
    w, d = issues_world([("b", "major", 2), ("a", "major", 2), ("c", "critical", 1), ("d", "critical", 1),
                         ("e", "critical", 1)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["c", "d", "e", "b", "a"]


def test_ac68_watch_sorted_too():
    w, d = issues_world([("min1", "minor", 1), ("maj1b", "major", 1), ("maj1a", "major", 1),
                         ("min1b", "minor", 1)])
    plan = w.assemble(d)
    assert plan.priority == ()
    assert titles(plan.watch) == ["maj1b", "maj1a", "min1", "min1b"]


def test_ac68_count_after_filtering_used_for_sort():
    w = World()
    a = w.many("complaint", 2) + w.many("praise", 5)  # count 2 after filter
    b = w.many("complaint", 3)
    plan = w.assemble(draft([DI("a", "major", a), DI("b", "major", b)]))
    assert titles(plan.priority) == ["b", "a"]


def test_ac68_strengths_sorted_by_count_then_draft_order():
    w = World()
    s1 = w.many("praise", 1)
    s2 = w.many("praise", 3)
    s3 = w.many("praise", 1)
    s4 = w.many("praise", 3)
    plan = w.assemble(draft(strengths=[DS("s1", s1), DS("s2", s2), DS("s3", s3), DS("s4", s4)]))
    assert [s.title for s in plan.strengths] == ["s2", "s4", "s1", "s3"]


def test_contract_empty_draft_assembles_empty_plan():
    w = World()
    w.add("complaint")
    plan = w.assemble(draft(summary="only summary"))
    assert plan.priority == () and plan.watch == () and plan.strengths == ()
    assert plan.summary == "only summary"


def test_contract_assemble_does_not_mutate_inputs():
    w, d = issues_world([("c", "critical", 2)])
    ev, ro, do = list(w.evidence), list(w.review_of), list(w.date_of)
    w.assemble(d)
    assert (w.evidence, w.review_of, w.date_of) == (ev, ro, do)


def test_contract_assemble_deterministic():
    w, d = issues_world([("c", "critical", 2), ("m", "major", 2)])
    assert w.assemble(d) == w.assemble(d)


def test_ac69_given_type_stripped():
    w = World()
    plan = w.assemble(draft(rtype="sushi"), "  Fried chicken shop ")
    assert plan.restaurant_type == "Fried chicken shop" and plan.type_source == "given"


@pytest.mark.parametrize("given", [None, "", "   ", "\n\t"])
def test_ac69_detected_from_draft(given):
    w = World()
    plan = w.assemble(draft(rtype="Cafe"), given)
    assert plan.restaurant_type == "Cafe" and plan.type_source == "detected"


@pytest.mark.parametrize("given", [None, ""])
def test_ac69_unknown_when_draft_type_empty(given):
    w = World()
    plan = w.assemble(draft(rtype=""), given)
    assert plan.restaurant_type == "Unknown" and plan.type_source == "detected"


def test_ac69_unknown_when_draft_type_whitespace_only():
    w = World()
    plan = w.assemble(draft(rtype="   "), None)
    assert plan.restaurant_type == "Unknown" and plan.type_source == "detected"


def test_ac69_given_overrides_draft_even_if_draft_empty():
    w = World()
    plan = w.assemble(draft(rtype=""), "Ramen bar")
    assert plan.restaurant_type == "Ramen bar" and plan.type_source == "given"


def test_ac70_length_mismatch():
    w, d = issues_world([("c", "critical", 2)])
    ev, ro, do = w.evidence, w.review_of, w.date_of
    with pytest.raises(InputError):
        assemble_plan(d, ev, ro[:-1], do, None)
    with pytest.raises(InputError):
        assemble_plan(d, ev, ro, do[:-1], None)
    with pytest.raises(InputError):
        assemble_plan(d, ev[:-1], ro, do, None)
    with pytest.raises(InputError):
        assemble_plan(d, ev + [ev[0]], ro, do, None)
    with pytest.raises(InputError):
        assemble_plan(d, ev, ro + [0], do + [D(2026, 1, 1)] + [D(2026, 1, 1)], None)


def test_ac70_equal_lengths_ok_including_empty():
    plan = assemble_plan(draft(), [], [], [], None)
    assert plan.priority == () and plan.strengths == ()


# ================================================================ AC-71 .. AC-73 build_report
class FakePlanner:
    def __init__(self, drafts=None, raises=None):
        self.draft = drafts
        self.raises = raises
        self.calls = []

    def plan(self, evidence, restaurant_type):
        self.calls.append((list(evidence), restaurant_type))
        if self.raises is not None:
            raise self.raises
        d = self.draft
        return d(evidence) if callable(d) else d


class BatchFake:
    def __init__(self, responses):
        self.responses = responses
        self.chunks = []

    def extract_batch(self, texts):
        self.chunks.append(list(texts))
        return [list(self.responses.get(t, [])) for t in texts]

    def extract(self, text):
        raise AssertionError("extract must not be called in batch mode")


def single(responses):
    return FakeExtractor(responses)


def make_extractor(mode, responses):
    return BatchFake(responses) if mode == "batch" else single(responses)


MODES = ["batch", "single"]

# review 0 (Nov 20): 5 Food complaints etc. -> category with > 3 mentions
RV = [R(D(2026, 11, 20), 2, "alpha"), R(D(2026, 11, 25), 5, "beta"), R(D(2026, 11, 10), 1, ""),
      R(D(2026, 11, 28), 4, "gamma"), R(D(2026, 10, 1), 1, "outside period")]
RESP = {
    "alpha": [M("Food", "complaint", "a-f1"), M("Food", "complaint", "a-f2"),
              M("Service", "praise", "a-s1")],
    "beta": [M("Food", "complaint", "b-f1"), M("Food", "praise", "b-f2")],
    "gamma": [M("Food", "complaint", "g-f1"), M("Other", "praise", "g-o1")],
}
EXPECTED_MENTIONS = [
    ("complaint", "Food", "a-f1", 0, D(2026, 11, 20)),
    ("complaint", "Food", "a-f2", 0, D(2026, 11, 20)),
    ("praise", "Service", "a-s1", 0, D(2026, 11, 20)),
    ("complaint", "Food", "b-f1", 1, D(2026, 11, 25)),
    ("praise", "Food", "b-f2", 1, D(2026, 11, 25)),
    ("complaint", "Food", "g-f1", 3, D(2026, 11, 28)),
    ("praise", "Other", "g-o1", 3, D(2026, 11, 28)),
]


def simple_draft(evidence):
    ids = [e.id for e in evidence if e.kind == "complaint"]
    pr = [e.id for e in evidence if e.kind == "praise"]
    return PlanDraft("Pho shop", "Summary here",
                     (DraftIssue("Food problems", "major", "Food", "Fix food", tuple(ids)),),
                     (DraftStrength("Nice", "Service", "Promote", tuple(pr)),))


@pytest.mark.parametrize("mode", MODES)
def test_ac71_evidence_covers_all_mentions_in_order(mode):
    pl = FakePlanner(simple_draft)
    build_report(RV, make_extractor(mode, RESP), end_date=END, planner=pl)
    assert len(pl.calls) == 1
    ev, rtype = pl.calls[0]
    assert rtype is None
    assert [e.id for e in ev] == list(range(1, 8))
    assert [(e.kind, e.category, e.quote) for e in ev] == [(k, c, q) for k, c, q, _, _ in EXPECTED_MENTIONS]
    assert all(isinstance(e, Evidence) for e in ev)


@pytest.mark.parametrize("mode", MODES)
def test_ac71_report_plan_equals_assemble_plan(mode):
    pl = FakePlanner(simple_draft)
    rep = build_report(RV, make_extractor(mode, RESP), end_date=END, planner=pl, restaurant_type="pho shop ")
    ev, rtype = pl.calls[0]
    assert rtype == "pho shop " or rtype == "pho shop"
    review_of = [r for _, _, _, r, _ in EXPECTED_MENTIONS]
    date_of = [d for _, _, _, _, d in EXPECTED_MENTIONS]
    # review_of values only need to identify distinct reviews: compare with the reference built by indices
    d = simple_draft(ev)
    expect = assemble_plan(d, ev, review_of, date_of, "pho shop ")
    assert rep.plan == expect
    assert rep.plan.type_source == "given" and rep.plan.restaurant_type == "pho shop"
    assert rep.plan.priority[0].review_count == 3  # alpha, beta, gamma complaint reviews


@pytest.mark.parametrize("mode", MODES)
def test_ac71_review_count_uses_distinct_reviews_from_evidence(mode):
    pl = FakePlanner(lambda ev: PlanDraft("t", "s", (DraftIssue("x", "critical", "Food", "a",
                                                                   (1, 2)),), ()))
    rep = build_report(RV, make_extractor(mode, RESP), end_date=END, planner=pl)
    # evidence 1 and 2 come from the same review
    assert rep.plan.priority[0].review_count == 1
    assert rep.plan.priority[0].quotes == ("a-f1",)


@pytest.mark.parametrize("mode", MODES)
def test_ac71_quote_newest_review_uses_review_dates(mode):
    pl = FakePlanner(lambda ev: PlanDraft("t", "s", (DraftIssue("x", "major", "Food", "a",
                                                                   (1, 4, 6)),), ()))
    rep = build_report(RV, make_extractor(mode, RESP), end_date=END, planner=pl)
    assert rep.plan.priority[0].quotes == ("g-f1", "b-f1", "a-f1")


@pytest.mark.parametrize("mode", MODES)
def test_ac71_evidence_includes_more_than_three_in_a_category(mode):
    resp = {"t": [M("Food", "complaint", f"q{i}") for i in range(6)]}
    pl = FakePlanner(lambda ev: PlanDraft("t", "s", (), ()))
    rep = build_report([R(D(2026, 11, 5), 2, "t")], make_extractor(mode, resp), end_date=END, planner=pl)
    assert [e.quote for e in pl.calls[0][0]] == [f"q{i}" for i in range(6)]
    assert len(rep.complaints[0].quotes) == 1  # existing aggregation unchanged


@pytest.mark.parametrize("mode", MODES)
def test_ac71_planner_called_once_and_only_after_extraction(mode):
    ex = make_extractor(mode, RESP)
    pl = FakePlanner(simple_draft)
    build_report(RV, ex, end_date=END, planner=pl)
    assert len(pl.calls) == 1


@pytest.mark.parametrize("mode", MODES)
def test_ac71_excluded_reviews_not_in_evidence(mode):
    resp = dict(RESP)
    resp["outside period"] = [M("Food", "complaint", "OUTSIDE")]
    pl = FakePlanner(simple_draft)
    build_report(RV, make_extractor(mode, resp), end_date=END, planner=pl)
    assert "OUTSIDE" not in [e.quote for e in pl.calls[0][0]]


@pytest.mark.parametrize("mode", MODES)
def test_ac71_evidence_category_after_mapping(mode):
    resp = {"t": [M("Other", "praise", "odd thing")]}
    pl = FakePlanner(lambda ev: PlanDraft("t", "s", (), ()))
    build_report([R(D(2026, 11, 5), 5, "t")], make_extractor(mode, resp), end_date=END, planner=pl)
    assert pl.calls[0][0] == [Evidence(1, "praise", "Other", "odd thing")]


@pytest.mark.parametrize("mode", MODES)
def test_ac71_restaurant_type_forwarded(mode):
    pl = FakePlanner(simple_draft)
    build_report(RV, make_extractor(mode, RESP), end_date=END, planner=pl, restaurant_type="sushi")
    assert pl.calls[0][1] == "sushi"


@pytest.mark.parametrize("mode", MODES)
def test_ac71_existing_report_fields_unchanged_by_planner(mode):
    without = build_report(RV, make_extractor(mode, RESP), end_date=END)
    with_plan = build_report(RV, make_extractor(mode, RESP), end_date=END, planner=FakePlanner(simple_draft))
    from dataclasses import replace
    assert replace(with_plan, plan=None) == without


@pytest.mark.parametrize("mode", MODES)
def test_ac72_planner_none_gives_plan_none(mode):
    rep = build_report(RV, make_extractor(mode, RESP), end_date=END)
    assert rep.plan is None
    rep = build_report(RV, make_extractor(mode, RESP), end_date=END, planner=None, restaurant_type="x")
    assert rep.plan is None


def test_ac72_report_has_plan_field_default_none():
    assert make_report().plan is None


@pytest.mark.parametrize("mode", MODES)
def test_ac72_no_mentions_no_planner_call(mode):
    pl = FakePlanner(simple_draft)
    reviews = [R(D(2026, 11, 5), 3, ""), R(D(2026, 11, 6), 4, "")]
    rep = build_report(reviews, make_extractor(mode, {}), end_date=END, planner=pl)
    assert pl.calls == []
    assert rep.plan == ActionPlan("Unknown", "detected", NOT_ENOUGH, (), (), ())


@pytest.mark.parametrize("mode", MODES)
def test_ac72_no_mentions_with_given_type(mode):
    pl = FakePlanner(simple_draft)
    rep = build_report([R(D(2026, 11, 5), 3, "")], make_extractor(mode, {}), end_date=END,
                       planner=pl, restaurant_type="  Cafe ")
    assert pl.calls == []
    assert rep.plan == ActionPlan("Cafe", "given", NOT_ENOUGH, (), (), ())


@pytest.mark.parametrize("mode", MODES)
def test_ac72_text_reviews_but_extractor_finds_nothing(mode):
    pl = FakePlanner(simple_draft)
    rep = build_report([R(D(2026, 11, 5), 3, "meh")], make_extractor(mode, {}), end_date=END, planner=pl)
    assert pl.calls == []
    assert rep.plan.summary == NOT_ENOUGH


def test_ac72_no_reviews_at_all():
    pl = FakePlanner(simple_draft)
    rep = build_report([], single({}), end_date=END, planner=pl)
    assert pl.calls == [] and rep.plan.summary == NOT_ENOUGH and rep.plan.priority == ()


@pytest.mark.parametrize("mode", MODES)
def test_ac73_planner_error_propagates(mode):
    pl = FakePlanner(raises=ExtractionError("plan failed"))
    with pytest.raises(ExtractionError, match="plan failed"):
        build_report(RV, make_extractor(mode, RESP), end_date=END, planner=pl)


def test_ac73_via_main_exit_4_no_file(write_csv, tmp_path, capsys):
    csv = write_csv(H + "2026-11-02,2,alpha\n")

    class Ex(FakeExtractor):
        def plan(self, evidence, restaurant_type):
            raise ExtractionError("plan broke")

    out = tmp_path / "out.html"
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30"],
              extractor=Ex({"alpha": [M("Food", "complaint", "bad")]}))
    assert rc == 4
    assert capsys.readouterr().err.startswith("Error:")
    assert not out.exists()


def test_ac73_existing_output_untouched(write_csv, tmp_path):
    csv = write_csv(H + "2026-11-02,2,alpha\n")

    class Ex(FakeExtractor):
        def plan(self, evidence, restaurant_type):
            raise ExtractionError("plan broke")

    out = tmp_path / "out.html"
    out.write_text("OLD", encoding="utf-8")
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30"],
              extractor=Ex({"alpha": [M("Food", "complaint", "bad")]}))
    assert rc == 4 and out.read_text(encoding="utf-8") == "OLD"


# ================================================================ AC-74 CLI
class PlanEx(FakeExtractor):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.plan_calls = []

    def plan(self, evidence, restaurant_type):
        self.plan_calls.append((list(evidence), restaurant_type))
        ids = tuple(e.id for e in evidence if e.kind == "complaint")
        return PlanDraft("fake type", "Fake summary",
                         (DraftIssue("Slow", "critical", "Wait time", "Hire a host", ids),), ())


CSV_A = H + "2026-11-02,2,alpha\n2026-11-03,1,beta\n"
RESP_A = {"alpha": [M("Wait time", "complaint", "so slow")], "beta": [M("Wait time", "complaint", "waited")]}


def run_cli(write_csv, tmp_path, extractor, extra=()):
    csv = write_csv(CSV_A)
    out = tmp_path / "out.html"
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30", *extra], extractor=extractor)
    return rc, out


def test_ac74_type_reaches_planner(write_csv, tmp_path):
    ex = PlanEx(RESP_A)
    rc, out = run_cli(write_csv, tmp_path, ex, ["--type", "sushi restaurant"])
    assert rc == 0
    assert len(ex.plan_calls) == 1 and ex.plan_calls[0][1] == "sushi restaurant"
    root = parse_html(out.read_text(encoding="utf-8"))
    rt = by_id(root, "restaurant-type")
    assert rt.text().strip() == "sushi restaurant" and rt.attrs["data-source"] == "given"


def test_ac74_no_type_means_none_and_detected(write_csv, tmp_path):
    ex = PlanEx(RESP_A)
    rc, out = run_cli(write_csv, tmp_path, ex)
    assert rc == 0 and ex.plan_calls[0][1] is None
    rt = by_id(parse_html(out.read_text(encoding="utf-8")), "restaurant-type")
    assert rt.text().strip() == "fake type" and rt.attrs["data-source"] == "detected"


def test_ac74_injected_extractor_with_plan_used_as_planner(write_csv, tmp_path):
    ex = PlanEx(RESP_A)
    rc, out = run_cli(write_csv, tmp_path, ex)
    root = parse_html(out.read_text(encoding="utf-8"))
    assert len(ex.plan_calls) == 1
    assert [e.quote for e in ex.plan_calls[0][0]] == ["so slow", "waited"]
    pri = by_id(root, "priority-issues")
    assert pri is not None
    assert by_id(root, "summary-text").text().strip() == "Fake summary"


def test_ac74_injected_extractor_without_plan_no_priority_section(write_csv, tmp_path):
    rc, out = run_cli(write_csv, tmp_path, FakeExtractor(RESP_A))
    assert rc == 0
    html = out.read_text(encoding="utf-8")
    assert 'id="priority-issues"' not in html
    root = parse_html(html)
    for i in ("priority-issues", "watch-list", "strengths", "summary-text", "restaurant-type",
              "no-priority-message"):
        assert by_id(root, i) is None, i


def test_ac74_with_extractor_batch_and_plan(write_csv, tmp_path):
    class BP(BatchFake):
        plan = PlanEx.plan
        plan_calls = None

        def __init__(self, r):
            super().__init__(r)
            self.plan_calls = []

    ex = BP(RESP_A)
    rc, out = run_cli(write_csv, tmp_path, ex)
    assert rc == 0 and len(ex.plan_calls) == 1 and len(ex.chunks) == 1


def test_ac74_real_extractor_none_with_fake_sdk(write_csv, tmp_path, monkeypatch, sdk):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")

    def reply(kwargs):
        p = prompt_of(kwargs)
        if "critical" in p and "major" in p and "minor" in p:
            return json.dumps({"restaurant_type": "noodle bar", "summary": "Waits hurt.",
                               "issues": [issue_obj(title="Long waits", severity="critical",
                                                    category="Wait time", action="Add a host",
                                                    evidence_ids=[1, 2])],
                               "strengths": []})
        if "alpha" in p and "beta" in p:  # batch extraction prompt
            return json.dumps([{"id": 1, "category": "Wait time", "kind": "complaint", "quote": "so slow"},
                               {"id": 2, "category": "Wait time", "kind": "complaint", "quote": "waited"}])
        if "alpha" in p:
            return json.dumps([{"category": "Wait time", "kind": "complaint", "quote": "so slow"}])
        if "beta" in p:
            return json.dumps([{"category": "Wait time", "kind": "complaint", "quote": "waited"}])
        return "[]"

    f = sdk(reply_fn=reply)
    csv = write_csv(CSV_A)
    out = tmp_path / "out.html"
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30"], extractor=None)
    assert rc == 0
    plan_calls = [c for c in f.create_calls if "critical" in prompt_of(c) and "minor" in prompt_of(c)]
    assert len(plan_calls) == 1
    assert len(f.create_calls) >= 2  # extraction call(s) plus the plan call
    assert plan_calls[0]["max_tokens"] == 16000
    html = out.read_text(encoding="utf-8")
    assert 'id="priority-issues"' in html
    root = parse_html(html)
    pri = by_id(root, "priority-issues")
    issue = [n for n in pri.walk() if "issue" in (n.attrs.get("class") or "").split()]
    assert len(issue) == 1 and issue[0].attrs["data-count"] == "2"
    assert by_id(root, "restaurant-type").text().strip() == "noodle bar"
    assert by_id(root, "restaurant-type").attrs["data-source"] == "detected"


def test_ac74_real_extractor_type_flag_in_plan_prompt(write_csv, tmp_path, monkeypatch, sdk):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")

    def reply(kwargs):
        p = prompt_of(kwargs)
        if "critical" in p and "major" in p and "minor" in p:
            return json.dumps({"restaurant_type": "ignored", "summary": "s", "issues": [],
                               "strengths": []})
        return json.dumps([{"id": 1, "category": "Wait time", "kind": "complaint", "quote": "so slow"}])

    f = sdk(reply_fn=reply)
    csv = write_csv(H + "2026-11-02,2,alpha\n")
    out = tmp_path / "out.html"
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30", "--type", "sushi restaurant"],
              extractor=None)
    assert rc == 0
    plan_calls = [c for c in f.create_calls if "critical" in prompt_of(c) and "minor" in prompt_of(c)]
    assert len(plan_calls) == 1 and "sushi restaurant" in prompt_of(plan_calls[0])
    rt = by_id(parse_html(out.read_text(encoding="utf-8")), "restaurant-type")
    assert rt.text().strip() == "sushi restaurant" and rt.attrs["data-source"] == "given"


def test_ac74_real_extractor_plan_cut_off_exit_4(write_csv, tmp_path, monkeypatch, sdk):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    state = {}

    def reply(kwargs):
        p = prompt_of(kwargs)
        if "critical" in p and "major" in p and "minor" in p:
            return "{"
        return json.dumps([{"id": 1, "category": "Food", "kind": "complaint", "quote": "so slow"}])

    f = sdk(reply_fn=reply)
    csv = write_csv(H + "2026-11-02,2,alpha\n")
    out = tmp_path / "out.html"
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30"], extractor=None)
    assert rc == 4 and not out.exists()


# ================================================================ AC-75 .. AC-77 HTML
def mk_plan(**over):
    base = dict(
        restaurant_type="sushi restaurant", type_source="given", summary="Fish needs work.",
        priority=(Issue("Fish not fresh", "critical", "Food", "Check delivery temps", 3,
                        ("tuna smelled", "salmon off", "rice cold"), "priority"),
                  Issue("Slow service", "major", "Service", "Add a runner", 2, ("waited long",), "priority")),
        watch=(Issue("Loud music", "minor", "Atmosphere", "Turn it down", 1, ("too loud",), "watch"),),
        strengths=(Strength("Friendly staff", "Service", "Name staff on menu", 4, ("lovely", "kind")),),
    )
    base.update(over)
    return ActionPlan(**base)


def cls(node, name):
    return [n for n in node.walk() if name in (n.attrs.get("class") or "").split()]


def order_index(root, ids):
    seq = [n for n in root.walk()]
    pos = {}
    for k, n in enumerate(seq):
        i = n.attrs.get("id")
        if i in ids and i not in pos:
            pos[i] = k
    return pos


def render_with(plan, **kw):
    from review_insights import CategoryStat
    rep = make_report(
        praise=(CategoryStat("Food", 2, ("yum", "nice")),),
        complaints=(CategoryStat("Wait time", 1, ("slow",)),), plan=plan, **kw)
    return render_html(rep)


def test_ac75_required_ids_in_order_before_categories():
    html = render_with(mk_plan())
    root = parse_html(html)
    ids = ["summary-text", "priority-issues", "watch-list", "strengths"]
    nodes = [by_id(root, i) for i in ids]
    assert all(n is not None for n in nodes)
    all_nodes = list(root.walk())
    positions = [all_nodes.index(n) for n in nodes]
    assert positions == sorted(positions) and len(set(positions)) == 4
    first_cat = all_nodes.index(categories(root)[0])
    assert max(positions) < first_cat
    # strengths section ends before the first category too (children precede category element)
    strength_last = max(all_nodes.index(n) for n in by_id(root, "strengths").walk())
    assert strength_last < first_cat
    # Amendment 6: restaurant-type moved to the footer, after the topics
    last_cat = all_nodes.index(categories(root)[-1])
    assert all_nodes.index(by_id(root, "restaurant-type")) > last_cat


def test_ac75_existing_ids_still_present_with_plan():
    root = parse_html(render_with(mk_plan()))
    for i in ("restaurant-name", "period", "count-total", "avg-rating"):
        assert by_id(root, i) is not None
    assert [c.attrs["data-kind"] for c in categories(root)] == ["praise", "complaint"]


def test_ac75_summary_and_type():
    root = parse_html(render_with(mk_plan()))
    assert by_id(root, "summary-text").text().strip() == "Fish needs work."
    rt = by_id(root, "restaurant-type")
    assert rt.text().strip() == "sushi restaurant" and rt.attrs["data-source"] == "given"
    root = parse_html(render_with(mk_plan(restaurant_type="Unknown", type_source="detected")))
    rt = by_id(root, "restaurant-type")
    assert rt.text().strip() == "Unknown" and rt.attrs["data-source"] == "detected"


def test_ac75_priority_issue_elements():
    root = parse_html(render_with(mk_plan()))
    pri = by_id(root, "priority-issues")
    issues = cls(pri, "issue")
    assert len(issues) == 2
    a, b = issues
    assert (a.attrs["data-tier"], a.attrs["data-severity"], a.attrs["data-category"], a.attrs["data-count"]) \
        == ("priority", "critical", "Food", "3")
    assert (b.attrs["data-tier"], b.attrs["data-severity"], b.attrs["data-category"], b.attrs["data-count"]) \
        == ("priority", "major", "Service", "2")
    assert cls(a, "issue-title")[0].text().strip() == "Fish not fresh"
    assert cls(a, "issue-action")[0].text().strip() == "Check delivery temps"
    assert [q.text().strip() for q in blockquotes(a)] == ["tuna smelled", "salmon off", "rice cold"]
    assert cls(b, "issue-title")[0].text().strip() == "Slow service"
    assert cls(b, "issue-action")[0].text().strip() == "Add a runner"
    assert [q.text().strip() for q in blockquotes(b)] == ["waited long"]


def test_ac75_watch_issue_elements():
    root = parse_html(render_with(mk_plan()))
    wl = by_id(root, "watch-list")
    issues = cls(wl, "issue")
    assert len(issues) == 1
    w = issues[0]
    assert (w.attrs["data-tier"], w.attrs["data-severity"], w.attrs["data-category"], w.attrs["data-count"]) \
        == ("watch", "minor", "Atmosphere", "1")
    assert cls(w, "issue-title")[0].text().strip() == "Loud music"
    assert cls(w, "issue-action")[0].text().strip() == "Turn it down"
    assert [q.text().strip() for q in blockquotes(w)] == ["too loud"]


def test_ac75_issues_not_cross_contaminated():
    root = parse_html(render_with(mk_plan()))
    assert len(cls(by_id(root, "priority-issues"), "issue")) == 2
    assert len(cls(by_id(root, "watch-list"), "issue")) == 1
    all_issues = cls(root, "issue")
    assert [i.attrs["data-tier"] for i in all_issues] == ["priority", "priority", "watch"]


def test_ac75_strength_elements():
    root = parse_html(render_with(mk_plan()))
    st = by_id(root, "strengths")
    items = cls(st, "strength")
    assert len(items) == 1
    s = items[0]
    assert s.attrs["data-category"] == "Service" and s.attrs["data-count"] == "4"
    assert cls(s, "strength-title")[0].text().strip() == "Friendly staff"
    assert cls(s, "strength-promote")[0].text().strip() == "Name staff on menu"
    assert [q.text().strip() for q in blockquotes(s)] == ["lovely", "kind"]


def test_ac75_multiple_strengths_in_order():
    sts = tuple(Strength(f"S{i}", "Food", f"P{i}", 3 - i, (f"q{i}",)) for i in range(3))
    root = parse_html(render_with(mk_plan(strengths=sts)))
    items = cls(by_id(root, "strengths"), "strength")
    assert [cls(s, "strength-title")[0].text().strip() for s in items] == ["S0", "S1", "S2"]
    assert [s.attrs["data-count"] for s in items] == ["3", "2", "1"]


def test_ac75_priority_order_preserved():
    pri = tuple(Issue(f"I{i}", "major", "Food", f"A{i}", 5 - i, (f"q{i}",), "priority") for i in range(4))
    root = parse_html(render_with(mk_plan(priority=pri)))
    items = cls(by_id(root, "priority-issues"), "issue")
    assert [cls(i, "issue-title")[0].text().strip() for i in items] == ["I0", "I1", "I2", "I3"]


def test_ac75_no_priority_message_when_empty():
    root = parse_html(render_with(mk_plan(priority=())))
    assert by_id(root, "no-priority-message") is not None
    assert cls(by_id(root, "priority-issues"), "issue") == [] if by_id(root, "priority-issues") else True


def test_ac75_no_priority_message_absent_when_priority_present():
    root = parse_html(render_with(mk_plan()))
    assert by_id(root, "no-priority-message") is None


def test_ac75_empty_plan_sections_still_rendered():
    plan = ActionPlan("Unknown", "detected", NOT_ENOUGH, (), (), ())
    root = parse_html(render_with(plan))
    assert by_id(root, "summary-text").text().strip() == NOT_ENOUGH
    assert by_id(root, "no-priority-message") is not None
    assert by_id(root, "restaurant-type").attrs["data-source"] == "detected"
    assert cls(root, "issue") == [] and cls(root, "strength") == []


def test_ac75_deterministic():
    assert render_with(mk_plan()) == render_with(mk_plan())


XSS_S = "<script>alert(1)</script>"
XSS_A = '"onmouseover=alert(1) x'


def test_ac76_summary_type_escaped():
    plan = mk_plan(summary=XSS_S + XSS_A, restaurant_type=XSS_S + XSS_A)
    html = render_with(plan)
    assert "<script" not in html.lower()
    assert "<script>alert(1)</script>" not in html
    assert '"onmouseover=' not in html
    root = parse_html(html)
    assert by_id(root, "summary-text").text().strip() == XSS_S + XSS_A
    assert by_id(root, "restaurant-type").text().strip() == XSS_S + XSS_A


def test_ac76_issue_and_strength_text_escaped():
    plan = mk_plan(
        priority=(Issue(XSS_S + XSS_A, "critical", "Food", XSS_S + XSS_A, 1, (XSS_S,), "priority"),),
        watch=(Issue(XSS_A, "minor", "Food", XSS_S, 1, (XSS_A,), "watch"),),
        strengths=(Strength(XSS_S, "Food", XSS_S + XSS_A, 1, (XSS_S,)),))
    html = render_with(plan)
    assert "<script" not in html.lower()
    assert '"onmouseover=' not in html
    root = parse_html(html)
    i = cls(by_id(root, "priority-issues"), "issue")[0]
    assert cls(i, "issue-title")[0].text().strip() == XSS_S + XSS_A
    assert cls(i, "issue-action")[0].text().strip() == XSS_S + XSS_A
    assert blockquotes(i)[0].text().strip() == XSS_S
    s = cls(by_id(root, "strengths"), "strength")[0]
    assert cls(s, "strength-title")[0].text().strip() == XSS_S
    assert cls(s, "strength-promote")[0].text().strip() == XSS_S + XSS_A
    # parsed document has no script elements
    assert [n for n in root.walk() if n.tag == "script"] == []


def test_ac76_escapes_amp_and_quotes():
    plan = mk_plan(summary="Fish & chips <b>bold</b> it's \"q\"")
    html = render_with(plan)
    assert "<b>bold</b>" not in html
    assert by_id(parse_html(html), "summary-text").text().strip() == "Fish & chips <b>bold</b> it's \"q\""


def test_ac76_no_script_or_external_refs_with_plan():
    html = render_with(mk_plan())
    low = html.lower()
    assert "<script" not in low
    for bad in ('src="http', "src='http", 'href="http', "href='http", 'src="//', 'href="//'):
        assert bad not in low


def test_ac77_plan_none_has_no_plan_elements():
    html = render_with(None)
    root = parse_html(html)
    for i in ("summary-text", "restaurant-type", "priority-issues", "watch-list", "strengths",
              "no-priority-message"):
        assert by_id(root, i) is None, i
    assert cls(root, "issue") == [] and cls(root, "strength") == []
    assert html.lstrip().lower().startswith("<!doctype html")


def test_ac77_plan_none_equals_default_report_render():
    from review_insights import CategoryStat
    kw = dict(praise=(CategoryStat("Food", 2, ("yum",)),))
    assert render_html(make_report(**kw)) == render_html(make_report(plan=None, **kw))


def test_ac77_plan_only_adds_content_existing_structure_same():
    from review_insights import CategoryStat
    kw = dict(praise=(CategoryStat("Food", 2, ("yum",)),), complaints=(CategoryStat("Wait time", 1, ("slow",)),))
    a = parse_html(render_html(make_report(**kw)))
    b = parse_html(render_html(make_report(plan=mk_plan(), **kw)))
    ca = [(c.attrs["data-kind"], c.attrs["data-category"], c.attrs["data-count"]) for c in categories(a)]
    cb = [(c.attrs["data-kind"], c.attrs["data-category"], c.attrs["data-count"]) for c in categories(b)]
    assert ca == cb


def test_ac77_plan_none_empty_report_still_has_empty_message():
    root = parse_html(render_html(make_report(total=0, positive=0, neutral=0, negative=0,
                                              average_rating=None)))
    assert by_id(root, "empty-message") is not None
    assert by_id(root, "priority-issues") is None


def test_contract_dataclasses_frozen_and_fields():
    e = Evidence(1, "praise", "Food", "q")
    with pytest.raises(Exception):
        e.quote = "z"
    plan = mk_plan()
    with pytest.raises(Exception):
        plan.summary = "z"
    assert (e.id, e.kind, e.category, e.quote) == (1, "praise", "Food", "q")
    di = DraftIssue("t", "major", "Food", "a", (1,))
    assert (di.title, di.severity, di.category, di.action, di.evidence_ids) == ("t", "major", "Food", "a", (1,))
    assert make_report(plan=plan).plan is plan


# ================================================================ review-round additions
def test_ac66_minor_fill_follows_sort_order_not_draft_order_all_minor():
    # draft order counts 2,2,2,2,3,4 -> sort order: 4, 3, then count-2 minors in draft order
    w, d = issues_world([("a2", "minor", 2), ("b2", "minor", 2), ("c2", "minor", 2),
                         ("d2", "minor", 2), ("e3", "minor", 3), ("f4", "minor", 4)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["f4", "e3", "a2", "b2", "c2"]
    assert titles(plan.watch) == ["d2"]


def test_ac66_minor_fill_follows_sort_order_with_majors():
    # Priority fills up to 5, so 3 majors are used on purpose: that leaves room for 2 minors
    # in priority and pushes the remaining count-2 minor to watch.
    w, d = issues_world([("M1", "major", 2), ("M2", "major", 2), ("M3", "major", 2),
                         ("a2", "minor", 2), ("b3", "minor", 3), ("c4", "minor", 4),
                         ("d2", "minor", 2)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["M1", "M2", "M3", "c4", "b3"]
    assert titles(plan.watch) == ["a2", "d2"]


def test_ac66_minor_fill_two_majors_fills_to_five_in_sort_order():
    w, d = issues_world([("M1", "major", 2), ("M2", "major", 2),
                         ("a2", "minor", 2), ("b3", "minor", 3), ("c4", "minor", 4),
                         ("d2", "minor", 2)])
    plan = w.assemble(d)
    assert titles(plan.priority) == ["M1", "M2", "c4", "b3", "a2"]
    assert titles(plan.watch) == ["d2"]


def test_ac63_prompt_contains_each_items_kind_with_its_quote(sdk):
    ev = [Evidence(1, "praise", "Food", "ZQX-alpha glorious broth"),
          Evidence(2, "complaint", "Service", "ZQX-bravo rude host"),
          Evidence(3, "praise", "Service", "ZQX-charlie kind waiter"),
          Evidence(4, "complaint", "Food", "ZQX-delta cold noodles"),
          Evidence(5, "complaint", "Wait time", "ZQX-echo hour-long wait")]
    f = sdk(reply=plan_json())
    ClaudeExtractor(api_key="sk-test").plan(ev, None)
    lines = prompt_of(f.create_calls[0]).splitlines()
    for e in ev:
        assert any(e.quote in ln and e.kind in ln for ln in lines), e
        other = "praise" if e.kind == "complaint" else "complaint"
        same = [ln for ln in lines if e.quote in ln]
        assert all(other not in ln for ln in same), e


def test_ac67_duplicate_quote_is_greedy_over_ordered_list():
    w = World()
    # review 0 is older: ids 1 ("x"), 2 ("y"); review 1 is newer: id 3 ("x")
    w.add("complaint", "x", review=0, date=D(2026, 11, 1))
    w.add("complaint", "y", review=0, date=D(2026, 11, 1))
    w.add("complaint", "x", review=1, date=D(2026, 11, 5))
    plan = w.assemble(draft([DI("m", "major", [1, 2, 3])]))
    assert plan.priority[0].review_count == 2
    assert plan.priority[0].quotes == ("x", "y")


def _style_text(html):
    import re
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.S | re.I))


PLAN_ONLY_CSS = (".issue", ".strength", ".badge", ".issue-action", "[data-severity", "priority",
                 "watch", "severity", "#summary-text", "#restaurant-type", "#priority-issues",
                 "#watch-list", "#strengths", "#no-priority-message")
PLAN_ONLY_MARKUP = ('class="issue"', 'class="strength"', "summary-text", "restaurant-type",
                    "priority-issues", "watch-list", "no-priority-message", "data-severity",
                    "issue-action")


def _without_data_payloads(html):
    """Drop only the base64 payload of data: URIs, so font bytes can't match a token by chance."""
    import re
    return re.sub(r"""(data:[^,"'()<>\s]*;base64,)[A-Za-z0-9+/=]+""", r"\1", html, flags=re.I)


@pytest.mark.parametrize("empty", [False, True])
def test_ac77_plan_none_has_no_plan_markup_or_css(empty):
    from review_insights import CategoryStat
    if empty:
        rep = make_report(total=0, positive=0, neutral=0, negative=0, average_rating=None)
    else:
        rep = make_report(praise=(CategoryStat("Food", 2, ("yum", "nice")),),
                          complaints=(CategoryStat("Wait time", 1, ("slow",)),))
    html = _without_data_payloads(render_html(rep))
    low = html.lower()
    css = _style_text(html).lower()
    for tok in PLAN_ONLY_MARKUP:
        assert tok not in low, tok
    for tok in PLAN_ONLY_CSS:
        assert tok not in css, tok
    # sanity: with a plan the markers do appear (guards against a vacuous check)
    with_plan = _without_data_payloads(render_html(make_report(plan=mk_plan())))
    assert "priority-issues" in with_plan
    assert any(t in _style_text(with_plan).lower() for t in PLAN_ONLY_CSS)


# ================================================================ AC-78 grounded recommendations
GROUNDING_RULE = ('GROUNDING RULE: Never state a fact about this restaurant (a price, a menu item, '
                  'a dish name, an amenity, opening hours, a location detail, a rating or a statistic) '
                  'unless an evidence quote states it; if a recommendation needs such a fact, tell the '
                  'owner to fill it in, for example "add your actual bowl price".')
CONTEXT_RULE = ('CONTEXT RULE: Read each quote in context, including sarcasm and comparisons; for '
                'example, "a $22 cup of flavored water" describing a soup is a complaint that the soup '
                'tastes watery and overpriced, not a complaint about a drink.')


def test_ac78_sentences_match_spec_file():
    import pathlib
    spec = (pathlib.Path(__file__).resolve().parent.parent / "specs" / "review-insights.md").read_text()
    assert GROUNDING_RULE in spec
    assert CONTEXT_RULE in spec


@pytest.mark.parametrize("rtype", [None, "sushi restaurant"])
def test_ac78_prompt_contains_grounding_rule(sdk, rtype):
    f = sdk(reply=plan_json())
    ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, rtype)
    assert GROUNDING_RULE in prompt_of(f.create_calls[0])


@pytest.mark.parametrize("rtype", [None, "sushi restaurant"])
def test_ac78_prompt_contains_context_rule(sdk, rtype):
    f = sdk(reply=plan_json())
    ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, rtype)
    assert CONTEXT_RULE in prompt_of(f.create_calls[0])


def test_ac78_still_one_call_and_max_tokens(sdk):
    f = sdk(reply=plan_json())
    ClaudeExtractor(api_key="sk-test").plan(EVIDENCE, None)
    assert len(f.create_calls) == 1
    assert f.create_calls[0]["max_tokens"] == 16000
