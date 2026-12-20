# Spec: Restaurant Review Insights (demo v1)

## Goal
A command-line tool that reads a restaurant's reviews from a CSV file and produces a single self-contained HTML report: how many reviews are positive, neutral and negative, and, using an LLM (Claude), what customers praise and complain about, grouped into fixed categories with example quotes. It helps small and medium restaurant owners see what to keep doing and what to fix. The tool only reads and analyzes reviews; it never writes or posts reviews.

## Interface Contract

### Language, packaging, dependencies
- Python 3.11+. Package `review_insights`, src layout: `src/review_insights/`.
- `pyproject.toml` at the project root (developer-owned) declares the package (installable with `pip install -e .`), the runtime dependency `anthropic`, and the dev dependency `pytest`.
- Import: `from review_insights import Review, Mention, CategoryStat, Report, InputError, MissingAPIKeyError, ExtractionError, CATEGORIES, load_reviews, sentiment_of, parse_llm_response, ClaudeExtractor, build_report, render_html, main`
- Everything listed above must be importable from the top-level package `review_insights`.

### Constants
- `CATEGORIES: tuple[str, ...] = ("Food", "Service", "Wait time", "Price/Value", "Cleanliness", "Atmosphere", "Other")`. This exact order is the "canonical order" used for tie-breaking below.
- `DEFAULT_MODEL = "claude-haiku-5-5"` (exported from `review_insights.extractor`).

### Data types (frozen dataclasses)
- `Review(date: datetime.date, rating: int, text: str)`
- `Mention(category: str, kind: str, quote: str)`: `category` is always one of `CATEGORIES`; `kind` is exactly `"praise"` or `"complaint"`; `quote` is a non-empty, stripped string.
- `CategoryStat(category: str, count: int, quotes: tuple[str, ...])`
- `Report` fields:
  - `restaurant_name: str`
  - `period_start: datetime.date`, `period_end: datetime.date` (both inclusive)
  - `total: int`, `positive: int`, `neutral: int`, `negative: int`
  - `average_rating: float | None`: mean rating of reviews in the period rounded to 2 decimals; `None` if `total == 0`
  - `praise: tuple[CategoryStat, ...]`, `complaints: tuple[CategoryStat, ...]`

### Errors
All live in `review_insights` and are subclasses of `Exception`:
- `InputError(ValueError)`: bad CSV file or bad argument values. The message must include the 1-based **data** row number (header excluded) when the problem is in a specific row, formatted as `row <n>`.
- `MissingAPIKeyError(Exception)`: no API key available. `str(err)` must be exactly:
  `No API key found. Set the ANTHROPIC_API_KEY environment variable.`
- `ExtractionError(Exception)`: the LLM call failed or returned output that cannot be parsed.

### `load_reviews(path: str | os.PathLike) -> list[Review]`
- Reads a UTF-8 CSV file (a leading UTF-8 BOM is accepted). The first row is a header that must contain the columns `date`, `rating`, `text` (any order; extra columns are ignored; header names are matched exactly, case-sensitive, after stripping surrounding whitespace).
- `date`: must be `YYYY-MM-DD` (ISO 8601 calendar date), parsed to `datetime.date`.
- `rating`: must be an integer string `1`..`5` after stripping whitespace (`"4.0"`, `"0"`, `"6"`, `"abc"`, `""` are invalid).
- `text`: any string, may be empty; returned with surrounding whitespace stripped. Quoted fields with commas and newlines (standard CSV quoting) are supported.
- Returns reviews in file order. A file with a valid header and zero data rows returns `[]`.
- Raises `InputError` if: the file does not exist or cannot be read; the file is empty (no header); a required column is missing; any row has an invalid date or rating (message includes `row <n>`). Fails on the first bad row; never returns partial results.
- Side effects: none (read-only).

### `sentiment_of(rating: int) -> str`
- Returns `"positive"` for 4 or 5, `"neutral"` for 3, `"negative"` for 1 or 2.
- Raises `InputError` for any int outside 1..5.

