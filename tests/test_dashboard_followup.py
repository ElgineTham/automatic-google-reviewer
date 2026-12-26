"""Follow-up tests for specs/admin-dashboard-redesign.md: clarifications 10 and 12, an upload that
crosses an undo, undo's effect on the users row, two undos at once, and parallel cost adding.

Black-box: the HTTP API, raw sqlite3 access, and ClaudeExtractor with a faked anthropic SDK.
The index of clarification 10 is checked in test_dashboard_migration.py.
"""
import re
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

import review_insights  # noqa: E402

from test_web_auth import (  # noqa: E402,F401
    NOT_LOGGED_IN, OWNER_EMAIL, Clock, cli, db, err, iso, upload,
)
from test_admin_owners import add_report, dump, signup, template  # noqa: E402,F401
from test_report_limit import LimitEnv  # noqa: E402
from test_cost_tracking import METHODS, ext, sdk  # noqa: E402,F401
from dashboard_world import (  # noqa: E402
    World, at, cost_rows, dashboard, owner, report, traced_sqlite,
)

NOW = at(2026, 12, 23, 16, 5)
WAITING = "This request is already waiting."
CHANGED = "This decision has changed since."
TOO_LATE = "Too late to undo."
HAS_REPORT = "This owner has already made a report."
NO_REQUEST = "Request not found."
INVALID = "Invalid request."


@pytest.fixture
def clock():
    return Clock(NOW)


@pytest.fixture
def env(db, clock, cli):
    return LimitEnv(db, clock, cli)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return World(tmp_path_factory.mktemp("world"))


def undo_url(rid):
    return f"/api/admin/requests/{rid}/undo"


def send_undo(env, rid, content=None):
    if content is None:
        return env.admin().post(undo_url(rid))
    return env.admin().post(undo_url(rid), content=content,
                            headers={"content-type": "application/json"})


def decide(env, rid, decision):
    body = {"reason": "Not a real business"} if decision == "reject" else None
    r = env.admin().post(f"/api/admin/requests/{rid}/{decision}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def decided(env, decision="approve", email=OWNER_EMAIL):
    env.admin()
    rid = signup(env, email)
    return rid, decide(env, rid, decision)


# ================================================================ clarification 10: speed
def test_c10_2000_reports_with_125kb_of_html_and_400_to_look_at_answer_within_2s(world,
                                                                                monkeypatch):
    assert "html" in world.report_row
    monkeypatch.setitem(world.report_row, "html", "<p>" + "x" * (125 * 1024 - 3))
    owners = [owner(i) for i in range(100)]
    reports = []
    for i in range(2000):
        who = 100 + i % 100
        if i < 1600:        # finished, all older than every failure
            reports.append(report(i + 1, who, "done", f"2026-12-{1 + i % 8:02d}T20:00:00Z"))
        else:
            reports.append(report(i + 1, who, "failed", f"2026-12-{15 + i % 8:02d}T20:00:00Z"))
    path = world.copy("speed.db")
    try:
        client = world.login(world.app(path, Clock(NOW)))
        world.insert(path, owners, reports)
        assert path.stat().st_size > 2000 * 125 * 1024
        times = []
        for _ in range(2):      # the better of two, so a busy machine doesn't fail it
            start = time.perf_counter()
            body = dashboard(client)
            times.append(time.perf_counter() - start)
        assert body["totals"] == {"done": 1600, "failed": 400, "running": 0}
        assert len(body["attention"]) == 400 and len(body["reports"]) == 2000
        assert min(times) <= 2.0, times
    finally:
        path.unlink(missing_ok=True)    # 250 MB


# ================================================================ clarification 12
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_c12_undo_with_the_answers_decided_at(env, clock, decision):
    clock.t += 100
    rid, answer = decided(env, decision)
    assert answer["decided_at"] == iso(clock.t)
    clock.t += 30
    r = env.admin().post(undo_url(rid), json={"decided_at": answer["decided_at"]})
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["decided_at"], r.json()["reason"]) == ("pending", None, None)


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_c12_a_stale_decided_at_cannot_undo_a_newer_decision(env, db, clock, decision):
    rid, first = decided(env, decision)
    clock.t += 5
    assert send_undo(env, rid).status_code == 200          # another admin
    clock.t += 5
    second = decide(env, rid, decision)
    assert second["decided_at"] != first["decided_at"]
    before = dump(db)
    err(env.admin().post(undo_url(rid), json={"decided_at": first["decided_at"]}), 409, CHANGED)
    assert dump(db) == before
    r = env.admin().post(undo_url(rid), json={"decided_at": second["decided_at"]})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("value", ["2026-12-24T00:04:59Z", "2026-12-24T00:05:01Z", "yesterday", ""])
