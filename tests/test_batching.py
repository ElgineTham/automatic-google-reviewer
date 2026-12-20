"""Amendment 2: batched, parallel extraction (AC-48 .. AC-59)."""
import json
import random
import sys
import threading
import time
import types

import pytest

import review_insights
from review_insights import (
    CATEGORIES, ClaudeExtractor, ExtractionError, InputError, Mention, build_report, main,
    parse_batch_response,
)
from review_insights import extractor as extractor_mod
from helpers import D, M, R

END = D(2026, 11, 30)
H = "date,rating,text\n"


# ---------------------------------------------------------------- fakes
class BatchFake:
    """Batch extractor. `fn(chunk_texts) -> list[list[Mention]]` (default: one Food praise per text)."""

    def __init__(self, fn=None, sleep=0.0):
        self.fn = fn
        self.sleep = sleep
        self.chunks = []
        self.single_calls = []
        self._lock = threading.Lock()
        self._inflight = 0
        self.max_inflight = 0

    def extract(self, text):
        self.single_calls.append(text)
        raise AssertionError("extract must not be called in batch mode")

    def extract_batch(self, texts):
        with self._lock:
            self.chunks.append(list(texts))
            self._inflight += 1
            self.max_inflight = max(self.max_inflight, self._inflight)
        try:
            if self.sleep:
                time.sleep(self.sleep)
            if self.fn is not None:
                return self.fn(list(texts))
            return [[M("Food", "praise", "q-" + t)] for t in texts]
        finally:
            with self._lock:
                self._inflight -= 1

    @property
    def sizes(self):
        return [len(c) for c in self.chunks]


def reviews(n, empties=0):
    """n non-empty reviews dated in Nov 2026, plus `empties` empty-text ones interleaved."""
    out = []
    for i in range(n):
        out.append(R(D(2026, 11, 1 + i % 28), 1 + i % 5, f"text {i}"))
        if i < empties:
            out.append(R(D(2026, 11, 2), 3, "   "))
    return out


# ---------------------------------------------------------------- AC-48..50
def test_ac48_mapping_by_id():
    raw = ('[{"id":2,"category":"Food","kind":"praise","quote":"good soup"},'
           '{"id":1,"category":"Service","kind":"complaint","quote":"slow"},'
           '{"id":2,"category":"Wait time","kind":"complaint","quote":"long line"}]')
    assert parse_batch_response(raw, 3) == [
        [Mention("Service", "complaint", "slow")],
        [Mention("Food", "praise", "good soup"), Mention("Wait time", "complaint", "long line")],
        [],
    ]


def test_ac48_exported_top_level():
    assert callable(review_insights.parse_batch_response)


def test_ac49_bad_ids_dropped():
    def el(id_):
        return {"id": id_, "category": "Food", "kind": "praise", "quote": "x"}
    raw = json.dumps([el(0), el(4), el("1"), el(1.0), el(True), el(False),
                      {"category": "Food", "kind": "praise", "quote": "x"}, el(-1)])
    assert parse_batch_response(raw, 3) == [[], [], []]


def test_ac49_boundary_ids_kept():
    raw = json.dumps([{"id": 1, "category": "Food", "kind": "praise", "quote": "a"},
                      {"id": 3, "category": "Food", "kind": "praise", "quote": "c"}])
    assert parse_batch_response(raw, 3) == [[M("Food", "praise", "a")], [], [M("Food", "praise", "c")]]


def test_ac49_unknown_category_other_and_drops():
    raw = json.dumps([
        {"id": 1, "category": "Parking", "kind": "praise", "quote": " easy "},
        {"id": 1, "category": "Food", "kind": "neutral", "quote": "x"},
        {"id": 1, "category": "Food", "kind": "praise", "quote": "   "},
        {"id": 1, "category": "Food", "kind": "praise"},
        {"id": 1, "category": "Food", "kind": "praise", "quote": 5},
        "x", 5,
    ])
    assert parse_batch_response(raw, 1) == [[M("Other", "praise", "easy")]]


@pytest.mark.parametrize("fence", ["```json\nBODY\n```", "```\nBODY\n```"])
def test_ac49_fenced_reply(fence):
    body = '[{"id":2,"category":"Food","kind":"praise","quote":"ok"}]'
    raw = "  " + fence.replace("BODY", body) + "\n "
    assert parse_batch_response(raw, 2) == [[], [M("Food", "praise", "ok")]]


