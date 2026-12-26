"""Database migration (specs/admin-dashboard-redesign.md: AC-27, AC-22 "old report", and
"Database": at start adds `ai_costs` and `reports.handled_at`, changes nothing else, and a second
start changes nothing).

Two starting points:
- the version before this one: a database filled through the public API, then taken back with the
  literal SQL in BACK, which removes exactly what the spec says this version adds;
- the first web version: a `reports` table written out in literal SQL, with its rows.
"""
import sqlite3

import pytest

pytest.importorskip("fastapi")

from test_web_auth import Clock, Env, cli, db, upload  # noqa: E402,F401
from test_admin_owners import dump  # noqa: E402
from test_web_replies import REnv, make_report, neg  # noqa: E402
from dashboard_world import at, dashboard  # noqa: E402

NOW = at(2026, 12, 23, 16, 5)
BACK = ["DROP TABLE ai_costs", "ALTER TABLE reports DROP COLUMN handled_at",
        "DROP INDEX IF EXISTS reports_owner_status"]      # clarification 10


@pytest.fixture
def clock():
    return Clock(NOW)


def rows_of(path):
    """{table: (column names, sorted rows)}."""
    conn = sqlite3.connect(path)
    try:
        out = {}
        for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            cur = conn.execute(f'SELECT * FROM "{t}"')
            out[t] = ([d[0] for d in cur.description], sorted(cur.fetchall(), key=repr))
        return out
    finally:
        conn.close()


def columns(path, table):
    conn = sqlite3.connect(path)
    try:
        return {c[1]: (c[2].upper(), c[3], c[4], c[5])
                for c in conn.execute(f"PRAGMA table_info({table})")}
    finally:
        conn.close()


def check_new_parts(path):
    assert columns(path, "ai_costs") == {      # name: (type, not null, default, primary key)
        "id": ("INTEGER", 0, None, 1), "user_id": ("INTEGER", 1, None, 0),
        "report_id": ("INTEGER", 0, None, 0), "kind": ("TEXT", 1, None, 0),
        "nanousd": ("INTEGER", 0, None, 0), "created_at": ("TEXT", 1, None, 0)}
    name_type, not_null, default, pk = columns(path, "reports")["handled_at"]
    assert (name_type, not_null, pk) == ("TEXT", 0, 0)
    assert default in (None, "NULL")
    conn = sqlite3.connect(path)    # clarification 10
    try:
        table = conn.execute("SELECT tbl_name FROM sqlite_master WHERE type='index' "
                             "AND name='reports_owner_status'").fetchone()
        indexed = [c[2] for c in conn.execute("PRAGMA index_info(reports_owner_status)")]
    finally:
        conn.close()
    assert table == ("reports",), "the index reports_owner_status is missing"
    assert indexed == ["owner_id", "status", "created_at", "id"]


