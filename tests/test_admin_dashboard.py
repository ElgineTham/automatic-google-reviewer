"""Admin dashboard API: GET /api/admin/overview (specs/admin-dashboard.md, AC-1..AC-5, AC-10,
AC-11, AC-13..AC-15, AC-18, AC-19, plus the API contract).

Black-box: the HTTP API, the admin CLI and raw sqlite3 access to temporary databases. All data is
fictional, every time comes from the injectable `now` clock, and the extractors are fakes.

Bulk rows are written straight to SQLite. So that no column names beyond the API's are assumed,
they are copied from rows the app itself created in a throwaway database (see `world`).
"""
import base64
import datetime as dt
import getpass
import io
import random
import re
import sqlite3
import sys
import threading
from collections import Counter
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from review_insights import ExtractionError  # noqa: E402
from review_insights.web import admin as admin_cli, create_app  # noqa: E402

from test_web_auth import (  # noqa: E402,F401
    ADMIN_EMAIL, ADMIN_PW, ADMIN_REQ, NOT_LOGGED_IN, OWNER_EMAIL, OWNER_PW, THIRTY_DAYS,
    Clock, Env, FakeExtractor, cli, db, err, iso, session_set_cookie, upload,
)
from test_web_api import wait_for  # noqa: E402
from test_admin_owners import REPORT_FIELDS, add_report, dump, signup, template  # noqa: E402,F401
from test_report_limit import LimitEnv, reuse_admin  # noqa: E402
from test_web_replies import REnv, make_report, neg  # noqa: E402

URL = "/api/admin/overview"
STATUS_MSG = "status must be all or failed."
TOP_KEYS = {"month", "owners", "reports", "recent"}
OWNER_TOTALS = {"approved", "pending", "rejected"}
REPORT_TOTALS = {"done", "failed", "running"}
ROW_KEYS = {"id", "account", "business_name", "email", "status", "error", "review_count",
            "created_at", "finished_at"}
SEATTLE = ZoneInfo("America/Los_Angeles")
ADMIN2_EMAIL = "second-admin@example.com"


def at(*parts):
    """Unix seconds of a Seattle wall-clock time."""
    return dt.datetime(*parts, tzinfo=SEATTLE).timestamp()


NOW = at(2026, 12, 23, 16, 5)


@pytest.fixture
def clock():
    return Clock(NOW)


@pytest.fixture
def env(db, clock, cli):
    return Env(db, clock, cli)


# ------------------------------------------------------------------ API helpers
def overview(c, status=None):
    r = c.get(URL if status is None else f"{URL}?status={status}")
    assert r.status_code == 200, r.text
    return r.json()


def totals(body):
    o, r = body["owners"], body["reports"]
    return (o["approved"], o["pending"], o["rejected"], r["done"], r["failed"], r["running"])


def check_shape(body):
    assert set(body) == TOP_KEYS
    assert re.fullmatch(r"\d{4}-\d\d", body["month"])
    assert set(body["owners"]) == OWNER_TOTALS
    assert set(body["reports"]) == REPORT_TOTALS
    assert all(type(v) is int for v in [*body["owners"].values(), *body["reports"].values()])
    stamp = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"
    for row in body["recent"]:
        assert set(row) == ROW_KEYS
        assert type(row["id"]) is int and type(row["review_count"]) is int
        assert row["account"] in ("owner", "admin")
        assert row["status"] in REPORT_TOTALS
        assert re.fullmatch(stamp, row["created_at"])
        assert row["finished_at"] is None or re.fullmatch(stamp, row["finished_at"])
        assert (row["business_name"] is None) == (row["account"] == "admin")


# ------------------------------------------------------------------ direct-to-SQLite world
class World:
    """A template database holding two admins (nothing else), plus one owner row and one report row
    the app created, used as the shape of every row written directly."""

    def __init__(self, directory):
        self.directory = directory
        self.path = directory / "template.db"
        clock = Clock(NOW)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(getpass, "getpass", lambda prompt="", stream=None: ADMIN_PW)
            for email in (ADMIN_EMAIL, ADMIN2_EMAIL):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    assert admin_cli.main(["create-admin", "--email", email,
                                           "--db", str(self.path)]) == 0
        app = self.app(self.path, clock)
        adm = self.login(app)
        owner = TestClient(app)
        r = owner.post("/api/auth/signup", json={
            "email": "zzshape@example.com", "password": OWNER_PW,
            "business_name": "ZZShape Biz", "business_address": "1 Shape St"})
        assert r.status_code == 201, r.text
        (q,) = adm.get("/api/admin/requests").json()
        assert adm.post(f"/api/admin/requests/{q['id']}/approve").status_code == 200
        r = owner.post("/api/auth/login",
                       json={"email": "zzshape@example.com", "password": OWNER_PW})
        assert r.status_code == 200, r.text
        r = upload(owner)
        assert r.status_code == 202 and r.json()["status"] == "done", r.text

        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        users = [dict(x) for x in conn.execute("SELECT * FROM users ORDER BY id")]
        self.owner_row = next(u for u in users if u["id"] == q["id"])
        self.admin_rows = [u for u in users if u["id"] != q["id"]]
        self.admin_ids = [u["id"] for u in self.admin_rows]
        self.report_row = dict(conn.execute("SELECT * FROM reports").fetchone())

        def column(value):
            cols = [k for k, v in self.owner_row.items() if v == value]
            assert len(cols) == 1, (value, self.owner_row)
            return cols[0]

        self.email_col = column("zzshape@example.com")
        self.role_col = column("owner")
        self.status_col = column("approved")
        self.name_col = column("ZZShape Biz")
        (self.owner_col,) = [k for k, v in self.report_row.items()
                             if k not in REPORT_FIELDS | {"html"} and v == q["id"]]
        conn.execute("DELETE FROM reports")
        conn.execute("DELETE FROM users WHERE id = ?", (q["id"],))
        conn.commit()
        conn.close()

    def copy(self, name):
        path = self.directory / name
        src, dst = sqlite3.connect(self.path), sqlite3.connect(path)
        src.backup(dst)
        src.close()
        dst.close()
        return path

    @staticmethod
    def app(path, clock):
        return create_app(path, extractor_factory=FakeExtractor, run_jobs_inline=True, now=clock)

    @staticmethod
    def login(app, email=ADMIN_EMAIL, password=ADMIN_PW):
        c = TestClient(app)
        r = c.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        c.cookies.clear()
        c.headers["Cookie"] = "session=" + session_set_cookie(r)[1]
        return c

    def insert(self, path, owners=(), reports=()):
        """owners: {id, email, business_name, status}. reports: {id, owner, status, created_at,
        finished_at, error, review_count}. Call after create_app, whose start-up fails old
        `running` rows."""
        conn = sqlite3.connect(path)

        def put(table, row):
            conn.execute("INSERT INTO {} ({}) VALUES ({})".format(
                table, ", ".join(row), ", ".join("?" * len(row))), list(row.values()))

        for o in owners:
            put("users", {**self.owner_row, "id": o["id"], self.email_col: o["email"],
                          self.name_col: o["business_name"], self.status_col: o["status"]})
        for r in reports:
            put("reports", {**self.report_row, "id": r["id"], self.owner_col: r["owner"],
                            "status": r["status"], "created_at": r["created_at"],
                            "finished_at": r["finished_at"], "error": r["error"],
                            "review_count": r["review_count"]})
        conn.commit()
        conn.close()


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return World(tmp_path_factory.mktemp("world"))


