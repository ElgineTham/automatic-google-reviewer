"""Reply drafts (milestone 3), web backend: AC-5 .. AC-10, AC-14 .. AC-21 and AC-26.

Black-box: HTTP API, the admin CLI and (only for the AC-7 legacy database) raw sqlite3 access.
"""
import csv
import io
import sqlite3
import threading
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from review_insights import (  # noqa: E402
    DraftIssue, ExtractionError, MissingAPIKeyError, Mention, PlanDraft,
)
from review_insights.web import create_app  # noqa: E402

from test_web_auth import (  # noqa: E402,F401
    ADDR, ADMIN_EMAIL, ADMIN_PW, BIZ, OWNER_EMAIL, OWNER_PW, Clock, Env, cli, db, err, iso,
)

NOT_LOGGED_IN = "Not logged in."
REPORT_NOT_FOUND = "Report not found."
REVIEW_NOT_FOUND = "Review not found."
NOT_READY = "Report is not ready."
KEY_MSG = "No API key found. Set the ANTHROPIC_API_KEY environment variable."
DRAFT_502 = "Couldn't write a reply draft. Please try again."
DRAFT_500 = "Unexpected error while writing the reply draft."
TONE_MSG = "reply_tone must be warm, professional or casual."
SIGN_MSG = "Enter a sign-off (1-60 characters)."
REVIEW_KEYS = {"id", "date", "rating", "text", "draft", "drafted_at"}
KOREAN = "국물이 너무 짜고 서비스가 느렸어요"
END = "2026-12-19"


# ------------------------------------------------------------------ fakes
class ReplyExtractor:
    """extract_batch, plan and a recording reply."""

    def __init__(self):
        self.reply_calls = []
        self.reply_results = []          # popped from the front; falls back to default
        self.reply_raises = None
        self.default = "Draft A\n\n– Sam"

    def extract_batch(self, texts):
        return [[Mention("Food", "complaint", "fish smelled off")] for _ in texts]

    def plan(self, evidence, restaurant_type):
        return PlanDraft("sushi restaurant", "Fish freshness.",
                         (DraftIssue("Fish not fresh", "critical", "Food", "Check fish daily", (1,)),), ())

    def reply(self, text, rating, business_name, tone, sign_off):
        self.reply_calls.append({"text": text, "rating": rating, "business_name": business_name,
                                 "tone": tone, "sign_off": sign_off})
        if self.reply_raises is not None:
            raise self.reply_raises
        return self.reply_results.pop(0) if self.reply_results else self.default


class BlockingReplyExtractor(ReplyExtractor):
    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def extract_batch(self, texts):
        self.started.set()
        self.release.wait(10)
        return super().extract_batch(texts)


class FailingBatch(ReplyExtractor):
    def extract_batch(self, texts):
        raise RuntimeError("boom")


class REnv(Env):
    """Env whose extractor factory can be made to raise."""

    def __init__(self, db, clock, cli, extractor=None, inline=True):
        self.db, self.clock, self.cli = db, clock, cli
        self.extractor = extractor or ReplyExtractor()
        self.factory_error = None

        def factory():
            if self.factory_error is not None:
                raise self.factory_error
            return self.extractor

        self.app = create_app(db, extractor_factory=factory, run_jobs_inline=inline, now=clock)
        self._admin = None


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def env(db, clock, cli):
    return REnv(db, clock, cli)


# ------------------------------------------------------------------ helpers
def csv_of(rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "rating", "text"])
    for r in rows:
        w.writerow(r)
    return buf.getvalue().encode("utf-8")


STD_ROWS = [
    ("2026-12-10", 1, "Awful one"),
    ("2026-12-11", 2, "Bad two"),
    ("2026-12-12", 3, "Meh three"),
    ("2026-12-13", 5, "Great five"),
    ("2026-11-01", 1, "Old awful"),
]


def up(c, rows=STD_ROWS, name="Pho Place", days=30, end=END, content=None):
    parts = [("restaurant_name", (None, name)), ("end_date", (None, end))]
    if days is not None:
        parts.append(("days", (None, str(days))))
    parts.append(("file", ("reviews.csv", content if content is not None else csv_of(rows),
                           "application/octet-stream")))
    return c.post("/api/reports", files=parts)