def test_ac50_invalid_json_and_non_array():
    with pytest.raises(ExtractionError):
        parse_batch_response("not json", 2)
    with pytest.raises(ExtractionError):
        parse_batch_response('{"id":1}', 2)


def test_ac50_empty_array_gives_n_empty_lists():
    assert parse_batch_response("[]", 2) == [[], []]
    res = parse_batch_response("[]", 5)
    assert res == [[], [], [], [], []]
    assert len({id(x) for x in res}) == 5  # independent lists


# ---------------------------------------------------------------- AC-51
class FakeSDK:
    def __init__(self, reply="[]", stop_reason="end_turn", exc=None, blocks=None):
        self.reply, self.stop_reason, self.exc, self.blocks = reply, stop_reason, exc, blocks
        self.create_calls = []
        outer = self

        class Anthropic:
            def __init__(self, api_key=None, **kw):
                self.messages = self

            def create(self, **kwargs):
                outer.create_calls.append(kwargs)
                if outer.exc:
                    raise outer.exc
                blocks = outer.blocks or [outer.reply]
                content = [types.SimpleNamespace(type="text", text=b) for b in blocks]
                return types.SimpleNamespace(content=content, stop_reason=outer.stop_reason)

        self.module = types.ModuleType("anthropic")
        self.module.Anthropic = Anthropic


@pytest.fixture
def sdk(monkeypatch):
    def make(**kw):
        f = FakeSDK(**kw)
        monkeypatch.setitem(sys.modules, "anthropic", f.module)
        return f
    return make


def test_ac51_constant():
    assert extractor_mod.MAX_TOKENS_BATCH == 16000


def test_ac51_one_call_with_params_and_prompt(sdk):
    f = sdk()
    ClaudeExtractor(api_key="sk-test", model="my-model").extract_batch(["a soup", "b noodles"])
    assert len(f.create_calls) == 1
    kw = f.create_calls[0]
    assert kw["max_tokens"] == 16000
    assert kw["model"] == "my-model"
    blob = repr(kw)
    assert "a soup" in blob and "b noodles" in blob
    msg_blob = repr(kw["messages"])
    for c in CATEGORIES:
        assert c in msg_blob
    assert "1" in blob and "2" in blob


def test_ac51_default_model_forwarded(sdk):
    f = sdk()
    ClaudeExtractor(api_key="sk-test").extract_batch(["x"])
    assert f.create_calls[0]["model"] == extractor_mod.DEFAULT_MODEL


def test_ac51_reply_mapped_by_id(sdk):
    reply = ('[{"id":2,"category":"Food","kind":"praise","quote":"noodles great"},'
             '{"id":1,"category":"Service","kind":"complaint","quote":"rude"}]')
    sdk(reply=reply)
    res = ClaudeExtractor(api_key="sk-test").extract_batch(["a", "b", "c"])
    assert res == [[M("Service", "complaint", "rude")], [M("Food", "praise", "noodles great")], []]


def test_ac51_text_blocks_joined(sdk):
    sdk(blocks=['[{"id":1,"category":"Food",', '"kind":"praise","quote":"good"}]'])
    assert ClaudeExtractor(api_key="sk-test").extract_batch(["a"]) == [[M("Food", "praise", "good")]]


def test_ac51_cut_off(sdk):
    sdk(reply='[{"id":1,"category":"Food","kind":"praise","quote":"good"}]', stop_reason="max_tokens")
    with pytest.raises(ExtractionError) as ei:
        ClaudeExtractor(api_key="sk-test").extract_batch(["a"])
    assert "cut off" in str(ei.value).lower()


def test_ac51_sdk_exception_wrapped(sdk):
    sdk(exc=RuntimeError("boom"))
    with pytest.raises(ExtractionError):
        ClaudeExtractor(api_key="sk-test").extract_batch(["a"])


def test_ac51_empty_list_no_call(sdk):
    f = sdk()
    assert ClaudeExtractor(api_key="sk-test").extract_batch([]) == []
    assert f.create_calls == []


def test_ac51_101_texts_input_error_and_no_call(sdk):
    f = sdk()
    with pytest.raises(InputError):
        ClaudeExtractor(api_key="sk-test").extract_batch(["t"] * 101)
    assert f.create_calls == []


def test_ac51_100_texts_accepted(sdk):
    f = sdk()
    res = ClaudeExtractor(api_key="sk-test").extract_batch(["t"] * 100)
    assert res == [[] for _ in range(100)]
    assert len(f.create_calls) == 1