def owner(i, status="approved", name=None):
    return {"id": 100 + i, "email": f"o{i:03d}@example.com",
            "business_name": name or f"Fictional Diner {i:03d}", "status": status}


def report(rid, owner_id, status="done", created_at="2026-12-10T12:00:00Z", **over):
    row = {"id": rid, "owner": owner_id, "status": status, "created_at": created_at,
           "finished_at": None if status == "running" else created_at,
           "error": f"reason {rid}" if status == "failed" else None, "review_count": 3}
    row.update(over)
    return row


# ================================================================ AC-1: hand-written numbers
def test_ac1_hand_written_totals_and_recent_rows(env, db, add_report):
    admin = env.admin()
    admin_id = admin.get("/api/auth/me").json()["id"]
    ids = {}
    for key, email, name in [
        ("a", "anchovy@example.com", "Anchovy House"),
        ("b", "basil@example.com", "Basil Corner"),
        ("c", "clove@example.com", "Clove Kitchen"),
        ("d", "dill@example.com", "Dill Deli"),
        ("e", "endive@example.com", "Endive Eatery"),
        ("f", "fennel@example.com", "Fennel Food"),
    ]:
        ids[key] = signup(env, email, name)
    env.approve("anchovy@example.com")
    env.approve("basil@example.com")
    env.approve("clove@example.com")
    env.reject("fennel@example.com", "Not a restaurant")   # d and e stay pending
    ids["admin"] = admin_id
    ids[None] = None

    # key, who, status, created_at (UTC), finished_at, stored error, stored review count
    rows = [
        # last month (November, Seattle): 3 done, 1 failed
        ("n1", "a", "done", "2026-11-03T18:00:00Z", "2026-11-03T18:01:00Z", None, 11),
        ("n2", "b", "done", "2026-11-10T18:00:00Z", "2026-11-10T18:01:00Z", None, 12),
        ("n3", "c", "done", "2026-12-01T07:59:59Z", "2026-12-01T08:02:00Z", None, 13),
        ("nf", "a", "failed", "2026-11-20T18:00:00Z", "2026-11-20T18:01:00Z", "old reason", 14),
        # this month: 4 done (one by the admin), 2 failed, 1 running
        ("d1", "a", "done", "2026-12-01T08:00:00Z", "2026-12-01T08:01:00Z", None, 21),
        ("d2", "b", "done", "2026-12-05T18:00:00Z", "2026-12-05T18:01:00Z", None, 1),
        ("d3", "b", "done", "2026-12-05T18:00:00Z", "2026-12-05T18:03:00Z", None, 23),
        ("d4", "admin", "done", "2026-12-12T18:00:00Z", "2026-12-12T18:01:00Z", None, 24),
        ("f1", "c", "failed", "2026-12-15T18:00:00Z", "2026-12-15T18:01:00Z", "cut off", 25),
        ("f2", "a", "failed", "2026-12-20T18:00:00Z", "2026-12-20T18:01:00Z", "no reply", 26),
        ("r1", "b", "running", "2026-12-23T23:00:00Z", None, None, 27),
        # no account: never counted or listed
        ("x1", None, "done", "2026-12-22T18:00:00Z", "2026-12-22T18:01:00Z", None, 31),
        ("x2", None, "failed", "2026-12-23T23:30:00Z", "2026-12-23T23:31:00Z", "orphan", 32),
    ]
    rid = {}
    for key, who, status, created, finished, error, count in rows:
        rid[key] = add_report(db, ids[who], status, created, finished_at=finished, error=error,
                              review_count=count)

    body = overview(admin)
    check_shape(body)
    assert body["month"] == "2026-12"
    assert body["owners"] == {"approved": 3, "pending": 2, "rejected": 1}
    assert body["reports"] == {"done": 4, "failed": 2, "running": 1}

    def row(key, account, name, email, status, error, count, created, finished):
        return {"id": rid[key], "account": account, "business_name": name, "email": email,
                "status": status, "error": error, "review_count": count, "created_at": created,
                "finished_at": finished}

    a = ("owner", "Anchovy House", "anchovy@example.com")
    b = ("owner", "Basil Corner", "basil@example.com")
    c = ("owner", "Clove Kitchen", "clove@example.com")
    boss = ("admin", None, ADMIN_EMAIL)
    expected = [
        row("r1", *b, "running", None, 27, "2026-12-23T23:00:00Z", None),
        row("f2", *a, "failed", "no reply", 26, "2026-12-20T18:00:00Z", "2026-12-20T18:01:00Z"),
        row("f1", *c, "failed", "cut off", 25, "2026-12-15T18:00:00Z", "2026-12-15T18:01:00Z"),
        row("d4", *boss, "done", None, 24, "2026-12-12T18:00:00Z", "2026-12-12T18:01:00Z"),
        # d2 and d3 share a time: the higher id (d3) comes first
        row("d3", *b, "done", None, 23, "2026-12-05T18:00:00Z", "2026-12-05T18:03:00Z"),
        row("d2", *b, "done", None, 1, "2026-12-05T18:00:00Z", "2026-12-05T18:01:00Z"),
        row("d1", *a, "done", None, 21, "2026-12-01T08:00:00Z", "2026-12-01T08:01:00Z"),
        row("n3", *c, "done", None, 13, "2026-12-01T07:59:59Z", "2026-12-01T08:02:00Z"),
        row("nf", *a, "failed", "old reason", 14, "2026-11-20T18:00:00Z", "2026-11-20T18:01:00Z"),
        row("n2", *b, "done", None, 12, "2026-11-10T18:00:00Z", "2026-11-10T18:01:00Z"),
        row("n1", *a, "done", None, 11, "2026-11-03T18:00:00Z", "2026-11-03T18:01:00Z"),
    ]
    assert len(expected) == 11
    assert body["recent"] == expected

    assert overview(admin, "all") == body
    failed = overview(admin, "failed")
    assert failed["recent"] == [expected[1], expected[2], expected[8]]
    assert (failed["month"], failed["owners"], failed["reports"]) == (
        body["month"], body["owners"], body["reports"])


