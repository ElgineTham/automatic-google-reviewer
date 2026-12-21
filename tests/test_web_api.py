"""Web report app backend (AC-1 .. AC-22, contract). Black-box, fake extractors only."""
import datetime as dt
import getpass
import io
import json
import re
import tempfile
import threading
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from review_insights import (  # noqa: E402
    DraftIssue, ExtractionError, InputError, MissingAPIKeyError, Mention, PlanDraft,
)
from review_insights.web import admin as web_admin  # noqa: E402
from review_insights.web import create_app  # noqa: E402

# Milestone 2 (AC-35): every request below is made as a logged-in, approved owner.
ADMIN_EMAIL, ADMIN_PW = "admin@example.com", "admin pass 1"
OWNER_EMAIL, OWNER_PW = "owner@example.com", "owner pass 123"

BUSY_MSG = "A report is already being generated. Try again when it finishes."
NAME_MSG = "Enter the restaurant name (1-100 characters)."
TYPE_MSG = "Restaurant type must be at most 100 characters."
DATE_MSG = "end_date must be a date in YYYY-MM-DD format."
DAYS_MSG = "days must be an integer from 1 to 3650."
FILE_MSG = "Choose a review file."
EXT_MSG = "Unsupported file type. Use .csv, .json, .jsonl, .ndjson or .xlsx."
SIZE_MSG = "File too large (max 5 MB)."
EMPTY_MSG = "No reviews could be converted from this file."
KEY_MSG = "No API key found. Set the ANTHROPIC_API_KEY environment variable."
UNEXPECTED_MSG = "Unexpected error while generating the report."
NOT_FOUND = {"error": "Report not found."}

REPORT_KEYS = {
    "id", "restaurant_name", "restaurant_type", "file_name", "end_date", "days", "status",
    "error", "review_count", "skipped_count", "created_at", "finished_at",
}

STD_CSV = (
    "date,rating,text\n"
    "2026-12-10,5,Great pho\n"
    "2026-12-11,2,Waited too long\n"
    "2026-12-12,4,Nice staff\n"
)


# ------------------------------------------------------------------ fakes
class FakeExtractor:
    """extract_batch only (no plan)."""

    def __init__(self):
        self.calls = []

    def extract_batch(self, texts):
        self.calls.append(list(texts))
        return [[Mention("Food", "complaint", "fish smelled off")] for _ in texts]


class PlanningExtractor(FakeExtractor):
    def __init__(self):
        super().__init__()
        self.plan_calls = []

    def plan(self, evidence, restaurant_type):
        self.plan_calls.append((list(evidence), restaurant_type))
        return PlanDraft(
            "sushi restaurant",
            "Fish freshness is the main issue.",
            (DraftIssue("Fish not fresh", "critical", "Food", "Check fish daily", (1,)),),
            (),
        )


class RaisingExtractor:
    def __init__(self, exc):
        self.exc = exc

    def extract_batch(self, texts):
        raise self.exc


class RaisingPlanner(FakeExtractor):
    def plan(self, evidence, restaurant_type):
        raise ExtractionError("planner cut off")


class BlockingExtractor(FakeExtractor):
    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def extract_batch(self, texts):
        self.started.set()
        self.release.wait(10)
        return super().extract_batch(texts)


# ------------------------------------------------------------------ helpers
def csv_bytes(text=STD_CSV):
    return text.encode("utf-8")


def xlsx_bytes(rows):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def submit(client, *, name="Harbor Lane", file=("reviews.csv", None), **extra):
    """POST /api/reports as multipart. None-valued fields are omitted."""
    parts = []
    if name is not None:
        parts.append(("restaurant_name", (None, name)))
    for k, v in extra.items():
        if v is not None:
            parts.append((k, (None, str(v))))
    if file is not None:
        fname, content = file
        if content is None:
            content = csv_bytes()
        parts.append(("file", (fname, content, "application/octet-stream")))
    return client.post("/api/reports", files=parts)


def wait_for(client, rid, timeout=5.0, want=("done", "failed")):
    end = time.time() + timeout
    obj = None
    while time.time() < end:
        obj = client.get(f"/api/reports/{rid}").json()
        if obj["status"] in want:
            return obj
        time.sleep(0.02)
    return obj


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


