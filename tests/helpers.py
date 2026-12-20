import datetime as dt
from html.parser import HTMLParser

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
    return Report(**base)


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
