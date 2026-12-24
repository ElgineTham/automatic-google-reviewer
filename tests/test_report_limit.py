"""Monthly report count and limit, backend (specs/monthly-report-limit.md, AC-1..AC-6, AC-9..AC-11,
AC-14..AC-20, plus the API contract).

Black-box: the HTTP API, the admin CLI and raw sqlite3 access to the temporary database. All times
come from the injectable `now` clock. The extractors are fakes; no network, no API key.
"""
import datetime as dt
import sqlite3
import sys
import threading
import time
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("fastapi")

import review_insights.convert  # noqa: E402
from review_insights import ExtractionError, MissingAPIKeyError  # noqa: E402

from test_web_auth import (  # noqa: E402,F401
    ADMIN_EMAIL, ADMIN_PW, ADMIN_REQ, BUSY_MSG, NOT_LOGGED_IN, OWNER_EMAIL, OWNER_PW, THIRTY_DAYS,
    Clock, Env, cli, db, err, iso, upload,
)
from test_web_api import (  # noqa: E402
    DAYS_MSG, DATE_MSG, EMPTY_MSG, EXT_MSG, FILE_MSG, KEY_MSG, NAME_MSG, SIZE_MSG, TYPE_MSG,
    PlanningExtractor, submit, wait_for,
)
from test_admin_owners import (  # noqa: E402,F401
    KEYS as OLD_OWNER_KEYS, add_report, by_email, dump, signup, template, traced_get,
)

SEATTLE = ZoneInfo("America/Los_Angeles")
OWNER_KEYS = OLD_OWNER_KEYS | {"month_count", "report_limit"}
LIMIT_MSG = "Enter a whole number from 1 to 100."
NO_OWNER = "Owner not found."
BAD_CSV = b"date,rating,text\nnot-a-date,99,\n"


def at(*parts):
    """Unix seconds of a Seattle wall-clock time."""
    return dt.datetime(*parts, tzinfo=SEATTLE).timestamp()


def used_up(limit, month, next_first):
    if limit == 1:
        return (f"You've used your 1 report for {month}. "
                f"You can make more on {next_first}.")
    return f"You've used all {limit} reports for {month}. You can make more on {next_first}."


DECEMBER_5 = used_up(5, "December", "January 1")


# ------------------------------------------------------------------ fakes
class Spy(PlanningExtractor):
    """Records extract_batch and plan calls; can sleep, block or fail."""

    def __init__(self, env):
        super().__init__()
        self.env = env

    def extract_batch(self, texts):
        env = self.env
        env.batches.append(self)
        env.started.set()
        if env.delay:
            time.sleep(env.delay)
        if env.gate is not None:
            env.gate.wait(10)
        if env.advance_in_job:
            env.clock.t += env.advance_in_job
        if env.fail_with is not None:
            raise env.fail_with
        return super().extract_batch(texts)

    def plan(self, evidence, restaurant_type):
        self.env.plans.append(self)
        return super().plan(evidence, restaurant_type)


class LimitEnv(Env):
    """Env that counts extractor factory calls and hands out a new recording extractor each time."""

    def __init__(self, db, clock, cli, inline=True):
        self.db, self.clock, self.cli = db, clock, cli
        self._admin = None
        self.made, self.batches, self.plans = [], [], []
        self.factory_calls = 0
        self.factory_error = None
        self.on_factory = None
        self.fail_with = None
        self.gate = None
        self.delay = 0
        self.advance_in_job = 0
        self.started = threading.Event()

        def factory():
            self.factory_calls += 1
            if self.factory_error is not None:
                raise self.factory_error
            spy = Spy(self)
            self.made.append(spy)
            hook, self.on_factory = self.on_factory, None
            if hook:
                hook()
            return spy

        from review_insights.web import create_app
        self.app = create_app(db, extractor_factory=factory, run_jobs_inline=inline, now=clock)


@pytest.fixture
def clock():
    return Clock(at(2026, 12, 10, 12, 0, 0))


@pytest.fixture
def env(db, clock, cli):
    return LimitEnv(db, clock, cli)


@pytest.fixture
def bg(db, clock, cli):
    """Background jobs; any gate is released at teardown."""
    e = LimitEnv(db, clock, cli, inline=False)
    yield e
    if e.gate is not None:
        e.gate.set()


# ------------------------------------------------------------------ helpers
def usage(c):
    r = c.get("/api/usage")
    assert r.status_code == 200, r.text
    return r.json()


def counts(c):
    u = usage(c)
    return u["used"], u["limit"], u["remaining"]


def make(c, n=1):
    """Make n reports that must all finish."""
    out = []
    for _ in range(n):
        r = upload(c)
        assert r.status_code == 202, r.text
        assert r.json()["status"] == "done", r.text
        out.append(r.json())
    return out


def rows(db_path):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0]
    finally:
        conn.close()