def make_report(c, rows=STD_ROWS, **kw):
    r = up(c, rows, **kw)
    assert r.status_code in (200, 202), r.text
    body = r.json()
    assert body["status"] == "done", body
    return body["id"]


def neg(c, rid):
    r = c.get(f"/api/reports/{rid}/negative-reviews")
    assert r.status_code == 200, r.text
    return r.json()


def wait_status(c, rid, want=("done", "failed"), timeout=5.0):
    end = time.time() + timeout
    obj = None
    while time.time() < end:
        obj = c.get(f"/api/reports/{rid}").json()
        if obj["status"] in want:
            return obj
        time.sleep(0.02)
    return obj


# ================================================================ AC-5
def test_ac5_saves_only_negative_in_period_newest_first(env):
    c, _ = env.owner()
    rid = make_report(c)
    body = neg(c, rid)
    assert set(body) == {"available", "reviews"}
    assert body["available"] is True
    revs = body["reviews"]
    assert [(r["date"], r["rating"], r["text"]) for r in revs] == [
        ("2026-12-11", 2, "Bad two"), ("2026-12-10", 1, "Awful one")]
    for r in revs:
        assert set(r) == REVIEW_KEYS
        assert isinstance(r["id"], int)
        assert r["draft"] is None
        assert r["drafted_at"] is None
    assert len({r["id"] for r in revs}) == 2


def test_ac5_newest_first_regardless_of_file_order(env):
    c, _ = env.owner()
    rows = [("2026-12-01", 1, "oldest"), ("2026-12-15", 2, "newest"), ("2026-12-08", 1, "middle")]
    rid = make_report(c, rows)
    assert [r["text"] for r in neg(c, rid)["reviews"]] == ["newest", "middle", "oldest"]


def test_ac5_each_report_has_its_own_reviews(env):
    c, _ = env.owner()
    r1 = make_report(c, [("2026-12-10", 1, "first report")])
    r2 = make_report(c, [("2026-12-11", 2, "second report")])
    assert [r["text"] for r in neg(c, r1)["reviews"]] == ["first report"]
    assert [r["text"] for r in neg(c, r2)["reviews"]] == ["second report"]
    ids = {r["id"] for r in neg(c, r1)["reviews"]} | {r["id"] for r in neg(c, r2)["reviews"]}
    assert len(ids) == 2


# ================================================================ AC-6
def test_ac6_no_negative_reviews(env):
    c, _ = env.owner()
    rid = make_report(c, [("2026-12-10", 5, "Great"), ("2026-12-11", 3, "Fine")])
    assert neg(c, rid) == {"available": True, "reviews": []}


def test_ac6_only_negative_outside_period(env):
    c, _ = env.owner()
    rid = make_report(c, [("2026-12-10", 5, "Great"), ("2026-01-01", 1, "Ancient")])
    assert neg(c, rid) == {"available": True, "reviews": []}


# ================================================================ AC-7
M1_COLS = {"id", "restaurant_name", "restaurant_type", "file_name", "end_date", "days", "status",
           "error", "review_count", "skipped_count", "created_at", "finished_at", "html"}


