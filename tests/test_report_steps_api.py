"""Black-box tests for specs/dining-room-report.md, web app part (AC-11, 13, 17, 18, 28)."""
import json
import sqlite3
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from review_insights.web import create_app  # noqa: E402

from test_web_auth import (  # noqa: E402,F401
    OWNER_EMAIL, OWNER_PW, BlockingExtractor, Env, FakeExtractor, cli, clock, db, err,
    session_set_cookie, upload,
)

NOT_LOGGED_IN = "Not logged in."
NOT_FOUND = "Report not found."
NOT_READY = "Report is not ready."
BAD_STEPS = "Invalid steps."
BAD_REQUEST = "Invalid request."
CSP = "sandbox allow-scripts"
LEGACY = "<!DOCTYPE html><html><body>OLD caf\u00e9 report\r\n</body></html>\n"


@pytest.fixture
def env(db, clock, cli):
    return Env(db, clock, cli)


@pytest.fixture
def owner(env):
    c, _ = env.owner()
    r = upload(c)
    assert r.status_code == 202 and r.json()["status"] == "done", r.text
    return env, c, r.json()["id"]


def url(rid):
    return f"/api/reports/{rid}/steps"


def put_raw(c, rid, body):
    return c.put(url(rid), content=body, headers={"Content-Type": "application/json"})


def saved(c, rid):
    r = c.get(url(rid))
    assert r.status_code == 200, r.text
    return r.json()


def restart(env):
    """A new app on the same database, with the owner logged in again."""
    app = create_app(env.db, extractor_factory=FakeExtractor, run_jobs_inline=True, now=env.clock)
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PW})
    assert r.status_code == 200, r.text
    c.cookies.clear()
    c.headers["Cookie"] = "session=" + session_set_cookie(r)[1]
    return c


# ====================================================================== AC-11
def test_ac11_new_report_has_no_steps(owner):
    _, c, rid = owner
    assert saved(c, rid) == {"done": []}


def test_ac11_put_sorts_dedupes_persists_and_clears(owner):
    env, c, rid = owner
    r = c.put(url(rid), json={"done": [4, 1, 4]})
    assert r.status_code == 200 and r.json() == {"done": [1, 4]}
    assert saved(c, rid) == {"done": [1, 4]}
    c2 = restart(env)
    assert saved(c2, rid) == {"done": [1, 4]}
    r = c2.put(url(rid), json={"done": []})
    assert r.status_code == 200 and r.json() == {"done": []}
    assert saved(c2, rid) == {"done": []}


def test_ac11_put_replaces_the_whole_list(owner):
    _, c, rid = owner
    c.put(url(rid), json={"done": [1, 2, 3]})
    assert c.put(url(rid), json={"done": [9, 2]}).json() == {"done": [2, 9]}
    assert saved(c, rid) == {"done": [2, 9]}


def test_ac11_steps_are_per_report(owner):
    _, c, rid = owner
    other = upload(c, name="Second Place").json()["id"]
    c.put(url(rid), json={"done": [1]})
    c.put(url(other), json={"done": [2]})
    assert saved(c, rid) == {"done": [1]}
    assert saved(c, other) == {"done": [2]}
    c.put(url(other), json={"done": []})
    assert saved(c, rid) == {"done": [1]}


def test_contract_report_steps_table(owner):
    env, c, rid = owner
    c.put(url(rid), json={"done": [3, 0]})
    conn = sqlite3.connect(env.db)
    try:
        info = conn.execute("PRAGMA table_info(report_steps)").fetchall()
        rows = conn.execute("SELECT report_id, step FROM report_steps ORDER BY step").fetchall()
    finally:
        conn.close()
    assert {r[1] for r in info} == {"report_id", "step"}
    assert {r[1] for r in info if r[5]} == {"report_id", "step"}, "primary key"
    assert rows == [(rid, 0), (rid, 3)]


# ====================================================================== AC-17
@pytest.mark.parametrize("done", [[0], [999], [0, 999]])
def test_ac17_limits_accepted(owner, done):
    _, c, rid = owner
    r = c.put(url(rid), json={"done": done})
    assert r.status_code == 200 and r.json() == {"done": done}


@pytest.mark.parametrize("done", [
    [-1], [1000], [1.5], [1.0], ["1"], [True], [False], [None], [[1]], [10 ** 30],
    [0, 1000], [2, -1], "x", 5, None, {"0": 1},
])
def test_ac17_invalid_values_rejected_and_nothing_changes(owner, done):
    _, c, rid = owner
    c.put(url(rid), json={"done": [5, 7]})
    err(c.put(url(rid), json={"done": done}), 400, BAD_STEPS)
    assert saved(c, rid) == {"done": [5, 7]}


def test_ac17_missing_done_is_400_and_nothing_changes(owner):
    _, c, rid = owner
    c.put(url(rid), json={"done": [5]})
    # the spec does not say which of the two messages applies to an object without "done"
    for body in ({}, {"steps": [1]}):
        r = c.put(url(rid), json=body)
        assert r.status_code == 400, r.text
        assert r.json() in ({"error": BAD_STEPS}, {"error": BAD_REQUEST})
    assert saved(c, rid) == {"done": [5]}


