"""Data types and constants."""
from __future__ import annotations

import datetime
from dataclasses import dataclass, field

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
class ReportReview:
    date: datetime.date
    rating: int
    text: str
    mentions: tuple[Mention, ...]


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
    plan: "ActionPlan | None" = None
    reviews: tuple[ReportReview, ...] = field(default=(), compare=False)


@dataclass(frozen=True)
class Evidence:
    id: int
    kind: str
    category: str
    quote: str


@dataclass(frozen=True)
class DraftIssue:
    title: str
    severity: str
    category: str
    action: str
    evidence_ids: tuple[int, ...]


@dataclass(frozen=True)
class DraftStrength:
    title: str
    category: str
    promote: str
    evidence_ids: tuple[int, ...]


@dataclass(frozen=True)
class PlanDraft:
    restaurant_type: str
    summary: str
    issues: tuple[DraftIssue, ...]
    strengths: tuple[DraftStrength, ...]


@dataclass(frozen=True)
class Issue:
    title: str
    severity: str
    category: str
    action: str
    review_count: int
    quotes: tuple[str, ...]
    tier: str
    evidence_ids: tuple[int, ...] = field(default=(), compare=False)


@dataclass(frozen=True)
class Strength:
    title: str
    category: str
    promote: str
    review_count: int
    quotes: tuple[str, ...]
    evidence_ids: tuple[int, ...] = field(default=(), compare=False)


@dataclass(frozen=True)
class ActionPlan:
    restaurant_type: str
    type_source: str
    summary: str
    priority: tuple[Issue, ...]
    watch: tuple[Issue, ...]
    strengths: tuple[Strength, ...]
