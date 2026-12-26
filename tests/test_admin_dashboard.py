"""Redesigned admin dashboard API: GET /api/admin/dashboard
(specs/admin-dashboard-redesign.md: AC-1, AC-2, AC-3, AC-6, AC-10, AC-11, AC-16, AC-18..AC-21,
AC-25, plus the API contract).

Black-box: the HTTP API, the admin CLI and raw sqlite3 access to temporary databases. All data is
fictional, every time comes from the injectable `now` clock, and the extractors are fakes.

This file replaces the tests of the removed GET /api/admin/overview. Its counting, privacy,
snapshot, SQL-count and month-edge checks are made here on the new endpoint.
"""
import base64
import random
import re
import sqlite3
import sys
import threading
import types
from collections import Counter

import pytest

pytest.importorskip("fastapi")

from review_insights import ClaudeExtractor, ExtractionError  # noqa: E402
from review_insights.web import create_app  # noqa: E402

from test_web_auth import (  # noqa: E402,F401
    ADMIN_EMAIL, ADMIN_REQ, NOT_LOGGED_IN, OWNER_EMAIL, OWNER_PW, THIRTY_DAYS,
    Clock, Env, cli, db, err, iso, upload,
)
from test_web_api import wait_for  # noqa: E402
from test_admin_owners import add_report, dump, signup, template  # noqa: E402,F401
from test_report_limit import LimitEnv, reuse_admin  # noqa: E402
from test_web_replies import REnv, make_report, neg  # noqa: E402
from dashboard_world import (  # noqa: E402
    ADMIN2_EMAIL, COST_KEYS, FOURTEEN_DAYS, OWNER_ROW_KEYS, REASONS, REQUEST_ROW_KEYS, ROW_KEYS,
    STAMP, TOP_KEYS, TOTAL_KEYS, URL, World, at, dashboard, insert_cost, month_edges, owner, parse,
    reason_of, recount, report, seattle_month, traced_sqlite, utc_stamp,
)

NOW = at(2026, 12, 23, 16, 5)   # 2026-12-24T00:05:00Z


@pytest.fixture
def clock():
    return Clock(NOW)


@pytest.fixture
def env(db, clock, cli):
    return Env(db, clock, cli)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return World(tmp_path_factory.mktemp("world"))


def check_shape(body):
    assert set(body) == TOP_KEYS
    assert re.fullmatch(r"\d{4}-\d\d", body["month"])
    assert type(body["today"]) is int and type(body["days"]) is int
    assert set(body["totals"]) == TOTAL_KEYS
    assert set(body["cost"]) == COST_KEYS
    assert all(type(v) is int for v in [*body["totals"].values(), *body["cost"].values()])
    for q in body["requests"]:
        assert set(q) == REQUEST_ROW_KEYS
        assert re.fullmatch(STAMP, q["created_at"])
    for o in body["owners"]:
        assert set(o) == OWNER_ROW_KEYS
        assert type(o["month_count"]) is int and type(o["report_limit"]) is int
    for row in body["attention"] + body["reports"] + body["latest"]:
        assert set(row) == ROW_KEYS
        assert type(row["id"]) is int and type(row["owner_id"]) is int
        assert type(row["review_count"]) is int and type(row["handled"]) is bool
        assert row["account"] in ("owner", "admin")
        assert row["status"] in TOTAL_KEYS
        assert (row["reason"] is None) == (row["status"] != "failed")
        assert row["reason"] is None or row["reason"] in REASONS
        assert re.fullmatch(STAMP, row["created_at"])
        assert row["finished_at"] is None or re.fullmatch(STAMP, row["finished_at"])
        assert row["day"] is None or type(row["day"]) is int
        assert row["cost_nanousd"] is None or type(row["cost_nanousd"]) is int
        assert (row["business_name"] is None) == (row["account"] == "admin")


def ids(rows):
    return [r["id"] for r in rows]


def seeded(world, name, reports=(), owners=(owner(1),), now=NOW, costs=()):
    path = world.copy(name)
    client = world.login(world.app(path, Clock(now)))
    world.insert(path, owners, reports, costs)
    return path, client