### `parse_llm_response(raw: str) -> list[Mention]`
Pure function that turns the LLM's raw text output into mentions. The LLM is instructed to reply with a JSON array only:
`[{"category": "<one of CATEGORIES>", "kind": "praise" | "complaint", "quote": "<short excerpt>"}, ...]`
- Surrounding whitespace and a single surrounding Markdown code fence (```` ``` ```` or ```` ```json ````) are tolerated and removed before parsing.
- Each element must be an object with string fields `category`, `kind`, `quote`.
- `category` not in `CATEGORIES` (exact match) → mapped to `"Other"`.
- `kind` not exactly `"praise"` or `"complaint"` → that element is dropped.
- `quote` is stripped; if empty after stripping → element dropped.
- Element that is not an object, or is missing a field, or has a non-string field → that element is dropped.
- Returns mentions in array order. `"[]"` returns `[]`.
- Raises `ExtractionError` if the text (after fence removal) is not valid JSON or the top-level value is not an array.

### `ClaudeExtractor(api_key: str | None = None, model: str = DEFAULT_MODEL)`
- Key resolution happens in `__init__`: use `api_key` if it is a non-empty string after stripping; otherwise use env var `ANTHROPIC_API_KEY` if non-empty after stripping; otherwise raise `MissingAPIKeyError`. No network call in `__init__`.
- Method `extract(text: str) -> list[Mention]`: sends one review's text to Claude via the `anthropic` SDK (Messages API), with a prompt that lists `CATEGORIES` and asks for the JSON array above, then returns `parse_llm_response(<reply text>)`. Any SDK/network/API exception is wrapped in `ExtractionError`.
  - **Reply length (amendment 1).** `MAX_TOKENS = 2048` is exported from `review_insights.extractor`. Every `messages.create` call passes `max_tokens=MAX_TOKENS`.
  - **Cut-off replies (amendment 1).** If the response's `stop_reason` equals `"max_tokens"`, `extract` raises `ExtractionError` whose message contains the phrase `cut off` (case-insensitive), without attempting to parse the reply. Any other `stop_reason`, or a missing one, is parsed normally.
  - Reply text = the concatenation of the `.text` of all content blocks with `type == "text"`, in order.
- "Extractor" below means any object with a method `extract(text: str) -> list[Mention]`; `ClaudeExtractor` is the real one, tests use fakes.

### `build_report(reviews, extractor, *, end_date: datetime.date, days: int = 30, restaurant_name: str = "Restaurant") -> Report`
- `days` must be an int in 1..3650, else `InputError`. `restaurant_name` is stripped; if empty after stripping, it becomes `"Restaurant"`.
- Period: `period_start = end_date - (days - 1)`, `period_end = end_date`. Only reviews with `period_start <= date <= period_end` are included; others are ignored entirely (never sent to the extractor).
- `total/positive/neutral/negative` count included reviews by `sentiment_of(rating)`.
- For each included review with non-empty `text`, call `extractor.extract(text)` exactly once. Reviews with empty text are counted but never sent to the extractor. `ExtractionError` from the extractor propagates (no partial report).
- Aggregation, separately for praise and complaints:
  - `count` for a category = number of **distinct reviews** with at least one mention of that kind in that category (a review mentioning "Food" praise twice counts once).
  - `quotes` = up to 3 quotes, taken from the most recent reviews first (by review date, descending; ties keep input order); at most one quote per review per category (the first such mention in that review). No duplicate quote strings within one category.
  - Only categories with `count >= 1` appear. Sorted by `count` descending, ties broken by canonical order of `CATEGORIES`.
- Mentions are attributed by sentiment of the mention (`kind`), not by the review's star rating: a 5-star review can contribute a complaint.
- Side effects: none besides calling the extractor. Does not mutate `reviews`.

### `render_html(report: Report) -> str`
Returns a complete, self-contained HTML5 document (starts with `<!DOCTYPE html>`, case-insensitive).
- Required machine-readable elements (exact attribute names; text content is the plain number, no other text inside the element):
  - `id="restaurant-name"`: the restaurant name
  - `id="period"`: text containing `period_start` and `period_end` in `YYYY-MM-DD` form
  - `id="count-total"`, `id="count-positive"`, `id="count-neutral"`, `id="count-negative"`: integer counts
  - `id="avg-rating"`: average formatted with exactly 2 decimals (e.g. `4.25`, `3.00`), or the text `N/A` if `None`
  - One element per `CategoryStat` with attributes `class="category"`, `data-kind="praise"` or `data-kind="complaint"`, `data-category="<category>"`, `data-count="<count>"`. Its quotes appear inside it as `<blockquote>` elements, one per quote, in `quotes` order.
  - Category elements appear in document order: all praise (in `report.praise` order) before all complaints (in `report.complaints` order).