def reuse_admin(new_env, old_env):
    """Sessions live in the database, so the admin stays logged in on a second app."""
    c = new_env.client()
    c.headers["Cookie"] = old_env.admin().headers["Cookie"]
    new_env._admin = c


def owners(env):
    r = env.admin().get("/api/admin/owners")
    assert r.status_code == 200, r.text
    return r.json()


def owner_row(env, owner_id):
    (o,) = [o for o in owners(env) if o["id"] == owner_id]
    return o


def put_limit(client, owner_id, limit):
    return client.put(f"/api/admin/owners/{owner_id}/limit", json={"limit": limit})


def set_limit(env, owner_id, limit):
    r = put_limit(env.admin(), owner_id, limit)
    assert r.status_code == 200, r.text
    assert r.json()["report_limit"] == limit
    return r.json()


def put_raw(client, owner_id, content):
    return client.put(f"/api/admin/owners/{owner_id}/limit", content=content,
                      headers={"content-type": "application/json"})


def wait_all(c, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        items = c.get("/api/reports").json()
        if all(i["status"] != "running" for i in items):
            return items
        time.sleep(0.02)
    raise AssertionError("jobs did not finish")


# ================================================================ AC-1 / GET /api/usage
def test_ac1_new_owner_then_one_report(env):
    c, _ = env.owner()
    assert usage(c) == {"used": 0, "limit": 5, "remaining": 5, "resets_on": "2027-01-01"}
    make(c)
    u = usage(c)
    assert u == {"used": 1, "limit": 5, "remaining": 4, "resets_on": "2027-01-01"}
    assert [type(u[k]) for k in ("used", "limit", "remaining", "resets_on")] == [int, int, int, str]


def test_ac1_database_column_and_default_for_new_owners(env, db):
    env.owner()
    signup(env, "pending@example.com")
    conn = sqlite3.connect(db)
    cols = {c[1]: c for c in conn.execute("PRAGMA table_info(users)")}
    limits = [r[0] for r in conn.execute("SELECT report_limit FROM users WHERE role = 'owner'")]
    conn.close()
    assert "report_limit" in cols
    _, _, col_type, not_null, default, _ = cols["report_limit"]
    assert (col_type.upper(), not_null, str(default)) == ("INTEGER", 1, "5")
    assert limits == [5, 5]


def test_contract_usage_requires_login(env):
    err(env.client().get("/api/usage"), 401, NOT_LOGGED_IN)
    c = env.client()
    c.headers["Cookie"] = "session=" + "x" * 43
    err(c.get("/api/usage"), 401, NOT_LOGGED_IN)


def test_contract_usage_expired_session_is_401(env, clock):
    c, _ = env.owner()
    clock.t += THIRTY_DAYS
    err(c.get("/api/usage"), 401, NOT_LOGGED_IN)


def test_contract_usage_is_per_owner_and_has_no_side_effects(env, db, add_report):
    a, ua = env.owner("a@example.com")
    b, _ = env.owner("b@example.com")
    make(a, 2)
    make(env.admin())
    add_report(db, None, "done", iso(env.clock.t))
    before = dump(db)
    assert counts(a) == (2, 5, 3)
    assert counts(b) == (0, 5, 5)
    assert counts(a) == (2, 5, 3)
    assert dump(db) == before


def test_contract_created_and_finished_at_come_from_the_clock(env, clock):
    c, _ = env.owner()
    start = clock.t
    env.advance_in_job = 125
    r = upload(c).json()
    assert r["status"] == "done"
    assert r["created_at"] == iso(start)
    assert r["finished_at"] == iso(start + 125)


def test_contract_failed_report_finished_at_comes_from_the_clock(env, clock):
    c, _ = env.owner()
    start = clock.t
    env.advance_in_job = 60
    env.fail_with = ExtractionError("model reply cut off")
    r = upload(c).json()
    assert r["status"] == "failed"
    assert (r["created_at"], r["finished_at"]) == (iso(start), iso(start + 60))


# ================================================================ AC-2
def test_ac2_fifth_works_sixth_is_429_and_touches_nothing(env, db, monkeypatch):
    c, _ = env.owner()
    make(c, 5)
    assert counts(c) == (5, 5, 0)
    before = dump(db)
    factory_calls, batches, plans = env.factory_calls, len(env.batches), len(env.plans)
    converted = []
    real = review_insights.convert.convert_file

    def spy_convert(*a, **k):
        converted.append(1)
        return real(*a, **k)

    patch_convert(monkeypatch, real, spy_convert)
    err(upload(c), 429, DECEMBER_5)
    assert rows(db) == 5
    assert (env.factory_calls, len(env.batches), len(env.plans)) == (factory_calls, batches, plans)
    assert converted == []
    assert dump(db) == before
    assert counts(c) == (5, 5, 0)


def patch_convert(monkeypatch, real, replacement):
    """Replace convert_file wherever the package has bound it."""
    for name, mod in list(sys.modules.items()):
        if name.startswith("review_insights"):
            for attr, value in list(vars(mod).items()):
                if value is real:
                    monkeypatch.setattr(mod, attr, replacement)


@pytest.mark.parametrize("now,month,next_first", [
    ((2026, 12, 10, 12), "December", "January 1"),
    ((2026, 7, 15, 12), "July", "August 1"),
    ((2027, 1, 1, 0), "January", "February 1"),
    # already January / August in UTC, still December / July in Seattle
    ((2026, 12, 31, 23, 59, 59), "December", "January 1"),
    ((2026, 7, 31, 23, 59, 59), "July", "August 1"),
])
@pytest.mark.parametrize("limit", [1, 2])
def test_ac2_message_names_the_seattle_month(env, clock, now, month, next_first, limit):
    clock.t = at(*now)
    c, user = env.owner()
    set_limit(env, user["id"], limit)
    make(c, limit)
    err(upload(c), 429, used_up(limit, month, next_first))


def test_ac2_429_comes_before_the_missing_api_key(env, db):
    c, _ = env.owner()
    make(c, 5)
    env.factory_error = MissingAPIKeyError("no key")
    calls = env.factory_calls
    err(upload(c), 429, DECEMBER_5)
    assert env.factory_calls == calls
    assert rows(db) == 5


# ================================================================ AC-3
def test_ac3_failed_reports_do_not_count(env):
    c, _ = env.owner()
    make(c, 4)
    env.fail_with = ExtractionError("model reply cut off")
    for _ in range(3):
        r = upload(c)
        assert r.status_code == 202 and r.json()["status"] == "failed", r.text
    assert counts(c) == (4, 5, 1)
    env.fail_with = None
    make(c)
    assert counts(c) == (5, 5, 0)
    err(upload(c), 429, DECEMBER_5)


def test_ac3_unexpected_job_error_does_not_count(env):
    c, _ = env.owner()
    env.fail_with = RuntimeError("boom")
    assert upload(c).json()["status"] == "failed"
    assert counts(c) == (0, 5, 5)


def test_ac3_running_report_counts_at_once(bg):
    c, user = bg.owner()
    bg.gate = threading.Event()
    r = upload(c)
    assert r.status_code == 202 and r.json()["status"] == "running", r.text
    assert counts(c) == (1, 5, 4)
    assert owner_row(bg, user["id"])["month_count"] == 1
    assert owner_row(bg, user["id"])["report_count"] == 0
    bg.gate.set()
    assert wait_for(c, r.json()["id"])["status"] == "done"
    assert counts(c) == (1, 5, 4)


def test_ac3_running_report_that_fails_is_given_back(bg):
    c, _ = bg.owner()
    bg.gate = threading.Event()
    bg.fail_with = ExtractionError("cut off")
    rid = upload(c).json()["id"]
    assert counts(c) == (1, 5, 4)
    bg.gate.set()
    assert wait_for(c, rid)["status"] == "failed"
    assert counts(c) == (0, 5, 5)


@pytest.mark.parametrize("refusal", ["invalid field", "conversion", "no key", "busy"])
def test_contract_a_refused_request_uses_nothing(bg, db, refusal):
    c, _ = bg.owner()
    other, _ = bg.owner("other@example.com")
    first = upload(c).json()["id"]
    assert wait_for(c, first)["status"] == "done"
    if refusal == "invalid field":
        err(submit(c, days=0), 400, DAYS_MSG)
    elif refusal == "conversion":
        err(upload(c, content=BAD_CSV), 400, EMPTY_MSG)
    elif refusal == "no key":
        bg.factory_error = MissingAPIKeyError("no key")
        err(upload(c), 503, KEY_MSG)
    else:
        bg.gate = threading.Event()
        assert upload(other).status_code == 202
        err(upload(c), 409, BUSY_MSG)
    assert counts(c) == (1, 5, 4)


# ================================================================ AC-4 / PUT limit
def test_ac4_raise_to_6_lets_that_owner_make_one_more(env):
    a, ua = env.owner("a@example.com", business_name="A Place")
    b, ub = env.owner("b@example.com")
    make(a, 5)
    make(b, 5)
    listed = owner_row(env, ua["id"])
    r = put_limit(env.admin(), ua["id"], 6)
    assert r.status_code == 200, r.text
    assert set(r.json()) == OWNER_KEYS
    assert r.json() == {**listed, "report_limit": 6}
    assert r.json() == owner_row(env, ua["id"])
    assert owner_row(env, ub["id"])["report_limit"] == 5
    assert counts(a) == (5, 6, 1)
    assert counts(b) == (5, 5, 0)
    make(a)
    err(upload(a), 429, used_up(6, "December", "January 1"))
    err(upload(b), 429, DECEMBER_5)


@pytest.mark.parametrize("status", ["pending", "rejected", "approved"])
def test_ac4_put_works_for_any_owner_status(env, status):
    oid = signup(env, "a@example.com")
    if status == "approved":
        env.approve("a@example.com")
    elif status == "rejected":
        env.reject("a@example.com", "Not a restaurant")
    before = owner_row(env, oid)
    r = put_limit(env.admin(), oid, 42)
    assert r.status_code == 200, r.text
    assert r.json() == {**before, "report_limit": 42}
    assert owner_row(env, oid) == {**before, "report_limit": 42}


def test_ac4_limit_persists_across_restart(db, clock, cli):
    first = LimitEnv(db, clock, cli)
    c, user = first.owner()
    set_limit(first, user["id"], 9)
    second = LimitEnv(db, clock, cli)
    c2 = second.client()
    assert second.login(c2).status_code == 200
    assert counts(c2) == (0, 9, 9)


# ================================================================ AC-5
def test_ac5_month_count_matches_used_and_report_count_is_all_time(env, db, add_report):
    a, ua = env.owner("a@example.com")
    b, ub = env.owner("b@example.com")
    none_id = signup(env, "none@example.com")
    for stamp in ("2026-10-05T12:00:00Z", "2026-11-05T12:00:00Z", "2025-12-10T12:00:00Z"):
        add_report(db, ua["id"], "done", stamp)
    add_report(db, ua["id"], "failed", "2026-12-02T12:00:00Z")
    add_report(db, ub["id"], "running", "2026-12-02T12:00:00Z")
    add_report(db, ub["id"], "running", "2026-11-02T12:00:00Z")
    add_report(db, None, "done", "2026-12-02T12:00:00Z")
    make(a, 2)
    make(b, 1)
    listed = {o["id"]: o for o in owners(env)}
    assert set(listed) == {ua["id"], ub["id"], none_id}
    for o in listed.values():
        assert set(o) == OWNER_KEYS
        assert type(o["month_count"]) is int and type(o["report_limit"]) is int
    got = {i: (o["month_count"], o["report_count"], o["report_limit"]) for i, o in listed.items()}
    assert got == {ua["id"]: (2, 5, 5), ub["id"]: (2, 1, 5), none_id: (0, 0, 5)}
    assert usage(a)["used"] == 2
    assert usage(b)["used"] == 2


# ================================================================ AC-6
def test_ac6_admin_has_no_limit(env):
    admin = env.admin()
    assert usage(admin) == {"used": 0, "limit": None, "remaining": None, "resets_on": "2027-01-01"}
    make(admin, 7)
    assert usage(admin) == {"used": 7, "limit": None, "remaining": None, "resets_on": "2027-01-01"}


def test_ac6_admin_used_counts_only_own_done_or_running_of_this_month(env, db, add_report):
    c, _ = env.owner()
    make(c, 2)
    admin = env.admin()
    admin_id = admin.get("/api/auth/me").json()["id"]
    add_report(db, admin_id, "done", "2026-11-15T12:00:00Z")
    add_report(db, admin_id, "failed", "2026-12-05T12:00:00Z")
    add_report(db, admin_id, "running", "2026-12-05T12:00:00Z")
    add_report(db, None, "done", "2026-12-05T12:00:00Z")
    make(admin)
    assert usage(admin)["used"] == 2


# ================================================================ AC-9
@pytest.mark.parametrize("body", [
    b'{"limit": 0}', b'{"limit": 101}', b'{"limit": -1}', b'{"limit": 5.0}', b'{"limit": 2.5}',
    b'{"limit": "5"}', b'{"limit": true}', b'{"limit": false}', b'{"limit": null}',
    b'{"limit": [5]}', b'{"limit": {}}', b'{"limit": 100000000000000000000}', b"{}",
    b'{"Limit": 8}', b"[]", b"[8]", b"8", b'"8"', b"null", b"{not json", b"",
])
def test_ac9_invalid_limit_is_400_and_changes_nothing(env, db, body):
    c, user = env.owner()
    set_limit(env, user["id"], 7)
    before = dump(db)
    err(put_raw(env.admin(), user["id"], body), 400, LIMIT_MSG)
    assert dump(db) == before
    assert usage(c)["limit"] == 7


@pytest.mark.parametrize("limit", [1, 100])
def test_ac9_boundaries_are_accepted(env, limit):
    c, user = env.owner()
    assert set_limit(env, user["id"], limit)["report_limit"] == limit
    assert counts(c) == (0, limit, limit)


# ================================================================ AC-10
BODIES = [b'{"limit": 8}', b'{"limit": 0}', b"[]", b"{not json"]


@pytest.mark.parametrize("body", BODIES)
def test_ac10_not_logged_in_is_401(env, db, body):
    _, user = env.owner()
    before = dump(db)
    for target in (user["id"], 999999, "abc"):
        err(put_raw(env.client(), target, body), 401, NOT_LOGGED_IN)
    assert dump(db) == before


def test_ac10_expired_owner_session_is_401(env, clock):
    c, user = env.owner()
    clock.t += THIRTY_DAYS
    err(put_limit(c, user["id"], 8), 401, NOT_LOGGED_IN)


@pytest.mark.parametrize("body", BODIES)
def test_ac10_owner_is_403_even_for_own_id(env, db, body):
    c, user = env.owner()
    before = dump(db)
    for target in (user["id"], 999999, "abc"):
        err(put_raw(c, target, body), 403, ADMIN_REQ)
    assert dump(db) == before
    assert usage(c)["limit"] == 5


@pytest.mark.parametrize("body", BODIES)
@pytest.mark.parametrize("target", ["999999", "abc", "admin", "0", "-1", "1.5",
                                    "99999999999999999999"])
def test_ac10_not_an_owner_is_404_even_with_an_invalid_body(env, db, target, body):
    env.owner()
    admin = env.admin()
    if target == "admin":
        target = admin.get("/api/auth/me").json()["id"]
    before = dump(db)
    err(put_raw(admin, target, body), 404, NO_OWNER)
    assert dump(db) == before


# ================================================================ AC-11
@pytest.mark.parametrize("kwargs,message", [
    (dict(name="   "), NAME_MSG),
    (dict(name="n" * 101), NAME_MSG),
    (dict(restaurant_type="t" * 101), TYPE_MSG),
    (dict(end_date="2026-13-01"), DATE_MSG),
    (dict(days=0), DAYS_MSG),
    (dict(file=None), FILE_MSG),
    (dict(file=("reviews.txt", None)), EXT_MSG),
    (dict(file=("reviews.csv", b"x" * 5_242_881)), SIZE_MSG),
], ids=["blank name", "long name", "long type", "date", "days", "no file", "extension", "size"])
def test_ac11_invalid_field_at_the_limit_is_still_400(env, db, kwargs, message):
    c, _ = env.owner()
    make(c, 5)
    err(submit(c, **kwargs), 400, message)
    assert rows(db) == 5


def test_ac11_429_comes_before_conversion(env, db):
    c, _ = env.owner()
    make(c, 5)
    err(upload(c, content=BAD_CSV), 429, DECEMBER_5)
    assert rows(db) == 5


def test_ac11_anonymous_is_401_before_everything(env):
    err(upload(env.client()), 401, NOT_LOGGED_IN)
    err(submit(env.client(), days=0), 401, NOT_LOGGED_IN)


def test_ac11_at_limit_while_someone_elses_report_runs_is_429_not_409(bg, db):
    c, user = bg.owner()
    other, _ = bg.owner("other@example.com")
    set_limit(bg, user["id"], 1)
    first = upload(c).json()["id"]
    assert wait_for(c, first)["status"] == "done"
    bg.gate = threading.Event()
    assert upload(other).status_code == 202
    calls = bg.factory_calls
    err(upload(c), 429, used_up(1, "December", "January 1"))
    assert bg.factory_calls == calls
    assert rows(db) == 2


def test_ac11_own_running_report_uses_the_last_one_so_429_not_409(bg, db):
    c, _ = bg.owner()
    for _ in range(4):
        rid = upload(c).json()["id"]
        assert wait_for(c, rid)["status"] == "done"
    bg.gate = threading.Event()
    assert upload(c).json()["status"] == "running"
    err(upload(c), 429, DECEMBER_5)
    assert rows(db) == 5


def test_ac11_below_the_limit_busy_is_still_409(bg):
    c, _ = bg.owner()
    bg.gate = threading.Event()
    assert upload(c).status_code == 202
    err(upload(c), 409, BUSY_MSG)
    assert counts(c) == (1, 5, 4)


# ================================================================ AC-14
@pytest.mark.parametrize("last_second,utc,next_resets", [
    ((2026, 12, 31, 23, 59, 59), "2027-01-01T07:59:59Z", "2027-02-01"),  # winter, UTC-8
    ((2026, 7, 31, 23, 59, 59), "2026-08-01T06:59:59Z", "2026-09-01"),   # summer, UTC-7
    ((2027, 3, 31, 23, 59, 59), "2027-04-01T06:59:59Z", "2027-05-01"),   # month starts in PST
    ((2026, 11, 30, 23, 59, 59), "2026-12-01T07:59:59Z", "2027-01-01"),  # month starts in PDT
    ((2027, 2, 28, 23, 59, 59), "2027-03-01T07:59:59Z", "2027-04-01"),
    ((2026, 10, 31, 23, 59, 59), "2026-11-01T06:59:59Z", "2026-12-01"),
])
@pytest.mark.parametrize("fraction", [0.0, 0.9])
def test_ac14_last_second_of_the_month_and_the_next(env, clock, last_second, utc, next_resets,
                                                     fraction):
    clock.t = at(*last_second) + fraction
    c, user = env.owner()
    set_limit(env, user["id"], 1)
    (report,) = make(c)
    assert report["created_at"] == utc
    assert counts(c) == (1, 1, 0)
    assert owner_row(env, user["id"])["month_count"] == 1
    assert upload(c).status_code == 429

    clock.t = at(*last_second) + 1
    assert usage(c) == {"used": 0, "limit": 1, "remaining": 1, "resets_on": next_resets}
    assert owner_row(env, user["id"])["month_count"] == 0
    assert owner_row(env, user["id"])["report_count"] == 1
    make(c)
    assert counts(c) == (1, 1, 0)


@pytest.mark.parametrize("now,before,first", [
    ((2026, 12, 15, 12), "2026-12-01T07:59:59Z", "2026-12-01T08:00:00Z"),
    ((2026, 7, 15, 12), "2026-07-01T06:59:59Z", "2026-07-01T07:00:00Z"),
])
def test_ac14_stored_reports_around_the_start_of_the_month(env, db, clock, add_report, now,
                                                            before, first):
    clock.t = at(*now)
    c, user = env.owner()
    add_report(db, user["id"], "done", before)
    assert usage(c)["used"] == 0
    assert owner_row(env, user["id"])["month_count"] == 0
    add_report(db, user["id"], "done", first)
    assert usage(c)["used"] == 1
    assert owner_row(env, user["id"])["month_count"] == 1


@pytest.mark.parametrize("now,resets_on", [
    ((2026, 12, 1, 0, 0, 0), "2027-01-01"),
    ((2026, 12, 31, 23, 59, 59), "2027-01-01"),
    ((2027, 1, 1, 0, 0, 0), "2027-02-01"),
    ((2026, 7, 31, 23, 59, 59), "2026-08-01"),
    ((2026, 8, 1, 0, 0, 0), "2026-09-01"),
])
def test_ac14_resets_on_is_the_first_of_next_seattle_month(env, clock, now, resets_on):
    clock.t = at(*now)
    c, _ = env.owner()
    assert usage(c)["resets_on"] == resets_on
    assert usage(env.admin())["resets_on"] == resets_on


# ================================================================ AC-15
def test_ac15_full_in_december_has_five_in_january(env, clock):
    clock.t = at(2026, 12, 20, 12)
    c, user = env.owner()
    make(c, 5)
    clock.t = at(2026, 12, 31, 23, 59, 59)
    assert counts(c) == (5, 5, 0)
    err(upload(c), 429, DECEMBER_5)
    clock.t = at(2027, 1, 1, 0, 0, 0)
    assert usage(c) == {"used": 0, "limit": 5, "remaining": 5, "resets_on": "2027-02-01"}
    o = owner_row(env, user["id"])
    assert (o["month_count"], o["report_count"], o["report_limit"]) == (0, 5, 5)
    make(c, 5)  # no carry-over either way: exactly five again
    err(upload(c), 429, used_up(5, "January", "February 1"))


def test_ac15_unused_reports_do_not_carry_over(env, clock):
    clock.t = at(2026, 12, 20, 12)
    c, _ = env.owner()
    make(c, 1)
    clock.t = at(2027, 1, 1, 0, 0, 0)
    assert counts(c) == (0, 5, 5)


# ================================================================ AC-16
def clients_for(env, owner_client, n):
    out = []
    for _ in range(n):
        c = env.client()
        c.cookies.update(owner_client.cookies)
        if "cookie" in owner_client.headers:
            c.headers["Cookie"] = owner_client.headers["cookie"]
        out.append(c)
    return out


def owner_with_token(env):
    """An owner client that passes its session cookie as a header, so threads can copy it."""
    r = env.signup(email=OWNER_EMAIL)
    assert r.status_code == 201, r.text
    env.approve(OWNER_EMAIL)
    c = env.client()
    r = env.login(c)
    assert r.status_code == 200, r.text
    token = r.cookies.get("session")
    assert token
    c.cookies.clear()
    c.headers["Cookie"] = "session=" + token
    return c, r.json()


def fire_together(clients):
    barrier = threading.Barrier(len(clients))
    results, errors = [None] * len(clients), []

    def go(i):
        try:
            barrier.wait(10)
            results[i] = upload(clients[i])
        except BaseException as e:  # surfaced below
            errors.append(e)

    threads = [threading.Thread(target=go, args=(i,), daemon=True) for i in range(len(clients))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors, errors
    assert all(r is not None for r in results), "a request hung"
    return results


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "background"])
@pytest.mark.parametrize("parallel", [2, 8])
def test_ac16_simultaneous_requests_at_4_of_5(db, clock, cli, inline, parallel):
    env = LimitEnv(db, clock, cli, inline=inline)
    c, user = owner_with_token(env)
    for round_ in range(4):
        # a new month each round: 4 used, then `parallel` requests at once
        for _ in range(4):
            r = upload(c)
            assert r.status_code == 202, r.text
            wait_all(c)
        env.delay = 0.2
        results = fire_together(clients_for(env, c, parallel))
        wait_all(c)
        env.delay = 0
        statuses = sorted(r.status_code for r in results)
        assert statuses.count(202) == 1, (round_, statuses)
        assert set(statuses) <= {202, 409, 429}, statuses
        assert rows(db) == 5 * (round_ + 1)
        assert counts(c) == (5, 5, 0)
        assert len(env.batches) == 5 * (round_ + 1)
        clock.t = at(2027, round_ + 1, 1, 0, 0, 0)
        c.headers["Cookie"] = "session=" + env.login(env.client()).cookies.get("session")