# ================================================================ AC-1: hand-written answer
def test_ac1_hand_written_answer_for_every_field(env, db, clock, add_report):
    admin = env.admin()
    admin_id = admin.get("/api/auth/me").json()["id"]
    who = {"admin": admin_id, None: None}
    signed = {"a": "2026-12-01T12:00:00Z", "b": "2026-12-02T12:00:00Z",
              "c": "2026-12-03T12:00:00Z", "d": "2026-12-05T12:00:00Z",
              "e": "2026-12-04T12:00:00Z", "f": "2026-12-06T12:00:00Z"}
    names = {"a": "Anchovy House", "b": "Basil Corner", "c": "Clove Kitchen", "d": "Dill Deli",
             "e": "Endive Eatery", "f": "Fennel Food"}
    for k, name in names.items():
        clock.t = parse(signed[k])
        who[k] = signup(env, f"{k}@example.com", name, f"{name} Street 1")
    clock.t = NOW
    for k in "abc":
        env.approve(f"{k}@example.com")
    env.reject("f@example.com", "Not a restaurant")   # d and e stay pending
    conn = sqlite3.connect(db)
    conn.execute("UPDATE users SET report_limit = 2 WHERE id = ?", (who["b"],))
    conn.commit()
    conn.close()

    cut = "Claude's reply was cut off before it finished"
    busy = "Claude request failed: Error code: 529 - overloaded_error"
    key = "Claude request failed: Error code: 401 - authentication_error"
    # key, who, status, created_at, finished_at, error, review_count, handled_at
    rows = [
        ("n1", "a", "done", "2026-11-03T18:00:00Z", "2026-11-03T18:01:00Z", None, 11, None),
        ("nf", "c", "failed", "2026-11-20T18:00:00Z", "2026-11-20T18:01:00Z", "old reason", 12, None),
        ("n3", "c", "done", "2026-11-15T18:00:00Z", "2026-11-15T18:01:00Z", None, 13, None),
        ("d1", "a", "done", "2026-12-01T08:00:00Z", "2026-12-01T08:01:00Z", None, 21, None),
        ("fa", "a", "failed", "2026-12-11T18:00:00Z", "2026-12-11T18:01:00Z", key, 22, None),
        ("d2", "a", "done", "2026-12-12T18:00:00Z", "2026-12-12T18:01:00Z", None, 23, None),
        ("d4", "admin", "done", "2026-12-13T18:00:00Z", "2026-12-13T18:01:00Z", None, 24, None),
        ("fh", "c", "failed", "2026-12-14T18:00:00Z", "2026-12-14T18:01:00Z", "boom", 25,
         "2026-12-15T00:00:00Z"),
        ("f1", "c", "failed", "2026-12-15T18:00:00Z", "2026-12-15T18:01:00Z", cut, 26, None),
        ("d3", "b", "done", "2026-12-20T18:00:00Z", "2026-12-20T18:01:00Z", None, 27, None),
        ("f2", "b", "failed", "2026-12-21T18:00:00Z", "2026-12-21T18:01:00Z", busy, 28, None),
        ("r1", "b", "running", "2026-12-23T23:00:00Z", None, None, 29, None),
        ("x1", None, "done", "2026-12-22T18:00:00Z", "2026-12-22T18:01:00Z", None, 31, None),
        ("x2", None, "failed", "2026-12-23T23:30:00Z", "2026-12-23T23:31:00Z", "orphan", 32, None),
        ("x3", None, "running", "2026-12-23T23:40:00Z", None, None, 33, None),
    ]
    rid = {}
    for k, w, status, created, finished, error, count, handled in rows:
        rid[k] = add_report(db, who[w], status, created, finished_at=finished, error=error,
                            review_count=count, handled_at=handled)
    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM ai_costs")
    conn.commit()
    conn.close()
    for k, w, nano, created in [
        ("n1", "a", 7_000_000, "2026-11-03T18:00:00Z"),      # last month: not in the month's cost
        ("d1", "a", 1_100_000, "2026-12-01T08:00:00Z"),
        ("fa", "a", 0, "2026-12-11T18:00:00Z"),               # known to be nothing
        ("d2", "a", None, "2026-12-12T18:00:00Z"),            # unknown
        ("d4", "admin", 2_000_000, "2026-12-13T18:00:00Z"),
        ("f1", "c", 300_000, "2026-12-15T18:00:00Z"),
        ("d3", "b", 40_000, "2026-12-20T18:00:00Z"),
    ]:                                                        # fh and f2 have no row
        insert_cost(db, who[w], rid[k], nano, created)
    insert_cost(db, who["a"], rid["d1"], 5_000, "2026-12-02T10:00:00Z", "draft")
    insert_cost(db, who["a"], rid["n1"], 600, "2026-12-03T10:00:00Z", "draft")   # old report
    insert_cost(db, who["a"], rid["d1"], None, "2026-12-04T10:00:00Z", "draft")
    insert_cost(db, who["a"], rid["n1"], 999, "2026-11-30T10:00:00Z", "draft")   # last month

    def account(k):
        if k == "admin":
            return {"account": "admin", "owner_id": admin_id, "business_name": None,
                    "email": ADMIN_EMAIL}
        return {"account": "owner", "owner_id": who[k], "business_name": names[k],
                "email": f"{k}@example.com"}

    def row(k, w, status, created, finished, count, day, cost, error=None, reason=None,
            handled=False):
        return {"id": rid[k], **account(w), "status": status, "error": error, "reason": reason,
                "handled": handled, "review_count": count, "created_at": created,
                "finished_at": finished, "day": day, "cost_nanousd": cost}

    r1 = row("r1", "b", "running", "2026-12-23T23:00:00Z", None, 29, 23, None)
    f2 = row("f2", "b", "failed", "2026-12-21T18:00:00Z", "2026-12-21T18:01:00Z", 28, 21, None,
             busy, "busy")
    d3 = row("d3", "b", "done", "2026-12-20T18:00:00Z", "2026-12-20T18:01:00Z", 27, 20, 40_000)
    f1 = row("f1", "c", "failed", "2026-12-15T18:00:00Z", "2026-12-15T18:01:00Z", 26, 15, 300_000,
             cut, "cut_off")
    fh = row("fh", "c", "failed", "2026-12-14T18:00:00Z", "2026-12-14T18:01:00Z", 25, 14, None,
             "boom", "other", True)
    d4 = row("d4", "admin", "done", "2026-12-13T18:00:00Z", "2026-12-13T18:01:00Z", 24, 13,
             2_000_000)
    d2 = row("d2", "a", "done", "2026-12-12T18:00:00Z", "2026-12-12T18:01:00Z", 23, 12, None)
    fa = row("fa", "a", "failed", "2026-12-11T18:00:00Z", "2026-12-11T18:01:00Z", 22, 11, 0,
             key, "key")
    d1 = row("d1", "a", "done", "2026-12-01T08:00:00Z", "2026-12-01T08:01:00Z", 21, 1, 1_100_000)

    body = dashboard(admin)
    check_shape(body)
    assert (body["month"], body["today"], body["days"]) == ("2026-12", 23, 31)
    assert body["totals"] == {"done": 4, "failed": 4, "running": 1}
    assert body["cost"] == {
        "reports_nanousd": 3_440_000,     # 1,100,000 + 0 + 2,000,000 + 300,000 + 40,000
        "drafts_nanousd": 5_600,
        "unknown": 3,                     # d2 (null), fh and f2 (no row)
    }
    assert body["requests"] == [
        {"id": who["e"], "business_name": "Endive Eatery",
         "business_address": "Endive Eatery Street 1", "email": "e@example.com",
         "created_at": signed["e"]},
        {"id": who["d"], "business_name": "Dill Deli", "business_address": "Dill Deli Street 1",
         "email": "d@example.com", "created_at": signed["d"]},
    ]
    # fa was followed by d2; fh is handled; nf is older than 14 days
    assert body["attention"] == [f2, f1]
    assert body["reports"] == [r1, f2, d3, f1, fh, d4, d2, fa, d1]
    assert body["latest"] == [r1, f2, d3, f1, fh, d4, d2]
    assert body["owners"] == [
        {"id": who["b"], "business_name": "Basil Corner", "email": "b@example.com",
         "month_count": 2, "report_limit": 2},
        {"id": who["a"], "business_name": "Anchovy House", "email": "a@example.com",
         "month_count": 2, "report_limit": 5},
        {"id": who["c"], "business_name": "Clove Kitchen", "email": "c@example.com",
         "month_count": 0, "report_limit": 5},
    ]


def test_contract_owners_order_ties_by_name_then_id(world):
    owners = [owner(1, name="Delta", limit=10), owner(2, name="Cedar", limit=5),
              owner(3, name="Bravo", limit=5), owner(4, name="Bravo", limit=5),
              owner(5, name="Alpha", limit=100), owner(6, name="Echo", limit=1)]
    reports = [report(1, 101), report(2, 101),          # 2 of 10
               report(3, 102), report(4, 103), report(5, 104), report(6, 105), report(7, 106),
               report(8, 106)]                          # Echo: 2 of 1
    _, client = seeded(world, "owner-order.db", reports, owners)
    got = [(o["business_name"], o["id"], o["month_count"], o["report_limit"])
           for o in dashboard(client)["owners"]]
    assert got == [("Echo", 106, 2, 1), ("Bravo", 103, 1, 5), ("Bravo", 104, 1, 5),
                   ("Cedar", 102, 1, 5), ("Delta", 101, 2, 10), ("Alpha", 105, 1, 100)]


