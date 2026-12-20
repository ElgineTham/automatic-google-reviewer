"""Convert review exports (JSON, JSON Lines, Excel, CSV) into the standard date,rating,text CSV."""
from __future__ import annotations

import argparse
import csv
import datetime
import io
import json
import math
import os
import re
import sys
from dataclasses import dataclass

from .errors import InputError
from .models import Review

RATING_ALIASES = (
    "rating", "stars", "starrating", "reviewrating", "score", "reviewscore",
    "overallrating", "reviewstars",
)
TEXT_ALIASES = (
    "text", "comment", "reviewtext", "content", "review", "body", "reviewbody",
    "message", "texttext", "reviewcomment", "snippet",
)
DATE_ALIASES = (
    "date", "createtime", "reviewdatetimeutc", "timecreated", "publishedat", "publishdate",
    "reviewdate", "createdat", "createdtime", "datecreated", "publishedatdate", "time",
    "timestamp", "reviewtimestamp",
)


@dataclass(frozen=True)
class SkippedRow:
    row: int
    reason: str


@dataclass(frozen=True)
class ConversionResult:
    reviews: tuple[Review, ...]
    skipped: tuple[SkippedRow, ...]
    date_col: str
    rating_col: str
    text_col: str
    columns: tuple[str, ...]


# ---------------------------------------------------------------- reading records

# A record is either a dict (column -> value) or a str (the skip reason).


def _flatten(obj: dict, prefix: str, out: dict) -> None:
    for key, value in obj.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            _flatten(value, name + ".", out)
        elif isinstance(value, list):
            continue
        else:
            out.setdefault(name, value)


def _flat(obj: dict) -> dict:
    out: dict = {}
    _flatten(obj, "", out)
    return out


def _read_bytes(path: str) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc


def _decode(data: bytes, path: str) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"cannot read {path}: not valid UTF-8 ({exc})") from exc


def _json_records(path: str) -> list:
    text = _decode(_read_bytes(path), path)
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise InputError(f"Invalid JSON: {exc}") from exc
    if isinstance(data, dict):
        items = None
        for value in data.values():
            if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
                items = value
                break
        if items is None:
            raise InputError("No list of reviews found in the JSON file.")
    elif isinstance(data, list):
        items = data
    else:
        raise InputError("No list of reviews found in the JSON file.")
    return [_flat(i) if isinstance(i, dict) else "not an object" for i in items]


def _jsonl_records(path: str) -> list:
    text = _decode(_read_bytes(path), path)
    records: list = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except (ValueError, RecursionError):
            records.append("invalid JSON")
            continue
        records.append(_flat(value) if isinstance(value, dict) else "not an object")
    return records


