# Spec: Web report app, milestone 1 (file upload → report, local only)

## Goal
A local website where a user uploads a review file (CSV, JSON, JSON Lines or Excel), enters the restaurant name, and clicks "Generate report". The page shows progress while the existing pipeline runs (converter → AI analysis → HTML report), then displays the report. Past reports are saved and can be reopened. This is the first slice of the product. Accounts, Google fetching, monthly runs and hosting come later.

## Interface Contract

### Overview and how to run
- **Backend:** Python 3.12, FastAPI, in the new package `review_insights.web` (`src/review_insights/web/`). It reuses `convert_file` (from `review_insights.convert`) and `build_report`, `render_html`, `ClaudeExtractor`, `MissingAPIKeyError`, `ExtractionError` and `InputError` (from `review_insights`). Existing modules are **not** modified.
- **Frontend:** React 18+ with TypeScript, built with Vite, in `frontend/`.
- **Database:** SQLite, through Python's built-in `sqlite3`.
- **Run (documented in the README):**
  1. `cd frontend && npm install && npm run build`, which produces `frontend/dist/`.
  2. `.venv/bin/python -m review_insights.web`, which serves the API and the built frontend at `http://127.0.0.1:8000`.
- **Development:**
  - `npm run dev` in `frontend/` runs Vite on port 5173 and proxies `/api` to `http://127.0.0.1:8000`, so CORS isn't needed. The proxy is set in `vite.config.ts`.
- **Local only:** the server binds to `127.0.0.1`, never `0.0.0.0`.
- **New Python dependencies** go in `pyproject.toml` `dependencies`, installed into `.venv`: `fastapi`, `uvicorn`, `python-multipart`, and `httpx` (for `fastapi.testclient`).

### Backend: `review_insights.web`
**`create_app(db_path: str | os.PathLike, *, extractor_factory=None, run_jobs_inline: bool = False, frontend_dir: str | os.PathLike | None = None) -> fastapi.FastAPI`**
- `db_path` is the SQLite file. It's created, with its table, if missing; the parent directory must exist.
- **`extractor_factory`** is a zero-argument callable returning an extractor object with the `extract_batch` (and optionally `plan`) interface that `build_report` accepts.
  - Default: `lambda: ClaudeExtractor()`, which raises `MissingAPIKeyError` when there's no key.
  - It's called once per accepted `POST /api/reports`, **before** the job starts.
- **`run_jobs_inline`:**
  - `True`: the report job runs synchronously inside the POST request, and the response shows the final status. This mode is for tests.
  - `False`: the job runs in a background thread, and the POST returns while it's still `running`.
- **`frontend_dir`:** if given and it contains `index.html`, its files are served at `/`, and any non-`/api` path that doesn't match a file returns `index.html`. If it's `None` or missing, only `/api` routes exist and other paths return 404.
- **On startup** (inside `create_app`), any report row still `running` is set to `failed` with the error `Interrupted by server restart.`
- **Concurrency:** at most **one** job runs at a time per app.

**`main(argv: list[str] | None = None) -> int`** is run by `python -m review_insights.web`:
- Options:
  - `--db PATH`, default `data/app/app.db`. The parent directory is created if missing.
  - `--port INT`, default `8000`.
  - `--frontend PATH`, default `frontend/dist`.
- Starts uvicorn on host `127.0.0.1`.
- The developer creates `data/app/.gitignore` containing `*`, so the database is never committed.

**The JSON report object** (used by several endpoints):
```
{"id": int, "restaurant_name": str, "restaurant_type": str | null, "file_name": str,
 "end_date": "YYYY-MM-DD", "days": int, "status": "running" | "done" | "failed",
 "error": str | null, "review_count": int, "skipped_count": int,
 "created_at": "YYYY-MM-DDTHH:MM:SSZ", "finished_at": "YYYY-MM-DDTHH:MM:SSZ" | null}
```
- `review_count` and `skipped_count` come from the conversion step.
- `error` is non-null only when the status is `failed`.
- `finished_at` is set when the status becomes `done` or `failed`.
- Times are UTC.

**Errors.** Every error response is JSON `{"error": "<message>"}` with the status codes listed below. FastAPI's default 422 validation responses must be converted to **400** with an `error` message.

**`GET /api/health`** → `200 {"status": "ok"}`.