def test_ac7_legacy_done_report_is_unavailable(db, clock, cli):
    """Start on a milestone-1 database, let the app migrate it (milestone 2 owner column and this
    milestone's marker), then give the pre-existing done row an owner with raw sqlite3. The only
    column I touch is whichever new column of `reports` holds the owner's user id on a report the app
    itself just created; the legacy row never gets the saved-reviews marker."""
    conn = sqlite3.connect(db)
    conn.execute(
        """CREATE TABLE reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT, restaurant_name TEXT NOT NULL,
            restaurant_type TEXT, file_name TEXT NOT NULL, end_date TEXT NOT NULL,
            days INTEGER NOT NULL, status TEXT NOT NULL, error TEXT,
            review_count INTEGER NOT NULL, skipped_count INTEGER NOT NULL,
            created_at TEXT NOT NULL, finished_at TEXT, html TEXT)""")
    conn.execute(
        "INSERT INTO reports (restaurant_name, restaurant_type, file_name, end_date, days, status,"
        " error, review_count, skipped_count, created_at, finished_at, html)"
        " VALUES ('Legacy Diner', NULL, 'old.csv', '2026-12-01', 30, 'done', NULL, 3, 0,"
        " '2026-12-01T10:00:00Z', '2026-12-01T10:01:00Z', '<html>LEGACY</html>')")
    conn.commit()
    conn.close()

    e1 = REnv(db, clock, cli)
    # throwaway accounts so the real owner's user id differs from a small flag value such as 1
    e1.owner(email="x1@example.com", business_name="X One")
    e1.owner(email="x2@example.com", business_name="X Two")
    c1, user = e1.owner()
    assert user["id"] >= 3
    new_id = make_report(c1)
    assert new_id != 1
    assert c1.get("/api/reports/1").status_code == 404  # still ownerless

    conn = sqlite3.connect(db)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(reports)")]
    new_cols = [c for c in cols if c not in M1_COLS]
    assert new_cols, "milestone 2 owner column missing"
    row = dict(zip(cols, conn.execute("SELECT * FROM reports WHERE id = ?", (new_id,)).fetchone()))
    owner_cols = [c for c in new_cols if row[c] == user["id"] and not isinstance(row[c], bool)]
    assert len(owner_cols) == 1, (new_cols, row)
    conn.execute(f"UPDATE reports SET {owner_cols[0]} = ? WHERE id = 1", (user["id"],))
    conn.commit()
    conn.close()

    # a fresh app start on the prepared database
    app2 = create_app(db, extractor_factory=lambda: ReplyExtractor(), run_jobs_inline=True, now=clock)
    c2 = TestClient(app2)
    r = e1.login(c2)
    assert r.status_code == 200, r.text
    g = c2.get("/api/reports/1")
    assert g.status_code == 200 and g.json()["status"] == "done"
    assert neg(c2, 1) == {"available": False, "reviews": []}
    assert neg(c2, new_id)["available"] is True


# ================================================================ AC-8
def test_ac8_draft_stores_and_replaces(env):
    c, _ = env.owner()
    rid = make_report(c)
    first = neg(c, rid)["reviews"][0]  # "Bad two", rating 2
    env.clock.t += 100
    env.extractor.reply_results = ["Draft A\n\n– Sam", "Draft B\n\n– Sam"]
    r = c.post(f"/api/reviews/{first['id']}/draft")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == REVIEW_KEYS
    assert body["id"] == first["id"]
    assert body["draft"] == "Draft A\n\n– Sam"
    assert body["drafted_at"] == iso(env.clock.t)
    assert (body["date"], body["rating"], body["text"]) == (first["date"], 2, "Bad two")

    assert env.extractor.reply_calls == [{
        "text": "Bad two", "rating": 2, "business_name": "Pho Place",
        "tone": "warm", "sign_off": BIZ}]

    listed = neg(c, rid)["reviews"]
    assert listed[0]["draft"] == "Draft A\n\n– Sam"
    assert listed[0]["drafted_at"] == iso(env.clock.t)
    assert listed[1]["draft"] is None and listed[1]["drafted_at"] is None

    env.clock.t += 50
    r2 = c.post(f"/api/reviews/{first['id']}/draft")
    assert r2.status_code == 200
    assert r2.json()["draft"] == "Draft B\n\n– Sam"
    assert r2.json()["drafted_at"] == iso(env.clock.t)
    assert len(env.extractor.reply_calls) == 2
    listed = neg(c, rid)["reviews"]
    assert listed[0]["draft"] == "Draft B\n\n– Sam"
    assert listed[0]["drafted_at"] == iso(env.clock.t)


def test_ac8_business_name_is_reports_restaurant_name(env):
    c, _ = env.owner()
    rid = make_report(c, name="  Totally Different Name ")
    rev = neg(c, rid)["reviews"][0]
    assert c.post(f"/api/reviews/{rev['id']}/draft").status_code == 200
    name = c.get(f"/api/reports/{rid}").json()["restaurant_name"]
    assert env.extractor.reply_calls[0]["business_name"] == name


