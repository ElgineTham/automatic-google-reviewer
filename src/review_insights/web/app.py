"""FastAPI app for the report web UI (milestone 1: file upload -> report)."""
from __future__ import annotations

import argparse
import datetime
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.datastructures import UploadFile

from . import accounts
from ..convert import convert_file
from ..errors import ExtractionError, InputError, MissingAPIKeyError, NO_API_KEY_MESSAGE
from ..extractor import REPLY_TONES, ClaudeExtractor
from ..render import render_html
from ..report import build_report

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 5_242_880
ALLOWED_EXTENSIONS = (".csv", ".json", ".jsonl", ".ndjson", ".xlsx")
BUSY_MESSAGE = "A report is already being generated. Try again when it finishes."
NOT_FOUND_MESSAGE = "Report not found."
RESTART_MESSAGE = "Interrupted by server restart."
UNEXPECTED_MESSAGE = "Unexpected error while generating the report."
OWNER_NOT_FOUND_MESSAGE = "Owner not found."
LIMIT_MESSAGE = "Enter a whole number from 1 to 100."
SIGNUP_LIMIT_MESSAGE = "Too many sign-up requests right now. Try again later."
MAX_SIGNUPS_PER_HOUR = 20
MAX_PENDING_OWNERS = 50
SEATTLE = ZoneInfo("America/Los_Angeles")  # report months are Seattle calendar months
UNDO_SECONDS = 600
ATTENTION_SECONDS = 1_209_600  # 14 days
LATEST_REPORTS = 7

_CLAUDE_FAILED = "Claude request failed:"
# What the start of a stored error says went wrong.
_REASONS = (
    ("cut_off", "Claude's reply was cut off"),
    ("garbled", "LLM reply"),
    ("garbled", "extractor returned"),
    ("refused", "Claude refused"),
)
# For a failed request, what the rest of the message contains; checked in this order.
_REQUEST_REASONS = (
    ("credit", ("credit balance", "billing_error")),
    ("key", ("authentication_error", "permission_error")),
    ("busy", ("rate_limit_error", "overloaded_error")),
)

# A report as the dashboard reads it. The join leaves out reports made before accounts existed.
_DASHBOARD_REPORT = (
    "SELECT r.id, u.role AS account, r.owner_id, "
    "CASE WHEN u.role='owner' THEN u.business_name END AS business_name, u.email, r.status, "
    "CASE WHEN r.status='failed' THEN r.error END AS error, r.handled_at, r.review_count, "
    "r.created_at, r.finished_at, c.nanousd AS cost_nanousd "
    "FROM reports r JOIN users u ON u.id = r.owner_id "
    "LEFT JOIN ai_costs c ON c.report_id = r.id AND c.kind = 'report' "
)
_NEWEST_FIRST = " ORDER BY r.created_at DESC, r.id DESC"

MAX_STEP = 999
# A report runs its own script, but cut off from the app's origin, login and data.
REPORT_HEADERS = {
    "Content-Security-Policy": "sandbox allow-scripts",
    "X-Content-Type-Options": "nosniff",
}

_COLUMNS = (
    "id, restaurant_name, restaurant_type, file_name, end_date, days, status, error, "
    "review_count, skipped_count, created_at, finished_at"
)

class _ApiError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message


def _month(ts: float) -> tuple[str, str, datetime.date]:
    """The Seattle month holding `ts`: its start and end as stored UTC text, and next month's 1st."""
    local = datetime.datetime.fromtimestamp(ts, SEATTLE)
    start = datetime.datetime(local.year, local.month, 1, tzinfo=SEATTLE)
    end = (start + datetime.timedelta(days=32)).replace(day=1)
    return accounts.fmt_time(start.timestamp()), accounts.fmt_time(end.timestamp()), end.date()


def _reason(error: str | None) -> str:
    """A short code for why a report failed, from the start of its stored error."""
    error = error or ""
    for reason, start in _REASONS:
        if error.startswith(start):
            return reason
    if error.startswith(_CLAUDE_FAILED):
        detail = error[len(_CLAUDE_FAILED):].lower()
        for reason, words in _REQUEST_REASONS:
            if any(word in detail for word in words):
                return reason
        return "connection"
    return "restart" if error.startswith(RESTART_MESSAGE) else "other"


def _dashboard_report(row: sqlite3.Row, month_start: str, month_end: str) -> dict:
    report = {key: row[key] for key in ("id", "account", "owner_id", "business_name", "email",
                                        "status", "error")}
    day = None
    if month_start <= row["created_at"] < month_end:
        created = datetime.datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
        day = created.astimezone(SEATTLE).day
    report.update(
        reason=_reason(row["error"]) if row["status"] == "failed" else None,
        handled=row["handled_at"] is not None,
        review_count=row["review_count"], created_at=row["created_at"],
        finished_at=row["finished_at"], day=day, cost_nanousd=row["cost_nanousd"],
    )
    return report


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _row_to_report(row: sqlite3.Row) -> dict:
    return {key: row[key] for key in row.keys()}