def test_c12_any_other_string_is_changed(env, db, value):
    """An empty string is read literally: it is given, and differs from the stored one."""
    rid, _ = decided(env)
    before = dump(db)
    err(env.admin().post(undo_url(rid), json={"decided_at": value}), 409, CHANGED)
    assert dump(db) == before


BAD_BODIES = [
    b"{}", b'{"decided_at": null}', b'{"decided_at": 5}', b'{"decided_at": true}',
    b'{"decided_at": ["2026-12-24T00:05:00Z"]}', b'{"Decided_at": "2026-12-24T00:05:00Z"}',
    b'{"decided_at": "2026-12-24T00:05:00Z", "extra": 1}', b"[]", b'"2026-12-24T00:05:00Z"',
    b"5", b"null", b"not json",
]


@pytest.mark.parametrize("content", BAD_BODIES)
def test_c12_any_other_body_is_400_and_changes_nothing(env, db, content):
    rid, _ = decided(env)
    before = dump(db)
    err(send_undo(env, rid, content), 400, INVALID)
    assert dump(db) == before


def test_c12_the_body_is_checked_first_and_404_before_the_decision(env, db):
    admin = env.admin()
    pending = signup(env, "pending@example.com")
    before = dump(db)
    for rid in (999_999, pending):                      # 400 before 404 and before "waiting"
        err(send_undo(env, rid, b"{}"), 400, INVALID)
    for rid in (999_999, admin.get("/api/auth/me").json()["id"]):   # 404 before "changed"
        err(admin.post(undo_url(rid), json={"decided_at": "x"}), 404, NO_REQUEST)
    # waiting before changed
    err(admin.post(undo_url(pending), json={"decided_at": "x"}), 409, WAITING)
    assert dump(db) == before


@pytest.mark.parametrize("has_report", [False, True])
@pytest.mark.parametrize("late", [False, True])
def test_c12_changed_then_too_late_then_has_a_report(env, db, clock, add_report, late, has_report):
    rid, answer = decided(env)
    if has_report:
        add_report(db, rid, "done")
    env.admin()
    clock.t += 601 if late else 600
    before = dump(db)
    err(env.admin().post(undo_url(rid), json={"decided_at": "2000-01-01T00:00:00Z"}), 409, CHANGED)
    assert dump(db) == before
    r = env.admin().post(undo_url(rid), json={"decided_at": answer["decided_at"]})
    if late:
        err(r, 409, TOO_LATE)
    elif has_report:
        err(r, 409, HAS_REPORT)
    else:
        assert r.status_code == 200, r.text
        return
    assert dump(db) == before


# ================================================================ an upload that crosses an undo
def test_upload_past_the_login_check_when_the_owner_is_undone_is_401(env, db):
    env.admin()
    c, user = env.owner()
    other, _ = env.owner(email="other@example.com")
    undone = []
    # the factory is called after the login check and before the report exists
    env.on_factory = lambda: undone.append(send_undo(env, user["id"]))
    r = upload(c)
    assert [u.status_code for u in undone] == [200], [u.text for u in undone]
    err(r, 401, NOT_LOGGED_IN)
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM reports").fetchone() == (0,)
    conn.close()
    assert cost_rows(db) == [] and env.batches == []

    # the next uploads work: another owner's, and this one's once approved again
    r = upload(other)
    assert r.status_code == 202 and r.json()["status"] == "done", r.text
    env.approve()
    again = env.client()
    r = env.login(again)
    assert r.status_code == 200, r.text
    again.headers["Cookie"] = "session=" + r.cookies.get("session")
    r = upload(again)
    assert r.status_code == 202 and r.json()["status"] == "done", r.text
    assert len(dashboard(env.admin())["reports"]) == 2


# ================================================================ what undo leaves in the row
def users_row(path, rid):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return dict(conn.execute("SELECT * FROM users WHERE id = ?", (rid,)).fetchone())
    finally:
        conn.close()


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_undo_sets_reason_and_decided_at_to_null_in_the_users_row(env, db, clock, decision):
    env.admin()
    rid = signup(env, OWNER_EMAIL)
    clock.t += 777                               # unlike the sign-up time
    decide(env, rid, decision)
    before = users_row(db, rid)
    assert before["decided_at"] is not None
    assert before["reason"] == ("Not a real business" if decision == "reject" else None)
    assert send_undo(env, rid).status_code == 200
    after = users_row(db, rid)
    assert (after["reason"], after["decided_at"]) == (None, None)


