import pytest

from review_insights import ExtractionError, InputError, Mention, parse_llm_response, sentiment_of

JSON2 = ('[{"category":"Food","kind":"praise","quote":"pho was incredible"},'
         '{"category":"Wait time","kind":"complaint","quote":"waited 45 minutes"}]')
EXP2 = [Mention("Food", "praise", "pho was incredible"),
        Mention("Wait time", "complaint", "waited 45 minutes")]


@pytest.mark.parametrize("r,s", [(1, "negative"), (2, "negative"), (3, "neutral"),
                                 (4, "positive"), (5, "positive")])
def test_ac3_sentiment_of(r, s):
    assert sentiment_of(r) == s


@pytest.mark.parametrize("r", [0, 6, -1, 100])
def test_ac23_sentiment_out_of_range(r):
    with pytest.raises(InputError):
        sentiment_of(r)


def test_ac4_parse_basic():
    assert parse_llm_response(JSON2) == EXP2


@pytest.mark.parametrize("pre,post", [
    ("```json\n", "\n```"), ("  \n```json\n", "\n```\n  "), ("```\n", "\n```"), ("\n\t ", " \n"),
    ("```json", "```"),
])
def test_ac5_fence_and_whitespace(pre, post):
    assert parse_llm_response(pre + JSON2 + post) == EXP2


@pytest.mark.parametrize("raw", ["not json", '{"category":"Food"}', "", "null", '"str"', "5",
                                 "```json\nnot json\n```", "[1, 2"])
def test_ac24_invalid_raises_extraction_error(raw):
    with pytest.raises(ExtractionError):
        parse_llm_response(raw)


def test_ac37_unknown_category_to_other():
    got = parse_llm_response('[{"category":"Parking","kind":"complaint","quote":"no spots"}]')
    assert got == [Mention("Other", "complaint", "no spots")]


def test_ac37_category_exact_match_case_sensitive():
    got = parse_llm_response('[{"category":"food","kind":"praise","quote":"yum"}]')
    assert got == [Mention("Other", "praise", "yum")]


@pytest.mark.parametrize("kind", ["neutral", "Praise", "COMPLAINT", "", "praise "])
def test_ac37_bad_kind_dropped(kind):
    raw = '[{"category":"Food","kind":"%s","quote":"yum"}]' % kind
    assert parse_llm_response(raw) == []


@pytest.mark.parametrize("q", ["", "   ", "\\n\\t"])
def test_ac37_empty_quote_dropped(q):
    raw = '[{"category":"Food","kind":"praise","quote":"%s"}]' % q
    assert parse_llm_response(raw) == []


def test_ac37_quote_stripped():
    got = parse_llm_response('[{"category":"Food","kind":"praise","quote":"  yum \\n"}]')
    assert got == [Mention("Food", "praise", "yum")]


def test_ac37_non_object_and_missing_and_nonstring_dropped_keep_order():
    raw = ('["x", 5, null, [], '
           '{"category":"Food","kind":"praise"}, '
           '{"kind":"praise","quote":"q"}, '
           '{"category":"Food","quote":"q"}, '
           '{"category":5,"kind":"praise","quote":"q"}, '
           '{"category":"Food","kind":"praise","quote":7}, '
           '{"category":"Food","kind":null,"quote":"q"}, '
           '{"category":"Service","kind":"praise","quote":"first"}, '
           '{"category":"Food","kind":"neutral","quote":"zzz"}, '
           '{"category":"Atmosphere","kind":"complaint","quote":"second"}]')
    assert parse_llm_response(raw) == [Mention("Service", "praise", "first"),
                                       Mention("Atmosphere", "complaint", "second")]


def test_ac37_empty_array():
    assert parse_llm_response("[]") == []
    assert parse_llm_response("```json\n[]\n```") == []


def test_contract_returns_list_of_mentions():
    out = parse_llm_response(JSON2)
    assert isinstance(out, list) and all(isinstance(m, Mention) for m in out)