def _is_empty_cell(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _excel_records(path: str) -> tuple[list, list[str]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover
        raise InputError("Excel support needs the openpyxl package") from exc
    data = _read_bytes(path)
    try:
        wb = load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:
        raise InputError(f"Invalid Excel file: {exc}") from exc
    try:
        ws = wb.worksheets[0]
        rows = [r for r in ws.iter_rows(values_only=True) if not all(_is_empty_cell(c) for c in r)]
    except Exception as exc:
        raise InputError(f"Invalid Excel file: {exc}") from exc
    finally:
        wb.close()
    if not rows:
        raise InputError("No reviews found in the Excel file.")
    header_cells = [("" if c is None else str(c).strip()) for c in rows[0]]
    index: dict[str, int] = {}
    for i, name in enumerate(header_cells):
        if name and name not in index:
            index[name] = i
    records = []
    for row in rows[1:]:
        records.append({name: (row[i] if i < len(row) else None) for name, i in index.items()})
    return records, list(index)


def _csv_records(path: str) -> tuple[list, list[str]]:
    text = _decode(_read_bytes(path), path)
    header_line = ""
    for line in text.splitlines():
        if line.strip():
            header_line = line
            break
    counts = {d: header_line.count(d) for d in (",", ";", "\t")}
    best = max(counts.values())
    delim = "," if best == 0 or counts[","] == best else (";" if counts[";"] == best else "\t")
    try:
        rows = [r for r in csv.reader(io.StringIO(text, newline=""), delimiter=delim)
                if not all(not c.strip() for c in r)]
    except csv.Error as exc:
        raise InputError(f"invalid CSV file: {exc}") from exc
    if not rows:
        raise InputError("No reviews found in the CSV file.")
    index: dict[str, int] = {}
    for i, name in enumerate(h.strip() for h in rows[0]):
        if name and name not in index:
            index[name] = i
    records = []
    for row in rows[1:]:
        records.append({name: (row[i] if i < len(row) else "") for name, i in index.items()})
    return records, list(index)


# ---------------------------------------------------------------- columns

def _normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _choose(field: str, override: str | None, aliases: tuple[str, ...],
            columns: list[str]) -> str:
    if override is not None:
        name = override.strip()
        if name not in columns:
            raise InputError(f'Column "{name}" not found. Columns found: {", ".join(columns)}')
        return name
    normalized = [_normalize(c) for c in columns]
    for alias in aliases:
        for col, norm in zip(columns, normalized):
            if norm == alias:
                return col
    raise InputError(
        f"Couldn't find the {field} column. Columns found: {', '.join(columns)}. "
        f"Use --{field}-col to choose one."
    )


# ---------------------------------------------------------------- value parsing

class _Skip(Exception):
    def __init__(self, reason: str):
        self.reason = reason


_RATING_STR = re.compile(
    r"([1-5])(?:\.0+)?(?:\s*(?:stars?|/\s*5|out\s+of\s+5))?", re.IGNORECASE | re.ASCII)
_RATING_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def _parse_rating(value) -> int:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise _Skip("missing rating")
    if isinstance(value, bool):
        raise _Skip("invalid rating")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise _Skip("invalid rating")
        if value == int(value) and 1 <= value <= 5:
            return int(value)
        raise _Skip("invalid rating")
    if isinstance(value, str):
        s = value.strip()
        m = _RATING_STR.fullmatch(s)
        if m:
            return int(m.group(1))
        word = _RATING_WORDS.get(s.lower())
        if word:
            return word
    raise _Skip("invalid rating")


_NUMERIC_STR = re.compile(r"\d+(?:\.\d+)?", re.ASCII)
_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ]\d.*)?", re.ASCII | re.DOTALL)
_US_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})(?: \d.*)?", re.ASCII | re.DOTALL)
_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)


def _from_timestamp(num: float) -> datetime.date:
    if not math.isfinite(num):
        raise _Skip("invalid date")
    seconds = num / 1000 if abs(num) >= 100000000000 else num
    try:
        d = (_EPOCH + datetime.timedelta(seconds=seconds)).date()
    except (OverflowError, ValueError, OSError):
        raise _Skip("invalid date") from None
    if not 1990 <= d.year <= 2100:
        raise _Skip("invalid date")
    return d


def _ymd(y: int, m: int, d: int) -> datetime.date:
    try:
        return datetime.date(y, m, d)
    except ValueError:
        raise _Skip("invalid date") from None


