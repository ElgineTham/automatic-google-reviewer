"""Command-line entry point."""
from __future__ import annotations

import argparse
import datetime
import sys

from .errors import NO_API_KEY_MESSAGE, ExtractionError, InputError, MissingAPIKeyError
from .extractor import DEFAULT_MODEL, ClaudeExtractor
from .loader import load_reviews
from .render import render_html
from .report import build_report


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # never exit from inside main
        raise _UsageError(message)


def _iso_date(value: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(value) if len(value) == 10 else _bad(value)
    except ValueError:
        return _bad(value)


def _bad(value):
    raise argparse.ArgumentTypeError(f"invalid date {value!r} (expected YYYY-MM-DD)")


def _build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="python -m review_insights",
        description="Turn a CSV of restaurant reviews into an HTML insights report.",
    )
    p.add_argument("csv_path", help="CSV file with columns date,rating,text")
    p.add_argument("--out", default="report.html", help="output HTML path (default: report.html)")
    p.add_argument("--name", default="Restaurant", help="restaurant name (default: Restaurant)")
    p.add_argument("--end-date", type=_iso_date, default=None,
                   help="last day of the period, YYYY-MM-DD (default: today)")
    p.add_argument("--days", type=int, default=30, help="period length in days (default: 30)")
    p.add_argument("--model", default=DEFAULT_MODEL, help=f"Claude model (default: {DEFAULT_MODEL})")
    p.add_argument("--batch-size", type=int, default=30,
                   help="reviews per Claude call, 1-100 (default: 30)")
    p.add_argument("--concurrency", type=int, default=4,
                   help="Claude calls in flight at once, 1-16 (default: 4)")
    p.add_argument("--type", dest="restaurant_type", default=None,
                   help='restaurant type, e.g. "sushi restaurant" (default: detected from reviews)')
    return p


def main(argv: list[str] | None = None, *, extractor=None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except SystemExit as exc:  # --help
        return exc.code if isinstance(exc.code, int) else 0

    planner = None
    if extractor is None:
        try:
            extractor = ClaudeExtractor(model=args.model)
        except MissingAPIKeyError:
            print(f"Error: {NO_API_KEY_MESSAGE}", file=sys.stderr)
            return 3
        planner = extractor
    elif callable(getattr(extractor, "plan", None)):
        planner = extractor

    try:
        reviews = load_reviews(args.csv_path)
    except InputError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    end_date = args.end_date or datetime.date.today()
    try:
        report = build_report(
            reviews, extractor, end_date=end_date, days=args.days, restaurant_name=args.name,
            batch_size=args.batch_size, concurrency=args.concurrency,
            planner=planner, restaurant_type=args.restaurant_type,
        )
    except InputError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except ExtractionError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 4

    html = render_html(report)
    try:
        with open(args.out, "w", encoding="utf-8", newline="") as fh:
            fh.write(html)
    except OSError as exc:
        print(f"Error: cannot write {args.out}: {exc}", file=sys.stderr)
        return 2
    print(f"Report written to {args.out}")
    return 0
