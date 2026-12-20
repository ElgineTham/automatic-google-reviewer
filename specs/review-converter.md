# Spec: Review file converter (JSON, JSON Lines, Excel, CSV → standard CSV)

## Goal
Convert review exports from Google's API, scraper tools (Outscraper, Apify), review-management tools (Birdeye, ReviewTrackers) and similar sources into the standard `date,rating,text` CSV that the report tool reads. One converter handles any of these by matching field names against a list of common names, with command-line overrides when it can't tell. Rows it can't understand are skipped and reported. The converter never makes up data.

## Interface Contract

### Module, import and invocation
- Python 3.12, package `review_insights` (src layout). New module `src/review_insights/convert.py`.
- Import: `from review_insights.convert import convert_file, write_reviews_csv, ConversionResult, SkippedRow, main, RATING_ALIASES, TEXT_ALIASES, DATE_ALIASES`
- Command line: `python -m review_insights.convert INPUT --out OUTPUT [--date-col NAME] [--rating-col NAME] [--text-col NAME]`
- Reuses the existing `Review(date: datetime.date, rating: int, text: str)` and `InputError` from `review_insights`.
- New runtime dependency: `openpyxl`, added to `pyproject.toml` `dependencies` and installed into `.venv`.

### `convert_file(path, *, date_col=None, rating_col=None, text_col=None) -> ConversionResult`
`path` is a `str` or `os.PathLike`. The three keyword arguments are `str | None`. The function reads the file, finds the review records and columns, and converts each record. It has no side effects (it writes nothing).

**1. File type** comes from the extension, case-insensitive:
- `.json`: JSON
- `.jsonl` or `.ndjson`: JSON Lines
- `.xlsx`: Excel
- `.csv`: CSV

Any other extension raises `InputError` with a message containing `Unsupported file type`. A missing or unreadable file raises `InputError`.

**2. Records** (each record becomes a mapping of column name → value):
- **JSON:** decode the file as UTF-8 (a BOM is accepted).
  - If the top level is a list, each element is a record.
  - If the top level is an object, the records are the value of the **first key in document order** whose value is a non-empty list in which every element is an object (e.g. `{"reviews": [...], "averageRating": 4.5, "nextPageToken": "x"}` → the `reviews` list).
  - If there's no such key, or the top level is neither a list nor an object, raise `InputError` containing `No list of reviews found`.
  - Invalid JSON raises `InputError` containing `Invalid JSON`.
  - A list element that isn't an object is skipped with reason `not an object`.
- **JSON Lines:** each non-blank line is one record.
  - A line that isn't valid JSON is skipped with reason `invalid JSON`.
  - A line that's valid JSON but not an object is skipped with reason `not an object`.
  - Blank lines are ignored and don't count as rows.
- **Nested values (JSON and JSON Lines):** nested objects are flattened into dot-joined column names, e.g. `{"text": {"text": "Great", "languageCode": "en"}, "reviewer": {"displayName": "A"}}` → columns `text.text`, `text.languageCode` and `reviewer.displayName`. A key whose value is an object becomes only its flattened sub-columns, not a column itself. Lists inside a record are ignored as columns.
- **Excel:** use the first worksheet.
  - The header is the first row with at least one non-empty cell. Header cells are converted to strings and stripped.
  - Each later row with at least one non-empty cell is a record; fully empty rows are ignored and don't count as rows.
  - Columns with an empty header are ignored. With duplicate header names, the first occurrence wins.
  - A file that isn't a valid `.xlsx` raises `InputError` containing `Invalid Excel file`.
  - A worksheet with no non-empty row raises `InputError` containing `No reviews found`.
- **CSV:** decode as UTF-8 (a BOM is accepted).
  - The delimiter is whichever of `,`, `;` or tab appears most often in the header line. Ties and zero counts mean `,`. Standard CSV quoting applies.
  - Header names are stripped. With duplicates, the first wins. Fully empty rows are ignored.
  - An empty file raises `InputError` containing `No reviews found`.

