"""Amendment 5: structured outputs (AC-80 .. AC-85)."""
import copy
import json
import sys
import types

import pytest

from review_insights import CATEGORIES, ClaudeExtractor, Evidence, ExtractionError, Mention
from review_insights import extractor as extractor_mod

CATS = ["Food", "Service", "Wait time", "Price/Value", "Cleanliness", "Atmosphere", "Other"]

EXTRACT_EXPECTED = json.loads('{"type":"object","properties":{"mentions":{"type":"array","items":{"type":"object","properties":{"category":{"type":"string","enum":["Food","Service","Wait time","Price/Value","Cleanliness","Atmosphere","Other"]},"kind":{"type":"string","enum":["praise","complaint"]},"quote":{"type":"string"}},"required":["category","kind","quote"],"additionalProperties":false}}},"required":["mentions"],"additionalProperties":false}')

PLAN_EXPECTED = json.loads('{"type":"object","properties":{"restaurant_type":{"type":"string"},"summary":{"type":"string"},"issues":{"type":"array","items":{"type":"object","properties":{"title":{"type":"string"},"severity":{"type":"string","enum":["critical","major","minor"]},"category":{"type":"string","enum":["Food","Service","Wait time","Price/Value","Cleanliness","Atmosphere","Other"]},"action":{"type":"string"},"evidence_ids":{"type":"array","items":{"type":"integer"}}},"required":["title","severity","category","action","evidence_ids"],"additionalProperties":false}},"strengths":{"type":"array","items":{"type":"object","properties":{"title":{"type":"string"},"category":{"type":"string","enum":["Food","Service","Wait time","Price/Value","Cleanliness","Atmosphere","Other"]},"promote":{"type":"string"},"evidence_ids":{"type":"array","items":{"type":"integer"}}},"required":["title","category","promote","evidence_ids"],"additionalProperties":false}}},"required":["restaurant_type","summary","issues","strengths"],"additionalProperties":false}')


def _batch_expected():
    b = copy.deepcopy(EXTRACT_EXPECTED)
    item = b["properties"]["mentions"]["items"]
    old = item["properties"]
    item["properties"] = {"id": {"type": "integer"}, **old}
    item["required"] = ["id", "category", "kind", "quote"]
    return b


BATCH_EXPECTED = _batch_expected()

EVIDENCE = [Evidence(1, "complaint", "Food", "the tuna smelled off"),
            Evidence(2, "praise", "Service", "waiter was lovely")]

PLAN_REPLY = json.dumps({
    "restaurant_type": "sushi restaurant", "summary": "S",
    "issues": [{"title": "T", "severity": "major", "category": "Food", "action": "A", "evidence_ids": [1]}],
    "strengths": [{"title": "U", "category": "Service", "promote": "P", "evidence_ids": [2]}]})


class FakeSDK:
    def __init__(self, reply="[]", stop_reason=None):
        self.reply, self.stop_reason = reply, stop_reason
        self.create_calls = []
        outer = self

        class Anthropic:
            def __init__(self, api_key=None, **kw):
                self.messages = self

            def create(self, **kwargs):
                outer.create_calls.append(kwargs)
                blk = types.SimpleNamespace(type="text", text=outer.reply)
                resp = types.SimpleNamespace(content=[blk])
                if outer.stop_reason is not None:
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


def ext():
    return ClaudeExtractor(api_key="sk-test")


def run_extract():
    return ext().extract("good soup")


def run_batch():
    return ext().extract_batch(["a", "b"])


def run_plan():
    return ext().plan(EVIDENCE, None)


METHODS = [("extract", run_extract), ("batch", run_batch), ("plan", run_plan)]
MENTION_METHODS = METHODS[:2]


def _objects(schema, path="$"):
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            yield path, schema
        for k, v in schema.items():
            yield from _objects(v, f"{path}.{k}")
    elif isinstance(schema, list):
        for i, v in enumerate(schema):
            yield from _objects(v, f"{path}[{i}]")


# ---------------------------------------------------------------- AC-80
def test_ac80_constants_are_plain_dicts():
    for name in ("EXTRACT_SCHEMA", "BATCH_SCHEMA", "PLAN_SCHEMA"):
        assert type(getattr(extractor_mod, name)) is dict


def test_ac80_extract_schema_exact():
    assert extractor_mod.EXTRACT_SCHEMA == EXTRACT_EXPECTED


def test_ac80_batch_schema_exact():
    assert extractor_mod.BATCH_SCHEMA == BATCH_EXPECTED


