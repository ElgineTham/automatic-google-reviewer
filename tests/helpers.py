import datetime as dt
import json
from html.parser import HTMLParser

import review_insights
from review_insights import Mention, Report, Review

VOID = {"meta", "link", "br", "hr", "img", "input", "area", "base", "col", "source", "wbr"}


def D(y, m, d):
    return dt.date(y, m, d)


def M(category, kind, quote):
    return Mention(category, kind, quote)


def R(date, rating=5, text="some text"):
    return Review(date, rating, text)


class FakeExtractor:
    """Fake extractor. `responses` maps text -> list[Mention] (or a callable text -> list)."""

    def __init__(self, responses=None, default=None, raises=None):
        self.responses = responses
        self.default = default if default is not None else []
        self.raises = raises
        self.calls = []

    def extract(self, text):
        self.calls.append(text)
        if self.raises is not None:
            raise self.raises
        if callable(self.responses):
            return self.responses(text)
        if self.responses is not None and text in self.responses:
            return list(self.responses[text])
        return list(self.default)


def make_report(**kw):
    base = dict(
        restaurant_name="Pho Corner",
        period_start=D(2026, 11, 1),
        period_end=D(2026, 11, 30),
        total=5,
        positive=2,
        neutral=1,
        negative=2,
        average_rating=3.0,
        praise=(),
        complaints=(),
    )
    base.update(kw)
    # Dining room spec: render_html needs len(reviews) == total, so build reviews that match the
    # counts and category stats. (ReportReview is absent until that spec is implemented.)
    if "reviews" not in kw and hasattr(review_insights, "ReportReview"):
        stats = [("complaint", s) for s in base["complaints"]] + [("praise", s) for s in base["praise"]]
        largest = max((s.count for _, s in stats), default=0)
        if "total" not in kw and largest > base["total"]:
            base["total"] = largest
        base["reviews"] = matching_reviews(base["total"], base["positive"], base["neutral"],
                                           base["period_start"], stats)
    return Report(**base)


def matching_reviews(total, positive, neutral, date, stats):
    """`total` ReportReviews; review i carries a mention for every stat whose count exceeds i."""
    out = []
    for i in range(total):
        rating = 5 if i < positive else (3 if i < positive + neutral else 1)
        mentions = tuple(
            Mention(s.category, kind, s.quotes[i] if i < len(s.quotes) else s.quotes[0])
            for kind, s in stats if i < s.count)
        out.append(review_insights.ReportReview(
            date, rating, " / ".join(m.quote for m in mentions), mentions))
    return tuple(out)


# ---- report-data and scripts (dining room report) ----
def scripts(root):
    return [n for n in root.walk() if n.tag == "script"]


def report_data(html):
    """The parsed JSON of <script type="application/json" id="report-data">."""
    (node,) = [n for n in scripts(parse_html(html)) if n.attrs.get("id") == "report-data"]
    assert node.attrs.get("type") == "application/json"
    return json.loads(node.text())


def page_script(html):
    (node,) = [n for n in scripts(parse_html(html)) if n.attrs.get("id") != "report-data"]
    return node.text()


# ---- tiny HTML tree ----
class Node:
    def __init__(self, tag, attrs, parent=None):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []

    def text(self):
        out = []
        for c in self.children:
            out.append(c if isinstance(c, str) else c.text())
        return "".join(out)

    def walk(self):
        yield self
        for c in self.children:
            if isinstance(c, Node):
                yield from c.walk()


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {})
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.cur)
        self.cur.children.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root:
            if n.tag == tag:
                self.cur = n.parent
                return
            n = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse_html(html):
    b = _Builder()
    b.feed(html)
    b.close()
    return b.root


def by_id(root, id_):
    found = [n for n in root.walk() if n.attrs.get("id") == id_]
    return found[0] if found else None


def categories(root):
    return [n for n in root.walk() if "category" in (n.attrs.get("class") or "").split()]


def blockquotes(node):
    return [n for n in node.walk() if n.tag == "blockquote"]
