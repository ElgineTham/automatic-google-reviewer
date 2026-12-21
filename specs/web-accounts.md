# Spec: Web app milestone 2: accounts with admin approval

## Goal
Restaurant owners request an account with email, password, business name and business address. An admin reviews each request on an admin page and approves or rejects it with a reason. Rejected owners can apply again. Approved owners log in with email and password and reach the existing report page. Each owner sees only their own reports. This spec extends `specs/web-report-app.md`; where the two conflict, this spec wins.

## Interface Contract

### Overview
- **Backend:** still `review_insights.web` (FastAPI + SQLite), with a new module `review_insights.web.admin` for the terminal admin commands. No new Python dependencies: passwords are hashed with the standard library's `hashlib.scrypt` (random 16-byte salt per password, n=2**14, r=8, p=1), and compared with `hmac.compare_digest`.
- **Frontend:** the existing React app in `frontend/`. No router library is needed; the page switches views by state.
- **Local only**, as before.

### `create_app` changes
`create_app(db_path, *, extractor_factory=None, run_jobs_inline=False, frontend_dir=None, now=None, secure_cookies=False)`
- **`now`:** zero-argument callable that returns the current time as Unix seconds (`float`). Default `time.time`. Session expiry and login rate limiting use only this clock, so tests can move time.
- **`secure_cookies`:** if `True`, the session cookie also gets the `Secure` attribute. Default `False`, because the local app runs on plain http.
- **Database migration on startup:**
  - New tables are created if missing: users, sessions. Their exact columns are the developer's choice; tests use only the HTTP API, the admin CLI and the raw file bytes (AC-10).
  - The existing `reports` table gets an owner column if it doesn't have one. **Reports that existed before this change have no owner and are hidden from everyone** (never listed, `404` by id).
  - The existing restart recovery (`running` → `failed`) still happens.

### Accounts
- **Email** is the login name. It is normalized by stripping surrounding whitespace and lowercasing. It is valid when it is at most 254 characters and matches `^[^@\s]+@[^@\s]+\.[^@\s]+$`.
- **Password:** 8–128 characters, taken exactly as typed (never stripped). Only a scrypt hash is stored, never the password itself.
- **Business name:** stripped, 1–100 characters. **Business address:** stripped, 1–200 characters. One business per account.
- **Role:** `owner` (signed up through the website) or `admin` (created only with the admin CLI). Admins have no business name or address (`null`).
- **Status:** `pending`, `approved` or `rejected`. Admins are always `approved`. A rejection stores a reason.

**User object** (JSON):
```
{"id": int, "email": str, "role": "owner" | "admin", "status": "pending" | "approved" | "rejected",
 "business_name": str | null, "business_address": str | null}
```

**Request object** (JSON, admin endpoints only):
```
{"id": int, "email": str, "business_name": str, "business_address": str,
 "status": "pending" | "approved" | "rejected", "reason": str | null,
 "created_at": "YYYY-MM-DDTHH:MM:SSZ", "decided_at": "YYYY-MM-DDTHH:MM:SSZ" | null}
```
- `created_at` is when the request was last submitted (a re-application resets it).
- `reason` is non-null only when the status is `rejected`.
- `decided_at` is set on approve or reject and cleared on re-application.
- Times are UTC and come from the `now` clock.

### Sessions
- Logging in creates a session with a random token from `secrets.token_urlsafe(32)`. Only a SHA-256 hash of the token is stored.
- **Cookie:** name `session`, attributes `HttpOnly`, `SameSite=Lax`, `Path=/`, `Max-Age=2592000` (30 days), plus `Secure` only when `secure_cookies=True`.
- A session expires 30 days (2,592,000 seconds) after it was created, by the `now` clock. An expired or unknown token counts as not logged in.
- `SameSite=Lax` is the defense against cross-site form posts. All auth and admin POST bodies are JSON, and a body that isn't valid JSON returns 400.

### Error format
As before: every error is JSON `{"error": "<message>"}`, and FastAPI 422 responses become 400. Some 403 responses add extra keys, listed below.

