"""Shared helpers for the redesigned dashboard tests (specs/admin-dashboard-redesign.md).

Not a test module. `World` writes rows straight into SQLite. The column names it assumes are only
those a spec names (status, created_at, finished_at, error, review_count, handled_at,
report_limit, and the whole of `ai_costs`); every other column is found by looking at rows the app
itself created in a throwaway database.

`reason_of` and `recount` are the spec's rules written out a second time, by hand, from the spec.
"""
import calendar
import datetime as dt
import getpass
import io
import sqlite3
import sys
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from fractions import Fraction
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from review_insights.web import admin as admin_cli, create_app

from test_web_auth import (
    ADMIN_EMAIL, ADMIN_PW, OWNER_PW, Clock, FakeExtractor, session_set_cookie, upload,
)
from test_admin_owners import REPORT_FIELDS

URL = "/api/admin/dashboard"
SEATTLE = ZoneInfo("America/Los_Angeles")
ADMIN2_EMAIL = "second-admin@example.com"
FOURTEEN_DAYS = 1_209_600

TOP_KEYS = {"month", "today", "days", "totals", "cost", "requests", "attention", "reports",
            "latest", "owners"}
TOTAL_KEYS = {"done", "failed", "running"}
COST_KEYS = {"reports_nanousd", "drafts_nanousd", "unknown"}
REQUEST_ROW_KEYS = {"id", "business_name", "business_address", "email", "created_at"}
OWNER_ROW_KEYS = {"id", "business_name", "email", "month_count", "report_limit"}
ROW_KEYS = {"id", "account", "owner_id", "business_name", "email", "status", "error", "reason",
            "handled", "review_count", "created_at", "finished_at", "day", "cost_nanousd"}
REASONS = {"cut_off", "garbled", "refused", "key", "credit", "busy", "connection", "restart",
           "other"}
STAMP = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"


def at(*parts):
    """Unix seconds of a Seattle wall-clock time."""
    return dt.datetime(*parts, tzinfo=SEATTLE).timestamp()


def utc_stamp(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(stamp):
    return dt.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=dt.timezone.utc).timestamp()


def seattle(t):
    return dt.datetime.fromtimestamp(t, SEATTLE)


def seattle_month(t):
    return seattle(t).strftime("%Y-%m")


def month_edges(year, month):
    after = (year + 1, 1) if month == 12 else (year, month + 1)
    return at(year, month, 1), at(*after, 1)


def dashboard(client):
    r = client.get(URL)
    assert r.status_code == 200, r.text
    return r.json()


def insert_cost(path, user_id, report_id, nanousd, created_at, kind="report"):
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO ai_costs (user_id, report_id, kind, nanousd, created_at) "
                 "VALUES (?, ?, ?, ?, ?)", (user_id, report_id, kind, nanousd, created_at))
    conn.commit()
    conn.close()


def cost_rows(path):
    """(user_id, report_id, kind, nanousd, created_at), in insert order."""
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT user_id, report_id, kind, nanousd, created_at FROM ai_costs "
                            "ORDER BY id").fetchall()
    finally:
        conn.close()


class World:
    """A template database holding two admins (nothing else), plus one owner row and one report row
    the app created, used as the shape of every row written directly."""

    def __init__(self, directory):
        self.directory = directory
        self.path = directory / "template.db"
        t = at(2026, 12, 23, 16, 5)
        clock = Clock(t)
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
        clock.t = t + 100       # so the sign-up time and the decision time differ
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
        self.admin_ids = [u["id"] for u in users if u["id"] != q["id"]]
        self.report_row = dict(conn.execute("SELECT * FROM reports").fetchone())

        def column(*values):
            cols = [k for k, v in self.owner_row.items() if v in values]
            assert len(cols) == 1, (values, self.owner_row)
            return cols[0]

        self.email_col = column("zzshape@example.com")
        self.role_col = column("owner")
        self.status_col = column("approved")
        self.name_col = column("ZZShape Biz")
        self.address_col = column("1 Shape St")
        self.created_col = column(utc_stamp(t), t, int(t))
        value = self.owner_row[self.created_col]
        self.as_created = (lambda s: s) if isinstance(value, str) else (lambda s: type(value)(parse(s)))
        (self.owner_col,) = [k for k, v in self.report_row.items()
                             if k not in REPORT_FIELDS | {"html", "handled_at"} and v == q["id"]]
        conn.execute("DELETE FROM reports")
        conn.execute("DELETE FROM users WHERE id = ?", (q["id"],))
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'ai_costs'").fetchone():
            conn.execute("DELETE FROM ai_costs")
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

    def insert(self, path, owners=(), reports=(), costs=()):
        """owners: see `owner()`; reports: see `report()`; costs: (user_id, report_id, kind,
        nanousd, created_at). Call after create_app, whose start-up fails old `running` rows."""
        conn = sqlite3.connect(path)

        def put(table, row):
            conn.execute("INSERT INTO {} ({}) VALUES ({})".format(
                table, ", ".join(row), ", ".join("?" * len(row))), list(row.values()))

        for o in owners:
            put("users", {**self.owner_row, "id": o["id"], self.email_col: o["email"],
                          self.name_col: o["business_name"], self.status_col: o["status"],
                          self.address_col: o["address"], "report_limit": o["limit"],
                          self.created_col: self.as_created(o["created_at"])})
        for r in reports:
            put("reports", {**self.report_row, "id": r["id"], self.owner_col: r["owner"],
                            "status": r["status"], "created_at": r["created_at"],
                            "finished_at": r["finished_at"], "error": r["error"],
                            "review_count": r["review_count"], "handled_at": r["handled_at"]})
        for c in costs:
            put("ai_costs", dict(zip(("user_id", "report_id", "kind", "nanousd", "created_at"), c)))
        conn.commit()
        conn.close()


