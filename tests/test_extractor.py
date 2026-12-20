import sys
import types

import pytest

from review_insights import (CATEGORIES, ClaudeExtractor, ExtractionError, Mention,
                             MissingAPIKeyError)
from review_insights.extractor import DEFAULT_MODEL

MSG = "No API key found. Set the ANTHROPIC_API_KEY environment variable."


def test_ac17_explicit_key_without_env():
    assert ClaudeExtractor(api_key="sk-test") is not None


def test_ac17_env_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")
    assert ClaudeExtractor() is not None


def test_ac17_custom_model_accepted():
    assert ClaudeExtractor(api_key="sk-test", model="some-model") is not None


def test_ac17_explicit_key_overrides_blank_env(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "   ")
    assert ClaudeExtractor(api_key="sk-test") is not None


def test_ac17_blank_explicit_key_falls_back_to_env(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")
    assert ClaudeExtractor(api_key="   ") is not None
    assert ClaudeExtractor(api_key="") is not None


def test_ac25_unset_env():
    with pytest.raises(MissingAPIKeyError) as e:
        ClaudeExtractor()
    assert str(e.value) == MSG


@pytest.mark.parametrize("val", ["", "   ", "\t\n"])
def test_ac25_blank_env(monkeypatch, val):
    monkeypatch.setenv("ANTHROPIC_API_KEY", val)
    with pytest.raises(MissingAPIKeyError) as e:
        ClaudeExtractor()
    assert str(e.value) == MSG


@pytest.mark.parametrize("key", ["", "   ", None])
def test_ac25_blank_explicit_and_no_env(key):
    with pytest.raises(MissingAPIKeyError) as e:
        ClaudeExtractor(api_key=key)
    assert str(e.value) == MSG