def test_ac8_draft_survives_new_get_and_other_review_unchanged(env):
    c, _ = env.owner()
    rid = make_report(c)
    revs = neg(c, rid)["reviews"]
    c.post(f"/api/reviews/{revs[1]['id']}/draft")
    after = neg(c, rid)["reviews"]
    assert after[0]["draft"] is None
    assert after[1]["draft"] == "Draft A\n\n– Sam"
    assert env.extractor.reply_calls[0]["text"] == "Awful one"
    assert env.extractor.reply_calls[0]["rating"] == 1


# ================================================================ AC-9
def test_ac9_owner_defaults(env):
    c, _ = env.owner()
    r = c.get("/api/settings")
    assert r.status_code == 200
    assert r.json() == {"reply_tone": "warm", "reply_sign_off": BIZ}


def test_ac9_admin_default_sign_off(env):
    r = env.admin().get("/api/settings")
    assert r.status_code == 200
    assert r.json() == {"reply_tone": "warm", "reply_sign_off": "The team"}


def test_ac9_put_get_and_next_draft_uses_them(env):
    c, _ = env.owner()
    rid = make_report(c)
    r = c.put("/api/settings", json={"reply_tone": "casual", "reply_sign_off": "  – Sarah, owner  "})
    assert r.status_code == 200, r.text
    assert r.json() == {"reply_tone": "casual", "reply_sign_off": "– Sarah, owner"}
    assert c.get("/api/settings").json() == {"reply_tone": "casual", "reply_sign_off": "– Sarah, owner"}
    rev = neg(c, rid)["reviews"][0]
    assert c.post(f"/api/reviews/{rev['id']}/draft").status_code == 200
    call = env.extractor.reply_calls[0]
    assert call["tone"] == "casual"
    assert call["sign_off"] == "– Sarah, owner"


def test_ac9_settings_are_per_user(env):
    a, _ = env.owner()
    b, _ = env.owner(email="b@example.com", business_name="Beta Bistro")
    assert a.put("/api/settings", json={"reply_tone": "professional", "reply_sign_off": "A-team"}).status_code == 200
    assert b.get("/api/settings").json() == {"reply_tone": "warm", "reply_sign_off": "Beta Bistro"}
    assert env.admin().get("/api/settings").json() == {"reply_tone": "warm", "reply_sign_off": "The team"}
    assert a.get("/api/settings").json() == {"reply_tone": "professional", "reply_sign_off": "A-team"}


@pytest.mark.parametrize("tone", ["warm", "professional", "casual"])
def test_ac9_each_tone_accepted(env, tone):
    c, _ = env.owner()
    r = c.put("/api/settings", json={"reply_tone": tone, "reply_sign_off": "X"})
    assert r.status_code == 200
    assert r.json()["reply_tone"] == tone


def test_ac9_settings_persist_across_login(env):
    c, _ = env.owner()
    c.put("/api/settings", json={"reply_tone": "casual", "reply_sign_off": "Kept"})
    c2 = env.client()
    assert env.login(c2).status_code == 200
    assert c2.get("/api/settings").json() == {"reply_tone": "casual", "reply_sign_off": "Kept"}


# ================================================================ AC-10
def test_ac10_draft_while_report_job_blocked(db, clock, cli):
    e = REnv(db, clock, cli, inline=False)
    c, _ = e.owner()
    r = up(c, [("2026-12-10", 1, "Awful earlier")])
    assert r.status_code == 202
    first = r.json()["id"]
    assert wait_status(c, first)["status"] == "done"
    rev = neg(c, first)["reviews"][0]

    blocker = BlockingReplyExtractor()
    e.extractor = blocker
    try:
        second = up(c, [("2026-12-11", 2, "Another")])
        assert second.status_code == 202
        assert blocker.started.wait(5)
        assert c.get(f"/api/reports/{second.json()['id']}").json()["status"] == "running"
        d = c.post(f"/api/reviews/{rev['id']}/draft")
        assert d.status_code == 200, d.text
        assert d.json()["draft"] == "Draft A\n\n– Sam"
        assert blocker.reply_calls[0]["text"] == "Awful earlier"
        # the running report's reviews are not available yet
        n = c.get(f"/api/reports/{second.json()['id']}/negative-reviews")
        err(n, 409, NOT_READY)
    finally:
        blocker.release.set()
    assert wait_status(c, second.json()["id"])["status"] == "done"
    assert len(neg(c, second.json()["id"])["reviews"]) == 1


