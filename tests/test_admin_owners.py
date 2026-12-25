"""Admin owners list: GET /api/admin/owners (specs/admin-owners-list.md, AC-1..AC-3, AC-6, AC-7,
AC-9, AC-10, AC-12..AC-15, plus the API contract).

Black-box: the HTTP API, the admin CLI and raw sqlite3 access to the temporary database. Report
rows in states the API can't easily produce are written directly: a row the app itself created (in a
throwaway database) is used as the template, and the owner column is found as the only non-report
column of `reports` that holds that owner's user id.
"""
import base64
import re
import sqlite3
import sys

import pytest

pytest.importorskip("fastapi")

from test_web_auth import (  # noqa: E402,F401
    ADMIN_EMAIL, ADMIN_REQ, NOT_LOGGED_IN, OWNER_EMAIL, OWNER_PW, THIRTY_DAYS,
    Env, clock, cli, db, env, err, iso, upload,
)

URL = "/api/admin/owners"
KEYS = {"id", "email", "business_name", "business_address", "status", "reason", "created_at",
        "report_count", "last_report_at", "month_count", "report_limit"}
REPORT_FIELDS = {"id", "restaurant_name", "restaurant_type", "file_name", "end_date", "days",
                 "status", "error", "review_count", "skipped_count", "created_at", "finished_at"}


# ------------------------------------------------------------------ helpers
@pytest.fixture
def template(tmp_path_factory, cli, clock):
    """(owner column name, a full report row as a dict) taken from a throwaway database."""
    path = tmp_path_factory.mktemp("probe") / "probe.db"
    e = Env(path, clock, cli)
    # pad the ids so the probe owner's id can't be confused with a 0/1 flag column
    for i in range(3):
        assert e.signup(email=f"pad{i}@example.com").status_code == 201
    c, user = e.owner(email="probe@example.com")
    assert user["id"] >= 3
    r = upload(c)
    assert r.status_code == 202 and r.json()["status"] == "done", r.text
    conn = sqlite3.connect(path)
    cols = [x[1] for x in conn.execute("PRAGMA table_info(reports)")]
    row = dict(zip(cols, conn.execute("SELECT * FROM reports WHERE id = ?",
                                      (r.json()["id"],)).fetchone()))
    conn.close()
    owner_cols = [k for k in cols if k not in REPORT_FIELDS | {"html"} and row[k] == user["id"]]
    assert len(owner_cols) == 1, row
    return owner_cols[0], row


@pytest.fixture
def add_report(template):
    owner_col, base = template

    def _add(path, owner_id, status="done", created_at="2026-12-01T10:00:00Z", **over):
        row = dict(base)
        row.pop("id")
        row.update({owner_col: owner_id, "status": status, "created_at": created_at,
                    "finished_at": None if status == "running" else created_at,
                    "error": "it broke" if status == "failed" else None})
        row.update(over)
        conn = sqlite3.connect(path)
        cur = conn.execute(
            "INSERT INTO reports ({}) VALUES ({})".format(
                ", ".join(row), ", ".join("?" * len(row))), list(row.values()))
        conn.commit()
        conn.close()
        return cur.lastrowid

    return _add


def signup(env, email, name="Harbor Lane", address="12 Pier Rd, Seattle, WA"):
    """Sign up (pending) and return the account id."""
    r = env.signup(email=email, business_name=name, business_address=address)
    assert r.status_code == 201, r.text
    return env.request_for(email)["id"]


def owners(env):
    r = env.admin().get(URL)
    assert r.status_code == 200, r.text
    return r.json()


def by_email(rows):
    return {o["email"]: o for o in rows}


def usage(o):
    return o["report_count"], o["last_report_at"]


def dump(path):
    """Schema plus every row of every table."""
    conn = sqlite3.connect(path)
    try:
        schema = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
        tables = [n for t, n, _ in schema if t == "table"]
        return schema, {t: sorted(map(repr, conn.execute(f'SELECT * FROM "{t}"'))) for t in tables}
    finally:
        conn.close()