**`POST /api/reports`** (multipart form)
- **Fields:**
  - `file` (required, the upload)
  - `restaurant_name` (required)
  - `restaurant_type` (optional)
  - `end_date` (optional, `YYYY-MM-DD`; default is today's local date)
  - `days` (optional, integer; default `30`)
- **Checks, in this order** (the first failure wins):
  1. **Field validation → 400.**
     - `restaurant_name` is stripped and must be 1–100 characters. Otherwise the error is `Enter the restaurant name (1-100 characters).`
     - `restaurant_type` is stripped. If empty it's treated as absent; otherwise it must be ≤ 100 characters (`Restaurant type must be at most 100 characters.`).
     - `end_date` must be a valid ISO date. Otherwise `end_date must be a date in YYYY-MM-DD format.`
     - `days` must be an integer from 1 to 3650. Otherwise `days must be an integer from 1 to 3650.`
     - `file` must be present with a non-empty filename. Otherwise `Choose a review file.`
     - The file's extension (case-insensitive) must be one of `.csv`, `.json`, `.jsonl`, `.ndjson`, `.xlsx`. Otherwise `Unsupported file type. Use .csv, .json, .jsonl, .ndjson or .xlsx.`
     - The file size must be ≤ 5,242,880 bytes (5 MB). Otherwise `File too large (max 5 MB).`
  2. **Busy → 409** `A report is already being generated. Try again when it finishes.` This applies when a job is `running` in this app.
  3. **Conversion → 400.**
     - The upload is written to a temporary file with the same extension, created with Python's `tempfile` module in its default temporary directory (`tempfile.gettempdir()`, evaluated per request), and `convert_file` is called with no column overrides.
     - An `InputError` returns its message.
     - If zero reviews are converted, the error is `No reviews could be converted from this file.`
     - The temporary file is deleted in every case. **Uploaded files are never kept.**
  4. **Extractor → 503** `No API key found. Set the ANTHROPIC_API_KEY environment variable.` This applies when `extractor_factory()` raises `MissingAPIKeyError`.
- **On success**, a report row is inserted with status `running`. The response is **202** with the report object; in inline mode the object already has its final status.
- **The job:**
  1. Calls `build_report(reviews, extractor, end_date=..., days=..., restaurant_name=..., planner=extractor if callable(getattr(extractor, "plan", None)) else None, restaurant_type=...)`.
  2. Calls `render_html`.
  3. Stores the HTML and sets `done`.
- **If the job raises,** the status becomes `failed`:
  - `ExtractionError` → `error` is its message.
  - `InputError` → its message.
  - Any other exception → `Unexpected error while generating the report.`
- No rows are inserted for any 400, 409 or 503 response.

**`GET /api/reports`** → `200`, a list of report objects, **newest first** (by `id` descending), all rows. It never includes the HTML.

**`GET /api/reports/{id}`** → `200` with the report object, or `404 {"error": "Report not found."}`. A non-integer id also returns 404 or 400.

**`GET /api/reports/{id}/html`**
- `200`, `text/html; charset=utf-8`, with the stored report HTML when `done`.
- `404` when the report is missing.
- `409 {"error": "Report is not ready."}` when it's `running` or `failed`.

**Storage.** There's one table, `reports`, with columns for every report-object field plus `html TEXT`. Its exact column names are the developer's choice, and tests use only the HTTP API.

### Frontend: `frontend/`
- **Tooling:** Vite, React 18+, TypeScript.
- **Scripts in `package.json`:** `dev`, `build`, and `test` (runs `vitest run`).
- **Dev dependencies:** `vitest`, `jsdom`, `@testing-library/react`, `@testing-library/user-event`, `@testing-library/jest-dom`.
- **Test configuration** in `vite.config.ts`:
  - `test.environment = "jsdom"`
  - `test.include = ["tests/**/*.test.{ts,tsx}"]`
  - `test.setupFiles = ["tests/setup.ts"]`. The tester creates this file; the developer must not create it. If it doesn't exist yet, the tester's tests will fail until it's added.
- **Entry point:** `src/App.tsx` default-exports `App`, which renders the whole page. Tests render `<App />` with `fetch` mocked. All requests use relative URLs (`/api/...`) through the global `fetch`.
- **UI contract** (`data-testid` attributes are required):
  - **Form:**
    - `file-input`: `<input type="file">` with `accept=".csv,.json,.jsonl,.ndjson,.xlsx"`
    - `name-input`: text
    - `type-input`: text, optional
    - `days-input`: number, default value `30`
    - `end-date-input`: date, default empty, meaning the server uses today
    - `generate-button`: a button with the text `Generate report`
  - **Client-side validation on submit:**
    - No file → `form-error` shows `Choose a review file.`, and no request is sent.
    - Otherwise, a name that's empty after trimming → `form-error` shows `Enter the restaurant name.`, and no request is sent.
  - **Submit:** sends `POST /api/reports` with a `FormData` containing:
    - `file`
    - `restaurant_name` (trimmed)
    - `restaurant_type` (only if non-empty after trimming)
    - `days`
    - `end_date` (only if set)
  - **Disabled button:** `generate-button` is disabled while the POST is in flight and while the current report's status is `running`.
  - **Error responses** (400, 409, 503 or any non-2xx): `form-error` shows the response's `error` text. If the response isn't JSON: `Something went wrong. Please try again.`
  - **On a 202 response:**
    - `conversion-summary` shows `Converted <review_count> reviews (<skipped_count> skipped).`
    - **If the status is `running`:** `status` shows `Generating your report…` (with the ellipsis character `…`). The page calls `GET /api/reports/{id}` every **2000 ms** until the status isn't `running`, then stops polling.
    - **When the status is `done`:**
      - `status` shows `Report ready.`
      - `report-frame` is an `<iframe>` with `src="/api/reports/{id}/html"` and a `sandbox` attribute whose value is the empty string, which blocks scripts.
      - `open-report-link` is an `<a>` with the same href and `target="_blank"`.
    - **When the status is `failed`:** `job-error` shows the report's `error` text, and there's no `report-frame`.
  - **History:**
    - On page load, the page calls `GET /api/reports` and renders `history` containing one `history-item` per report, in the API's order (newest first).
    - Each item shows the restaurant name, the `created_at` date (`YYYY-MM-DD`) and the status.
    - Clicking a `done` item shows its report in `report-frame` (same `src` rule).
    - The history is re-fetched once after a job finishes (`done` or `failed`).
    - With an empty list, `history` shows `No reports yet.`
- **Visual design:** clean, readable and phone-friendly. This isn't tested beyond the contract.

### Side effects
- **Backend:** writes only the SQLite file and temporary upload files, which it deletes. It doesn't touch existing project data. Network access happens only through the extractor (the Claude API).
- **Frontend:** network access only to `/api` routes.

### Test commands
- **Python:** `.venv/bin/python -m pytest tests/ -q`, which includes all existing tests.
- **Frontend:** `cd frontend && npm test`.

### File layout (no overlap)
- **Developer-owned:**
  - `src/review_insights/web/` (with `__init__.py` exporting `create_app` and `main`, and `__main__.py`)
  - `frontend/src/`, `frontend/index.html`, `frontend/package.json`, `frontend/package-lock.json`, `frontend/vite.config.ts`, `frontend/tsconfig.json`, `frontend/tsconfig.node.json` (if used), `frontend/public/` (if used)
  - `pyproject.toml`, `README.md`
  - `.gitignore`: add `frontend/node_modules/` and `frontend/dist/`
  - `data/app/.gitignore`
- **Tester-owned:**
  - `tests/`, e.g. `tests/test_web_api.py`. Use `fastapi.testclient.TestClient`, a `tmp_path` database and fake extractors. **Never call the real API.**
  - `frontend/tests/`, including `frontend/tests/setup.ts` and `*.test.tsx`.

## Acceptance Criteria

### Correct behavior
- AC-1: `GET /api/health` → 200 `{"status":"ok"}`.
- AC-2: **Inline mode with a fake extractor.** Uploading a valid standard CSV (3 reviews), `restaurant_name="Harbor Lane"`, `end_date=2026-12-19`, `days=365` → 202. The response has `status="done"`, `review_count=3`, `skipped_count=0`, `error=null`, a non-null `finished_at` and `file_name` equal to the uploaded name. `GET /api/reports/{id}/html` → 200, `text/html`, a body containing `Harbor Lane`.
- AC-3: Each format converts and completes: `.json` (Google API layout), `.jsonl`, `.xlsx` and `.csv` with other column names. A file with 1 bad row gives `skipped_count=1`.
- AC-4: **Planner use.**
  - A fake extractor **with** `plan` → it's used as the planner, so the HTML contains `id="priority-issues"`.
  - One **without** `plan` → no plan section.
  - `restaurant_type="sushi restaurant"` reaches the planner.
- AC-5: **History.** `GET /api/reports` after three uploads lists 3 objects with ids in descending order and no `html` key. `GET /api/reports/{id}` returns the matching object.
- AC-6: **Background mode.** With `run_jobs_inline=False` and a fake extractor that blocks on a `threading.Event`, POST → 202 with `status="running"` and `finished_at=null`. After releasing the event and polling (timeout ≤ 5 s), the status becomes `done`.
- AC-7: **Defaults.** With `end_date` omitted, the stored `end_date` equals today's date. With `days` omitted, it's 30.
- AC-8: **Restart recovery.** A database with a row left `running` → after `create_app` on that database, the row is `failed` with `error="Interrupted by server restart."`
- AC-9: **Frontend serving.** With a `frontend_dir` containing `index.html` and `assets/app.js`:
  - `GET /` → index.
  - `GET /assets/app.js` → the file.
  - `GET /some/page` → index.
  - `GET /api/unknown` → 404 JSON, not the index.

  Without `frontend_dir`, `GET /` → 404.

### Invalid input / error behavior
- AC-10: **Field validation (400).** Each of these returns 400 with the exact error message from the contract, and **no row is created** (`GET /api/reports` doesn't grow):
  - a missing name, `"   "`, or 101 characters
  - a 101-character type
  - `end_date="2026-13-01"` or `"12/19/2026"`
  - `days` of 0, 3651, `"abc"` or `"1.5"`
  - a missing file
  - extensions `.txt` or `.xls`
- AC-11: **Size boundary.** A file of exactly 5,242,880 bytes passes the size check. It may then fail conversion with 400, but not with the size message. A file of 5,242,881 bytes → 400 `File too large (max 5 MB).`
- AC-12: **Conversion errors (400).**
  - A CSV with headers that can't be detected → 400 with the converter's `Couldn't find the rating column...` message.
  - A file where every row is invalid → 400 `No reviews could be converted from this file.`
  - Neither creates a row.
- AC-13: **Busy (409).** While a background job is blocked, a second valid POST → 409 with the exact message, and no new row. After the first job finishes, a POST succeeds.
- AC-14: **Missing key (503).** With an `extractor_factory` that raises `MissingAPIKeyError` → 503 with the exact message, and no row.
- AC-15: **Job failures.**
  - The fake extractor raises `ExtractionError("model reply cut off")` → the status is `failed` and `error="model reply cut off"`. `/html` → 409 `Report is not ready.`
  - It raises `RuntimeError` → `error="Unexpected error while generating the report."`
- AC-16: Unknown id → `GET /api/reports/999` and `/api/reports/999/html` → 404 `{"error":"Report not found."}`.
- AC-17: A FastAPI validation case (e.g. `days` as a list, or a missing multipart body) → 400 JSON with an `error` key, never 422.
- AC-18: **Uploads aren't kept.** The test points `tempfile.tempdir` (via `monkeypatch.setattr(tempfile, "tempdir", str(tmp_dir))`) at an empty directory before the requests. After a successful upload, a conversion-error upload and a busy-rejected upload, that directory is empty again.

### Edge cases
- AC-19: **Name boundaries.** A 100-character name is accepted, and 101 is rejected. A name with surrounding spaces is stored trimmed. Unicode `장안설렁탕` is accepted and appears in the HTML.
- AC-20: **Days boundaries.** 1 and 3650 are accepted. 0 and 3651 are rejected.
- AC-21: An extension in upper case (`REVIEWS.XLSX`) is accepted.
- AC-22: An empty `restaurant_type` (`""` or spaces) → stored as `null`, and no type is sent to the planner.
- AC-23: **Frontend validation.**
  - Submitting with no file → `form-error` shows `Choose a review file.`, and `fetch` isn't called.
  - A file chosen and the name `"  "` → `Enter the restaurant name.`, and `fetch` isn't called.
- AC-24: **Frontend request.**
  - Valid submit → exactly one `POST /api/reports` whose `FormData` has `file`, a trimmed `restaurant_name` and `days`.
  - `restaurant_type` and `end_date` are absent when left empty and present when filled.
- AC-25: **Frontend polling.** The POST returns 202 `running`. With fake timers:
  - `status` shows `Generating your report…` and `generate-button` is disabled.
  - After advancing 2000 ms, a `GET /api/reports/{id}` is made. It returns `running`, so after another 2000 ms there's another GET.
  - It then returns `done` → `status` shows `Report ready.`; `report-frame` has `src="/api/reports/{id}/html"` and `sandbox=""`; `open-report-link` has `target="_blank"`; polling stops (no further GETs after another 4000 ms); and history is re-fetched once.
- AC-26: **Frontend failure paths.**
  - POST → 409 `{"error":"A report is already being generated. Try again when it finishes."}` → `form-error` shows that text.
  - POST → 500 with an HTML body → `Something went wrong. Please try again.`
  - The job ends `failed` with `error="model reply cut off"` → `job-error` shows it, and there's no `report-frame`.
- AC-27: **Frontend history.**
  - Load with 2 reports → 2 `history-item`s in API order, each showing the name, the `YYYY-MM-DD` date and the status.
  - Clicking a `done` item → `report-frame` src is that report's html URL.
  - An empty list → `No reports yet.`
- AC-28: **Frontend conversion summary.** A 202 with `review_count=11`, `skipped_count=1` → `Converted 11 reviews (1 skipped).`
- AC-29: All existing Python tests (702) still pass, and `npm run build` succeeds.

## Out of scope
- Accounts, login, sign-up, owner verification and multiple users (milestone 2).
- Fetching reviews from Google or Outscraper (a later milestone), and column-override options in the UI.
- Scheduled or monthly reports, email, trends and reply drafting.
- Hosting or deployment, HTTPS, rate limiting, and access from other devices.
- Deleting or renaming reports, and cancelling a running job.
- Running more than one job at a time, and job queues.

## Amendment: keep watching a running report after a reload
Requested by the user on December 23, 2026. Frontend only (`frontend/src/App.tsx`); no API change.

**Contract**
- When the report page opens, its first successful `GET /api/reports` may contain a report with status `running`. If so, and no report has been submitted from this page yet, the page watches that report exactly as if it had just been submitted: `conversion-summary` and `status` (`Generating your report…`) appear, `generate-button` is disabled, and `GET /api/reports/{id}` runs every 2000 ms until the status isn't `running`.
- When it finishes or fails, everything happens as for a submitted report: `status`, `job-error` on failure, one history re-fetch and (for owners) one `GET /api/usage`.
- If several are `running`, the first in the list (the newest) is watched. Later history fetches never start watching a report.
- If a report was submitted before that first list arrived, the submitted one stays the watched one.
- With nothing `running`, no polling happens, as before.
- **A report the user opened stays open (all watched reports).** If the user is viewing a past report when the watched one finishes or fails, the view doesn't change; `status` still says `Report ready.` or `Report failed.` and the history updates. If nothing is open, a finished report opens by itself, as before.
- Leaving the page or logging out stops the polling. A `401` returns to the login screen. A network error or a non-2xx answer is retried at the next tick, as before.

**Acceptance criteria**
- AC-30: The first list has a `running` report → `status`, `conversion-summary` and a disabled button appear without a submit. After 2000 ms there is one GET for that id. When it answers `done`: `Report ready.`, the report opens, one more history GET, one more usage GET, the button is enabled, and there are no more polls after 4000 ms.
- AC-31: The same, ending in `failed` → `job-error` shows the reason, there is no `report-frame`, and usage is re-fetched. An owner whose note said the limit was used up gets an enabled button when usage now says 1 remaining.
- AC-32: A list with only `done` and `failed` reports, or an empty list → no polling and no `status`.
- AC-33: A past report opened while the watched one runs stays in `report-frame` when it finishes, and also when it fails. This holds for both a resumed and a submitted report.
- AC-34: A report submitted before the first list arrives stays watched, even if that list shows another `running` one.
- AC-35: Two `running` reports in the list → only the first is polled. A `running` report that appears only in a later history fetch isn't polled.
- AC-36: Logging out while watching → no more polls. A 500 or a network error during polling → the next poll still happens.
- AC-37: Existing tests pass. One may change only if its first list has a `running` report and it assumed no polling.
- AC-38 (checked in Chrome): with a real server and a slow fake extractor, reload while a report is running, then see it finish without another reload. The same for a report that fails.