@pytest.mark.parametrize("where", ["during conversion", "at the extractor factory"])
def test_ac16_another_report_finishes_between_check_and_start(env, db, monkeypatch, where):
    """While request B is part-way through, request A is sent. If A is accepted and finishes,
    B must notice that nothing is left."""
    c, _ = owner_with_token(env)
    make(c, 4)
    (other,) = clients_for(env, c, 1)
    a_result = {}
    threads = []

    def send_a():
        t = threading.Thread(target=lambda: a_result.update(r=upload(other)), daemon=True)
        threads.append(t)
        t.start()
        t.join(3)  # returns early if the app makes A wait for B

    if where == "at the extractor factory":
        env.on_factory = send_a
    else:
        real = review_insights.convert.convert_file
        fired = []

        def slow_convert(*a, **k):
            if not fired:
                fired.append(1)
                send_a()
            return real(*a, **k)

        patch_convert(monkeypatch, real, slow_convert)

    b = upload(c)
    assert threads, "the hook was never reached"
    threads[0].join(15)
    assert not threads[0].is_alive(), "request A hung"
    a = a_result["r"]
    assert sorted([a.status_code, b.status_code]).count(202) == 1, (a.text, b.text)
    if a.status_code == 202:
        err(b, 429, DECEMBER_5)
    else:
        assert a.status_code in (409, 429), a.text
    assert rows(db) == 5
    assert len(env.batches) == 5  # no AI call for the refused request
    assert counts(c) == (5, 5, 0)