def test_ac51_invalid_reply_is_extraction_error(sdk):
    sdk(reply="not json")
    with pytest.raises(ExtractionError):
        ClaudeExtractor(api_key="sk-test").extract_batch(["a"])


# ---------------------------------------------------------------- AC-52
def test_ac52_chunk_sizes_and_order():
    revs = []
    nonempty = []
    for i in range(68):
        if i in (3, 40, 67):
            revs.append(R(D(2026, 11, 10), 3, ""))
        else:
            t = f"review {i}"
            nonempty.append(t)
            revs.append(R(D(2026, 11, 1 + i % 28), 1 + i % 5, t))
    assert len(nonempty) == 65
    fake = BatchFake()
    rep = build_report(revs, fake, end_date=END, batch_size=30, concurrency=1)
    assert fake.sizes == [30, 30, 5]
    assert [t for c in fake.chunks for t in c] == nonempty
    assert fake.single_calls == []
    assert rep.total == 68
    assert rep.positive + rep.neutral + rep.negative == 68


def test_ac52_chunks_consecutive_with_concurrency():
    fake = BatchFake(sleep=0.01)
    build_report(reviews(65), fake, end_date=END, batch_size=30, concurrency=4)
    assert sorted(fake.sizes) == [5, 30, 30]
    by_first = sorted(fake.chunks, key=lambda c: int(c[0].split()[1]))
    assert [t for c in by_first for t in c] == [f"text {i}" for i in range(65)]


def test_ac52_out_of_period_not_sent():
    revs = [R(D(2026, 10, 1), 5, "old"), R(D(2026, 11, 5), 5, "in"), R(D(2026, 12, 1), 5, "future")]
    fake = BatchFake()
    build_report(revs, fake, end_date=END, days=30)
    assert fake.chunks == [["in"]]


def test_ac52_no_nonempty_reviews_no_call():
    fake = BatchFake()
    rep = build_report([R(D(2026, 11, 5), 5, "")], fake, end_date=END)
    assert fake.chunks == [] and rep.total == 1


def test_ac52_results_mapped_to_reviews_by_position():
    revs = [R(D(2026, 11, 1 + i), 5, f"t{i}") for i in range(7)]

    def fn(texts):
        return [[M("Service", "complaint", "bad " + t)] if t == "t3" else [M("Food", "praise", "ok " + t)]
                for t in texts]
    rep = build_report(revs, BatchFake(fn), end_date=END, batch_size=2, concurrency=3)
    assert [(s.category, s.count) for s in rep.complaints] == [("Service", 1)]
    assert rep.complaints[0].quotes == ("bad t3",)
    assert rep.praise[0].count == 6
    assert rep.praise[0].quotes == ("ok t6", "ok t5", "ok t4")


# ---------------------------------------------------------------- AC-53
def _random_fn_factory(seed):
    rnd = random.Random(seed)
    delays = [rnd.random() * 0.03 for _ in range(200)]
    counter = {"i": 0}
    lock = threading.Lock()

    def fn(texts):
        with lock:
            counter["i"] += 1
            d = delays[counter["i"] % 200]
        time.sleep(d)
        out = []
        for t in texts:
            n = int(t.split()[1])
            kind = "praise" if n % 3 else "complaint"
            cat = CATEGORIES[n % len(CATEGORIES)]
            out.append([M(cat, kind, f"quote {n}")])
        return out
    return fn


def test_ac53_report_equal_across_concurrency():
    revs = reviews(95)
    reports = {}
    for c in (1, 4, 16):
        reports[c] = build_report(revs, BatchFake(_random_fn_factory(7)), end_date=END,
                                  batch_size=5, concurrency=c)
    assert reports[1] == reports[4] == reports[16]
    assert reports[1].praise and reports[1].complaints


def test_ac53_single_mode_report_equal_across_concurrency():
    class Single:
        def extract(self, text):
            n = int(text.split()[1])
            time.sleep(random.Random(n).random() * 0.01)
            return [M(CATEGORIES[n % 7], "praise" if n % 2 else "complaint", f"q{n}")]
    revs = reviews(40)
    base = build_report(revs, Single(), end_date=END, concurrency=1)
    for c in (4, 16):
        assert build_report(revs, Single(), end_date=END, concurrency=c) == base