# ================================================================ AC-1 / contract shape
def test_ac1_three_owners_exact_objects_newest_first(env, clock):
    env.admin()
    clock.t = 1_000_000
    p = signup(env, "pending@example.com", "Pending Pho", "1 A St")
    clock.t = 1_000_100
    a = signup(env, "approved@example.com", "Approved Arepas", "2 B St")
    clock.t = 1_000_200
    r = signup(env, "rejected@example.com", "Rejected Ramen", "3 C St")
    clock.t = 1_000_300
    env.approve("approved@example.com")
    env.reject("rejected@example.com", "  Not a restaurant ")

    def obj(i, email, name, addr, status, reason, t):
        return {"id": i, "email": email, "business_name": name, "business_address": addr,
                "status": status, "reason": reason, "created_at": iso(t),
                "report_count": 0, "last_report_at": None, "month_count": 0, "report_limit": 5}

    rows = owners(env)
    assert rows == [
        obj(r, "rejected@example.com", "Rejected Ramen", "3 C St", "rejected",
            "Not a restaurant", 1_000_200),
        obj(a, "approved@example.com", "Approved Arepas", "2 B St", "approved", None, 1_000_100),
        obj(p, "pending@example.com", "Pending Pho", "1 A St", "pending", None, 1_000_000),
    ]
    for o in rows:
        assert set(o) == KEYS
        assert type(o["id"]) is int and type(o["report_count"]) is int
    assert ADMIN_EMAIL not in [o["email"] for o in rows]


def test_ac1_fields_match_request_object(env):
    signup(env, "x@example.com")
    env.reject("x@example.com", "Nope")
    req = env.request_for("x@example.com")
    (o,) = owners(env)
    for k in ("id", "email", "business_name", "business_address", "status", "reason", "created_at"):
        assert o[k] == req[k], k


def test_contract_unknown_query_parameters_are_ignored(env, add_report, db):
    a = signup(env, "a@example.com")
    signup(env, "b@example.com")
    env.approve("a@example.com")
    add_report(db, a)
    plain = owners(env)
    assert len(plain) == 2
    for qs in ("?status=approved", "?status=bogus", "?limit=1&offset=1", "?q=zzz&id=abc"):
        r = env.admin().get(URL + qs)
        assert r.status_code == 200, (qs, r.text)
        assert r.json() == plain, qs


def test_contract_get_has_no_side_effects_and_is_repeatable(env, add_report, db):
    a = signup(env, "a@example.com")
    signup(env, "b@example.com")
    add_report(db, a)
    add_report(db, a, "running")
    add_report(db, None)
    env.admin()
    before = dump(db)
    first = owners(env)
    assert owners(env) == first
    assert dump(db) == before


# ================================================================ AC-2
def test_ac2_only_done_reports_counted_and_dated(env, add_report, db):
    a = signup(env, "a@example.com")
    # the newer done report is inserted first, so "highest id" is not the answer; the older one
    # finishes last, so "newest finished_at" is not the answer either
    add_report(db, a, "done", "2026-12-05T08:00:00Z", finished_at="2026-12-05T08:01:00Z")
    add_report(db, a, "done", "2026-12-02T08:00:00Z", finished_at="2026-12-09T08:00:00Z")
    add_report(db, a, "failed", "2026-12-07T08:00:00Z")
    add_report(db, a, "running", "2026-12-08T08:00:00Z")
    assert usage(owners(env)[0]) == (2, "2026-12-05T08:00:00Z")


@pytest.mark.parametrize("statuses", [["failed"], ["running"], ["failed", "running", "failed"]])
def test_ac2_no_done_reports_means_zero_and_null(env, add_report, db, statuses):
    a = signup(env, "a@example.com")
    for s in statuses:
        add_report(db, a, s)
    assert usage(owners(env)[0]) == (0, None)


