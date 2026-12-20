"""Reading reviews from CSV and classifying ratings."""
from __future__ import annotations

import csv
import datetime
import os
import re

from .errors import InputError
from .models import Review

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_RATING_RE = re.compile(r"[1-5]")


def sentiment_of(rating: int) -> str:
    if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
        raise InputError(f"rating must be an integer from 1 to 5, got {rating!r}")
    if rating >= 4:
        return "positive"
    if rating == 3:
        return "neutral"
    return "negative"


def load_reviews(path: str | os.PathLike) -> list[Review]:
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            return _read(fh)
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"cannot read {os.fspath(path)}: {exc}") from exc
    except csv.Error as exc:
        raise InputError(f"invalid CSV file: {exc}") from exc


def _read(fh) -> list[Review]:
    reader = csv.reader(fh)
    try:
        header = next(reader)
    except StopIteration:
        raise InputError("CSV file is empty: missing header row") from None
    names = [h.strip() for h in header]
    for col in ("date", "rating", "text"):
        if col not in names:
            raise InputError(f"missing required column: {col}")
    i_date, i_rating, i_text = (names.index(c) for c in ("date", "rating", "text"))

    def cell(row: list[str], idx: int) -> str:
        return row[idx] if idx < len(row) else ""

    reviews: list[Review] = []
    n = 0
    for row in reader:
        if not row:  # completely blank line
            continue
        n += 1
        raw_date = cell(row, i_date).strip()
        if not _DATE_RE.fullmatch(raw_date):
            raise InputError(f"row {n}: invalid date {raw_date!r} (expected YYYY-MM-DD)")
        try:
            d = datetime.date.fromisoformat(raw_date)
        except ValueError:
            raise InputError(f"row {n}: invalid date {raw_date!r} (expected YYYY-MM-DD)") from None
        raw_rating = cell(row, i_rating).strip()
        if not _RATING_RE.fullmatch(raw_rating):
            raise InputError(f"row {n}: invalid rating {raw_rating!r} (expected integer 1-5)")
        reviews.append(Review(d, int(raw_rating), cell(row, i_text).strip()))
    return reviews
