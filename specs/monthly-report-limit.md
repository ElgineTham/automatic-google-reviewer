# Spec: Monthly report count and limit

Status: approved by the user on December 23, 2026.

## Goal
Each owner can make 5 reports a month, so no one can use up the AI credit. Owners see how many they have left. The admin sees each owner's count for the month and can change any owner's limit. Extends `specs/web-accounts.md`, `specs/web-report-app.md` and `specs/admin-owners-list.md`.

## Interface Contract

### Rules
- **Month:** a calendar month in Seattle time (`America/Los_Angeles`, including daylight saving). It starts at 00:00 on the 1st.
- **Used:** the owner's reports with status `done` or `running` whose `created_at` falls in the current month. Failed reports, including ones interrupted by a restart, never count.
- **Limit:** a whole number from 1 to 100 per owner, 5 unless the admin changed it. Unused reports don't carry over.
- **Remaining:** `limit - used`, never below 0. Lowering a limit below what was used deletes nothing; it only blocks new reports.
- Admin accounts have no limit. Reply drafts are not limited.
- Reports already made this month count from the day this ships. Reports without an owner count for nobody.
- The current time, and every report's `created_at` and `finished_at`, come from `create_app`'s `now` clock (real time by default).

### Database
- `users` gains `report_limit INTEGER NOT NULL DEFAULT 5`, added on startup when missing. Existing data is untouched, and starting twice is safe.

### API
**`GET /api/usage`** (any logged-in user; otherwise `401 {"error": "Not logged in."}`)
- Owner → `200 {"used": int, "limit": int, "remaining": int, "resets_on": "YYYY-MM-DD"}`. `resets_on` is the 1st of next month.
- Admin → the same with `limit` and `remaining` `null`; `used` counts the admin's own reports.

**`POST /api/reports`** (changed)
- New check after login and field validation, and before the "already being generated" check, file conversion and any AI call. An owner with nothing remaining gets `429` with
  `{"error": "You've used all <limit> reports for <Month>. You can make more on <Month D>."}`, for example `You've used all 5 reports for December. You can make more on January 1.` With a limit of 1 it says `You've used your 1 report for December. ...`.
- Nothing is stored and no AI call is made on `429`.
- The limit is never exceeded, even when requests arrive at the same time. A request refused for any reason uses nothing.

**`GET /api/admin/owners`** (changed): each object gains two keys after `last_report_at`: `month_count` (int, "used" above) and `report_limit` (int). Everything else is unchanged, including the constant number of SQL statements.

**`PUT /api/admin/owners/{id}/limit`** with `{"limit": int}`
- `401` and `403` as on the other admin endpoints. Then an id that isn't an owner account (unknown, an admin or not a number) → `404 {"error": "Owner not found."}`. Then a missing or invalid limit, or a body that isn't a JSON object → `400 {"error": "Enter a whole number from 1 to 100."}`. Booleans, decimals (including `5.0`) and text are invalid.
- `200` with the updated owner object, in the same shape as the list. Works for any status and takes effect immediately.

### Frontend
**Owner's report page**
- `usage-note`, next to the Generate button: `<n> of <limit> reports left this month.` At 0: `You've used all <limit> reports for this month. You can make more on <Month D>.` (`your 1 report` when the limit is 1).
- At 0 the Generate button is disabled.
- Loaded with one `GET /api/usage` when the page opens, and again after a report is accepted, finishes or fails, and after a `429`. A `429` shows its error text where other submit errors appear.
- If usage can't be loaded, there is no note and the button works as before; the server still enforces the limit. A `401` returns to the login screen.
- Admins never see `usage-note` and send no `/api/usage` request.

**Owners panel**
- Under each owner's report count: `owner-month` with `<month_count> of <report_limit> this month`, and a `change-limit` button (text `Change limit`). When the count is at or above the limit it also says `Limit reached`.
- `change-limit` opens, in that row only, `limit-input` (a number field labelled `Reports per month`, filled with the current limit), `save-limit` (`Save`) and `cancel-limit` (`Cancel`). Enter saves and Escape cancels. Keyboard focus moves to the field on opening and back to `change-limit` on closing.
- Anything but a whole number from 1 to 100 shows `Enter a whole number from 1 to 100.` in `limit-error`, with no request. Otherwise it sends one PUT, with Save disabled while it runs. On success the row shows the returned values without reloading the list. On failure `limit-error` shows the server's text or the generic message, and the field stays open. A `401` returns to the login screen.
- The table and card layouts and the no-sideways-scrolling rule still hold.