@pytest.mark.parametrize("n,shown", [(0, 0), (1, 1), (6, 6), (7, 7), (8, 7), (25, 7)])
def test_contract_latest_is_the_seven_newest_and_reports_has_no_cap(world, n, shown):
    # ids run against time: report id 1 is the newest
    reports = [report(i, 101, "done", f"2026-12-{23 - (i - 1) // 2:02d}T{20 - (i - 1) % 2}:00:00Z")
               for i in range(1, n + 1)]
    _, client = seeded(world, f"latest-{n}.db", reports)
    body = dashboard(client)
    assert ids(body["latest"]) == list(range(1, shown + 1))
    assert ids(body["reports"]) == list(range(1, n + 1))
    assert body["totals"] == {"done": n, "failed": 0, "running": 0}


def test_contract_equal_times_are_ordered_and_cut_by_id_descending(world):
    reports = [report(i, 101, "failed") for i in range(1, 11)]
    _, client = seeded(world, "ties.db", reports)
    body = dashboard(client)
    assert ids(body["latest"]) == [10, 9, 8, 7, 6, 5, 4]
    assert ids(body["reports"]) == ids(body["attention"]) == list(range(10, 0, -1))


# ================================================================ AC-6 / AC-19: needs attention
def queue_of(world, name, reports, owners=(owner(1), owner(2)), now=NOW):
    _, client = seeded(world, name, reports, owners, now=now)
    return ids(dashboard(client)["attention"])


@pytest.mark.parametrize("label,later,queued", [
    ("own-later-done", report(2, 101, "done", "2026-12-11T12:00:00Z"), []),
    ("other-account-later-done", report(2, 102, "done", "2026-12-11T12:00:00Z"), [1]),
    ("own-earlier-done", report(2, 101, "done", "2026-12-09T12:00:00Z"), [1]),
    ("own-later-running", report(2, 101, "running", "2026-12-11T12:00:00Z"), [1]),
    ("own-later-failed", report(2, 101, "failed", "2026-12-11T12:00:00Z",
                                handled_at="2026-12-11T13:00:00Z"), [1]),
    ("same-time-higher-id", report(2, 101, "done", "2026-12-10T12:00:00Z"), []),
])
def test_ac6_a_failure_leaves_the_queue_after_a_later_finished_report(world, label, later, queued):
    first = report(1, 101, "failed", "2026-12-10T12:00:00Z")
    assert queue_of(world, f"ac6-{label}.db", [first, later]) == queued


def test_ac6_same_time_lower_id_done_is_not_later(world):
    reports = [report(5, 101, "failed"), report(4, 101, "done")]
    assert queue_of(world, "ac6-lower-id.db", reports) == [5]


def test_ac6_admin_accounts_are_separate(world):
    a1, a2 = world.admin_ids
    reports = [report(1, a1, "failed", "2026-12-10T12:00:00Z"),
               report(2, a2, "failed", "2026-12-10T12:00:00Z"),
               report(3, a1, "done", "2026-12-11T12:00:00Z")]
    assert queue_of(world, "ac6-admins.db", reports, owners=()) == [2]


@pytest.mark.parametrize("age,queued", [
    (FOURTEEN_DAYS - 1, [1]), (FOURTEEN_DAYS, [1]), (FOURTEEN_DAYS + 1, []),
])
def test_ac19_fourteen_days_exactly_is_in_one_second_more_is_out(world, age, queued):
    reports = [report(1, 101, "failed", utc_stamp(NOW - age))]
    assert queue_of(world, f"ac19-{age}.db", reports) == queued


def test_contract_handled_and_done_reports_are_not_queued(world):
    reports = [report(1, 101, "failed", handled_at="2026-12-11T00:00:00Z"),
               report(2, 102, "done"), report(3, 102, "running")]
    _, client = seeded(world, "handled-not-queued.db", reports, (owner(1), owner(2)))
    body = dashboard(client)
    assert body["attention"] == []
    assert [(r["id"], r["handled"]) for r in body["reports"]] == [(3, False), (2, False), (1, True)]
    assert body["totals"] == {"done": 1, "failed": 1, "running": 1}


# ================================================================ AC-2 / AC-3: random databases
SEEDS = range(200)
MONTHS = [(2026, 12), (2027, 1), (2026, 7), (2026, 8), (2026, 3), (2026, 4), (2026, 11),
          (2027, 2), (2028, 2)]
ERRORS = [
    "Claude's reply was cut off before it finished", "LLM reply is not valid JSON",
    "extractor returned 2 results for 3 texts", "Claude refused to read the reviews",
    "Claude request failed: authentication_error", "Claude request failed: PERMISSION_ERROR",
    "Claude request failed: your Credit Balance is too low", "Claude request failed: billing_error",
    "Claude request failed: rate_limit_error", "Claude request failed: Overloaded_Error",
    "Claude request failed: Connection error.", "Interrupted by server restart.",
    "Unexpected error.", "lỗi <x>", "r" * 250,
]


def generate(seed):
    """(now, owners, reports, costs) for one random database. Admins are "admin" and "admin2"."""
    rng = random.Random(seed)
    year, month = rng.choice(MONTHS)
    start, end = map(int, month_edges(year, month))
    now = rng.choice([start, start + 1, end - 1, start + rng.randrange(1, end - start)])

    utc_start = int(parse(f"{year:04d}-{month:02d}-01T00:00:00Z"))
    edges = [start - 1, start, start + 1, end - 1, end, end + 1,   # Seattle month edges
             utc_start - 1, utc_start, utc_start + 3600,           # UTC is in the month, or not
             now, now - FOURTEEN_DAYS + 1, now - FOURTEEN_DAYS, now - FOURTEEN_DAYS - 1,
             int(at(year - 1, month, 15, 12))]                     # same month, another year
    pool = rng.sample(edges, rng.randrange(2, 10))                 # small pool: many equal times

    n_owners = rng.choice([0, 1, 3, 8, 15, 30])
    owners = [owner(i, rng.choice(["approved", "pending", "rejected"]),
                    rng.choice([None, f"Phở & Co {i}", "Twin Cafe", f'<b>"{i}"</b>']),
                    limit=rng.choice([1, 2, 5, 20, 21, 100]),
                    created_at=utc_stamp(rng.choice(pool)))
              for i in range(n_owners)]
    n_reports = rng.choice([0, 1, 5, 6, 7, 8, 21, 40, 90])
    rids = rng.sample(range(1, 100_000), n_reports)                # id order is not time order
    holders = [o["id"] for o in owners] * 3
    reports, costs = [], []
    for rid in rids:
        who = rng.choice(holders + ["admin", "admin", "admin2", None, None])
        status = rng.choice(["done", "failed", "running"])
        t = rng.choice(pool) if rng.random() < 0.6 else start + rng.randrange(-40, 40) * 86400 + 7
        if status == "failed" and t > now:     # nothing has failed in the future
            status = "done"
        created = utc_stamp(t)
        if status == "failed":
            error = rng.choice(ERRORS)
        else:  # a left-over text, which the API must not pass on
            error = rng.choice([None, None, f"left-over {rid}"])
        reports.append(report(
            rid, who, status, created,
            finished_at=None if status == "running" else utc_stamp(t + 90), error=error,
            review_count=rng.randrange(0, 500),
            handled_at=utc_stamp(t + 100) if status == "failed" and rng.random() < 0.3 else None))
        if who is None or status == "running":
            continue
        if rng.random() < 0.7:
            nano = rng.choice([None, 0, 1, rng.randrange(1, 10**9)])
            costs.append((who, rid, "report", nano, created))
        for _ in range(rng.choice([0, 0, 1, 2])):
            nano = rng.choice([None, 0, rng.randrange(1, 10**7)])
            costs.append((who, rid, "draft", nano, utc_stamp(rng.choice(edges + [t]))))
    return now, owners, reports, costs