# ================================================================ AC-2 / AC-3: random databases
SEEDS = range(200)
MONTHS = [(2026, 12), (2027, 1), (2026, 7), (2026, 8), (2026, 3), (2026, 4), (2026, 11),
          (2027, 2), (2028, 2)]


def utc_stamp(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def month_edges(year, month):
    after = (year + 1, 1) if month == 12 else (year, month + 1)
    return at(year, month, 1), at(*after, 1)


def generate(seed):
    """(now, owners, reports) for one random database."""
    rng = random.Random(seed)
    year, month = rng.choice(MONTHS)
    start, end = month_edges(year, month)
    now = rng.choice([start, start + 1, end - 1, start + rng.randrange(1, int(end - start))])

    utc_start = dt.datetime(year, month, 1, tzinfo=dt.timezone.utc).timestamp()
    edges = [start - 1, start, start + 1, end - 1, end, end + 1,   # Seattle month edges
             utc_start - 1, utc_start, utc_start + 3600,           # UTC is in the month, or not
             start + 86400 * 14, start - 86400 * 14, end + 86400 * 3,
             at(year - 1, month, 15, 12)]                          # same month, another year
    pool = rng.sample(edges, rng.randrange(2, 9))                  # small pool: many equal times

    n_owners = rng.choice([0, 1, 3, 8, 15, 30])
    owners = [owner(i, rng.choice(["approved", "pending", "rejected"]),
                    rng.choice([None, f"Phở & Co {i}", f'<b>"{i}"</b>']))
              for i in range(n_owners)]
    n_reports = rng.choice([0, 1, 5, 19, 20, 21, 40, 90])
    ids = rng.sample(range(1, 100_000), n_reports)                 # id order is not time order
    holders = [o["id"] for o in owners] * 3
    reports = []
    for rid in ids:
        who = rng.choice(holders + ["admin", "admin", "admin2", None, None])
        status = rng.choice(["done", "failed", "running"])
        t = rng.choice(pool) if rng.random() < 0.6 else start + rng.randrange(-90, 90) * 86400 + 7
        created = utc_stamp(t)
        if status == "failed":
            error = rng.choice([f"reason {rid}", f"lỗi <x> {rid}", "r" * 250, None])
        else:  # a left-over text, which the API must not pass on
            error = rng.choice([None, None, f"left-over {rid}"])
        reports.append({"id": rid, "owner": who, "status": status, "created_at": created,
                        "finished_at": None if status == "running" else utc_stamp(t + 90),
                        "error": error, "review_count": rng.randrange(0, 500)})
    return now, owners, reports


def resolve_admins(world, reports):
    names = {"admin": world.admin_ids[0], "admin2": world.admin_ids[1]}
    return [{**r, "owner": names.get(r["owner"], r["owner"])} for r in reports]


def seattle_month(t):
    return dt.datetime.fromtimestamp(t, SEATTLE).strftime("%Y-%m")


def parse(stamp):
    return dt.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=dt.timezone.utc).timestamp()


def recount(world, now, owners, reports, status):
    """The spec's counting rules, applied by hand to the generated rows."""
    accounts = {o["id"]: ("owner", o["business_name"], o["email"]) for o in owners}
    for i, email in zip(world.admin_ids, (ADMIN_EMAIL, ADMIN2_EMAIL)):
        accounts[i] = ("admin", None, email)
    owned = [r for r in reports if r["owner"] is not None]
    month = seattle_month(now)

    by_owner_status = {"approved": 0, "pending": 0, "rejected": 0}
    for o in owners:
        by_owner_status[o["status"]] += 1
    by_report_status = {"done": 0, "failed": 0, "running": 0}
    for r in owned:
        if seattle_month(parse(r["created_at"])) == month:
            by_report_status[r["status"]] += 1

    matching = [r for r in owned if status == "all" or r["status"] == "failed"]
    matching.sort(key=lambda r: (parse(r["created_at"]), r["id"]), reverse=True)
    recent = []
    for r in matching[:20]:
        account, name, email = accounts[r["owner"]]
        recent.append({"id": r["id"], "account": account, "business_name": name, "email": email,
                       "status": r["status"],
                       "error": r["error"] if r["status"] == "failed" else None,
                       "review_count": r["review_count"], "created_at": r["created_at"],
                       "finished_at": r["finished_at"]})
    return {"month": month, "owners": by_owner_status, "reports": by_report_status,
            "recent": recent}