### Commands and file layout
- Tests: `.venv/bin/python -m pytest tests/ -q` and `cd frontend && npm test`.
- Developer-owned: `src/review_insights/web/`, `frontend/src/`, `README.md`, `pyproject.toml` (add `tzdata`, so Seattle time works on servers without time zone data; no other dependency).
- Tester-owned: `tests/`, `frontend/tests/`.
- Existing tests may change only to: add the two new keys to the owners object; answer `/api/usage` in frontend mocks; or raise the limit for a test owner who makes more than 5 reports. The rules they check stay the same.

## Acceptance Criteria

### Correct behavior (clearly right)
- AC-1: A new owner → usage `0, 5, 5`. After one finished report → `1, 5, 4`. The database default is 5 for new and existing owners.
- AC-2: The 5th report in a month succeeds. The 6th → `429` with the exact message, no new row, and no extractor created or called.
- AC-3: At 4 of 5 with a failed report → still 4, and another can be made. A running report counts at once.
- AC-4: The admin sets the limit to 6 for an owner at 5 → `200` with `report_limit == 6`, and that owner's next report works. Other owners keep 5.
- AC-5: `month_count` in the owners list equals `used` for each owner, and `report_count` still counts all finished reports ever.
- AC-6: An admin can make more than 5 reports in a month, and usage shows `limit == null`.
- AC-7: Frontend: `usage-note` text for 5, 1 and 0 remaining, the button disabled at 0, and a refresh after accept, finish, failure and 429.
- AC-8: Frontend: changing a limit from 5 to 8 sends one PUT with `{"limit": 8}` and updates only that row. Cancel and Escape send nothing.

### Invalid input / error behavior (clearly wrong must be rejected)
- AC-9: `limit` of `0`, `101`, `-1`, `5.0`, `"5"`, `true`, `null`, missing, or a body of `[]` or invalid JSON → `400`, and the limit is unchanged. `1` and `100` work.
- AC-10: `PUT .../limit`: no login → 401; an owner, even for their own id → 403; unknown id, `abc` or the admin's id → 404, even with an invalid body.
- AC-11: At the limit, a form with an invalid field → `400` as before, not `429`. At the limit while another report is being made → `429`, not `409`.
- AC-12: Frontend: `""`, `0`, `101`, `2.5` and `abc` show `limit-error` and send nothing. A failed PUT keeps the field open with the error.
- AC-13: Frontend: if usage fails to load, Generate stays enabled and there is no note.

### Edge cases
- AC-14: Month edges in Seattle: a report at `2026-12-31T23:59:59` Seattle time (`2027-01-01T07:59:59Z`) counts for December, and one a second later counts for January. The same check in July uses the 7-hour offset. `resets_on` in December is `2027-01-01`.
- AC-15: An owner at 5 of 5 in December has 5 remaining at the start of January.
- AC-16: At 4 of 5, two reports submitted at the same time → at most one is accepted.
- AC-17: Limit lowered from 5 to 2 for an owner at 4 → `remaining == 0`, `429` with "all 2 reports", and the old reports still open.
- AC-18: A database from before this change starts, keeps all its rows and gives every owner 5. Starting again changes nothing.
- AC-19: A report left running when the server stops becomes failed on restart and stops counting.
- AC-20: With 200 owners, the owners list still uses the same number of SQL statements as with 2.
- AC-21: Existing tests pass, with only the changes allowed above.
- AC-22 (checked in Chrome by the test-reviewer): the full flow with a real server and temporary database, at 1280, 861, 860 and 360 px. Reach the limit as an owner, raise it as the admin, then make another report. Focus and Enter/Escape work, with no sideways scrolling and no console errors.

## Out of scope
- Limiting or counting reply drafts, and measuring AI cost.
- Paid plans, carrying over unused reports, different periods, and changing the default of 5 from the page.
- Emails when an owner reaches the limit, and a button for owners to ask for more.
- Pausing accounts, dashboard totals and the recent reports view.
