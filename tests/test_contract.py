"""Interface contract: imports, constants, types, errors."""
import dataclasses
import datetime as dt

import pytest

import review_insights
from review_insights import (
    CATEGORIES, CategoryStat, ClaudeExtractor, ExtractionError, InputError,
    Mention, MissingAPIKeyError, Report, Review,
)

NAMES = ("Review Mention CategoryStat Report InputError MissingAPIKeyError ExtractionError "
         "CATEGORIES load_reviews sentiment_of parse_llm_response ClaudeExtractor "
         "build_report render_html main").split()


@pytest.mark.parametrize("name", NAMES)
def test_contract_top_level_export(name):
    assert hasattr(review_insights, name)


def test_contract_categories_exact_order():
    assert CATEGORIES == ("Food", "Service", "Wait time", "Price/Value",
                          "Cleanliness", "Atmosphere", "Other")
    assert isinstance(CATEGORIES, tuple)


def test_contract_default_model_in_extractor_module():
    from review_insights.extractor import DEFAULT_MODEL
    assert DEFAULT_MODEL == "claude-haiku-5-5"


def test_contract_error_hierarchy():
    assert issubclass(InputError, ValueError)
    assert issubclass(MissingAPIKeyError, Exception)
    assert issubclass(ExtractionError, Exception)


@pytest.mark.parametrize("obj", [
    Review(dt.date(2026, 1, 1), 5, "x"),
    Mention("Food", "praise", "x"),
    CategoryStat("Food", 1, ("x",)),
])
def test_contract_dataclasses_frozen(obj):
    assert dataclasses.is_dataclass(obj)
    field = dataclasses.fields(obj)[0].name
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(obj, field, None)


def test_contract_report_fields_and_frozen():
    names = [f.name for f in dataclasses.fields(Report)]
    assert names == ["restaurant_name", "period_start", "period_end", "total", "positive",
                     "neutral", "negative", "average_rating", "praise", "complaints", "plan",
                     "reviews"]  # dining room report: reviews is last
    r = Report("n", dt.date(2026, 1, 1), dt.date(2026, 1, 2), 0, 0, 0, 0, None, (), ())
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.total = 3


def test_contract_dataclass_field_names():
    assert [f.name for f in dataclasses.fields(Review)] == ["date", "rating", "text"]
    assert [f.name for f in dataclasses.fields(Mention)] == ["category", "kind", "quote"]
    assert [f.name for f in dataclasses.fields(CategoryStat)] == ["category", "count", "quotes"]


def test_contract_claude_extractor_has_extract():
    assert callable(getattr(ClaudeExtractor, "extract"))