# ================================================================ AC-14
def test_ac14_not_logged_in(env):
    env.admin()  # make sure data exists
    c = env.client()
    for r in (
        c.get("/api/reports/1/negative-reviews"),
        c.get("/api/settings"),
        c.put("/api/settings", json={"reply_tone": "warm", "reply_sign_off": "x"}),
        c.post("/api/reviews/1/draft"),
        c.get("/api/reports/abc/negative-reviews"),
        c.post("/api/reviews/abc/draft"),
        c.put("/api/settings", content=b"not json", headers={"content-type": "application/json"}),
    ):
        err(r, 401, NOT_LOGGED_IN)


def test_ac14_no_extractor_call_when_logged_out(env):
    c = env.client()
    c.post("/api/reviews/1/draft")
    assert env.extractor.reply_calls == []


# ================================================================ AC-15
def test_ac15_ownership(env):
    a, _ = env.owner()
    b, _ = env.owner(email="b@example.com", business_name="Beta Bistro")
    rid = make_report(a)
    rev = neg(a, rid)["reviews"][0]
    env.extractor.reply_results = ["A's draft"]
    assert a.post(f"/api/reviews/{rev['id']}/draft").status_code == 200

    err(b.get(f"/api/reports/{rid}/negative-reviews"), 404, REPORT_NOT_FOUND)
    n_calls = len(env.extractor.reply_calls)
    err(b.post(f"/api/reviews/{rev['id']}/draft"), 404, REVIEW_NOT_FOUND)
    assert len(env.extractor.reply_calls) == n_calls
    assert neg(a, rid)["reviews"][0]["draft"] == "A's draft"
    # admin owns nothing either
    err(env.admin().get(f"/api/reports/{rid}/negative-reviews"), 404, REPORT_NOT_FOUND)
    err(env.admin().post(f"/api/reviews/{rev['id']}/draft"), 404, REVIEW_NOT_FOUND)


@pytest.mark.parametrize("bad", ["9999", "0", "abc", "-1", "1.5"])
def test_ac15_unknown_and_non_integer_ids(env, bad):
    c, _ = env.owner()
    make_report(c)
    err(c.get(f"/api/reports/{bad}/negative-reviews"), 404, REPORT_NOT_FOUND)
    err(c.post(f"/api/reviews/{bad}/draft"), 404, REVIEW_NOT_FOUND)


def test_ac15_ownerless_legacy_report_is_404(db, clock, cli):
    conn = sqlite3.connect(db)
    conn.execute(
        """CREATE TABLE reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT, restaurant_name TEXT NOT NULL,
            restaurant_type TEXT, file_name TEXT NOT NULL, end_date TEXT NOT NULL,
            days INTEGER NOT NULL, status TEXT NOT NULL, error TEXT,
            review_count INTEGER NOT NULL, skipped_count INTEGER NOT NULL,
            created_at TEXT NOT NULL, finished_at TEXT, html TEXT)""")
    conn.execute(
        "INSERT INTO reports (restaurant_name, restaurant_type, file_name, end_date, days, status,"
        " error, review_count, skipped_count, created_at, finished_at, html)"
        " VALUES ('Legacy', NULL, 'old.csv', '2026-12-01', 30, 'done', NULL, 3, 0,"
        " '2026-12-01T10:00:00Z', '2026-12-01T10:01:00Z', '<html/>')")
    conn.commit()
    conn.close()
    e = REnv(db, clock, cli)
    c, _ = e.owner()
    err(c.get("/api/reports/1/negative-reviews"), 404, REPORT_NOT_FOUND)


# ================================================================ AC-16
def test_ac16_running_report_not_ready(db, clock, cli):
    e = REnv(db, clock, cli, extractor=BlockingReplyExtractor(), inline=False)
    c, _ = e.owner()
    r = up(c)
    assert r.status_code == 202
    try:
        assert e.extractor.started.wait(5)
        err(c.get(f"/api/reports/{r.json()['id']}/negative-reviews"), 409, NOT_READY)
    finally:
        e.extractor.release.set()
    wait_status(c, r.json()["id"])


