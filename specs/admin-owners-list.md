# Spec: Admin owners list

Status: approved by the user on December 23, 2026.

## Goal
The admin can see every business owner in one place: who they are, whether they're approved, and how much they use the app. It is read-only and never shows what is in an owner's reports. Extends `specs/web-accounts.md`.

## Interface Contract

### API: `GET /api/admin/owners`
- Same access rules as the other admin endpoints: not logged in → `401 {"error": "Not logged in."}`; logged in as an owner → `403 {"error": "Admin access required."}`.
- `200` with a list holding one object per account with role `owner`, whatever its status. Admin accounts never appear. No owners → `[]`.
```
{"id": int, "email": str, "business_name": str, "business_address": str,
 "status": "pending" | "approved" | "rejected", "reason": str | null,
 "created_at": "YYYY-MM-DDTHH:MM:SSZ",
 "report_count": int, "last_report_at": "YYYY-MM-DDTHH:MM:SSZ" | null}
```
- Exactly these keys. In particular: no password hash, restaurant names from reports, review text or report ids.
- `id` to `created_at` have the same meaning as in the request object of `web-accounts.md`.
- `report_count` counts that owner's reports with status `done`. Running and failed ones don't count. `last_report_at` is the newest `created_at` among those counted, or `null` when there are none.
- Reports without an owner count for nobody.
- Order: newest `created_at` first, ties by `id` descending.
- Counts come from one grouped query, not one query per owner. No parameters; unknown query parameters are ignored.
- Side effects: none. No database schema change.

### Frontend (`frontend/src/App.tsx`, `styles.css`)
- Admins get a second header button, `owners-link` (text `Owners`), next to `admin-link`. Owners never see it.
- Clicking it shows `owners-panel` in place of the report page or the approval panel, and `admin-link` switches back the other way. Only one of the three shows at a time. Each opening fetches fresh data with exactly one `GET /api/admin/owners`.
- The panel has the heading `Owners`, a `back-to-reports` button that returns to the report page, and:
  - `owners-summary`: `<n> owners: <a> approved, <p> waiting, <r> rejected`, with `1 owner:` when there is one.
  - One `owner-item` per owner, in API order, containing `owner-business`, `owner-address`, `owner-email`, `owner-status`, `owner-signed-up` (`YYYY-MM-DD`), `owner-reports` (`No reports`, `1 report` or `<n> reports`) and `owner-last-report` (`YYYY-MM-DD`, or `Never`).
  - Status words: `Approved`, `Waiting` (pending) and `Rejected`. Status is never shown by color alone. A rejected owner also shows `owner-reason` with the reason; other owners don't have that element.
- Before data arrives: `owners-loading` (text `Loading...`). An empty list: `owners-empty` (text `No owners yet.`) and no summary.
- A non-2xx answer shows the server's error text in `owners-error`, or `Something went wrong. Please try again.` if there is none or the network fails. `401` returns to the login screen, as elsewhere. An answer that arrives after the panel is closed changes nothing.
- On a wide screen it reads as a table with column headings (Business, Email, Status, Signed up, Reports, Last report). At 860 px and narrower, each owner is a stacked card with labels. No sideways scrolling at 360 px, even with a 100-character unbroken business name.
- All text is rendered as plain text. Emails and addresses are not links.

### Commands and file layout
- Tests: `.venv/bin/python -m pytest tests/ -q` and `cd frontend && npm test`.
- Developer-owned: `src/review_insights/web/`, `frontend/src/`, `README.md` (one or two sentences about the list).
- Tester-owned: `tests/`, `frontend/tests/`.
- No new dependencies.

## Acceptance Criteria

### Correct behavior (clearly right)
- AC-1: Three owners (pending, approved, rejected with a reason) and one admin → 3 objects with the exact keys above, newest sign-up first, `reason` set only for the rejected one.
- AC-2: An owner with 2 finished, 1 failed and 1 running report → `report_count == 2`, and `last_report_at` is the newer finished report's `created_at`, even when the failed one is newer.
- AC-3: Two owners' reports are counted separately. A report with no owner and a report made by the admin add to no one's count.
- AC-4: Frontend: an admin sees both buttons. `Owners` makes one GET and shows the summary and rows in API order with the right words, dates and counts. Closing and reopening makes a second GET.
- AC-5: Frontend: switching between `owners-link`, `admin-link` and `back-to-reports` always shows exactly one of the three views.

### Invalid input / error behavior (clearly wrong must be rejected)
- AC-6: No cookie, or an expired session → `401`. An approved owner → `403`. Neither answer contains any owner data.
- AC-7: The response never contains the password hash, a report's restaurant name, its file name or any review text, checked with distinctive values in the database.
- AC-8: Frontend: a 500 with an error text shows that text. A network failure or an answer that isn't a list shows the generic message. A 401 shows the login screen. An owner's page has no `owners-link`.
- AC-9: `POST /api/admin/owners` changes nothing and returns a 4xx error.

### Edge cases
- AC-10: No owners → `[]`, `owners-empty`, and no summary.
- AC-11: Counts of 0, 1 and 2 give `No reports`, `1 report` and `2 reports`. With 0, the last report is `Never`.
- AC-12: Two owners with the same `created_at` → the higher `id` first.
- AC-13: A rejected owner who applies again shows as `pending`, with `reason == null` and the new sign-up date.
- AC-14: A business name of `<b>x</b> & "Phở"` comes back unchanged from the API and shows as literal text on the page.
- AC-15: 200 owners with 3 finished reports each → all counts are right, and the number of SQL statements is the same as for 2 owners.
- AC-16: All existing tests pass unchanged.
- AC-17 (checked in Chrome by the test-reviewer): readable at 1280 px and 360 px, with no sideways scrolling using long names and emails, visible keyboard focus, and no console errors.

## Out of scope
- Pausing, deleting or editing accounts, and resetting passwords from the page.
- The recent reports view with failures, and monthly limits (next steps).
- Search, sorting, filters and pages. Worth adding once there are more than about 50 owners.
- Opening an owner's reports.
- Linking the 13 older reports that have no owner.
