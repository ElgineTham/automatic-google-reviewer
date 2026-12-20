import copy
import datetime as dt

import pytest

from review_insights import (CategoryStat, ExtractionError, InputError, Report, Review,
                             build_report)
from helpers import D, FakeExtractor, M, R

END = D(2026, 11, 30)


def build(reviews, ex=None, **kw):
    kw.setdefault("end_date", END)
    return build_report(reviews, ex if ex is not None else FakeExtractor(), **kw)


def food_by_text(text_to_quote, kind="praise", cat="Food"):
    return FakeExtractor({t: [M(cat, kind, q)] for t, q in text_to_quote.items()})


def test_contract_report_type_and_defaults():
    rep = build([R(END)])
    assert isinstance(rep, Report)
    assert rep.restaurant_name == "Restaurant"
    assert rep.period_end == END
    assert rep.period_start == END - dt.timedelta(days=29)


def test_ac6_period_filter_and_extractor_calls():
    reviews = [R(D(2026, 10, 31), 5, "out-before"), R(D(2026, 11, 1), 4, "in-start"),
               R(D(2026, 11, 30), 2, "in-end"), R(D(2026, 12, 1), 5, "out-after")]
    ex = FakeExtractor()
    rep = build(reviews, ex, days=30)
    assert rep.period_start == D(2026, 11, 1) and rep.period_end == D(2026, 11, 30)
    assert rep.total == 2
    assert sorted(ex.calls) == ["in-end", "in-start"]


def test_ac7_counts_and_average():
    rep = build([R(END, r, f"t{r}") for r in [5, 4, 3, 2, 1]])
    assert (rep.positive, rep.neutral, rep.negative, rep.total) == (2, 1, 2, 5)
    assert rep.average_rating == 3.0 and isinstance(rep.average_rating, float)


def test_ac7_average_rounding():
    assert build([R(END, r) for r in [5, 4, 4]]).average_rating == 4.33
    assert build([R(END, r) for r in [5, 5, 4]]).average_rating == 4.67
    assert build([R(END, r) for r in [5, 4]]).average_rating == 4.5


def test_ac7_average_only_period_reviews():
    rep = build([R(END, 5), R(D(2026, 1, 1), 1)])
    assert rep.average_rating == 5.0 and rep.total == 1


def test_ac8_complaint_on_five_star_review():
    ex = FakeExtractor({"x": [M("Food", "complaint", "cold fries")]})
    rep = build([R(END, 5, "x")], ex)
    assert rep.complaints == (CategoryStat("Food", 1, ("cold fries",)),)
    assert rep.praise == ()
    assert rep.positive == 1


def test_ac8_praise_on_one_star_review():
    ex = FakeExtractor({"x": [M("Service", "praise", "kind waiter")]})
    rep = build([R(END, 1, "x")], ex)
    assert rep.praise == (CategoryStat("Service", 1, ("kind waiter",)),)
    assert rep.complaints == ()


def test_ac9_count_ordering():
    ex = FakeExtractor({"a": [M("Food", "praise", "qa")], "b": [M("Food", "praise", "qb")],
                        "c": [M("Food", "praise", "qc")], "d": [M("Service", "praise", "qd")]})
    rep = build([R(D(2026, 11, 1 + i), 5, t) for i, t in enumerate("dabc")], ex)
    assert [(s.category, s.count) for s in rep.praise] == [("Food", 3), ("Service", 1)]


@pytest.mark.parametrize("order", ["ab", "ba"])
def test_ac10_tie_canonical_order(order):
    ex = FakeExtractor({
        "a1": [M("Food", "praise", "f1")], "a2": [M("Food", "praise", "f2")],
        "b1": [M("Service", "praise", "s1")], "b2": [M("Service", "praise", "s2")]})
    texts = ["a1", "a2", "b1", "b2"] if order == "ab" else ["b1", "b2", "a1", "a2"]
    rep = build([R(D(2026, 11, 1 + i), 5, t) for i, t in enumerate(texts)], ex)
    assert [(s.category, s.count) for s in rep.praise] == [("Food", 2), ("Service", 2)]