def owner(i, status="approved", name=None, limit=5, created_at="2026-10-01T12:00:00Z"):
    return {"id": 100 + i, "email": f"o{i:03d}@example.com",
            "business_name": name or f"Fictional Diner {i:03d}", "status": status,
            "address": f"{i} Fictional Road", "limit": limit, "created_at": created_at}


def report(rid, owner_id, status="done", created_at="2026-12-10T12:00:00Z", **over):
    row = {"id": rid, "owner": owner_id, "status": status, "created_at": created_at,
           "finished_at": None if status == "running" else created_at,
           "error": f"reason {rid}" if status == "failed" else None, "review_count": 3,
           "handled_at": None}
    row.update(over)
    return row


# ------------------------------------------------------------------ the rules, written out again
def reason_of(text):
    """The spec's table of plain reasons, applied to a stored error text."""
    if text.startswith("Claude's reply was cut off"):
        return "cut_off"
    if text.startswith("LLM reply") or text.startswith("extractor returned"):
        return "garbled"
    if text.startswith("Claude refused"):
        return "refused"
    if text.startswith("Claude request failed:"):
        rest = text[len("Claude request failed:"):].lower()
        for reason, needles in (("credit", ("credit balance", "billing_error")),
                                ("key", ("authentication_error", "permission_error")),
                                ("busy", ("rate_limit_error", "overloaded_error"))):
            if any(n in rest for n in needles):
                return reason
        return "connection"
    if text.startswith("Interrupted by server restart."):
        return "restart"
    return "other"


def recount(world, now, owners, reports, costs):
    """The whole dashboard answer, recounted in plain Python from the written rows."""
    accounts = {o["id"]: ("owner", o["business_name"], o["email"]) for o in owners}
    for i, email in zip(world.admin_ids, (ADMIN_EMAIL, ADMIN2_EMAIL)):
        accounts[i] = ("admin", None, email)
    owned = [r for r in reports if r["owner"] is not None]
    month = seattle_month(now)

    def this_month(stamp):
        return seattle_month(parse(stamp)) == month

    report_cost = {rid: nano for _, rid, kind, nano, _ in costs if kind == "report"}

    def row(r):
        account, name, email = accounts[r["owner"]]
        failed = r["status"] == "failed"
        return {
            "id": r["id"], "account": account, "owner_id": r["owner"], "business_name": name,
            "email": email, "status": r["status"], "error": r["error"] if failed else None,
            "reason": reason_of(r["error"] or "") if failed else None,
            "handled": r["handled_at"] is not None, "review_count": r["review_count"],
            "created_at": r["created_at"], "finished_at": r["finished_at"],
            "day": seattle(parse(r["created_at"])).day if this_month(r["created_at"]) else None,
            "cost_nanousd": report_cost.get(r["id"]),
        }

    def key(r):
        return parse(r["created_at"]), r["id"]

    newest = sorted(owned, key=key, reverse=True)

    def needs_attention(r):
        return (r["status"] == "failed" and r["handled_at"] is None
                and now - parse(r["created_at"]) <= FOURTEEN_DAYS
                and not any(x["owner"] == r["owner"] and x["status"] == "done" and key(x) > key(r)
                            for x in owned))

    totals = {"done": 0, "failed": 0, "running": 0}
    unknown = 0
    for r in owned:
        if r["status"] == "running":
            totals["running"] += 1
        elif this_month(r["created_at"]):
            totals[r["status"]] += 1
            if report_cost.get(r["id"]) is None:
                unknown += 1
    sums = {kind: sum(n for _, _, k, n, c in costs if k == kind and n is not None and this_month(c))
            for kind in ("report", "draft")}

    def month_count(o):
        return sum(r["owner"] == o["id"] and r["status"] in ("done", "running")
                   and this_month(r["created_at"]) for r in owned)

    approved = sorted((o for o in owners if o["status"] == "approved"),
                      key=lambda o: (-Fraction(month_count(o), o["limit"]), o["business_name"],
                                     o["id"]))
    pending = sorted((o for o in owners if o["status"] == "pending"),
                     key=lambda o: (parse(o["created_at"]), o["id"]))
    local = seattle(now)
    return {
        "month": month, "today": local.day,
        "days": calendar.monthrange(local.year, local.month)[1],
        "totals": totals,
        "cost": {"reports_nanousd": sums["report"], "drafts_nanousd": sums["draft"],
                 "unknown": unknown},
        "requests": [{"id": o["id"], "business_name": o["business_name"],
                      "business_address": o["address"], "email": o["email"],
                      "created_at": o["created_at"]} for o in pending],
        "attention": [row(r) for r in newest if needs_attention(r)],
        "reports": [row(r) for r in newest
                    if this_month(r["created_at"]) or r["status"] == "running"],
        "latest": [row(r) for r in newest[:7]],
        "owners": [{"id": o["id"], "business_name": o["business_name"], "email": o["email"],
                    "month_count": month_count(o), "report_limit": o["limit"]} for o in approved],
    }


# ------------------------------------------------------------------ SQL tracing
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