class _Store:
    """SQLite access; a fresh connection per call keeps it thread-safe."""

    def __init__(self, path, clock):
        self.path = str(path)
        self.clock = clock
        accounts.init_schema(path)
        with self._conn() as conn:
            conn.execute(
                "UPDATE reports SET status='failed', error=?, finished_at=? WHERE status='running'",
                (RESTART_MESSAGE, self._now()),
            )

    def _now(self) -> str:
        return accounts.fmt_time(self.clock())

    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        return _Closing(conn)

    def insert(self, owner_id: int, **f) -> int | None:
        """Add a running report. None, adding nothing, if the account is not approved (any more)."""
        with self._conn() as conn:
            # One statement, so an admin's undo cannot land between the check and the insert.
            cur = conn.execute(
                "INSERT INTO reports (restaurant_name, restaurant_type, file_name, end_date, days, "
                "status, error, review_count, skipped_count, created_at, finished_at, owner_id) "
                "SELECT ?, ?, ?, ?, ?, 'running', NULL, ?, ?, ?, NULL, id "
                "FROM users WHERE id=? AND status='approved'",
                (f["restaurant_name"], f["restaurant_type"], f["file_name"], f["end_date"],
                 f["days"], f["review_count"], f["skipped_count"], self._now(), owner_id),
            )
            return cur.lastrowid if cur.rowcount else None

    def finish(self, report_id: int, status: str, error: str | None, html: str | None) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE reports SET status=?, error=?, html=?, finished_at=? WHERE id=?",
                (status, error, html, self._now(), report_id),
            )

    def finish_done(self, report_id: int, html: str, negatives) -> None:
        """Mark a report done and save its in-period negative reviews in one transaction."""
        with self._conn() as conn:
            conn.execute(
                "UPDATE reports SET status='done', error=NULL, html=?, finished_at=?, "
                "reviews_saved=1 WHERE id=?",
                (html, self._now(), report_id),
            )
            conn.executemany(
                "INSERT INTO saved_reviews (report_id, date, rating, text) VALUES (?, ?, ?, ?)",
                [(report_id, r.date.isoformat(), r.rating, r.text) for r in negatives],
            )

    def get(self, report_id: int, owner_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM reports WHERE id=? AND owner_id=?", (report_id, owner_id)
            ).fetchone()
        return _row_to_report(row) if row else None

    def list(self, owner_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM reports WHERE owner_id=? ORDER BY id DESC", (owner_id,)
            ).fetchall()
        return [_row_to_report(r) for r in rows]

    def html(self, report_id: int, owner_id: int):
        with self._conn() as conn:
            return conn.execute(
                "SELECT status, html FROM reports WHERE id=? AND owner_id=?", (report_id, owner_id)
            ).fetchone()

    def steps(self, report_id: int) -> list[int]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT step FROM report_steps WHERE report_id=? ORDER BY step", (report_id,)
            ).fetchall()
        return [r["step"] for r in rows]

    def replace_steps(self, report_id: int, steps: list[int]) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM report_steps WHERE report_id=?", (report_id,))
            conn.executemany(
                "INSERT INTO report_steps (report_id, step) VALUES (?, ?)",
                [(report_id, step) for step in steps],
            )