def seeded_database(world, seed, tmp_name):
    now, owners, reports = generate(seed)
    reports = resolve_admins(world, reports)
    path = world.copy(tmp_name)
    app = world.app(path, Clock(now))
    client = world.login(app)
    world.insert(path, owners, reports)
    return now, owners, reports, app, client


def test_ac2_the_generator_really_makes_the_edge_cases():
    seen = Counter()
    for seed in SEEDS:
        now, owners, reports = generate(seed)
        assert generate(seed) == (now, owners, reports), f"seed {seed} is not repeatable"
        year, month = map(int, seattle_month(now).split("-"))
        start, end = month_edges(year, month)
        season = "summer" if dt.datetime.fromtimestamp(start, SEATTLE).dst() else "winter"
        owned = [r for r in reports if r["owner"] is not None]
        for r in owned:
            t = parse(r["created_at"])
            for label, edge in (("before start", start - 1), ("at start", start),
                                ("before end", end - 1), ("at end", end)):
                if t == edge:
                    seen[f"{season} {label}"] += 1
        for r in reports:
            who = r["owner"] if r["owner"] in (None, "admin", "admin2") else "owner"
            seen[f"{who} {r['status']}"] += 1
        if len(owned) > 20:
            seen["more than 20"] += 1
            ordered = sorted(owned, key=lambda r: (r["created_at"], r["id"]), reverse=True)
            if ordered[19]["created_at"] == ordered[20]["created_at"]:
                seen["tie across the 20th row"] += 1
        if sum(r["status"] == "failed" for r in owned) > 20:
            seen["more than 20 failed"] += 1
        if not owners and not reports:
            seen["empty"] += 1
    wanted = [f"{s} {e}" for s in ("winter", "summer")
              for e in ("before start", "at start", "before end", "at end")]
    wanted += [f"{w} {s}" for w in ("owner", "admin", "admin2", None) for s in REPORT_TOTALS]
    wanted += ["more than 20", "tie across the 20th row", "more than 20 failed", "empty"]
    missing = {k: seen[k] for k in wanted if seen[k] < 3}
    assert not missing, missing
    assert len(SEEDS) >= 200


@pytest.mark.parametrize("seed", SEEDS)
def test_ac2_api_equals_a_plain_recount(world, seed):
    now, owners, reports, _, client = seeded_database(world, seed, f"ac2-{seed}.db")
    for query, status in ((None, "all"), ("all", "all"), ("failed", "failed")):
        got = overview(client, query)
        check_shape(got)
        assert got == recount(world, now, owners, reports, status), (
            f"SEED {seed}, status={query}, now={utc_stamp(now)}")


@pytest.mark.parametrize("seed", SEEDS)
def test_ac3_done_plus_running_equals_month_counts_plus_admin_used(world, seed):
    """AC-3: the overview agrees with the owners list and /api/usage."""
    _, _, reports, app, client = seeded_database(world, seed, f"ac3-{seed}.db")
    listed = client.get("/api/admin/owners")
    assert listed.status_code == 200, listed.text
    total = sum(o["month_count"] for o in listed.json())
    for c in (client, world.login(app, ADMIN2_EMAIL)):
        usage = c.get("/api/usage")
        assert usage.status_code == 200, usage.text
        total += usage.json()["used"]
    got = overview(client)["reports"]
    assert got["done"] + got["running"] == total, f"SEED {seed}"


# ================================================================ AC-4: real flow through the API
@pytest.fixture
def flow(db, clock, cli):
    """Background jobs that wait on a gate; released at teardown."""
    e = LimitEnv(db, clock, cli, inline=False)
    yield e
    if e.gate is not None:
        e.gate.set()


def test_ac4_accept_finish_and_fail_move_the_report_totals(flow, clock):
    c, _ = flow.owner(business_name="Harbor Lane")
    admin = flow.admin()
    assert overview(admin)["reports"] == {"done": 0, "failed": 0, "running": 0}

    flow.gate = threading.Event()
    r = upload(c)
    assert r.status_code == 202 and r.json()["status"] == "running", r.text
    first = r.json()
    body = overview(admin)
    assert body["reports"] == {"done": 0, "failed": 0, "running": 1}
    assert body["recent"] == [{
        "id": first["id"], "account": "owner", "business_name": "Harbor Lane",
        "email": OWNER_EMAIL, "status": "running", "error": None, "review_count": 3,
        "created_at": iso(NOW), "finished_at": None}]

    clock.t = NOW + 60
    flow.gate.set()
    assert wait_for(c, first["id"])["status"] == "done"
    body = overview(admin)
    assert body["reports"] == {"done": 1, "failed": 0, "running": 0}
    assert (body["recent"][0]["status"], body["recent"][0]["finished_at"]) == ("done", iso(NOW + 60))

    flow.gate = threading.Event()
    flow.fail_with = ExtractionError("model reply cut off")
    second = upload(c).json()
    assert overview(admin)["reports"] == {"done": 1, "failed": 0, "running": 1}
    flow.gate.set()
    stored = wait_for(c, second["id"])
    assert stored["status"] == "failed" and stored["error"]
    body = overview(admin)
    assert body["reports"] == {"done": 1, "failed": 1, "running": 0}
    newest = body["recent"][0]
    assert (newest["id"], newest["status"], newest["error"]) == (
        second["id"], "failed", stored["error"])
    assert [x["id"] for x in overview(admin, "failed")["recent"]] == [second["id"]]


