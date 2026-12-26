"""Dashboard actions: PUT /api/admin/reports/{id}/handled and POST /api/admin/requests/{id}/undo
(specs/admin-dashboard-redesign.md: AC-5, AC-12, AC-13, AC-19, AC-26, plus the API contract).
Access rules (AC-11) are in test_admin_dashboard.py.

Black-box: the HTTP API and raw sqlite3 access to the temporary database. Times come from `now`.
"""
import sqlite3

import pytest

pytest.importorskip("fastapi")

from review_insights import ExtractionError  # noqa: E402

from test_web_auth import (  # noqa: E402,F401
    DECIDED_MSG, OWNER_EMAIL, PENDING_MSG, REQUEST_KEYS, Clock, cli, db, err, upload,
)
from test_admin_owners import add_report, dump, signup, template  # noqa: E402,F401
from test_report_limit import LimitEnv  # noqa: E402
from dashboard_world import at, dashboard  # noqa: E402

NOW = at(2026, 12, 23, 16, 5)
WAITING = "This request is already waiting."
TOO_LATE = "Too late to undo."
HAS_REPORT = "This owner has already made a report."
NO_REQUEST = "Request not found."
NO_REPORT = "Report not found."
INVALID = "Invalid request."


@pytest.fixture
def clock():
    return Clock(NOW)


@pytest.fixture
def env(db, clock, cli):
    return LimitEnv(db, clock, cli)


def handled_url(rid):
    return f"/api/admin/reports/{rid}/handled"


def undo(env, rid):
    return env.admin().post(f"/api/admin/requests/{rid}/undo")


def handled_at(db_path, rid):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT handled_at FROM reports WHERE id = ?", (rid,)).fetchone()[0]
    finally:
        conn.close()


def failed_report(env, email=OWNER_EMAIL):
    """A real failed report of a new owner; returns its id."""
    env.admin()
    c, _ = env.owner(email=email)
    env.fail_with = ExtractionError("Claude's reply was cut off")
    r = upload(c)
    assert r.status_code == 202 and r.json()["status"] == "failed", r.text
    env.fail_with = None
    return r.json()["id"]


def queue(env):
    return [r["id"] for r in dashboard(env.admin())["attention"]]


# ================================================================ handled
def test_ac5_handled_leaves_the_queue_and_undo_brings_it_back(env, db):
    rid = failed_report(env)
    admin = env.admin()
    assert queue(env) == [rid]
    r = admin.put(handled_url(rid), json={"handled": True})
    assert r.status_code == 200, r.text
    assert r.json() == {"id": rid, "handled": True}
    body = dashboard(admin)
    assert body["attention"] == []
    assert [(x["id"], x["handled"]) for x in body["reports"]] == [(rid, True)]
    assert body["totals"] == {"done": 0, "failed": 1, "running": 0}
    assert handled_at(db, rid) is not None

    r = admin.put(handled_url(rid), json={"handled": False})
    assert r.status_code == 200, r.text
    assert r.json() == {"id": rid, "handled": False}
    assert queue(env) == [rid]
    assert dashboard(admin)["reports"][0]["handled"] is False
    assert handled_at(db, rid) is None


@pytest.mark.parametrize("value", [True, False])
def test_contract_repeating_handled_is_fine(env, value):
    rid = failed_report(env)
    for _ in range(3):
        r = env.admin().put(handled_url(rid), json={"handled": value})
        assert (r.status_code, r.json()) == (200, {"id": rid, "handled": value})
    assert queue(env) == ([] if value else [rid])


def test_contract_handled_only_changes_that_report(env, db):
    first = failed_report(env)
    second = failed_report(env, "second@example.com")
    conn = sqlite3.connect(db)
    other = conn.execute("SELECT * FROM reports WHERE id = ?", (second,)).fetchone()
    assert env.admin().put(handled_url(first), json={"handled": True}).status_code == 200
    assert conn.execute("SELECT * FROM reports WHERE id = ?", (second,)).fetchone() == other
    conn.close()
    assert queue(env) == [second]