def test_ac16_another_report_before_each_database_step(tmp_path, clock, cli):
    """Send request A just before the 1st, 2nd, 3rd, ... SQL statement of request B, so that one of
    the runs falls between B's early check and its start, wherever the app puts them."""
    armed = {"left": 0, "fire": None}
    real_connect = sqlite3.connect

    def on_sql(_sql):
        if armed["fire"] is None:
            return
        armed["left"] -= 1
        if armed["left"] == 0:
            fire, armed["fire"] = armed["fire"], None
            fire()

    def traced_connect(*a, **k):
        conn = real_connect(*a, **k)
        conn.set_trace_callback(on_sql)
        return conn

    a_went_first = 0
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sqlite3, "connect", traced_connect)
        patch_convert(mp, real_connect, traced_connect)  # `from sqlite3 import connect` users
        for k in range(1, 100):
            path = tmp_path / f"step{k}.db"
            env = LimitEnv(path, clock, cli)
            c, _ = owner_with_token(env)
            make(c, 4)
            (other,) = clients_for(env, c, 1)
            a_result, threads = {}, []

            def send_a():
                t = threading.Thread(target=lambda: a_result.update(r=upload(other)), daemon=True)
                threads.append(t)
                t.start()
                t.join(1)  # returns early if the app makes A wait for B

            armed.update(left=k, fire=send_a)
            b = upload(c)
            fired = armed["fire"] is None
            armed["fire"] = None
            if not fired:
                assert k > 1, "no SQL was traced"
                break
            threads[0].join(15)
            assert not threads[0].is_alive(), f"step {k}: request A hung"
            a = a_result["r"]
            assert [a.status_code, b.status_code].count(202) == 1, (k, a.text, b.text)
            refused = b if a.status_code == 202 else a
            assert refused.status_code in (409, 429), (k, refused.text)
            if a.status_code == 202:
                a_went_first += 1
                err(b, 429, DECEMBER_5)
            assert rows(path) == 5, k
            assert len(env.batches) == 5, k
        else:
            pytest.fail("request B ran more SQL statements than expected")
    assert a_went_first >= 1, "request A never got in ahead of B"