def test_ac4_sign_up_approve_reject_and_reapply_move_the_owner_totals(env):
    admin = env.admin()

    def got():
        o = overview(admin)["owners"]
        return o["approved"], o["pending"], o["rejected"]

    assert got() == (0, 0, 0)
    signup(env, "a@example.com")
    assert got() == (0, 1, 0)
    signup(env, "b@example.com")
    assert got() == (0, 2, 0)
    env.approve("a@example.com")
    assert got() == (1, 1, 0)
    env.reject("b@example.com", "Not a restaurant")
    assert got() == (1, 0, 1)
    signup(env, "b@example.com")
    assert got() == (1, 1, 0)


def test_contract_owner_totals_are_not_limited_to_this_month(env, clock):
    clock.t = at(2025, 3, 1, 12)
    admin = env.admin()
    signup(env, "old@example.com")
    env.approve("old@example.com")
    signup(env, "waiting@example.com")
    clock.t = at(2025, 3, 2, 12)
    assert overview(admin)["owners"] == {"approved": 1, "pending": 1, "rejected": 0}
    clock.t = at(2025, 3, 30, 12)   # still within the admin session, next month is April
    assert totals(overview(admin))[:3] == (1, 1, 0)


# ================================================================ AC-5: newest 20
def seeded(world, name, reports, owners=(owner(1),), now=NOW):
    path = world.copy(name)
    client = world.login(world.app(path, Clock(now)))
    world.insert(path, owners, reports)
    return path, client


@pytest.mark.parametrize("n,shown", [(19, 19), (20, 20), (21, 20), (25, 20)])
def test_ac5_newest_twenty(world, n, shown):
    # ids run against time: report id 1 is the newest
    reports = [report(i, 101, "done", f"2026-12-{23 - (i - 1) // 2:02d}T{20 - (i - 1) % 2}:00:00Z")
               for i in range(1, n + 1)]
    _, client = seeded(world, f"ac5-{n}.db", reports)
    body = overview(client)
    assert [r["id"] for r in body["recent"]] == list(range(1, shown + 1))
    assert body["reports"] == {"done": n, "failed": 0, "running": 0}


def test_ac5_failed_filter_gives_the_newest_twenty_failures_of_21_among_60(world):
    # one report a day going back from December 23; every third one failed (21 in all)
    day0 = dt.datetime(2026, 12, 23, 20, 0, 0, tzinfo=dt.timezone.utc)
    failed_ids = list(range(1, 62, 3))[:21]
    reports = [report(i, 101, "failed" if i in failed_ids else "done",
                      utc_stamp((day0 - dt.timedelta(days=i - 1)).timestamp()))
               for i in range(1, 62)]
    reports = [r for r in reports if r["id"] != 60]
    assert len(reports) == 60 and sum(r["status"] == "failed" for r in reports) == 21
    _, client = seeded(world, "ac5-failed.db", reports)
    body = overview(client, "failed")
    assert [r["id"] for r in body["recent"]] == [
        1, 4, 7, 10, 13, 16, 19, 22, 25, 28, 31, 34, 37, 40, 43, 46, 49, 52, 55, 58]
    assert all(r["status"] == "failed" for r in body["recent"])
    assert [r["id"] for r in overview(client)["recent"]] == list(range(1, 21))
    # December 1..23: ids 1..23, of which 1, 4, ..., 22 failed
    assert body["reports"] == {"done": 15, "failed": 8, "running": 0}
    assert overview(client)["reports"] == body["reports"]


def test_ac5_equal_times_are_cut_at_twenty_by_id_descending(world):
    reports = [report(i, 101) for i in range(1, 24)]
    _, client = seeded(world, "ac5-ties.db", reports)
    assert [r["id"] for r in overview(client)["recent"]] == list(range(23, 3, -1))


# ================================================================ AC-10: access and bad input
def refused(r, status, message):
    err(r, status, message)   # the exact body, so it carries no data


@pytest.fixture
def populated(env, db, add_report):
    a = signup(env, "zzowner@example.com", "ZZ Planted Place")
    add_report(db, a, "failed", "2026-12-10T00:00:00Z", error="ZZ planted reason")
    return env


QUERIES = ["", "?status=all", "?status=failed", "?status=done"]


@pytest.mark.parametrize("query", QUERIES)
def test_ac10_no_cookie_or_unknown_cookie_is_401(populated, query):
    # "?status=done" without a login: literal reading, the login check comes first
    refused(populated.client().get(URL + query), 401, NOT_LOGGED_IN)
    c = populated.client()
    c.headers["Cookie"] = "session=" + "x" * 43
    refused(c.get(URL + query), 401, NOT_LOGGED_IN)


def test_ac10_expired_admin_session_boundary(populated, clock):
    admin = populated.admin()
    start = clock.t
    clock.t = start + THIRTY_DAYS - 1
    assert admin.get(URL).status_code == 200
    clock.t = start + THIRTY_DAYS
    for query in QUERIES:
        refused(admin.get(URL + query), 401, NOT_LOGGED_IN)


@pytest.mark.parametrize("query", QUERIES)
def test_ac10_owner_is_403_and_expired_owner_is_401(populated, clock, query):
    c, _ = populated.owner()
    refused(c.get(URL + query), 403, ADMIN_REQ)
    clock.t += THIRTY_DAYS
    refused(c.get(URL + query), 401, NOT_LOGGED_IN)


@pytest.mark.parametrize("value", [
    "done", "", "FAILED", "Failed", "All", "running", "pending", "failed%20", "%20all",
    "failed,all", "1",
])
def test_ac10_any_other_status_is_400(populated, value):
    refused(populated.admin().get(f"{URL}?status={value}"), 400, STATUS_MSG)


def test_contract_get_has_no_side_effects_and_is_repeatable(populated, db, add_report):
    add_report(db, None)
    admin = populated.admin()
    before = dump(db)   # schema and every row
    first = overview(admin)
    assert overview(admin) == first
    overview(admin, "failed")
    admin.get(URL + "?status=done")
    assert dump(db) == before


