# Review Insights for restaurants

Review Insights reads a restaurant's customer reviews and writes one HTML report. You can run it from the command line on a CSV file, or use the local web app. The report shows how many reviews are positive, neutral and negative. It also shows what customers praise and what they complain about, grouped by topic, with example quotes.

**Who it is for:** owners and managers of small and medium restaurants who have too many reviews to read each week and want to know what to keep doing and what to fix.

**What it does not do:** it only reads and analyzes reviews. It never writes, posts or replies to reviews.

## Status

What exists now:

- A command-line tool that turns a CSV file into an HTML report, with a severity-ranked action plan.
- A converter that turns JSON, JSON Lines, Excel and CSV review exports into that CSV.
- A local web app with accounts and admin approval. It runs on your own computer, or in Docker with an optional web address (see below).

An AI model (Claude, through the Anthropic API) is required. Without an API key the tool stops with a clear error. There is no keyword-based fallback.

## Install

You need Python 3.11 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

This installs the `review_insights` package, its one runtime dependency (`anthropic`), and the developer tools.

## Set your API key

Get an API key from the Anthropic Console and put it in an environment variable:

```bash
export ANTHROPIC_API_KEY="your-key-here"
```

If the variable is missing or empty, the tool prints `Error: No API key found. Set the ANTHROPIC_API_KEY environment variable.` and exits with code 3, before it reads your CSV.

## Run it on the sample

`examples/sample_reviews.csv` holds about 100 fictional reviews for a made-up restaurant, spread over roughly 80 days ending on 2026-12-19. It includes a recurring complaint about long waits, so the report has something to show.

```bash
python -m review_insights examples/sample_reviews.csv \
  --name "Harbor Lane Noodle House" --end-date 2026-12-19
```

This analyzes the default 30-day window (2026-11-20 to 2026-12-19, about 35 reviews) and writes `report.html` in the current folder. Open it in any browser. To cover the whole sample, add `--days 90`.

### Options

| Option | Default | Meaning |
| --- | --- | --- |
| `csv_path` (required) | none | CSV file to read |
| `--out PATH` | `report.html` | Where to write the report (overwritten if it exists) |
| `--name NAME` | `Restaurant` | Restaurant name shown in the report |
| `--end-date YYYY-MM-DD` | today | Last day of the period |
| `--days N` | `30` | Period length in days, 1 to 3650 |
| `--model MODEL` | `claude-haiku-5-5` | Claude model used for the analysis |
| `--batch-size N` | `30` | Reviews sent to Claude per call, 1 to 100 |
| `--concurrency N` | `4` | Claude calls running at the same time, 1 to 16 |
| `--type TEXT` | detected | Restaurant type, for example `"sushi restaurant"`. If omitted, the AI works it out from the reviews |

Reviews are sent in batches (30 per call by default) and several calls run in parallel (4 by default). This means far fewer calls, so the run is cheaper and faster, and in a test 30 per call kept quality close to one review per call. The report is the same whatever order the calls finish in. If any call fails, the run stops with exit code `4` and no report is written.

Exit codes: `0` success, `2` bad arguments or bad CSV, `3` no API key, `4` the AI call failed or its reply could not be read. On any non-zero exit the output file is not created or changed.

## CSV format

The first row is a header with the columns `date`, `rating` and `text`. Column order does not matter and extra columns are ignored. The file must be UTF-8.

```csv
date,rating,text
2026-11-02,5,"Great pho, friendly staff"
2026-11-05,2,Waited 45 minutes
2026-11-07,4,
```

- `date`: `YYYY-MM-DD`.
- `rating`: a whole number from 1 to 5.
- `text`: any text, may be empty. Wrap text that contains commas or line breaks in double quotes.

A bad date or rating stops the run with an error that names the data row, for example `row 3`. Reviews with empty text still count toward the totals but are not sent to the AI.

## The action plan

Near the top of the report, before the topic by topic section, is an action plan written for a busy owner. After the reviews are analyzed, one more AI call reads every mention and writes: a short summary, the issues to fix with a specific suggested action for each, and the strengths worth promoting (for example in Google replies, the menu or signage).

Issues are ranked by how serious they are for this kind of restaurant, not only by how often they come up. The report labels the three levels **Urgent**, **Important** and **Minor**:

