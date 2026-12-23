# Spec: Dining room report

Status: approved by the user on December 23, 2026.

## Goal
Every new report uses the dining room design: each written comment is a guest at a topic table, and the owner can hear them, replay the period, search, and tick off fixes. It must work for any restaurant, from no reviews to thousands, and ticks made in the web app are saved to the account. Visual and wording reference: `specs/dining-room-report-mockup.html`. Where this spec and the mockup differ, this spec wins.

## Interface Contract

### 1. Data (Python package `review_insights`)
- New frozen dataclass, exported at the top level: `ReportReview(date: datetime.date, rating: int, text: str, mentions: tuple[Mention, ...])`.
- `Report` gains a last field `reviews: tuple[ReportReview, ...]`, declared `field(default=(), compare=False)`.
- `Issue` and `Strength` each gain a last field `evidence_ids: tuple[int, ...]`, declared `field(default=(), compare=False)`.
- `build_report` fills `reviews` with **every** review in the period, in input order, including star-only ones (`text=""`, `mentions=()`). `mentions` are what extraction returned for that review, in order.
- `assemble_plan` fills `evidence_ids` with the ids the item kept after its existing kind filtering, in draft order. Evidence id `k` is the `k`-th mention, counting from 1, over `report.reviews` in order and then mention order.
- Unchanged: signatures, prompts, number of AI calls, counts, plan rules, CLI options and exit codes. Rendering makes no AI call.

### 2. `render_html(report: Report) -> str`
Pure and deterministic. Raises `InputError` if `len(report.reviews) != report.total`. This design replaces the old one; no second renderer is kept.

**Page rules**
- One self-contained HTML5 file, starting `<!DOCTYPE html>`. No `src`, `href` or CSS `url()` except `data:`.
- Exactly two `<script>` elements, neither with `src`:
  1. `<script type="application/json" id="report-data">`: the data below. `<`, `>`, `&`, U+2028 and U+2029 are written as `\uXXXX`.
  2. The page script. Its bytes are identical in every report.
- A `<meta http-equiv="Content-Security-Policy">` before any style or script, with exactly these directives: `default-src 'none'; script-src 'sha256-<hash of the page script>'; style-src 'unsafe-inline'; font-src data:; img-src data:; base-uri 'none'; form-action 'none'`.
- No inline event handler attributes. The script never uses `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval` or `Function`.
- All text from reviews, the user or the AI is HTML-escaped in markup.

**`report-data` JSON**
```
{"start": "YYYY-MM-DD", "days": int, "total": int, "sum": int, "per_face": int, "steps": int, "id": str,
 "reviews": [{"date": "YYYY-MM-DD", "rating": int, "text": str}],
 "guests":  [{"review": int, "category": str, "kind": "complaint"|"praise", "quote": str, "issues": [int], "strengths": [int]}]}
```
- `reviews` follows `report.reviews`. `days` is the period length. `sum` is the sum of ratings. `steps` is the number of step checkboxes.
- `guests` has one entry per distinct (review, category, kind). `review` is a 0-based index into `reviews`.
- `issues` holds 0-based indexes into `plan.priority` and `strengths` into `plan.strengths`, ascending, for items whose `evidence_ids` include any of that guest's mentions. Both are `[]` when `plan` is `None`.
- `quote` is the guest's first mention. If that mention supports no priority issue but a later one does, it is the first one that does.
- `guests` order: tables in topic order, complaints before praise, then lowest issue index (none last), then `review`.
- `id`: first 16 hex characters of the SHA-256 of the same JSON without `id`. It is used as the browser storage key.

**Topic order:** complaint count plus praise count, highest first; `Other` always last; ties by first appearance in `report.praise`, then `report.complaints`. (Same rule as today.)

**Busy restaurants:** `per_face` is the smallest integer `k >= 1` such that no (category, kind) row needs more than 60 faces, where a row needs `ceil(count / k)`. The same `k` applies to the whole report. Each face stands for up to `k` consecutive guests of its row. When `k > 1`, `id="scale-note"` says `Each face is up to <k> guests.`; otherwise that element is absent. Written counts are always true review counts.

