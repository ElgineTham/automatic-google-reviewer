"""Amendment 1: long replies (AC-43 .. AC-47)."""
import sys
import types

import pytest

from review_insights import ClaudeExtractor, ExtractionError, Mention, main
from review_insights import extractor as extractor_mod

_UNSET = object()
COMPLETE = '[{"category": "Food", "kind": "praise", "quote": "good"}]'
TRUNC = '[{"category":"Food","kind":"praise","quote":"lot of me'
H = "date,rating,text\n"


class FakeSDK:
    def __init__(self, blocks=None, stop_reason=_UNSET):
        self.blocks = blocks if blocks is not None else [("text", COMPLETE)]
        self.stop_reason = stop_reason
        self.create_calls = []
        outer = self

        class Anthropic:
            def __init__(self, api_key=None, **kw):
                self.messages = self

            def create(self, **kwargs):
                outer.create_calls.append(kwargs)
                content = []
                for t, s in outer.blocks:
                    if t == "text":
                        content.append(types.SimpleNamespace(type="text", text=s))
                    else:
                        content.append(types.SimpleNamespace(type=t, thinking=s))
                resp = types.SimpleNamespace(content=content)
                if outer.stop_reason is not _UNSET:
                    resp.stop_reason = outer.stop_reason
                return resp

        self.module = types.ModuleType("anthropic")
        self.module.Anthropic = Anthropic


@pytest.fixture
def sdk(monkeypatch):
    def make(**kw):
        f = FakeSDK(**kw)
        monkeypatch.setitem(sys.modules, "anthropic", f.module)
        return f
    return make


def test_ac43_max_tokens_constant():
    assert extractor_mod.MAX_TOKENS == 2048


def test_ac43_create_receives_max_tokens(sdk):
    f = sdk(stop_reason="end_turn")
    ClaudeExtractor(api_key="sk-test").extract("review")
    assert f.create_calls[0]["max_tokens"] == 2048


def test_ac44_truncated_reply_raises_cut_off(sdk):
    sdk(blocks=[("text", TRUNC)], stop_reason="max_tokens")
    with pytest.raises(ExtractionError) as ei:
        ClaudeExtractor(api_key="sk-test").extract("review")
    assert "cut off" in str(ei.value).lower()


def test_ac44_complete_json_with_max_tokens_still_raises(sdk):
    sdk(blocks=[("text", COMPLETE)], stop_reason="max_tokens")
    with pytest.raises(ExtractionError) as ei:
        ClaudeExtractor(api_key="sk-test").extract("review")
    assert "cut off" in str(ei.value).lower()


def test_ac45_end_turn_parses(sdk):
    sdk(stop_reason="end_turn")
    assert ClaudeExtractor(api_key="sk-test").extract("r") == [Mention("Food", "praise", "good")]


def test_ac45_no_stop_reason_attribute_parses(sdk):
    sdk()
    assert ClaudeExtractor(api_key="sk-test").extract("r") == [Mention("Food", "praise", "good")]


def test_ac45_stop_reason_none_parses(sdk):
    sdk(stop_reason=None)
    assert ClaudeExtractor(api_key="sk-test").extract("r") == [Mention("Food", "praise", "good")]


def test_ac46_main_cut_off_exit_4(sdk, write_csv, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    sdk(blocks=[("text", TRUNC)], stop_reason="max_tokens")
    csv = write_csv(H + "2026-11-05,4,Tasty soup\n")
    out = tmp_path / "o.html"
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-05"], extractor=None)
    assert rc == 4
    lines = capsys.readouterr().err.splitlines()
    assert any(l.startswith("Error:") and "cut off" in l.lower() for l in lines)
    assert not out.exists()


def test_ac47_two_text_blocks_joined(sdk):
    sdk(blocks=[("text", '[{"category":"Food",'),
                ("text", '"kind":"praise","quote":"good"}]')], stop_reason="end_turn")
    assert ClaudeExtractor(api_key="sk-test").extract("r") == [Mention("Food", "praise", "good")]


def test_ac47_non_text_block_ignored(sdk):
    sdk(blocks=[("text", '[{"category":"Food",'), ("thinking", "IGNORED ]]["),
                ("text", '"kind":"praise","quote":"good"}]')], stop_reason="end_turn")
    assert ClaudeExtractor(api_key="sk-test").extract("r") == [Mention("Food", "praise", "good")]