### Auth endpoints
**`POST /api/auth/signup`**, JSON `{"email", "password", "business_name", "business_address"}`
- **Checks, in order** (first failure wins), all 400:
  1. email → `Enter a valid email address.`
  2. password → `Password must be 8-128 characters.`
  3. business name → `Enter the business name (1-100 characters).`
  4. business address → `Enter the business address (1-200 characters).`
- **Existing account with that email:**
  - `pending` or `approved` (any role) → `409 {"error": "An account with this email already exists."}`. Nothing changes.
  - `rejected` → **re-application**: the same account gets the new password, business name and address; status becomes `pending`; reason and `decided_at` are cleared; `created_at` is reset. Then the success response below.
- **Success:** `201 {"status": "pending"}`. No session is created and no cookie is set.

**`POST /api/auth/login`**, JSON `{"email", "password"}`
- Email is normalized as above.
- **Rate limit (checked first):** if this email has 5 or more failed attempts in the last 900 seconds (by `now`), the response is `429 {"error": "Too many login attempts. Try again in 15 minutes."}`, even if the password is right. Attempts are tracked per normalized email, in memory per app. A failed attempt is a wrong password or an unknown email. A successful login clears that email's failures.
- **Unknown email or wrong password:** `401 {"error": "Wrong email or password."}`. The message is identical in both cases. Empty strings count as wrong.
- **Correct password, status `pending`:** `403 {"error": "Your request is still waiting for approval.", "status": "pending"}`. No session.
- **Correct password, status `rejected`:** `403 {"error": "Your request was not approved.", "status": "rejected", "reason": "<reason>"}`. No session.
- **Correct password, `approved`:** `200` with the user object, and the `session` cookie is set.
- Pending and rejected answers are given only after the correct password, so a stranger can't find out an account's status.

**`POST /api/auth/logout`** → `204`. Deletes the current session if there is one, and clears the cookie (`Set-Cookie: session=...; Max-Age=0`). Also `204` when not logged in.

**`GET /api/auth/me`** → `200` with the user object, or `401 {"error": "Not logged in."}`.

### Admin endpoints
All require a logged-in admin. **Not logged in → `401 {"error": "Not logged in."}`. Logged in as an owner → `403 {"error": "Admin access required."}`.**

**`GET /api/admin/requests?status=<s>`**
- `s` is `pending` (default), `approved`, `rejected` or `all`. Anything else → `400 {"error": "status must be pending, approved, rejected or all."}`.
- Returns `200`, a list of request objects for **owner accounts only** with that status, oldest `created_at` first, ties broken by `id` ascending.

**`POST /api/admin/requests/{id}/approve`** → `200` with the updated request object (`status="approved"`, `reason=null`, `decided_at` set).

**`POST /api/admin/requests/{id}/reject`**, JSON `{"reason"}`
- `reason` is stripped and must be 1–500 characters. Otherwise `400 {"error": "Enter a reason for rejecting (1-500 characters)."}`.
- Success → `200` with the updated request object (`status="rejected"`, the stripped `reason`, `decided_at` set).

**Errors for both:**
- An id that isn't an owner account → `404 {"error": "Request not found."}`. This includes admin accounts and non-integer ids (404 or 400).
- The request isn't `pending` → `409 {"error": "This request has already been decided."}`. Nothing changes.
- For reject, the reason check comes after the 404 and 409 checks.

### Report endpoints (changed)
- `POST /api/reports`, `GET /api/reports`, `GET /api/reports/{id}` and `GET /api/reports/{id}/html` all require login. Not logged in → `401 {"error": "Not logged in."}`. The login check comes before every check in `web-report-app.md`.
- A new report is owned by the logged-in user.
- `GET /api/reports` lists only the caller's own reports (newest first, as before).
- `GET /api/reports/{id}` and `/html` for a report owned by someone else, or with no owner → `404 {"error": "Report not found."}`, exactly as for a missing id.
- The report object is unchanged; it doesn't include the owner.
- Everything else in `web-report-app.md` still holds, including the global one-job-at-a-time limit (409). It still applies across all users.
- `GET /api/health` stays public.