def test_ac16_failed_report_not_ready(env):
    c, _ = env.owner()
    env.extractor = FailingBatch()
    r = up(c)
    assert r.json()["status"] == "failed"
    err(c.get(f"/api/reports/{r.json()['id']}/negative-reviews"), 409, NOT_READY)


def test_ac16_ownership_checked_before_readiness(db, clock, cli):
    e = REnv(db, clock, cli, extractor=BlockingReplyExtractor(), inline=False)
    a, _ = e.owner()
    b, _ = e.owner(email="b@example.com", business_name="Beta Bistro")
    r = up(a)
    try:
        assert e.extractor.started.wait(5)
        err(b.get(f"/api/reports/{r.json()['id']}/negative-reviews"), 404, REPORT_NOT_FOUND)
    finally:
        e.extractor.release.set()
    wait_status(a, r.json()["id"])


# ================================================================ AC-17
def _drafted(env):
    c, _ = env.owner()
    rid = make_report(c)
    rev = neg(c, rid)["reviews"][0]
    env.extractor.reply_results = ["Earlier draft"]
    env.clock.t += 10
    assert c.post(f"/api/reviews/{rev['id']}/draft").status_code == 200
    stamp = iso(env.clock.t)
    env.clock.t += 500
    return c, rid, rev, stamp


def _assert_unchanged(c, rid, stamp):
    first = neg(c, rid)["reviews"][0]
    assert first["draft"] == "Earlier draft"
    assert first["drafted_at"] == stamp


def test_ac17_extraction_error_502(env):
    c, rid, rev, stamp = _drafted(env)
    env.extractor.reply_raises = ExtractionError("cut off")
    err(c.post(f"/api/reviews/{rev['id']}/draft"), 502, DRAFT_502)
    _assert_unchanged(c, rid, stamp)


def test_ac17_unexpected_error_500(env):
    c, rid, rev, stamp = _drafted(env)
    env.extractor.reply_raises = RuntimeError("kaboom secret")
    r = c.post(f"/api/reviews/{rev['id']}/draft")
    err(r, 500, DRAFT_500)
    assert "kaboom" not in r.text
    _assert_unchanged(c, rid, stamp)


def test_ac17_missing_api_key_503(env):
    c, rid, rev, stamp = _drafted(env)
    env.factory_error = MissingAPIKeyError(KEY_MSG)
    err(c.post(f"/api/reviews/{rev['id']}/draft"), 503, KEY_MSG)
    _assert_unchanged(c, rid, stamp)


def test_ac17_failure_with_no_earlier_draft_leaves_null(env):
    c, _ = env.owner()
    rid = make_report(c)
    rev = neg(c, rid)["reviews"][0]
    env.extractor.reply_raises = ExtractionError("x")
    err(c.post(f"/api/reviews/{rev['id']}/draft"), 502, DRAFT_502)
    r = neg(c, rid)["reviews"][0]
    assert r["draft"] is None and r["drafted_at"] is None


def test_ac17_recovers_after_failure(env):
    c, rid, rev, stamp = _drafted(env)
    env.extractor.reply_raises = ExtractionError("x")
    c.post(f"/api/reviews/{rev['id']}/draft")
    env.extractor.reply_raises = None
    env.extractor.reply_results = ["Later draft"]
    r = c.post(f"/api/reviews/{rev['id']}/draft")
    assert r.status_code == 200 and r.json()["draft"] == "Later draft"


# ================================================================ AC-18
def _settings_unchanged(c):
    assert c.get("/api/settings").json() == {"reply_tone": "professional", "reply_sign_off": "Original"}


@pytest.fixture
def seeded(env):
    c, _ = env.owner()
    assert c.put("/api/settings", json={"reply_tone": "professional", "reply_sign_off": "Original"}).status_code == 200
    return c


def test_ac18_bad_tone(seeded):
    err(seeded.put("/api/settings", json={"reply_tone": "angry", "reply_sign_off": "x"}), 400, TONE_MSG)
    _settings_unchanged(seeded)