@pytest.mark.parametrize("body", [b"[1]", b"[]", b"5", b'"x"', b"null", b"true", b"", b"{", b"done=1"])
def test_ac17_body_not_a_json_object(owner, body):
    _, c, rid = owner
    c.put(url(rid), json={"done": [5]})
    err(put_raw(c, rid, body), 400, BAD_REQUEST)
    assert saved(c, rid) == {"done": [5]}


# ====================================================================== AC-18
def test_ac18_not_logged_in(owner):
    env, c, rid = owner
    c.put(url(rid), json={"done": [5]})
    anon = env.client()
    for target in (rid, 9999, "abc"):
        err(anon.get(url(target)), 401, NOT_LOGGED_IN)
        err(anon.put(url(target), json={"done": [1]}), 401, NOT_LOGGED_IN)
        err(put_raw(anon, target, b"not json"), 401, NOT_LOGGED_IN)
    assert saved(c, rid) == {"done": [5]}


@pytest.mark.parametrize("target", ["9999", "0", "-1", "abc", "1.5"])
def test_ac18_unknown_or_malformed_id(owner, target):
    _, c, _ = owner
    err(c.get(url(target)), 404, NOT_FOUND)
    err(c.put(url(target), json={"done": [1]}), 404, NOT_FOUND)
    err(put_raw(c, target, b"not json"), 404, NOT_FOUND)


def test_ac18_other_owners_report_and_admin_get_404(owner):
    env, c, rid = owner
    c.put(url(rid), json={"done": [5]})
    other, _ = env.owner("b@example.com", "b password 1")
    for who in (other, env.admin()):
        err(who.get(url(rid)), 404, NOT_FOUND)
        err(who.put(url(rid), json={"done": [1]}), 404, NOT_FOUND)
        err(who.put(url(rid), json={"done": [-1]}), 404, NOT_FOUND)
        err(put_raw(who, rid, b"[1]"), 404, NOT_FOUND)
    assert saved(c, rid) == {"done": [5]}


def assert_not_ready(c, rid):
    err(c.get(url(rid)), 409, NOT_READY)
    err(c.put(url(rid), json={"done": [1]}), 409, NOT_READY)
    err(c.put(url(rid), json={"done": [-1]}), 409, NOT_READY)
    err(put_raw(c, rid, b"not json"), 409, NOT_READY)


def test_ac18_running_report_is_409(db, clock, cli):
    ext = BlockingExtractor()
    env = Env(db, clock, cli, extractor=ext, inline=False)
    c, _ = env.owner()
    try:
        r = upload(c)
        assert r.json()["status"] == "running"
        rid = r.json()["id"]
        assert_not_ready(c, rid)
    finally:
        ext.release.set()
    end = time.time() + 5
    while time.time() < end and c.get(f"/api/reports/{rid}").json()["status"] == "running":
        time.sleep(0.02)
    assert saved(c, rid) == {"done": []}


def test_ac18_failed_report_is_409(db, clock, cli):
    class Failing:
        def extract_batch(self, texts):
            raise RuntimeError("boom")

    env = Env(db, clock, cli, extractor=Failing())
    c, _ = env.owner()
    r = upload(c)
    assert r.json()["status"] == "failed"
    assert_not_ready(c, r.json()["id"])


# ====================================================================== AC-13
def set_html(db_path, rid, html):
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE reports SET html = ? WHERE id = ?", (html, rid))
    conn.commit()
    conn.close()


def stored_html(db_path, rid):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT html FROM reports WHERE id = ?", (rid,)).fetchone()[0]
    finally:
        conn.close()


def assert_report_headers(r):
    assert r.status_code == 200
    assert r.headers.get_list("content-security-policy") == [CSP]
    assert r.headers.get_list("x-content-type-options") == ["nosniff"]
    assert r.headers["content-type"].lower() == "text/html; charset=utf-8"


def test_ac13_new_report_headers_and_body_unchanged(owner):
    env, c, rid = owner
    r = c.get(f"/api/reports/{rid}/html")
    assert_report_headers(r)
    assert r.content == stored_html(env.db, rid).encode("utf-8")
    assert 'id="report-data"' in r.text


def test_ac13_old_saved_report_gets_headers_too(owner):
    env, c, rid = owner
    set_html(env.db, rid, LEGACY)
    r = c.get(f"/api/reports/{rid}/html")
    assert_report_headers(r)
    assert r.content == LEGACY.encode("utf-8")


# ====================================================================== AC-28
def test_ac28_existing_database(owner):
    env, c, rid = owner
    other = upload(c, name="Second Place").json()["id"]
    set_html(env.db, rid, LEGACY)
    before_list = c.get("/api/reports").json()
    before_other = c.get(f"/api/reports/{other}/html").content
    conn = sqlite3.connect(env.db)
    conn.execute("DROP TABLE IF EXISTS report_steps")  # the database as it was before this change
    conn.commit()
    conn.close()

    c2 = restart(env)
    assert c2.get("/api/reports").json() == before_list
    assert c2.get(f"/api/reports/{rid}/html").content == LEGACY.encode("utf-8")
    assert c2.get(f"/api/reports/{other}/html").content == before_other
    assert saved(c2, rid) == {"done": []}
    assert saved(c2, other) == {"done": []}


def test_ac28_restart_keeps_existing_step_rows(owner):
    env, c, rid = owner
    c.put(url(rid), json={"done": [2]})
    assert saved(restart(env), rid) == {"done": [2]}