def test_ac2_reports_made_through_the_app_are_counted(env):
    c, _ = env.owner()
    first = upload(c).json()
    second = upload(c).json()
    assert first["status"] == second["status"] == "done"
    (o,) = owners(env)
    assert usage(o) == (2, max(first["created_at"], second["created_at"]))


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_contract_reports_counted_whatever_the_owner_status(env, add_report, db, status):
    a = signup(env, "a@example.com")
    add_report(db, a, "done", "2026-12-03T00:00:00Z")
    if status == "rejected":
        env.reject("a@example.com")
    (o,) = owners(env)
    assert o["status"] == status
    assert usage(o) == (1, "2026-12-03T00:00:00Z")


# ================================================================ AC-3
def test_ac3_counts_are_per_owner_and_ignore_ownerless_and_admin(env, add_report, db):
    admin = env.admin()
    a = signup(env, "a@example.com")
    b = signup(env, "b@example.com")
    signup(env, "none@example.com")
    add_report(db, a, "done", "2026-12-01T00:00:00Z")
    add_report(db, b, "done", "2026-12-02T00:00:00Z")
    add_report(db, b, "done", "2026-12-03T00:00:00Z")
    add_report(db, b, "done", "2026-12-04T00:00:00Z")
    add_report(db, None, "done", "2026-12-20T00:00:00Z")
    admin_id = admin.get("/api/auth/me").json()["id"]
    add_report(db, admin_id, "done", "2026-12-21T00:00:00Z")
    r = upload(admin)  # a report the admin really made through the app
    assert r.status_code == 202 and r.json()["status"] == "done", r.text

    rows = by_email(owners(env))
    assert set(rows) == {"a@example.com", "b@example.com", "none@example.com"}
    assert usage(rows["a@example.com"]) == (1, "2026-12-01T00:00:00Z")
    assert usage(rows["b@example.com"]) == (3, "2026-12-04T00:00:00Z")
    assert usage(rows["none@example.com"]) == (0, None)


# ================================================================ AC-6
def assert_refused(r, status, message):
    err(r, status, message)  # exact body, so it carries no owner data
    assert "a@example.com" not in r.text


def test_ac6_no_cookie_is_401(env):
    signup(env, "a@example.com")
    assert_refused(env.client().get(URL), 401, NOT_LOGGED_IN)
    assert_refused(env.client().get(URL + "?x=1"), 401, NOT_LOGGED_IN)


def test_ac6_unknown_cookie_is_401(env):
    signup(env, "a@example.com")
    c = env.client()
    c.headers["Cookie"] = "session=" + "x" * 43
    assert_refused(c.get(URL), 401, NOT_LOGGED_IN)


def test_ac6_admin_session_expiry_boundary(env, clock):
    signup(env, "a@example.com")
    start = clock.t
    admin = env.admin()
    clock.t = start + THIRTY_DAYS - 1
    assert admin.get(URL).status_code == 200
    clock.t = start + THIRTY_DAYS
    assert_refused(admin.get(URL), 401, NOT_LOGGED_IN)


def test_ac6_approved_owner_is_403(env):
    signup(env, "a@example.com")
    c, _ = env.owner()
    assert_refused(c.get(URL), 403, ADMIN_REQ)
    assert_refused(c.get(URL + "?role=admin"), 403, ADMIN_REQ)


def test_ac6_expired_owner_session_is_401_not_403(env, clock):
    signup(env, "a@example.com")
    c, _ = env.owner()
    clock.t += THIRTY_DAYS
    assert_refused(c.get(URL), 401, NOT_LOGGED_IN)