- **Critical**: food safety or hygiene (off smell, not fresh, raw, hair, illness), or a failure of what the restaurant is known for (not-fresh fish at a sushi place, soggy fried chicken, a coffee that is not hot, dry or rubbery beef in a beef soup). One review is enough to put a critical issue under **Fix first**.
- **Major**: real problems such as long waits, rude or slow service, poor value, wrong orders, dirty tables. Under **Fix first** only if at least 2 different reviews mention it.
- **Minor**: personal taste or small annoyances (music volume, parking, one side dish). They appear under Fix first only when fewer than 5 issues are there, and only if 2 or more reviews mention them.
- Everything else goes to **Keep an eye on**, a lighter list. An issue mentioned by one reviewer is shown there, not as a priority.

The AI writes the wording and judges severity. The code decides placement, counts the reviews and picks the quotes from real reviews, so an issue cannot cite a quote that was not in your reviews. If you pass `--type`, the AI uses it instead of guessing. If there is no review text, the plan just says there is not enough text to make recommendations.

## What the report contains

The report is a dining room. Every review that says something about a topic is a guest with a face, seated at that topic's table: unhappy guests frown, happy guests smile.

- **The room:** restaurant name, the period covered (both dates included), the average rating, the number of reviews and how many are positive (4 to 5 stars), neutral (3 stars) and negative (1 to 2 stars). The busiest tables come first and "Everything else" is last. Reviewers who left only stars, or mentioned none of the topics, have no seat.
- **Hear a guest:** pick a face (click, arrow keys, **Next guest** or its table) to read the whole review with the key words highlighted. You can show only unhappy or happy guests, search for a word, jump to the other tables the same reviewer sits at, and replay the period day by day.
- **A very busy restaurant:** when a row would need more than 60 faces, one face stands for several guests, and the report says so.
- **Next rating:** how many 5-star reviews would lift the average in the report to the next tenth.
- **The action plan** (see above): summary, Fix these first, what they would order again (your strengths) and Keep an eye on. Every step of a Fix these first issue has a checkbox. When all of an issue's steps are ticked it is marked Done and its guests cheer up. Your Google rating only moves when new reviews come in.
- A count means the number of different reviews that mention the topic. A 5-star review can still contain a complaint, and it is counted as one.

**Your report file contains every written review from the period**, not only a few quotes, so share it only with people who may read them all.

The report is a single HTML file that loads nothing from the internet, so you can email it or open it offline. It runs one built-in script, locked down by a content security policy. If scripts are blocked, or you print it, the advice can still be read. It respects the "reduce motion" setting.

**Saved ticks:** when you open the file, your ticks are kept in that browser. In the web app they are saved to your account. The web app's "Open in a new tab" view is cut off from your account for safety, so ticks made there are not kept.

The report embeds the Fraunces Soft and Hanken Grotesk fonts, both under the SIL Open Font License (license texts in `src/review_insights/fonts/`).

### Fixed categories

Food, Service, Wait time, Price/Value, Cleanliness, Atmosphere, Other.

Anything the AI cannot place in one of the first six goes under Other.

## Privacy

The text of each review in the chosen period is sent to Anthropic's API for analysis. Reviewer names are not needed and not used; the CSV format has no field for them. Do not put personal data in the `text` column. Reviews outside the chosen period are never sent.

## Real-data example (optional, local only)

A real-data example for JangAn Sullungtang (Bellevue) may be collected locally into `data/jangan/reviews.csv`. That file is git-ignored because it is other people's content, so it is not in this repository. If you have it, run:

```bash
python -m review_insights data/jangan/reviews.csv --name "JangAn Sullungtang" --days 3650
```

Dates in that dataset are approximate (public review pages often show only relative dates such as "3 months ago"), so do not read short-period results from it as exact.

## Converting other review files

If your reviews come from somewhere else, convert them to the `date,rating,text` CSV first:

```bash
python -m review_insights.convert INPUT --out reviews.csv
python -m review_insights reviews.csv --name "My Restaurant"
```