# ================================================================ AC-17
def test_ac17_limit_lowered_below_used(env, db):
    c, user = env.owner()
    reports = make(c, 4)
    o = set_limit(env, user["id"], 2)
    assert (o["month_count"], o["report_limit"], o["report_count"]) == (4, 2, 4)
    assert counts(c) == (4, 2, 0)
    err(upload(c), 429, used_up(2, "December", "January 1"))
    assert rows(db) == 4
    assert sorted(r["id"] for r in c.get("/api/reports").json()) == [r["id"] for r in reports]
    for r in reports:
        assert c.get(f"/api/reports/{r['id']}").json()["status"] == "done"
        assert c.get(f"/api/reports/{r['id']}/html").status_code == 200
    set_limit(env, user["id"], 5)
    make(c)
    assert counts(c) == (5, 5, 0)


def test_contract_reply_drafts_are_not_limited(db, clock, cli):
    from test_web_replies import REnv, make_report, neg

    env = REnv(db, clock, cli)
    c, user = env.owner()
    r = put_limit(env.admin(), user["id"], 1)
    assert r.status_code == 200, r.text
    rid = make_report(c)
    reviews = neg(c, rid)["reviews"]
    assert len(reviews) >= 2
    for review in reviews:
        assert c.post(f"/api/reviews/{review['id']}/draft").status_code == 200
    assert c.post(f"/api/reviews/{reviews[0]['id']}/draft").status_code == 200
    assert counts(c) == (1, 1, 0)