- When `total == 0`, the document contains an element with `id="empty-message"` (wording free, e.g. "No reviews in this period.").
- All text taken from data (restaurant name, quotes, category names) is HTML-escaped (`<`, `>`, `&`, `"`, `'`). No raw user text can inject tags.
- Self-contained: no `<script>` elements at all, and no `src=` or `href=` attribute pointing to `http://`, `https://` or `//`. Inline `<style>` is allowed.
- Deterministic: same `Report` → identical string.
- Side effects: none.

### `main(argv: list[str] | None = None, *, extractor=None) -> int` and CLI
Invocation: `python -m review_insights <csv_path> [--out PATH] [--name NAME] [--end-date YYYY-MM-DD] [--days N] [--model MODEL]`
(`src/review_insights/__main__.py` calls `sys.exit(main())`.)
- Defaults: `--out report.html` (relative to the current working directory), `--name Restaurant`, `--end-date` = today's local date, `--days 30`, `--model DEFAULT_MODEL`.
- Order of operations, which is part of the contract:
  1. Parse args. Bad/missing args or unparseable `--end-date` → print `Error: <message>` to stderr, return `2`.
  2. If `extractor` is `None`, construct `ClaudeExtractor(model=...)`. On `MissingAPIKeyError`: print exactly `Error: No API key found. Set the ANTHROPIC_API_KEY environment variable.` to stderr, return `3`. This happens **before** the CSV is read.
  3. `load_reviews`; on `InputError` → `Error: <message>` to stderr, return `2`.
  4. `build_report`; on `InputError` → return `2`; on `ExtractionError` → `Error: <message>` to stderr, return `4`.
  5. Write `render_html(report)` to `--out` as UTF-8 (overwriting if present), print `Report written to <path>` to stdout, return `0`.
- On any non-zero return, the output file is not created or modified.
- `argparse` usage errors must not raise `SystemExit` out of `main`; they return `2`.
- Never calls `sys.exit` itself (only `__main__.py` does).

### Test command
`pytest tests/` (run from the project root after `pip install -e .`). Tests must never call the real Claude API or need network access; they use fake extractors and `monkeypatch` for `ANTHROPIC_API_KEY`.

### File layout
- Developer-owned (implementation): `src/review_insights/` (all modules), `pyproject.toml`, `README.md`, `examples/` (contains `examples/sample_reviews.csv`), the root `.gitignore` (keep any existing lines; only append). Do not touch `data/` (another developer owns it).
- Tester-owned: `tests/` (all tests, `conftest.py`, fixtures, test CSV files).
- No overlap. Tester must not read `examples/`; create own CSV fixtures under `tests/`.

### Deliverables that are not unit-tested (checked by the test-reviewer)
- `README.md` explaining in plain language: the goal (who it's for, what problem it solves, that it only reads reviews and never posts them), status (demo v1: CSV in, HTML report out, LLM required), how to install, how to set `ANTHROPIC_API_KEY`, how to run on the sample, the CSV format (`date,rating,text` with an example), what the report contains, the fixed category list, privacy note (review text is sent to Anthropic's API; reviewer names are not needed or used), and a roadmap (import from Google Takeout / Google Business Profile API, scheduled reports). Readable by both humans on GitHub and other AI agents.
- `examples/sample_reviews.csv`: 60–120 fictional reviews for a fictional restaurant, valid per `load_reviews`, spread over at least 60 days and including all ratings 1–5, at least one review with empty text, at least one 4–5 star review containing a complaint, and a deliberate recurring complaint theme (e.g. wait time).

## Acceptance Criteria