def resolve_admins(world, reports, costs):
    names = {"admin": world.admin_ids[0], "admin2": world.admin_ids[1]}
    return ([{**r, "owner": names.get(r["owner"], r["owner"])} for r in reports],
            [(names.get(c[0], c[0]), *c[1:]) for c in costs])


def seeded_database(world, seed, tmp_name, adjust=lambda now, reports: reports):
    now, owners, reports, costs = generate(seed)
    reports, costs = resolve_admins(world, adjust(now, reports), costs)
    path = world.copy(tmp_name)
    app = world.app(path, Clock(now))
    client = world.login(app)
    world.insert(path, owners, reports, costs)
    return now, owners, reports, costs, app, client


def test_ac2_the_generator_really_makes_the_edge_cases():
    seen = Counter()
    for seed in SEEDS:
        now, owners, reports, costs = generate(seed)
        assert generate(seed) == (now, owners, reports, costs), f"seed {seed} is not repeatable"
        month = seattle_month(now)
        start, end = month_edges(*map(int, month.split("-")))
        season = "summer" if month.endswith(("-04", "-07", "-08")) else "other"
        owned = [r for r in reports if r["owner"] is not None]
        for r in owned:
            t = parse(r["created_at"])
            for label, edge in (("before start", start - 1), ("at start", start),
                                ("before end", end - 1), ("at end", end)):
                if t == edge:
                    seen[f"{season} {label}"] += 1
            if r["status"] == "failed":
                for label, age in (("14d", FOURTEEN_DAYS), ("14d+1", FOURTEEN_DAYS + 1)):
                    if now - t == age:
                        seen[label] += 1
                if r["handled_at"]:
                    seen["handled"] += 1
            if r["status"] == "running" and seattle_month(t) != month:
                seen["running from another month"] += 1
        for r in reports:
            who = r["owner"] if r["owner"] in (None, "admin", "admin2") else "owner"
            seen[f"{who} {r['status']}"] += 1
        if len(owned) > 7:
            seen["more than 7"] += 1
            ordered = sorted(owned, key=lambda r: (r["created_at"], r["id"]), reverse=True)
            if ordered[6]["created_at"] == ordered[7]["created_at"]:
                seen["tie across the 7th row"] += 1
        if not owners and not reports:
            seen["empty"] += 1
    wanted = [f"{s} {e}" for s in ("other", "summer")
              for e in ("before start", "at start", "before end", "at end")]
    wanted += [f"{w} {s}" for w in ("owner", "admin", "admin2", None) for s in TOTAL_KEYS]
    wanted += ["14d", "14d+1", "handled", "running from another month", "more than 7",
               "tie across the 7th row", "empty"]
    missing = {k: seen[k] for k in wanted if seen[k] < 3}
    assert not missing, missing
    assert len(SEEDS) >= 200


@pytest.mark.parametrize("seed", SEEDS)
def test_ac2_api_equals_a_plain_recount(world, seed):
    now, owners, reports, costs, _, client = seeded_database(world, seed, f"ac2-{seed}.db")
    got = dashboard(client)
    check_shape(got)
    expected = recount(world, now, owners, reports, costs)
    for key in sorted(TOP_KEYS):
        assert got[key] == expected[key], f"SEED {seed}, {key}, now={utc_stamp(now)}"


@pytest.mark.parametrize("seed", SEEDS)
def test_ac3_done_plus_running_equals_chart_blocks_and_month_counts(world, seed):
    """AC-3 holds when no running report is from last month, so any such is made finished."""

    def no_old_running(now, reports):
        return [{**r, "status": "done", "finished_at": r["created_at"]}
                if r["status"] == "running" and seattle_month(parse(r["created_at"]))
                != seattle_month(now) else r for r in reports]

    *_, app, client = seeded_database(world, seed, f"ac3-{seed}.db", no_old_running)
    body = dashboard(client)
    total = body["totals"]["done"] + body["totals"]["running"]
    blocks = [r for r in body["reports"] if r["day"] is not None and r["status"] != "failed"]
    assert len(blocks) == total, f"SEED {seed}"
    listed = client.get("/api/admin/owners")
    assert listed.status_code == 200, listed.text
    counted = sum(o["month_count"] for o in listed.json())
    for c in (client, world.login(app, ADMIN2_EMAIL)):
        usage = c.get("/api/usage")
        assert usage.status_code == 200, usage.text
        counted += usage.json()["used"]
    assert total == counted, f"SEED {seed}"


# ================================================================ AC-10: stored error -> reason
RESTART = "Interrupted by server restart."
REASON_TABLE = [
    ("Claude's reply was cut off before it finished (the reviews may be too long)", "cut_off"),
    ("LLM reply is not valid JSON: Expecting ':' delimiter: line 1 column 5378", "garbled"),
    ("LLM reply has no mentions list", "garbled"),
    ("extractor returned 2 results for 3 texts", "garbled"),
    ("Claude refused to answer", "refused"),
    ("Claude request failed: Error code: 401 - {'type': 'authentication_error'}", "key"),
    ("Claude request failed: Error code: 403 - {'type': 'permission_error'}", "key"),
    ("Claude request failed: AUTHENTICATION_ERROR", "key"),
    ("Claude request failed: Your credit balance is too low", "credit"),
    ("Claude request failed: BILLING_ERROR", "credit"),
    ("Claude request failed: permission_error: your Credit Balance is too low", "credit"),
    ("Claude request failed: authentication_error billing_error", "credit"),
    ("Claude request failed: Error code: 429 - {'type': 'rate_limit_error'}", "busy"),
    ("Claude request failed: Error code: 529 - {'type': 'Overloaded_Error'}", "busy"),
    ("Claude request failed: Connection error.", "connection"),
    ("Claude request failed: Error code: 500 - api_error", "connection"),
    (RESTART, "restart"),
    ("Unexpected error while generating the report.", "other"),
    ("No API key found. Set the ANTHROPIC_API_KEY environment variable.", "other"),
    ("authentication_error without the usual start", "other"),
    ("Note: Claude refused", "other"),
]