def login_as_owner(app, db_path, monkeypatch):
    """Create an admin (CLI), sign up an owner, approve it and log the owner in. Idempotent per db."""
    monkeypatch.setattr(getpass, "getpass", lambda prompt="", stream=None: ADMIN_PW)
    web_admin.main(["create-admin", "--email", ADMIN_EMAIL, "--db", str(db_path)])  # exit 2 if it exists
    adm = TestClient(app)
    r = adm.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PW})
    assert r.status_code == 200, r.text
    r = TestClient(app).post("/api/auth/signup", json={
        "email": OWNER_EMAIL, "password": OWNER_PW,
        "business_name": "Owner Biz", "business_address": "1 Main St"})
    assert r.status_code in (201, 409), r.text
    for q in adm.get("/api/admin/requests").json():
        if q["email"] == OWNER_EMAIL:
            assert adm.post(f"/api/admin/requests/{q['id']}/approve").status_code == 200
    owner = TestClient(app)
    r = owner.post("/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PW})
    assert r.status_code == 200, r.text
    return owner


@pytest.fixture
def make(db, monkeypatch):
    """make(extractor=None, inline=True, **kw) -> (logged-in owner client, factory_calls)"""
    clients = []

    def _make(extractor=None, inline=True, factory=None, db_path=None, **kw):
        calls = []
        ext = extractor if extractor is not None else FakeExtractor()

        def default_factory():
            calls.append(1)
            return ext

        app = create_app(db_path or db, extractor_factory=factory or default_factory,
                         run_jobs_inline=inline, **kw)
        c = login_as_owner(app, db_path or db, monkeypatch)
        clients.append(c)
        return c, calls

    return _make


def n_reports(client):
    return len(client.get("/api/reports").json())


def assert_error(r, status, msg):
    assert r.status_code == status, r.text
    assert r.json() == {"error": msg}


# ================================================================ contract / AC-1
def test_ac1_health(make):
    c, _ = make()
    r = c.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_contract_create_app_creates_db_file(db, make):
    assert not db.exists()
    make()
    assert db.exists()


def test_contract_create_app_default_factory_signature(db, monkeypatch):
    app = create_app(db)  # default args work
    c = login_as_owner(app, db, monkeypatch)
    assert c.get("/api/reports").json() == []


# ================================================================ AC-2
def test_ac2_inline_csv_done_and_html(make):
    ext = FakeExtractor()
    c, calls = make(ext)
    r = submit(c, file=("my reviews.csv", None), end_date="2026-12-19", days=365)
    assert r.status_code == 202, r.text
    o = r.json()
    assert set(o) == REPORT_KEYS
    assert o["status"] == "done"
    assert o["review_count"] == 3
    assert o["skipped_count"] == 0
    assert o["error"] is None
    assert o["finished_at"] is not None
    assert o["file_name"] == "my reviews.csv"
    assert o["restaurant_name"] == "Harbor Lane"
    assert o["restaurant_type"] is None
    assert o["end_date"] == "2026-12-19"
    assert o["days"] == 365
    assert isinstance(o["id"], int)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", o["created_at"])
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", o["finished_at"])
    assert len(calls) == 1
    h = c.get(f"/api/reports/{o['id']}/html")
    assert h.status_code == 200
    assert h.headers["content-type"].lower() == "text/html; charset=utf-8"
    assert "Harbor Lane" in h.text
    assert sum(len(x) for x in ext.calls) == 3


def test_contract_get_report_by_id_matches_post(make):
    c, _ = make()
    o = submit(c).json()
    g = c.get(f"/api/reports/{o['id']}")
    assert g.status_code == 200
    assert g.json() == o


# ================================================================ AC-3
def test_ac3_json_google_api(make):
    body = json.dumps({"reviews": [
        {"starRating": "FIVE", "createTime": "2026-12-10T10:00:00Z", "comment": "great"},
        {"starRating": "TWO", "createTime": "2026-12-11T10:00:00Z", "comment": "slow"},
    ], "averageRating": 3.5})
    c, _ = make()
    o = submit(c, file=("r.json", body.encode()), end_date="2026-12-19").json()
    assert o["status"] == "done" and o["review_count"] == 2 and o["skipped_count"] == 0


def test_ac3_jsonl(make):
    lines = "\n".join(json.dumps(x) for x in [
        {"rating": 5, "date": "2026-12-10", "text": "a"},
        {"rating": 3, "date": "2026-12-11", "text": "b"},
        {"rating": 1, "date": "2026-12-12", "text": "c"},
    ])
    c, _ = make()
    o = submit(c, file=("r.jsonl", lines.encode()), end_date="2026-12-19").json()
    assert o["status"] == "done" and o["review_count"] == 3 and o["skipped_count"] == 0


def test_ac3_ndjson(make):
    lines = "\n".join(json.dumps(x) for x in [
        {"rating": 5, "date": "2026-12-10", "text": "a"},
    ])
    c, _ = make()
    o = submit(c, file=("r.ndjson", lines.encode()), end_date="2026-12-19").json()
    assert o["status"] == "done" and o["review_count"] == 1


def test_ac3_xlsx(make):
    data = xlsx_bytes([["date", "rating", "text"],
                       ["2026-12-10", 5, "a"],
                       [dt.datetime(2026, 12, 11, 8, 0), 4, "b"]])
    c, _ = make()
    o = submit(c, file=("r.xlsx", data), end_date="2026-12-19").json()
    assert o["status"] == "done" and o["review_count"] == 2 and o["skipped_count"] == 0


def test_ac3_csv_other_column_names(make):
    text = "Review Date,Stars,Review Text\n2026-12-10,5,yum\n2026-12-11,3,ok\n"
    c, _ = make()
    o = submit(c, file=("o.csv", csv_bytes(text)), end_date="2026-12-19").json()
    assert o["status"] == "done" and o["review_count"] == 2 and o["skipped_count"] == 0


def test_ac3_bad_row_counted_as_skipped(make):
    text = "date,rating,text\n2026-12-10,5,a\n2026-12-11,banana,b\n2026-12-12,4,c\n"
    c, _ = make()
    o = submit(c, file=("b.csv", csv_bytes(text)), end_date="2026-12-19").json()
    assert o["status"] == "done"
    assert o["review_count"] == 2
    assert o["skipped_count"] == 1


# ================================================================ AC-4
def test_ac4_planner_used_when_plan_present(make):
    ext = PlanningExtractor()
    c, _ = make(ext)
    o = submit(c, end_date="2026-12-19", restaurant_type="sushi restaurant").json()
    assert o["status"] == "done"
    assert len(ext.plan_calls) == 1
    assert ext.plan_calls[0][1] == "sushi restaurant"
    html = c.get(f"/api/reports/{o['id']}/html").text
    assert 'id="priority-issues"' in html


def test_ac4_no_plan_section_without_plan(make):
    c, _ = make(FakeExtractor())
    o = submit(c, end_date="2026-12-19").json()
    assert o["status"] == "done"
    html = c.get(f"/api/reports/{o['id']}/html").text
    assert 'id="priority-issues"' not in html
    assert 'id="summary-text"' not in html


def test_ac4_type_is_stripped_and_stored(make):
    ext = PlanningExtractor()
    c, _ = make(ext)
    o = submit(c, end_date="2026-12-19", restaurant_type="  sushi restaurant ").json()
    assert o["restaurant_type"] == "sushi restaurant"
    assert ext.plan_calls[0][1] == "sushi restaurant"


# ================================================================ AC-5
def test_ac5_history_three_uploads(make):
    c, _ = make()
    ids = []
    for n in ("One", "Two", "Three"):
        r = submit(c, name=n, end_date="2026-12-19")
        assert r.status_code == 202
        ids.append(r.json()["id"])
    lst = c.get("/api/reports")
    assert lst.status_code == 200
    items = lst.json()
    assert len(items) == 3
    assert [i["id"] for i in items] == sorted(ids, reverse=True)
    assert [i["restaurant_name"] for i in items] == ["Three", "Two", "One"]
    for i in items:
        assert "html" not in i
        assert set(i) == REPORT_KEYS
        assert c.get(f"/api/reports/{i['id']}").json() == i


def test_ac5_empty_history(make):
    c, _ = make()
    r = c.get("/api/reports")
    assert r.status_code == 200 and r.json() == []


def test_contract_history_includes_failed_rows(make):
    c, _ = make(RaisingExtractor(RuntimeError("x")))
    submit(c, end_date="2026-12-19")
    items = c.get("/api/reports").json()
    assert len(items) == 1 and items[0]["status"] == "failed"


# ================================================================ AC-6
def test_ac6_background_mode(make):
    ext = BlockingExtractor()
    c, _ = make(ext, inline=False)
    try:
        r = submit(c, end_date="2026-12-19")
        assert r.status_code == 202
        o = r.json()
        assert o["status"] == "running"
        assert o["finished_at"] is None
        assert o["error"] is None
        assert c.get(f"/api/reports/{o['id']}").json()["status"] == "running"
    finally:
        ext.release.set()
    final = wait_for(c, o["id"])
    assert final["status"] == "done"
    assert final["finished_at"] is not None
    assert final["review_count"] == 3
    assert c.get(f"/api/reports/{o['id']}/html").status_code == 200


def test_ac6_html_not_ready_while_running(make):
    ext = BlockingExtractor()
    c, _ = make(ext, inline=False)
    try:
        o = submit(c, end_date="2026-12-19").json()
        assert_error(c.get(f"/api/reports/{o['id']}/html"), 409, "Report is not ready.")
    finally:
        ext.release.set()
    wait_for(c, o["id"])


# ================================================================ AC-7
def test_ac7_defaults_today_and_30(make):
    d0 = dt.date.today()
    c, _ = make()
    o = submit(c).json()
    d1 = dt.date.today()
    assert o["end_date"] in {d0.isoformat(), d1.isoformat()}
    assert o["days"] == 30
    assert o["status"] == "done"
    assert c.get(f"/api/reports/{o['id']}").json()["days"] == 30


# ================================================================ AC-8
def test_ac8_restart_recovery(db, make):
    ext = BlockingExtractor()
    c1, _ = make(ext, inline=False)
    try:
        o = submit(c1, end_date="2026-12-19").json()
        assert o["status"] == "running"
        c2, _ = make(FakeExtractor(), db_path=db)
        g = c2.get(f"/api/reports/{o['id']}").json()
        assert g["status"] == "failed"
        assert g["error"] == "Interrupted by server restart."
        assert g["finished_at"] is not None
        assert_error(c2.get(f"/api/reports/{o['id']}/html"), 409, "Report is not ready.")
        # not busy any more in the new app
        assert submit(c2, end_date="2026-12-19").status_code == 202
    finally:
        ext.release.set()
        time.sleep(0.2)


def test_ac8_done_rows_untouched_by_restart(db, make):
    c1, _ = make()
    o = submit(c1, end_date="2026-12-19").json()
    c2, _ = make(db_path=db)
    g = c2.get(f"/api/reports/{o['id']}").json()
    assert g["status"] == "done" and g["error"] is None


# ================================================================ AC-9
def test_ac9_frontend_serving(tmp_path, make):
    fe = tmp_path / "fe"
    (fe / "assets").mkdir(parents=True)
    (fe / "index.html").write_text("<html><body>INDEX-PAGE</body></html>")
    (fe / "assets" / "app.js").write_text("console.log('APPJS');")
    c, _ = make(frontend_dir=fe)
    r = c.get("/")
    assert r.status_code == 200 and "INDEX-PAGE" in r.text
    r = c.get("/assets/app.js")
    assert r.status_code == 200 and "APPJS" in r.text and "INDEX-PAGE" not in r.text
    r = c.get("/some/page")
    assert r.status_code == 200 and "INDEX-PAGE" in r.text
    r = c.get("/api/unknown")
    assert r.status_code == 404
    assert "INDEX-PAGE" not in r.text
    assert "json" in r.headers["content-type"]
    assert "error" in r.json()
    assert c.get("/api/health").json() == {"status": "ok"}


def test_ac9_no_frontend_dir_root_404(make):
    c, _ = make()
    assert c.get("/").status_code == 404
    assert c.get("/some/page").status_code == 404


def test_ac9_frontend_dir_without_index_root_404(tmp_path, make):
    fe = tmp_path / "empty_fe"
    fe.mkdir()
    c, _ = make(frontend_dir=fe)
    assert c.get("/").status_code == 404


def test_ac9_missing_frontend_dir_root_404(tmp_path, make):
    c, _ = make(frontend_dir=tmp_path / "nope")
    assert c.get("/").status_code == 404
    assert c.get("/api/health").status_code == 200


# ================================================================ AC-10
@pytest.mark.parametrize("label,kwargs,msg", [
    ("name missing", dict(name=None), NAME_MSG),
    ("name blank", dict(name="   "), NAME_MSG),
    ("name empty", dict(name=""), NAME_MSG),
    ("name 101", dict(name="a" * 101), NAME_MSG),
    ("type 101", dict(restaurant_type="t" * 101), TYPE_MSG),
    ("date month 13", dict(end_date="2026-13-01"), DATE_MSG),
    ("date us format", dict(end_date="12/19/2026"), DATE_MSG),
    ("days 0", dict(days=0), DAYS_MSG),
    ("days 3651", dict(days=3651), DAYS_MSG),
    ("days abc", dict(days="abc"), DAYS_MSG),
    ("days 1.5", dict(days="1.5"), DAYS_MSG),
    ("no file", dict(file=None), FILE_MSG),
    ("txt", dict(file=("r.txt", b"x")), EXT_MSG),
    ("xls", dict(file=("r.xls", b"x")), EXT_MSG),
    ("no extension", dict(file=("reviews", b"x")), EXT_MSG),
])
def test_ac10_field_validation(make, label, kwargs, msg):
    c, calls = make()
    r = submit(c, **kwargs)
    assert_error(r, 400, msg)
    assert n_reports(c) == 0
    assert calls == []


def test_ac10_empty_filename_is_choose_file(make):
    c, _ = make()
    r = submit(c, file=("", csv_bytes()))
    assert_error(r, 400, FILE_MSG)
    assert n_reports(c) == 0


def test_ac10_validation_order(make):
    c, _ = make()
    # name error wins over everything else
    assert_error(submit(c, name=" ", restaurant_type="t" * 101, end_date="bad", days=0,
                        file=("r.txt", b"x")), 400, NAME_MSG)
    # type before date
    assert_error(submit(c, restaurant_type="t" * 101, end_date="bad", days=0,
                        file=("r.txt", b"x")), 400, TYPE_MSG)
    # date before days
    assert_error(submit(c, end_date="bad", days=0, file=("r.txt", b"x")), 400, DATE_MSG)
    # days before file
    assert_error(submit(c, days=0, file=None), 400, DAYS_MSG)
    # missing file before extension is moot; extension before size
    big = b"x" * 5_242_881
    assert_error(submit(c, file=("r.txt", big)), 400, EXT_MSG)
    assert n_reports(c) == 0


def test_ac10_validation_precedes_busy(make):
    ext = BlockingExtractor()
    c, _ = make(ext, inline=False)
    try:
        o = submit(c, end_date="2026-12-19").json()
        assert_error(submit(c, name=" "), 400, NAME_MSG)
        assert_error(submit(c, file=("r.txt", b"x")), 400, EXT_MSG)
    finally:
        ext.release.set()
    wait_for(c, o["id"])


# ================================================================ AC-11
def _sized_csv(size):
    prefix = b"date,rating,text\n2026-12-10,5,"
    suffix = b"\n"
    data = prefix + b"a" * (size - len(prefix) - len(suffix)) + suffix
    assert len(data) == size
    return data


def test_ac11_exact_limit_passes_size_check(make):
    c, _ = make()
    r = submit(c, file=("big.csv", _sized_csv(5_242_880)), end_date="2026-12-19")
    assert not (r.status_code == 400 and r.json()["error"] == SIZE_MSG)
    assert r.status_code in (202, 400)


def test_ac11_one_over_limit_rejected(make):
    c, calls = make()
    r = submit(c, file=("big.csv", _sized_csv(5_242_881)), end_date="2026-12-19")
    assert_error(r, 400, SIZE_MSG)
    assert n_reports(c) == 0
    assert calls == []


def test_ac11_just_under_limit_passes_size_check(make):
    c, _ = make()
    r = submit(c, file=("big.csv", _sized_csv(5_242_879)), end_date="2026-12-19")
    assert not (r.status_code == 400 and r.json()["error"] == SIZE_MSG)


# ================================================================ AC-12
def test_ac12_undetectable_headers(make):
    c, calls = make()
    r = submit(c, file=("x.csv", csv_bytes("foo,bar,baz\n1,2,3\n")))
    assert r.status_code == 400
    assert r.json()["error"].startswith("Couldn't find the rating column")
    assert n_reports(c) == 0
    assert calls == []


def test_ac12_every_row_invalid(make):
    text = "date,rating,text\n2026-12-10,zzz,a\n2026-12-11,nope,b\n"
    c, calls = make()
    r = submit(c, file=("x.csv", csv_bytes(text)))
    assert_error(r, 400, EMPTY_MSG)
    assert n_reports(c) == 0
    assert calls == []


def test_ac12_header_only_csv(make):
    c, _ = make()
    r = submit(c, file=("x.csv", csv_bytes("date,rating,text\n")))
    assert r.status_code == 400
    assert "No reviews found" in r.json()["error"]
    assert n_reports(c) == 0


def test_ac12_invalid_json_file(make):
    c, _ = make()
    r = submit(c, file=("x.json", b"{not json"))
    assert r.status_code == 400
    assert "Invalid JSON" in r.json()["error"]
    assert n_reports(c) == 0


def test_ac12_invalid_xlsx_file(make):
    c, _ = make()
    r = submit(c, file=("x.xlsx", b"this is not excel"))
    assert r.status_code == 400
    assert "Invalid Excel file" in r.json()["error"]
    assert n_reports(c) == 0


# ================================================================ AC-13
def test_ac13_busy(make):
    ext = BlockingExtractor()
    c, calls = make(ext, inline=False)
    try:
        o = submit(c, name="First", end_date="2026-12-19").json()
        assert o["status"] == "running"
        r = submit(c, name="Second", end_date="2026-12-19")
        assert_error(r, 409, BUSY_MSG)
        assert n_reports(c) == 1
        assert len(calls) == 1  # factory not called for the rejected POST
        # busy wins over conversion errors
        assert_error(submit(c, file=("x.csv", csv_bytes("foo,bar\n1,2\n"))), 409, BUSY_MSG)
        assert n_reports(c) == 1
    finally:
        ext.release.set()
    assert wait_for(c, o["id"])["status"] == "done"
    r = submit(c, name="Third", end_date="2026-12-19")
    assert r.status_code == 202
    wait_for(c, r.json()["id"])
    assert n_reports(c) == 2


def test_ac13_not_busy_after_failure(make):
    c, _ = make(RaisingExtractor(RuntimeError("boom")))
    assert submit(c, end_date="2026-12-19").json()["status"] == "failed"
    assert submit(c, end_date="2026-12-19").status_code == 202


# ================================================================ AC-14
def test_ac14_missing_key_from_factory(make):
    def factory():
        raise MissingAPIKeyError("no key")

    c, _ = make(factory=factory)
    r = submit(c, end_date="2026-12-19")
    assert_error(r, 503, KEY_MSG)
    assert n_reports(c) == 0


def test_ac14_default_factory_without_env_key(db, monkeypatch):
    c = login_as_owner(create_app(db, run_jobs_inline=True), db, monkeypatch)
    r = submit(c, end_date="2026-12-19")
    assert_error(r, 503, KEY_MSG)
    assert n_reports(c) == 0


def test_ac14_factory_called_once_per_accepted_post(make):
    c, calls = make()
    submit(c, end_date="2026-12-19")
    assert len(calls) == 1
    submit(c, end_date="2026-12-19")
    assert len(calls) == 2
    submit(c, name=" ")
    assert len(calls) == 2


# ================================================================ AC-15
def test_ac15_extraction_error(make):
    c, _ = make(RaisingExtractor(ExtractionError("model reply cut off")))
    r = submit(c, end_date="2026-12-19")
    assert r.status_code == 202
    o = r.json()
    assert o["status"] == "failed"
    assert o["error"] == "model reply cut off"
    assert o["finished_at"] is not None
    assert o["review_count"] == 3
    assert_error(c.get(f"/api/reports/{o['id']}/html"), 409, "Report is not ready.")
    assert c.get(f"/api/reports/{o['id']}").json() == o


def test_ac15_runtime_error(make):
    c, _ = make(RaisingExtractor(RuntimeError("secret internals")))
    o = submit(c, end_date="2026-12-19").json()
    assert o["status"] == "failed"
    assert o["error"] == UNEXPECTED_MSG
    assert "secret" not in json.dumps(o)


def test_ac15_input_error_message(make):
    c, _ = make(RaisingExtractor(InputError("bad input thing")))
    o = submit(c, end_date="2026-12-19").json()
    assert o["status"] == "failed" and o["error"] == "bad input thing"


def test_ac15_planner_extraction_error(make):
    c, _ = make(RaisingPlanner())
    o = submit(c, end_date="2026-12-19").json()
    assert o["status"] == "failed" and o["error"] == "planner cut off"


def test_ac15_failure_in_background_mode(make):
    c, _ = make(RaisingExtractor(ExtractionError("model reply cut off")), inline=False)
    o = submit(c, end_date="2026-12-19").json()
    final = wait_for(c, o["id"])
    assert final["status"] == "failed"
    assert final["error"] == "model reply cut off"


# ================================================================ AC-16
def test_ac16_unknown_id(make):
    c, _ = make()
    assert_error(c.get("/api/reports/999"), 404, "Report not found.")
    assert_error(c.get("/api/reports/999/html"), 404, "Report not found.")


def test_ac16_non_integer_id(make):
    c, _ = make()
    assert c.get("/api/reports/abc").status_code in (400, 404)
    assert c.get("/api/reports/abc/html").status_code in (400, 404)
    assert "error" in c.get("/api/reports/abc").json()


# ================================================================ AC-17
def test_ac17_missing_body_is_400_not_422(make):
    c, _ = make()
    r = c.post("/api/reports")
    assert r.status_code == 400
    assert isinstance(r.json()["error"], str) and r.json()["error"]
    assert n_reports(c) == 0


def test_ac17_json_body_is_400(make):
    c, _ = make()
    r = c.post("/api/reports", json={"restaurant_name": "x"})
    assert r.status_code == 400
    assert isinstance(r.json()["error"], str)


def test_ac17_file_as_plain_field_is_400(make):
    c, _ = make()
    r = c.post("/api/reports", files=[("restaurant_name", (None, "X")), ("file", (None, "text"))])
    assert r.status_code == 400
    assert isinstance(r.json()["error"], str)
    assert n_reports(c) == 0


def test_ac17_days_given_twice_never_422(make):
    c, _ = make()
    r = c.post("/api/reports", files=[
        ("restaurant_name", (None, "X")), ("days", (None, "5")), ("days", (None, "6")),
        ("file", ("r.csv", csv_bytes(), "text/csv"))])
    assert r.status_code != 422
    assert r.status_code in (202, 400)


# ================================================================ AC-18
def test_ac18_uploads_not_kept(tmp_path, monkeypatch, make):
    tmp_dir = tmp_path / "tmpdir"
    tmp_dir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_dir))
    ext = BlockingExtractor()
    c, _ = make(ext, inline=True)
    ext.release.set()
    # success
    assert submit(c, end_date="2026-12-19").status_code == 202
    assert list(tmp_dir.iterdir()) == []
    # conversion error
    assert submit(c, file=("x.csv", csv_bytes("foo,bar\n1,2\n"))).status_code == 400
    assert list(tmp_dir.iterdir()) == []
    # all-rows-invalid
    assert submit(c, file=("x.csv", csv_bytes("date,rating,text\n2026-12-10,zz,a\n"))).status_code == 400
    assert list(tmp_dir.iterdir()) == []
    # validation error
    assert submit(c, file=("x.txt", b"x")).status_code == 400
    assert list(tmp_dir.iterdir()) == []


