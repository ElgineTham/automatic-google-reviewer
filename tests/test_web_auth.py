"""Web app milestone 2: accounts with admin approval (AC-1 .. AC-29, AC-37).

Black-box: HTTP API, the admin CLI (`review_insights.web.admin.main`) and raw file bytes only.
"""
import datetime as dt
import getpass
import json
import sqlite3
import threading
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from review_insights import Mention  # noqa: E402
from review_insights.web import admin, create_app  # noqa: E402

# ------------------------------------------------------------------ constants
OWNER_EMAIL = "owner@example.com"
OWNER_PW = "correct horse"
ADMIN_EMAIL = "admin@example.com"
ADMIN_PW = "admin pass 1"
BIZ = "Harbor Lane"
ADDR = "12 Pier Rd, Seattle, WA"

EMAIL_MSG = "Enter a valid email address."
PW_MSG = "Password must be 8-128 characters."
BIZ_MSG = "Enter the business name (1-100 characters)."
ADDR_MSG = "Enter the business address (1-200 characters)."
EXISTS_MSG = "An account with this email already exists."
WRONG_MSG = "Wrong email or password."
PENDING_MSG = "Your request is still waiting for approval."
REJECTED_MSG = "Your request was not approved."
RATE_MSG = "Too many login attempts. Try again in 15 minutes."
NOT_LOGGED_IN = "Not logged in."
ADMIN_REQ = "Admin access required."
NOT_FOUND_REQ = "Request not found."
DECIDED_MSG = "This request has already been decided."
REASON_MSG = "Enter a reason for rejecting (1-500 characters)."
STATUS_MSG = "status must be pending, approved, rejected or all."
BUSY_MSG = "A report is already being generated. Try again when it finishes."
REPORT_NOT_FOUND = "Report not found."
THIRTY_DAYS = 2_592_000

USER_KEYS = {"id", "email", "role", "status", "business_name", "business_address"}
REQUEST_KEYS = {"id", "email", "business_name", "business_address", "status", "reason",
                "created_at", "decided_at"}
REPORT_KEYS = {
    "id", "restaurant_name", "restaurant_type", "file_name", "end_date", "days", "status",
    "error", "review_count", "skipped_count", "created_at", "finished_at",
}
STD_CSV = b"date,rating,text\n2026-12-10,5,Great pho\n2026-12-11,2,Slow\n2026-12-12,4,Nice\n"


# ------------------------------------------------------------------ fakes / helpers
class FakeExtractor:
    def extract_batch(self, texts):
        return [[Mention("Food", "complaint", "fish smelled off")] for _ in texts]


class BlockingExtractor(FakeExtractor):
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()

    def extract_batch(self, texts):
        self.started.set()
        self.release.wait(10)
        return super().extract_batch(texts)


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = float(t)

    def __call__(self):
        return self.t


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def err(r, status, msg):
    assert r.status_code == status, r.text
    assert r.json() == {"error": msg}


def signup_body(email=OWNER_EMAIL, password=OWNER_PW, business_name=BIZ, business_address=ADDR):
    return {"email": email, "password": password, "business_name": business_name,
            "business_address": business_address}


def parse_cookie(header):
    parts = [p.strip() for p in header.split(";")]
    name, _, value = parts[0].partition("=")
    attrs = {}
    for p in parts[1:]:
        k, _, v = p.partition("=")
        attrs[k.strip().lower()] = v.strip()
    return name, value, attrs


def session_set_cookie(r):
    hs = [h for h in r.headers.get_list("set-cookie") if h.lower().startswith("session=")]
    assert len(hs) == 1, r.headers.get_list("set-cookie")
    return parse_cookie(hs[0])


def upload(c, name="Harbor Lane", fname="reviews.csv", content=STD_CSV):
    return c.post("/api/reports", files=[
        ("restaurant_name", (None, name)),
        ("end_date", (None, "2026-12-19")),
        ("file", (fname, content, "application/octet-stream")),
    ])


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def cli(monkeypatch, capsys):
    """cli(argv, *passwords) -> (rc, stdout, stderr, prompts)"""

    def run(argv, *passwords):
        it = iter(passwords)
        prompts = []

        def fake(prompt="Password: ", stream=None):
            prompts.append(prompt)
            return next(it)

        monkeypatch.setattr(getpass, "getpass", fake)
        capsys.readouterr()
        rc = admin.main(argv)
        cap = capsys.readouterr()
        return rc, cap.out, cap.err, prompts

    return run


class Env:
    def __init__(self, db, clock, cli, extractor=None, inline=True, **kw):
        self.db, self.clock, self.cli = db, clock, cli
        self.extractor = extractor or FakeExtractor()
        self.app = create_app(db, extractor_factory=lambda: self.extractor,
                              run_jobs_inline=inline, now=clock, **kw)
        self._admin = None

    def client(self):
        return TestClient(self.app)

    def create_admin(self, email=ADMIN_EMAIL, pw=ADMIN_PW):
        rc, out, e, _ = self.cli(["create-admin", "--email", email, "--db", str(self.db)], pw, pw)
        assert rc == 0, e
        return rc

    def admin(self):
        if self._admin is None:
            self.create_admin()
            c = self.client()
            r = c.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PW})
            assert r.status_code == 200, r.text
            # Secure cookies are not sent back over plain http, so pass the token explicitly
            c.cookies.clear()
            c.headers["Cookie"] = "session=" + session_set_cookie(r)[1]
            self._admin = c
        return self._admin

    def signup(self, c=None, **over):
        return (c or self.client()).post("/api/auth/signup", json=signup_body(**over))

    def login(self, c, email=OWNER_EMAIL, password=OWNER_PW):
        return c.post("/api/auth/login", json={"email": email, "password": password})

    def requests(self, status=None):
        url = "/api/admin/requests" + (f"?status={status}" if status else "")
        r = self.admin().get(url)
        assert r.status_code == 200, r.text
        return r.json()

    def request_for(self, email):
        for q in self.requests("all"):
            if q["email"] == email:
                return q
        raise AssertionError(f"no request for {email}")

    def approve(self, email=OWNER_EMAIL):
        rid = self.request_for(email)["id"]
        r = self.admin().post(f"/api/admin/requests/{rid}/approve")
        assert r.status_code == 200, r.text
        return r.json()

    def reject(self, email=OWNER_EMAIL, reason="Not a real business"):
        rid = self.request_for(email)["id"]
        r = self.admin().post(f"/api/admin/requests/{rid}/reject", json={"reason": reason})
        assert r.status_code == 200, r.text
        return r.json()

    def owner(self, email=OWNER_EMAIL, password=OWNER_PW, **over):
        """Sign up, approve and log in a fresh client; returns (client, user)."""
        r = self.signup(email=email, password=password, **over)
        assert r.status_code == 201, r.text
        self.approve(email)
        c = self.client()
        r = self.login(c, email, password)
        assert r.status_code == 200, r.text
        return c, r.json()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def env(db, clock, cli):
    return Env(db, clock, cli)