@pytest.mark.parametrize("content", [
    b"{}", b'{"handled": "true"}', b'{"handled": "false"}', b'{"handled": 1}', b'{"handled": 0}',
    b'{"handled": null}', b'{"Handled": true}', b"[]", b"[true]", b"true", b'"handled"', b"null",
    b"not json", b"",
    b'{"handled": true, "extra": 1}',   # "400 for any other body", read literally
])
def test_ac12_any_other_body_is_400_and_changes_nothing(env, db, content):
    rid = failed_report(env)
    admin = env.admin()
    before = dump(db)
    r = admin.put(handled_url(rid), content=content, headers={"content-type": "application/json"})
    err(r, 400, INVALID)
    assert dump(db) == before


def test_ac12_done_running_unknown_and_ownerless_reports_are_404(env, db, add_report):
    admin = env.admin()
    owner_id = signup(env, "a@example.com")
    cases = [add_report(db, owner_id, "done"), add_report(db, owner_id, "running"),
             add_report(db, None, "failed"), 999_999, 0]
    before = dump(db)
    for rid in cases:
        for value in (True, False):
            err(admin.put(handled_url(rid), json={"handled": value}), 404, NO_REPORT)
    r = admin.put(handled_url("abc"), json={"handled": True})
    assert r.status_code in (400, 404), r.text     # a non-number id isn't named by the spec
    assert dump(db) == before


def test_contract_an_admins_own_failed_report_can_be_handled(env):
    admin = env.admin()
    env.fail_with = ExtractionError("boom")
    rid = upload(admin).json()["id"]
    r = admin.put(handled_url(rid), json={"handled": True})
    assert (r.status_code, r.json()) == (200, {"id": rid, "handled": True})


# ================================================================ undo
def pending_owner(env, email=OWNER_EMAIL):
    return signup(env, email)


def test_ac5_undo_of_an_approval(env, clock):
    rid = pending_owner(env)
    env.approve()
    c = env.client()
    assert env.login(c).status_code == 200
    assert c.get("/api/auth/me").status_code == 200
    assert dashboard(env.admin())["requests"] == []

    clock.t += 30
    r = undo(env, rid)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == REQUEST_KEYS
    assert (body["id"], body["email"], body["status"], body["reason"], body["decided_at"]) == (
        rid, OWNER_EMAIL, "pending", None, None)
    assert body == env.request_for(OWNER_EMAIL)
    assert c.get("/api/auth/me").status_code == 401           # sessions are deleted
    r = env.login(env.client())
    assert (r.status_code, r.json()) == (403, {"error": PENDING_MSG, "status": "pending"})
    dash = dashboard(env.admin())
    assert [q["id"] for q in dash["requests"]] == [rid]
    assert dash["owners"] == []

    env.approve()
    assert c.get("/api/auth/me").status_code == 401           # deleted, not only blocked
    assert env.login(env.client()).status_code == 200


def test_ac5_undo_of_a_rejection_clears_the_reason(env):
    rid = pending_owner(env)
    env.reject(reason="Not a restaurant")
    r = undo(env, rid)
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["reason"], r.json()["decided_at"]) == ("pending", None, None)
    assert [q["id"] for q in dashboard(env.admin())["requests"]] == [rid]
    assert env.login(env.client()).json() == {"error": PENDING_MSG, "status": "pending"}
    env.approve()                                             # it can be decided again
    assert env.login(env.client()).status_code == 200


def test_contract_undo_leaves_other_owners_sessions(env):
    env.admin()
    other, _ = env.owner(email="other@example.com")
    rid = pending_owner(env)
    env.approve()
    assert undo(env, rid).status_code == 200
    assert other.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize("decision", ["approve", "reject"])
@pytest.mark.parametrize("seconds,ok", [(0, True), (599, True), (600, True), (601, False),
                                        (86_400, False)])