### Correct behavior (clearly right)
- AC-1: A CSV with header `date,rating,text` and rows `2026-11-02,5,"Great pho, friendly staff"` and `2026-11-05,2,Waited 45 minutes` → `load_reviews` returns `[Review(date(2026,11,2),5,"Great pho, friendly staff"), Review(date(2026,11,5),2,"Waited 45 minutes")]`.
- AC-2: Columns in a different order with an extra column (`text,extra,rating,date`) load correctly; the extra column is ignored.
- AC-3: `sentiment_of` returns `negative` for 1 and 2, `neutral` for 3, `positive` for 4 and 5.
- AC-4: `parse_llm_response('[{"category":"Food","kind":"praise","quote":"pho was incredible"},{"category":"Wait time","kind":"complaint","quote":"waited 45 minutes"}]')` returns the two corresponding `Mention`s in order.
- AC-5: `parse_llm_response` accepts the same JSON wrapped in ```` ```json ... ``` ```` with surrounding whitespace.
- AC-6: With `end_date=2026-11-30`, `days=30`, reviews dated 2026-10-31 (outside), 2026-11-01 (inside), 2026-11-30 (inside), 2026-12-01 (outside): `period_start == 2026-11-01`, `total == 2`, and the fake extractor is called only for the two inside reviews.
- AC-7: Ratings `[5,4,3,2,1]` in the period → `positive=2, neutral=1, negative=2, total=5, average_rating=3.0`. Ratings `[5,4,4]` → `average_rating == 4.33`.
- AC-8: A fake extractor returning a Food complaint for a 5-star review → `report.complaints` contains `CategoryStat("Food", 1, (<quote>,))`.
- AC-9: Three reviews each mentioning Food praise and one mentioning Service praise → `report.praise` is `(Food count 3, Service count 1)` in that order.
- AC-10: Ties: Service and Food each with count 2 → Food comes before Service (canonical order).
- AC-11: One review with two Food praise mentions → Food count is 1 and only the first quote from that review is used.
- AC-12: Five reviews mention Food praise on distinct dates → `quotes` has exactly 3 entries, from the 3 most recent reviews, newest first.
- AC-13: `render_html` on a report with total 5, positive 2, neutral 1, negative 2, average 3.0 → elements `count-total`=`5`, `count-positive`=`2`, `count-neutral`=`1`, `count-negative`=`2`, `avg-rating`=`3.00`.
- AC-14: `render_html` output contains one `class="category"` element per `CategoryStat`, with correct `data-kind`, `data-category`, `data-count`, and its quotes as `<blockquote>` children in order; praise elements precede complaint elements.
- AC-15: `render_html` is deterministic (two calls on the same report return identical strings) and the output starts with `<!DOCTYPE html>`.
- AC-16: `main([csv, "--out", out, "--end-date", "2026-11-30", "--name", "Pho Corner"], extractor=fake)` returns `0`, writes a UTF-8 HTML file at `out` whose `restaurant-name` is `Pho Corner`, and prints `Report written to <out>` to stdout.
- AC-17: `ClaudeExtractor(api_key="sk-test")` constructs without error and without network access, even when `ANTHROPIC_API_KEY` is unset. `ClaudeExtractor()` with env `ANTHROPIC_API_KEY=sk-env` also constructs.

### Invalid input / error behavior (clearly wrong must be rejected)
- AC-18: `load_reviews` on a nonexistent path raises `InputError`.
- AC-19: A CSV missing the `rating` column raises `InputError`.
- AC-20: Ratings `0`, `6`, `4.0`, `abc`, and empty string each raise `InputError` whose message contains `row <n>` with the correct data row number.
- AC-21: Dates `2026-13-01`, `11/05/2026`, `2026-02-30`, and empty string each raise `InputError` with `row <n>`.
- AC-22: A completely empty file (0 bytes) raises `InputError`.
- AC-23: `sentiment_of(0)` and `sentiment_of(6)` raise `InputError`.
- AC-24: `parse_llm_response("not json")` and `parse_llm_response('{"category":"Food"}')` (object, not array) raise `ExtractionError`.
- AC-25: `ClaudeExtractor()` with `ANTHROPIC_API_KEY` unset, and with it set to `""` or `"   "`, raises `MissingAPIKeyError` with message exactly `No API key found. Set the ANTHROPIC_API_KEY environment variable.`
- AC-26: `main([csv, "--out", out])` with `extractor=None` and no `ANTHROPIC_API_KEY` returns `3`, prints `Error: No API key found. Set the ANTHROPIC_API_KEY environment variable.` to stderr, and does not create `out`. This holds even when `csv` does not exist (key check comes first).
- AC-27: `main` with a CSV containing an invalid rating returns `2`, stderr starts with `Error:`, and `out` is not created.
- AC-28: `main` with a fake extractor that raises `ExtractionError` returns `4` and `out` is not created; if `out` already existed, its content is unchanged.
- AC-29: `main([])` (missing csv path), `main([csv, "--end-date", "30-11-2026"], extractor=fake)`, and `main([csv, "--days", "0"], extractor=fake)` each return `2` without raising `SystemExit`.
- AC-30: `build_report(..., days=0)` and `days=3651` raise `InputError`.
- AC-31: `build_report` propagates `ExtractionError` raised by the extractor.