@pytest.mark.parametrize("method", ["post", "put", "delete", "patch"])
def test_contract_other_methods_change_nothing(populated, db, method):
    admin = populated.admin()
    before = dump(db)
    r = getattr(admin, method)(URL)
    assert 400 <= r.status_code < 500, (r.status_code, r.text)
    assert "ZZ" not in r.text
    assert dump(db) == before


# ================================================================ AC-11: nothing from inside reports
def test_ac11_report_contents_and_hashes_never_appear(db, clock, cli):
    clock.t = at(2026, 12, 20, 12)
    env = REnv(db, clock, cli)
    env.extractor.default = "ZZDRAFTTEXT we are so sorry\n\n– ZZSIGNOFF"
    c, user = env.owner(business_name="Plain Biz")
    csv = (b"date,rating,text\n2026-12-10,1,ZZREVIEWTEXT cold soup\n"
           b"2026-12-11,2,ZZSECONDREVIEW slow\n2026-12-12,5,ZZPRAISE pho\n")
    rid = make_report(c, name="ZZRESTAURANT", content=csv)
    reviews = neg(c, rid)["reviews"]
    assert reviews
    r = c.post(f"/api/reviews/{reviews[0]['id']}/draft")
    assert r.status_code == 200 and "ZZDRAFTTEXT" in r.json()["draft"], r.text
    assert c.put(f"/api/reports/{rid}/steps", json={"done": [731, 977]}).status_code == 200
    conn = sqlite3.connect(db)
    conn.execute("UPDATE reports SET file_name = 'ZZFILE-export.csv', "
                 "html = '<html>ZZHTMLBODY rude waiter</html>', restaurant_type = 'ZZTYPE', "
                 "end_date = '1999-09-09', days = 364, skipped_count = 9999 WHERE id = ?", (rid,))
    conn.commit()
    conn.close()

    admin = env.admin()
    for query in (None, "failed"):
        res = admin.get(URL if query is None else f"{URL}?status={query}")
        assert res.status_code == 200, res.text
        body = res.text
        for planted in ("ZZ", "1999-09-09", "9999", OWNER_PW, "731", "977", "Great pho"):
            assert planted not in body, planted
        check_shape(res.json())

    res = admin.get(URL)
    assert [x["id"] for x in res.json()["recent"]] == [rid]
    allowed = {OWNER_EMAIL, "Plain Biz", ADMIN_EMAIL}
    checked = 0
    conn = sqlite3.connect(db)
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        for row in conn.execute(f'SELECT * FROM "{table}"'):
            for v in row:
                if not isinstance(v, (str, bytes)) or len(v) < 16 or v in allowed:
                    continue
                if isinstance(v, str) and re.fullmatch(r"\d{4}-\d\d-\d\d[T ][\d:.+Z-]+", v):
                    continue
                forms = [v] if isinstance(v, str) else [v.hex(), base64.b64encode(v).decode()]
                for f in forms:
                    assert f not in res.text, (table, f[:60])
                checked += 1
    conn.close()
    assert checked > 0


# ================================================================ AC-13: nothing at all
@pytest.mark.parametrize("query", [None, "failed"])
def test_ac13_no_owners_and_no_reports(env, query):
    assert overview(env.admin(), query) == {
        "month": "2026-12",
        "owners": {"approved": 0, "pending": 0, "rejected": 0},
        "reports": {"done": 0, "failed": 0, "running": 0},
        "recent": [],
    }


def test_ac13_only_ownerless_reports_is_still_all_zeros(env, db, add_report):
    admin = env.admin()
    for status in ("done", "failed", "running"):
        add_report(db, None, status, "2026-12-10T00:00:00Z")
    body = overview(admin)
    assert totals(body) == (0, 0, 0, 0, 0, 0)
    assert body["recent"] == []


# ================================================================ AC-14: month edges
@pytest.mark.parametrize("now,month,before,first", [
    ((2026, 12, 15, 12), "2026-12", "2026-12-01T07:59:59Z", "2026-12-01T08:00:00Z"),  # winter
    ((2026, 7, 15, 12), "2026-07", "2026-07-01T06:59:59Z", "2026-07-01T07:00:00Z"),   # summer
    ((2027, 1, 15, 12), "2027-01", "2027-01-01T07:59:59Z", "2027-01-01T08:00:00Z"),   # new year
])
def test_ac14_one_second_each_side_of_the_first_of_the_month(world, now, month, before, first):
    path, client = seeded(world, f"ac14-{month}.db", [report(1, 101, "done", before)],
                          now=at(*now))
    body = overview(client)
    assert body["month"] == month
    assert body["reports"] == {"done": 0, "failed": 0, "running": 0}
    assert [r["id"] for r in body["recent"]] == [1]   # recent is from any month
    world.insert(path, reports=[report(2, 101, "failed", first)])
    body = overview(client)
    assert body["reports"] == {"done": 0, "failed": 1, "running": 0}
    assert [r["id"] for r in body["recent"]] == [2, 1]


@pytest.mark.parametrize("last_second,old_month,new_month,utc", [
    ((2026, 12, 31, 23, 59, 59), "2026-12", "2027-01", "2027-01-01T07:59:59Z"),
    ((2026, 7, 31, 23, 59, 59), "2026-07", "2026-08", "2026-08-01T06:59:59Z"),
])
def test_ac14_the_month_turns_at_midnight_in_seattle(env, clock, last_second, old_month,
                                                      new_month, utc):
    clock.t = at(*last_second)
    admin = env.admin()
    r = upload(admin)
    assert r.status_code == 202 and r.json()["status"] == "done", r.text
    body = overview(admin)
    assert (body["month"], body["reports"]["done"]) == (old_month, 1)
    assert body["recent"][0]["created_at"] == utc
    clock.t += 1
    body = overview(admin)
    assert (body["month"], body["reports"]["done"]) == (new_month, 0)
    assert len(body["recent"]) == 1
    assert upload(admin).status_code == 202
    assert overview(admin)["reports"]["done"] == 1