# ================================================================ AC-1
def test_ac1_signup_creates_pending_request(env):
    c = env.client()
    r = c.post("/api/auth/signup", json={
        "email": "  Owner@Example.COM ", "password": "correct horse",
        "business_name": " Harbor Lane ", "business_address": "12 Pier Rd, Seattle, WA"})
    assert r.status_code == 201
    assert r.json() == {"status": "pending"}
    assert "set-cookie" not in r.headers
    reqs = env.requests()
    assert len(reqs) == 1
    q = reqs[0]
    assert set(q) == REQUEST_KEYS
    assert q["email"] == "owner@example.com"
    assert q["business_name"] == "Harbor Lane"
    assert q["business_address"] == "12 Pier Rd, Seattle, WA"
    assert q["status"] == "pending"
    assert q["reason"] is None
    assert q["decided_at"] is None
    assert isinstance(q["id"], int)
    assert q["created_at"] == iso(env.clock.t)


def test_ac1_signup_creates_no_session(env):
    c = env.client()
    env.signup(c)
    assert c.get("/api/auth/me").status_code == 401


# ================================================================ AC-2
def test_ac2_pending_login_correct_password(env):
    env.signup()
    c = env.client()
    r = env.login(c)
    assert r.status_code == 403
    assert r.json() == {"error": PENDING_MSG, "status": "pending"}
    assert "set-cookie" not in r.headers
    assert c.get("/api/auth/me").status_code == 401


def test_ac2_pending_login_wrong_password(env):
    env.signup()
    r = env.login(env.client(), password="wrong password")
    err(r, 401, WRONG_MSG)
    assert "status" not in r.json()


# ================================================================ AC-3
def test_ac3_approve_then_login(env):
    env.signup()
    rid = env.request_for(OWNER_EMAIL)["id"]
    env.clock.t += 500
    r = env.admin().post(f"/api/admin/requests/{rid}/approve")
    assert r.status_code == 200
    q = r.json()
    assert set(q) == REQUEST_KEYS
    assert q["status"] == "approved"
    assert q["reason"] is None
    assert q["decided_at"] == iso(env.clock.t)
    assert q["id"] == rid

    c = env.client()
    r = env.login(c, "OWNER@example.com")
    assert r.status_code == 200
    u = r.json()
    assert set(u) == USER_KEYS
    assert u["email"] == OWNER_EMAIL
    assert u["role"] == "owner"
    assert u["status"] == "approved"
    assert u["business_name"] == "Harbor Lane"
    assert u["business_address"] == ADDR
    assert isinstance(u["id"], int)

    name, value, attrs = session_set_cookie(r)
    assert name == "session"
    assert len(value) == 43  # secrets.token_urlsafe(32)
    assert "httponly" in attrs
    assert attrs["samesite"].lower() == "lax"
    assert attrs["path"] == "/"
    assert attrs["max-age"] == "2592000"
    assert "secure" not in attrs

    m = c.get("/api/auth/me")
    assert m.status_code == 200
    assert m.json() == u


def test_ac3_login_normalizes_email_whitespace(env):
    env.signup()
    env.approve()
    r = env.login(env.client(), "  OWNER@Example.com  ")
    assert r.status_code == 200 and r.json()["email"] == OWNER_EMAIL


# ================================================================ AC-4
def test_ac4_reject_and_reapply(env):
    env.signup()
    rid = env.request_for(OWNER_EMAIL)["id"]
    env.clock.t += 100
    r = env.admin().post(f"/api/admin/requests/{rid}/reject",
                         json={"reason": "  Couldn't find this business on Google Maps. "})
    assert r.status_code == 200
    q = r.json()
    assert q["status"] == "rejected"
    assert q["reason"] == "Couldn't find this business on Google Maps."
    assert q["decided_at"] == iso(env.clock.t)

    r = env.login(env.client())
    assert r.status_code == 403
    assert r.json() == {"error": REJECTED_MSG, "status": "rejected",
                        "reason": "Couldn't find this business on Google Maps."}
    assert "set-cookie" not in r.headers

    env.clock.t += 100
    r = env.signup(password="brand new pass", business_name="Harbor Lane 2",
                   business_address="99 New St")
    assert r.status_code == 201 and r.json() == {"status": "pending"}
    q = env.request_for(OWNER_EMAIL)
    assert q["id"] == rid  # same account
    assert q["status"] == "pending"
    assert q["business_name"] == "Harbor Lane 2"
    assert q["business_address"] == "99 New St"
    assert q["reason"] is None
    assert q["decided_at"] is None
    assert q["created_at"] == iso(env.clock.t)

    err(env.login(env.client(), password=OWNER_PW), 401, WRONG_MSG)
    r = env.login(env.client(), password="brand new pass")
    assert r.status_code == 403 and r.json() == {"error": PENDING_MSG, "status": "pending"}


def test_ac4_reapply_then_approve_uses_new_details(env):
    env.signup()
    env.reject()
    env.signup(password="brand new pass", business_name="Second Try")
    env.approve()
    r = env.login(env.client(), password="brand new pass")
    assert r.status_code == 200 and r.json()["business_name"] == "Second Try"


def test_ac4_rejected_login_wrong_password_hides_status(env):
    env.signup()
    env.reject()
    r = env.login(env.client(), password="not the password")
    err(r, 401, WRONG_MSG)


# ================================================================ AC-5
def test_ac5_logout(env):
    env.signup()
    env.approve()
    c = env.client()
    r = env.login(c)
    token = session_set_cookie(r)[1]
    r = c.post("/api/auth/logout")
    assert r.status_code == 204
    name, _, attrs = session_set_cookie(r)
    assert name == "session"
    assert attrs["max-age"] == "0"
    err(c.get("/api/auth/me"), 401, NOT_LOGGED_IN)
    fresh = env.client()
    r = fresh.get("/api/auth/me", headers={"Cookie": f"session={token}"})
    err(r, 401, NOT_LOGGED_IN)
    r = fresh.get("/api/reports", headers={"Cookie": f"session={token}"})
    err(r, 401, NOT_LOGGED_IN)