class _Closing:
    """sqlite3 connection context manager that commits and closes."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            self.conn.close()
        return False


def _validate(form) -> dict:
    """Field validation (check 1). Raises _ApiError(400)."""
    name = form.get("restaurant_name")
    name = name.strip() if isinstance(name, str) else ""
    if not 1 <= len(name) <= 100:
        raise _ApiError(400, "Enter the restaurant name (1-100 characters).")

    rtype = form.get("restaurant_type")
    rtype = rtype.strip() if isinstance(rtype, str) else ""
    if len(rtype) > 100:
        raise _ApiError(400, "Restaurant type must be at most 100 characters.")
    rtype = rtype or None

    bad_date = _ApiError(400, "end_date must be a date in YYYY-MM-DD format.")
    raw_dates = form.getlist("end_date")
    if not raw_dates:
        end_date = datetime.date.today()
    else:
        raw = raw_dates[0] if len(raw_dates) == 1 else None
        if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw.strip()):
            raise bad_date
        try:
            end_date = datetime.date.fromisoformat(raw.strip())
        except ValueError:
            raise bad_date from None

    bad_days = _ApiError(400, "days must be an integer from 1 to 3650.")
    raw_days = form.getlist("days")
    if not raw_days:
        days = 30
    else:
        raw = raw_days[0] if len(raw_days) == 1 else None
        if not isinstance(raw, str) or not re.fullmatch(r"[+-]?\d+", raw.strip()):
            raise bad_days
        days = int(raw.strip())
        if not 1 <= days <= 3650:
            raise bad_days

    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not upload.filename:
        raise _ApiError(400, "Choose a review file.")
    ext = os.path.splitext(upload.filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise _ApiError(400, "Unsupported file type. Use .csv, .json, .jsonl, .ndjson or .xlsx.")
    data = upload.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise _ApiError(400, "File too large (max 5 MB).")

    return {
        "restaurant_name": name, "restaurant_type": rtype, "end_date": end_date, "days": days,
        "file_name": upload.filename, "ext": ext, "data": data,
    }


def _convert(data: bytes, ext: str):
    """Conversion (check 3). The temp file is always deleted."""
    fd, path = tempfile.mkstemp(suffix=ext, dir=tempfile.gettempdir())
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        try:
            result = convert_file(path)
        except InputError as exc:
            raise _ApiError(400, str(exc)) from None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if not result.reviews:
        raise _ApiError(400, "No reviews could be converted from this file.")
    return result


def create_app(db_path, *, extractor_factory=None, run_jobs_inline: bool = False,
               frontend_dir=None, now=None,
               secure_cookies: bool = False) -> FastAPI:
    clock = now or time.time
    store = _Store(db_path, clock)
    factory = extractor_factory or (lambda: ClaudeExtractor())
    state_lock = threading.Lock()
    state = {"busy": False}

    app = FastAPI(title="Review Insights", docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError):
        return _error(400, "Invalid request.")

    @app.exception_handler(StarletteHTTPException)
    async def _http_handler(request: Request, exc: StarletteHTTPException):
        message = "Not found." if exc.status_code == 404 else str(exc.detail)
        return _error(exc.status_code, message)

    @app.exception_handler(_ApiError)
    async def _api_error_handler(request: Request, exc: _ApiError):
        return _error(exc.status, exc.message)

    def release() -> None:
        with state_lock:
            state["busy"] = False

    def save_cost(extractor, kind: str, user_id: int | None = None,
                  report_id: int | None = None) -> None:
        """Keep what a report or draft attempt cost. It never makes either one fail.

        A report's row takes its owner and time from the report; a draft's is timed now.
        """
        try:
            if not hasattr(extractor, "cost_nanousd"):
                return
            cost = extractor.cost_nanousd
            with store._conn() as conn:
                if kind == "report":
                    conn.execute(
                        "INSERT INTO ai_costs (user_id, report_id, kind, nanousd, created_at) "
                        "SELECT owner_id, id, 'report', ?, created_at FROM reports WHERE id=?",
                        (cost, report_id))
                else:
                    conn.execute(
                        "INSERT INTO ai_costs (user_id, report_id, kind, nanousd, created_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (user_id, report_id, kind, cost, accounts.fmt_time(clock())))
        except Exception:
            logger.exception("Could not save the cost of a %s", kind)

    def run_job(report_id, reviews, extractor, end_date, days, name, rtype) -> None:
        try:
            failure = None
            try:
                planner = extractor if callable(getattr(extractor, "plan", None)) else None
                report = build_report(
                    reviews, extractor, end_date=end_date, days=days, restaurant_name=name,
                    planner=planner, restaurant_type=rtype,
                )
                html = render_html(report)
                start = end_date - datetime.timedelta(days=days - 1)
                negatives = [r for r in reviews if start <= r.date <= end_date and r.rating <= 2
                             and r.text.strip()]  # star-only reviews are never saved
                negatives.sort(key=lambda r: r.date, reverse=True)  # stable: ties keep file order
            except (ExtractionError, InputError) as exc:
                failure = str(exc)
            except Exception:
                failure = UNEXPECTED_MESSAGE
            # Before the report is marked finished, so a finished report already has its cost.
            save_cost(extractor, "report", report_id=report_id)
            if failure is None:
                try:
                    store.finish_done(report_id, html, negatives)
                except Exception:
                    failure = UNEXPECTED_MESSAGE
            if failure is not None:
                store.finish(report_id, "failed", failure, None)
        finally:
            release()

    def usage(user) -> dict:
        start, end, resets_on = _month(clock())
        conn = db()
        try:
            used = conn.execute(
                "SELECT COUNT(*) FROM reports WHERE owner_id=? AND status IN ('done', 'running') "
                "AND created_at >= ? AND created_at < ?", (user["id"], start, end)).fetchone()[0]
            limit = None
            if user["role"] == "owner":
                limit = conn.execute("SELECT report_limit FROM users WHERE id=?",
                                     (user["id"],)).fetchone()[0]
        finally:
            conn.close()
        return {"used": used, "limit": limit,
                "remaining": None if limit is None else max(limit - used, 0),
                "resets_on": resets_on.isoformat()}

    def check_limit(user) -> None:
        """Raises _ApiError(429) for an owner with no reports left this month."""
        current = usage(user)
        if current["remaining"] != 0:
            return
        limit = current["limit"]
        reset = datetime.date.fromisoformat(current["resets_on"])
        month = reset - datetime.timedelta(days=1)
        reports = "your 1 report" if limit == 1 else f"all {limit} reports"
        raise _ApiError(429, f"You've used {reports} for {month:%B}. "
                             f"You can make more on {reset:%B} {reset.day}.")

    def handle_post(form, user) -> JSONResponse:
        owner_id = user["id"]
        fields = _validate(form)
        check_limit(user)
        with state_lock:
            if state["busy"]:
                raise _ApiError(409, BUSY_MESSAGE)
            state["busy"] = True
        started = False
        try:
            # Again while holding the slot: another report may have finished since the check above.
            check_limit(user)
            result = _convert(fields["data"], fields["ext"])
            try:
                extractor = factory()
            except MissingAPIKeyError:
                raise _ApiError(503, NO_API_KEY_MESSAGE) from None
            report_id = store.insert(
                owner_id, restaurant_name=fields["restaurant_name"], restaurant_type=fields["restaurant_type"],
                file_name=fields["file_name"], end_date=fields["end_date"].isoformat(),
                days=fields["days"], review_count=len(result.reviews),
                skipped_count=len(result.skipped),
            )
            if report_id is None:  # the approval was undone while this upload was on its way
                return not_logged_in()
            args = (report_id, result.reviews, extractor, fields["end_date"], fields["days"],
                    fields["restaurant_name"], fields["restaurant_type"])
            started = True
            if run_jobs_inline:
                run_job(*args)
            else:
                try:
                    threading.Thread(target=run_job, args=args, daemon=True).start()
                except Exception:
                    save_cost(extractor, "report", report_id=report_id)
                    store.finish(report_id, "failed", UNEXPECTED_MESSAGE, None)
                    release()
        finally:
            if not started:
                release()
        return JSONResponse(store.get(report_id, owner_id), status_code=202)

    SESSION_COOKIE = "session"
    failures: dict[str, list[float]] = {}
    failures_lock = threading.Lock()
    not_logged_in = lambda: _error(401, "Not logged in.")  # noqa: E731

    def db():
        return accounts.connect(db_path)

    def session_user(request: Request):
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        conn = db()
        try:
            row = conn.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token_hash=? AND s.created_at > ? AND u.status='approved'",
                (accounts.token_hash(token), clock() - accounts.SESSION_SECONDS),
            ).fetchone()
            return row
        finally:
            conn.close()

    async def json_body(request: Request) -> dict:
        try:
            body = await request.json()
        except Exception:
            raise _ApiError(400, "Invalid request.") from None
        if not isinstance(body, dict):
            raise _ApiError(400, "Invalid request.")
        return body

    def parse_id(raw: str) -> int | None:
        if not re.fullmatch(r"[0-9]+", raw):
            return None
        value = int(raw)
        return value if value <= 2**63 - 1 else None

    def check_signup_limit(conn) -> None:
        """Raises _ApiError(429) after too many sign-ups this hour or too many still pending."""
        recent, pending = conn.execute(
            "SELECT COUNT(CASE WHEN created_at > ? THEN 1 END), "
            "COUNT(CASE WHEN status='pending' THEN 1 END) FROM users WHERE role='owner'",
            (clock() - 3600,)).fetchone()
        if recent >= MAX_SIGNUPS_PER_HOUR or pending >= MAX_PENDING_OWNERS:
            raise _ApiError(429, SIGNUP_LIMIT_MESSAGE)

    def do_signup(body: dict) -> JSONResponse:
        email = accounts.normalize_email(body.get("email"))
        if not accounts.email_valid(email):
            raise _ApiError(400, accounts.EMAIL_MESSAGE)
        password = body.get("password")
        if not accounts.password_valid(password):
            raise _ApiError(400, accounts.PASSWORD_MESSAGE)
        name = body.get("business_name")
        name = name.strip() if isinstance(name, str) else ""
        if not 1 <= len(name) <= 100:
            raise _ApiError(400, accounts.BUSINESS_NAME_MESSAGE)
        address = body.get("business_address")
        address = address.strip() if isinstance(address, str) else ""
        if not 1 <= len(address) <= 200:
            raise _ApiError(400, accounts.BUSINESS_ADDRESS_MESSAGE)
        conn = db()
        try:
            check_signup_limit(conn)  # before hashing, so a refused request costs nothing
        finally:
            conn.close()
        pw_hash = accounts.hash_password(password)
        conn = db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            check_signup_limit(conn)  # again with the write lock: simultaneous requests can't pass it
            row = accounts.get_user_by_email(conn, email)
            if row is None:
                conn.execute(
                    "INSERT INTO users (email, password_hash, role, status, business_name, "
                    "business_address, created_at) VALUES (?, ?, 'owner', 'pending', ?, ?, ?)",
                    (email, pw_hash, name, address, clock()),
                )
            elif row["role"] == "owner" and row["status"] == "rejected":
                conn.execute(
                    "UPDATE users SET password_hash=?, business_name=?, business_address=?, "
                    "status='pending', reason=NULL, decided_at=NULL, created_at=? WHERE id=?",
                    (pw_hash, name, address, clock(), row["id"]),
                )
            else:
                conn.rollback()
                raise _ApiError(409, accounts.EXISTS_MESSAGE)
            conn.commit()
        finally:
            conn.close()
        return JSONResponse({"status": "pending"}, status_code=201)

    def do_login(body: dict) -> JSONResponse:
        email = accounts.normalize_email(body.get("email"))
        password = body.get("password")
        if not isinstance(password, str):
            raise _ApiError(400, "Invalid request.")
        if not isinstance(body.get("email"), str):
            raise _ApiError(400, "Invalid request.")
        t = clock()
        with failures_lock:
            recent = [x for x in failures.get(email, []) if t - x < 900]
            if recent:
                failures[email] = recent
            else:
                failures.pop(email, None)
            if len(recent) >= 5:
                raise _ApiError(429, "Too many login attempts. Try again in 15 minutes.")
        conn = db()
        try:
            row = accounts.get_user_by_email(conn, email)
            if row is None:
                accounts.burn_hash(password)
                ok = False
            else:
                ok = accounts.verify_password(password, row["password_hash"])
            if not ok:
                with failures_lock:
                    failures.setdefault(email, []).append(t)
                raise _ApiError(401, "Wrong email or password.")
            with failures_lock:
                failures.pop(email, None)
            if row["status"] == "pending":
                return JSONResponse(
                    {"error": "Your request is still waiting for approval.", "status": "pending"},
                    status_code=403)
            if row["status"] == "rejected":
                return JSONResponse(
                    {"error": "Your request was not approved.", "status": "rejected",
                     "reason": row["reason"]}, status_code=403)
            token = accounts.new_token()
            conn.execute("INSERT INTO sessions (token_hash, user_id, created_at) VALUES (?, ?, ?)",
                         (accounts.token_hash(token), row["id"], t))
            conn.commit()
            response = JSONResponse(accounts.user_object(row))
            cookie = (f"{SESSION_COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/; "
                      f"Max-Age={accounts.SESSION_SECONDS}")
            response.headers.append("set-cookie", cookie + ("; Secure" if secure_cookies else ""))
            return response
        finally:
            conn.close()

    def do_logout(request: Request):
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            conn = db()
            try:
                conn.execute("DELETE FROM sessions WHERE token_hash=?", (accounts.token_hash(token),))
                conn.commit()
            finally:
                conn.close()

    def requests_list(status: str) -> list[dict]:
        conn = db()
        try:
            sql = "SELECT * FROM users WHERE role='owner'"
            params: tuple = ()
            if status != "all":
                sql += " AND status=?"
                params = (status,)
            sql += " ORDER BY created_at ASC, id ASC"
            return [accounts.request_object(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def owners_list(owner_id: int | None = None) -> list[dict]:
        """Every owner, or just `owner_id`, with report counts from one grouped query."""
        month_start, month_end, _ = _month(clock())
        only = "" if owner_id is None else " AND u.id = ?"
        conn = db()
        try:
            rows = conn.execute(
                "SELECT u.*, "
                "COUNT(CASE WHEN r.status='done' THEN 1 END) AS report_count, "
                "MAX(CASE WHEN r.status='done' THEN r.created_at END) AS last_report_at, "
                "COUNT(CASE WHEN r.created_at >= ? AND r.created_at < ? THEN 1 END) AS month_count "
                "FROM users u LEFT JOIN reports r "
                "ON r.owner_id = u.id AND r.status IN ('done', 'running') "
                f"WHERE u.role='owner'{only} GROUP BY u.id ORDER BY u.created_at DESC, u.id DESC",
                (month_start, month_end) + (() if owner_id is None else (owner_id,)),
            ).fetchall()
        finally:
            conn.close()
        owners = []
        for row in rows:
            owner = accounts.request_object(row)
            del owner["decided_at"]
            owner.update(report_count=row["report_count"], last_report_at=row["last_report_at"],
                         month_count=row["month_count"], report_limit=row["report_limit"])
            owners.append(owner)
        return owners

    def dashboard() -> dict:
        """Everything on the admin dashboard, all read from one snapshot."""
        now = clock()
        month_start, month_end, resets_on = _month(now)
        last_day = resets_on - datetime.timedelta(days=1)
        month = (month_start, month_end)
        conn = db()
        try:
            # One read transaction: nothing can change between these queries.
            conn.execute("BEGIN")
            pending = conn.execute(
                "SELECT id, business_name, business_address, email, created_at FROM users "
                "WHERE role='owner' AND status='pending' ORDER BY created_at, id").fetchall()
            rows = conn.execute(
                _DASHBOARD_REPORT + "WHERE (r.created_at >= ? AND r.created_at < ?) "
                "OR r.status = 'running'" + _NEWEST_FIRST, month).fetchall()
            attention = conn.execute(
                _DASHBOARD_REPORT + "WHERE r.status='failed' AND r.handled_at IS NULL "
                "AND r.created_at >= ? AND NOT EXISTS (SELECT 1 FROM reports d "
                "WHERE d.owner_id = r.owner_id AND d.status='done' AND "
                "(d.created_at > r.created_at OR (d.created_at = r.created_at AND d.id > r.id)))"
                + _NEWEST_FIRST, (accounts.fmt_time(now - ATTENTION_SECONDS),)).fetchall()
            latest = conn.execute(
                _DASHBOARD_REPORT + _NEWEST_FIRST + " LIMIT ?", (LATEST_REPORTS,)).fetchall()
            owners = conn.execute(
                "SELECT u.id, u.business_name, u.email, u.report_limit, "
                "COUNT(r.id) AS month_count FROM users u LEFT JOIN reports r "
                "ON r.owner_id = u.id AND r.status IN ('done', 'running') "
                "AND r.created_at >= ? AND r.created_at < ? "
                "WHERE u.role='owner' AND u.status='approved' GROUP BY u.id", month).fetchall()
            spent = dict(conn.execute(
                "SELECT kind, SUM(nanousd) FROM ai_costs "
                "WHERE created_at >= ? AND created_at < ? GROUP BY kind", month).fetchall())
        finally:
            conn.close()

        def shaped(found):
            return [_dashboard_report(row, month_start, month_end) for row in found]

        reports = shaped(rows)
        this_month = [r for r in reports if r["day"] is not None]
        totals = {status: sum(r["status"] == status for r in this_month)
                  for status in ("done", "failed")}
        totals["running"] = sum(r["status"] == "running" for r in reports)
        owners = sorted(owners, key=lambda o: (-o["month_count"] / o["report_limit"],
                                               o["business_name"], o["id"]))
        return {
            "month": f"{last_day:%Y-%m}",
            "today": datetime.datetime.fromtimestamp(now, SEATTLE).day,
            "days": last_day.day,
            "totals": totals,
            "cost": {
                "reports_nanousd": spent.get("report") or 0,
                "drafts_nanousd": spent.get("draft") or 0,
                "unknown": sum(r["status"] != "running" and r["cost_nanousd"] is None
                               for r in this_month),
            },
            "requests": [{**dict(row), "created_at": accounts.fmt_time(row["created_at"])}
                         for row in pending],
            "attention": shaped(attention),
            "reports": reports,
            "latest": shaped(latest),
            "owners": [{key: o[key] for key in ("id", "business_name", "email", "month_count",
                                                "report_limit")} for o in owners],
        }

    def set_handled(raw_id: str, body) -> dict:
        if not (isinstance(body, dict) and set(body) == {"handled"}
                and type(body["handled"]) is bool):
            raise _ApiError(400, "Invalid request.")
        handled = body["handled"]
        rid = parse_id(raw_id)
        conn = db()
        try:
            changed = 0
            if rid is not None:
                # Repeating it keeps the time it was first handled.
                changed = conn.execute(
                    "UPDATE reports SET handled_at = CASE WHEN ? THEN COALESCE(handled_at, ?) END "
                    "WHERE id=? AND status='failed' AND owner_id IN (SELECT id FROM users)",
                    (handled, accounts.fmt_time(clock()), rid)).rowcount
            if not changed:
                raise _ApiError(404, NOT_FOUND_MESSAGE)
            conn.commit()
        finally:
            conn.close()
        return {"id": rid, "handled": handled}

    def undo_decision(raw_id: str, raw_body: bytes) -> dict:
        decided_at = None  # without a body, whatever the latest decision is
        if raw_body:
            try:
                body = json.loads(raw_body)
            except (ValueError, RecursionError):
                body = None
            if not (isinstance(body, dict) and set(body) == {"decided_at"}
                    and isinstance(body["decided_at"], str)):
                raise _ApiError(400, "Invalid request.")
            decided_at = body["decided_at"]
        uid = parse_id(raw_id)
        conn = db()
        try:
            conn.execute("BEGIN IMMEDIATE")  # so two admins can't both undo, or decide in between
            row = None
            if uid is not None:
                row = conn.execute("SELECT * FROM users WHERE id=? AND role='owner'", (uid,)).fetchone()
            if row is None:
                raise _ApiError(404, "Request not found.")
            if row["status"] == "pending":
                raise _ApiError(409, "This request is already waiting.")
            if decided_at is not None and decided_at != accounts.fmt_time(row["decided_at"]):
                raise _ApiError(409, "This decision has changed since.")
            if row["decided_at"] is None or clock() - row["decided_at"] > UNDO_SECONDS:
                raise _ApiError(409, "Too late to undo.")
            if conn.execute("SELECT 1 FROM reports WHERE owner_id=?", (uid,)).fetchone():
                raise _ApiError(409, "This owner has already made a report.")
            conn.execute("UPDATE users SET status='pending', reason=NULL, decided_at=NULL WHERE id=?",
                         (uid,))
            conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
            conn.commit()
            return accounts.request_object(
                conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        finally:
            conn.close()

    def set_limit(raw_id: str, body) -> dict:
        uid = parse_id(raw_id)
        conn = db()
        try:
            row = None
            if uid is not None:
                row = conn.execute("SELECT id FROM users WHERE id=? AND role='owner'", (uid,)).fetchone()
            if row is None:
                raise _ApiError(404, OWNER_NOT_FOUND_MESSAGE)
            limit = body.get("limit") if isinstance(body, dict) else None
            if type(limit) is not int or not 1 <= limit <= 100:
                raise _ApiError(400, LIMIT_MESSAGE)
            conn.execute("UPDATE users SET report_limit=? WHERE id=?", (limit, uid))
            conn.commit()
        finally:
            conn.close()
        return owners_list(uid)[0]

    def decide(raw_id: str, approve: bool, read_reason) -> JSONResponse:
        uid = parse_id(raw_id)
        conn = db()
        try:
            row = None
            if uid is not None:
                row = conn.execute("SELECT * FROM users WHERE id=? AND role='owner'", (uid,)).fetchone()
            if row is None:
                raise _ApiError(404, "Request not found.")
            if row["status"] != "pending":
                raise _ApiError(409, "This request has already been decided.")
            reason = None
            if not approve:
                reason = read_reason()
            cur = conn.execute(
                "UPDATE users SET status=?, reason=?, decided_at=? WHERE id=? AND status='pending'",
                ("approved" if approve else "rejected", reason, clock(), uid),
            )
            if cur.rowcount == 0:
                raise _ApiError(409, "This request has already been decided.")
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            return JSONResponse(accounts.request_object(row))
        finally:
            conn.close()

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    @app.post("/api/auth/signup")
    async def signup(request: Request):
        body = await json_body(request)
        return await run_in_threadpool(do_signup, body)

    @app.post("/api/auth/login")
    async def login(request: Request):
        body = await json_body(request)
        return await run_in_threadpool(do_login, body)

    @app.post("/api/auth/logout")
    async def logout(request: Request):
        await run_in_threadpool(do_logout, request)
        response = Response(status_code=204)
        cleared = f"{SESSION_COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"
        response.headers.append("set-cookie", cleared + ("; Secure" if secure_cookies else ""))
        return response

    @app.get("/api/auth/me")
    async def me(request: Request):
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return not_logged_in()
        return accounts.user_object(user)

    async def require_admin(request: Request):
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return None, not_logged_in()
        if user["role"] != "admin":
            return None, _error(403, "Admin access required.")
        return user, None

    @app.get("/api/admin/requests")
    async def admin_requests(request: Request, status: str = "pending"):
        _, err = await require_admin(request)
        if err:
            return err
        if status not in ("pending", "approved", "rejected", "all"):
            return _error(400, "status must be pending, approved, rejected or all.")
        return await run_in_threadpool(requests_list, status)

    @app.get("/api/admin/owners")
    async def admin_owners(request: Request):
        _, err = await require_admin(request)
        if err:
            return err
        return await run_in_threadpool(owners_list)

    @app.get("/api/admin/dashboard")
    async def admin_dashboard(request: Request):
        _, err = await require_admin(request)
        if err:
            return err
        return await run_in_threadpool(dashboard)

    @app.put("/api/admin/reports/{report_id}/handled")
    async def admin_handled(request: Request, report_id: str):
        _, err = await require_admin(request)
        if err:
            return err
        try:
            body = await request.json()
        except Exception:
            body = None
        return await run_in_threadpool(set_handled, report_id, body)

    @app.post("/api/admin/requests/{request_id}/undo")
    async def admin_undo(request: Request, request_id: str):
        _, err = await require_admin(request)
        if err:
            return err
        return await run_in_threadpool(undo_decision, request_id, await request.body())

    @app.put("/api/admin/owners/{owner_id}/limit")
    async def admin_owner_limit(request: Request, owner_id: str):
        _, err = await require_admin(request)
        if err:
            return err
        try:
            body = await request.json()
        except Exception:
            body = None
        return await run_in_threadpool(set_limit, owner_id, body)

    @app.get("/api/usage")
    async def get_usage(request: Request):
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return not_logged_in()
        return await run_in_threadpool(usage, user)

    @app.post("/api/admin/requests/{request_id}/approve")
    async def admin_approve(request: Request, request_id: str):
        _, err = await require_admin(request)
        if err:
            return err
        return await run_in_threadpool(decide, request_id, True, None)

    @app.post("/api/admin/requests/{request_id}/reject")
    async def admin_reject(request: Request, request_id: str):
        _, err = await require_admin(request)
        if err:
            return err
        try:
            body = await request.json()
        except Exception:
            body = None

        def read_reason() -> str:
            reason = body.get("reason") if isinstance(body, dict) else None
            reason = reason.strip() if isinstance(reason, str) else ""
            if not 1 <= len(reason) <= 500:
                raise _ApiError(400, "Enter a reason for rejecting (1-500 characters).")
            return reason

        return await run_in_threadpool(decide, request_id, False, read_reason)

    @app.post("/api/reports")
    async def create_report(request: Request):
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return not_logged_in()
        try:
            form = await request.form()
        except Exception:
            return _error(400, "Invalid request.")
        try:
            return await run_in_threadpool(handle_post, form, user)
        finally:
            await form.close()

    @app.get("/api/reports")
    async def list_reports(request: Request):
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return not_logged_in()
        return await run_in_threadpool(store.list, user["id"])

    @app.get("/api/reports/{report_id}")
    async def get_report(request: Request, report_id: str):
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return not_logged_in()
        rid = parse_id(report_id)
        report = await run_in_threadpool(store.get, rid, user["id"]) if rid is not None else None
        if report is None:
            return _error(404, NOT_FOUND_MESSAGE)
        return report

    @app.get("/api/reports/{report_id}/html")
    async def get_report_html(request: Request, report_id: str):
        response = await report_html(request, report_id)
        response.headers.update(REPORT_HEADERS)
        return response

    async def report_html(request: Request, report_id: str) -> Response:
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return not_logged_in()
        rid = parse_id(report_id)
        row = await run_in_threadpool(store.html, rid, user["id"]) if rid is not None else None
        if row is None:
            return _error(404, NOT_FOUND_MESSAGE)
        if row["status"] != "done" or row["html"] is None:
            return _error(409, "Report is not ready.")
        return HTMLResponse(row["html"], media_type="text/html; charset=utf-8")

    async def finished_report_id(request: Request, report_id: str) -> int:
        """The id of the caller's finished report; raises 401, 404 or 409."""
        user = await run_in_threadpool(session_user, request)
        if user is None:
            raise _ApiError(401, "Not logged in.")
        rid = parse_id(report_id)
        report = await run_in_threadpool(store.get, rid, user["id"]) if rid is not None else None
        if report is None:
            raise _ApiError(404, NOT_FOUND_MESSAGE)
        if report["status"] != "done":
            raise _ApiError(409, "Report is not ready.")
        return rid

    @app.get("/api/reports/{report_id}/steps")
    async def get_steps(request: Request, report_id: str):
        rid = await finished_report_id(request, report_id)
        return {"done": await run_in_threadpool(store.steps, rid)}

    @app.put("/api/reports/{report_id}/steps")
    async def put_steps(request: Request, report_id: str):
        rid = await finished_report_id(request, report_id)
        done = (await json_body(request)).get("done")
        if not isinstance(done, list) or not all(
                type(step) is int and 0 <= step <= MAX_STEP for step in done):
            raise _ApiError(400, "Invalid steps.")
        steps = sorted(set(done))
        await run_in_threadpool(store.replace_steps, rid, steps)
        return {"done": steps}

    def saved_object(row) -> dict:
        return {"id": row["id"], "date": row["date"], "rating": row["rating"], "text": row["text"],
                "draft": row["draft"], "drafted_at": row["drafted_at"]}

    def get_settings(conn, user) -> dict:
        row = conn.execute("SELECT * FROM user_settings WHERE user_id=?", (user["id"],)).fetchone()
        if row is not None:
            return {"reply_tone": row["reply_tone"], "reply_sign_off": row["reply_sign_off"]}
        return {"reply_tone": "warm", "reply_sign_off": user["business_name"] or "The team"}

    def read_settings(user) -> dict:
        conn = db()
        try:
            return get_settings(conn, user)
        finally:
            conn.close()

    def write_settings(user, tone: str, sign_off: str) -> dict:
        conn = db()
        try:
            conn.execute(
                "INSERT INTO user_settings (user_id, reply_tone, reply_sign_off) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET reply_tone=excluded.reply_tone, "
                "reply_sign_off=excluded.reply_sign_off",
                (user["id"], tone, sign_off),
            )
            conn.commit()
            return {"reply_tone": tone, "reply_sign_off": sign_off}
        finally:
            conn.close()

    def negative_reviews(rid, user):
        conn = db()
        try:
            rep = None
            if rid is not None:
                rep = conn.execute("SELECT status, reviews_saved FROM reports WHERE id=? AND owner_id=?",
                                   (rid, user["id"])).fetchone()
            if rep is None:
                return _error(404, NOT_FOUND_MESSAGE)
            if rep["status"] != "done":
                return _error(409, "Report is not ready.")
            if not rep["reviews_saved"]:
                return {"available": False, "reviews": []}
            rows = conn.execute("SELECT * FROM saved_reviews WHERE report_id=? ORDER BY date DESC, id ASC",
                                (rid,)).fetchall()
            return {"available": True, "reviews": [saved_object(r) for r in rows]}
        finally:
            conn.close()

    def draft_review(review_id, user):
        conn = db()
        try:
            row = None
            if review_id is not None:
                row = conn.execute(
                    "SELECT s.*, r.restaurant_name FROM saved_reviews s JOIN reports r ON r.id = s.report_id "
                    "WHERE s.id=? AND r.owner_id=?", (review_id, user["id"])).fetchone()
            if row is None:
                return _error(404, "Review not found.")
            settings = get_settings(conn, user)
        finally:
            conn.close()
        try:
            extractor = factory()
        except MissingAPIKeyError:
            return _error(503, NO_API_KEY_MESSAGE)
        try:
            draft = extractor.reply(row["text"], row["rating"], business_name=row["restaurant_name"],
                                    tone=settings["reply_tone"], sign_off=settings["reply_sign_off"])
        except ExtractionError:
            return _error(502, "Couldn't write a reply draft. Please try again.")
        except Exception:
            return _error(500, "Unexpected error while writing the reply draft.")
        finally:
            save_cost(extractor, "draft", user["id"], row["report_id"])
        drafted_at = accounts.fmt_time(clock())
        conn = db()
        try:
            conn.execute("UPDATE saved_reviews SET draft=?, drafted_at=? WHERE id=?",
                         (draft, drafted_at, row["id"]))
            conn.commit()
            return saved_object(conn.execute("SELECT * FROM saved_reviews WHERE id=?",
                                             (row["id"],)).fetchone())
        finally:
            conn.close()

    @app.get("/api/reports/{report_id}/negative-reviews")
    async def get_negative_reviews(request: Request, report_id: str):
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return not_logged_in()
        return await run_in_threadpool(negative_reviews, parse_id(report_id), user)

    @app.get("/api/settings")
    async def get_user_settings(request: Request):
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return not_logged_in()
        return await run_in_threadpool(read_settings, user)

    @app.put("/api/settings")
    async def put_user_settings(request: Request):
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return not_logged_in()
        body = await json_body(request)
        tone = body.get("reply_tone")
        if not isinstance(tone, str) or tone not in REPLY_TONES:
            return _error(400, "reply_tone must be warm, professional or casual.")
        sign_off = body.get("reply_sign_off")
        sign_off = sign_off.strip() if isinstance(sign_off, str) else ""
        if not 1 <= len(sign_off) <= 60:
            return _error(400, "Enter a sign-off (1-60 characters).")
        return await run_in_threadpool(write_settings, user, tone, sign_off)

    @app.post("/api/reviews/{review_id}/draft")
    async def draft_endpoint(request: Request, review_id: str):
        user = await run_in_threadpool(session_user, request)
        if user is None:
            return not_logged_in()
        return await run_in_threadpool(draft_review, parse_id(review_id), user)

    root = Path(frontend_dir).resolve() if frontend_dir is not None else None
    if root is not None and (root / "index.html").is_file():
        index = root / "index.html"

        @app.get("/{path:path}")
        async def frontend(path: str):
            if path == "api" or path.startswith("api/"):
                return _error(404, "Not found.")
            if path:
                candidate = (root / path).resolve()
                if candidate.is_file() and root in candidate.parents:
                    return FileResponse(candidate)
            return FileResponse(index)

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m review_insights.web")
    parser.add_argument("--db", default="data/app/app.db")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--frontend", default="frontend/dist")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--secure-cookies", action="store_true")
    args = parser.parse_args(argv)

    import uvicorn

    db = Path(args.db)
    db.parent.mkdir(parents=True, exist_ok=True)
    app = create_app(db, frontend_dir=args.frontend, secure_cookies=args.secure_cookies)
    uvicorn.run(app, host=args.host, port=args.port)
    return 0