# ================================================================ AC-15
def test_ac15_started_last_month_finished_this_month_counts_for_last_month(flow, clock):
    clock.t = at(2026, 11, 30, 23, 59, 0)
    c, _ = flow.owner()
    admin = flow.admin()
    flow.gate = threading.Event()
    rid = upload(c).json()["id"]
    assert overview(admin)["reports"] == {"done": 0, "failed": 0, "running": 1}

    clock.t = at(2026, 12, 1, 0, 5, 0)
    # literal reading: "running" is a number for this month, so last month's job is not in it
    body = overview(admin)
    assert body["reports"] == {"done": 0, "failed": 0, "running": 0}
    assert [(x["id"], x["status"]) for x in body["recent"]] == [(rid, "running")]

    flow.gate.set()
    assert wait_for(c, rid)["status"] == "done"
    body = overview(admin)
    assert body["reports"] == {"done": 0, "failed": 0, "running": 0}
    assert body["recent"][0]["finished_at"] == "2026-12-01T08:05:00Z"
    clock.t = at(2026, 11, 30, 23, 59, 30)
    assert overview(admin)["reports"] == {"done": 1, "failed": 0, "running": 0}


def test_ac15_a_restart_moves_a_running_report_to_failed_with_its_reason(flow, db, clock, cli):
    c, _ = flow.owner()
    admin = flow.admin()
    flow.gate = threading.Event()
    rid = upload(c).json()["id"]
    assert flow.started.wait(5)
    assert overview(admin)["reports"] == {"done": 0, "failed": 0, "running": 1}

    restarted = LimitEnv(db, clock, cli)
    reuse_admin(restarted, flow)
    body = overview(restarted.admin())
    assert body["reports"] == {"done": 0, "failed": 1, "running": 0}
    stored = c.get(f"/api/reports/{rid}").json()
    assert stored["status"] == "failed" and stored["error"]
    (row,) = body["recent"]
    assert (row["id"], row["status"], row["error"]) == (rid, "failed", stored["error"])


# ================================================================ tracing helpers (AC-18, AC-19)
@contextmanager
def traced_sqlite(on_statement):
    """Every connection opened inside calls on_statement(sql) as each statement starts. Create the
    app inside the block so long-lived and per-request connections are both covered."""
    real = sqlite3.connect

    def connect(*a, **k):
        conn = real(*a, **k)
        conn.set_trace_callback(on_statement)
        return conn

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sqlite3, "connect", connect)
        for name, mod in list(sys.modules.items()):
            if name.startswith("review_insights"):
                for attr, value in list(vars(mod).items()):
                    if value is real:
                        mp.setattr(mod, attr, connect)
        yield real


# ================================================================ AC-18
def sql_of_overview(world, name, n_owners, n_reports, query):
    owners = [owner(i, ("approved", "approved", "pending", "rejected")[i % 4])
              for i in range(n_owners)]
    reports = [report(i + 1, owners[i % n_owners]["id"],
                      ("done", "done", "done", "failed", "running")[i % 5],
                      f"2026-12-{1 + i % 22:02d}T{9 + i % 10:02d}:00:00Z")
               for i in range(n_reports)]
    path = world.copy(name)
    log, recording = [], [False]
    with traced_sqlite(lambda sql: log.append(sql) if recording[0] else None):
        client = world.login(world.app(path, Clock(NOW)))
        world.insert(path, owners, reports)
        recording[0] = True
        body = overview(client, query)
        recording[0] = False
    return body, log


@pytest.mark.parametrize("query", [None, "failed"])
def test_ac18_200_owners_2000_reports_right_totals_and_constant_sql(world, query):
    small, small_sql = sql_of_overview(world, f"ac18-small-{query}.db", 2, 5, query)
    big, big_sql = sql_of_overview(world, f"ac18-big-{query}.db", 200, 2000, query)
    assert small["owners"] == {"approved": 2, "pending": 0, "rejected": 0}
    assert small["reports"] == {"done": 3, "failed": 1, "running": 1}
    assert big["owners"] == {"approved": 100, "pending": 50, "rejected": 50}
    assert big["reports"] == {"done": 1200, "failed": 400, "running": 400}
    assert len(big["recent"]) == 20
    assert len(small["recent"]) == (5 if query is None else 1)
    assert small_sql, "no SQL was traced"
    assert len(big_sql) == len(small_sql), (len(small_sql), len(big_sql), big_sql[:30])


# ================================================================ AC-19
M = 8   # reports that finish (and owners approved) during the requests
FINISHED = "2026-12-23T12:00:00Z"


def flip_owners():
    return [owner(i, "pending") for i in range(1, M + 1)]


def flip_reports():
    return [report(i, 100 + i, "running", f"2026-12-{i:02d}T12:00:00Z") for i in range(1, M + 1)]


def state(i):
    """What a consistent snapshot shows once the first i changes have committed."""
    recent = []
    for n in range(M, 0, -1):
        done = n <= i
        recent.append({
            "id": n, "account": "owner", "business_name": f"Fictional Diner {n:03d}",
            "email": f"o{n:03d}@example.com", "status": "done" if done else "running",
            "error": None, "review_count": 3, "created_at": f"2026-12-{n:02d}T12:00:00Z",
            "finished_at": FINISHED if done else None})
    return {"month": "2026-12", "owners": {"approved": i, "pending": M - i, "rejected": 0},
            "reports": {"done": i, "failed": 0, "running": M - i}, "recent": recent}