**3. Columns.** The column list is the union of the column names across all records, in first-seen order. For CSV and Excel, it's the header order.
- **Override given** (e.g. `rating_col="Bewertung"`): the column must exist exactly (case-sensitive, after stripping the argument). Otherwise raise `InputError` with the message `Column "<name>" not found. Columns found: <c1>, <c2>, ...`.
- **No override:** detect the column by matching. Normalize each column name by lowercasing it and removing every character that isn't `a-z` or `0-9` (so `Review Text`, `review_text` and `reviewText` all become `reviewtext`, and `text.text` becomes `texttext`). Then walk the alias list in order; the **first alias** that equals some normalized column name selects that column. If several columns normalize to the same alias, the first in column order wins.
- **Alias lists** are exported as tuples, normalized, in priority order:
  - `RATING_ALIASES = ("rating", "stars", "starrating", "reviewrating", "score", "reviewscore", "overallrating", "reviewstars")`
  - `TEXT_ALIASES = ("text", "comment", "reviewtext", "content", "review", "body", "reviewbody", "message", "texttext", "reviewcomment", "snippet")`
  - `DATE_ALIASES = ("date", "createtime", "reviewdatetimeutc", "timecreated", "publishedat", "publishdate", "reviewdate", "createdat", "createdtime", "datecreated", "publishedatdate", "time", "timestamp", "reviewtimestamp")`