# ================================================================ AC-18
def make_old(db_path):
    """Turn a database back into the pre-limit shape: `users` without `report_limit`."""
    conn = sqlite3.connect(db_path)
    if "report_limit" in [c[1] for c in conn.execute("PRAGMA table_info(users)")]:
        conn.execute("ALTER TABLE users DROP COLUMN report_limit")
        conn.commit()
    assert "report_limit" not in [c[1] for c in conn.execute("PRAGMA table_info(users)")]
    conn.close()


def table(db_path, name):
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(f'SELECT * FROM "{name}" ORDER BY rowid')]
    finally:
        conn.close()


def test_ac18_old_database_is_migrated_once_and_keeps_everything(db, clock, cli, add_report):
    seed = LimitEnv(db, clock, cli)
    c, user = seed.owner()
    make(c, 2)
    signup(seed, "pending@example.com")
    signup(seed, "rejected@example.com")
    seed.reject("rejected@example.com", "Not a restaurant")
    add_report(db, user["id"], "done", "2026-11-05T12:00:00Z")
    add_report(db, user["id"], "failed", "2026-12-05T12:00:00Z")
    add_report(db, None, "done", "2026-12-05T12:00:00Z")
    make_old(db)
    before = {n: table(db, n) for n in ("users", "reports", "sessions")}

    env = LimitEnv(db, clock, cli)
    reuse_admin(env, seed)
    assert table(db, "users") == [{**u, "report_limit": 5} for u in before["users"]]
    assert table(db, "reports") == before["reports"]
    assert table(db, "sessions") == before["sessions"]

    # reports already made this month count from the day this ships
    c2 = env.client()
    assert env.login(c2).status_code == 200
    assert counts(c2) == (2, 5, 3)
    assert [o["report_limit"] for o in owners(env)] == [5, 5, 5]
    assert by_email(owners(env))[OWNER_EMAIL]["month_count"] == 2

    set_limit(env, user["id"], 9)
    snapshot = dump(db)
    LimitEnv(db, clock, cli)
    assert dump(db) == snapshot