def test_ac80_batch_item_property_and_required_order():
    item = extractor_mod.BATCH_SCHEMA["properties"]["mentions"]["items"]
    assert list(item["properties"]) == ["id", "category", "kind", "quote"]
    assert item["required"] == ["id", "category", "kind", "quote"]
    assert item["properties"]["id"] == {"type": "integer"}


def test_ac80_plan_schema_exact():
    assert extractor_mod.PLAN_SCHEMA == PLAN_EXPECTED


def test_ac80_category_enum_matches_categories_in_order():
    assert list(CATEGORIES) == CATS
    ms = extractor_mod.EXTRACT_SCHEMA["properties"]["mentions"]["items"]["properties"]
    assert ms["category"]["enum"] == list(CATEGORIES)
    ps = extractor_mod.PLAN_SCHEMA["properties"]
    assert ps["issues"]["items"]["properties"]["category"]["enum"] == list(CATEGORIES)
    assert ps["strengths"]["items"]["properties"]["category"]["enum"] == list(CATEGORIES)


@pytest.mark.parametrize("name,count", [("EXTRACT_SCHEMA", 2), ("BATCH_SCHEMA", 2), ("PLAN_SCHEMA", 3)])
def test_ac80_every_object_closed_and_fully_required(name, count):
    schema = getattr(extractor_mod, name)
    objs = list(_objects(schema))
    assert len(objs) == count
    for path, o in objs:
        assert o["additionalProperties"] is False, path
        assert set(o["required"]) == set(o["properties"]), path
        assert len(o["required"]) == len(o["properties"]), path


# ---------------------------------------------------------------- AC-81
def _fmt(schema):
    return {"format": {"type": "json_schema", "schema": schema}}


def _ok_reply(which):
    return {"extract": '{"mentions":[]}', "batch": '{"mentions":[]}', "plan": PLAN_REPLY}[which]


@pytest.mark.parametrize("which,run,schema,mt", [
    ("extract", run_extract, "EXTRACT_SCHEMA", "MAX_TOKENS"),
    ("batch", run_batch, "BATCH_SCHEMA", "MAX_TOKENS_BATCH"),
    ("plan", run_plan, "PLAN_SCHEMA", "MAX_TOKENS_PLAN"),
])
def test_ac81_output_config_and_existing_kwargs(sdk, which, run, schema, mt):
    f = sdk(reply=_ok_reply(which))
    run()
    assert len(f.create_calls) == 1
    kw = f.create_calls[0]
    assert kw["output_config"] == _fmt(getattr(extractor_mod, schema))
    assert kw["max_tokens"] == getattr(extractor_mod, mt)
    assert kw["model"] == extractor_mod.DEFAULT_MODEL
    assert isinstance(kw["messages"], list) and kw["messages"]
    assert kw["messages"][0]["role"] == "user"


def test_ac81_each_method_uses_its_own_schema(sdk):
    schemas = []
    for which, run in METHODS:
        f = sdk(reply=_ok_reply(which))
        run()
        schemas.append(f.create_calls[0]["output_config"]["format"]["schema"])
    assert schemas[0] == EXTRACT_EXPECTED
    assert schemas[1] == BATCH_EXPECTED
    assert schemas[2] == PLAN_EXPECTED
    assert schemas[0] != schemas[1]


# ---------------------------------------------------------------- AC-82
OBJ_ONE = '{"mentions":[{"category":"Food","kind":"praise","quote":"good soup"}]}'
ARR_ONE = '[{"category":"Food","kind":"praise","quote":"good soup"}]'


def test_ac82_extract_object_form(sdk):
    sdk(reply=OBJ_ONE)
    assert run_extract() == [Mention("Food", "praise", "good soup")]


def test_ac82_extract_bare_array_form(sdk):
    sdk(reply=ARR_ONE)
    assert run_extract() == [Mention("Food", "praise", "good soup")]


def test_ac82_extract_object_fenced_and_padded(sdk):
    sdk(reply="  \n```json\n" + OBJ_ONE + "\n```\n ")
    assert run_extract() == [Mention("Food", "praise", "good soup")]


def test_ac82_extract_object_applies_drop_rules(sdk):
    sdk(reply='{"mentions":[{"category":"Bogus","kind":"praise","quote":"x"},'
              '{"category":"Food","kind":"praise","quote":"good soup"},'
              '{"category":"Food","kind":"meh","quote":"y"},'
              '{"category":"Food","kind":"praise","quote":"   "}]}')
    # unknown category maps to Other (existing parse rule); bad kind and blank quote are dropped
    assert run_extract() == [Mention("Other", "praise", "x"), Mention("Food", "praise", "good soup")]