### Admin CLI: `review_insights.web.admin`
`main(argv: list[str] | None = None) -> int`, run with `python -m review_insights.web.admin`. There is a `__main__` guard, or an `admin/__main__.py` if it's a package.
- **`create-admin --email E [--db PATH]`**
  - `--db` default `data/app/app.db`; its parent directory is created if missing, and the schema is created or migrated exactly as `create_app` does.
  - Reads the password with `getpass.getpass("Password: ")`, then `getpass.getpass("Repeat password: ")`.
  - Errors (message to stderr, exit code `2`, nothing written):
    - invalid email → `Enter a valid email address.`
    - passwords differ → `Passwords do not match.`
    - invalid password → `Password must be 8-128 characters.`
    - email already used by any account → `An account with this email already exists.`
  - Success → creates an `admin` account with status `approved`, prints `Admin account created for <email>.` to stdout, exits `0`.
- **`reset-password --email E [--db PATH]`**
  - Works for any account. Reads the password the same way and applies the same password checks.
  - Unknown email → stderr `No account with this email.`, exit `2`.
  - Success → stores the new hash, **deletes all of that user's sessions**, prints `Password updated for <email>.`, exits `0`. The account's status is unchanged.
- The email is normalized before use. The password is never printed or logged.

### Frontend
`App` first calls `GET /api/auth/me`.
- **`401` → auth screen.**
  - Two tabs: `login-tab` (text `Log in`) and `signup-tab` (text `Sign up`). The login form shows first.
  - **Login form:** `login-email` (email input), `login-password` (password input), `login-button` (text `Log in`).
    - Submits `POST /api/auth/login` with JSON `{"email", "password"}` exactly as typed. Normalization happens on the server.
    - Any non-2xx → `login-error` shows the response's `error` text. Non-JSON → `Something went wrong. Please try again.`
    - For a `403` with `status="rejected"`, `rejection-reason` additionally shows `Reason: <reason>`, and `login-error` is followed by the text `You can apply again under Sign up.` (anywhere inside `login-error` or right after it, in the auth screen).
    - `200` → the main screen, using the returned user object.
  - **Sign-up form:** `signup-email`, `signup-password` (password input), `signup-business-name`, `signup-business-address`, and `signup-button` (text `Request approval`).
    - Submits `POST /api/auth/signup` with JSON of those four fields exactly as typed.
    - Non-2xx → `signup-error` shows the `error` text, with the same non-JSON fallback.
    - `201` → the form is replaced by `signup-success` with the text `Thanks! Your request was sent. You can log in once it's approved.`
  - There is no client-side validation in this milestone; the server's messages are shown.
  - Buttons are disabled while their request is in flight.
