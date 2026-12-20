"""FastAPI app for the report web UI (milestone 1: file upload -> report)."""
from __future__ import annotations

import argparse
import datetime
import os
import re
import sqlite3
import tempfile
import threading
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.datastructures import UploadFile

from ..convert import convert_file
from ..errors import ExtractionError, InputError, MissingAPIKeyError, NO_API_KEY_MESSAGE
from ..extractor import ClaudeExtractor
from ..render import render_html
from ..report import build_report

MAX_UPLOAD_BYTES = 5_242_880
ALLOWED_EXTENSIONS = (".csv", ".json", ".jsonl", ".ndjson", ".xlsx")
BUSY_MESSAGE = "A report is already being generated. Try again when it finishes."
NOT_FOUND_MESSAGE = "Report not found."
RESTART_MESSAGE = "Interrupted by server restart."
UNEXPECTED_MESSAGE = "Unexpected error while generating the report."

_COLUMNS = (
    "id, restaurant_name, restaurant_type, file_name, end_date, days, status, error, "
    "review_count, skipped_count, created_at, finished_at"
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_name TEXT NOT NULL,
    restaurant_type TEXT,
    file_name TEXT NOT NULL,
    end_date TEXT NOT NULL,
    days INTEGER NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    review_count INTEGER NOT NULL,
    skipped_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    html TEXT
)
"""


class _ApiError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _row_to_report(row: sqlite3.Row) -> dict:
    return {key: row[key] for key in row.keys()}


class _Store:
    """SQLite access; a fresh connection per call keeps it thread-safe."""

    def __init__(self, path):
        self.path = str(path)
        with self._conn() as conn:
            conn.execute(_SCHEMA)
            conn.execute(
                "UPDATE reports SET status='failed', error=?, finished_at=? WHERE status='running'",
                (RESTART_MESSAGE, _now()),
            )

    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        return _Closing(conn)

    def insert(self, **f) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO reports (restaurant_name, restaurant_type, file_name, end_date, days, "
                "status, error, review_count, skipped_count, created_at, finished_at) "
                "VALUES (?, ?, ?, ?, ?, 'running', NULL, ?, ?, ?, NULL)",
                (f["restaurant_name"], f["restaurant_type"], f["file_name"], f["end_date"],
                 f["days"], f["review_count"], f["skipped_count"], _now()),
            )
            return cur.lastrowid

    def finish(self, report_id: int, status: str, error: str | None, html: str | None) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE reports SET status=?, error=?, html=?, finished_at=? WHERE id=?",
                (status, error, html, _now(), report_id),
            )

    def get(self, report_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(f"SELECT {_COLUMNS} FROM reports WHERE id=?", (report_id,)).fetchone()
        return _row_to_report(row) if row else None

    def list(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(f"SELECT {_COLUMNS} FROM reports ORDER BY id DESC").fetchall()
        return [_row_to_report(r) for r in rows]

    def html(self, report_id: int):
        with self._conn() as conn:
            return conn.execute("SELECT status, html FROM reports WHERE id=?", (report_id,)).fetchone()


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
               frontend_dir=None) -> FastAPI:
    store = _Store(db_path)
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

    def run_job(report_id, reviews, extractor, end_date, days, name, rtype) -> None:
        try:
            try:
                planner = extractor if callable(getattr(extractor, "plan", None)) else None
                report = build_report(
                    reviews, extractor, end_date=end_date, days=days, restaurant_name=name,
                    planner=planner, restaurant_type=rtype,
                )
                html = render_html(report)
                store.finish(report_id, "done", None, html)
            except ExtractionError as exc:
                store.finish(report_id, "failed", str(exc), None)
            except InputError as exc:
                store.finish(report_id, "failed", str(exc), None)
            except Exception:
                store.finish(report_id, "failed", UNEXPECTED_MESSAGE, None)
        finally:
            release()

    def handle_post(form) -> JSONResponse:
        fields = _validate(form)
        with state_lock:
            if state["busy"]:
                raise _ApiError(409, BUSY_MESSAGE)
            state["busy"] = True
        started = False
        try:
            result = _convert(fields["data"], fields["ext"])
            try:
                extractor = factory()
            except MissingAPIKeyError:
                raise _ApiError(503, NO_API_KEY_MESSAGE) from None
            report_id = store.insert(
                restaurant_name=fields["restaurant_name"], restaurant_type=fields["restaurant_type"],
                file_name=fields["file_name"], end_date=fields["end_date"].isoformat(),
                days=fields["days"], review_count=len(result.reviews),
                skipped_count=len(result.skipped),
            )
            args = (report_id, result.reviews, extractor, fields["end_date"], fields["days"],
                    fields["restaurant_name"], fields["restaurant_type"])
            started = True
            if run_jobs_inline:
                run_job(*args)
            else:
                try:
                    threading.Thread(target=run_job, args=args, daemon=True).start()
                except Exception:
                    store.finish(report_id, "failed", UNEXPECTED_MESSAGE, None)
                    release()
        finally:
            if not started:
                release()
        return JSONResponse(store.get(report_id), status_code=202)

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    @app.post("/api/reports")
    async def create_report(request: Request):
        try:
            form = await request.form()
        except Exception:
            return _error(400, "Invalid request.")
        try:
            return await run_in_threadpool(handle_post, form)
        finally:
            await form.close()

    @app.get("/api/reports")
    async def list_reports():
        return await run_in_threadpool(store.list)

    @app.get("/api/reports/{report_id}")
    async def get_report(report_id: int):
        report = await run_in_threadpool(store.get, report_id)
        if report is None:
            return _error(404, NOT_FOUND_MESSAGE)
        return report

    @app.get("/api/reports/{report_id}/html")
    async def get_report_html(report_id: int):
        row = await run_in_threadpool(store.html, report_id)
        if row is None:
            return _error(404, NOT_FOUND_MESSAGE)
        if row["status"] != "done" or row["html"] is None:
            return _error(409, "Report is not ready.")
        return HTMLResponse(row["html"], media_type="text/html; charset=utf-8")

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
    args = parser.parse_args(argv)

    import uvicorn

    db = Path(args.db)
    db.parent.mkdir(parents=True, exist_ok=True)
    app = create_app(db, frontend_dir=args.frontend)
    uvicorn.run(app, host="127.0.0.1", port=args.port)
    return 0
