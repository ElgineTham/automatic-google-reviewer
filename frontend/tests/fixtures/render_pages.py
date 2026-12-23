"""Prints {"a": html, "b": html}: two fictional reports built through the public Python API.

Used by ../report-page.test.ts (AC-19d). Report "a" needs 21 happy guests for its next rating and
report "b" needs 41; both have 5 step checkboxes.
"""
import datetime as dt
import json

from review_insights import (
    ActionPlan, CategoryStat, Issue, Mention, Report, ReportReview, render_html,
)

START, END = dt.date(2026, 11, 1), dt.date(2026, 11, 30)


def report(name, fives, fours):
    reviews = [ReportReview(START, 4, "The soup was cold.",
                            (Mention("Food", "complaint", "soup was cold"),))]
    reviews += [ReportReview(START, 4, "", ()) for _ in range(fours - 1)]
    reviews += [ReportReview(END, 5, "", ()) for _ in range(fives)]
    issues = tuple(
        Issue(title, "major", "Food", action, 1, ("soup was cold",), "priority", evidence_ids=(1,))
        for title, action in (("Cold soup", "Heat the bowls. Check the pot."),
                              ("Slow pass", "Add a runner. Ring a bell. Time it.")))
    plan = ActionPlan("noodle shop", "detected", "Mostly good.", issues, (), ())
    total = fives + fours
    return render_html(Report(
        name, START, END, total, total, 0, 0, round((5 * fives + 4 * fours) / total, 2), (),
        (CategoryStat("Food", 1, ("soup was cold",)),), plan, reviews=tuple(reviews)))


print(json.dumps({"a": report("Juniper Table", 96, 13), "b": report("Harbor Lane", 184, 25)}))