def _parse_date(value) -> datetime.date:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise _Skip("missing date")
    if isinstance(value, bool):
        raise _Skip("invalid date")
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, (int, float)):
        return _from_timestamp(float(value))
    if isinstance(value, str):
        s = value.strip()
        if _NUMERIC_STR.fullmatch(s):
            return _from_timestamp(float(s))
        m = _ISO_DATE.fullmatch(s)
        if m:
            return _ymd(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = _US_DATE.fullmatch(s)
        if m:
            return _ymd(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    raise _Skip("invalid date")


_MARK = "(Translated by Google)"
_ORIG = "(Original)"


def _parse_text(value) -> str:
    if value is None:
        return ""
    text = (value if isinstance(value, str) else str(value)).strip()
    if text.startswith(_MARK):
        if _ORIG in text:
            text = text.split(_ORIG, 1)[1].strip()
        else:
            text = text[len(_MARK):].strip()
    return text


# ---------------------------------------------------------------- public API

_EXTENSIONS = {".json": "json", ".jsonl": "jsonl", ".ndjson": "jsonl", ".xlsx": "xlsx",
               ".csv": "csv"}


def convert_file(path, *, date_col=None, rating_col=None, text_col=None) -> ConversionResult:
    p = os.fspath(path)
    kind = _EXTENSIONS.get(os.path.splitext(p)[1].lower())
    if kind is None:
        raise InputError(
            f"Unsupported file type: {os.path.splitext(p)[1] or p}. "
            "Use .json, .jsonl, .ndjson, .xlsx or .csv."
        )
    header: list[str] | None = None
    if kind == "json":
        records = _json_records(p)
    elif kind == "jsonl":
        records = _jsonl_records(p)
    elif kind == "xlsx":
        records, header = _excel_records(p)
    else:
        records, header = _csv_records(p)
    if not records:
        raise InputError("No reviews found in the file.")
    if header is None:
        seen: dict[str, None] = {}
        for rec in records:
            if isinstance(rec, dict):
                for key in rec:
                    seen.setdefault(key, None)
        columns = list(seen)
    else:
        columns = header
    if not any(isinstance(r, dict) for r in records):
        raise InputError("No reviews found in the file.")

    rating_name = _choose("rating", rating_col, RATING_ALIASES, columns)
    text_name = _choose("text", text_col, TEXT_ALIASES, columns)
    date_name = _choose("date", date_col, DATE_ALIASES, columns)
    if len({rating_name, text_name, date_name}) < 3:
        raise InputError(
            f'Two fields use the same column. Rating="{rating_name}", text="{text_name}", '
            f'date="{date_name}". Choose different columns.'
        )

    reviews: list[Review] = []
    skipped: list[SkippedRow] = []
    for n, rec in enumerate(records, start=1):
        if isinstance(rec, str):
            skipped.append(SkippedRow(n, rec))
            continue
        try:
            rating = _parse_rating(rec.get(rating_name))
            date = _parse_date(rec.get(date_name))
        except _Skip as skip:
            skipped.append(SkippedRow(n, skip.reason))
            continue
        reviews.append(Review(date, rating, _parse_text(rec.get(text_name))))
    return ConversionResult(
        reviews=tuple(reviews), skipped=tuple(skipped), date_col=date_name,
        rating_col=rating_name, text_col=text_name, columns=tuple(columns),
    )


def write_reviews_csv(reviews, out_path) -> None:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(["date", "rating", "text"])
    for r in reviews:
        writer.writerow([r.date.isoformat(), int(r.rating), r.text])
    try:
        data = buf.getvalue().encode("utf-8")
    except UnicodeEncodeError as exc:
        raise InputError(f"cannot write {os.fspath(out_path)}: {exc}") from exc
    try:
        with open(out_path, "wb") as fh:
            fh.write(data)
    except OSError as exc:
        raise InputError(f"cannot write {os.fspath(out_path)}: {exc}") from exc


# ---------------------------------------------------------------- command line

def _skip_lines(skipped: tuple[SkippedRow, ...]) -> list[str]:
    lines = [f"Skipped {len(skipped)} rows:"]
    lines += [f"  row {s.row}: {s.reason}" for s in skipped[:20]]
    if len(skipped) > 20:
        lines.append(f"  ... and {len(skipped) - 20} more")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m review_insights.convert",
        description="Convert a review file (JSON, JSON Lines, Excel, CSV) to date,rating,text CSV.",
    )
    parser.add_argument("input", metavar="INPUT")
    parser.add_argument("--out", required=True, metavar="OUTPUT")
    parser.add_argument("--date-col")
    parser.add_argument("--rating-col")
    parser.add_argument("--text-col")
    args = parser.parse_args(argv)
    try:
        result = convert_file(args.input, date_col=args.date_col, rating_col=args.rating_col,
                              text_col=args.text_col)
        if not result.reviews:
            lines = ["Error: No reviews could be converted."]
            if result.skipped:
                lines += _skip_lines(result.skipped)
            print("\n".join(lines), file=sys.stderr)
            return 2
        write_reviews_csv(result.reviews, args.out)
    except InputError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(f"Converted {len(result.reviews)} reviews to {args.out}.")
    print(f"Columns used: date={result.date_col}, rating={result.rating_col}, "
          f"text={result.text_col}.")
    if result.skipped:
        print("\n".join(_skip_lines(result.skipped)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