def test_ac10_each_stored_text_maps_to_its_reason(world):
    reports = [report(i, 101, "failed", error=text) for i, (text, _) in enumerate(REASON_TABLE, 1)]
    _, client = seeded(world, "ac10-table.db", reports)
    got = {r["id"]: (r["error"], r["reason"]) for r in dashboard(client)["reports"]}
    assert got == {i: (text, reason) for i, (text, reason) in enumerate(REASON_TABLE, 1)}
    assert all(reason_of(text) == reason for text, reason in REASON_TABLE)   # the recount's table


class _Raising:
    def __init__(self, exc):
        self.exc = exc

    def extract_batch(self, texts):
        raise self.exc


class _Short:
    def extract_batch(self, texts):
        return []


def _sdk_module(behaviour):
    module = types.ModuleType("anthropic")

    class Anthropic:
        def __init__(self, api_key=None, **kw):
            self.messages = self

        def create(self, **kwargs):
            return behaviour(kwargs)

    module.Anthropic = Anthropic
    return module


def _raises(message):
    def behaviour(kwargs):
        raise RuntimeError(message)

    return behaviour


def _answers(text="{}", stop_reason="end_turn"):
    def behaviour(kwargs):
        return types.SimpleNamespace(
            content=[types.SimpleNamespace(type="text", text=text)], stop_reason=stop_reason,
            model=kwargs["model"],
            usage=types.SimpleNamespace(input_tokens=10, output_tokens=10))

    return behaviour


@pytest.mark.parametrize("behaviour,reason", [
    (_answers(stop_reason="max_tokens"), "cut_off"),
    (_answers(stop_reason="refusal"), "refused"),
    (_answers("not json"), "garbled"),
    (_raises("Error code: 401 - authentication_error"), "key"),
    (_raises("Error code: 403 - permission_error"), "key"),
    (_raises("Error code: 400 - Your credit balance is too low"), "credit"),
    (_raises("Error code: 429 - rate_limit_error"), "busy"),
    (_raises("Error code: 529 - overloaded_error"), "busy"),
    (_raises("Connection error."), "connection"),
], ids=["cut", "refused", "garbled", "auth", "permission", "credit", "rate", "overload", "net"])
def test_ac10_errors_the_real_extractor_produces(db, clock, cli, monkeypatch, behaviour, reason):
    monkeypatch.setitem(sys.modules, "anthropic", _sdk_module(behaviour))
    env = Env(db, clock, cli)
    env.app = create_app(db, extractor_factory=lambda: ClaudeExtractor(api_key="sk-test"),
                         run_jobs_inline=True, now=clock)
    admin = env.admin()
    r = upload(admin)
    assert r.status_code == 202 and r.json()["status"] == "failed", r.text
    (row,) = dashboard(admin)["reports"]
    assert (row["reason"], row["error"]) == (reason, r.json()["error"])


@pytest.mark.parametrize("extractor,reason", [
    (_Short(), "garbled"),
    (_Raising(RuntimeError("boom")), "other"),
], ids=["wrong-count", "crash"])
def test_ac10_errors_the_app_itself_produces(db, clock, cli, extractor, reason):
    env = Env(db, clock, cli, extractor=extractor)
    admin = env.admin()
    r = upload(admin)
    assert r.status_code == 202 and r.json()["status"] == "failed", r.text
    (row,) = dashboard(admin)["attention"]
    assert (row["reason"], row["error"]) == (reason, r.json()["error"])


# ================================================================ real flow through the API
@pytest.fixture
def flow(db, clock, cli):
    """Background jobs that wait on a gate; released at teardown."""
    e = LimitEnv(db, clock, cli, inline=False)
    yield e
    if e.gate is not None:
        e.gate.set()


def test_contract_accept_finish_and_fail_move_the_report_numbers(flow, clock):
    c, user = flow.owner(business_name="Harbor Lane")
    admin = flow.admin()
    assert dashboard(admin)["totals"] == {"done": 0, "failed": 0, "running": 0}

    flow.gate = threading.Event()
    r = upload(c)
    assert r.status_code == 202 and r.json()["status"] == "running", r.text
    first = r.json()
    body = dashboard(admin)
    assert body["totals"] == {"done": 0, "failed": 0, "running": 1}
    assert body["cost"] == {"reports_nanousd": 0, "drafts_nanousd": 0, "unknown": 0}
    assert body["reports"] == body["latest"] == [{
        "id": first["id"], "account": "owner", "owner_id": user["id"],
        "business_name": "Harbor Lane", "email": OWNER_EMAIL, "status": "running", "error": None,
        "reason": None, "handled": False, "review_count": 3, "created_at": iso(NOW),
        "finished_at": None, "day": 23, "cost_nanousd": None}]
    assert body["owners"][0]["month_count"] == 1

    clock.t = NOW + 60
    flow.gate.set()
    assert wait_for(c, first["id"])["status"] == "done"
    body = dashboard(admin)
    assert body["totals"] == {"done": 1, "failed": 0, "running": 0}
    assert (body["reports"][0]["status"], body["reports"][0]["finished_at"]) == ("done", iso(NOW + 60))
    assert body["cost"]["unknown"] == 1     # the fake extractor reports no cost

    flow.gate = threading.Event()
    flow.fail_with = ExtractionError("Claude's reply was cut off")
    second = upload(c).json()
    assert dashboard(admin)["totals"] == {"done": 1, "failed": 0, "running": 1}
    flow.gate.set()
    stored = wait_for(c, second["id"])
    assert stored["status"] == "failed" and stored["error"]
    body = dashboard(admin)
    assert body["totals"] == {"done": 1, "failed": 1, "running": 0}
    newest = body["reports"][0]
    assert (newest["id"], newest["status"], newest["error"], newest["reason"]) == (
        second["id"], "failed", stored["error"], "cut_off")
    assert ids(body["attention"]) == [second["id"]]
    assert body["owners"][0]["month_count"] == 1    # failed reports don't count


