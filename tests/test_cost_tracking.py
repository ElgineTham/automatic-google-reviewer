"""Claude cost: ClaudeExtractor.cost_nanousd with a faked anthropic SDK, and the rows the web app
saves in `ai_costs` (specs/admin-dashboard-redesign.md: AC-4, AC-17, AC-22, and "Claude cost").

No network and no API key: `anthropic` is replaced in sys.modules.
claude-haiku-5-5 prices in nano-dollars per token: 100 in / 500 out; for a request whose input is
over 100,000 tokens, 500 in / 2,500 out. Every expected number below is worked out by hand.
"""
import json
import sqlite3
import sys
import threading
import types

import pytest

from review_insights import ClaudeExtractor, Evidence, ExtractionError

MODEL = "claude-haiku-5-5"
MENTIONS = json.dumps({"mentions": [
    {"id": 1, "category": "Food", "kind": "complaint", "quote": "cold soup"}]})
PLAN = json.dumps({"restaurant_type": "diner", "summary": "S", "issues": [], "strengths": []})
MISSING = object()


class FakeSDK:
    """Every answer carries `model` and `usage`; `queue` overrides the answers one by one."""

    def __init__(self):
        self.tokens = (1000, 2000)
        self.queue = []
        self.calls = []
        self.barrier = None
        self.lock = threading.Lock()
        outer = self

        class Anthropic:
            def __init__(self, api_key=None, **kw):
                self.messages = self

            def create(self, **kwargs):
                with outer.lock:
                    outer.calls.append(kwargs)
                    over = outer.queue.pop(0) if outer.queue else {}
                if outer.barrier is not None:
                    outer.barrier.wait(10)
                if "raises" in over:
                    raise over["raises"]
                properties = kwargs.get("output_config", {}).get("format", {}).get(
                    "schema", {}).get("properties", {})
                text = (PLAN if "restaurant_type" in properties
                        else '{"reply": "Sorry."}' if "reply" in properties else MENTIONS)
                resp = types.SimpleNamespace(
                    content=[types.SimpleNamespace(type="text", text=over.get("text", text))],
                    stop_reason=over.get("stop_reason", "end_turn"),
                    model=over.get("model", kwargs["model"]))
                if "usage" in over:
                    usage = over["usage"]
                else:
                    i, o = over.get("tokens", outer.tokens)
                    usage = types.SimpleNamespace(
                        input_tokens=i, output_tokens=o, cache_creation_input_tokens=0,
                        cache_read_input_tokens=0)
                if usage is not MISSING:
                    resp.usage = usage
                return resp

        self.module = types.ModuleType("anthropic")
        self.module.Anthropic = Anthropic


@pytest.fixture
def sdk(monkeypatch):
    fake = FakeSDK()
    monkeypatch.setitem(sys.modules, "anthropic", fake.module)
    return fake


def ext(model=MODEL):
    return ClaudeExtractor(api_key="sk-test", model=model)


METHODS = {
    "extract": lambda e: e.extract("cold soup"),
    "extract_batch": lambda e: e.extract_batch(["cold soup"]),
    "plan": lambda e: e.plan([Evidence(1, "complaint", "Food", "cold soup")], None),
    "reply": lambda e: e.reply("cold soup", 1, "Diner", "warm", "Sam"),
}


# ================================================================ the extractor
def test_contract_cost_is_zero_before_any_call(sdk):
    e = ext()
    assert e.cost_nanousd == 0 and type(e.cost_nanousd) is int
    assert sdk.calls == []


@pytest.mark.parametrize("method", METHODS)
def test_ac4_1000_in_and_2000_out_is_1100000(sdk, method):
    e = ext()
    METHODS[method](e)
    assert e.cost_nanousd == 1_100_000 and type(e.cost_nanousd) is int


def test_contract_the_total_runs_on_across_methods(sdk):
    e = ext()
    for n, run in enumerate(METHODS.values(), 1):
        run(e)
        assert e.cost_nanousd == n * 1_100_000


def test_contract_each_instance_counts_only_its_own_answers(sdk):
    a, b = ext(), ext()
    METHODS["extract"](a)
    assert (a.cost_nanousd, b.cost_nanousd) == (1_100_000, 0)


@pytest.mark.parametrize("tokens,cost", [
    ((99_999, 1000), 10_499_900),       # 99,999 x 100 + 1,000 x 500
    ((100_000, 1000), 10_500_000),
    ((100_001, 1000), 52_500_500),      # 100,001 x 500 + 1,000 x 2,500
    ((1, 200_000), 100_000_100),        # output size doesn't choose the price
    ((0, 0), 0),
])
def test_ac22_the_price_changes_above_100000_input_tokens(sdk, tokens, cost):
    sdk.tokens = tokens
    e = ext()
    METHODS["extract"](e)
    assert e.cost_nanousd == cost