def test_ac27_a_database_from_the_previous_version_opens_with_everything_intact(db, clock, cli):
    old = REnv(db, clock, cli)
    c, user = old.owner()
    admin = old.admin()
    r = admin.put(f"/api/admin/owners/{user['id']}/limit", json={"limit": 17})
    assert r.status_code == 200, r.text
    rid = make_report(c)
    review = neg(c, rid)["reviews"][0]["id"]
    assert c.post(f"/api/reviews/{review}/draft").status_code == 200
    assert c.put(f"/api/reports/{rid}/steps", json={"done": [1]}).status_code == 200
    assert c.put("/api/settings", json={"reply_tone": "casual", "reply_sign_off": "Sam"}
                 ).status_code == 200
    kept = {url: c.get(url).json() for url in
            ("/api/reports", f"/api/reports/{rid}/negative-reviews", f"/api/reports/{rid}/steps",
             "/api/settings", "/api/usage")}
    html = c.get(f"/api/reports/{rid}/html").text

    conn = sqlite3.connect(db)
    for statement in BACK:
        conn.execute(statement)
    conn.commit()
    conn.close()
    before = rows_of(db)

    new = REnv(db, clock, cli)
    check_new_parts(db)
    after = rows_of(db)
    assert set(after) == set(before) | {"ai_costs"}
    assert after["ai_costs"][1] == []
    for table, (names, rows) in before.items():
        new_names, new_rows = after[table]
        if table == "reports":
            assert new_names == names + ["handled_at"]
            assert sorted(new_rows, key=repr) == sorted([(*r, None) for r in rows], key=repr)
        else:
            assert (new_names, new_rows) == (names, rows), table

    # the same accounts and sessions, on the newly started app
    owner = new.client()
    r = new.login(owner)
    assert r.status_code == 200, r.text
    for url, body in kept.items():
        assert owner.get(url).json() == body, url
    assert owner.get(f"/api/reports/{rid}/html").text == html
    assert kept["/api/usage"]["limit"] == 17

    boss = new.client()
    boss.headers["Cookie"] = admin.headers["Cookie"]
    body = dashboard(boss)
    # AC-22: a report from before has no known cost, never 0
    assert [(x["id"], x["cost_nanousd"], x["handled"]) for x in body["reports"]] == [(rid, None, False)]
    assert body["cost"] == {"reports_nanousd": 0, "drafts_nanousd": 0, "unknown": 1}
    assert [(o["id"], o["report_limit"], o["month_count"]) for o in body["owners"]] == [
        (user["id"], 17, 1)]

    second = dump(db)
    Env(db, clock, cli)
    assert dump(db) == second


def test_ac27_the_first_web_version_database_built_from_literal_sql(db, clock, cli):
    conn = sqlite3.connect(db)
    conn.execute(
        """CREATE TABLE reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT, restaurant_name TEXT NOT NULL,
            restaurant_type TEXT, file_name TEXT NOT NULL, end_date TEXT NOT NULL,
            days INTEGER NOT NULL, status TEXT NOT NULL, error TEXT,
            review_count INTEGER NOT NULL, skipped_count INTEGER NOT NULL,
            created_at TEXT NOT NULL, finished_at TEXT, html TEXT)""")
    conn.execute(
        "INSERT INTO reports VALUES (7, 'Legacy Diner', NULL, 'old.csv', '2026-12-01', 30, "
        "'failed', 'it broke', 3, 0, '2026-12-20T10:00:00Z', '2026-12-20T10:01:00Z', NULL)")
    conn.commit()
    conn.close()

    env = Env(db, clock, cli)
    check_new_parts(db)
    conn = sqlite3.connect(db)
    row = conn.execute("SELECT id, restaurant_name, status, error, created_at, handled_at "
                       "FROM reports").fetchall()
    conn.close()
    assert row == [(7, "Legacy Diner", "failed", "it broke", "2026-12-20T10:00:00Z", None)]
    body = dashboard(env.admin())
    assert body["reports"] == body["attention"] == body["latest"] == []   # no account
    first = dump(db)
    Env(db, clock, cli)
    assert dump(db) == first


def test_contract_a_fresh_database_has_the_new_parts(db, clock, cli):
    Env(db, clock, cli)
    check_new_parts(db)


def test_contract_handled_is_kept_across_a_restart(db, clock, cli):
    env = Env(db, clock, cli)
    admin = env.admin()
    assert upload(admin).status_code == 202
    conn = sqlite3.connect(db)
    conn.execute("UPDATE reports SET status='failed', handled_at='2026-12-23T00:00:00Z'")
    conn.commit()
    conn.close()
    before = dump(db)
    Env(db, clock, cli)
    assert dump(db) == before


def test_c10_a_missing_index_is_added_to_a_database_that_has_everything_else(db, clock, cli):
    Env(db, clock, cli)
    conn = sqlite3.connect(db)
    conn.execute("DROP INDEX IF EXISTS reports_owner_status")
    conn.commit()
    conn.close()
    before = rows_of(db)
    Env(db, clock, cli)
    check_new_parts(db)
    assert rows_of(db) == before
    second = dump(db)
    Env(db, clock, cli)
    assert dump(db) == second