# ---------------------------------------------------------------- AC-54
def test_ac54_concurrency_4_overlaps_but_bounded():
    fake = BatchFake(sleep=0.15)
    build_report(reviews(40), fake, end_date=END, batch_size=5, concurrency=4)
    assert len(fake.chunks) == 8
    assert 2 <= fake.max_inflight <= 4


def test_ac54_concurrency_1_exactly_one():
    fake = BatchFake(sleep=0.06)
    build_report(reviews(20), fake, end_date=END, batch_size=5, concurrency=1)
    assert len(fake.chunks) == 4
    assert fake.max_inflight == 1


def test_ac54_concurrency_16_bounded():
    fake = BatchFake(sleep=0.1)
    build_report(reviews(60), fake, end_date=END, batch_size=3, concurrency=16)
    assert 2 <= fake.max_inflight <= 16


# ---------------------------------------------------------------- AC-55
class SingleOnly:
    def __init__(self):
        self.calls = []
        self._lock = threading.Lock()

    def extract(self, text):
        with self._lock:
            self.calls.append(text)
        return [M("Food", "praise", "q " + text)]


def test_ac55_single_mode_called_once_per_nonempty():
    ex = SingleOnly()
    revs = [R(D(2026, 11, 3), 5, "a"), R(D(2026, 11, 4), 4, ""), R(D(2026, 11, 5), 1, "  "),
            R(D(2026, 11, 6), 3, "b")]
    rep = build_report(revs, ex, end_date=END)
    assert sorted(ex.calls) == ["a", "b"]
    assert rep.total == 4 and (rep.positive, rep.neutral, rep.negative) == (2, 1, 1)


def test_ac55_ac6_period_filter_single_mode():
    ex = SingleOnly()
    revs = [R(D(2026, 10, 31), 5, "out1"), R(D(2026, 11, 1), 5, "in1"),
            R(D(2026, 11, 30), 5, "in2"), R(D(2026, 12, 1), 5, "out2")]
    rep = build_report(revs, ex, end_date=END, days=30)
    assert sorted(ex.calls) == ["in1", "in2"]
    assert rep.total == 2 and rep.period_start == D(2026, 11, 1)


def test_ac55_single_mode_with_concurrency_maps_by_position():
    class Slow(SingleOnly):
        def extract(self, text):
            time.sleep(0.05 if text == "t0" else 0)
            return super().extract(text)
    revs = [R(D(2026, 11, 1 + i), 5, f"t{i}") for i in range(5)]
    rep = build_report(revs, Slow(), end_date=END, concurrency=4)
    assert rep.praise[0].quotes == ("q t4", "q t3", "q t2")


# ---------------------------------------------------------------- AC-56
def test_ac56_chunk_error_propagates():
    def fn(texts):
        if "text 7" in texts:
            raise ExtractionError("bad chunk")
        return [[] for _ in texts]
    for c in (1, 4):
        with pytest.raises(ExtractionError):
            build_report(reviews(20), BatchFake(fn), end_date=END, batch_size=5, concurrency=c)


def _raiser(texts):
    raise ExtractionError("nope")


def test_ac56_main_exit_4_no_output(write_csv, tmp_path, capsys):
    csv = write_csv(H + "2026-11-05,4,Tasty\n")
    out = tmp_path / "o.html"
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30"], extractor=BatchFake(_raiser))
    assert rc == 4
    assert any(l.startswith("Error:") for l in capsys.readouterr().err.splitlines())
    assert not out.exists()


def test_ac56_main_exit_4_existing_output_untouched(write_csv, tmp_path):
    csv = write_csv(H + "2026-11-05,4,Tasty\n")
    out = tmp_path / "o.html"
    out.write_text("OLD")
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30"], extractor=BatchFake(_raiser))
    assert rc == 4 and out.read_text() == "OLD"


# ---------------------------------------------------------------- AC-57
@pytest.mark.parametrize("delta", [-1, 1])
def test_ac57_wrong_length_result(delta):
    def fn(texts):
        return [[] for _ in range(len(texts) + delta)]
    with pytest.raises(ExtractionError):
        build_report(reviews(7), BatchFake(fn), end_date=END, batch_size=7)


def test_ac57_wrong_length_in_later_chunk():
    def fn(texts):
        n = len(texts) - (1 if "text 12" in texts else 0)
        return [[] for _ in range(n)]
    with pytest.raises(ExtractionError):
        build_report(reviews(20), BatchFake(fn), end_date=END, batch_size=5, concurrency=2)