def test_ac18_admin_cli_on_an_old_database_also_migrates(db, clock, cli):
    seed = LimitEnv(db, clock, cli)
    signup(seed, "a@example.com")
    make_old(db)
    rc, _, e, _ = cli(["create-admin", "--email", "second@example.com", "--db", str(db)],
                      ADMIN_PW, ADMIN_PW)
    assert rc == 0, e
    owners_ = [u for u in table(db, "users") if u["email"] == "a@example.com"]
    assert [u["report_limit"] for u in owners_] == [5]


# ================================================================ AC-19
def test_ac19_report_left_running_fails_on_restart_and_stops_counting(db, clock, cli, add_report):
    first = LimitEnv(db, clock, cli)
    c, user = first.owner()
    make(c, 4)
    rid = add_report(db, user["id"], "running", iso(clock.t))
    assert counts(c) == (5, 5, 0)
    err(upload(c), 429, DECEMBER_5)

    clock.t += 3600
    second = LimitEnv(db, clock, cli)
    reuse_admin(second, first)
    c2 = second.client()
    assert second.login(c2).status_code == 200
    r = c2.get(f"/api/reports/{rid}").json()
    assert (r["status"], r["error"]) == ("failed", "Interrupted by server restart.")
    assert r["finished_at"] == iso(clock.t)
    assert counts(c2) == (4, 5, 1)
    assert owner_row(second, user["id"])["month_count"] == 4
    make(c2)
    assert counts(c2) == (5, 5, 0)


# ================================================================ AC-20
def test_ac20_200_owners_month_counts_with_constant_sql(tmp_path, cli, add_report):
    # traced_get stores reports early on the 1st (UTC) of March, June and September, which in
    # Seattle are the last evenings of February, May and August: one report each falls in August.
    clock = Clock(at(2026, 8, 15, 12))
    small_rows, _, small_sql = traced_get(tmp_path, cli, clock, add_report, 2)
    big_rows, _, sql = traced_get(tmp_path, cli, clock, add_report, 200)
    assert len(small_rows) == 2 and len(big_rows) == 200
    for o in small_rows + big_rows:
        assert set(o) == OWNER_KEYS
        assert (o["month_count"], o["report_count"], o["report_limit"]) == (1, 3, 5), o
    assert small_sql, "no SQL was traced"
    assert len(sql) == len(small_sql), (len(small_sql), len(sql), sql[:20])