**Required elements**
- `restaurant-name` (exact name), `period` (two `<time>` elements, same format as today), `avg-rating` (2 decimals or `N/A`), `count-total`, `count-positive`, `count-neutral`, `count-negative` (plain integers).
- `id="topics"`: one `class="topic"` element with `data-category` per category in `praise` or `complaints`. Absent if there are none. Inside each, complaints first and then praise: a `class="category"` element with `data-kind`, `data-category` and `data-count`, only when that count is above 0. It contains one `<button class="seat" data-guests="...">` per face, with space-separated indexes into `guests`.
- Price/Value is shown as "Price" and Other as "Everything else". Data attributes keep the original names.
- With a plan: `summary-text`; `priority-issues`, or `no-priority-message` inside it when empty; `watch-list`; `strengths`; `restaurant-type` with `data-source`. Issue and strength elements keep their current classes, data attributes, titles, step lists (`<ul>`, one `<li>` per sentence, same splitting rules) and `<blockquote>` quotes.
- Each `<li>` in a priority issue holds `<label><input type="checkbox" data-step="n">`. `n` runs from 0 across all priority issues in page order. Watch issues and strengths have no checkboxes.
- Severity words `Urgent`, `Important` and `Minor`, as today. Color is never the only signal: faces frown or smile.
- With `total == 0`: `empty-message` is present, and `topics`, `timeline` and `next-rating` are absent.
- `seat-note` says `<seated> of <total> reviewers have a seat.` followed by a sentence explaining that the rest left only stars or mentioned none of these topics. `<seated>` counts distinct reviews in `guests`.

**Next rating (`id="next-rating"`, replaces the fixed "14 guests")**
- With `S` = sum and `N` = total: target in tenths `T = floor(10*S/N) + 1`. If `T >= 50` or `N == 0`, the element is absent.
- `n = ceil((T*N - 10*S) / (50 - T))`, in integer arithmetic. The element has `data-target` (e.g. `4.0`) and `data-guests="<n>"`.
- The heading says `<n> happy guests would bring this report's average to <target>`, or `1 happy guest would...`.
- At most 20 chairs. When `n > 20`, each chair is `ceil(n / 20)` guests, the last chair completes exactly `n`, and a line says how many guests each chair is.
- **Clarification 2.** If the average as displayed (2 decimals) is already at or above `T/10`, use `T + 1` instead, before the `T >= 50` check. The box therefore never names a target the page already shows.
- Each chair is an element with `class="chair"` and `data-guests="<guests this chair adds>"`. The values add up to exactly `n`.

**Timeline (`id="timeline"`):** bars cover 1 day each for periods up to 31 days, 7 days up to 182, and otherwise `ceil(days / 26)`. Bars split 3 stars or fewer from 4 or 5. Each bar is an element with `class="bin"`, `data-low="<reviews with 3 stars or fewer>"` and `data-high="<reviews with 4 or 5>"`, in date order starting from the first day. Its button says `Replay the reviews`.

**Without the script** (script blocked, or printing): every priority issue, strength and quote is readable, all seats are visible, and script-only controls are hidden.

**Interactions** (behavior as in the mockup)
- Pick a face by click, arrow keys, `Next guest` or its table: shows the full review with the quote highlighted, stars, date and topic. A face with several guests steps through them.
- Everyone / Unhappy / Happy filter; word search (case-insensitive, counts distinct reviewers who have a seat; with no match it says `No seated guest said “<word>”.`); jump between tables for the same reviewer.
- Replay, pause and drag the timeline: seats, table counts and the average match the reviews up to that day.
- "What to do about it" opens the first linked issue. "See these guests in the room" lights exactly that item's guests.
- When every step of an issue is ticked, it is marked Done. A guest is shown as handled when all their linked issues are done. A note says the Google rating only moves when new reviews come in.
- `prefers-reduced-motion` turns off all animation and the opening sequence; everything still works.
- The opening fill never hides guests for more than 3 seconds and is skipped if the page opens in a background tab.

**Saving ticks**
- Opened as a file: `localStorage`, keyed by `id`. If storage is blocked, ticks still work and `id="unsaved-note"` says they won't be kept in this tab.
- Inside a frame, the page posts `{"type": "review-insights:ready"}` to its parent once, and `{"type": "review-insights:steps", "done": [ints], "loaded": bool}` after each change. It accepts `{"type": "review-insights:load", "done": [ints]}` only when `event.source === window.parent`, ignores invalid values, and does not echo a load back. Every `steps` message also carries `"loaded": true|false`: whether the page has received a valid `load` yet. Messages never contain review text.

**Fonts and size:** Fraunces Soft and Hanken Grotesk (both SIL Open Font License, license texts shipped) replace the old fonts, embedded by the same rule as today: Latin always; Latin Extended and Vietnamese only when the report's text needs them. The CSS, script, fonts and markup of the noodle shop sample total under 260,000 bytes. Review text has no added limit beyond the existing 5 MB upload.

**Print:** seats in full color, every priority issue, watch list and strength titles. Interactive controls, the timeline and the reading card are hidden. The sample prints on 3 pages.