### Edge cases
- AC-32: Header-only CSV → `load_reviews` returns `[]`; `build_report` gives `total=0`, all counts 0, `average_rating=None`, empty `praise` and `complaints`; extractor is never called; `render_html` shows `avg-rating` = `N/A` and contains `id="empty-message"`.
- AC-33: A review with empty text (or only whitespace) is counted in totals and sentiment but the extractor is not called for it.
- AC-34: Boundary days: `days=1` includes only reviews dated exactly `end_date`; `days=3650` is accepted.
- AC-35: Rating with surrounding whitespace (`" 4 "`) is accepted as 4; text with surrounding whitespace is stripped.
- AC-36: CSV with a UTF-8 BOM, and text containing commas, quoted newlines, and non-ASCII (`"Phở rất ngon 🍜"`) loads correctly, and the non-ASCII text appears unaltered in the rendered HTML quotes.
- AC-37: `parse_llm_response`: unknown category `"Parking"` → mapped to `"Other"`; kind `"neutral"` → dropped; empty/whitespace quote → dropped; non-object element (e.g. `"x"` or `5`) → dropped; missing field → dropped; `"[]"` → `[]`.
- AC-38: HTML escaping: restaurant name `<b>Joe's & "Co"</b>` and a quote `<script>alert(1)</script>` appear escaped; the output contains no `<script` substring (case-insensitive) and no `src=`/`href=` to `http://`, `https://`, or `//`.
- AC-39: `restaurant_name="   "` → report name is `"Restaurant"`.
- AC-40: `build_report` does not mutate the input `reviews` list.
- AC-41: Duplicate quote strings from different reviews in the same category appear only once in `quotes` (count still counts both reviews).
- AC-42: Reviews dated after `end_date` (future) are excluded.

### Amendment 1: long replies (found in a real run on long Google reviews)
- AC-43: `review_insights.extractor.MAX_TOKENS == 2048`, and `extract` passes `max_tokens=2048` to `messages.create`.
- AC-44: When the fake SDK returns a valid-looking but truncated reply with `stop_reason="max_tokens"`, `extract` raises `ExtractionError`, and its message contains `cut off` (case-insensitive).
- AC-45: When the fake SDK returns a complete JSON reply with `stop_reason="end_turn"`, or with no `stop_reason` attribute, `extract` returns the parsed mentions.
- AC-46: Via `main(..., extractor=None)` with a fake SDK that returns `stop_reason="max_tokens"`, the exit code is `4`, stderr starts with `Error:` and contains `cut off`, and no output file is created.
- AC-47: A reply split across two text content blocks (e.g. `'[{"category":"Food",'` and `'"kind":"praise","quote":"good"}]'`) is joined and parsed into one Mention.

## Out of scope
- Importing from Google Takeout, the Google Business Profile API, the Places API, or the UC San Diego dataset (roadmap; would be separate converters to this CSV format).
- Keyword-rule fallback or any analysis without an API key.
- Scheduling, email delivery, PDF, a web server or dashboard, user accounts, multiple restaurants per run.
- Trends over time / comparing periods.
- Languages other than what the LLM handles naturally; no translation step.
- Retries, rate limiting, batching or caching of LLM calls.
- Reviewer names or any personal data (the CSV format has no such field).
- Writing, posting or replying to reviews.
