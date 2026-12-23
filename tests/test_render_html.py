import pytest

from review_insights import CategoryStat, render_html
from helpers import blockquotes, by_id, categories, make_report, parse_html

PRAISE = (CategoryStat("Food", 3, ("pho was incredible", "great broth", "yum")),
          CategoryStat("Service", 1, ("kind staff",)))
COMPL = (CategoryStat("Wait time", 2, ("waited 45 minutes", "slow")),
         CategoryStat("Price/Value", 1, ("pricey",)))


def full():
    return make_report(praise=PRAISE, complaints=COMPL)


def txt(root, id_):
    n = by_id(root, id_)
    assert n is not None, id_
    return n.text().strip()


def test_ac13_counts_and_average():
    root = parse_html(render_html(make_report()))
    assert txt(root, "count-total") == "5"
    assert txt(root, "count-positive") == "2"
    assert txt(root, "count-neutral") == "1"
    assert txt(root, "count-negative") == "2"
    assert txt(root, "avg-rating") == "3.00"


@pytest.mark.parametrize("avg,exp", [(4.25, "4.25"), (4.5, "4.50"), (4.33, "4.33"), (1.0, "1.00")])
def test_ac13_avg_two_decimals(avg, exp):
    assert txt(parse_html(render_html(make_report(average_rating=avg))), "avg-rating") == exp


def test_contract_name_and_period():
    root = parse_html(render_html(make_report()))
    assert txt(root, "restaurant-name") == "Pho Corner"
    period = by_id(root, "period")
    assert " ".join(period.text().split()) == "November 1, 2026 to November 30, 2026"
    assert [n.attrs.get("datetime") for n in period.walk() if n.tag == "time"] == ["2026-11-01", "2026-11-30"]


def test_ac14_category_elements():
    root = parse_html(render_html(full()))
    cats = categories(root)
    got = [(c.attrs["data-kind"], c.attrs["data-category"], c.attrs["data-count"],
            [b.text().strip() for b in blockquotes(c)]) for c in cats]
    assert got == [
        ("praise", "Food", "3", ["pho was incredible", "great broth", "yum"]),
        ("complaint", "Wait time", "2", ["waited 45 minutes", "slow"]),
        ("praise", "Service", "1", ["kind staff"]),
        ("complaint", "Price/Value", "1", ["pricey"]),
    ]


def test_ac14_single_kind_reports():
    root = parse_html(render_html(make_report(praise=(), complaints=COMPL)))
    assert [c.attrs["data-kind"] for c in categories(root)] == ["complaint", "complaint"]
    root = parse_html(render_html(make_report(praise=PRAISE, complaints=())))
    assert [c.attrs["data-category"] for c in categories(root)] == ["Food", "Service"]


def test_ac15_deterministic_and_doctype():
    a, b = render_html(full()), render_html(full())
    assert a == b and isinstance(a, str)
    assert a[:15].lower() == "<!doctype html>"


def test_contract_complete_document():
    h = render_html(full()).lower()
    assert "<html" in h and "</html>" in h and "<body" in h


def test_ac32_empty_report():
    rep = make_report(total=0, positive=0, neutral=0, negative=0, average_rating=None)
    root = parse_html(render_html(rep))
    assert txt(root, "avg-rating") == "N/A"
    assert txt(root, "count-total") == "0"
    assert by_id(root, "empty-message") is not None
    assert categories(root) == []


def test_ac36_non_ascii_unaltered():
    q = "Phở rất ngon 🍜"
    rep = make_report(praise=(CategoryStat("Food", 1, (q,)),), restaurant_name="Quán Phở")
    root = parse_html(render_html(rep))
    assert [b.text().strip() for b in blockquotes(categories(root)[0])] == [q]
    assert txt(root, "restaurant-name") == "Quán Phở"


def test_ac38_escaping():
    name = '<b>Joe\'s & "Co"</b>'
    quote = "<script>alert(1)</script>"
    rep = make_report(restaurant_name=name, praise=(CategoryStat("Food", 1, (quote,)),))
    h = render_html(rep)
    assert "<script" not in h.lower()
    assert "<b>Joe" not in h
    root = parse_html(h)
    assert not [n for n in root.walk() if n.tag == "script"]
    assert txt(root, "restaurant-name") == name
    assert [b.text().strip() for b in blockquotes(categories(root)[0])] == [quote]
    assert "&lt;script&gt;" in h


def test_ac38_escaping_in_attribute_values():
    cat = 'A"><img src=x>&'
    rep = make_report(praise=(CategoryStat(cat, 1, ("q",)),))
    root = parse_html(render_html(rep))
    assert categories(root)[0].attrs["data-category"] == cat
    assert not [n for n in root.walk() if n.tag == "img"]


def _external_refs(root):
    bad = []
    for n in root.walk():
        for a in ("src", "href"):
            v = n.attrs.get(a)
            if v is not None and v.strip().lower().startswith(("http://", "https://", "//")):
                bad.append((n.tag, a, v))
    return bad


def test_ac38_self_contained_with_hostile_text():
    rep = make_report(restaurant_name="http://evil.example/x",
                      praise=(CategoryStat("Food", 1, ("https://evil.example <a href='//x'>",)),),
                      complaints=COMPL)
    h = render_html(rep)
    root = parse_html(h)
    assert _external_refs(root) == []
    assert not [n for n in root.walk() if n.tag == "script"]
    assert "<script" not in h.lower()


def test_ac38_normal_report_self_contained():
    h = render_html(full())
    assert "<script" not in h.lower()
    assert _external_refs(parse_html(h)) == []