### 3. Web app
- New table `report_steps(report_id INTEGER, step INTEGER, PRIMARY KEY (report_id, step))`, created on startup without touching existing data.
- `GET /api/reports/{id}/steps` → `200 {"done": [ints ascending]}`.
- `PUT /api/reports/{id}/steps` with `{"done": [ints]}` replaces the whole list → `200` with the saved list, sorted and without duplicates. Each value must be an integer (not a boolean) from 0 to 999, else `400 {"error": "Invalid steps."}` and nothing changes. A body that isn't a JSON object → `400 {"error": "Invalid request."}`.
- Both, checked in this order: not logged in → `401 Not logged in.`; missing, malformed or someone else's id → `404 Report not found.`; not finished → `409 Report is not ready.`; then body checks.
- `GET /api/reports/{id}/html` adds the headers `Content-Security-Policy: sandbox allow-scripts` and `X-Content-Type-Options: nosniff`. A report opened in its own tab therefore can't reach the app's login or data. The body is unchanged.
- `report-frame` uses `sandbox="allow-scripts"`, never with `allow-same-origin`.
- The app listens only to messages whose `event.source` is that frame's window. On `ready` it loads the steps and sends `load`. On `steps` it sends one PUT at a time, always ending with the latest list. If loading or saving fails, `steps-error` shows `Couldn't save your ticks. Try again.` or `Couldn't load your ticks.` Leaving a report drops its listener.
- **Never lose saved ticks (clarification 1).** Until the saved list has loaded, a `steps` message must not cause a PUT of that list alone. The app first gets the saved list (retrying the GET if the earlier one failed), then sends `load` and one PUT with the union of the saved and newly ticked steps. If that GET fails too, nothing is saved and `steps-error` shows `Couldn't load your ticks.` A `steps` message with `"loaded": false` that arrives after the app has sent `load` is also merged with the latest saved list, never used to replace it: one PUT with the union, then a new `load` with it.

### 4. Commands and file layout
- Tests: `.venv/bin/python -m pytest tests/ -q` and `cd frontend && npm test`. No test calls the real API.
- Developer-owned: `src/review_insights/` (including new `report.css`, `report.js` and font files as package data), `pyproject.toml`, `README.md`, `frontend/src/`.
- Tester-owned: `tests/`, `frontend/tests/`.
- README changes: describe the new report, and say that report files contain every written review from the period.

### 5. What this replaces in `specs/review-insights.md` and `specs/web-report-app.md`
- Replaced: Amendment 6's page order, colors, fonts, expandable rows, featured quote, topic rows and bars (AC-87, 88, 93, 95, 98 to 104); the quotes inside `category` elements (AC-14); the ban on `<script>` and `<input>` (AC-38, 76, 97), which becomes the page rules above; and `sandbox=""`.
- Kept: everything else, including escaping, dates (AC-94), step splitting (AC-90), topic order (AC-92, order part) and severity words (AC-89).
- Existing tests may change only for replaced rules, or to give hand-built `Report`s matching `reviews`.

## Acceptance Criteria

### Correct behavior (clearly right)
- AC-1: `build_report` over three in-period reviews (one star-only) and one outside gives `len(report.reviews) == 3` in input order. The star-only one has `text == ""` and `mentions == ()`.
- AC-2: `reviews` is the same for `concurrency` 1, 4 and 16. AI call counts are the same as before.
- AC-3: An issue drafted with ids `[3, 1, 2]`, where 2 is praise, has `evidence_ids == (3, 1)`.
- AC-4: One review with two Food complaints and one Food praise gives two guests: one complaint, one praise.
- AC-5: A guest whose first Food complaint supports no priority issue and whose second supports issue 0 shows the second quote, with `issues == [0]`.
- AC-6: For every priority issue and strength, the number of distinct reviews among its guests equals `review_count`.
- AC-7: For every `category` element, `data-count` equals its number of guests, and its `data-guests` values together list each of those guests exactly once, in order.
- AC-8: `S=586, N=150` → `data-target="4.0"`, `data-guests="14"`. `S=9, N=2` (4.5) → `4.6`, `1`. `S=4, N=1` → `4.1`, `1`.
- AC-9: Priority issues with 2, 3 and 1 steps give `data-step` 0 to 5 in page order and `steps == 6`.
- AC-10: The CSP hash equals the page script's real SHA-256. Two different reports have the same page script, and rendering twice gives identical output.
- AC-11: `PUT {"done": [4, 1, 4]}` → `200 {"done": [1, 4]}`, and GET returns the same after the app restarts. `PUT {"done": []}` clears it.
- AC-12: Frontend: on `ready` from the frame, the app does one GET and posts `load` with the list. On `steps` it does one PUT with that list. Three quick `steps` messages end with the last list saved.
- AC-13: `/html` responses carry both new headers, for old saved reports too, with the body unchanged.