def test_ac5_logout_when_not_logged_in_is_204(env):
    assert env.client().post("/api/auth/logout").status_code == 204


def test_ac5_logout_only_ends_current_session(env):
    env.signup()
    env.approve()
    c1, c2 = env.client(), env.client()
    assert env.login(c1).status_code == 200
    assert env.login(c2).status_code == 200
    assert c1.post("/api/auth/logout").status_code == 204
    assert c1.get("/api/auth/me").status_code == 401
    assert c2.get("/api/auth/me").status_code == 200


# ================================================================ AC-6
def test_ac6_cli_create_admin(db, cli, clock):
    rc, out, e, prompts = cli(["create-admin", "--email", "Admin@Example.com", "--db", str(db)],
                              "admin pass 1", "admin pass 1")
    assert rc == 0
    assert out.strip() == "Admin account created for admin@example.com."
    assert prompts == ["Password: ", "Repeat password: "]
    assert "admin pass 1" not in out + e
    app = create_app(db, extractor_factory=lambda: FakeExtractor(), run_jobs_inline=True, now=clock)
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"email": "admin@example.com", "password": "admin pass 1"})
    assert r.status_code == 200
    u = r.json()
    assert set(u) == USER_KEYS
    assert u["role"] == "admin" and u["status"] == "approved"
    assert u["business_name"] is None and u["business_address"] is None
    assert u["email"] == "admin@example.com"
    assert c.get("/api/auth/me").json() == u


def test_ac6_cli_creates_missing_parent_dir_and_schema(tmp_path, cli, clock):
    dbp = tmp_path / "sub" / "dir" / "app.db"
    rc, out, e, _ = cli(["create-admin", "--email", ADMIN_EMAIL, "--db", str(dbp)], "pw12345678", "pw12345678")
    assert rc == 0, e
    assert dbp.exists()
    c = TestClient(create_app(dbp, now=clock))
    r = c.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": "pw12345678"})
    assert r.status_code == 200


# ================================================================ AC-7
def test_ac7_filter_and_order(env, clock):
    clock.t = 1000
    env.signup(email="a@example.com", business_name="A")
    clock.t = 2000
    env.signup(email="b@example.com", business_name="B")
    clock.t = 3000
    env.signup(email="c@example.com", business_name="C")
    clock.t = 4000
    env.approve("b@example.com")
    env.reject("c@example.com", "nope")

    pend = env.requests("pending")
    assert [q["email"] for q in pend] == ["a@example.com"]
    assert [q["email"] for q in env.requests("approved")] == ["b@example.com"]
    rej = env.requests("rejected")
    assert [q["email"] for q in rej] == ["c@example.com"]
    assert rej[0]["reason"] == "nope"
    assert [q["email"] for q in env.requests()] == ["a@example.com"]  # default pending
    allq = env.requests("all")
    assert [q["email"] for q in allq] == ["a@example.com", "b@example.com", "c@example.com"]
    assert [q["created_at"] for q in allq] == [iso(1000), iso(2000), iso(3000)]
    assert allq[0]["created_at"] == "1970-01-01T00:16:40Z"
    assert allq[1]["decided_at"] == iso(4000)
    assert allq[0]["decided_at"] is None
    assert all(ADMIN_EMAIL != q["email"] for q in allq)
    assert all(set(q) == REQUEST_KEYS for q in allq)


def test_ac7_ties_broken_by_id(env, clock):
    clock.t = 1000
    env.signup(email="first@example.com")
    env.signup(email="second@example.com")
    env.signup(email="third@example.com")
    allq = env.requests("all")
    assert [q["email"] for q in allq] == ["first@example.com", "second@example.com", "third@example.com"]
    assert [q["id"] for q in allq] == sorted(q["id"] for q in allq)


def test_ac7_reapplication_resets_created_at_order(env, clock):
    clock.t = 1000
    env.signup(email="a@example.com")
    clock.t = 2000
    env.signup(email="b@example.com")
    env.reject("a@example.com")
    clock.t = 3000
    env.signup(email="a@example.com")
    assert [q["email"] for q in env.requests("pending")] == ["b@example.com", "a@example.com"]
    assert env.request_for("a@example.com")["created_at"] == iso(3000)


def test_ac7_admin_never_listed_even_for_all(env):
    env.admin()
    assert env.requests("all") == []


# ================================================================ AC-8
def test_ac8_private_reports(env):
    a, _ = env.owner("a@example.com", "a password 1")
    b, _ = env.owner("b@example.com", "b password 1")
    ra = upload(a, name="A Place")
    rb = upload(b, name="B Place")
    assert ra.status_code == 202 and rb.status_code == 202
    assert set(ra.json()) == REPORT_KEYS
    ida, idb = ra.json()["id"], rb.json()["id"]
    la = a.get("/api/reports").json()
    assert [x["id"] for x in la] == [ida]
    assert [x["id"] for x in b.get("/api/reports").json()] == [idb]
    err(a.get(f"/api/reports/{idb}"), 404, REPORT_NOT_FOUND)
    err(a.get(f"/api/reports/{idb}/html"), 404, REPORT_NOT_FOUND)
    err(b.get(f"/api/reports/{ida}"), 404, REPORT_NOT_FOUND)
    err(b.get(f"/api/reports/{ida}/html"), 404, REPORT_NOT_FOUND)
    assert a.get(f"/api/reports/{ida}").status_code == 200
    assert "A Place" in a.get(f"/api/reports/{ida}/html").text


def test_ac8_not_found_identical_to_missing_id(env):
    a, _ = env.owner("a@example.com", "a password 1")
    b, _ = env.owner("b@example.com", "b password 1")
    idb = upload(b).json()["id"]
    assert a.get(f"/api/reports/{idb}").json() == a.get("/api/reports/9999").json()
    assert a.get(f"/api/reports/{idb}/html").json() == a.get("/api/reports/9999/html").json()


def test_ac8_admin_cannot_read_owner_reports(env):
    a, _ = env.owner()
    rid = upload(a).json()["id"]
    err(env.admin().get(f"/api/reports/{rid}"), 404, REPORT_NOT_FOUND)
    assert env.admin().get("/api/reports").json() == []