def test_ac10_count_beats_canonical_and_full_canonical_tie():
    ex = FakeExtractor({
        "1": [M("Other", "complaint", "o1")], "2": [M("Other", "complaint", "o2")],
        "3": [M("Atmosphere", "complaint", "a")], "4": [M("Cleanliness", "complaint", "c")],
        "5": [M("Price/Value", "complaint", "p")], "6": [M("Wait time", "complaint", "w")],
        "7": [M("Service", "complaint", "s")], "8": [M("Food", "complaint", "f")]})
    rep = build([R(D(2026, 11, 1 + i), 2, str(i + 1)) for i in range(8)], ex)
    assert [s.category for s in rep.complaints] == [
        "Other", "Food", "Service", "Wait time", "Price/Value", "Cleanliness", "Atmosphere"]


def test_ac11_distinct_reviews_count_first_quote():
    ex = FakeExtractor({"x": [M("Food", "praise", "first"), M("Food", "praise", "second")]})
    rep = build([R(END, 5, "x")], ex)
    assert rep.praise == (CategoryStat("Food", 1, ("first",)),)


def test_ac11_quote_per_kind_and_per_category():
    ex = FakeExtractor({"x": [M("Food", "complaint", "c1"), M("Food", "praise", "p1"),
                              M("Food", "praise", "p2"), M("Service", "praise", "s1"),
                              M("Food", "complaint", "c2")]})
    rep = build([R(END, 4, "x")], ex)
    assert rep.praise == (CategoryStat("Food", 1, ("p1",)), CategoryStat("Service", 1, ("s1",)))
    assert rep.complaints == (CategoryStat("Food", 1, ("c1",)),)


def test_ac12_three_most_recent_newest_first():
    dates = [3, 1, 5, 2, 4]  # input order shuffled
    ex = food_by_text({f"t{d}": f"q{d}" for d in dates})
    rep = build([R(D(2026, 11, d), 5, f"t{d}") for d in dates], ex)
    assert rep.praise == (CategoryStat("Food", 5, ("q5", "q4", "q3")),)


def test_ac12_date_ties_keep_input_order():
    ex = food_by_text({"a": "qa", "b": "qb", "c": "qc", "d": "qd"})
    rep = build([R(D(2026, 11, 10), 5, t) for t in "abcd"], ex)
    assert rep.praise[0].quotes == ("qa", "qb", "qc")
    ex = food_by_text({"a": "qa", "b": "qb", "c": "qc", "d": "qd"})
    rep = build([R(D(2026, 11, 5), 5, "a"), R(D(2026, 11, 10), 5, "b"),
                 R(D(2026, 11, 5), 5, "c"), R(D(2026, 11, 10), 5, "d")], ex)
    assert rep.praise[0].quotes == ("qb", "qd", "qa")


def test_ac12_fewer_than_three_quotes():
    ex = food_by_text({"a": "qa", "b": "qb"})
    rep = build([R(D(2026, 11, 1), 5, "a"), R(D(2026, 11, 2), 5, "b")], ex)
    assert rep.praise[0].quotes == ("qb", "qa") and isinstance(rep.praise[0].quotes, tuple)


@pytest.mark.parametrize("d", [0, 3651, -5])
def test_ac30_days_out_of_range(d):
    ex = FakeExtractor()
    with pytest.raises(InputError):
        build([R(END)], ex, days=d)
    assert ex.calls == []


@pytest.mark.parametrize("d", [2.5, "30", None])
def test_ac30_days_must_be_int(d):
    with pytest.raises(InputError):
        build([R(END)], days=d)


def test_ac31_extraction_error_propagates():
    with pytest.raises(ExtractionError):
        build([R(END, 5, "x")], FakeExtractor(raises=ExtractionError("boom")))


def test_ac32_empty_input():
    ex = FakeExtractor()
    rep = build([], ex)
    assert (rep.total, rep.positive, rep.neutral, rep.negative) == (0, 0, 0, 0)
    assert rep.average_rating is None
    assert rep.praise == () and rep.complaints == ()
    assert ex.calls == []