### Invalid input / error behavior (clearly wrong must be rejected)
- AC-14: `render_html` with `total=2` and one entry in `reviews` raises `InputError`.
- AC-15: A review, name, title, step or quote containing `</script><script>alert(1)</script>`, `<!--`, `"onmouseover=` or U+2028 adds no element, and still parses back from `report-data` to the exact text. The page has exactly two `<script>` elements.
- AC-16: The page script contains none of the forbidden calls, and the page has no `on...=` attributes.
- AC-17: `PUT` with `[-1]`, `[1000]`, `[1.5]`, `["1"]`, `[true]`, `"x"`, or no `done` → `400`, and the saved list is unchanged. `[0]` and `[999]` are accepted.
- AC-18: Steps endpoints: no login → 401; another owner's report, an unknown id or `abc` → 404; a running or failed report → 409. An invalid body for someone else's report is still 404.
- AC-19: Frontend: messages from any other window, of an unknown type, or with a `done` that isn't a list of integers cause no request. A failed PUT or GET shows `steps-error`.
- AC-19b: Frontend: saved list `[1, 2]`, and `steps` `[6]` arrives before the GET answers → one PUT with `[1, 2, 6]` and a `load` with the same. If the first GET failed, `[6]` triggers a new GET, then the same result. If that GET fails too, there is no PUT.
- AC-19c: Frontend: after `load` `[1, 2]` was sent, `steps` `{"done": [6], "loaded": false}` → one PUT and one new `load`, both `[1, 2, 6]`. `{"done": [6], "loaded": true}` → one PUT with `[6]`.
- AC-19d: Page script, run in jsdom on a fixture page: `ready` is posted once; `load` from any other source is ignored; invalid `load` values are ignored; a valid `load` ticks exactly those boxes and posts nothing; a tick posts only `type`, `done` and `loaded`; as a file, ticks survive a reload through `localStorage`; with storage blocked, `unsaved-note` shows and ticking still works; dragging the chairs to the end reaches exactly `n`.

### Edge cases
- AC-20: `total == 0`, with and without a plan: `empty-message`, `N/A`, no `topics`, `timeline` or `next-rating`, and no crash.
- AC-21: `plan=None` with reviews: topics are present, no plan ids or checkboxes, `steps == 0`, and every guest has empty `issues` and `strengths`.
- AC-22: Row counts of 60 → `per_face == 1` and no `scale-note`. 61 → 2, with 31 faces. 121 → 3, with 41 faces.
- AC-23: Average 4.89 has a target of `4.9`. Averages 4.90 and 5.00 have no `next-rating`. `S=1469, N=300` (shown as 4.90) has none. `S=1199, N=300` (shown as 4.00) targets `4.1`, not `4.0`.
- AC-24: `n == 20` gives 20 chairs of one guest. `n == 21` gives 11 chairs of up to 2, ending at exactly 21.
- AC-25: Periods of 1, 31, 32, 182, 183 and 3650 days give 1, 31, 5, 26, 23 and 26 bars. Their totals add up to `total`.
- AC-26: All reviews star-only: no `topics`, `seat-note` begins `0 of <total>`, and the average is correct.
- AC-27: An English report has 2 `@font-face` rules. A review containing `Phở` adds the needed ones. The fonts, licenses, CSS and script are in a built wheel.
- AC-28: Existing database: the app starts, old reports stay listed and open with byte-identical HTML, and their steps list is `[]`.

### Checked in Chrome by the test-reviewer
- AC-29: Matches the mockup at 1280 px and 360 px. No sideways scrolling, even with a 200-character word. No console errors.
- AC-30: Every item under Interactions works, including by keyboard, and faces with several guests step through all of them.
- AC-31: Ticks survive a reload as a file and, in the web app, after logging out and in. In the app's separate tab, the page works and shows `unsaved-note`.
- AC-32: With scripts blocked, all advice is readable. With reduced motion, nothing animates.
- AC-33: The sample prints on 3 pages. A report with 2,000 reviews opens and responds to clicks without a visible freeze.

## Out of scope
- Converting the 12 finished reports already saved. They keep the current design and still open. They didn't store which review each comment came from, so getting the new design means uploading the file again, which uses AI credit.
- Saving ticks from the separate-tab view, syncing ticks between accounts, and notes on steps.
- A redesign of the web app itself, hosting, and sharing links.
- Changing the AI prompts, categories or model.
- Translating the report's own wording.