def test_ac19_ac13_undo_window_is_600_seconds(env, db, clock, decision, seconds, ok):
    rid = pending_owner(env)
    clock.t += 5000                       # the window starts at the decision, not the sign-up
    getattr(env, decision)()
    env.admin()
    clock.t += seconds
    before = dump(db)
    r = undo(env, rid)
    if ok:
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "pending"
    else:
        err(r, 409, TOO_LATE)
        assert dump(db) == before


def test_contract_the_window_restarts_with_a_new_decision(env, clock):
    rid = pending_owner(env)
    env.approve()
    clock.t += 500
    assert undo(env, rid).status_code == 200
    env.reject(reason="No")
    clock.t += 600
    assert undo(env, rid).status_code == 200


def test_ac13_undo_of_a_pending_request(env, db):
    rid = pending_owner(env)
    env.admin()
    before = dump(db)
    err(undo(env, rid), 409, WAITING)
    assert dump(db) == before


def test_ac13_undo_twice(env):
    rid = pending_owner(env)
    env.approve()
    assert undo(env, rid).status_code == 200
    err(undo(env, rid), 409, WAITING)


@pytest.mark.parametrize("fails", [False, True], ids=["done", "failed"])
def test_ac13_undo_for_an_owner_with_any_report(env, db, fails):
    env.admin()
    c, user = env.owner()
    if fails:
        env.fail_with = ExtractionError("boom")
    r = upload(c)
    assert r.status_code == 202, r.text
    before = dump(db)
    err(undo(env, user["id"]), 409, HAS_REPORT)
    assert dump(db) == before
    assert c.get("/api/auth/me").status_code == 200


def test_ac13_undo_for_an_owner_with_a_running_report(env, db, add_report):
    rid = pending_owner(env)
    env.approve()
    add_report(db, rid, "running")
    before = dump(db)
    err(undo(env, rid), 409, HAS_REPORT)
    assert dump(db) == before


@pytest.mark.parametrize("which", ["unknown", "admin", "zero"])
def test_contract_undo_of_an_unknown_id_or_an_admin_is_404(env, db, which):
    admin = env.admin()
    rid = {"unknown": 999_999, "zero": 0, "admin": admin.get("/api/auth/me").json()["id"]}[which]
    before = dump(db)
    err(undo(env, rid), 404, NO_REQUEST)
    assert dump(db) == before
    assert admin.get("/api/auth/me").status_code == 200


def test_ac26_a_second_admin_gets_409(env):
    rid = pending_owner(env)
    env.admin()
    env.create_admin("second-admin@example.com", "admin pass 2")
    second = env.client()
    r = env.login(second, "second-admin@example.com", "admin pass 2")
    assert r.status_code == 200, r.text
    env.approve()
    err(second.post(f"/api/admin/requests/{rid}/approve"), 409, DECIDED_MSG)
    err(second.post(f"/api/admin/requests/{rid}/reject", json={"reason": "x"}), 409, DECIDED_MSG)
    assert env.request_for(OWNER_EMAIL)["status"] == "approved"


# ================================================================ reject reason, unchanged (AC-14)
@pytest.mark.parametrize("length,ok", [(1, True), (500, True), (501, False), (0, False)])
def test_ac14_reject_reason_boundaries_and_the_owner_sees_it(env, length, ok):
    rid = pending_owner(env)
    r = env.admin().post(f"/api/admin/requests/{rid}/reject", json={"reason": "r" * length})
    if ok:
        assert r.status_code == 200, r.text
        assert env.login(env.client()).json()["reason"] == "r" * length
    else:
        err(r, 400, "Enter a reason for rejecting (1-500 characters).")
        assert env.request_for(OWNER_EMAIL)["status"] == "pending"


@pytest.mark.parametrize("content", [b"{}", b'{"handled": "true"}', b"not json"])
def test_ac12_the_body_is_checked_before_the_report_is_looked_up(env, content):
    """Clarification 3."""
    r = env.admin().put(handled_url(999_999), content=content,
                        headers={"content-type": "application/json"})
    err(r, 400, INVALID)