@pytest.mark.parametrize("tone", ["Warm", "", "WARM "])
def test_ac18_tone_case_and_blank(seeded, tone):
    err(seeded.put("/api/settings", json={"reply_tone": tone, "reply_sign_off": "x"}), 400, TONE_MSG)
    _settings_unchanged(seeded)


@pytest.mark.parametrize("sign_off", ["   ", "", "x" * 61, "  " + "x" * 61 + "  "])
def test_ac18_bad_sign_off(seeded, sign_off):
    err(seeded.put("/api/settings", json={"reply_tone": "casual", "reply_sign_off": sign_off}), 400, SIGN_MSG)
    _settings_unchanged(seeded)


def test_ac18_tone_checked_before_sign_off(seeded):
    err(seeded.put("/api/settings", json={"reply_tone": "angry", "reply_sign_off": "  "}), 400, TONE_MSG)
    _settings_unchanged(seeded)


@pytest.mark.parametrize("body", [{}, {"reply_tone": "casual"}, {"reply_sign_off": "x"}, [],
                                  {"reply_tone": None, "reply_sign_off": None}])
def test_ac18_missing_fields_400_not_422(seeded, body):
    r = seeded.put("/api/settings", json=body)
    assert r.status_code == 400, r.text
    assert isinstance(r.json().get("error"), str) and r.json()["error"]
    _settings_unchanged(seeded)


@pytest.mark.parametrize("content", [b"not json", b"", b"{"])
def test_ac18_non_json_body_400(seeded, content):
    r = seeded.put("/api/settings", content=content, headers={"content-type": "application/json"})
    assert r.status_code == 400, r.text
    assert isinstance(r.json().get("error"), str)
    _settings_unchanged(seeded)


def test_ac18_form_body_400(seeded):
    r = seeded.put("/api/settings", data={"reply_tone": "casual", "reply_sign_off": "x"})
    assert r.status_code == 400, r.text
    _settings_unchanged(seeded)


# ================================================================ AC-19
@pytest.mark.parametrize("sign_off", ["x", "y" * 60, "  " + "z" * 60 + "  ", "가" * 60])
def test_ac19_sign_off_accepted(env, sign_off):
    c, _ = env.owner()
    r = c.put("/api/settings", json={"reply_tone": "warm", "reply_sign_off": sign_off})
    assert r.status_code == 200, r.text
    assert r.json()["reply_sign_off"] == sign_off.strip()
    assert c.get("/api/settings").json()["reply_sign_off"] == sign_off.strip()


@pytest.mark.parametrize("sign_off", ["y" * 61, "가" * 61])
def test_ac19_sign_off_61_rejected(env, sign_off):
    c, _ = env.owner()
    err(c.put("/api/settings", json={"reply_tone": "warm", "reply_sign_off": sign_off}), 400, SIGN_MSG)


def test_ac19_period_boundaries(env):
    c, _ = env.owner()
    rows = [
        ("2026-12-14", 1, "one day before start"),   # start = 12-19 - 4 = 12-15
        ("2026-12-15", 1, "exactly start"),
        ("2026-12-17", 2, "middle"),
        ("2026-12-19", 2, "exactly end"),
        ("2026-12-20", 1, "after end"),
        ("2026-12-16", 3, "rating three inside"),
        ("2026-12-18", 5, "five inside"),
    ]
    rid = make_report(c, rows, days=5)
    assert [(r["date"], r["rating"], r["text"]) for r in neg(c, rid)["reviews"]] == [
        ("2026-12-19", 2, "exactly end"),
        ("2026-12-17", 2, "middle"),
        ("2026-12-15", 1, "exactly start"),
    ]


def test_ac19_single_day_period(env):
    c, _ = env.owner()
    rows = [("2026-12-18", 1, "day before"), ("2026-12-19", 1, "the day"), ("2026-12-20", 1, "day after")]
    rid = make_report(c, rows, days=1)
    assert [r["text"] for r in neg(c, rid)["reviews"]] == ["the day"]


def test_ac19_default_30_day_boundary(env):
    c, _ = env.owner()
    rows = [("2026-11-19", 1, "outside"), ("2026-11-20", 1, "inside")]
    rid = make_report(c, rows, days=None)
    assert [r["text"] for r in neg(c, rid)["reviews"]] == ["inside"]