- **No match:** if any of the three fields isn't found, raise `InputError` with exactly `Couldn't find the <field> column. Columns found: <c1>, <c2>, .... Use --<field>-col to choose one.`, where `<field>` is `rating`, `text` or `date`. Fields are checked in the order rating, text, date, and the error names the first one missing.
- **Same column twice:** if the final mapping uses one column for two fields, raise `InputError` containing `same column`.

**4. Converting values.** Each record is converted on its own. A record that fails is skipped with the first failing reason, checked in the order rating, then date. A record missing the rating, date or text column entirely is treated as having an empty value for it.

- **Rating → int 1..5**
  - Empty: `None`, an empty string, or whitespace only → skip, `missing rating`.
  - `bool` → skip, `invalid rating`.
  - `int` or `float` → accepted if it equals a whole number from 1 to 5 (e.g. `4`, `4.0`).
  - A string, after stripping, is accepted if it's any of:
    - a whole number from 1 to 5, optionally with a `.0`-style zero fraction (`"5"`, `"4.0"`)
    - one of those followed by optional whitespace and `star` or `stars`, `/5` or `/ 5`, or `out of 5` (case-insensitive, e.g. `"5 stars"`, `"4/5"`, `"3 out of 5"`)
    - one of the words `ONE`, `TWO`, `THREE`, `FOUR`, `FIVE` (case-insensitive, Google's `starRating`)
  - Anything else → skip, `invalid rating`. This includes `0`, `6`, `4.5`, `"STAR_RATING_UNSPECIFIED"`, `"great"` and `"10/10"`.

- **Date → `datetime.date`.** The date is taken **as written**, with no time-zone conversion, except Unix timestamps, which use UTC.
  - Empty → skip, `missing date`.
  - `bool` → skip, `invalid date`.
  - A `datetime.datetime` value → its `.date()`. A `datetime.date` value → itself. Excel date cells arrive as these.
  - An `int` or `float`, or a string of only digits with an optional `.digits` part → a Unix timestamp.
    - If the absolute value is at least `100000000000` it's in milliseconds; otherwise seconds.
    - Converted to a UTC date. The resulting year must be from 1990 to 2100, otherwise skip, `invalid date`.
  - A string matching ISO `YYYY-MM-DD`, optionally followed by `T` or a space and a time with any suffix (e.g. `2026-11-03T18:22:00.123Z`, `2026-11-03 18:22:00`, `2026-11-03T18:22:00-08:00`) → the `YYYY-MM-DD` part.
  - A string matching US `M/D/YYYY` or `MM/DD/YYYY`, optionally followed by a space and any time → that month, day and year. The converter always reads these as US month/day.
  - The calendar date must be valid (e.g. `2026-02-30` → skip, `invalid date`). Anything else → skip, `invalid date`. This includes relative dates like `2 months ago` and `03.11.2026`.

- **Text → str**
  - `None` or a missing column → `""`.
  - Non-string values → `str(value)`.
  - The result is stripped. Inner newlines are kept.
  - **Google translation markers:** if the stripped text starts with `(Translated by Google)`:
    - If it contains `(Original)`, the text becomes everything after the first `(Original)`, stripped.
    - Otherwise the `(Translated by Google)` prefix is removed and the rest is stripped.
  - Empty text is allowed (rating-only reviews are kept).

**5. Result**
- `ConversionResult` is a frozen dataclass with these fields:
  - `reviews: tuple[Review, ...]`, in input order
  - `skipped: tuple[SkippedRow, ...]`, in input order
  - `date_col: str`, `rating_col: str`, `text_col: str`: the columns used
  - `columns: tuple[str, ...]`
- `SkippedRow(row: int, reason: str)` is a frozen dataclass.
  - `row` is the 1-based record number among records: for CSV and Excel the header and fully empty rows aren't counted; for JSON Lines blank lines aren't counted.
  - `reason` is exactly one of `missing rating`, `invalid rating`, `missing date`, `invalid date`, `invalid JSON` or `not an object`.
- If there are zero records at all (e.g. `[]`, or a header-only CSV), raise `InputError` containing `No reviews found`.
- With the JSON top-level-object rule, an empty list is never selected, so `{"reviews": []}` raises `No list of reviews found`.
- Column detection needs at least one record that's an object. If every record was skipped as `invalid JSON` or `not an object`, raise `InputError` containing `No reviews found`.
- If records exist but every one is skipped during value conversion, the result is returned normally with `reviews == ()`. The CLI treats that as an error.
- Deterministic: the same input always gives the same result.

### `write_reviews_csv(reviews, out_path) -> None`
- Writes a UTF-8 CSV file (no BOM) with the header `date,rating,text` and one row per review in the given order.
  - `date` is `YYYY-MM-DD`.
  - `rating` is the integer.
  - `text` is as given.
- Uses Python's `csv` module with default quoting, so text containing commas, quotes or newlines round-trips.
- Creates or overwrites `out_path`. It does not create missing parent directories (a missing parent raises `InputError`).
- **Guarantee:** `load_reviews(out_path)` returns reviews equal to the input.

### `main(argv: list[str] | None = None) -> int`
- **Arguments:** positional `INPUT`; required `--out PATH`; optional `--date-col`, `--rating-col`, `--text-col`.
- **Success:** convert, then write. Return `0` if at least one review was converted.
  - Prints to **stdout**: `Converted <n> reviews to <out>.` then `Columns used: date=<date_col>, rating=<rating_col>, text=<text_col>.`
  - If any rows were skipped, it then prints `Skipped <m> rows:`, followed by one line per skipped row, up to the first 20: `  row <r>: <reason>`. If more than 20 were skipped, it adds `  ... and <k> more`.
- **Errors:** an `InputError`, zero converted reviews (message `No reviews could be converted.` plus the skipped summary), or bad or missing arguments → print `Error: <message>` to **stderr**, return `2` (argparse usage errors may exit with `SystemExit(2)`), and **write no output file**. An existing output file is left untouched.
- `if __name__ == "__main__": sys.exit(main())` so `python -m review_insights.convert` works.
- No network access and no API key needed.

### Side effects
- `convert_file`: none.
- `write_reviews_csv`: writes `out_path` only.
- `main`: writes `--out` only on success.
- The input file is never modified.

### Test command
`.venv/bin/python -m pytest tests/ -q`. The system `python3` doesn't have `openpyxl`.

### File layout
- **Developer-owned (implementation):**
  - `src/review_insights/convert.py`
  - `pyproject.toml` (add `openpyxl`)
  - `README.md` (a short "Converting other files" section)
  - `examples/convert/`: small **fictional** sample files built from `examples/sample_reviews.csv` (Harbor Lane Noodle House), one each in the Google Business Profile API JSON layout, the Outscraper JSON layout, a Birdeye-style `.xlsx`, and a CSV with different column names. Never use real review data (`data/jangan/`) in committed files.
- **Tester-owned:** `tests/` (e.g. `tests/test_convert.py`). Tests build their own fixture files in `tmp_path`, using `openpyxl` to write `.xlsx` files.
- No overlap. Existing report-tool code and tests stay unchanged, and all existing tests must still pass.

## Acceptance Criteria

### Correct behavior
- AC-1: **Google API JSON.** `{"reviews":[{"starRating":"FIVE","comment":"Great soup","createTime":"2026-11-03T18:22:00Z"},{"starRating":"TWO","comment":"Cold","createTime":"2026-11-04T01:05:00Z"}],"averageRating":3.5,"totalReviewCount":2,"nextPageToken":"x"}` → reviews `[(2026-11-03, 5, "Great soup"), (2026-11-04, 2, "Cold")]`, columns used `starRating` / `comment` / `createTime`, and no skips.
- AC-2: **Outscraper JSON.** `[{"review_rating":4,"review_text":"Nice","review_datetime_utc":"11/03/2026 18:22:00","review_timestamp":1793730120}]` → `(2026-11-03, 4, "Nice")`, with date column `review_datetime_utc` (it comes before `reviewtimestamp` in the alias list).
- AC-3: **JSON Lines.** Three lines, one blank line and one invalid line `{oops` → the valid lines are converted, the invalid line is skipped as `invalid JSON` with the correct row number, and the blank line isn't counted.
- AC-4: **Excel.** A first sheet with the header `Review Date | Rating | Review` and rows whose `Review Date` cell is a real Excel date, plus a fully empty row in the middle → the reviews are converted, the empty row is ignored, and the columns used are `Review Date`, `Rating` and `Review`. A second sheet is ignored.
- AC-5: **CSV with other names and a semicolon delimiter.** Header `Stars;Comment;Published At`, plus a UTF-8 BOM → converted correctly.
- AC-6: **Nested fields.** `[{"rating":5,"text":{"text":"Yum","languageCode":"en"},"publishTime":"2026-10-01T00:00:00Z","createTime":"2026-09-30T00:00:00Z"}]` → text `"Yum"` (via `text.text`), and the date comes from `createTime` (`createtime` comes before any `publishtime`, which isn't in the list) → 2026-09-30.
- AC-7: **Overrides.** A CSV with the header `Bewertung,Kommentar,Datum` and no overrides → `InputError` with exactly `Couldn't find the rating column. Columns found: Bewertung, Kommentar, Datum. Use --rating-col to choose one.` With `rating_col="Bewertung", text_col="Kommentar", date_col="Datum"` → converts.
- AC-8: **Rating forms.** `5`, `5.0`, `"5"`, `" 4.0 "`, `"5 stars"`, `"1 star"`, `"4/5"`, `"4 / 5"`, `"3 out of 5"`, `"FIVE"`, `"four"` → 5, 5, 5, 4, 5, 1, 4, 4, 3, 5, 4.
- AC-9: **Date forms.**
  - `"2026-11-03"`, `"2026-11-03T23:59:59-08:00"`, `"2026-11-03 18:22:00"` and `"11/3/2026"` → 2026-11-03.
  - `1793730120` (seconds), `1793730120000` (ms) and `"1793730120"` → 2026-11-03 (UTC).
  - A `datetime.datetime(2026,11,3,23,0)` Excel cell → 2026-11-03.
- AC-10: **Translation markers.**
  - `"(Translated by Google) Very good\n\n(Original)\n아주 좋아요"` → `"아주 좋아요"`.
  - `"(Translated by Google) Very good"` → `"Very good"`.
  - Text without the marker is unchanged apart from stripping.
- AC-11: **Rating-only reviews are kept.** A text value of `null`, `""` or a missing text key in a record → a review with text `""`.
- AC-12: **Round trip.** `write_reviews_csv` on reviews whose text contains a comma, a double quote, a newline and Korean → `load_reviews` returns equal reviews, and the file starts with `date,rating,text`.
- AC-13: **CLI success.** `main([input, "--out", out])` returns 0, writes the CSV, and prints `Converted <n> reviews to <out>.` and the `Columns used:` line. With skips, it prints `Skipped <m> rows:` and the row lines.
- AC-14: **Determinism.** Converting the same file twice gives equal results and byte-identical output files.

### Invalid input / error behavior
- AC-15: Unsupported extension (`.txt`, `.xls`, `.html`) → `InputError` containing `Unsupported file type`. Via `main` → exit 2, `Error:` on stderr, no output file.
- AC-16: Missing input file → `InputError`. Via `main` → exit 2, no output file.
- AC-17: Invalid JSON (`{"reviews": [`) → `InputError` containing `Invalid JSON`. A non-xlsx file named `x.xlsx` → `InputError` containing `Invalid Excel file`.
- AC-18: `{"meta": 1, "items": "none"}` and the JSON value `5` → `InputError` containing `No list of reviews found`.
- AC-19: An override naming an absent column → `InputError` with exactly `Column "Nope" not found. Columns found: ...`.
- AC-20: An override mapping `text_col` and `date_col` to the same column → `InputError` containing `same column`.
- AC-21: **Rejected ratings,** each skipped with the given reason: `null` / `""` / `"  "` → `missing rating`; `0`, `6`, `4.5`, `"4.5"`, `true`, `"STAR_RATING_UNSPECIFIED"`, `"great"`, `"10/10"` and `"0 stars"` → `invalid rating`.
- AC-22: **Rejected dates:** `null` / `""` → `missing date`; `"2 months ago"`, `"03.11.2026"`, `"2026-02-30"`, `"13/01/2026"`, `true` and `5` (a timestamp in 1970, before 1990) → `invalid date`.
- AC-23: A record with both a bad rating and a bad date is skipped once, with reason `invalid rating` (rating is checked first).
- AC-24: All records skipped → `convert_file` returns `reviews == ()`. `main` → exit 2, stderr contains `No reviews could be converted.`, and no output file. An existing output file keeps its bytes.
- AC-25: `[]`, a header-only CSV, an `.xlsx` with an empty sheet, and an empty `.csv` file → `InputError` containing `No reviews found`. `{"reviews": []}` → `No list of reviews found`.
- AC-26: A missing parent directory for `--out` → exit 2 and no file created.

### Edge cases
- AC-27: Boundaries:
  - Ratings `1` and `5` are accepted; `0` and `6` are rejected.
  - Timestamps:
    - `631152000` (1990-01-01 UTC) is accepted. `631151999` (1989-12-31) is rejected.
    - `99999999999` is read as seconds (year about 5138) and rejected as out of range. `100000000000` is read as milliseconds (1973) and rejected.
    - `4133980799` (2100-12-31 UTC) is accepted. `4133980800` (2101-01-01) is rejected.
- AC-28: The JSON top-level object rule:
  - `{"a": [], "b": [1, 2], "c": [{"rating": 5, ...}], "d": [{...}]}` → records from `c` (the first key whose value is a non-empty all-object list).
  - `{"c": [{"rating":5}, 7]}` → no qualifying key, so `No list of reviews found`.
- AC-29: Alias priority:
  - A file with both `rating` and `stars` columns uses `rating`.
  - Both `text` and `comment` → `text`.
  - Both `date` and `createTime` → `date`.
  - Columns `Rating` and `rating` (the same alias) → the first in column order.
- AC-30: In a JSON list, a non-object element (e.g. `"x"` or `3`) is skipped as `not an object`, and the row numbers of later records still count it.
- AC-31: Row numbering:
  - CSV with a fully empty row between data rows: the record after it is numbered as if the empty row weren't there.
  - Excel likewise.
  - JSON Lines with a blank line: same.
- AC-32: More than 20 skipped rows → the CLI lists the first 20, then `  ... and <k> more`, where k is the correct remainder. Exactly 20 → no `... and` line.
- AC-33: A delimiter tie in the CSV header (one `,` and one `;`) → comma. A tab-delimited header with more tabs than commas → tab.
- AC-34: Duplicate CSV or Excel header names → the first occurrence's values are used.
- AC-35: Excel numeric ratings (`5` stored as a float `5.0`) are accepted. A text cell `"4"` is accepted. An Excel date cell and an ISO date string cell in the same column both convert.
- AC-36: Very long text (10,000 characters) and emoji or Korean text are kept unchanged through convert and write.
- AC-37: The input file is unchanged after conversion (same bytes).
- AC-38: All existing tests (523) still pass.

## Out of scope
- Old `.xls`, `.ods`, PDF and HTML files. Excel sheets other than the first. Choosing a sheet.
- Nested "place → reviews" wrappers (e.g. Outscraper's raw API response with `reviews_data` inside each place). Only the top-level list or the first list-of-objects key is supported.
- Rating scales other than 1–5 (e.g. out of 10, 0–5 decimals), sub-ratings, and Facebook yes/no recommendations.
- Relative dates ("2 months ago"), time-zone conversion of written dates, and day-first dates (DD/MM/YYYY).
- Removing duplicate reviews, merging several files, reviewer names, owner replies, and languages other than keeping the Google original text.
- Fetching reviews from any API or website. Running the report directly from non-CSV files.