def finish_one(world, connect, path, n):
    """In one transaction: report n finishes and owner n is approved. False if readers block it."""
    conn = connect(path, timeout=0, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE reports SET status='done', finished_at=? WHERE id=?", (FINISHED, n))
        conn.execute(f"UPDATE users SET {world.status_col}='approved' WHERE id=?", (100 + n,))
        conn.execute("COMMIT")
        return True
    except sqlite3.OperationalError:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        return False
    finally:
        conn.close()


def interleave(world, path, read, when):
    """Run read() with a commit from another connection just before the chosen statements.

    when(k) says whether to change something before the k-th statement. Returns (result of read(),
    number of statements, changes committed). A writer that the reader blocks is fine: it just does
    not commit at that point, whatever journal mode the database uses.
    """
    seen, applied, armed, failures = [0], [0], [False], []
    with traced_sqlite(lambda sql: hook()) as real:
        def hook():
            if not armed[0]:
                return
            try:
                seen[0] += 1
                if when(seen[0]) and applied[0] < M:
                    if finish_one(world, real, path, applied[0] + 1):
                        applied[0] += 1
            except BaseException as e:   # sqlite would swallow it
                failures.append(e)

        run = read(path)
        armed[0] = True
        result = run()
        armed[0] = False
    assert not failures, failures
    return result, seen[0], applied[0]


def app_reader(world):
    def prepare(path):
        client = world.login(world.app(path, Clock(NOW)))
        world.insert(path, flip_owners(), flip_reports())
        return lambda: overview(client)

    return prepare


def test_ac19_the_interleaving_check_catches_a_torn_read(world):
    """Control for the test below: two separate reads must be seen as inconsistent."""
    path = world.copy("ac19-control.db")
    world.insert(path, flip_owners(), flip_reports())

    def torn_reader(p):
        def read():
            conn = sqlite3.connect(p, isolation_level=None)
            done = conn.execute("SELECT COUNT(*) FROM reports WHERE status='done'").fetchone()[0]
            running = conn.execute(
                "SELECT COUNT(*) FROM reports WHERE status='running'").fetchone()[0]
            conn.close()
            return done, running

        return read

    result, statements, applied = interleave(world, path, torn_reader, lambda k: k == 2)
    assert (statements, applied) == (2, 1)
    assert result == (0, M - 1)   # one report in neither total


def test_ac19_a_commit_before_every_statement_never_tears_the_answer(world):
    result, statements, applied = interleave(
        world, world.copy("ac19-every.db"), app_reader(world), lambda k: True)
    assert statements >= 1 and applied >= 1, (statements, applied)
    assert result in [state(i) for i in range(M + 1)], result


def test_ac19_one_commit_before_each_statement_in_turn(world):
    _, statements, _ = interleave(
        world, world.copy("ac19-dry.db"), app_reader(world), lambda k: False)
    assert statements >= 1
    committed = 0
    for k in range(1, statements + 1):
        result, _, applied = interleave(
            world, world.copy(f"ac19-at-{k}.db"), app_reader(world), lambda n, k=k: n == k)
        committed += applied
        assert result in (state(0), state(1)), f"commit before statement {k}: {result}"
    assert committed >= 1, "the change was never able to commit"


@pytest.mark.parametrize("run", range(5))
def test_ac19_concurrent_writer_while_overview_is_read(world, run):
    n = 20   # all reports fit in `recent`, so the totals must match the rows exactly
    path = world.copy(f"ac19-thread-{run}.db")
    client = world.login(world.app(path, Clock(NOW)))
    world.insert(path, [owner(i, "pending") for i in range(n)],
                 [report(i + 1, 100 + i, "running", "2026-12-10T12:00:00Z") for i in range(n)])
    stop, errors, commits = threading.Event(), [], [0]

    def write():
        rng = random.Random(run)
        try:
            conn = sqlite3.connect(path, timeout=10)
            while not stop.is_set():
                i = rng.randrange(n)
                status = rng.choice(["done", "failed", "running"])
                owner_status = {"done": "approved", "failed": "rejected", "running": "pending"}
                conn.execute("UPDATE reports SET status=?, finished_at=?, error=? WHERE id=?",
                             (status, None if status == "running" else FINISHED,
                              "cut off" if status == "failed" else None, i + 1))
                conn.execute(f"UPDATE users SET {world.status_col}=? WHERE id=?",
                             (owner_status[status], 100 + i))
                conn.commit()
                commits[0] += 1
                stop.wait(0.001)
            conn.close()
        except BaseException as e:
            errors.append(e)

    thread = threading.Thread(target=write, daemon=True)
    thread.start()
    try:
        for _ in range(60):
            body = overview(client)
            seen = Counter(r["status"] for r in body["recent"])
            assert len(body["recent"]) == n
            assert body["reports"] == {s: seen[s] for s in ("done", "failed", "running")}, (
                f"run {run}: totals and rows come from different moments")
            # each report's owner changed in the same transaction as the report
            assert body["owners"] == {"approved": seen["done"], "rejected": seen["failed"],
                                      "pending": seen["running"]}, f"run {run}"
    finally:
        stop.set()
        thread.join(15)
    assert not errors, errors
    assert commits[0] > 0


def test_ac19_real_jobs_finishing_during_requests_are_counted_once(flow):
    admin = flow.admin()   # admins have no monthly limit
    for n in range(20):
        flow.gate = gate = threading.Event()
        r = upload(admin)
        assert r.status_code == 202 and r.json()["status"] == "running", r.text
        rid = r.json()["id"]
        release = threading.Timer(0.005 * (n % 4), gate.set)
        release.start()
        for _ in range(200):
            body = overview(admin)
            done, running = body["reports"]["done"], body["reports"]["running"]
            assert (done, running) in ((n, 1), (n + 1, 0)), (n, body["reports"])
            assert body["recent"][0]["id"] == rid
            assert (body["recent"][0]["status"] == "done") == (done == n + 1), (n, body)
            if done == n + 1:
                break
        release.join()
        assert wait_for(admin, rid)["status"] == "done"