def test_ac8_busy_limit_is_global_across_users(db, clock, cli):
    ext = BlockingExtractor()
    e = Env(db, clock, cli, extractor=ext, inline=False)
    a, _ = e.owner("a@example.com", "a password 1")
    b, _ = e.owner("b@example.com", "b password 1")
    try:
        first = upload(a)
        assert first.status_code == 202 and first.json()["status"] == "running"
        err(upload(b), 409, BUSY_MSG)
        assert b.get("/api/reports").json() == []
    finally:
        ext.release.set()
    end = time.time() + 5
    while time.time() < end and a.get(f"/api/reports/{first.json()['id']}").json()["status"] == "running":
        time.sleep(0.02)
    assert upload(b).status_code == 202


# ================================================================ AC-9
def test_ac9_legacy_reports_hidden(db, clock, cli):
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

    e = Env(db, clock, cli)  # create_app must start without error on the old schema
    a, _ = e.owner()
    assert a.get("/api/reports").json() == []
    err(a.get("/api/reports/1"), 404, REPORT_NOT_FOUND)
    err(a.get("/api/reports/1/html"), 404, REPORT_NOT_FOUND)
    # the owner can still create new reports, and only sees the new one
    r = upload(a)
    assert r.status_code == 202
    assert [x["id"] for x in a.get("/api/reports").json()] == [r.json()["id"]]
    assert r.json()["id"] != 1
    # admin sees nothing either
    assert e.admin().get("/api/reports").json() == []
    err(e.admin().get("/api/reports/1"), 404, REPORT_NOT_FOUND)


def test_ac9_legacy_db_works_with_cli_first(db, cli, clock):
    conn = sqlite3.connect(db)
    conn.execute(
        """CREATE TABLE reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT, restaurant_name TEXT, restaurant_type TEXT,
            file_name TEXT, end_date TEXT, days INTEGER, status TEXT, error TEXT,
            review_count INTEGER, skipped_count INTEGER, created_at TEXT, finished_at TEXT, html TEXT)""")
    conn.commit()
    conn.close()
    rc, _, e, _ = cli(["create-admin", "--email", ADMIN_EMAIL, "--db", str(db)], ADMIN_PW, ADMIN_PW)
    assert rc == 0, e


# ================================================================ AC-10
def test_ac10_no_plain_passwords_in_file(env, db, tmp_path):
    secrets_used = ["correct horse", "admin pass 1", "new pass 99", "owner second pw"]
    c = env.client()
    assert env.signup(c, password="correct horse").status_code == 201
    env.admin()  # creates admin with "admin pass 1"
    env.approve()
    r = env.login(c, password="correct horse")
    assert r.status_code == 200
    token = session_set_cookie(r)[1]
    rc, out, e, _ = env.cli(["reset-password", "--email", OWNER_EMAIL, "--db", str(db)],
                            "new pass 99", "new pass 99")
    assert rc == 0, e
    assert env.signup(email="second@example.com", password="owner second pw").status_code == 201
    raw = b"".join(p.read_bytes() for p in sorted(db.parent.glob(db.name + "*")))
    assert len(raw) > 0
    for s in secrets_used:
        assert s.encode("utf-8") not in raw, s
    assert token.encode() not in raw  # only a hash of the session token is stored


# ================================================================ AC-11
def test_ac11_session_valid_just_before_expiry(env, clock):
    clock.t = 0
    env.signup()
    env.approve()
    c = env.client()
    assert env.login(c).status_code == 200
    clock.t = THIRTY_DAYS - 1
    assert c.get("/api/auth/me").status_code == 200
    assert c.get("/api/reports").status_code == 200


def test_ac11_session_expired_at_30_days(env, clock):
    clock.t = 0
    env.signup()
    env.approve()
    c = env.client()
    assert env.login(c).status_code == 200
    clock.t = THIRTY_DAYS
    err(c.get("/api/auth/me"), 401, NOT_LOGGED_IN)
    err(c.get("/api/reports"), 401, NOT_LOGGED_IN)


def test_ac11_session_expired_long_after(env, clock):
    clock.t = 0
    env.signup()
    env.approve()
    c = env.client()
    env.login(c)
    clock.t = THIRTY_DAYS + 5000
    assert c.get("/api/auth/me").status_code == 401
    # a new login works again
    c2 = env.client()
    assert env.login(c2).status_code == 200
    assert c2.get("/api/auth/me").status_code == 200


def test_ac11_expiry_counts_from_creation_not_last_use(env, clock):
    clock.t = 0
    env.signup()
    env.approve()
    c = env.client()
    env.login(c)
    clock.t = THIRTY_DAYS - 10
    assert c.get("/api/auth/me").status_code == 200
    clock.t = THIRTY_DAYS + 1
    assert c.get("/api/auth/me").status_code == 401


# ================================================================ AC-12
def test_ac12_reset_password(env, db):
    env.signup()
    env.approve()
    c = env.client()
    assert env.login(c).status_code == 200
    rc, out, e, prompts = env.cli(["reset-password", "--email", "Owner@Example.com", "--db", str(db)],
                                  "new pass 99", "new pass 99")
    assert rc == 0, e
    assert out.strip() == "Password updated for owner@example.com."
    assert prompts == ["Password: ", "Repeat password: "]
    assert "new pass 99" not in out + e
    err(c.get("/api/auth/me"), 401, NOT_LOGGED_IN)
    err(env.login(env.client(), password=OWNER_PW), 401, WRONG_MSG)
    r = env.login(env.client(), password="new pass 99")
    assert r.status_code == 200 and r.json()["email"] == OWNER_EMAIL


def test_ac12_reset_deletes_all_of_users_sessions_only(env, db):
    env.signup()
    env.approve()
    c1, c2 = env.client(), env.client()
    env.login(c1)
    env.login(c2)
    adm = env.admin()
    rc, _, e, _ = env.cli(["reset-password", "--email", OWNER_EMAIL, "--db", str(db)], "new pass 99", "new pass 99")
    assert rc == 0, e
    assert c1.get("/api/auth/me").status_code == 401
    assert c2.get("/api/auth/me").status_code == 401
    assert adm.get("/api/auth/me").status_code == 200


def test_ac12_reset_keeps_status(env, db):
    env.signup()  # pending
    rc, out, e, _ = env.cli(["reset-password", "--email", OWNER_EMAIL, "--db", str(db)],
                            "new pass 99", "new pass 99")
    assert rc == 0, e
    r = env.login(env.client(), password="new pass 99")
    assert r.status_code == 403 and r.json() == {"error": PENDING_MSG, "status": "pending"}
    assert env.request_for(OWNER_EMAIL)["status"] == "pending"