def test_ac22_the_tier_is_chosen_per_request_not_on_the_total(sdk):
    sdk.tokens = (60_000, 0)
    e = ext()
    METHODS["extract"](e)
    METHODS["extract"](e)
    assert e.cost_nanousd == 12_000_000


@pytest.mark.parametrize("over", [
    {"model": "claude-unknown-9"},
    {"usage": MISSING},
    {"usage": None},
    {"usage": types.SimpleNamespace(input_tokens=None, output_tokens=5)},
    {"usage": types.SimpleNamespace(input_tokens=5, output_tokens=None)},
    {"usage": types.SimpleNamespace(input_tokens=5)},
], ids=["model", "no-usage", "null-usage", "null-in", "null-out", "no-out"])
def test_ac22_unknown_model_or_missing_counts_give_none_for_good(sdk, over):
    e = ext("claude-unknown-9" if "model" in over else MODEL)
    sdk.queue = [dict(over)]
    METHODS["extract"](e)        # the answer itself is still used
    assert e.cost_nanousd is None
    sdk.queue = [{"model": MODEL}]
    METHODS["extract"](e)
    assert e.cost_nanousd is None


def test_ac22_none_after_a_good_answer(sdk):
    e = ext()
    METHODS["extract"](e)
    sdk.queue = [{"usage": MISSING}]
    METHODS["extract"](e)
    assert e.cost_nanousd is None


@pytest.mark.parametrize("over", [
    {"stop_reason": "refusal"}, {"stop_reason": "max_tokens"}, {"text": "not json"},
], ids=["refused", "cut-off", "unreadable"])
@pytest.mark.parametrize("method", METHODS)
def test_contract_answers_that_are_thrown_away_are_still_counted(sdk, method, over):
    sdk.queue = [over]
    e = ext()
    with pytest.raises(ExtractionError):
        METHODS[method](e)
    assert e.cost_nanousd == 1_100_000


@pytest.mark.parametrize("method", METHODS)
def test_contract_a_request_without_an_answer_adds_nothing(sdk, method):
    e = ext()
    sdk.queue = [{"raises": RuntimeError("network down")}]
    with pytest.raises(ExtractionError):
        METHODS[method](e)
    assert e.cost_nanousd == 0
    METHODS[method](e)
    sdk.queue = [{"raises": RuntimeError("network down")}]
    with pytest.raises(ExtractionError):
        METHODS[method](e)
    assert e.cost_nanousd == 1_100_000


def test_contract_no_api_call_costs_nothing(sdk):
    e = ext()
    assert e.extract_batch([]) == []
    with pytest.raises(ValueError):
        e.reply("x", 1, "Diner", "angry", "Sam")
    assert (e.cost_nanousd, sdk.calls) == (0, [])


