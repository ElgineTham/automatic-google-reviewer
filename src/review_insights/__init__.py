"""Restaurant review insights: CSV of reviews in, HTML report out."""
from .cli import main
from .errors import ExtractionError, InputError, MissingAPIKeyError
from .extractor import (
    ClaudeExtractor, parse_batch_response, parse_llm_response, parse_plan_response,
    parse_reply_response,
)
from .loader import load_reviews, sentiment_of
from .models import (
    CATEGORIES, ActionPlan, CategoryStat, DraftIssue, DraftStrength, Evidence, Issue, Mention,
    PlanDraft, Report, ReportReview, Review,
    Strength,
)
from .plan import assemble_plan
from .render import render_html
from .report import build_report

__all__ = [
    "Review", "Mention", "CategoryStat", "Report", "ReportReview",
    "InputError", "MissingAPIKeyError", "ExtractionError",
    "CATEGORIES", "load_reviews", "sentiment_of", "parse_llm_response",
    "parse_batch_response", "parse_plan_response", "parse_reply_response", "assemble_plan",
    "Evidence", "DraftIssue", "DraftStrength", "PlanDraft", "Issue", "Strength", "ActionPlan",
    "ClaudeExtractor", "build_report", "render_html", "main",
]