# ================================================================ AC-7
def test_ac7_no_hashes_or_report_contents_in_response(env, db, add_report):
    c, user = env.owner()
    csv = b"date,rating,text\n2026-12-10,1,ZZREVIEWTEXT cold soup\n2026-12-11,5,ZZPRAISE pho\n"
    r = upload(c, name="ZZRESTAURANT Uploaded", fname="ZZFILE-uploaded.csv", content=csv)
    assert r.status_code == 202 and r.json()["status"] == "done", r.text
    add_report(db, user["id"], "done", "2026-12-15T00:00:00Z",
               restaurant_name="ZZRESTAURANT Direct", file_name="ZZFILE-direct-export.csv",
               html="<html>ZZHTMLREVIEW the waiter was rude</html>")
    add_report(db, user["id"], "failed", file_name="ZZFILE-failed-export.csv",
               error="ZZERRORTEXT model reply cut off")
    res = env.admin().get(URL)
    assert res.status_code == 200, res.text
    body = res.text
    (o,) = res.json()
    assert set(o) == KEYS
    assert o["report_count"] == 2
    assert "ZZ" not in body
    assert OWNER_PW not in body

    # no long stored value (password hash, salt, token hash, report contents) from any table may
    # appear, in raw, hex or base64 form, unless it is one of the contracted fields
    allowed = {o[k] for k in KEYS if isinstance(o[k], str)}
    checked = 0
    conn = sqlite3.connect(db)
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        for row in conn.execute(f'SELECT * FROM "{table}"'):
            for v in row:
                if not isinstance(v, (str, bytes)) or len(v) < 16 or v in allowed:
                    continue
                if isinstance(v, str) and re.fullmatch(r"\d{4}-\d\d-\d\d[T ][\d:.+Z-]+", v):
                    continue
                forms = [v] if isinstance(v, str) else [v.hex(), base64.b64encode(v).decode()]
                for f in forms:
                    assert f not in body, (table, f[:60])
                checked += 1
    conn.close()
    assert checked > 0


# ================================================================ AC-9
@pytest.mark.parametrize("who", ["admin", "owner", "anonymous"])
def test_ac9_post_is_4xx_and_changes_nothing(env, db, add_report, who):
    signup(env, "a@example.com")
    owner_client, user = env.owner()
    add_report(db, user["id"])
    env.admin()
    c = {"admin": env.admin(), "owner": owner_client, "anonymous": env.client()}[who]
    before_list = owners(env)
    before = dump(db)
    r = c.post(URL, json={"email": "new@example.com", "business_name": "New",
                          "status": "approved", "id": user["id"]})
    assert 400 <= r.status_code < 500, (r.status_code, r.text)
    assert "a@example.com" not in r.text
    assert dump(db) == before
    assert owners(env) == before_list


# ================================================================ AC-10
def test_ac10_no_owners_is_empty_list(env):
    r = env.admin().get(URL)
    assert r.status_code == 200
    assert r.json() == []


def test_ac10_admins_and_ownerless_reports_do_not_make_owners(env, db, add_report):
    env.admin()
    env.create_admin("second-admin@example.com")
    add_report(db, None)
    assert upload(env.admin()).status_code == 202
    assert owners(env) == []


# ================================================================ AC-12
def test_ac12_same_created_at_orders_by_id_descending(env):
    env.admin()
    ids = [signup(env, f"{n}@example.com") for n in ("zed", "amy", "moe")]
    assert ids == sorted(ids)
    rows = owners(env)
    assert len({o["created_at"] for o in rows}) == 1
    assert [o["id"] for o in rows] == ids[::-1]


def test_ac12_created_at_wins_over_id(env, clock):
    env.admin()
    clock.t = 1_000_500
    first = signup(env, "first@example.com")
    clock.t = 1_000_100
    second = signup(env, "second@example.com")
    third = signup(env, "third@example.com")
    assert [o["id"] for o in owners(env)] == [first, third, second]


# ================================================================ AC-13
def test_ac13_reapplication_is_pending_with_new_date(env, clock):
    clock.t = 1_000_000
    a = signup(env, OWNER_EMAIL, "Old Name", "1 Old St")
    clock.t = 1_000_100
    b = signup(env, "other@example.com")
    env.reject(OWNER_EMAIL, "Not found")
    assert by_email(owners(env))[OWNER_EMAIL]["reason"] == "Not found"
    clock.t = 1_000_900
    r = env.signup(email=OWNER_EMAIL, business_name="New Name", business_address="2 New St")
    assert r.status_code == 201, r.text
    rows = owners(env)
    assert [o["id"] for o in rows] == [a, b]
    assert rows[0] == {
        "id": a, "email": OWNER_EMAIL, "business_name": "New Name",
        "business_address": "2 New St", "status": "pending", "reason": None,
        "created_at": iso(1_000_900), "report_count": 0, "last_report_at": None,
        "month_count": 0, "report_limit": 5,
    }