def test_contract_sign_up_approve_reject_and_reapply_move_requests_and_owners(env):
    admin = env.admin()

    def got():
        body = dashboard(admin)
        return ([q["email"][0] for q in body["requests"]],
                sorted(o["email"][0] for o in body["owners"]))

    assert got() == ([], [])
    signup(env, "a@example.com")
    assert got() == (["a"], [])
    env.clock.t += 1
    signup(env, "b@example.com")
    assert got() == (["a", "b"], [])
    env.approve("a@example.com")
    assert got() == (["b"], ["a"])
    env.reject("b@example.com", "Not a restaurant")
    assert got() == ([], ["a"])
    signup(env, "b@example.com")
    assert got() == (["b"], ["a"])


def test_contract_requests_and_owners_are_not_limited_to_this_month(env, clock):
    clock.t = at(2025, 3, 1, 12)
    admin = env.admin()
    signup(env, "old@example.com")
    env.approve("old@example.com")
    signup(env, "waiting@example.com")
    clock.t = at(2025, 3, 30, 12)
    body = dashboard(admin)
    assert [q["email"] for q in body["requests"]] == ["waiting@example.com"]
    assert [o["email"] for o in body["owners"]] == ["old@example.com"]


# ================================================================ AC-18: nothing at all
EMPTY = {
    "month": "2026-12", "today": 23, "days": 31,
    "totals": {"done": 0, "failed": 0, "running": 0},
    "cost": {"reports_nanousd": 0, "drafts_nanousd": 0, "unknown": 0},
    "requests": [], "attention": [], "reports": [], "latest": [], "owners": [],
}


def test_ac18_no_owners_and_no_reports(env):
    assert dashboard(env.admin()) == EMPTY


def test_ac18_only_ownerless_reports_is_still_all_zeros(env, db, add_report):
    admin = env.admin()
    for status in ("done", "failed", "running"):
        add_report(db, None, status, "2026-12-20T00:00:00Z")
    assert dashboard(admin) == EMPTY


# ================================================================ AC-20
def test_ac20_on_the_first_only_new_reports_are_listed_but_latest_shows_last_month(world):
    now = at(2027, 1, 1, 9)
    reports = [report(1, 101, "done", "2026-12-20T12:00:00Z"),
               report(2, 101, "running", "2026-12-31T12:00:00Z"),
               report(3, 102, "failed", "2026-12-31T13:00:00Z"),
               report(4, 101, "done", "2027-01-01T08:00:00Z")]
    _, client = seeded(world, "ac20.db", reports, (owner(1), owner(2)), now=now)
    body = dashboard(client)
    assert (body["month"], body["today"], body["days"]) == ("2027-01", 1, 31)
    assert [(r["id"], r["day"]) for r in body["reports"]] == [(4, 1), (2, None)]
    assert [(r["id"], r["day"]) for r in body["latest"]] == [(4, 1), (3, None), (2, None), (1, None)]
    assert body["totals"] == {"done": 1, "failed": 0, "running": 1}
    assert ids(body["attention"]) == [3]          # the queue isn't limited to the month
    assert [o["month_count"] for o in body["owners"]] == [1, 0]


def test_ac20_started_last_month_finished_this_month_counts_for_last_month(flow, clock):
    clock.t = at(2026, 11, 30, 23, 59, 0)
    c, _ = flow.owner()
    admin = flow.admin()
    flow.gate = threading.Event()
    rid = upload(c).json()["id"]
    assert dashboard(admin)["totals"] == {"done": 0, "failed": 0, "running": 1}

    clock.t = at(2026, 12, 1, 0, 5, 0)
    body = dashboard(admin)
    assert body["totals"] == {"done": 0, "failed": 0, "running": 1}
    assert [(x["id"], x["status"], x["day"]) for x in body["reports"]] == [(rid, "running", None)]

    flow.gate.set()
    assert wait_for(c, rid)["status"] == "done"
    body = dashboard(admin)
    assert body["totals"] == {"done": 0, "failed": 0, "running": 0}
    assert body["reports"] == []
    assert body["latest"][0]["finished_at"] == "2026-12-01T08:05:00Z"
    clock.t = at(2026, 11, 30, 23, 59, 30)
    assert dashboard(admin)["totals"] == {"done": 1, "failed": 0, "running": 0}


def test_contract_a_restart_moves_a_running_report_to_failed_and_queues_it(flow, db, clock, cli):
    c, _ = flow.owner()
    admin = flow.admin()
    flow.gate = threading.Event()
    rid = upload(c).json()["id"]
    assert flow.started.wait(5)
    assert dashboard(admin)["totals"] == {"done": 0, "failed": 0, "running": 1}

    restarted = LimitEnv(db, clock, cli)
    reuse_admin(restarted, flow)
    body = dashboard(restarted.admin())
    assert body["totals"] == {"done": 0, "failed": 1, "running": 0}
    stored = c.get(f"/api/reports/{rid}").json()
    (row,) = body["attention"]
    assert (row["id"], row["status"], row["error"], row["reason"]) == (
        rid, "failed", stored["error"], "restart")


# ================================================================ AC-21: month edges
@pytest.mark.parametrize("now,month,days,before,first", [
    ((2026, 12, 15, 12), "2026-12", 31, "2026-12-01T07:59:59Z", "2026-12-01T08:00:00Z"),  # winter
    ((2026, 7, 15, 12), "2026-07", 31, "2026-07-01T06:59:59Z", "2026-07-01T07:00:00Z"),   # summer
    ((2027, 1, 15, 12), "2027-01", 31, "2027-01-01T07:59:59Z", "2027-01-01T08:00:00Z"),
    ((2026, 4, 15, 12), "2026-04", 30, "2026-04-01T06:59:59Z", "2026-04-01T07:00:00Z"),
    ((2027, 2, 15, 12), "2027-02", 28, "2027-02-01T07:59:59Z", "2027-02-01T08:00:00Z"),
    ((2028, 2, 15, 12), "2028-02", 29, "2028-02-01T07:59:59Z", "2028-02-01T08:00:00Z"),
])
def test_ac21_one_second_each_side_of_the_first_of_the_month(world, now, month, days, before, first):
    path, client = seeded(world, f"ac21-{month}.db", [report(1, 101, "done", before)], now=at(*now))
    body = dashboard(client)
    assert (body["month"], body["today"], body["days"]) == (month, 15, days)
    assert body["totals"] == {"done": 0, "failed": 0, "running": 0}
    assert body["reports"] == []
    assert ids(body["latest"]) == [1]
    world.insert(path, reports=[report(2, 101, "failed", first)])
    body = dashboard(client)
    assert body["totals"] == {"done": 0, "failed": 1, "running": 0}
    assert [(r["id"], r["day"]) for r in body["reports"]] == [(2, 1)]
    assert ids(body["latest"]) == [2, 1]


