import sys
import types

import pytest

from review_insights import (CATEGORIES, ClaudeExtractor, ExtractionError, Mention)
from review_insights import extractor as extractor_mod

DEFAULT_MODEL = extractor_mod.DEFAULT_MODEL


class FakeSDK:
    def __init__(self, reply="[]", raises=None):
        self.reply, self.raises = reply, raises
        self.ctor_kwargs = []
        self.create_calls = []
        outer = self

        class Anthropic:
            def __init__(self, api_key=None, **kw):
                outer.ctor_kwargs.append(dict(api_key=api_key, **kw))
                self.messages = self

            def create(self, **kwargs):
                outer.create_calls.append(kwargs)
                if outer.raises:
                    raise outer.raises
                blk = types.SimpleNamespace(type="text", text=outer.reply)
                return types.SimpleNamespace(content=[blk])

        self.module = types.ModuleType("anthropic")
        self.module.Anthropic = Anthropic


@pytest.fixture
def sdk(monkeypatch):
    def make(**kw):
        f = FakeSDK(**kw)
        monkeypatch.setitem(sys.modules, "anthropic", f.module)
        return f
    return make


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from _strings(v)
    elif hasattr(o, "__dict__"):
        yield from _strings(vars(o))


FENCED = '```json\n[{"category": "Food", "kind": "praise", "quote": "great pho"}]\n```'


def test_ac17_extract_returns_parsed_mentions(sdk):
    f = sdk(reply=FENCED)
    out = ClaudeExtractor(api_key="sk-test").extract("great pho")
    assert out == [Mention("Food", "praise", "great pho")]
    assert len(f.create_calls) == 1


def test_ac17_extract_uses_model_and_key(sdk):
    f = sdk()
    ClaudeExtractor(api_key="sk-test", model="my-model").extract("x review")
    assert f.create_calls[0]["model"] == "my-model"
    assert [c["api_key"] for c in f.ctor_kwargs] == ["sk-test"]


def test_ac17_extract_default_model(sdk):
    f = sdk()
    ClaudeExtractor(api_key="sk-test").extract("x review")
    assert f.create_calls[0]["model"] == DEFAULT_MODEL


def test_ac17_extract_prompt_has_text_and_categories(sdk):
    f = sdk()
    ClaudeExtractor(api_key="sk-test").extract("UNIQUE-REVIEW-TEXT-123")
    strs = list(_strings(f.create_calls[0]["messages"]))
    assert any("UNIQUE-REVIEW-TEXT-123" in s for s in strs)
    for c in CATEGORIES:
        assert any(c in s for s in strs), c


def test_contract_extract_wraps_sdk_exception(sdk):
    sdk(raises=RuntimeError("network down"))
    with pytest.raises(ExtractionError):
        ClaudeExtractor(api_key="sk-test").extract("review")


def test_contract_extract_unparseable_reply(sdk):
    sdk(reply="not json")
    with pytest.raises(ExtractionError):
        ClaudeExtractor(api_key="sk-test").extract("review")


def test_ac17_key_precedence_explicit_wins(sdk, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")
    f = sdk()
    ClaudeExtractor(api_key="sk-explicit").extract("r")
    assert f.ctor_kwargs[0]["api_key"] == "sk-explicit"


def test_ac17_key_precedence_blank_explicit_uses_env(sdk, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")
    f = sdk()
    ClaudeExtractor(api_key="  ").extract("r")
    assert f.ctor_kwargs[0]["api_key"] == "sk-env"


# ---- CLI-level tests using the same fake SDK ----
from review_insights import main  # noqa: E402

H = "date,rating,text\n"


def test_contract_main_forwards_model(write_csv, tmp_path, monkeypatch, sdk):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")
    f = sdk()
    csv = write_csv(H + "2026-11-05,4,Tasty soup\n")
    base = [str(csv), "--out", str(tmp_path / "o.html"), "--end-date", "2026-11-05"]
    assert main(base + ["--model", "claude-x"]) == 0
    assert [c["model"] for c in f.create_calls] == ["claude-x"]
    f.create_calls.clear()
    assert main(base) == 0
    assert [c["model"] for c in f.create_calls] == [DEFAULT_MODEL]


GOOD = H + "2026-11-02,5,Great pho\n"


def test_ac29_days_zero_stderr_error_line(write_csv, tmp_path, capsys):
    rc = main([str(write_csv(GOOD)), "--days", "0", "--out", str(tmp_path / "o.html"),
               "--end-date", "2026-11-30"], extractor=_Noop())
    assert rc == 2
    assert any(l.startswith("Error:") for l in capsys.readouterr().err.splitlines())


def test_ac29_unknown_option_stderr_error_line(write_csv, capsys):
    assert main([str(write_csv(GOOD)), "--bogus"], extractor=_Noop()) == 2
    assert any(l.startswith("Error:") for l in capsys.readouterr().err.splitlines())


class _Noop:
    def extract(self, text):
        return []