def test_ac57_empty_list_for_nonempty_chunk():
    with pytest.raises(ExtractionError):
        build_report(reviews(3), BatchFake(lambda t: []), end_date=END)


# ---------------------------------------------------------------- AC-58
@pytest.mark.parametrize("bad", [0, 101, 2.5, True, -1])
def test_ac58_bad_batch_size(bad):
    with pytest.raises(InputError):
        build_report(reviews(3), BatchFake(), end_date=END, batch_size=bad)


@pytest.mark.parametrize("ok", [1, 100])
def test_ac58_good_batch_size(ok):
    assert build_report(reviews(3), BatchFake(), end_date=END, batch_size=ok).total == 3


@pytest.mark.parametrize("bad", [0, 17, True, 2.5, -1])
def test_ac58_bad_concurrency(bad):
    with pytest.raises(InputError):
        build_report(reviews(3), BatchFake(), end_date=END, concurrency=bad)


@pytest.mark.parametrize("ok", [1, 16])
def test_ac58_good_concurrency(ok):
    assert build_report(reviews(3), BatchFake(), end_date=END, concurrency=ok).total == 3


def test_ac58_validation_applies_in_single_mode_too():
    with pytest.raises(InputError):
        build_report(reviews(3), SingleOnly(), end_date=END, batch_size=0)
    with pytest.raises(InputError):
        build_report(reviews(3), SingleOnly(), end_date=END, concurrency=17)


def test_ac58_invalid_arg_means_no_extractor_calls():
    fake = BatchFake()
    with pytest.raises(InputError):
        build_report(reviews(3), fake, end_date=END, batch_size=101)
    assert fake.chunks == []


@pytest.mark.parametrize("flags", [
    ["--batch-size", "0"], ["--batch-size", "101"], ["--batch-size", "abc"],
    ["--concurrency", "0"], ["--concurrency", "17"], ["--concurrency", "abc"],
])
def test_ac58_cli_rejects(flags, write_csv, tmp_path, capsys):
    csv = write_csv(H + "2026-11-05,4,Tasty\n")
    out = tmp_path / "o.html"
    fake = BatchFake()
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30", *flags], extractor=fake)
    assert rc == 2
    assert any(l.startswith("Error:") for l in capsys.readouterr().err.splitlines())
    assert not out.exists()
    assert fake.chunks == []


@pytest.mark.parametrize("flags", [["--batch-size", "1"], ["--batch-size", "100"],
                                   ["--concurrency", "1"], ["--concurrency", "16"]])
def test_ac58_cli_accepts_boundaries(flags, write_csv, tmp_path):
    csv = write_csv(H + "2026-11-05,4,Tasty\n")
    out = tmp_path / "o.html"
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30", *flags], extractor=BatchFake())
    assert rc == 0 and out.exists()


# ---------------------------------------------------------------- AC-59
def _csv31(write_csv):
    rows = "".join(f"2026-11-{1 + i % 28:02d},4,review {i}\n" for i in range(31))
    return write_csv(H + rows)


def test_ac59_cli_defaults(write_csv, tmp_path):
    fake = BatchFake()
    out = tmp_path / "o.html"
    rc = main([str(_csv31(write_csv)), "--out", str(out), "--end-date", "2026-11-30"], extractor=fake)
    assert rc == 0
    assert sorted(fake.sizes, reverse=True) == [30, 1]
    assert fake.single_calls == []
    assert sorted(t for c in fake.chunks for t in c) == sorted(f"review {i}" for i in range(31))


def test_ac59_cli_batch_size_10(write_csv, tmp_path):
    fake = BatchFake()
    out = tmp_path / "o.html"
    rc = main([str(_csv31(write_csv)), "--out", str(out), "--end-date", "2026-11-30",
               "--batch-size", "10"], extractor=fake)
    assert rc == 0
    assert sorted(fake.sizes, reverse=True) == [10, 10, 10, 1]


def test_ac59_cli_concurrency_forwarded(write_csv, tmp_path):
    fake = BatchFake(sleep=0.05)
    out = tmp_path / "o.html"
    rc = main([str(_csv31(write_csv)), "--out", str(out), "--end-date", "2026-11-30",
               "--batch-size", "2", "--concurrency", "1"], extractor=fake)
    assert rc == 0
    assert fake.max_inflight == 1
    assert len(fake.chunks) == 16