@pytest.mark.parametrize("last_second,old,new,utc", [
    ((2026, 12, 31, 23, 59, 59), ("2026-12", 31, 31), ("2027-01", 1, 31), "2027-01-01T07:59:59Z"),
    ((2026, 7, 31, 23, 59, 59), ("2026-07", 31, 31), ("2026-08", 1, 31), "2026-08-01T06:59:59Z"),
    ((2027, 2, 28, 23, 59, 59), ("2027-02", 28, 28), ("2027-03", 1, 31), "2027-03-01T07:59:59Z"),
    ((2028, 2, 29, 23, 59, 59), ("2028-02", 29, 29), ("2028-03", 1, 31), "2028-03-01T07:59:59Z"),
    ((2026, 4, 30, 23, 59, 59), ("2026-04", 30, 30), ("2026-05", 1, 31), "2026-05-01T06:59:59Z"),
])
def test_ac21_the_month_turns_at_midnight_in_seattle(env, clock, last_second, old, new, utc):
    clock.t = at(*last_second)
    admin = env.admin()
    r = upload(admin)
    assert r.status_code == 202 and r.json()["status"] == "done", r.text
    body = dashboard(admin)
    assert (body["month"], body["today"], body["days"]) == old
    assert body["totals"]["done"] == 1
    assert [(x["created_at"], x["day"]) for x in body["reports"]] == [(utc, old[1])]
    clock.t += 1
    body = dashboard(admin)
    assert (body["month"], body["today"], body["days"]) == new
    assert body["totals"]["done"] == 0
    assert body["reports"] == []
    assert [x["day"] for x in body["latest"]] == [None]


# ================================================================ AC-11: access
def refused(r, status, message):
    err(r, status, message)   # the exact body, so it carries no data


@pytest.fixture
def populated(env, db, add_report):
    a = signup(env, "zzowner@example.com", "ZZ Planted Place")
    env.approve("zzowner@example.com")
    env.report_id = add_report(db, a, "failed", "2026-12-20T00:00:00Z", error="ZZ planted reason")
    signup(env, "zzpending@example.com", "ZZ Waiting Place")
    env.rejected_id = signup(env, "zzrejected@example.com", "ZZ Rejected Place")
    env.reject("zzrejected@example.com", "No")
    return env


def new_endpoints(env):
    return [("get", URL, None),
            ("put", f"/api/admin/reports/{env.report_id}/handled", {"handled": True}),
            ("post", f"/api/admin/requests/{env.rejected_id}/undo", None)]


def call(client, method, url, body):
    if method == "put":
        return client.put(url, json=body)
    return getattr(client, method)(url)


def test_ac11_no_cookie_or_unknown_cookie_is_401_with_no_change(populated, db):
    before = dump(db)
    for method, url, body in new_endpoints(populated):
        refused(call(populated.client(), method, url, body), 401, NOT_LOGGED_IN)
        c = populated.client()
        c.headers["Cookie"] = "session=" + "x" * 43
        refused(call(c, method, url, body), 401, NOT_LOGGED_IN)
    assert dump(db) == before


def test_ac11_expired_admin_session_boundary(populated, clock):
    admin = populated.admin()
    start = clock.t
    clock.t = start + THIRTY_DAYS - 1
    assert admin.get(URL).status_code == 200
    clock.t = start + THIRTY_DAYS
    for method, url, body in new_endpoints(populated):
        refused(call(admin, method, url, body), 401, NOT_LOGGED_IN)


def test_ac11_owner_is_403_and_expired_owner_is_401(populated, db, clock):
    c, _ = populated.owner()
    before = dump(db)
    for method, url, body in new_endpoints(populated):
        refused(call(c, method, url, body), 403, ADMIN_REQ)
    assert dump(db) == before
    clock.t += THIRTY_DAYS
    for method, url, body in new_endpoints(populated):
        refused(call(c, method, url, body), 401, NOT_LOGGED_IN)


def test_contract_overview_is_removed(populated):
    admin = populated.admin()
    for url in ("/api/admin/overview", "/api/admin/overview?status=all",
                "/api/admin/overview?status=failed"):
        r = admin.get(url)
        assert r.status_code == 404, r.text
        assert "ZZ" not in r.text
        r = populated.client().get(url)
        assert r.status_code == 404, r.text


def test_contract_get_has_no_side_effects_and_is_repeatable(populated, db, add_report):
    add_report(db, None)
    admin = populated.admin()
    before = dump(db)   # schema and every row
    first = dashboard(admin)
    assert dashboard(admin) == first
    assert dump(db) == before


@pytest.mark.parametrize("method", ["post", "put", "delete", "patch"])
def test_contract_other_methods_change_nothing(populated, db, method):
    admin = populated.admin()
    before = dump(db)
    r = getattr(admin, method)(URL)
    assert 400 <= r.status_code < 500, (r.status_code, r.text)
    assert "ZZ" not in r.text
    assert dump(db) == before


# ================================================================ AC-16: nothing from inside reports
def test_ac16_report_contents_and_hashes_never_appear(db, clock, cli):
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
    res = admin.get(URL)
    assert res.status_code == 200, res.text
    for planted in ("ZZ", "1999-09-09", "9999", OWNER_PW, "731", "977", "Great pho"):
        assert planted not in res.text, planted
    check_shape(res.json())
    assert ids(res.json()["reports"]) == ids(res.json()["latest"]) == [rid]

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


def test_ac16_markup_in_names_and_errors_comes_back_as_the_same_text(world):
    name = '<script>alert(1)</script> & "Phở"'
    error = "<script>x</script>"
    _, client = seeded(world, "markup.db", [report(1, 101, "failed", error=error)],
                       (owner(1, name=name),))
    res = client.get(URL)
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith("application/json")
    body = res.json()
    assert body["owners"][0]["business_name"] == name
    assert (body["reports"][0]["business_name"], body["reports"][0]["error"]) == (name, error)


# ================================================================ AC-25
def sql_of_dashboard(world, name, n_owners, n_reports):
    owners = [owner(i, ("approved", "approved", "pending", "rejected")[i % 4])
              for i in range(n_owners)]
    reports = [report(i + 1, owners[i % n_owners]["id"],
                      ("done", "done", "done", "failed", "running")[i % 5],
                      f"2026-12-{1 + i % 22:02d}T{9 + i % 10:02d}:00:00Z")
               for i in range(n_reports)]
    costs = [(r["owner"], r["id"], "report", 1000, r["created_at"])
             for r in reports if r["status"] != "running"]
    path = world.copy(name)
    log, recording = [], [False]
    with traced_sqlite(lambda sql: log.append(sql) if recording[0] else None):
        client = world.login(world.app(path, Clock(NOW)))
        world.insert(path, owners, reports, costs)
        recording[0] = True
        body = dashboard(client)
        recording[0] = False
    return body, log