- **`200` → main screen.**
  - A header with `account-email` (the user's email) and `logout-button` (text `Log out`). For owners, `account-business` shows the business name.
  - The existing report page from `web-report-app.md`, with all its `data-testid`s and behavior. `name-input` starts filled with the owner's business name (empty for admins), and the user can change it.
  - The report history loads only after `/api/auth/me` returns 200.
  - `logout-button` → `POST /api/auth/logout`, then the auth screen (login tab).
  - **Admins only:** an `admin-link` button (text `Approval requests`). Owners never see it.
- **Admin panel** (after clicking `admin-link`): `admin-panel` replaces the report page, with a `back-to-reports` button.
  - It calls `GET /api/admin/requests` (pending only) and renders one `request-item` per request, in API order, showing the email, business name, business address and the `created_at` date (`YYYY-MM-DD`).
  - With no pending requests: `No pending requests.`
  - Each item has `approve-button` (text `Approve`), a `reject-reason` text input and `reject-button` (text `Reject`).
  - **Approve** → `POST /api/admin/requests/{id}/approve`.
  - **Reject:** if `reject-reason` is empty after trimming, `request-error` inside that item shows `Enter a reason for rejecting.` and no request is sent. Otherwise `POST /api/admin/requests/{id}/reject` with JSON `{"reason": <trimmed text>}`.
  - After either succeeds, the list is fetched again once.
  - A non-2xx → `request-error` in that item shows the `error` text.
- **Session lost:** if any later API call (reports, admin) returns `401`, the app shows the auth screen (login tab).

### Side effects
- **Backend:** reads and writes only the SQLite file, plus temporary uploads as before. It sends no email.
- **Admin CLI:** writes only the SQLite file.
- **Frontend:** network access only to `/api` routes. The cookie is handled by the browser; the frontend never reads or stores the token (no `localStorage`).

### Test commands
- **Python:** `.venv/bin/python -m pytest tests/ -q`
- **Frontend:** `cd frontend && npm test`

### File layout (no overlap)
- **Developer-owned:** `src/review_insights/web/` (including the new `admin` module), `frontend/src/`, the other frontend files listed in `web-report-app.md`, `README.md` (document sign-up, approval, `create-admin`, `reset-password`), and `pyproject.toml` (if needed).
- **Tester-owned:** `tests/` (e.g. new `tests/test_web_auth.py`; `tests/test_web_api.py` updated as described in AC-35) and `frontend/tests/` (new auth and admin tests; existing tests updated as described in AC-36).

## Acceptance Criteria

### Correct behavior
- AC-1: **Sign-up.** `POST /api/auth/signup` with `{"email":"  Owner@Example.COM ","password":"correct horse","business_name":" Harbor Lane ","business_address":"12 Pier Rd, Seattle, WA"}` → `201 {"status":"pending"}`. No `Set-Cookie`. An admin's `GET /api/admin/requests` then shows one request with `email="owner@example.com"`, `business_name="Harbor Lane"`, `status="pending"`, `reason=null` and `decided_at=null`.
- AC-2: **Pending login.** Logging in with the right password → `403` with the exact pending body, and no session. With the wrong password → `401 Wrong email or password.`
- AC-3: **Approve.**
  - An admin approves the request → `200` with `status="approved"` and `decided_at` set.
  - The owner logs in with `OWNER@example.com` (different case) → `200` with the user object (`role="owner"`, `business_name="Harbor Lane"`), and the `session` cookie is set with `HttpOnly`, `SameSite=Lax`, `Path=/` and `Max-Age=2592000`, without `Secure`.
  - `GET /api/auth/me` → the same user object.
- AC-4: **Reject and re-apply.**
  - The admin rejects with `{"reason":"  Couldn't find this business on Google Maps. "}` → `200`, `status="rejected"` and the stripped reason.
  - Login with the right password → `403 {"error":"Your request was not approved.","status":"rejected","reason":"Couldn't find this business on Google Maps."}`.
  - Signing up again with the same email and new details → `201`. The request is `pending` again, with the new business name, `reason=null` and `decided_at=null`.
  - The old password now fails (401) and the new one gives the pending 403.
- AC-5: **Logout.** `POST /api/auth/logout` → `204` with a cookie-clearing `Set-Cookie`. Then `GET /api/auth/me` → `401`. Reusing the old cookie value directly → `401`.
- AC-6: **Admin CLI.**
  - `admin.main(["create-admin","--email","Admin@Example.com","--db",p])`, with `getpass.getpass` monkeypatched to return `"admin pass 1"` twice → exit `0`, stdout `Admin account created for admin@example.com.`
  - That admin can log in through the API with `role="admin"`, `status="approved"` and null business fields.
- AC-7: **Request list filter and order.**
  - Three owners sign up at clock times 1000, 2000 and 3000. One is approved and one is rejected.
  - `?status=pending`, `approved` and `rejected` each return the right single item.
  - `?status=all` returns all three ordered by `created_at` (1000, 2000, 3000).
  - The admin account itself never appears.
  - Each item's `created_at` matches its clock time in UTC (e.g. 1000 → `1970-01-01T00:16:40Z`).
- AC-8: **Private reports.**
  - Owners A and B (both approved) each upload a report (inline mode, fake extractor).
  - A's `GET /api/reports` lists only A's report.
  - A's `GET /api/reports/{B's id}` and `/html` → `404 Report not found.`
- AC-9: **Legacy reports hidden.**
  - A database built with the milestone-1 schema contains one `done` report. Build it with raw `sqlite3`, using a `reports` table whose columns match the milestone-1 report object plus `html`.
  - After `create_app` on that file, an approved owner's list is empty, and that id returns 404.
  - The app starts without error.
- AC-10: **No plain passwords.** After sign-up, CLI admin creation and a password reset, the raw bytes of the SQLite file (and any `-wal` file) don't contain any of the passwords used, in UTF-8.
- AC-11: **Session expiry.**
  - With a fake `now`, a session made at t=0 still works at t=2,591,999.
  - At t=2,592,000 or later, `GET /api/auth/me` → `401` and `GET /api/reports` → `401`.
- AC-12: **Reset password.**
  - `reset-password` for an approved owner with `"new pass 99"` → exit 0 and `Password updated for <email>.`
  - The owner's existing session cookie → `401`.
  - The old password → `401`, and the new password → `200`.
- AC-13: **Secure cookies.** With `secure_cookies=True`, the login `Set-Cookie` includes `Secure`.

### Invalid input / error behavior
- AC-14: **Sign-up validation.** Each of these returns 400 with the exact message, and no account is created:
  - email `""`, `"plainaddress"`, `"a@b"`, `"a b@c.com"`, or a 255-character valid-looking address
  - passwords of 7 and 129 characters
  - business names `"   "` and 101 characters
  - addresses `""` and 201 characters
  - When several fields are bad, the first in contract order wins: a bad email plus a bad password gives the email message.
- AC-15: **Duplicate sign-up.** Signing up again with a `pending` email, an `approved` email, or the admin's email (in any letter case) → `409 An account with this email already exists.` The existing account's details and password are unchanged.
- AC-16: **Unknown email.** Login with an email that has no account → `401` with exactly the same body as a wrong password.
- AC-17: **Rate limit.**
  - 5 wrong-password attempts for one email, then the correct password → `429` with the exact message.
  - At 900 seconds after the first failure (fake `now`), the correct password works.
  - Another email is unaffected.
  - 4 failures then a success clears the counter, so 4 more failures still don't trigger 429.
- AC-18: **Not logged in.** With no cookie, each of these → `401 Not logged in.`:
  - `GET /api/auth/me`
  - `GET /api/reports`, `GET /api/reports/1`, `GET /api/reports/1/html`
  - `POST /api/reports` with a valid upload (no row is created; check after login)
  - `GET /api/admin/requests`, and approve and reject
  - `GET /api/health` → `200`.
- AC-19: **Owner on admin endpoints.** An approved owner calling `GET /api/admin/requests`, approve or reject → `403 Admin access required.`
- AC-20: **Decision errors.**
  - Approve or reject an unknown id, or the admin's own id → `404 Request not found.`
  - Approving an already approved or rejected request, or rejecting an already decided one → `409 This request has already been decided.`, and the stored status and reason are unchanged.
  - Rejecting with a reason of `"  "` or 501 characters → `400` with the exact message.
- AC-21: **Bad status filter.** `?status=done` → 400 with the exact message.
- AC-22: **Bad JSON.** A non-JSON body or missing fields on signup, login or reject → `400` JSON with an `error` key, never 422.
- AC-23: **CLI errors.** Each exits `2` with the exact stderr message, and no account is created or changed:
  - `create-admin` with mismatched passwords, a 7-character password, an invalid email, or an existing email
  - `reset-password` for an unknown email

### Edge cases
- AC-24: **Password boundaries.** 8 and 128 characters are accepted; 7 and 129 are rejected. A password with leading and trailing spaces works only when typed exactly with them.
- AC-25: **Field boundaries.** A 100-character business name and a 200-character address are accepted. Unicode (`장안설렁탕`, `Bellevue, WA 98005`) is accepted and returned unchanged.
- AC-26: **Email boundary.** A valid email of exactly 254 characters is accepted, and 255 is rejected.
- AC-27: **Rate limit boundary.** 4 failures, then the correct password → `200` (not 429).
- AC-28: **Re-application while pending.** After a rejected owner re-applies (now `pending`), signing up a third time with the same email → `409 An account with this email already exists.`, and the re-applied details are unchanged.
- AC-29: **Approval doesn't log anyone in.** After approval, the owner has no session until they log in.
- AC-30: **Frontend auth screen.**
  - `/api/auth/me` → 401 → `login-tab`, `signup-tab` and the login form are shown, and no `generate-button`.
  - Login → exactly one `POST /api/auth/login` with JSON `{"email","password"}` as typed.
  - A 200 response → the main screen with `account-email`, `logout-button` and `generate-button`, and the history fetch happens after login.
  - Error 401 → `login-error` shows `Wrong email or password.`
  - A pending 403 → its message.
  - A rejected 403 → `login-error` shows `Your request was not approved.`, `rejection-reason` shows `Reason: <reason>`, and the text `You can apply again under Sign up.` is shown.
  - A 500 with an HTML body → `Something went wrong. Please try again.`
- AC-31: **Frontend sign-up.**
  - The sign-up tab shows the four inputs, and `signup-button` has the text `Request approval`.
  - Submit → one `POST /api/auth/signup` with JSON of the four fields.
  - 201 → `signup-success` with the exact text.
  - 409 → `signup-error` shows `An account with this email already exists.`
- AC-32: **Frontend main screen.**
  - An owner from `/api/auth/me` → `account-business` shows the business name, `name-input` is pre-filled with it, and there's no `admin-link`.
  - `logout-button` → one `POST /api/auth/logout`, then the auth screen.
  - A `GET /api/reports` returning 401 later → the auth screen.
- AC-33: **Frontend admin panel.**
  - An admin `/api/auth/me` → `admin-link` is visible.
  - Clicking it → `GET /api/admin/requests` and 2 `request-item`s, each showing the email, business name, address and date.
  - Approve on item 1 → `POST /api/admin/requests/<id1>/approve`, then a re-fetch.
  - Reject with an empty reason → `request-error` shows `Enter a reason for rejecting.` and no POST.
  - Reject with `" Not a restaurant "` → POST with body `{"reason":"Not a restaurant"}`.
  - An empty list → `No pending requests.`
  - `back-to-reports` → the report page.
- AC-34: **Frontend never stores the token.** No call to `localStorage.setItem` or `sessionStorage.setItem` during login (spy on both).
- AC-35: **Existing API behavior is preserved when logged in.** Every criterion in `specs/web-report-app.md` (AC-1 to AC-22) still holds for an approved, logged-in owner. The tester updates `tests/test_web_api.py` only by making its requests as a logged-in approved owner (for example, through a fixture that creates an admin, signs up, approves and logs in). Assertions about behavior don't change, except where this spec changes it: history lists only the caller's reports.
- AC-36: **Existing frontend behavior is preserved when logged in.** Every frontend criterion in `web-report-app.md` (AC-23 to AC-28) still holds once `/api/auth/me` returns an approved owner. The existing frontend tests are updated only to mock that call (and to expect `name-input` pre-filled where that matters). `npm run build` succeeds.
- AC-37: All other existing Python tests still pass unchanged.

## Out of scope
- Password reset by email, email confirmation, or any email sending (passwords are reset by the admin CLI).
- Notifying owners of approval or rejection (they find out by trying to log in).
- Revoking an approved account, deleting accounts, or changing email, business name or address.
- More than one business per account, team members, or more than one admin role.
- Admin access to owners' reports, and showing reports from before this change.
- Sign-up spam protection (CAPTCHA), IP-based rate limiting, and rate limiting on sign-up.
- Hiding whether an email is registered at sign-up (the 409 reveals it; without email sending this is unavoidable).
- HTTPS and hosting (the `secure_cookies` switch is ready for it).
- One-job-at-a-time per user instead of global.