def test_ac33_empty_text_counted_not_extracted():
    ex = FakeExtractor(default=[M("Food", "praise", "x")])
    rep = build([R(END, 5, ""), R(END, 1, "   \n "), R(END, 3, "real")], ex)
    assert rep.total == 3 and (rep.positive, rep.neutral, rep.negative) == (1, 1, 1)
    assert ex.calls == ["real"]


def test_contract_extractor_called_exactly_once_per_review():
    ex = FakeExtractor()
    build([R(END, 5, "a"), R(END, 4, "b"), R(END, 3, "a")], ex)
    assert sorted(ex.calls) == ["a", "a", "b"]


def test_ac34_days_1_only_end_date():
    ex = FakeExtractor()
    rep = build([R(END - dt.timedelta(days=1), 5, "y"), R(END, 5, "t")], ex, days=1)
    assert rep.total == 1 and rep.period_start == END == rep.period_end
    assert ex.calls == ["t"]


def test_ac34_days_boundaries_accepted():
    rep = build([R(END)], days=3650)
    assert rep.period_start == END - dt.timedelta(days=3649)
    assert build([R(END)], days=1).total == 1


def test_ac34_days_3650_inclusion_edge():
    inside = END - dt.timedelta(days=3649)
    outside = END - dt.timedelta(days=3650)
    assert build([R(inside), R(outside)], days=3650).total == 1


def test_ac39_blank_name_defaults():
    assert build([], restaurant_name="   ").restaurant_name == "Restaurant"
    assert build([], restaurant_name="").restaurant_name == "Restaurant"


def test_ac39_name_stripped():
    assert build([], restaurant_name="  Pho Corner \n").restaurant_name == "Pho Corner"


def test_ac40_does_not_mutate_reviews():
    reviews = [R(D(2026, 11, 3), 5, "a"), R(D(2026, 11, 1), 2, "b"), R(D(2026, 10, 1), 3, "c")]
    snap = copy.deepcopy(reviews)
    build(reviews, FakeExtractor(default=[M("Food", "praise", "x")]))
    assert reviews == snap and len(reviews) == 3


def test_ac41_duplicate_quotes_once_count_both():
    ex = FakeExtractor(default=[M("Food", "praise", "Great food")])
    rep = build([R(D(2026, 11, 1), 5, "a"), R(D(2026, 11, 2), 5, "b")], ex)
    assert rep.praise == (CategoryStat("Food", 2, ("Great food",)),)


def test_ac41_duplicates_do_not_use_up_slots():
    # INTERPRETATION: dedup happens while selecting, so 3 unique quotes still fill the list.
    ex = food_by_text({"a": "dup", "b": "dup", "c": "x", "d": "y"})
    rep = build([R(D(2026, 11, 4), 5, "a"), R(D(2026, 11, 3), 5, "b"),
                 R(D(2026, 11, 2), 5, "c"), R(D(2026, 11, 1), 5, "d")], ex)
    assert rep.praise == (CategoryStat("Food", 4, ("dup", "x", "y")),)


def test_ac42_future_reviews_excluded():
    ex = FakeExtractor()
    rep = build([R(D(2026, 12, 1), 5, "future"), R(D(2027, 6, 1), 1, "far")], ex)
    assert rep.total == 0 and ex.calls == []


def test_contract_excluded_reviews_contribute_no_mentions():
    ex = FakeExtractor(default=[M("Food", "praise", "x")])
    rep = build([R(D(2026, 9, 1), 5, "old")], ex)
    assert rep.praise == () and ex.calls == []


def test_contract_praise_and_complaints_independent_counts():
    ex = FakeExtractor({"a": [M("Food", "praise", "p"), M("Food", "complaint", "c")]})
    rep = build([R(END, 3, "a")], ex)
    assert rep.praise == (CategoryStat("Food", 1, ("p",)),)
    assert rep.complaints == (CategoryStat("Food", 1, ("c",)),)
    assert isinstance(rep.praise, tuple) and isinstance(rep.complaints, tuple)
