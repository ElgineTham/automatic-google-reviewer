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

### Amendment 2: batched, parallel extraction (decided by the user after a batch-size experiment)
These rules extend or override the contract above where stated.

**Contract additions**
- `parse_batch_response(raw: str, n: int) -> list[list[Mention]]` is a new pure function, exported from the top-level `review_insights`. It parses a reply for a batch of `n` reviews, whose ids are `1..n`.
  - Expected reply: a JSON array of `{"id": <int>, "category": ..., "kind": ..., "quote": ...}`.
  - Fence and whitespace tolerance, and the category / kind / quote / non-object / missing-field rules, are identical to `parse_llm_response`.
  - Additionally, an element is dropped if `id` is not an `int` (a `bool` doesn't count as an int) or is outside `1..n`.
  - Returns a list of length `n`. Item `i` (0-based) holds the mentions with `id == i+1`, in reply order. A review with no elements gets `[]`.
  - Raises `ExtractionError` for invalid JSON or a non-array top level.
- `ClaudeExtractor.extract_batch(texts: list[str]) -> list[list[Mention]]` sends **one** Messages API call for all `texts`:
  - The prompt lists `CATEGORIES`, asks for the JSON array above, and contains each text with its id (`1..len(texts)`).
  - It passes `max_tokens=MAX_TOKENS_BATCH`, where `MAX_TOKENS_BATCH = 16000` is exported from `review_insights.extractor`.
  - Reply text is joined from text blocks as in Amendment 1. `stop_reason == "max_tokens"` → `ExtractionError` containing `cut off`. SDK exceptions are wrapped in `ExtractionError`.
  - Returns `parse_batch_response(reply, len(texts))`.
  - `extract_batch([])` returns `[]` without any API call. More than 100 texts → `InputError`.
- `build_report(..., batch_size: int = 30, concurrency: int = 4)` gains two new keyword-only parameters. `batch_size` must be an int in 1..100 and `concurrency` an int in 1..16, else `InputError` (`bool` is rejected).
  - **Batch mode:** used when the extractor has a callable attribute `extract_batch`.
    - The included non-empty-text reviews, in input order, are split into consecutive chunks of `batch_size`. The last chunk may be smaller.
    - `extract_batch(chunk_texts)` is called once per chunk, with at most `concurrency` calls in flight at the same time (a thread pool).
    - `extract` is never called in batch mode.
    - Results are mapped back to their reviews by position, so the `Report` is identical regardless of which chunk finishes first. Aggregation rules are unchanged.
    - If `extract_batch` returns a list whose length differs from its chunk length, `build_report` raises `ExtractionError`.
    - If any chunk raises `ExtractionError`, `build_report` raises `ExtractionError` and no report is produced. Calls that haven't started yet may be skipped.
  - **Single mode:** used when the extractor has no `extract_batch`. Behavior is exactly as before: `extract(text)` is called once per included non-empty review. `concurrency` applies here too, with results again mapped by position.
- CLI: two new options, `--batch-size N` (default 30) and `--concurrency N` (default 4). They are forwarded to `build_report`. Values that aren't integers or are out of range → `Error: <message>` on stderr, return `2`, and no output file.
  - Updated invocation: `python -m review_insights <csv_path> [--out PATH] [--name NAME] [--end-date YYYY-MM-DD] [--days N] [--model MODEL] [--batch-size N] [--concurrency N]`.

**Acceptance criteria**
- AC-48: `parse_batch_response('[{"id":2,"category":"Food","kind":"praise","quote":"good soup"},{"id":1,"category":"Service","kind":"complaint","quote":"slow"},{"id":2,"category":"Wait time","kind":"complaint","quote":"long line"}]', 3)` returns `[[Mention("Service","complaint","slow")], [Mention("Food","praise","good soup"), Mention("Wait time","complaint","long line")], []]`.
- AC-49: Elements with `id` 0, 4 (when n=3), `"1"`, `1.0`, `true` or a missing `id` are dropped. Unknown category → `"Other"`. Invalid kind or empty quote → dropped. A fenced reply is accepted.
- AC-50: `parse_batch_response("not json", 2)` and `parse_batch_response('{"id":1}', 2)` raise `ExtractionError`. `parse_batch_response("[]", 2)` returns `[[], []]`.
- AC-51: With a fake `anthropic` SDK:
  - `extract_batch(["a soup", "b noodles"])` makes exactly one `create` call with `max_tokens=16000` and the given model. The prompt contains both texts, the ids `1` and `2`, and every name in `CATEGORIES`.
  - A reply mapped by id is returned per review.
  - `stop_reason="max_tokens"` → `ExtractionError` containing `cut off`.
  - An SDK exception → `ExtractionError`.
  - `extract_batch([])` → `[]` with no `create` call.
  - 101 texts → `InputError`.
  - `MAX_TOKENS_BATCH == 16000`.
- AC-52: With a fake batch extractor, 65 included non-empty reviews plus 3 empty-text reviews, and `batch_size=30`: `extract_batch` is called with chunk sizes `[30, 30, 5]`, whose texts concatenated in chunk order equal the non-empty review texts in input order. `extract` is never called. Totals still count all 68 reviews.
- AC-53: A fake batch extractor that sleeps a random amount per call (seeded) gives a `Report` equal to the one from the same inputs with `concurrency=1`, for `concurrency` 1, 4 and 16.
- AC-54: With `concurrency=4`, the maximum number of simultaneous in-flight `extract_batch` calls observed by a thread-safe fake is ≥ 2 and ≤ 4 (given ≥ 4 chunks and calls that each take at least 50 ms). With `concurrency=1` it is exactly 1.
- AC-55: An extractor with only `extract` keeps the old behavior: `extract` is called once per included non-empty review, and AC-6 / AC-33 still hold.
- AC-56: If any chunk raises `ExtractionError`, `build_report` raises `ExtractionError`. Via `main(..., extractor=fake)` that means exit `4` and no output file.
- AC-57: A fake `extract_batch` that returns the wrong number of lists → `ExtractionError`.
- AC-58: `batch_size` 0, 101, `2.5` or `True` → `InputError`, while 1 and 100 are accepted. `concurrency` 0, 17 or `True` → `InputError`, while 1 and 16 are accepted. Via the CLI, `--batch-size 0`, `--batch-size 101`, `--concurrency 0`, `--concurrency 17` and `--batch-size abc` each return `2` with stderr starting `Error:`.
- AC-59: The CLI defaults are passed through: with a fake batch extractor and 31 eligible reviews, `main([...])` without the new flags produces chunks `[30, 1]`, and `--batch-size 10` produces `[10, 10, 10, 1]`.

### Amendment 3: action plan (severity-aware recommendations)
Goal: turn the report into advice an owner can act on. Show what to fix first, ranked by **severity** as well as frequency, with specific suggested actions backed by real review quotes, plus strengths to promote. The AI writes the wording and judges severity. **Our code** decides placement, counts reviews and picks quotes, so evidence can't be invented.

**New data types** (frozen dataclasses, exported from top-level `review_insights`)
- `Evidence(id: int, kind: str, category: str, quote: str)`: one mention sent to the planner. `id` is 1-based in the order sent.
- `DraftIssue(title: str, severity: str, category: str, action: str, evidence_ids: tuple[int, ...])`: `severity` is one of `"critical"`, `"major"`, `"minor"`.
- `DraftStrength(title: str, category: str, promote: str, evidence_ids: tuple[int, ...])`
- `PlanDraft(restaurant_type: str, summary: str, issues: tuple[DraftIssue, ...], strengths: tuple[DraftStrength, ...])`
- `Issue(title: str, severity: str, category: str, action: str, review_count: int, quotes: tuple[str, ...], tier: str)`: `tier` is `"priority"` or `"watch"`.
- `Strength(title: str, category: str, promote: str, review_count: int, quotes: tuple[str, ...])`
- `ActionPlan(restaurant_type: str, type_source: str, summary: str, priority: tuple[Issue, ...], watch: tuple[Issue, ...], strengths: tuple[Strength, ...])`: `type_source` is `"given"` or `"detected"`.
- `Report` gains a last field, `plan: ActionPlan | None = None`. All existing fields and behavior are unchanged.

**Severity definitions** (given to the AI in the prompt, and also the meaning used here)
- `critical`: a food-safety or hygiene problem (off smell, spoiled, undercooked or raw when it shouldn't be, foreign object such as hair, illness), **or** a failure of the restaurant's core or signature product for its type. Examples: fish not fresh at a sushi restaurant, soggy fried chicken at a fried-chicken restaurant, coffee not hot at a café, dry or rubbery beef at a beef-soup restaurant.
- `major`: a real problem that isn't critical. Examples: long waits, rude, slow or inattentive service, poor value, wrong orders, dirty tables or restrooms.
- `minor`: personal preference or a small inconvenience. Examples: disliking one side dish, music volume, parking.

**`parse_plan_response(raw: str, n: int) -> PlanDraft`** (pure function, exported)
- Expects one JSON object: `{"restaurant_type": str, "summary": str, "issues": [ {"title", "severity", "category", "action", "evidence_ids": [int...]} ], "strengths": [ {"title", "category", "promote", "evidence_ids": [int...]} ]}`.
- Fence and whitespace tolerance are the same as `parse_llm_response`.
- Raises `ExtractionError` if: the JSON is invalid; the top level isn't an object; `restaurant_type` or `summary` is missing or not a string; `issues` or `strengths` is missing or not a list.
- Strings are stripped.
- An issue is dropped if: it isn't an object; `title` or `action` is missing, not a string, or empty; `severity` isn't exactly one of the three values; or it has no valid evidence id.
- A strength is dropped if: it isn't an object; `title` or `promote` is missing, not a string, or empty; or it has no valid evidence id.
- `category` not in `CATEGORIES` (or missing) → `"Other"`.
- Valid evidence ids are `int`s (not `bool`) in `1..n`. Others are removed. Duplicate ids are removed, keeping the first occurrence.
- Order of items is preserved.

**`ClaudeExtractor.plan(evidence: list[Evidence], restaurant_type: str | None) -> PlanDraft`**
- Makes exactly one Messages API call with `max_tokens=MAX_TOKENS_PLAN`, where `MAX_TOKENS_PLAN = 16000` is exported from `review_insights.extractor`.
- The prompt must contain:
  - every evidence `quote` with its `id` and `kind`
  - the words `critical`, `major` and `minor` with the severity definitions above
  - the list of `CATEGORIES`
  - if `restaurant_type` is given, that exact text, with an instruction to treat it as the type; if not, an instruction to infer the type from the quotes
  - an instruction that every action must be specific and concrete for this restaurant type
  - an instruction to reply with the JSON object only
- Cut-off (`stop_reason == "max_tokens"`) → `ExtractionError` containing `cut off`. SDK errors → `ExtractionError`.
- Returns `parse_plan_response(reply, len(evidence))`.
- `plan([], ...)` raises `InputError` without any API call.

**`assemble_plan(draft: PlanDraft, evidence: list[Evidence], review_of: list[int], date_of: list[datetime.date], restaurant_type: str | None) -> ActionPlan`** (pure function, exported; does the code-side rules)
- `review_of[i]` and `date_of[i]` give the review index and review date of `evidence[i]`. All three lists have equal length, otherwise `InputError`.
- **Kind filtering:** an issue keeps only evidence ids whose `kind == "complaint"`, and a strength keeps only ids whose `kind == "praise"`. An item left with no ids is dropped.
- `review_count` = number of **distinct** reviews among the item's remaining evidence.
- `quotes`: up to 3, taken from the item's evidence ordered by review date (newest first; ties by evidence id ascending), at most one per review, with no duplicate strings.
- **Tiering:**
  1. Every `critical` issue → `priority`, whatever its count.
  2. Every `major` issue with `review_count >= 2` → `priority`.
  3. If priority now holds fewer than 5 issues, add `minor` issues with `review_count >= 2`, in sort order, until priority holds 5 or none are left.
  4. Every other issue → `watch`: majors with count 1, all minors with count 1, and minors not added in step 3.
- **Sorting** (priority and watch separately): severity (critical, major, minor), then `review_count` descending, then original draft order.
- **Strengths:** sorted by `review_count` descending, then draft order.
- `restaurant_type`: if the argument is a non-empty string after stripping, use it with `type_source="given"`. Otherwise use `draft.restaurant_type` (or `"Unknown"` if empty) with `type_source="detected"`.
- `summary` = `draft.summary`.

**`build_report(..., planner=None, restaurant_type: str | None = None)`** (new keyword-only parameters)
- If `planner` is `None`, then `report.plan` is `None` and nothing else changes.
- Otherwise, after extraction, `build_report` builds the evidence list:
  - every mention from every included review (not only the 3 shown quotes)
  - in review input order, then mention order within each review
  - with category and kind as returned by extraction (after the existing mapping rules)
  - ids `1..len`, and `review_of` / `date_of` filled in alongside
- Then:
  - If the evidence is empty: no planner call; `plan = ActionPlan(type, source, "Not enough review text to make recommendations.", (), (), ())`, with type and source decided as in `assemble_plan` (`"Unknown"` / `"detected"` when no type is given).
  - Otherwise: call `planner.plan(evidence, restaurant_type)` exactly once and set `plan = assemble_plan(...)`.
  - `ExtractionError` from the planner propagates, and no report is produced.

**CLI**
- New option `--type TEXT` (optional), forwarded as `restaurant_type`.
- When `extractor` is `None`, the constructed `ClaudeExtractor` is also passed as the planner, so real runs always include a plan.
- When an `extractor` is injected, it's used as the planner only if it has a callable `plan`; otherwise `planner=None`.
- A planner `ExtractionError` → exit `4`, and no output file.

**HTML** (only when `report.plan` is not `None`; otherwise the output is unchanged)
- Placed **before** the existing praise and complaint category sections, in this order: summary, priority issues, watch list, strengths.
- `id="summary-text"` contains the summary. `id="restaurant-type"` contains the type text and has `data-source="given"` or `"detected"`.
- `id="priority-issues"` contains one element per priority issue; `id="watch-list"` contains one per watch issue.
  - Each issue element has `class="issue"`, `data-tier`, `data-severity`, `data-category`, `data-count` (= `review_count`).
  - Inside each issue element: an element with `class="issue-title"` (the title), one with `class="issue-action"` (the action), and the quotes as `<blockquote>` elements in order.
  - Issue elements appear in tier order.
- `id="strengths"` contains one element per strength, with `class="strength"`, `data-category` and `data-count`. Inside it: `class="strength-title"`, `class="strength-promote"` and `<blockquote>` quotes.
- If `plan.priority` is empty, the page contains an element with `id="no-priority-message"`.
- All plan text (written by the AI) is HTML-escaped. The no-script and no-external-resource rules still apply. Critical issues must be visually distinct, e.g. a red badge (not tested).

**Acceptance criteria**
- AC-60: `parse_plan_response` returns a `PlanDraft` from a valid object. It accepts a fenced reply.
- AC-61: `parse_plan_response` raises `ExtractionError` for each of: `"not json"`, `"[]"`, a missing `summary`, and `issues` that isn't a list.
- AC-62: `parse_plan_response` drops:
  - an issue with severity `"urgent"`
  - an issue with an empty title
  - an issue with an empty action
  - an issue whose only ids are `0`, `n+1`, `"2"` or `true`
  - a strength with an empty `promote`

  It also removes duplicate ids, keeping the first, and maps unknown category `"Parking"` to `"Other"`.
- AC-63: With a fake SDK, `plan(evidence, None)`:
  - makes exactly one call with `max_tokens=16000`
  - has a prompt containing every quote, every id, `critical`, `major`, `minor` and every category name
  - includes `"sushi restaurant"` in the prompt when called as `plan(evidence, "sushi restaurant")`

  Also: `stop_reason="max_tokens"` → `ExtractionError` containing `cut off`; an SDK exception → `ExtractionError`; `plan([], None)` → `InputError` with no call; `MAX_TOKENS_PLAN == 16000`.
- AC-64: **A single critical issue is a priority.** A critical issue backed by evidence from 1 review → `tier="priority"`, `review_count=1`.
- AC-65: A major issue with 2 distinct reviews → priority. A major issue with 1 review → watch.
- AC-66: **The minor fill rule.**
  - With 1 critical, 2 majors (count ≥ 2) and minors with counts 4, 3, 2, 1: priority = critical, the 2 majors, then the minors with counts 4 and 3 (5 total). Watch = the minors with counts 2 and 1.
  - With 5 or more critical/major priority issues, no minor issue is in priority.
  - With 0 critical/major issues and minors with counts 3, 2, 2, 1, 1, 1: priority = the minors with counts 3, 2 and 2. Watch = the three minors with count 1.
- AC-67: **Kind filtering and counting.**
  - An issue citing only praise evidence is dropped. A strength citing only complaint evidence is dropped.
  - Three evidence ids from the same review give `review_count == 1`.
  - Quotes are at most 3, newest review first, one per review, with no duplicates.
- AC-68: Priority is sorted critical → major → minor, then by count descending. Ties keep draft order.
- AC-69: `assemble_plan(..., restaurant_type="  Fried chicken shop ")` gives type `"Fried chicken shop"` with source `"given"`. With `None` or `""`, it gives the draft's type with source `"detected"`, or `"Unknown"` if the draft type is empty.
- AC-70: Mismatched lengths of `evidence`, `review_of` and `date_of` → `InputError`.
- AC-71: `build_report` with a fake planner:
  - The evidence passed contains every mention of every included non-empty review, in review order then mention order, with ids `1..n`. This includes more than 3 mentions in a category.
  - The planner is called exactly once.
  - `report.plan` equals `assemble_plan` applied to the draft.
- AC-72: `build_report` with `planner=None` → `report.plan is None`, and every earlier AC still holds. With a planner but no mentions (e.g. all reviews empty-text) → no planner call; `plan.summary == "Not enough review text to make recommendations."`; empty tuples.
- AC-73: A planner raising `ExtractionError` → `build_report` raises. Via `main` → exit 4 and no output file.
- AC-74: CLI:
  - `--type "sushi restaurant"` reaches the planner.
  - With `extractor=None` and a fake SDK, the run makes extraction calls plus exactly one plan call, and the HTML contains `id="priority-issues"`.
  - An injected extractor without `plan` → HTML without `id="priority-issues"`.
- AC-75: HTML with a plan:
  - `summary-text`, `restaurant-type` (with the right `data-source`), `priority-issues`, `watch-list` and `strengths` are present, in that document order, before the first `class="category"` element.
  - Each issue and strength element has the correct data attributes, title, action or promote text, and blockquotes.
  - An empty priority list → `id="no-priority-message"`.
- AC-76: AI-written text containing `<script>alert(1)</script>` or `"onmouseover=` in the summary, title, action, promote or restaurant type is escaped. The output still has no `<script`.
- AC-77: `render_html` on a report with `plan=None` is byte-for-byte identical to the output before Amendment 3 for the same report (existing render tests pass unchanged).

### Amendment 4: grounded recommendations
Goal: actions and promotion ideas must not state facts about the restaurant that no review supports, and complaints must be read in context. Actions stay just as specific.

**Change to `ClaudeExtractor.plan`:** the prompt must contain these two sentences, each verbatim and in addition to everything Amendment 3 requires:
- `GROUNDING RULE: Never state a fact about this restaurant (a price, a menu item, a dish name, an amenity, opening hours, a location detail, a rating or a statistic) unless an evidence quote states it; if a recommendation needs such a fact, tell the owner to fill it in, for example "add your actual bowl price".`
- `CONTEXT RULE: Read each quote in context, including sarcasm and comparisons; for example, "a $22 cup of flavored water" describing a soup is a complaint that the soup tastes watery and overpriced, not a complaint about a drink.`

It also keeps (or adds) an instruction that actions stay specific and operational. Steps, timings, roles and checks the owner could adopt are suggestions, not facts, and remain encouraged.

Nothing else changes: the same signature, JSON schema, call count, `max_tokens`, errors and HTML.

**Acceptance criteria**
- AC-78: With a fake SDK, the prompt sent by `plan(evidence, None)` and by `plan(evidence, "sushi restaurant")` contains both sentences above verbatim (exact substring match).
- AC-79: Every Amendment 3 criterion (AC-60 to AC-77) still holds.

### Amendment 5: structured outputs (guaranteed-valid JSON)
Goal: stop real reports failing with "LLM reply is not valid JSON". Each Claude call now sends a JSON schema through the API's structured outputs feature, so the reply always follows that schema. Supported by `claude-haiku-5-5`; per Claude's docs it is "always valid: no JSON parsing errors". Everything else (prompts, parsing rules, counts, HTML, CLI) is unchanged.

**New exported constants** in `review_insights.extractor`: `EXTRACT_SCHEMA`, `BATCH_SCHEMA`, `PLAN_SCHEMA`. Each is a plain `dict` and must equal exactly:
- `EXTRACT_SCHEMA`
  ```json
  {"type":"object","properties":{"mentions":{"type":"array","items":{"type":"object","properties":{"category":{"type":"string","enum":["Food","Service","Wait time","Price/Value","Cleanliness","Atmosphere","Other"]},"kind":{"type":"string","enum":["praise","complaint"]},"quote":{"type":"string"}},"required":["category","kind","quote"],"additionalProperties":false}}},"required":["mentions"],"additionalProperties":false}
  ```
- `BATCH_SCHEMA`: the same as `EXTRACT_SCHEMA`, except each mention item also has `"id":{"type":"integer"}`. In the item, `properties` order is `id, category, kind, quote` and `required` is `["id","category","kind","quote"]`.
- `PLAN_SCHEMA`
  ```json
  {"type":"object","properties":{"restaurant_type":{"type":"string"},"summary":{"type":"string"},"issues":{"type":"array","items":{"type":"object","properties":{"title":{"type":"string"},"severity":{"type":"string","enum":["critical","major","minor"]},"category":{"type":"string","enum":["Food","Service","Wait time","Price/Value","Cleanliness","Atmosphere","Other"]},"action":{"type":"string"},"evidence_ids":{"type":"array","items":{"type":"integer"}}},"required":["title","severity","category","action","evidence_ids"],"additionalProperties":false}},"strengths":{"type":"array","items":{"type":"object","properties":{"title":{"type":"string"},"category":{"type":"string","enum":["Food","Service","Wait time","Price/Value","Cleanliness","Atmosphere","Other"]},"promote":{"type":"string"},"evidence_ids":{"type":"array","items":{"type":"integer"}}},"required":["title","category","promote","evidence_ids"],"additionalProperties":false}}},"required":["restaurant_type","summary","issues","strengths"],"additionalProperties":false}
  ```
  The category enum lists `CATEGORIES` in order.

**API calls.** Every `client.messages.create(...)` call made by `ClaudeExtractor` adds the keyword argument `output_config={"format": {"type": "json_schema", "schema": <schema>}}`. All existing arguments (`model`, `max_tokens`, `messages`) stay as they are.
- `extract` uses `EXTRACT_SCHEMA`.
- `extract_batch` uses `BATCH_SCHEMA`.
- `plan` uses `PLAN_SCHEMA`.

The prompts may also describe the new object shape. They must still meet every earlier prompt requirement, including the verbatim Amendment 4 sentences.

**Reading replies.** Reply text is joined from text blocks as before. The cut-off check still applies.
- **New:** `stop_reason == "refusal"` raises `ExtractionError` containing `refused`.
- `extract` and `extract_batch` accept **either** of these:
  - (a) an object whose `mentions` value is a list: the list is passed on as the array; or
  - (b) a bare JSON array, the old format, still accepted for compatibility.

  After the same fence and whitespace tolerance as `parse_llm_response`, the array is handled exactly as before: `parse_llm_response` / `parse_batch_response` semantics, including every drop and mapping rule.
- An object without a list-valued `mentions` key, or any other top-level value, raises `ExtractionError`.
- `parse_llm_response`, `parse_batch_response` and `parse_plan_response` themselves are unchanged.
- `plan` is unchanged apart from the schema argument.

**Out of scope here:** retries, a different model, and changing parsing tolerance. The code still validates and drops bad items as before (defense in depth).

**Acceptance criteria**
- AC-80: `EXTRACT_SCHEMA`, `BATCH_SCHEMA` and `PLAN_SCHEMA` equal the dicts above exactly. Every object in them has `"additionalProperties": false`, and lists every property in `required`.
- AC-81: With a fake SDK:
  - `extract`, `extract_batch` and `plan` each pass `output_config={"format":{"type":"json_schema","schema":X}}`, with X being their schema.
  - `model`, `max_tokens` (`MAX_TOKENS`, `MAX_TOKENS_BATCH`, `MAX_TOKENS_PLAN`) and `messages` are still passed.
  - Exactly one call per method, as before.
- AC-82: `extract` given the reply `{"mentions":[{"category":"Food","kind":"praise","quote":"good soup"}]}` → `[Mention("Food","praise","good soup")]`. The bare array `[{"category":"Food","kind":"praise","quote":"good soup"}]` gives the same result.
- AC-83: `extract_batch(["a","b"])` given `{"mentions":[{"id":2,"category":"Service","kind":"complaint","quote":"slow"}]}` → `[[], [Mention("Service","complaint","slow")]]`. The bare-array form gives the same result.
- AC-84: `{"items":[]}`, `{"mentions":"x"}`, `5` or `"not json"` as an `extract` or `extract_batch` reply → `ExtractionError`. `{"mentions":[]}` → `[]` (extract) or `[[],[]]` (batch of 2).
- AC-85: `stop_reason="refusal"` on any of the three methods → `ExtractionError` containing `refused`. `stop_reason="max_tokens"` still gives `cut off`.
- AC-86: Every earlier criterion (AC-1 to AC-79) still holds, and all existing tests pass unchanged. Tests that assert the exact `create` kwargs may be updated only to allow the added `output_config`.

### Amendment 6: report redesign (bold poster style)

Goal: a busy owner sees what to fix first in a few seconds and opens only the details they want. Only the look and structure of `render_html` change. The data, counts, prompts, CLI and web app stay the same. Reports already saved keep their old look. Approved visual reference: `specs/report-redesign-mockup.html`. Match its colors, type, spacing, wording, phone layout and print layout.

**Contract.** Every earlier HTML rule still holds (ids, classes, data attributes, escaping, determinism, no `<script>`, nothing loaded from outside) except where this section replaces it.

- **Page order:** `restaurant-name`, `period`, `avg-rating` and `count-total`; then `summary-text` (with a plan) and the positive, neutral and negative counts with their bar; Fix first (`priority-issues`); Keep an eye on (`watch-list`); What customers love (`strengths`); Topic by topic (`id="topics"`); footer, which holds `restaurant-type` (with a plan) and the AI note.
- **Restaurant type position:** `restaurant-type` moves to the footer. This replaces the AC-75 rule that it comes before `priority-issues`. The order of the other plan ids is unchanged. The footer says the type was "worked out from your reviews" when detected and "you told us" when given.
- **Dates (replaces the ISO text rule for `period`):** `id="period"` contains two `<time>` elements. Each has `datetime="YYYY-MM-DD"` and text like `September 23, 2026` (English month name, no leading zero). Its collapsed text is `<start> to <end>`.
- **Expandable rows:** every `class="issue"` and `class="strength"` element is a `<details>` whose first child is a `<summary>` holding the review count (`1 review`, `5 reviews`) and the title. The action or promote text and the quotes are outside the `<summary>`.
- **What starts open:** only the first issue in `priority-issues` has `open`. Every other issue and strength starts closed.
- **Severity words:** each issue in `priority-issues` shows `Urgent` (critical), `Important` (major) or `Minor` (minor) inside its `<summary>`. `data-severity` keeps its original value. Watch issues show no severity word.
- **Colors:** Urgent is a solid red bar with pale red details, Important is yellow, Keep an eye on is blue, What customers love is green. A Minor issue in `priority-issues` uses the pale blue. Color is never the only signal.
- **Steps:** `issue-action` and `strength-promote` elements are `<ul>` lists with one `<li>` per sentence. A sentence ends at `.`, `!` or `?`, optionally followed by a closing quote or bracket, then whitespace, then a capital letter (optionally after an opening quote or bracket). These never end a sentence: abbreviations with inner dots (`p.m.`, `a.m.`, `e.g.`, `i.e.`) and `Mr.`, `Mrs.`, `Ms.`, `Dr.`, `St.`. No text is lost: the element's text with whitespace collapsed equals the original with whitespace collapsed. The boxes beside steps are drawn with CSS; there are no `<input>` elements.
- **Featured quote:** What customers love shows one large quote in `<blockquote id="featured-quote">`, outside `id="strengths"`. It is the longest quote of the first strength that is 80 characters or shorter (the first one if tied). If there is none, the element is absent. The quote also stays in its strength.
- **Topic by topic (replaces the "all praise before all complaints" order rule):** `id="topics"` contains one `<details class="topic" data-category="...">` per distinct category in `praise` or `complaints`. Its `<summary>` shows the category, the complaint count and the praise count (`0` when missing), with a red bar to the left and a green bar to the right of one shared line. All bars use one scale. Inside, the complaint `class="category"` element comes first, then the praise one. A `category` element exists only when its `CategoryStat` exists, with the same attributes and quotes as before. A missing side shows a short "None in these reviews" note.
- **Topic order:** by complaint count plus praise count, highest first. `Other` is always last. Ties keep the order of first appearance in `praise`, then `complaints`.
- **Topics start** closed when there is a plan and open when `plan=None`. If both lists are empty, `id="topics"` is absent.
- **Name styling:** if the first word of the name has 14 characters or fewer, it gets the red offset print, made with CSS (`data-text`), so `restaurant-name` text is still exactly the name. Names over 40 characters use a smaller heading (the 34-character sample name keeps the mockup size). No name, title, quote or step causes sideways scrolling, even one 200-character word.
- **Fonts:** Bricolage Grotesque and Literata (both SIL Open Font License) are shipped inside the package with their license texts and embedded in the page as `data:` fonts. Latin is always embedded. Latin Extended and Vietnamese are embedded only when the report's text has characters in those ranges. The page still works with system fonts if embedding fails. A normal English report is under 250 KB.
- **Print:** an `@media print` rule shows every Fix first issue in full, the other two lists as titles only, and the topic chart. Topic quotes print only when `plan=None`.
- **Accessibility:** visible keyboard focus on every `<summary>`, text contrast at least 4.5:1, works at 360 px wide, and `prefers-reduced-motion` turns transitions off.
- **Empty states:** with an empty priority list, Fix first shows `no-priority-message` and no severity explanation. An empty watch list or strengths list shows a short note. With `total == 0`, `empty-message` is shown and the bar is not.

**Replaces AC-77:** a `plan=None` report uses the new base style but contains no plan markup or plan-only CSS (the tokens the existing tests forbid). It no longer has to be byte-identical to the output before Amendment 3.

**Tests:** existing tests may change only where this section replaces a rule (dates, `restaurant-type` position, category order). Everything else must pass unchanged.

**Acceptance criteria**
- AC-87: With 3 priority issues, 2 watch issues and 2 strengths, all 7 are `<details>`; only the first priority issue has `open`.
- AC-88: Each row's first child is a `<summary>` containing the title and `1 review` or `5 reviews` (whitespace collapsed). The action or promote text and the blockquotes are not in it.
- AC-89: Priority issues with severity critical, major and minor show `Urgent`, `Important` and `Minor` in their summaries. `data-severity` is unchanged. A watch issue shows none of these words as a label.
- AC-90: Steps. `"Warm each bowl. Ladle the soup last."` gives 2 `<li>`. `"Quote 'the real thing'. Add a video."` gives 2. `"Say 'Welcome back.' Then seat them."` gives 2. `"Open at 5 p.m. Friday and Saturday."` gives 1. `"Ask Dr. Lee about it."` gives 1. `"Add a host"` gives 1. An empty string causes no crash. The collapsed text always equals the original.
- AC-91: Step text, featured quote and first name word containing `<script>alert(1)</script>` or `"onmouseover=` are escaped, also across a sentence split.
- AC-92: For `praise` Food 3, Service 1 and `complaints` Wait time 2, Service 4, Other 9, the topics are Service, Food, Wait time, Other. Service has a complaint `category` element and then a praise one. Food's summary shows `0` complaints and `3` praise.
- AC-93: Topics have no `open` with a plan and all have `open` when `plan=None`. With both lists empty, `id="topics"` is absent.
- AC-94: `period` for 2026-11-01 to 2026-11-30 has collapsed text `November 1, 2026 to November 30, 2026` and `<time>` values `2026-11-01` and `2026-11-30`.
- AC-95: Featured quote. Quotes of 10, 80 and 81 characters pick the 80-character one. Only an 81-character quote gives no element. No strengths gives no element.
- AC-96: An empty priority list shows `no-priority-message` and no issue is open. `total == 0` shows `empty-message` and `N/A`, with and without a plan.
- AC-97: The output has an `@media print` rule and no `<input>`, `<script`, or outside `src`, `href` or CSS `url()`. Every CSS `url()` starts with `data:`.
- AC-98: Embedded fonts. An English report has exactly 2 `@font-face` rules and is under 250,000 bytes. Restaurant name `Quán Phở` gives more than 2 `@font-face` rules. The font files and license texts are included in a built wheel.
- AC-99: `restaurant-name` text is exact for a one-word name, a name of several words, a name with a first word over 14 characters, and a 200-character single word.
- AC-101: Bar scale. The `topics` element's inline `style` sets `--bad-fr:<number>fr` and `--good-fr:<number>fr` (both above 0). In each topic summary, `<span class="half bad">` (complaints) comes before `<span class="half good">` (praise). Each holds one `<i style="--v:<number>">` when its count is above 0, and none when it is 0. A bar's drawn length is `--v` times its own side's `fr` number, and that value divided by the count is the same for every bar in the report, within 2%.
- AC-102: Summary bar. `<div class="split">` holds three spans with classes `p`, `n` and `g`, whose inline `flex` values are the positive, neutral and negative counts. It is absent when `total == 0`, with and without a plan.
- AC-103: Print and focus rules. The CSS has a `summary:focus-visible` rule with a visible `outline`. With a plan, the `@media print` rules include one for `.fix details::details-content` that sets `content-visibility:visible`, and `priority-issues` sits inside an element with class `fix`.
- AC-104 (checked in Chrome): the `Complaints` and `Praise` headings never break inside a word, and 4-digit topic counts don't touch the plus or minus mark, at 320, 360 and 1280 px, whichever side has more reviews. Opened topic quotes have the same spacing as the mockup.
- AC-100 (checked in Chrome by the test-reviewer): matches the mockup at 1280 px and 360 px wide; no sideways scrolling with hostile long text; rows open and close inside the web app's `sandbox=""` frame with the fonts loaded; the sample report prints on 3 pages.

## Out of scope
- Importing from Google Takeout, the Google Business Profile API, the Places API, or the UC San Diego dataset (roadmap; would be separate converters to this CSV format).
- Keyword-rule fallback or any analysis without an API key.
- Scheduling, email delivery, PDF, a web server or dashboard, user accounts, multiple restaurants per run.
- Trends over time / comparing periods.
- Languages other than what the LLM handles naturally; no translation step.
- Retries, rate limiting or caching of LLM calls. The asynchronous Message Batches API is also out of scope. (In-prompt batching and parallel calls were added in Amendment 2.)
- Reviewer names or any personal data (the CSV format has no such field).
- Writing, posting or replying to reviews.
