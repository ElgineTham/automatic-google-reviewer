"""Building the report from reviews and an extractor."""
from __future__ import annotations

import datetime

from .errors import InputError
from .loader import sentiment_of
from .models import CATEGORIES, CategoryStat, Report

_MAX_QUOTES = 3


def build_report(
    reviews,
    extractor,
    *,
    end_date: datetime.date,
    days: int = 30,
    restaurant_name: str = "Restaurant",
) -> Report:
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650:
        raise InputError(f"days must be an integer from 1 to 3650, got {days!r}")
    name = restaurant_name.strip() if isinstance(restaurant_name, str) else ""
    if not name:
        name = "Restaurant"
    start = end_date - datetime.timedelta(days=days - 1)

    included = [r for r in reviews if start <= r.date <= end_date]
    counts = {"positive": 0, "neutral": 0, "negative": 0}
    mentions_by_review = []
    for r in included:
        counts[sentiment_of(r.rating)] += 1
        mentions_by_review.append(extractor.extract(r.text) if r.text.strip() else [])

    # Most recent first; sorted() is stable so ties keep input order.
    order = sorted(range(len(included)), key=lambda i: included[i].date, reverse=True)

    def aggregate(kind: str) -> tuple[CategoryStat, ...]:
        stats = []
        for cat in CATEGORIES:
            count = 0
            quotes: list[str] = []
            for i in order:
                first = next(
                    (m for m in mentions_by_review[i] if m.kind == kind and m.category == cat),
                    None,
                )
                if first is None:
                    continue
                count += 1
                if len(quotes) < _MAX_QUOTES and first.quote not in quotes:
                    quotes.append(first.quote)
            if count:
                stats.append(CategoryStat(cat, count, tuple(quotes)))
        return tuple(sorted(stats, key=lambda s: -s.count))  # stable: canonical order on ties

    total = len(included)
    average = round(sum(r.rating for r in included) / total, 2) if total else None
    return Report(
        restaurant_name=name,
        period_start=start,
        period_end=end_date,
        total=total,
        positive=counts["positive"],
        neutral=counts["neutral"],
        negative=counts["negative"],
        average_rating=average,
        praise=aggregate("praise"),
        complaints=aggregate("complaint"),
    )