def test_ac18_busy_rejected_upload_leaves_nothing(tmp_path, monkeypatch, make):
    tmp_dir = tmp_path / "tmpdir"
    tmp_dir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_dir))
    ext = BlockingExtractor()
    c, _ = make(ext, inline=False)
    try:
        o = submit(c, end_date="2026-12-19").json()
        assert submit(c, end_date="2026-12-19").status_code == 409
        assert list(tmp_dir.iterdir()) == []
    finally:
        ext.release.set()
    wait_for(c, o["id"])
    assert list(tmp_dir.iterdir()) == []


def test_ac18_failed_job_leaves_nothing(tmp_path, monkeypatch, make):
    tmp_dir = tmp_path / "tmpdir"
    tmp_dir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_dir))
    c, _ = make(RaisingExtractor(RuntimeError("x")))
    assert submit(c, end_date="2026-12-19").json()["status"] == "failed"
    assert list(tmp_dir.iterdir()) == []


def test_ac18_uses_tempfile_gettempdir_per_request(tmp_path, monkeypatch, make):
    """The tempdir is evaluated per request: switching it between requests is honoured."""
    d1 = tmp_path / "t1"
    d2 = tmp_path / "t2"
    d1.mkdir()
    d2.mkdir()

    c, _ = make()
    monkeypatch.setattr(tempfile, "tempdir", str(d1))
    assert submit(c, end_date="2026-12-19").status_code == 202
    monkeypatch.setattr(tempfile, "tempdir", str(d2))
    assert submit(c, end_date="2026-12-19").status_code == 202
    assert list(d1.iterdir()) == [] and list(d2.iterdir()) == []