# ---------------------------------------------------------------- round 2 additions
import re  # noqa: E402

_LABEL_TEXTS = ["alpha soup text", "bravo noodle text", "charlie rice text"]


def _prompt_of(kwargs):
    """All prompt strings (system + message contents) joined, format-agnostic."""
    parts = []

    def walk(v):
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        elif hasattr(v, "text"):
            walk(v.text)

    if "system" in kwargs:
        walk(kwargs["system"])
    walk(kwargs.get("messages", []))
    return "\n".join(parts)


def _labels_in(prompt, texts):
    out = []
    for t in texts:
        assert prompt.count(t) == 1
        nums = re.findall(r"\d+", prompt[:prompt.index(t)])
        assert nums, f"no integer label before {t!r}"
        out.append(int(nums[-1]))
    return out


def test_ac51_ids_are_one_based_index_labels(sdk):
    f = sdk()
    ClaudeExtractor(api_key="sk-test", model="mdl").extract_batch(_LABEL_TEXTS)
    prompt = _prompt_of(f.create_calls[0])
    assert _labels_in(prompt, _LABEL_TEXTS) == [1, 2, 3]


def test_ac51_ids_round_trip_each_text_own_mention(monkeypatch):
    seen = {}

    class Anthropic:
        def __init__(self, api_key=None, **kw):
            self.messages = self

        def create(self, **kwargs):
            prompt = _prompt_of(kwargs)
            labels = _labels_in(prompt, _LABEL_TEXTS)
            seen["labels"] = labels
            els = [{"id": lab, "category": "Food", "kind": "praise", "quote": "q-" + t.split()[0]}
                   for lab, t in zip(labels, _LABEL_TEXTS)]
            return types.SimpleNamespace(
                content=[types.SimpleNamespace(type="text", text=json.dumps(els))],
                stop_reason="end_turn")

    mod = types.ModuleType("anthropic")
    mod.Anthropic = Anthropic
    monkeypatch.setitem(sys.modules, "anthropic", mod)
    res = ClaudeExtractor(api_key="sk-test").extract_batch(_LABEL_TEXTS)
    assert seen["labels"] == [1, 2, 3]
    assert res == [[M("Food", "praise", "q-alpha")],
                   [M("Food", "praise", "q-bravo")],
                   [M("Food", "praise", "q-charlie")]]


# ---- single mode honours concurrency
class SlowSingle:
    def __init__(self, sleep=0.12):
        self.sleep = sleep
        self._lock = threading.Lock()
        self._inflight = 0
        self.max_inflight = 0
        self.calls = []

    def extract(self, text):
        with self._lock:
            self.calls.append(text)
            self._inflight += 1
            self.max_inflight = max(self.max_inflight, self._inflight)
        try:
            time.sleep(self.sleep)
            return [M("Food", "praise", "q " + text)]
        finally:
            with self._lock:
                self._inflight -= 1


def test_ac54_single_mode_concurrency_4_overlaps_but_bounded():
    ex = SlowSingle()
    build_report(reviews(10), ex, end_date=END, concurrency=4)
    assert len(ex.calls) == 10
    assert 2 <= ex.max_inflight <= 4


def test_ac54_single_mode_concurrency_1_exactly_one():
    ex = SlowSingle(sleep=0.05)
    build_report(reviews(8), ex, end_date=END, concurrency=1)
    assert len(ex.calls) == 8
    assert ex.max_inflight == 1


# ---- defaults
def test_ac59_build_report_default_batch_size_30():
    fake = BatchFake()
    build_report(reviews(31), fake, end_date=END)
    assert sorted(fake.sizes, reverse=True) == [30, 1]


def test_ac59_build_report_default_concurrency_4():
    fake = BatchFake(sleep=0.15)
    build_report(reviews(8), fake, end_date=END, batch_size=1)
    assert len(fake.chunks) == 8
    assert 2 <= fake.max_inflight <= 4


def test_ac59_cli_default_concurrency_4(write_csv, tmp_path):
    rows = "".join(f"2026-11-{1 + i:02d},4,review {i}\n" for i in range(8))
    csv = write_csv(H + rows)
    fake = BatchFake(sleep=0.15)
    rc = main([str(csv), "--out", str(tmp_path / "o.html"), "--end-date", "2026-11-30",
               "--batch-size", "1"], extractor=fake)
    assert rc == 0
    assert len(fake.chunks) == 8
    assert 2 <= fake.max_inflight <= 4