def test_ac12_reset_works_for_admin(env, db):
    env.admin()
    rc, out, e, _ = env.cli(["reset-password", "--email", ADMIN_EMAIL, "--db", str(db)],
                            "another admin pw", "another admin pw")
    assert rc == 0, e
    assert out.strip() == "Password updated for admin@example.com."
    err(env.login(env.client(), ADMIN_EMAIL, ADMIN_PW), 401, WRONG_MSG)
    assert env.login(env.client(), ADMIN_EMAIL, "another admin pw").status_code == 200


# ================================================================ AC-13
def test_ac13_secure_cookie_flag(db, clock, cli):
    e = Env(db, clock, cli, secure_cookies=True)
    e.signup()
    e.approve()
    r = e.login(e.client())
    assert r.status_code == 200
    name, _, attrs = session_set_cookie(r)
    assert "secure" in attrs
    assert "httponly" in attrs and attrs["samesite"].lower() == "lax" and attrs["max-age"] == "2592000"


# ================================================================ AC-14
@pytest.mark.parametrize("label,over,msg", [
    ("email empty", dict(email=""), EMAIL_MSG),
    ("email plain", dict(email="plainaddress"), EMAIL_MSG),
    ("email no dot", dict(email="a@b"), EMAIL_MSG),
    ("email space", dict(email="a b@c.com"), EMAIL_MSG),
    ("email two at", dict(email="a@@b.com"), EMAIL_MSG),
    ("email 255", dict(email="a" * 250 + "@b.co"), EMAIL_MSG),
    ("pw 7", dict(password="1234567"), PW_MSG),
    ("pw 129", dict(password="p" * 129), PW_MSG),
    ("pw empty", dict(password=""), PW_MSG),
    ("biz blank", dict(business_name="   "), BIZ_MSG),
    ("biz empty", dict(business_name=""), BIZ_MSG),
    ("biz 101", dict(business_name="b" * 101), BIZ_MSG),
    ("addr empty", dict(business_address=""), ADDR_MSG),
    ("addr blank", dict(business_address="   "), ADDR_MSG),
    ("addr 201", dict(business_address="a" * 201), ADDR_MSG),
])
def test_ac14_signup_validation(env, label, over, msg):
    r = env.signup(**over)
    err(r, 400, msg)
    assert "set-cookie" not in r.headers
    assert env.requests("all") == []


@pytest.mark.parametrize("over,msg", [
    (dict(email="bad", password="short", business_name="", business_address=""), EMAIL_MSG),
    (dict(password="short", business_name="", business_address=""), PW_MSG),
    (dict(business_name="", business_address=""), BIZ_MSG),
    (dict(business_address=""), ADDR_MSG),
])
def test_ac14_first_failing_field_wins(env, over, msg):
    err(env.signup(**over), 400, msg)
    assert env.requests("all") == []


# ================================================================ AC-15
def test_ac15_duplicate_pending(env):
    env.signup()
    before = env.request_for(OWNER_EMAIL)
    r = env.signup(email="OWNER@example.com", password="other password",
                   business_name="Other", business_address="Other addr")
    err(r, 409, EXISTS_MSG)
    assert env.request_for(OWNER_EMAIL) == before
    err(env.login(env.client(), password="other password"), 401, WRONG_MSG)
    assert env.login(env.client()).status_code == 403


def test_ac15_duplicate_approved(env):
    env.signup()
    env.approve()
    before = env.request_for(OWNER_EMAIL)
    r = env.signup(email=" Owner@Example.com", password="other password",
                   business_name="Other", business_address="Other addr")
    err(r, 409, EXISTS_MSG)
    assert env.request_for(OWNER_EMAIL) == before
    assert env.login(env.client(), password=OWNER_PW).status_code == 200
    err(env.login(env.client(), password="other password"), 401, WRONG_MSG)


@pytest.mark.parametrize("email", ["admin@example.com", "ADMIN@EXAMPLE.COM", "Admin@Example.com"])
def test_ac15_duplicate_admin_email(env, email):
    env.admin()
    r = env.signup(email=email, password="hijack password")
    err(r, 409, EXISTS_MSG)
    assert env.login(env.client(), ADMIN_EMAIL, ADMIN_PW).status_code == 200
    err(env.login(env.client(), ADMIN_EMAIL, "hijack password"), 401, WRONG_MSG)
    assert env.requests("all") == []


# ================================================================ AC-16
def test_ac16_unknown_email_same_as_wrong_password(env):
    env.signup()
    env.approve()
    wrong_pw = env.login(env.client(), password="not right at all")
    unknown = env.login(env.client(), "nobody@example.com", "not right at all")
    err(unknown, 401, WRONG_MSG)
    assert unknown.status_code == wrong_pw.status_code
    assert unknown.json() == wrong_pw.json()
    assert "set-cookie" not in unknown.headers


def test_ac16_empty_strings_are_wrong(env):
    env.signup()
    env.approve()
    err(env.login(env.client(), "", ""), 401, WRONG_MSG)
    err(env.login(env.client(), OWNER_EMAIL, ""), 401, WRONG_MSG)
    err(env.login(env.client(), "", OWNER_PW), 401, WRONG_MSG)


# ================================================================ AC-17 / AC-27
def _fail(env, c, email=OWNER_EMAIL, n=1):
    for _ in range(n):
        err(env.login(c, email, "wrong password"), 401, WRONG_MSG)


def test_ac17_rate_limit_and_window(env, clock):
    env.signup()
    env.approve()
    clock.t = 10_000
    c = env.client()
    _fail(env, c, n=5)
    err(env.login(c), 429, RATE_MSG)
    assert "set-cookie" not in env.login(c).headers
    err(env.login(c, password="wrong password"), 429, RATE_MSG)  # checked first
    clock.t = 10_000 + 899
    err(env.login(c), 429, RATE_MSG)
    clock.t = 10_000 + 900
    r = env.login(c)
    assert r.status_code == 200


def test_ac17_other_email_unaffected(env, clock):
    env.signup()
    env.approve()
    env.signup(email="other@example.com", password="other password")
    env.approve("other@example.com")
    c = env.client()
    _fail(env, c, n=5)
    err(env.login(c), 429, RATE_MSG)
    r = env.login(env.client(), "other@example.com", "other password")
    assert r.status_code == 200