# ================================================================ AC-19
def test_ac19_name_100_accepted_101_rejected(make):
    c, _ = make()
    r = submit(c, name="a" * 100, end_date="2026-12-19")
    assert r.status_code == 202 and r.json()["restaurant_name"] == "a" * 100
    assert_error(submit(c, name="a" * 101), 400, NAME_MSG)
    assert n_reports(c) == 1


def test_ac19_name_trimmed_and_boundary_after_strip(make):
    c, _ = make()
    r = submit(c, name="   Harbor Lane  ", end_date="2026-12-19")
    assert r.json()["restaurant_name"] == "Harbor Lane"
    # 100 chars plus spaces is fine since stripping happens first
    r = submit(c, name="  " + "b" * 100 + "  ", end_date="2026-12-19")
    assert r.status_code == 202 and r.json()["restaurant_name"] == "b" * 100


def test_ac19_unicode_name(make):
    c, _ = make()
    o = submit(c, name="장안설렁탕", end_date="2026-12-19").json()
    assert o["restaurant_name"] == "장안설렁탕"
    assert "장안설렁탕" in c.get(f"/api/reports/{o['id']}/html").text
    assert c.get("/api/reports").json()[0]["restaurant_name"] == "장안설렁탕"


def test_ac19_type_100_accepted(make):
    c, _ = make()
    r = submit(c, restaurant_type="t" * 100, end_date="2026-12-19")
    assert r.status_code == 202 and r.json()["restaurant_type"] == "t" * 100


