"""Restaurant review insights: CSV of reviews in, HTML report out."""
from .cli import main
from .errors import ExtractionError, InputError, MissingAPIKeyError
from .extractor import ClaudeExtractor, parse_batch_response, parse_llm_response
from .loader import load_reviews, sentiment_of
from .models import CATEGORIES, CategoryStat, Mention, Report, Review
from .render import render_html
from .report import build_report

__all__ = [
    "Review", "Mention", "CategoryStat", "Report",
    "InputError", "MissingAPIKeyError", "ExtractionError",
    "CATEGORIES", "load_reviews", "sentiment_of", "parse_llm_response",
    "parse_batch_response",
    "ClaudeExtractor", "build_report", "render_html", "main",
]
