# Spec: Redesigned admin dashboard with Claude costs

Replaces the dashboard of `specs/admin-dashboard.md` and the separate Approval requests page. Everything not mentioned here stays as it is.

Status: approved by the user on December 25, 2026, for building and testing only. Committing, pushing and updating the Docker app each need the user's separate yes after they have seen the results.

## Goal
The admin opens one page and sees what needs them (owners waiting, failed reports), how the month is going, how much of each limit is used, and what Claude costs. They can act on it there. It never shows what is inside a report.

**Design source:** the approved mockup, `~/Desktop/dashboard-mockup.html` (sources in `/private/tmp/claude-501/s/916823046076/scratchpad/dash3/`). Its layout, colors, fonts, motion and wording apply unless this spec says otherwise.

## Interface Contract

### Counting rules
- Month, "belongs to an account" and Seattle time: as in `specs/admin-dashboard.md`. A report belongs to the day and month of its `created_at` in Seattle.
- `done` and `failed` count this month's reports. `running` counts **every** report running now, also one started last month.
- **Needs attention:** a failed report that is not handled, was created in the last 14 days (1,209,600 seconds or less), and has no later `done` report by the same account ("later" = higher `created_at`, ties by higher id).

### Claude cost
- Prices are constants in `extractor.py` with the date they were checked, in nano-dollars per token. `claude-haiku-5-5`: input 100, output 500; when a request's input is over 100,000 tokens: input 500, output 2,500 (source: Anthropic's pricing page, December 25, 2026).
- `ClaudeExtractor.cost_nanousd`: running total of every answer this instance received, including answers that were refused, cut off or unreadable. `0` before any call. It becomes and stays `None` after an answer whose model has no known price or whose token counts are missing. Safe when batches run in parallel. A request that fails without an answer adds nothing.
- New table `ai_costs(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, report_id INTEGER, kind TEXT NOT NULL, nanousd INTEGER, created_at TEXT NOT NULL)`; `kind` is `report` or `draft`. One row is saved when a report ends (done or failed; `created_at` is the report's own) and one per reply draft attempt that reached Claude (also when it fails; `created_at` is the current time, `report_id` its report). An extractor without `cost_nanousd` (as in tests) saves no row. Saving a cost never makes a report or draft fail.
- Reports made before this feature have no row: their cost is unknown, never 0.

### Database
At start, adds `ai_costs` and the column `reports.handled_at TEXT` (default `NULL`) if missing. Existing rows are otherwise unchanged. A second start changes nothing.

### API (admin only; 401 and 403 as for the other admin endpoints)

**`GET /api/admin/dashboard`** (new; `GET /api/admin/overview` is removed and returns 404)
```
{"month": "YYYY-MM", "today": 1-31, "days": 28-31,
 "totals": {"done": int, "failed": int, "running": int},
 "cost": {"reports_nanousd": int, "drafts_nanousd": int, "unknown": int},
 "requests": [{"id", "business_name", "business_address", "email", "created_at"}],
 "attention": [Report], "reports": [Report], "latest": [Report],
 "owners": [{"id", "business_name", "email", "month_count", "report_limit"}]}
Report = {"id": int, "account": "owner" | "admin", "owner_id": int, "business_name": str | null, "email": str,
          "status": "done" | "failed" | "running", "error": str | null, "reason": str | null, "handled": bool,
          "review_count": int, "created_at": str, "finished_at": str | null, "day": int | null, "cost_nanousd": int | null}
```
- Exactly these keys. `requests`: every pending owner, oldest first. `attention`: by the rule above, newest first. `reports`: this month's plus any running one, newest first, no cap. `latest`: the 7 newest of any month. Order is `created_at` descending, then `id` descending. `owners`: approved only, highest `month_count / report_limit` first, then name, then id; `month_count` as in the owners list.
- `day` is the Seattle day of the month, `null` for a report from another month. `error` is the stored text for failed reports, otherwise `null`.
- `cost` covers this month's rows; `unknown` counts this month's done or failed reports with no known cost.
- `reason` for failed reports, from the start of the stored text, otherwise `null`:

  | reason | Stored error |
  |---|---|
  | `cut_off` | `Claude's reply was cut off` |
  | `garbled` | `LLM reply`, or `extractor returned` |
  | `refused` | `Claude refused` |
  | `key` | `Claude request failed:` containing `authentication_error` or `permission_error` |
  | `credit` | `Claude request failed:` containing `credit balance` or `billing_error` |
  | `busy` | `Claude request failed:` containing `rate_limit_error` or `overloaded_error` |
  | `connection` | any other `Claude request failed:` |
  | `restart` | `Interrupted by server restart.` |
  | `other` | anything else |

  Checked in this order, `credit` before `key`; matching ignores upper and lower case after the colon.
- One consistent snapshot. The number of SQL statements does not grow with owners or reports. Restaurant names, file names, review text, drafts, HTML and ticked steps are never returned.

**`PUT /api/admin/reports/{id}/handled`**, body `{"handled": true | false}` → 200 `{"id": int, "handled": bool}`. Repeating it is fine. 400 `{"error": "Invalid request."}` for any other body. 404 `{"error": "Report not found."}` when the report does not exist, is not failed or has no account.

**`POST /api/admin/requests/{id}/undo`** → 200 with the same object as approve and reject, now `pending`; `reason` and `decided_at` are cleared and the owner's sessions deleted. Allowed for 600 seconds or less after the decision. Otherwise 409: `This request is already waiting.` when pending, `Too late to undo.` after 600 seconds, `This owner has already made a report.` when they have any report. 404 `Request not found.` for an unknown id or an admin.

Approve, reject (reason of 1-500 characters, which the owner sees) and the limit endpoint are unchanged.

### Frontend
Files: `frontend/src/Dashboard.tsx`, `dashboard.css`, `ticketRail.ts` (drawing code, with Hairline's MIT notice), `frontend/src/fonts/` (copies of the Latin Fraunces Soft and Hanken Grotesk files with their licenses). `App.tsx` keeps the rest. No new npm dependency, and nothing loaded from other websites.

- **Navigation (admin):** a top menu in the new look on every admin page: `dashboard-link` (`Dashboard`), `reports-link` (`Reports`), `owners-link` (`Owners`), `settings-button` (`Reply settings`), `logout-button` (`Log out`). The current page has `aria-current="page"`. An admin lands on the dashboard after login or reload. `admin-link`, the approval panel and `back-to-reports` buttons on admin pages are removed. The inside of the other pages keeps its look, and owners see no change at all.
- **`dashboard-panel`**, with `dashboard-loading`, `dashboard-error`, `dashboard-updated` and `refresh-dashboard` behaving as before: one GET when opened and per refresh, latest request wins, an error keeps the old numbers and time, 401 goes to login. After a refresh in which a running report ended, `dashboard-updated` says so: `Updated 4:05 PM. Harbor Lane Cafe's report finished.` (or `failed.`; for several, `3 reports finished or failed.`).
- **Needs you:** `needs-title` (`4 things need you`, `1 thing needs you`, `Nothing needs you`) counts requests plus attention. Up to 5 cards show, then `needs-more` (`Show all <n>`).
  - `need-request`: business, email, address, how long ago (`today`, `yesterday`, `<n> days ago`, Seattle days). `need-approve` approves at once. `need-reject` opens a reason field (`need-reason`) with `need-reject-confirm` (`Reject`) and `need-cancel`; the field says the owner will see it.
  - `need-failure`: reason in plain words and what to do, `need-see` (`See report`, opens its row below) and `need-handled` (`Handled`).
  - The card changes only after the server says yes; its buttons are disabled meanwhile. An error shows on the card. A 409 or 404 also reloads the data.
  - After approve, reject or Handled: `needs-done` says what happened, with `needs-undo` (`Undo`) for the latest action only. A failed undo shows the server's message there.
- **Ticket rail:** the 7 newest reports, colored by result. Pointing swings a ticket and names it; `ticket-older`, `ticket-newer` and `ticket-caption` do the same by button. Clicking a ticket or the caption opens that report's row; a report outside `reports` cannot be opened, and its caption is plain text. With none: `Reports will hang here as owners make them`.
- **Month card:** heading is the month's name. `total-done`, `total-failed`, `total-running` (each with `data-value`) are filter buttons with `aria-pressed`. `total-cost` shows the month's Claude cost, reports plus drafts, with `Estimate` beside it, and `<n> reports not counted` when `unknown` > 0.
  - The chart has a button per day with one block per report. When a day has more than 12, blocks become three proportional segments. Future days are disabled. Arrow keys, Home and End move; Enter selects.
- **Owners card:** used of limit per owner, first 5 then `Show all <n>`; segments up to a limit of 20, above that one bar. Selecting an owner filters the chart and list to them and opens `Reports a month` (1-100, `−`/`+`, saved with `Save`, `Saved` only after the server's answer, errors shown there) and `Copy email`. `month_count` over the limit shows as is, with a full bar.
- **Recent reports:** this month's list, 8 rows then `Show more` (20 at a time). Search by business, `All`/`Finished`/`Failed`/`Running`, sorting by column. Rows open to: email, reviews in the file, time taken, Claude cost (`Not recorded` when unknown), and for failures the plain reason, the advice, the stored text under `Technical message`, and `Copy a note to the owner`. The admin's own reports show `Admin`, with no copy buttons.
- One set of filters (day, owner, result, search) drives the chart, the totals' pressed state and the list; `Show everything` clears all.
- **Money format:** `$0.00` for 0, `Less than 1¢` below one cent, otherwise dollars rounded half up to cents.
- **Plain reasons:** `cut_off` "Claude's answer was too long and got cut off" / "Ask the owner to try again with fewer days." · `garbled` "Claude's answer came back garbled" / "Trying again usually works." · `refused` "Claude declined to read these reviews" / "Check the file for unusual text, then try again." · `key` "The Claude key was not accepted" / "Check the key on the computer that runs the app. No reports will work until it is fixed." · `credit` "Your Claude account is out of credit" / "Add credit or raise the spending cap. No reports will work until then." · `busy` "Claude was too busy" / "Wait a few minutes, then try again." · `connection` "The app could not reach Claude" / "Check the internet connection, then try again." · `restart` "The app restarted while making this report" / "Ask the owner to make it again." · `other` "Something unexpected went wrong" / "Try again. If it repeats, look at the technical message."
- **Layout and access:** no sideways page scroll from 320 px up. Text contrast at least 4.5:1. Everything works by keyboard with visible focus; focus never drops to the page body after an action. With "reduce motion" on, nothing moves. Text from users is always shown as plain text.

### Commands and file layout
- Tests: `.venv/bin/python -m pytest tests/ -q`; `cd frontend && npm test`; `npm run build`; containers: `RUN_DOCKER_TESTS=1 .venv/bin/python -m pytest tests/test_docker_live.py -q`.
- Developer: `src/review_insights/`, `frontend/src/`, `README.md`. Tester: `tests/`, `frontend/tests/`.
- Tests of the removed endpoint, page and buttons are moved to the new ones; what they checked about counting, privacy, snapshots and dates must still be checked.

## Acceptance Criteria

### Correct behavior (clearly right)
- AC-1: A hand-written set of accounts and reports gives exactly the hand-written answer for every field of the dashboard API.
- AC-2: Over 200 random databases with fixed seeds, the answer equals a separate plain recount of the rows.
- AC-3: `totals.done + totals.running` equals the chart's done and running blocks, and the owners' `month_count` plus the admin's own, when no running report is from last month.
- AC-4: Token counts give exact costs: 1,000 in and 2,000 out → 1,100,000 nano-dollars. Four parallel batches and a plan add up exactly. A finished report's cost appears on its row and in the month.
- AC-5: Approve, reject with a reason, and Handled each work from the dashboard, change the count in `needs-title`, and are undone by `Undo`. After undoing an approval the owner cannot log in; after undoing `Handled` the report is back in the queue.
- AC-6: A failure leaves the queue once that account has a later finished report, and not because of another account's.
- AC-7: Selecting an owner, a day, a result or a search shows the same reports in the chart and the list. `Show everything` restores all.
- AC-8: Changing a limit is saved, and is still there after a reload.
- AC-9: An admin lands on the dashboard and can reach all pages from the menu. An owner's pages are unchanged.
- AC-10: Each stored error text the app can produce maps to its reason.

### Invalid input / error behavior (clearly wrong must be rejected)
- AC-11: All new endpoints give 401 without a login and 403 to an owner, with no data and no change.
- AC-12: `handled` with a missing, text, number or `null` value → 400. A done or running report, an unknown id or a report without an account → 404. Nothing changes.
- AC-13: Undo of a pending request, after 601 seconds, or for an owner with a report → 409 with its exact text, and nothing changes.
- AC-14: An empty reason cannot be sent. 501 characters shows the server's message and keeps the text.
- AC-15: A failed action leaves the card and count as they were and shows why. A failed refresh keeps the old data. A 401 anywhere shows the login screen.
- AC-16: Planted texts in restaurant names, file names, reviews, drafts and HTML never appear in the answer. `<script>` in a business name or error shows as text.
- AC-17: If saving the cost fails, the report still finishes.

### Edge cases
- AC-18: No owners and no reports → `Nothing needs you`, zeros, `$0.00`, an empty rail and no error.
- AC-19: Undo at 600 seconds works. A failure exactly 14 days old is in the queue, one second older is not.
- AC-20: On the 1st, `reports` holds only new ones while `latest` still shows last month's. A report running since last month counts as running, has `day` null and is in the list, not in the chart.
- AC-21: Month edges at midnight Seattle in winter and summer, and months of 28, 29, 30 and 31 days.
- AC-22: Input of exactly 100,000 tokens uses the lower price, 100,001 the higher. An unknown model, or an old report, gives `null` and is counted in `unknown`.
- AC-23: 0, 9,999,999, 10,000,000 and 14,999,999 and 15,000,000 nano-dollars show as `$0.00`, `Less than 1¢`, `$0.01`, `$0.01` and `$0.02`.
- AC-24: Limits of 1, 20, 21 and 100, a count above the limit, a day with 12 and with 13 reports, and 0, 1, 6, 7 and 8 reports in the rail all display correctly.
- AC-25: 200 owners and 2,000 reports: right numbers, the same number of SQL statements as for 2 owners, and the page stays usable.
- AC-26: Two admins acting on the same request: the second gets the 409 message and fresh data.
- AC-27: A database from the version before this one opens with all accounts, reports, limits and drafts intact.

### Proof (test-reviewer)
- AC-28: In real Chrome against the real app: every number on the page equals a separate recount of the database; each action checked in the database; 1280, 1060, 860, 360 and 320 px; keyboard only; reduced motion; contrast measured; no console errors. Screenshots are kept for the user. Made-up accounts, fake Claude, no cost.
- AC-29: All tests pass, including the container tests.

## After the user has seen the results and said yes
1. Commit and push to `main`.
2. Make a backup, then update the Docker app on the Mac and check that its data is intact.
3. The user updates the Windows laptop with the guide's steps 9 (backup) and 10 (update). Claude cannot reach that laptop.

## Out of scope
- A limit on reply drafts, charging owners, or cost per owner.
- Costs of reports made before this version, and exact billing (the Claude Console has the real amount).
- Months other than the current one, automatic refreshing, exporting, and emails.
- Pausing accounts, and a new look inside the Reports, Owners and Reply settings pages.

## Clarifications
1. A failure in the queue that is not in `reports` (it is from last month) has no row to open. Its card has no `need-see`; instead it shows the stored text under `Technical message` on the card itself.
2. After a 409 or 404 on a card, the data reloads but the card stays with the server's message and no action buttons until the next refresh or action, so the message can be read.
3. `handled`: the body is checked (400) before the report is looked up (404).
4. `data-value` is on the `total-*` element itself or a child of it.
5. A model name with a date ending, such as `claude-haiku-5-5-20261001`, has the price of `claude-haiku-5-5`.
6. Drafts of unknown cost are left out of `drafts_nanousd` and not counted in `unknown`, which is about reports only.
7. `Reply settings` opens as its own admin page; its `Close` returns to the page before it.
8. No class name, id or built file name may look like an advert to a content blocker: none equals or starts with `ad`, `ads`, `advert`, `banner`, `sponsor` or `promo` followed by `-`, `_` or nothing.
9. In clarification 2, the buttons go away as soon as the 409 or 404 arrives, whatever happens to the reload. The kept card is cleared by the next refresh or by the next action on any card.
10. **Speed.** At start the database also gets the index `reports_owner_status` on `reports(owner_id, status, created_at, id)` if missing. With 2,000 finished or failed reports holding 125 KB of HTML each, 400 of them needing attention, the dashboard API answers within 2 seconds.
11. **Open owner.** After any new data, the open owner's editor shows the limit from the server, unless the admin has changed the number without saving; then their number stays, and the owner's row shows usage against it as before. `Save` is enabled only when the number differs from the server's latest limit.
12. **Undo of the right decision.** Approve and reject answers already contain `decided_at`. The dashboard sends it back as `{"decided_at": "<value>"}` with undo. When it is given and differs from the stored one: 409 `This decision has changed since.` and nothing changes. Without a body, undo works as before; any other body is 400 `Invalid request.` Checks in order: 400, 404, waiting, changed, too late, has a report. A late answer to an Undo never replaces the message or Undo button of a newer action.
13. The reject field's error disappears when the reason is edited.
14. `41 reports this month` counts only this month's. When the list also holds a report running since last month, the line adds ` and 1 still running from last month` (or `<n>`).
15. A report interrupted by a restart gets no `ai_costs` row: its cost is lost with the restart, so it counts as `unknown`.
16. At 320 px and up, all four menu items are visible without scrolling the menu.
17. The note copied for `credit` and `key` failures asks the owner to wait and never to try again now.