def test_ac19_rating_boundary(env):
    c, _ = env.owner()
    rows = [("2026-12-10", r, f"rated {r}") for r in (1, 2, 3, 4, 5)]
    rid = make_report(c, rows)
    assert sorted(r["rating"] for r in neg(c, rid)["reviews"]) == [1, 2]


# ================================================================ AC-20
def test_ac20_unicode_saved_and_passed_to_reply(env):
    c, _ = env.owner()
    rid = make_report(c, [("2026-12-10", 1, KOREAN)])
    revs = neg(c, rid)["reviews"]
    assert len(revs) == 1 and revs[0]["text"] == KOREAN
    r = c.post(f"/api/reviews/{revs[0]['id']}/draft")
    assert r.status_code == 200
    assert r.json()["text"] == KOREAN
    assert env.extractor.reply_calls[0]["text"] == KOREAN


def test_ac20_unicode_draft_and_sign_off_roundtrip(env):
    c, _ = env.owner()
    rid = make_report(c, [("2026-12-10", 1, KOREAN)])
    rev = neg(c, rid)["reviews"][0]
    c.put("/api/settings", json={"reply_tone": "warm", "reply_sign_off": "– 사라"})
    env.extractor.reply_results = ["죄송합니다.\n\n– 사라"]
    assert c.post(f"/api/reviews/{rev['id']}/draft").json()["draft"] == "죄송합니다.\n\n– 사라"
    assert env.extractor.reply_calls[0]["sign_off"] == "– 사라"
    assert neg(c, rid)["reviews"][0]["draft"] == "죄송합니다.\n\n– 사라"


# ================================================================ AC-21
def test_ac21_same_date_keeps_file_order(env):
    c, _ = env.owner()
    rows = [
        ("2026-12-10", 1, "zzz first in file"),
        ("2026-12-10", 5, "positive between"),
        ("2026-12-11", 2, "newer day"),
        ("2026-12-10", 2, "aaa second in file"),
        ("2026-12-10", 1, "mmm third in file"),
    ]
    rid = make_report(c, rows)
    assert [r["text"] for r in neg(c, rid)["reviews"]] == [
        "newer day", "zzz first in file", "aaa second in file", "mmm third in file"]


def test_ac21_stable_across_repeated_gets(env):
    c, _ = env.owner()
    rows = [("2026-12-10", 1, f"r{i}") for i in range(6)]
    rid = make_report(c, rows)
    expect = [f"r{i}" for i in range(6)]
    for _ in range(3):
        assert [r["text"] for r in neg(c, rid)["reviews"]] == expect


# ================================================================ AC-27
@pytest.mark.parametrize("blank", ["", "   "])
def test_ac27_star_only_negative_not_saved(env, blank):
    c, _ = env.owner()
    rows = [("2026-12-10", 1, blank), ("2026-12-11", 2, "Bad two")]
    rid = make_report(c, rows)
    assert [(r["rating"], r["text"]) for r in neg(c, rid)["reviews"]] == [(2, "Bad two")]


def test_ac27_text_is_stripped_when_saved(env):
    c, _ = env.owner()
    rid = make_report(c, [("2026-12-10", 1, " x ")])
    body = neg(c, rid)
    assert body["available"] is True
    assert [(r["rating"], r["text"]) for r in body["reviews"]] == [(1, "x")]


def test_ac27_all_star_only_is_available_and_empty(env):
    c, _ = env.owner()
    rid = make_report(c, [("2026-12-10", 1, ""), ("2026-12-11", 1, "   ")])
    assert neg(c, rid) == {"available": True, "reviews": []}


def test_ac27_star_only_still_counted_in_report(env):
    c, _ = env.owner()
    rows = [("2026-12-10", 1, ""), ("2026-12-11", 1, "   "), ("2026-12-12", 1, "real")]
    rid = make_report(c, rows)
    assert [r["text"] for r in neg(c, rid)["reviews"]] == ["real"]
    assert c.get(f"/api/reports/{rid}").json()["review_count"] == 3
