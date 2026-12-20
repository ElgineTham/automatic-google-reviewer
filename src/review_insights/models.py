"""Data types and constants."""
from __future__ import annotations

import datetime
from dataclasses import dataclass

CATEGORIES: tuple[str, ...] = (
    "Food",
    "Service",
    "Wait time",
    "Price/Value",
    "Cleanliness",
    "Atmosphere",
    "Other",
)


@dataclass(frozen=True)
class Review:
    date: datetime.date
    rating: int
    text: str


@dataclass(frozen=True)
class Mention:
    category: str
    kind: str
    quote: str


@dataclass(frozen=True)
class CategoryStat:
    category: str
    count: int
    quotes: tuple[str, ...]


@dataclass(frozen=True)
class Report:
    restaurant_name: str
    period_start: datetime.date
    period_end: datetime.date
    total: int
    positive: int
    neutral: int
    negative: int
    average_rating: float | None
    praise: tuple[CategoryStat, ...]
    complaints: tuple[CategoryStat, ...]