def test_ac17_counter_cleared_by_success(env):
    env.signup()
    env.approve()
    c = env.client()
    _fail(env, c, n=4)
    assert env.login(c).status_code == 200
    _fail(env, c, n=4)
    assert env.login(c).status_code == 200  # not 429: the earlier 4 were cleared


def test_ac17_unknown_email_failures_also_count(env):
    c = env.client()
    _fail(env, c, "ghost@example.com", n=5)
    err(env.login(c, "ghost@example.com", "whatever pass"), 429, RATE_MSG)


def test_ac17_counted_per_normalized_email(env):
    env.signup()
    env.approve()
    c = env.client()
    for e in ["owner@example.com", "OWNER@example.com", " Owner@Example.com ",
              "owner@EXAMPLE.com", "oWnEr@example.com"]:
        err(env.login(c, e, "wrong password"), 401, WRONG_MSG)
    err(env.login(c), 429, RATE_MSG)


def test_ac27_four_failures_then_correct_is_200(env):
    env.signup()
    env.approve()
    c = env.client()
    _fail(env, c, n=4)
    r = env.login(c)
    assert r.status_code == 200


def test_ac17_failures_age_out_individually(env, clock):
    env.signup()
    env.approve()
    c = env.client()
    clock.t = 0
    _fail(env, c, n=3)
    clock.t = 600
    _fail(env, c, n=2)
    err(env.login(c), 429, RATE_MSG)
    clock.t = 900  # first three aged out, two remain
    assert env.login(c).status_code == 200