def test_ac4_four_parallel_batches_and_a_plan_add_up_exactly(sdk):
    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)     # make a lost update likely if the sum isn't protected
    try:
        for _ in range(50):
            e = ext()
            sdk.barrier = threading.Barrier(4)
            sdk.queue = [{"tokens": t} for t in ((1, 2), (30, 40), (500, 600), (7000, 8000))]
            threads = [threading.Thread(target=METHODS["extract_batch"], args=(e,))
                       for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(15)
            sdk.barrier = None
            METHODS["plan"](e)
            # in 7,531 and out 8,642, plus the plan's 1,000 and 2,000
            assert e.cost_nanousd == 753_100 + 4_321_000 + 1_100_000
    finally:
        sys.setswitchinterval(old)


# ================================================================ the web app
pytest.importorskip("fastapi")

from review_insights import MissingAPIKeyError  # noqa: E402
from review_insights.web import create_app  # noqa: E402

from test_web_auth import Clock, Env, cli, db, err, upload  # noqa: E402,F401
from test_web_replies import ReplyExtractor, make_report, neg, DRAFT_502  # noqa: E402
from dashboard_world import at, cost_rows, dashboard  # noqa: E402

NOW = at(2026, 12, 23, 16, 5)
STAMP = "2026-12-24T00:05:00Z"


class Costly(ReplyExtractor):
    """A fake with `cost_nanousd`; each call adds what the test says."""

    def __init__(self, env):
        super().__init__()
        self.env = env
        self.cost_nanousd = 0

    def _spend(self, amount):
        if amount is None or self.cost_nanousd is None:
            self.cost_nanousd = None
        else:
            self.cost_nanousd += amount

    def extract_batch(self, texts):
        self._spend(self.env.batch_cost)
        if self.env.fail is not None:
            raise self.env.fail
        return super().extract_batch(texts)

    def plan(self, evidence, restaurant_type):
        self._spend(self.env.plan_cost)
        return super().plan(evidence, restaurant_type)

    def reply(self, *args, **kwargs):
        self._spend(self.env.reply_cost)
        if self.env.reply_fail is not None:
            raise self.env.reply_fail
        return super().reply(*args, **kwargs)


class CostEnv(Env):
    def __init__(self, db, clock, cli, kind=None):
        self.db, self.clock, self.cli = db, clock, cli
        self._admin = None
        self.batch_cost, self.plan_cost, self.reply_cost = 1000, 200, 30
        self.fail = self.reply_fail = self.factory_error = None

        def factory():
            if self.factory_error is not None:
                raise self.factory_error
            return kind() if kind else Costly(self)

        self.app = create_app(db, extractor_factory=factory, run_jobs_inline=True, now=clock)


@pytest.fixture
def clock():
    return Clock(NOW)


@pytest.fixture
def env(db, clock, cli):
    return CostEnv(db, clock, cli)


def test_ac4_a_finished_reports_cost_appears_on_its_row_and_in_the_month(env, db):
    c, user = env.owner()
    rid = make_report(c)
    assert cost_rows(db) == [(user["id"], rid, "report", 1200, STAMP)]
    body = dashboard(env.admin())
    assert [r["cost_nanousd"] for r in body["reports"]] == [1200]
    assert [r["cost_nanousd"] for r in body["latest"]] == [1200]
    assert body["cost"] == {"reports_nanousd": 1200, "drafts_nanousd": 0, "unknown": 0}


def test_contract_two_reports_and_the_admins_own_add_up(env, db):
    admin = env.admin()
    c, _ = env.owner()
    make_report(c)
    env.batch_cost = 5_000_000
    make_report(admin)
    assert dashboard(admin)["cost"]["reports_nanousd"] == 1200 + 5_000_200
    assert [r[3] for r in cost_rows(db)] == [1200, 5_000_200]


@pytest.mark.parametrize("error", [ExtractionError("cut"), RuntimeError("boom")],
                         ids=["extraction", "crash"])
def test_contract_a_failed_report_saves_one_row(env, db, error):
    c, user = env.owner()
    env.fail = error
    r = upload(c)
    assert r.json()["status"] == "failed", r.text
    assert cost_rows(db) == [(user["id"], r.json()["id"], "report", 1000, STAMP)]
    body = dashboard(env.admin())
    assert body["reports"][0]["cost_nanousd"] == 1000
    assert body["cost"] == {"reports_nanousd": 1000, "drafts_nanousd": 0, "unknown": 0}


def test_ac22_an_unknown_cost_is_null_and_counted(env, db):
    c, _ = env.owner()
    env.plan_cost = None
    make_report(c)
    assert [r[3] for r in cost_rows(db)] == [None]
    body = dashboard(env.admin())
    assert body["reports"][0]["cost_nanousd"] is None
    assert body["cost"] == {"reports_nanousd": 0, "drafts_nanousd": 0, "unknown": 1}


def test_contract_an_extractor_without_the_attribute_saves_no_row(db, clock, cli):
    env = CostEnv(db, clock, cli, kind=ReplyExtractor)
    c, _ = env.owner()
    rid = make_report(c)
    assert c.post(f"/api/reviews/{neg(c, rid)['reviews'][0]['id']}/draft").status_code == 200
    assert cost_rows(db) == []
    body = dashboard(env.admin())
    assert body["reports"][0]["cost_nanousd"] is None
    assert body["cost"] == {"reports_nanousd": 0, "drafts_nanousd": 0, "unknown": 1}


def test_contract_one_row_per_draft_attempt_at_the_current_time(env, db, clock):
    c, user = env.owner()
    rid = make_report(c)
    first, second = [r["id"] for r in neg(c, rid)["reviews"]][:2]
    clock.t = NOW + 86_400
    assert c.post(f"/api/reviews/{first}/draft").status_code == 200
    env.reply_cost = 45
    assert c.post(f"/api/reviews/{first}/draft").status_code == 200
    env.reply_cost = None
    assert c.post(f"/api/reviews/{second}/draft").status_code == 200
    later = "2026-12-25T00:05:00Z"
    assert cost_rows(db)[1:] == [(user["id"], rid, "draft", 30, later),
                                 (user["id"], rid, "draft", 45, later),
                                 (user["id"], rid, "draft", None, later)]
    body = dashboard(env.admin())
    assert body["cost"] == {"reports_nanousd": 1200, "drafts_nanousd": 75, "unknown": 0}
    # literal reading: a report's row shows the report's own cost, not its drafts
    assert body["reports"][0]["cost_nanousd"] == 1200


@pytest.mark.parametrize("error,status", [(ExtractionError("cut"), 502), (RuntimeError("x"), 500)],
                         ids=["extraction", "crash"])
def test_contract_a_failed_draft_that_reached_claude_is_saved(env, db, error, status):
    c, user = env.owner()
    rid = make_report(c)
    env.reply_fail = error
    r = c.post(f"/api/reviews/{neg(c, rid)['reviews'][0]['id']}/draft")
    assert r.status_code == status, r.text
    assert cost_rows(db)[1:] == [(user["id"], rid, "draft", 30, STAMP)]


def test_contract_attempts_that_never_reach_claude_save_nothing(env, db):
    c, _ = env.owner()
    rid = make_report(c)
    review = neg(c, rid)["reviews"][0]["id"]
    other, _ = env.owner(email="other@example.com")
    before = cost_rows(db)
    assert other.post(f"/api/reviews/{review}/draft").status_code == 404
    assert c.post("/api/reviews/999999/draft").status_code == 404
    env.factory_error = MissingAPIKeyError("no key")
    assert c.post(f"/api/reviews/{review}/draft").status_code == 503
    assert cost_rows(db) == before


def test_contract_month_cost_uses_each_rows_own_date(env, clock):
    clock.t = at(2026, 11, 30, 23, 59, 59)
    c, _ = env.owner()
    rid = make_report(c, rows=[("2026-11-20", 1, "bad")], end="2026-11-30")
    review = neg(c, rid)["reviews"][0]["id"]
    admin = env.admin()
    assert dashboard(admin)["cost"] == {"reports_nanousd": 1200, "drafts_nanousd": 0, "unknown": 0}
    clock.t += 1
    assert c.post(f"/api/reviews/{review}/draft").status_code == 200
    assert dashboard(admin)["cost"] == {"reports_nanousd": 0, "drafts_nanousd": 30, "unknown": 0}


def _block_costs(db):
    conn = sqlite3.connect(db)
    conn.execute("CREATE TRIGGER no_costs BEFORE INSERT ON ai_costs "
                 "BEGIN SELECT RAISE(ABORT, 'disk says no'); END")
    conn.commit()
    conn.close()


def test_ac17_a_report_and_a_draft_finish_when_saving_the_cost_fails(env, db):
    c, _ = env.owner()
    _block_costs(db)
    rid = make_report(c)                     # asserts status == done
    assert c.get(f"/api/reports/{rid}/html").status_code == 200
    reviews = neg(c, rid)["reviews"]
    assert reviews
    r = c.post(f"/api/reviews/{reviews[0]['id']}/draft")
    assert r.status_code == 200 and r.json()["draft"], r.text
    assert cost_rows(db) == []
    assert dashboard(env.admin())["cost"]["unknown"] == 1


def test_ac17_a_failed_report_keeps_its_own_reason_and_a_failed_draft_its_answer(env, db):
    c, _ = env.owner()
    rid = make_report(c)
    review = neg(c, rid)["reviews"][0]["id"]
    _block_costs(db)
    env.reply_fail = ExtractionError("cut")
    err(c.post(f"/api/reviews/{review}/draft"), 502, DRAFT_502)
    env.fail = ExtractionError("Claude's reply was cut off")
    r = upload(c)
    assert (r.json()["status"], r.json()["error"]) == ("failed", "Claude's reply was cut off")


def _web_with_real_extractor(db, clock, cli):
    env = Env(db, clock, cli)
    env.app = create_app(db, extractor_factory=ext, run_jobs_inline=True, now=clock)
    return env


HUNDRED = b"date,rating,text\n" + b"".join(
    b"2026-12-10,1,cold soup %d\n" % i for i in range(100))


def test_ac4_real_extractor_in_the_app_four_batches_and_a_plan(db, clock, cli, sdk):
    env = _web_with_real_extractor(db, clock, cli)
    admin = env.admin()
    r = upload(admin, content=HUNDRED)
    assert r.json()["status"] == "done", r.text
    assert len(sdk.calls) == 5              # 100 reviews are 4 batches of at most 30, and 1 plan
    body = dashboard(admin)
    assert body["reports"][0]["cost_nanousd"] == 5_500_000
    assert body["cost"] == {"reports_nanousd": 5_500_000, "drafts_nanousd": 0, "unknown": 0}

    review = neg(admin, r.json()["id"])["reviews"][0]["id"]
    assert admin.post(f"/api/reviews/{review}/draft").status_code == 200
    assert dashboard(admin)["cost"]["drafts_nanousd"] == 1_100_000


@pytest.mark.parametrize("tokens,cost", [((1000, 2000), 1_100_000), ((100_001, 0), 50_000_500)])
def test_ac22_a_model_name_with_a_date_ending_has_the_same_price(sdk, tokens, cost):
    """Clarification 5."""
    sdk.tokens = tokens
    e = ext(MODEL + "-20261001")
    METHODS["extract"](e)
    assert e.cost_nanousd == cost
