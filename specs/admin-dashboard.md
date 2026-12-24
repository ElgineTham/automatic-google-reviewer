# Spec: Admin dashboard (totals and recent reports)

Status: approved by the user on December 23, 2026. The live Claude run (Evidence, point 5) was separately approved by the user the same day and made once.

## Goal
The admin can see in a few seconds how the app is doing this month: owners waiting for approval, reports made, and reports that failed and why. It never shows what is inside a report. Every number must be provably right, with evidence the user can check. Extends `specs/web-accounts.md`, `specs/admin-owners-list.md` and `specs/monthly-report-limit.md`.

## Interface Contract

### Counting rules
- **Month:** the current calendar month in Seattle time, by `create_app`'s `now` clock, exactly as in `monthly-report-limit.md`. A report belongs to the month of its `created_at`.
- **Which reports:** every report that belongs to an account, including the admin's own. Reports with no account (made before accounts existed) are never counted or listed.
- `done`, `failed` and `running` are counted by the report's status now. A report is in exactly one of them.
- **Owners:** accounts with role `owner`, counted by status now, not by month.

### API: `GET /api/admin/overview?status=<s>`
- Not logged in → `401 {"error": "Not logged in."}`. An owner → `403 {"error": "Admin access required."}`.
- `s` is `all` (default) or `failed`. Anything else → `400 {"error": "status must be all or failed."}`. It filters only `recent`, never the totals.
```
{"month": "YYYY-MM",
 "owners": {"approved": int, "pending": int, "rejected": int},
 "reports": {"done": int, "failed": int, "running": int},
 "recent": [{"id": int, "account": "owner" | "admin", "business_name": str | null, "email": str,
             "status": "done" | "failed" | "running", "error": str | null,
             "review_count": int, "created_at": "YYYY-MM-DDTHH:MM:SSZ", "finished_at": "YYYY-MM-DDTHH:MM:SSZ" | null}]}
```
- Exactly these keys. `business_name` is the account's, `null` for the admin. A report's restaurant name, file name, HTML, review text, drafts and ticked steps are never returned.
- `recent`: the newest 20 matching reports from any month, newest `created_at` first, ties by `id` descending. `error` is the stored reason for a failed report and `null` otherwise.
- `review_count` is the stored number of reviews in the uploaded file.
- All numbers and rows come from one consistent database snapshot: a report finishing during the request can't appear in two totals or none.
- The number of SQL statements doesn't grow with the number of owners or reports. No side effects and no database schema change.

### Frontend (`frontend/src/App.tsx`, `styles.css`)
- Admins get a header button `dashboard-link` (`Dashboard`), before `Approval requests` and `Owners`. Owners never see it. Only one of the dashboard, approval requests, owners list and report page shows at a time.
- `dashboard-panel` has the heading `Dashboard`, `back-to-reports`, a `refresh-dashboard` button (`Refresh`) and `dashboard-updated` (`Updated 4:05 PM`, Seattle time).
- **Totals.** Each is an element holding a number and its label:

  | testid | Label | Number |
  |---|---|---|
  | `total-pending` | `Waiting for approval` | pending owners |
  | `total-owners` | `Approved owners` | approved owners |
  | `total-done` | `Reports made in <Month>` | done |
  | `total-failed` | `Failed in <Month>` | failed |
  | `total-running` | `Running now` | running |

  The number sits in a child with `data-value="<number>"`. `<Month>` is the English month name of `month`. When any owner is waiting, `total-pending` contains the button `review-requests` (`Review`), which opens the approval panel. When `failed` is above 0, `total-failed` stands out, but never by color alone.