# ================================================================ AC-18
def test_ac18_not_logged_in(env):
    env.admin()
    c = env.client()
    for path in ["/api/auth/me", "/api/reports", "/api/reports/1", "/api/reports/1/html",
                 "/api/admin/requests"]:
        err(c.get(path), 401, NOT_LOGGED_IN)
    err(c.post("/api/admin/requests/1/approve"), 401, NOT_LOGGED_IN)
    err(c.post("/api/admin/requests/1/reject", json={"reason": "x"}), 401, NOT_LOGGED_IN)
    err(upload(c), 401, NOT_LOGGED_IN)
    r = c.get("/api/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_ac18_unauthenticated_upload_creates_no_row(env):
    err(upload(env.client()), 401, NOT_LOGGED_IN)
    a, _ = env.owner()
    assert a.get("/api/reports").json() == []
    assert env.admin().get("/api/reports").json() == []


def test_ac18_login_check_precedes_validation(env):
    c = env.client()
    r = c.post("/api/reports", files=[("restaurant_name", (None, "  ")),
                                      ("file", ("x.txt", b"x", "text/plain"))])
    err(r, 401, NOT_LOGGED_IN)
    err(c.post("/api/reports"), 401, NOT_LOGGED_IN)


def test_ac18_unknown_cookie_is_not_logged_in(env):
    c = env.client()
    r = c.get("/api/auth/me", headers={"Cookie": "session=totally-made-up-token"})
    err(r, 401, NOT_LOGGED_IN)


# ================================================================ AC-19
def test_ac19_owner_on_admin_endpoints(env):
    env.signup(email="victim@example.com")
    c, _ = env.owner()
    rid = env.request_for("victim@example.com")["id"]
    err(c.get("/api/admin/requests"), 403, ADMIN_REQ)
    err(c.get("/api/admin/requests?status=all"), 403, ADMIN_REQ)
    err(c.post(f"/api/admin/requests/{rid}/approve"), 403, ADMIN_REQ)
    err(c.post(f"/api/admin/requests/{rid}/reject", json={"reason": "x"}), 403, ADMIN_REQ)
    assert env.request_for("victim@example.com")["status"] == "pending"


# ================================================================ AC-20
def test_ac20_unknown_and_admin_ids_are_404(env):
    adm = env.admin()
    admin_id = adm.get("/api/auth/me").json()["id"]
    for rid in (99999, admin_id):
        err(adm.post(f"/api/admin/requests/{rid}/approve"), 404, NOT_FOUND_REQ)
        err(adm.post(f"/api/admin/requests/{rid}/reject", json={"reason": "no"}), 404, NOT_FOUND_REQ)
    # 404 comes before the reason check
    err(adm.post("/api/admin/requests/99999/reject", json={"reason": "  "}), 404, NOT_FOUND_REQ)


def test_ac20_non_integer_id(env):
    adm = env.admin()
    for path in ["/api/admin/requests/abc/approve", "/api/admin/requests/abc/reject"]:
        r = adm.post(path, json={"reason": "no"})
        assert r.status_code in (400, 404)
        assert "error" in r.json()


def test_ac20_already_decided_is_409(env):
    env.signup(email="a@example.com")
    env.signup(email="b@example.com")
    env.approve("a@example.com")
    env.reject("b@example.com", "first reason")
    adm = env.admin()
    ida = env.request_for("a@example.com")["id"]
    idb = env.request_for("b@example.com")["id"]
    before = env.requests("all")
    for rid in (ida, idb):
        err(adm.post(f"/api/admin/requests/{rid}/approve"), 409, DECIDED_MSG)
        err(adm.post(f"/api/admin/requests/{rid}/reject", json={"reason": "second reason"}), 409, DECIDED_MSG)
    # 409 comes before the reason check
    err(adm.post(f"/api/admin/requests/{ida}/reject", json={"reason": "  "}), 409, DECIDED_MSG)
    assert env.requests("all") == before
    assert env.request_for("b@example.com")["reason"] == "first reason"


def test_ac20_bad_reason_is_400_and_leaves_pending(env):
    env.signup()
    rid = env.request_for(OWNER_EMAIL)["id"]
    adm = env.admin()
    for reason in ["  ", "", "r" * 501, "  " + "r" * 501 + "  "]:
        err(adm.post(f"/api/admin/requests/{rid}/reject", json={"reason": reason}), 400, REASON_MSG)
    assert env.request_for(OWNER_EMAIL)["status"] == "pending"
    assert env.request_for(OWNER_EMAIL)["reason"] is None


def test_ac20_reason_boundaries_accepted(env):
    env.signup(email="a@example.com")
    env.signup(email="b@example.com")
    env.signup(email="c@example.com")
    adm = env.admin()
    r = adm.post(f"/api/admin/requests/{env.request_for('a@example.com')['id']}/reject",
                 json={"reason": "r" * 500})
    assert r.status_code == 200 and r.json()["reason"] == "r" * 500
    r = adm.post(f"/api/admin/requests/{env.request_for('b@example.com')['id']}/reject",
                 json={"reason": "x"})
    assert r.status_code == 200 and r.json()["reason"] == "x"
    r = adm.post(f"/api/admin/requests/{env.request_for('c@example.com')['id']}/reject",
                 json={"reason": "  " + "r" * 500 + "  "})
    assert r.status_code == 200 and r.json()["reason"] == "r" * 500


def test_ac20_reason_only_set_when_rejected(env):
    env.signup(email="a@example.com")
    env.signup(email="b@example.com")
    env.approve("a@example.com")
    env.reject("b@example.com", "why")
    reasons = {q["email"]: q["reason"] for q in env.requests("all")}
    assert reasons == {"a@example.com": None, "b@example.com": "why"}


# ================================================================ AC-21
def test_ac21_bad_status_filter(env):
    adm = env.admin()
    for s in ["done", "", "PENDING", "x"]:
        err(adm.get("/api/admin/requests", params={"status": s}), 400, STATUS_MSG)


# ================================================================ AC-22
def test_ac22_bad_json_signup_and_login(env):
    c = env.client()
    h = {"Content-Type": "application/json"}
    for path in ["/api/auth/signup", "/api/auth/login"]:
        for payload in ["not json at all", "{broken", "", "[1, 2]", '"just a string"']:
            r = c.post(path, content=payload, headers=h)
            assert r.status_code == 400, (path, payload, r.text)
            assert isinstance(r.json().get("error"), str) and r.json()["error"]
        r = c.post(path, json={})
        assert r.status_code == 400, r.text
        assert isinstance(r.json().get("error"), str)
    assert env.requests("all") == []


def test_ac22_missing_fields(env):
    c = env.client()
    r = c.post("/api/auth/signup", json={"email": OWNER_EMAIL})
    assert r.status_code == 400 and "error" in r.json()
    r = c.post("/api/auth/login", json={"email": OWNER_EMAIL})
    assert r.status_code == 400 and "error" in r.json()
    r = c.post("/api/auth/login", json={"password": OWNER_PW})
    assert r.status_code == 400 and "error" in r.json()
    assert env.requests("all") == []


def test_ac22_bad_json_on_reject(env):
    env.signup()
    rid = env.request_for(OWNER_EMAIL)["id"]
    adm = env.admin()
    h = {"Content-Type": "application/json"}
    for payload in ["not json", "{oops", ""]:
        r = adm.post(f"/api/admin/requests/{rid}/reject", content=payload, headers=h)
        assert r.status_code == 400, r.text
        assert isinstance(r.json().get("error"), str)
    r = adm.post(f"/api/admin/requests/{rid}/reject", json={})
    assert r.status_code == 400 and "error" in r.json()
    assert env.request_for(OWNER_EMAIL)["status"] == "pending"


# ================================================================ AC-23
@pytest.mark.parametrize("label,email,p1,p2,msg", [
    ("mismatch", "new@example.com", "password one", "password two", "Passwords do not match."),
    ("short pw", "new@example.com", "1234567", "1234567", PW_MSG),
    ("long pw", "new@example.com", "p" * 129, "p" * 129, PW_MSG),
    ("bad email", "plainaddress", "password one", "password one", EMAIL_MSG),
    ("bad email 2", "a@b", "password one", "password one", EMAIL_MSG),
])
def test_ac23_create_admin_errors(db, cli, clock, label, email, p1, p2, msg):
    rc, out, e, _ = cli(["create-admin", "--email", email, "--db", str(db)], p1, p2)
    assert rc == 2
    assert e.strip() == msg
    assert out.strip() == ""
    if email == "new@example.com":
        c = TestClient(create_app(db, now=clock))
        for pw in (p1, p2):
            err(c.post("/api/auth/login", json={"email": email, "password": pw}), 401, WRONG_MSG)


@pytest.mark.parametrize("email", ["admin@example.com", "ADMIN@Example.com"])
def test_ac23_create_admin_existing_admin(env, db, email):
    env.admin()
    rc, out, e, _ = env.cli(["create-admin", "--email", email, "--db", str(db)], "other password", "other password")
    assert rc == 2
    assert e.strip() == EXISTS_MSG
    assert env.login(env.client(), ADMIN_EMAIL, ADMIN_PW).status_code == 200
    err(env.login(env.client(), ADMIN_EMAIL, "other password"), 401, WRONG_MSG)


def test_ac23_create_admin_existing_owner_email(env, db):
    env.signup()  # pending owner
    rc, out, e, _ = env.cli(["create-admin", "--email", OWNER_EMAIL, "--db", str(db)], "other password", "other password")
    assert rc == 2 and e.strip() == EXISTS_MSG
    # account is still an owner, still pending, password unchanged
    r = env.login(env.client())
    assert r.status_code == 403 and r.json()["status"] == "pending"
    assert [q["email"] for q in env.requests("pending")] == [OWNER_EMAIL]


def test_ac23_reset_unknown_email(env, db):
    rc, out, e, _ = env.cli(["reset-password", "--email", "ghost@example.com", "--db", str(db)],
                            "new pass 99", "new pass 99")
    assert rc == 2
    assert e.strip() == "No account with this email."
    err(env.login(env.client(), "ghost@example.com", "new pass 99"), 401, WRONG_MSG)


@pytest.mark.parametrize("p1,p2,msg", [
    ("password one", "password two", "Passwords do not match."),
    ("1234567", "1234567", PW_MSG),
])
def test_ac23_reset_password_errors_change_nothing(env, db, p1, p2, msg):
    env.signup()
    env.approve()
    c = env.client()
    env.login(c)
    rc, out, e, _ = env.cli(["reset-password", "--email", OWNER_EMAIL, "--db", str(db)], p1, p2)
    assert rc == 2 and e.strip() == msg
    assert c.get("/api/auth/me").status_code == 200  # session untouched
    assert env.login(env.client(), password=OWNER_PW).status_code == 200


# ================================================================ AC-24
@pytest.mark.parametrize("n", [8, 128])
def test_ac24_password_length_accepted(env, n):
    pw = "p" * n
    assert env.signup(password=pw).status_code == 201
    env.approve()
    assert env.login(env.client(), password=pw).status_code == 200


@pytest.mark.parametrize("n", [7, 129])
def test_ac24_password_length_rejected(env, n):
    err(env.signup(password="p" * n), 400, PW_MSG)


def test_ac24_password_never_stripped(env):
    pw = "  spaced pw  "
    assert env.signup(password=pw).status_code == 201
    env.approve()
    err(env.login(env.client(), password="spaced pw"), 401, WRONG_MSG)
    err(env.login(env.client(), password="  spaced pw"), 401, WRONG_MSG)
    assert env.login(env.client(), password=pw).status_code == 200


def test_ac24_password_8_chars_only_with_spaces_counts(env):
    # 6 visible chars + 2 spaces = 8 characters, accepted because spaces count
    assert env.signup(password=" abcdef ").status_code == 201


def test_ac24_cli_password_boundaries(db, cli):
    rc, _, e, _ = cli(["create-admin", "--email", "a1@example.com", "--db", str(db)], "p" * 8, "p" * 8)
    assert rc == 0, e
    rc, _, e, _ = cli(["create-admin", "--email", "a2@example.com", "--db", str(db)], "p" * 128, "p" * 128)
    assert rc == 0, e
    rc, _, e, _ = cli(["create-admin", "--email", "a3@example.com", "--db", str(db)], "p" * 7, "p" * 7)
    assert rc == 2 and e.strip() == PW_MSG
    rc, _, e, _ = cli(["create-admin", "--email", "a4@example.com", "--db", str(db)], "p" * 129, "p" * 129)
    assert rc == 2 and e.strip() == PW_MSG


# ================================================================ AC-25
def test_ac25_field_length_boundaries(env):
    r = env.signup(business_name="b" * 100, business_address="a" * 200)
    assert r.status_code == 201
    q = env.request_for(OWNER_EMAIL)
    assert q["business_name"] == "b" * 100 and q["business_address"] == "a" * 200


def test_ac25_lengths_measured_after_strip(env):
    r = env.signup(business_name="  " + "b" * 100 + "  ", business_address="  " + "a" * 200 + " ")
    assert r.status_code == 201
    q = env.request_for(OWNER_EMAIL)
    assert q["business_name"] == "b" * 100 and q["business_address"] == "a" * 200


def test_ac25_unicode_unchanged(env):
    assert env.signup(business_name="장안설렁탕", business_address="Bellevue, WA 98005").status_code == 201
    q = env.request_for(OWNER_EMAIL)
    assert q["business_name"] == "장안설렁탕"
    assert q["business_address"] == "Bellevue, WA 98005"
    env.approve()
    r = env.login(env.client())
    assert r.json()["business_name"] == "장안설렁탕"
    assert r.json()["business_address"] == "Bellevue, WA 98005"


def test_ac25_unicode_address(env):
    assert env.signup(business_name="장안설렁탕", business_address="서울 강남구 테헤란로 1").status_code == 201
    assert env.request_for(OWNER_EMAIL)["business_address"] == "서울 강남구 테헤란로 1"


# ================================================================ AC-26
def test_ac26_email_254_accepted_255_rejected(env):
    ok = "a" * 249 + "@b.co"
    assert len(ok) == 254
    assert env.signup(email=ok).status_code == 201
    env.approve(ok)
    assert env.login(env.client(), ok).status_code == 200
    bad = "a" * 250 + "@b.co"
    assert len(bad) == 255
    err(env.signup(email=bad), 400, EMAIL_MSG)


def test_ac26_email_length_measured_after_normalizing(env):
    ok = "A" * 249 + "@b.co"
    r = env.signup(email="  " + ok + "  ")
    assert r.status_code == 201
    assert env.request_for(ok.lower())["email"] == ok.lower()


# ================================================================ AC-28
def test_ac28_third_signup_while_reapplied_pending(env):
    env.signup()
    env.reject()
    env.signup(password="second password", business_name="Second Try", business_address="2 Second St")
    before = env.request_for(OWNER_EMAIL)
    r = env.signup(password="third password", business_name="Third Try", business_address="3 Third St")
    err(r, 409, EXISTS_MSG)
    assert env.request_for(OWNER_EMAIL) == before
    err(env.login(env.client(), password="third password"), 401, WRONG_MSG)
    assert env.login(env.client(), password="second password").status_code == 403


# ================================================================ AC-29
def test_ac29_approval_does_not_log_in(env):
    c = env.client()
    assert env.signup(c).status_code == 201
    assert env.login(c).status_code == 403
    env.approve()
    err(c.get("/api/auth/me"), 401, NOT_LOGGED_IN)
    err(c.get("/api/reports"), 401, NOT_LOGGED_IN)
    assert env.login(c).status_code == 200
    assert c.get("/api/auth/me").status_code == 200


# ================================================================ contract extras
def test_contract_create_app_signature_accepts_now_and_secure(db):
    app = create_app(db, extractor_factory=None, run_jobs_inline=True, frontend_dir=None,
                     now=lambda: 5.0, secure_cookies=False)
    assert TestClient(app).get("/api/health").json() == {"status": "ok"}


def test_contract_default_clock_is_real_time(db, cli):
    app = create_app(db, extractor_factory=lambda: FakeExtractor(), run_jobs_inline=True)
    cli(["create-admin", "--email", ADMIN_EMAIL, "--db", str(db)], ADMIN_PW, ADMIN_PW)
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PW}).status_code == 200
    assert c.get("/api/auth/me").status_code == 200


def test_contract_errors_are_json_never_422(env):
    c = env.client()
    r = c.post("/api/auth/signup", content=b"\xff\xfe", headers={"Content-Type": "application/json"})
    assert r.status_code == 400 and "error" in r.json()
    r = c.post("/api/auth/signup", json={"email": 5, "password": 5, "business_name": 5,
                                         "business_address": 5})
    assert r.status_code == 400 and "error" in r.json()


def test_contract_login_clears_nothing_for_failed_logins_no_cookie(env):
    env.signup()
    env.approve()
    r = env.login(env.client(), password="wrong password")
    assert "set-cookie" not in r.headers


def test_contract_passwords_hashed_per_user_salt_does_not_leak_equality(env):
    # two users with the same password both work independently
    env.signup(email="a@example.com", password="same password")
    env.signup(email="b@example.com", password="same password")
    env.approve("a@example.com")
    env.approve("b@example.com")
    assert env.login(env.client(), "a@example.com", "same password").status_code == 200
    assert env.login(env.client(), "b@example.com", "same password").status_code == 200
