"""Building the report from reviews and an extractor."""
from __future__ import annotations

import datetime
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_EXCEPTION

from .errors import ExtractionError, InputError
from .loader import sentiment_of
from .models import CATEGORIES, ActionPlan, CategoryStat, Evidence, Report, ReportReview
from .plan import assemble_plan

_MAX_QUOTES = 3


def _run_parallel(tasks, concurrency: int) -> list:
    """Run zero-argument callables; results are returned by position.

    The first failure cancels tasks that have not started and is re-raised.
    """
    if concurrency == 1 or len(tasks) <= 1:
        return [t() for t in tasks]
    with ThreadPoolExecutor(max_workers=min(concurrency, len(tasks))) as pool:
        futures = [pool.submit(t) for t in tasks]
        wait(futures, return_when=FIRST_EXCEPTION)
        for f in futures:
            if f.done() and not f.cancelled() and f.exception() is not None:
                for g in futures:
                    g.cancel()
                break
        # Leaving the with-block waits for calls already running.
    for f in futures:
        if not f.cancelled() and f.exception() is not None:
            raise f.exception()
    return [f.result() for f in futures]


def _extract_all(included, extractor, batch_size: int, concurrency: int) -> list:
    """Mentions per included review (same order); empty-text reviews get []."""
    result: list = [[] for _ in included]
    idx = [i for i, r in enumerate(included) if r.text.strip()]
    texts = [included[i].text for i in idx]
    if callable(getattr(extractor, "extract_batch", None)):
        chunks = [texts[k : k + batch_size] for k in range(0, len(texts), batch_size)]

        def call(chunk):
            def run():
                out = extractor.extract_batch(chunk)
                if not isinstance(out, list) or len(out) != len(chunk):
                    got = len(out) if isinstance(out, list) else type(out).__name__
                    raise ExtractionError(
                        f"extractor returned {got} results for a batch of {len(chunk)} reviews"
                    )
                return out
            return run

        flat = [m for part in _run_parallel([call(c) for c in chunks], concurrency) for m in part]
    else:
        flat = _run_parallel([(lambda t=t: extractor.extract(t)) for t in texts], concurrency)
    for i, mentions in zip(idx, flat):
        result[i] = mentions
    return result


def build_report(
    reviews,
    extractor,
    *,
    end_date: datetime.date,
    days: int = 30,
    restaurant_name: str = "Restaurant",
    batch_size: int = 30,
    concurrency: int = 4,
    planner=None,
    restaurant_type: str | None = None,
) -> Report:
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650:
        raise InputError(f"days must be an integer from 1 to 3650, got {days!r}")
    for label, value, hi in (("batch_size", batch_size, 100), ("concurrency", concurrency, 16)):
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= hi:
            raise InputError(f"{label} must be an integer from 1 to {hi}, got {value!r}")
    name = restaurant_name.strip() if isinstance(restaurant_name, str) else ""
    if not name:
        name = "Restaurant"
    start = end_date - datetime.timedelta(days=days - 1)

    included = [r for r in reviews if start <= r.date <= end_date]
    counts = {"positive": 0, "neutral": 0, "negative": 0}
    for r in included:
        counts[sentiment_of(r.rating)] += 1
    mentions_by_review = _extract_all(included, extractor, batch_size, concurrency)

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

    plan = None
    if planner is not None:
        evidence: list[Evidence] = []
        review_of: list[int] = []
        date_of: list[datetime.date] = []
        for i, mentions in enumerate(mentions_by_review):
            for m in mentions:
                evidence.append(Evidence(len(evidence) + 1, m.kind, m.category, m.quote))
                review_of.append(i)
                date_of.append(included[i].date)
        if evidence:
            draft = planner.plan(evidence, restaurant_type)
            plan = assemble_plan(draft, evidence, review_of, date_of, restaurant_type)
        else:
            given = restaurant_type.strip() if isinstance(restaurant_type, str) else ""
            plan = ActionPlan(
                given or "Unknown", "given" if given else "detected",
                "Not enough review text to make recommendations.", (), (), (),
            )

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
        plan=plan,
        reviews=tuple(
            ReportReview(r.date, r.rating, r.text if r.text.strip() else "", tuple(mentions))
            for r, mentions in zip(included, mentions_by_review)
        ),
    )