# ================================================================ AC-20
@pytest.mark.parametrize("days", [1, 2, 3649, 3650])
def test_ac20_days_accepted(make, days):
    c, _ = make()
    r = submit(c, days=days, end_date="2026-12-19")
    assert r.status_code == 202 and r.json()["days"] == days and r.json()["status"] == "done"


@pytest.mark.parametrize("days", [0, -1, 3651])
def test_ac20_days_rejected(make, days):
    c, _ = make()
    assert_error(submit(c, days=days), 400, DAYS_MSG)
    assert n_reports(c) == 0


# ================================================================ AC-21
def test_ac21_uppercase_extension(make):
    data = xlsx_bytes([["date", "rating", "text"], ["2026-12-10", 5, "a"]])
    c, _ = make()
    r = submit(c, file=("REVIEWS.XLSX", data), end_date="2026-12-19")
    assert r.status_code == 202
    assert r.json()["status"] == "done" and r.json()["file_name"] == "REVIEWS.XLSX"


def test_ac21_uppercase_csv(make):
    c, _ = make()
    assert submit(c, file=("R.CSV", None), end_date="2026-12-19").status_code == 202


# ================================================================ AC-22
@pytest.mark.parametrize("rtype", ["", "   "])
def test_ac22_empty_type_is_null_and_not_sent(make, rtype):
    ext = PlanningExtractor()
    c, _ = make(ext)
    o = submit(c, restaurant_type=rtype, end_date="2026-12-19").json()
    assert o["restaurant_type"] is None
    assert o["status"] == "done"
    assert len(ext.plan_calls) == 1
    assert ext.plan_calls[0][1] is None


def test_ac22_absent_type_is_null(make):
    c, _ = make()
    assert submit(c, end_date="2026-12-19").json()["restaurant_type"] is None


# ================================================================ main()
def test_contract_main_binds_localhost_and_creates_db_dir(tmp_path, monkeypatch):
    """FRAGILE: assumes main() calls uvicorn.run(...) through the uvicorn module attribute."""
    import uvicorn
    from review_insights.web import main

    captured = {}

    def fake_run(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs

    monkeypatch.setattr(uvicorn, "run", fake_run)
    dbp = tmp_path / "sub" / "dir" / "app.db"
    rc = main(["--db", str(dbp), "--port", "8123", "--frontend", str(tmp_path / "nofe")])
    assert rc == 0
    assert dbp.parent.is_dir()
    assert captured["kwargs"].get("host") == "127.0.0.1"
    assert captured["kwargs"].get("port") == 8123