- **Supported files:** `.json` (a list of reviews, or an object with a list of reviews such as the Google Business Profile API's `reviews`), `.jsonl` / `.ndjson`, `.xlsx` (first sheet only) and `.csv` (comma, semicolon or tab delimited).
- **Column matching:** the converter finds the rating, text and date columns by common names (`starRating`, `Stars`, `comment`, `review_text`, `createTime`, `Review Date`, `Published At` and more). Nested JSON fields such as `text.text` are supported. Dates are read as written (US `M/D/YYYY` for slashes), Unix timestamps as UTC. Google's "(Translated by Google) ... (Original) ..." text keeps the original.
- **Overrides:** if it can't tell, choose the columns yourself with `--rating-col`, `--text-col` and `--date-col` (exact column names).
- **Skipped rows:** a row with a missing or unreadable rating or date is skipped and listed (the first 20) in the output. Nothing is guessed. Reviews with a rating but no text are kept. If nothing can be converted, no file is written and the exit code is 2.
- **Out of scope:** `.xls`, PDF and HTML files, other Excel sheets, nested "place > reviews" exports, rating scales other than 1 to 5, relative dates ("2 months ago"), day-first dates, de-duplication, and fetching reviews from any site or API.
- **Examples:** fictional files in `examples/convert/` (`google_api.json`, `outscraper.json`, `birdeye.xlsx`, `other_columns.csv`).

## For developers and AI agents

- Package: `src/review_insights/` (src layout). Entry point: `python -m review_insights`.
- Public API, all importable from `review_insights`: `Review`, `Mention`, `CategoryStat`, `Report`, `ReportReview`, `InputError`, `MissingAPIKeyError`, `ExtractionError`, `CATEGORIES`, `load_reviews`, `sentiment_of`, `parse_llm_response`, `parse_batch_response`, `parse_plan_response`, `assemble_plan`, `ClaudeExtractor`, `build_report`, `render_html`, `main`.
- The plan types are `Evidence`, `DraftIssue`, `DraftStrength`, `PlanDraft`, `Issue`, `Strength` and `ActionPlan`; `Report.plan` is `None` unless `build_report` gets a `planner` (any object with `plan(evidence, restaurant_type) -> PlanDraft`).
- `ClaudeExtractor` has `extract(text)`, `extract_batch(texts)` and `plan(evidence, restaurant_type)`. Any object with the same methods can replace it, which is how tests run without network access.
- Every Claude call uses structured outputs: a JSON schema is sent through `output_config`, so replies are always valid JSON. The schemas are `EXTRACT_SCHEMA`, `BATCH_SCHEMA` and `PLAN_SCHEMA` in `review_insights.extractor`.
- The `anthropic` SDK is imported only when a Claude call is made.
- Specifications in `specs/`: `review-insights.md` (CLI report and action plan), `review-converter.md`, `web-report-app.md`, `web-accounts.md` and `dining-room-report.md` (the report's design and saved ticks).
- The report page is `render.py` plus `report.css` and `report.js`, which are embedded in every report. `render_html` needs `report.reviews` to hold one entry per review (`build_report` fills it).
- Tests: `.venv/bin/python -m pytest tests/ -q` for Python, and `cd frontend && npm test` for the frontend.

## Web app (local)

A small website on your own computer: upload a review file (CSV, JSON, JSON Lines or Excel), enter the restaurant name, click "Generate report", and read the report in the page. Past reports are saved in a local SQLite database (`data/app/app.db`) and can be reopened. Uploaded files are not kept.

It needs `ANTHROPIC_API_KEY` set (see above), because the report is written by Claude. Without it, "Generate report" shows a clear error. You also need Node.js to build the page.

Install the web dependencies once (`pip install -e ".[dev]"` does this), then:

```bash
cd frontend && npm install && npm run build && cd ..
export ANTHROPIC_API_KEY="your-key-here"
.venv/bin/python -m review_insights.web
```

Open http://127.0.0.1:8000. The server only listens on `127.0.0.1`, so it is not reachable from other devices. Options: `--db PATH` (default `data/app/app.db`), `--port INT` (default `8000`), `--frontend PATH` (default `frontend/dist`), `--host TEXT` (default `127.0.0.1`) and `--secure-cookies` (for use behind https).

**Development mode:** run the server as above in one terminal, then `cd frontend && npm run dev` in another and open http://localhost:5173. Vite proxies `/api` to the server on port 8000.

Specification: `specs/web-report-app.md`.

### Accounts and approval

The web app needs a login. Restaurant owners open the **Sign up** tab and enter an email, a password (8-128 characters), the business name and the business address, then click **Request approval**. An admin reviews each request before the owner can log in. Each owner sees only their own reports. Reports created before accounts existed are hidden. Nothing is emailed: owners find out by trying to log in.

1. Create an admin once, in the terminal (the password is typed at a hidden prompt, never as an argument):

   ```bash
   .venv/bin/python -m review_insights.web.admin create-admin --email you@example.com
   ```

2. Log in as the admin. You land on the **Dashboard**. The menu also has **Reports** (make your own), **Owners** and **Reply settings**. New sign-ups show at the top of the dashboard: click **Approve**, or click **Reject** and give a reason, which the owner sees when they try to log in. They can then apply again from the Sign up tab. **Owners** lists every owner account with its status, sign-up date, number of finished reports, the date of the last one and the count for this month, and lets you change an owner's monthly limit (**Change limit**).

#### The dashboard

It shows nothing from inside the reports, and updates when you open it or click **Refresh**. Days and months are Seattle time.

- **What needs you:** owners waiting, and failed reports of the last 14 days that you have not marked **Handled** and whose owner has not finished a report since. Each failure says in plain words what went wrong and what to do. **Undo** takes back your latest approve, reject or Handled (an approval or rejection only within 10 minutes, and only while the owner has no report).
- **The month:** reports made, failed and running, a chart by day, and what Claude cost. The cost is an estimate from the token counts and Anthropic's prices written in `extractor.py`; reports with no recorded cost are shown as "not counted". The Claude Console has the real amount.
- **Owners and recent reports:** how much of each limit is used (and a way to change it), and this month's reports with search, filters, sorting and, for each one, the details and buttons to copy an email or a note to the owner.

Specification: `specs/admin-dashboard-redesign.md`.

The dashboard's ticket rail is drawn with parts of [Hairline](https://www.npmjs.com/package/@lucasmarkes/hairline) by Lucas Marques (MIT license, kept in `frontend/src/ticketRail.ts`). Its fonts and their licenses are in `frontend/src/fonts/`.

3. If someone forgets their password, reset it from the terminal (works for any account, and logs that user out everywhere):

   ```bash
   .venv/bin/python -m review_insights.web.admin reset-password --email owner@example.com
   ```

Both commands accept `--db PATH` (default `data/app/app.db`). Passwords are stored as scrypt hashes. Sessions last 30 days. After 5 wrong passwords for one email within 15 minutes, that email is locked for 15 minutes. Specification: `specs/web-accounts.md`.

### Monthly report limit

Each owner can make 5 reports in a calendar month (Seattle time), so no one can use up the AI credit. The page shows how many are left, and at zero the **Generate report** button is disabled until the 1st. Failed reports don't count, and unused ones don't carry over. The admin can set any owner's limit from 1 to 100 on the dashboard or under **Owners**. Admin accounts have no limit, and reply drafts are not limited. Specification: `specs/monthly-report-limit.md`.

### Reply drafts

Open a finished report and click **Reply drafts** to see its negative reviews (1 and 2 stars from the report period). Click **Draft reply** on any of them and Claude writes a short reply in the review's language, using your tone and sign-off. Edit the text if you like, then click **Copy** and paste it into Google yourself. **Draft all** writes a draft for every review that has no text yet (it never overwrites existing or typed text), three at a time. Nothing is ever posted for you. Set the tone (warm, professional or casual) and the sign-off under **Reply settings**; the sign-off starts as your business name. Reports made before this feature have no saved reviews, so generate a new report to use it. Specification: `specs/reply-drafts.md`.

## Docker (laptop or server)

The web app can also run in Docker, as two images that are updated separately: the frontend (Caddy with the built pages) and the backend (the Python API). It adds daily database backups, a sign-up limit (20 new owners an hour, 50 waiting for approval) and an optional Cloudflare tunnel for a web address.

```bash
cp .env.example .env   # then put your API key in it
docker compose up -d --build
```

Open http://127.0.0.1:8000. Setting it up on a Windows 11 laptop, step by step: [docs/laptop-setup.md](docs/laptop-setup.md). The backend's login cookies are https-only here, which Chrome, Edge and Firefox accept on 127.0.0.1 but Safari does not.

## Roadmap

Not built yet:

- Fetching reviews automatically from the Google Business Profile API or Outscraper.
- Scheduled or monthly reports, with trends over time.
- Reply drafts for reviews.
- Email notifications and password reset by email.
- Hosting the web app online.
- Revoking accounts.
