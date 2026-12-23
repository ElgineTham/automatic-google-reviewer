"""Code-side rules that turn an AI draft into an action plan."""
from __future__ import annotations

import datetime

from .errors import InputError
from .models import ActionPlan, Evidence, Issue, PlanDraft, Strength

_MAX_QUOTES = 3
_PRIORITY_TARGET = 5
_RANK = {"critical": 0, "major": 1, "minor": 2}


def assemble_plan(
    draft: PlanDraft,
    evidence: list[Evidence],
    review_of: list[int],
    date_of: list[datetime.date],
    restaurant_type: str | None,
) -> ActionPlan:
    if not len(evidence) == len(review_of) == len(date_of):
        raise InputError("evidence, review_of and date_of must have the same length")
    by_id = {e.id: i for i, e in enumerate(evidence)}

    def resolve(ids, kind):
        """(distinct review count, up to 3 quotes, kept ids) from the evidence of the given kind."""
        kept = tuple(i for i in ids if i in by_id and evidence[by_id[i]].kind == kind)
        pos = [by_id[i] for i in kept]
        if not pos:
            return None
        pos.sort(key=lambda p: (-date_of[p].toordinal(), evidence[p].id))
        reviews, quotes = set(review_of[p] for p in pos), []
        seen_reviews = set()
        for p in pos:
            q = evidence[p].quote
            if review_of[p] in seen_reviews or q in quotes or len(quotes) >= _MAX_QUOTES:
                continue
            seen_reviews.add(review_of[p])
            quotes.append(q)
        return len(reviews), tuple(quotes), kept

    issues = []  # (draft index, DraftIssue, count, quotes, evidence ids)
    for idx, d in enumerate(draft.issues):
        got = resolve(d.evidence_ids, "complaint")
        if got:
            issues.append((idx, d, *got))
    issues.sort(key=lambda t: (_RANK[t[1].severity], -t[2], t[0]))

    def is_priority(t):
        return t[1].severity == "critical" or (t[1].severity == "major" and t[2] >= 2)

    chosen = {t[0] for t in issues if is_priority(t)}
    for t in issues:
        if len(chosen) >= _PRIORITY_TARGET:
            break
        if t[1].severity == "minor" and t[2] >= 2:
            chosen.add(t[0])

    def make(t, tier):
        d = t[1]
        return Issue(d.title, d.severity, d.category, d.action, t[2], t[3], tier, t[4])

    priority = tuple(make(t, "priority") for t in issues if t[0] in chosen)
    watch = tuple(make(t, "watch") for t in issues if t[0] not in chosen)

    strengths = []
    for idx, d in enumerate(draft.strengths):
        got = resolve(d.evidence_ids, "praise")
        if got:
            strengths.append((idx, Strength(d.title, d.category, d.promote, *got)))
    strengths.sort(key=lambda t: (-t[1].review_count, t[0]))

    given = restaurant_type.strip() if isinstance(restaurant_type, str) else ""
    if given:
        rtype, source = given, "given"
    else:
        rtype, source = (draft.restaurant_type.strip() or "Unknown"), "detected"
    return ActionPlan(rtype, source, draft.summary, priority, watch, tuple(s for _, s in strengths))