# ---------------------------------------------------------------- AC-83
B_OBJ = '{"mentions":[{"id":2,"category":"Service","kind":"complaint","quote":"slow"}]}'
B_ARR = '[{"id":2,"category":"Service","kind":"complaint","quote":"slow"}]'
B_EXPECT = [[], [Mention("Service", "complaint", "slow")]]


def test_ac83_batch_object_form(sdk):
    sdk(reply=B_OBJ)
    assert run_batch() == B_EXPECT


def test_ac83_batch_bare_array_form(sdk):
    sdk(reply=B_ARR)
    assert run_batch() == B_EXPECT


def test_ac83_batch_object_fenced(sdk):
    sdk(reply="```\n" + B_OBJ + "\n```")
    assert run_batch() == B_EXPECT


def test_ac83_batch_object_drops_out_of_range_ids(sdk):
    sdk(reply='{"mentions":[{"id":3,"category":"Food","kind":"praise","quote":"x"},'
              '{"id":0,"category":"Food","kind":"praise","quote":"y"},'
              '{"id":1,"category":"Food","kind":"praise","quote":"ok"}]}')
    assert run_batch() == [[Mention("Food", "praise", "ok")], []]


# ---------------------------------------------------------------- AC-84
BAD = ['{"items":[]}', '{"mentions":"x"}', '5', '"not json"', 'not json',
       '{"mentions":{"a":1}}', '{"mentions":null}', 'null', 'true']


@pytest.mark.parametrize("reply", BAD)
@pytest.mark.parametrize("name,run", MENTION_METHODS)
def test_ac84_rejected_shapes(sdk, name, run, reply):
    sdk(reply=reply)
    with pytest.raises(ExtractionError):
        run()


def test_ac84_extract_empty_mentions(sdk):
    sdk(reply='{"mentions":[]}')
    assert run_extract() == []


def test_ac84_batch_empty_mentions(sdk):
    sdk(reply='{"mentions":[]}')
    assert run_batch() == [[], []]


def test_ac84_bare_empty_array_still_ok(sdk):
    sdk(reply="[]")
    assert run_extract() == []
    assert run_batch() == [[], []]


# ---------------------------------------------------------------- AC-85
@pytest.mark.parametrize("which,run", METHODS)
def test_ac85_refusal(sdk, which, run):
    sdk(reply=_ok_reply(which), stop_reason="refusal")
    with pytest.raises(ExtractionError, match="refused"):
        run()


@pytest.mark.parametrize("which,run", METHODS)
def test_ac85_refusal_with_empty_text(sdk, which, run):
    sdk(reply="", stop_reason="refusal")
    with pytest.raises(ExtractionError, match="refused"):
        run()


@pytest.mark.parametrize("which,run", METHODS)
def test_ac85_max_tokens_still_cut_off(sdk, which, run):
    sdk(reply=_ok_reply(which), stop_reason="max_tokens")
    with pytest.raises(ExtractionError, match="cut off"):
        run()


@pytest.mark.parametrize("which,run", METHODS)
def test_ac85_end_turn_parses(sdk, which, run):
    sdk(reply=_ok_reply(which), stop_reason="end_turn")
    run()


@pytest.mark.parametrize("which,run", METHODS)
def test_ac85_refusal_message_not_cut_off(sdk, which, run):
    sdk(reply=_ok_reply(which), stop_reason="refusal")
    with pytest.raises(ExtractionError) as ei:
        run()
    assert "cut off" not in str(ei.value)


# ------------------------------------------------ prompt text (not output_config) lists categories
def _prompt_text(kw):
    content = kw["messages"][0]["content"]
    if isinstance(content, str):
        return content
    parts = []
    for blk in content:
        if isinstance(blk, str):
            parts.append(blk)
        elif isinstance(blk, dict):
            parts.append(str(blk.get("text", "")))
        else:
            parts.append(str(getattr(blk, "text", "")))
    return "\n".join(parts)


@pytest.mark.parametrize("which,run", METHODS)
def test_ac17_ac51_prompt_text_lists_every_category(sdk, which, run):
    f = sdk(reply=_ok_reply(which))
    run()
    text = _prompt_text(f.create_calls[0])
    for c in CATEGORIES:
        assert c in text, c


# ---------------------------------------------------------------- AC-85 extra
@pytest.mark.parametrize("which,run", METHODS)
def test_ac85_refusal_with_invalid_json_text(sdk, which, run):
    sdk(reply="I can't help with that {not json", stop_reason="refusal")
    with pytest.raises(ExtractionError, match="refused"):
        run()