- **Recent reports.** Heading `Recent reports`, and two buttons, `show-all` (`All`) and `show-failed` (`Failed only`), with `aria-pressed`. One `recent-item` per report in API order: `recent-business` (the business name, or `Admin`), `recent-email`, `recent-status` (`Finished`, `Failed` or `Running`), `recent-created` (`Dec 23, 4:05 PM`, Seattle time; the year is added when it isn't the current one), `recent-reviews` (`1 review` or `<n> reviews`) and, for a failed report, `recent-error`.
  - Failure reasons are shown as stored, as plain text. Over 200 characters, the first 200 and `…` are shown, with the full text available from a `show-error` button (`Show all`).
  - Empty list: `recent-empty`, saying `No reports yet.` or, with the filter on, `No failed reports.`
  - A report can't be opened from here.
- **Loading.** Opening the panel, `Refresh` and changing the filter each send one GET. No automatic refreshing. If answers arrive out of order, the latest request wins. Before the first answer: `dashboard-loading` (`Loading...`). On an error, `dashboard-error` shows the server's text or the generic message, and any numbers already shown stay with their old `Updated` time. `401` returns to the login screen.
- On a computer the totals sit in one row and the reports read as a table. At 860 px and narrower they stack. No sideways scrolling at 320 px and up, even with long names, emails and reasons.

### Dates everywhere in the app
- So that the pages agree with each other, dates the app already shows (past reports, approval requests, and the owners list's sign-up and last report) use the Seattle date instead of the UTC date. The `YYYY-MM-DD` format stays. API values stay in UTC.

### Evidence for the user (part of "done")
A folder, `~/Desktop/dashboard-evidence/`, with a plain-language `evidence.html` that opens in Chrome and shows:
1. **Every number checked against the database.** For each total and each owner's month count: the number on the screen, the number from a separate recount, the SQL used, and Match or Mismatch. The recount is written by the test-reviewer from this spec, doesn't use the app's code, and reads the database file directly.
2. **Screenshots** of the real running app: the full dashboard, the failed-only filter, before and after a new report finishes, before and after one fails, and a phone-size view.
3. **A story that can be followed.** Real accounts and reports made through the real website in Chrome (sign up, approve, upload, wait), not rows typed into a database. After every step it shows what the numbers should become and what they became.
4. **A real failure:** a report run with a deliberately invalid Claude key, so that a true failure and its true reason appear. It costs nothing, because Claude rejects the request.
5. **One real success, only with the user's separate yes:** the fictional reviews in `examples/sample_reviews.csv` run through live Claude, since it uses a little AI credit. Without that yes, successes use a fake AI and the page says so.
6. **Test results,** and the deliberate mistakes made in a copy of the code, with which test caught each.
7. **What was not proven.**

It uses a temporary database and fictional accounts. It never reads or changes `data/app/app.db`, and contains no API key, password or private data. It isn't committed.

### Commands and file layout
- Tests: `.venv/bin/python -m pytest tests/ -q` and `cd frontend && npm test`.
- Developer-owned: `src/review_insights/web/`, `frontend/src/`, `README.md`. Tester-owned: `tests/`, `frontend/tests/`. No new dependencies.
- Existing tests may change only where they expect a UTC date that differs from the Seattle date.

## Acceptance Criteria

### Logic (clearly right)
- AC-1: A fixed set of accounts and reports, with every expected number written by hand in the test: 3 approved, 2 pending and 1 rejected owner; this month 4 done, 2 failed, 1 running; last month 3 done and 1 failed; 2 reports with no account; 1 done by the admin (one of the 4) → exactly those totals, and `recent` has 11 rows in the right order.
- AC-2: The same numbers from a second method: over at least 200 randomly generated databases (fixed seeds), the API equals a plain Python recount of the rows, for totals and `recent`, with both filters.
- AC-3: `reports.done + reports.running` equals the sum of every owner's `month_count` plus the admin's `used` from `/api/usage`, for the same data.
- AC-4: Real flow through the API: accept a report (`running` +1), let it finish (`running` −1, `done` +1), then one that fails (`failed` +1, with its reason in `recent`). Sign up, approve and reject move the owner totals the same way.
- AC-5: 25 reports → the newest 20. 19, 20 and 21 give 19, 20 and 20. With `failed`, 21 failures among 60 reports give the newest 20 failures.

### What the dashboard shows
- AC-6: Given an API answer with a different number in every field, each total shows its own number under its own label. No two could be swapped without failing the test.
- AC-7: Rows show the right business, status word, Seattle time, review count and reason, in API order. The admin's own report shows `Admin`.
- AC-8: `Refresh` and each filter button send exactly one GET with the right URL and replace what is shown. The filter doesn't change the totals.
- AC-9: `Review` opens the approval panel, and is absent when nobody is waiting. Switching between all four views always shows exactly one.

### Invalid input / error behavior (clearly wrong must be rejected)
- AC-10: 401 with no login or an expired one, 403 for an owner, 400 for `status=done`, `status=` and `status=FAILED`. None contains any data.
- AC-11: Distinctive values planted in restaurant names, file names, HTML, review text, drafts and password hashes never appear in the response.
- AC-12: A failed refresh keeps the old numbers and old time and shows the error. An answer to an older request never replaces a newer one. A 401 shows the login screen.

### Edge cases
- AC-13: No owners and no reports → all zeros, `No reports yet.`, and no error.
- AC-14: Month edges: a report one second before and one at 00:00 Seattle time on the 1st fall in different months, in winter and in summer.
- AC-15: A report started in the last month and finished in this one counts for last month. One interrupted by a restart moves from `running` to `failed`, with its reason.
- AC-16: Reasons of 200 and 201 characters: only the second is shortened, and `Show all` reveals all of it. A reason or name containing `<script>` shows as plain text.
- AC-17: Dates: `2026-12-24T01:30:00Z` shows as December 23 on every page that shows dates. July uses the summer offset. Results are the same whatever the computer's own time zone is.
- AC-18: 200 owners and 2,000 reports → right totals, with the same number of SQL statements as for 2 owners.
- AC-19: A report finishing while totals are being read is counted exactly once.
- AC-20: All existing tests pass, with only the changes allowed above.

### Proof
- AC-21 (Chrome, by the test-reviewer): the evidence folder exists and meets every point above. Every row says Match, and a deliberately wrong recount shows Mismatch, proving the comparison itself works.
- AC-22 (Chrome): 1280, 861, 860, 360 and 320 px, with no sideways scrolling, visible keyboard focus and no unexpected console errors.

## Out of scope
- AI cost in dollars, charts, trends and comparing months.
- Emails or alerts, automatic refreshing, exporting, and pages beyond the newest 20.
- Opening, deleting or re-running reports from the dashboard.
- Pausing accounts (next step).

## Clarifications (after review, December 23, 2026)
1. "200 characters" means Unicode characters (code points), so an emoji counts as one and is never cut in half.
2. `recent-empty` describes the list on screen: its text follows the filter of the last answer shown, not a filter whose request is still pending or failed.