def test_ac25_200_owners_2000_reports_right_numbers_and_constant_sql(world):
    small, small_sql = sql_of_dashboard(world, "ac25-small.db", 2, 5)
    big, big_sql = sql_of_dashboard(world, "ac25-big.db", 200, 2000)
    assert len(small["owners"]) == 2
    assert small["totals"] == {"done": 3, "failed": 1, "running": 1}
    assert small["cost"] == {"reports_nanousd": 4000, "drafts_nanousd": 0, "unknown": 0}
    assert len(big["owners"]) == 100 and len(big["requests"]) == 50
    assert big["totals"] == {"done": 1200, "failed": 400, "running": 400}
    assert big["cost"] == {"reports_nanousd": 1_600_000, "drafts_nanousd": 0, "unknown": 0}
    assert len(big["reports"]) == 2000 and len(big["latest"]) == 7
    assert small_sql, "no SQL was traced"
    assert len(big_sql) == len(small_sql), (len(small_sql), len(big_sql), big_sql[:30])


# ================================================================ one consistent snapshot
M = 8   # reports that finish (and owners approved) during the requests
FINISHED = "2026-12-23T12:00:00Z"


def flip_owners():
    return [owner(i, "pending", created_at=f"2026-10-{i:02d}T12:00:00Z") for i in range(1, M + 1)]


def flip_reports():
    return [report(i, 100 + i, "running", f"2026-12-{i:02d}T12:00:00Z") for i in range(1, M + 1)]


def state(world, i):
    """What a consistent snapshot shows once the first i changes have committed."""
    owners, reports, costs = flip_owners(), flip_reports(), []
    for n in range(1, i + 1):
        owners[n - 1]["status"] = "approved"
        reports[n - 1].update(status="done", finished_at=FINISHED)
        costs.append((100 + n, n, "report", 1000, reports[n - 1]["created_at"]))
    return recount(world, NOW, owners, reports, costs)


def finish_one(world, connect, path, n):
    """In one transaction: report n finishes, its cost is saved and owner n is approved.
    False if readers block it."""
    conn = connect(path, timeout=0, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE reports SET status='done', finished_at=? WHERE id=?", (FINISHED, n))
        conn.execute(f"UPDATE users SET {world.status_col}='approved' WHERE id=?", (100 + n,))
        conn.execute("INSERT INTO ai_costs (user_id, report_id, kind, nanousd, created_at) "
                     "VALUES (?, ?, 'report', 1000, ?)", (100 + n, n, f"2026-12-{n:02d}T12:00:00Z"))
        conn.execute("COMMIT")
        return True
    except sqlite3.OperationalError as e:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        assert "locked" in str(e) or "busy" in str(e), e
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
        return lambda: dashboard(client)

    return prepare


def test_snapshot_the_interleaving_check_catches_a_torn_read(world):
    """Control for the tests below: two separate reads must be seen as inconsistent."""
    path = world.copy("snap-control.db")
    World.app(path, Clock(NOW))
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


def test_snapshot_a_commit_before_every_statement_never_tears_the_answer(world):
    result, statements, applied = interleave(
        world, world.copy("snap-every.db"), app_reader(world), lambda k: True)
    assert statements >= 1 and applied >= 1, (statements, applied)
    assert result in [state(world, i) for i in range(M + 1)], result


def test_snapshot_one_commit_before_each_statement_in_turn(world):
    _, statements, _ = interleave(
        world, world.copy("snap-dry.db"), app_reader(world), lambda k: False)
    assert statements >= 1
    committed = 0
    for k in range(1, statements + 1):
        result, _, applied = interleave(
            world, world.copy(f"snap-at-{k}.db"), app_reader(world), lambda n, k=k: n == k)
        committed += applied
        assert result in (state(world, 0), state(world, 1)), f"commit before statement {k}: {result}"
    assert committed >= 1, "the change was never able to commit"


@pytest.mark.parametrize("run", range(5))
def test_snapshot_concurrent_writer_while_the_dashboard_is_read(world, run):
    n = 20
    path = world.copy(f"snap-thread-{run}.db")
    client = world.login(world.app(path, Clock(NOW)))
    world.insert(path, [owner(i, "pending") for i in range(n)],
                 [report(i + 1, 100 + i, "running", "2026-12-20T12:00:00Z") for i in range(n)])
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
                conn.execute("DELETE FROM ai_costs WHERE report_id=?", (i + 1,))
                if status == "done":
                    conn.execute(
                        "INSERT INTO ai_costs (user_id, report_id, kind, nanousd, created_at) "
                        "VALUES (?, ?, 'report', 1000, '2026-12-20T12:00:00Z')", (100 + i, i + 1))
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
            body = dashboard(client)
            assert len(body["reports"]) == n
            by = {s: {r["owner_id"] for r in body["reports"] if r["status"] == s}
                  for s in TOTAL_KEYS}
            assert body["totals"] == {s: len(by[s]) for s in TOTAL_KEYS}, f"run {run}"
            assert body["latest"] == body["reports"][:7]
            assert {r["owner_id"] for r in body["attention"]} == by["failed"]
            # each report's owner changed in the same transaction as the report
            assert {o["id"] for o in body["owners"]} == by["done"], f"run {run}"
            assert {q["id"] for q in body["requests"]} == by["running"], f"run {run}"
            assert body["cost"] == {"reports_nanousd": 1000 * len(by["done"]),
                                    "drafts_nanousd": 0, "unknown": len(by["failed"])}
    finally:
        stop.set()
        thread.join(15)
    assert not errors, errors
    assert commits[0] > 0


def test_snapshot_real_jobs_finishing_during_requests_are_counted_once(flow):
    admin = flow.admin()   # admins have no monthly limit
    for n in range(20):
        flow.gate = gate = threading.Event()
        r = upload(admin)
        assert r.status_code == 202 and r.json()["status"] == "running", r.text
        rid = r.json()["id"]
        release = threading.Timer(0.005 * (n % 4), gate.set)
        release.start()
        for _ in range(200):
            body = dashboard(admin)
            done, running = body["totals"]["done"], body["totals"]["running"]
            assert (done, running) in ((n, 1), (n + 1, 0)), (n, body["totals"])
            assert body["reports"][0]["id"] == rid
            assert (body["reports"][0]["status"] == "done") == (done == n + 1), (n, body)
            if done == n + 1:
                break
        release.join()
        assert wait_for(admin, rid)["status"] == "done"