# ================================================================ AC-14
def test_ac14_markup_and_unicode_returned_unchanged(env):
    name = '<b>x</b> & "Phở"'
    address = "<i>5</i> Đường Lê Lợi & Co"
    signup(env, "a@example.com", name, address)
    (o,) = owners(env)
    assert o["business_name"] == name
    assert o["business_address"] == address


# ================================================================ AC-15
def traced_get(tmp_path, cli, clock, add_report, n):
    """Build n owners with 3 done reports each; return (rows, expected, SQL statements of one GET).

    sqlite3.connect is wrapped before the app is created, so both long-lived and per-request
    connections carry the trace callback; statements are recorded only during the GET.
    """
    log, recording = [], [False]
    real_connect = sqlite3.connect

    def on_sql(sql):
        if recording[0]:
            log.append(sql)

    def traced_connect(*a, **k):
        conn = real_connect(*a, **k)
        conn.set_trace_callback(on_sql)
        return conn

    path = tmp_path / f"owners{n}.db"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sqlite3, "connect", traced_connect)
        # also cover modules that did `from sqlite3 import connect`
        for mod_name, mod in list(sys.modules.items()):
            if mod_name.startswith("review_insights"):
                for attr, value in list(vars(mod).items()):
                    if value is real_connect:
                        mp.setattr(mod, attr, traced_connect)

        env = Env(path, clock, cli)
        admin = env.admin()
        anon = env.client()
        for i in range(n):
            # stay inside the sign-up limits (docker-deployment.md): under 20 an hour, and
            # fewer than 50 pending, so only every fifth owner is left pending
            clock.t += 200
            assert env.signup(anon, email=f"o{i:03d}@example.com").status_code == 201
            if i % 5 != 1:
                env.approve(f"o{i:03d}@example.com")
        ids = {q["email"]: q["id"] for q in env.requests("all")}
        expected = {}
        for i in range(n):
            email = f"o{i:03d}@example.com"
            stamps = [f"2026-{m:02d}-01T{i // 60:02d}:{i % 60:02d}:00Z" for m in (3, 9, 6)]
            for s in stamps:
                add_report(path, ids[email], "done", s)
            expected[email] = (3, max(stamps))

        recording[0] = True
        r = admin.get(URL)
        recording[0] = False
    assert r.status_code == 200, r.text
    return r.json(), expected, list(log)


def test_ac15_200_owners_counts_and_constant_sql(tmp_path, cli, clock, add_report):
    small_rows, small_expected, small_sql = traced_get(tmp_path, cli, clock, add_report, 2)
    rows, expected, sql = traced_get(tmp_path, cli, clock, add_report, 200)

    assert len(small_rows) == 2 and len(rows) == 200
    for got, pending in ((small_rows, 1), (rows, 40)):
        assert sum(o["status"] == "pending" for o in got) == pending
        assert sum(o["status"] == "approved" for o in got) == len(got) - pending
    assert {o["email"]: usage(o) for o in small_rows} == small_expected
    assert {o["email"]: usage(o) for o in rows} == expected
    assert [o["email"] for o in rows] == [f"o{i:03d}@example.com" for i in range(199, -1, -1)]
    assert small_sql, "no SQL was traced"
    assert len(sql) == len(small_sql), (len(small_sql), len(sql), sql[:20])
    # contract: "Counts come from one grouped query"
    touching = [s for s in sql if re.search(r"\breports\b", s, re.I)]
    assert len(touching) == 1, touching[:5]
    assert re.search(r"\bgroup\s+by\b", touching[0], re.I), touching[0]