# ================================================================ two undos at the same time
def both_at_their_write(calls, pattern):
    """Run the calls in two threads. Each waits at its first statement matching `pattern` until the
    other is there too (or 1.5 s pass, when a lock keeps the other away), so a check made before a
    write, without a lock, is made by both. Must run inside `traced_sqlite(hook)`."""
    barrier, local, hits, armed = threading.Barrier(2), threading.local(), [], [False]

    def hook(sql):
        if not armed[0] or not re.match(pattern, sql, re.I) or getattr(local, "waited", False):
            return
        local.waited = True
        hits.append(sql)
        try:
            barrier.wait(1.5)
        except threading.BrokenBarrierError:
            pass

    def run():
        results = [None, None]

        def one(i):
            results[i] = calls[i]()

        armed[0] = True
        threads = [threading.Thread(target=one, args=(i,), daemon=True) for i in (0, 1)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        armed[0] = False
        return results

    return hook, run, hits


WRITE_USERS = r'\s*UPDATE\s+"?users\b'


def test_the_two_undo_harness_catches_a_check_without_a_lock(tmp_path):
    """Control for the test below."""
    path = tmp_path / "control.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE users (status TEXT)")
    conn.execute("INSERT INTO users VALUES ('approved')")
    conn.commit()
    conn.close()

    def racy():
        c = sqlite3.connect(path)
        try:
            if c.execute("SELECT status FROM users").fetchone()[0] == "pending":
                return 409
            c.execute("UPDATE users SET status='pending'")
            c.commit()
            return 200
        finally:
            c.close()

    hook, run, hits = both_at_their_write([racy, racy], WRITE_USERS)
    with traced_sqlite(hook):
        assert run() == [200, 200]
    assert len(hits) == 2


@pytest.mark.parametrize("decision", ["approve", "reject"])
@pytest.mark.parametrize("with_body", [False, True], ids=["no-body", "decided_at"])
def test_two_undos_at_once_give_one_200_and_one_409(db, clock, cli, decision, with_body):
    calls = [None, None]
    hook, run, hits = both_at_their_write([lambda: calls[0](), lambda: calls[1]()], WRITE_USERS)
    with traced_sqlite(hook):
        env = LimitEnv(db, clock, cli)
        rid, answer = decided(env, decision)
        clients = []
        for _ in range(2):
            c = env.client()
            c.headers["Cookie"] = env.admin().headers["Cookie"]
            clients.append(c)
        kw = {"json": {"decided_at": answer["decided_at"]}} if with_body else {}
        calls[:] = [lambda c=c: c.post(undo_url(rid), **kw) for c in clients]
        results = run()
    assert hits, "no UPDATE of users was seen, so nothing was interleaved"
    assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
    (loser,) = [r for r in results if r.status_code == 409]
    assert loser.json() == {"error": WAITING}
    assert env.request_for(OWNER_EMAIL)["status"] == "pending"


# ================================================================ parallel cost adding
# Four threads finish a request together and then pause before every bytecode, so all of them read
# the running total before any of them writes it back: a sum that is not protected loses amounts.
TOKENS = ((1, 2), (30, 40), (500, 600), (7000, 8000))
EXPECTED = 753_100 + 4_321_000       # in 7,531 x 100, out 8,642 x 500


def four_batches(e, sdk):
    sdk.barrier = threading.Barrier(4)
    threads = [threading.Thread(target=METHODS["extract_batch"], args=(e,)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not any(t.is_alive() for t in threads)
    sdk.barrier = None


needs_monitoring = pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="Python 3.12+")


@contextmanager
def slow_opcodes(directory, pause=0.001):
    """Every thread pauses before each bytecode of code under `directory`."""
    mon = sys.monitoring
    tool = mon.PROFILER_ID

    def on_instruction(code, offset):
        if not code.co_filename.startswith(directory):
            return mon.DISABLE
        time.sleep(pause)
        return None

    mon.use_tool_id(tool, "slow_opcodes")
    try:
        mon.register_callback(tool, mon.events.INSTRUCTION, on_instruction)
        mon.restart_events()
        mon.set_events(tool, mon.events.INSTRUCTION)
        yield
    finally:
        mon.set_events(tool, 0)
        mon.register_callback(tool, mon.events.INSTRUCTION, None)
        mon.free_tool_id(tool)


@needs_monitoring
def test_cost_adding_is_safe_when_every_step_of_the_package_is_slow(sdk):
    sdk.queue = [{"tokens": t} for t in TOKENS]
    e = ext()
    with slow_opcodes(str(Path(review_insights.__file__).parent)):
        four_batches(e, sdk)
    assert e.cost_nanousd == EXPECTED


@needs_monitoring
def test_the_slow_steps_break_an_unprotected_sum(tmp_path):
    """Control."""
    source = ("class C:\n    total = 0\n    def add(self, barrier):\n"
              "        barrier.wait(5)\n        self.total += 1000\n")
    namespace = {}
    exec(compile(source, str(tmp_path / "unsafe.py"), "exec"), namespace)
    counter, barrier = namespace["C"](), threading.Barrier(4)
    with slow_opcodes(str(tmp_path)):
        threads = [threading.Thread(target=counter.add, args=(barrier,)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
    assert counter.total < 4000
