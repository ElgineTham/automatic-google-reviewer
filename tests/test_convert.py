"""Black-box tests for review_insights.convert (spec: specs/review-converter.md)."""
import dataclasses
import datetime as dt
import json

import pytest

from review_insights import InputError, Review, load_reviews
from review_insights.convert import (
    DATE_ALIASES,
    RATING_ALIASES,
    TEXT_ALIASES,
    ConversionResult,
    SkippedRow,
    convert_file,
    main,
    write_reviews_csv,
)

D = dt.date


# ---------------------------------------------------------------- helpers

def wjson(tmp_path, obj, name="in.json"):
    p = tmp_path / name
    p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return p


def wtext(tmp_path, name, text, enc="utf-8"):
    p = tmp_path / name
    p.write_bytes(text.encode(enc))
    return p


def rec(rating="5", date="2026-11-03", text="ok"):
    return {"rating": rating, "date": date, "text": text}


def one(tmp_path, **kw):
    """Convert a single-record JSON file (plus nothing else); return result."""
    base = {"rating": 5, "date": "2026-11-03", "text": "ok"}
    base.update(kw)
    return convert_file(wjson(tmp_path, [base]))


def run_cli(argv, capsys):
    try:
        code = main([str(a) for a in argv])
    except SystemExit as e:
        code = e.code
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def xlsx(tmp_path, rows, name="in.xlsx", extra_sheet=None):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    if extra_sheet is not None:
        ws2 = wb.create_sheet("Other")
        for r in extra_sheet:
            ws2.append(r)
    p = tmp_path / name
    wb.save(p)
    return p


# ---------------------------------------------------------------- contract

def test_contract_alias_tuples_exact():
    assert RATING_ALIASES == ("rating", "stars", "starrating", "reviewrating", "score",
                              "reviewscore", "overallrating", "reviewstars")
    assert TEXT_ALIASES == ("text", "comment", "reviewtext", "content", "review", "body",
                            "reviewbody", "message", "texttext", "reviewcomment", "snippet")
    assert DATE_ALIASES == ("date", "createtime", "reviewdatetimeutc", "timecreated",
                            "publishedat", "publishdate", "reviewdate", "createdat",
                            "createdtime", "datecreated", "publishedatdate", "time",
                            "timestamp", "reviewtimestamp")


def test_contract_result_types_frozen(tmp_path):
    res = one(tmp_path)
    assert isinstance(res, ConversionResult)
    assert isinstance(res.reviews, tuple) and isinstance(res.skipped, tuple)
    assert isinstance(res.columns, tuple)
    assert res.reviews == (Review(D(2026, 11, 3), 5, "ok"),)
    assert isinstance(res.reviews[0], Review)
    assert (res.date_col, res.rating_col, res.text_col) == ("date", "rating", "text")
    assert res.columns == ("rating", "date", "text")
    with pytest.raises(dataclasses.FrozenInstanceError):
        res.date_col = "x"
    s = SkippedRow(1, "missing rating")
    assert (s.row, s.reason) == (1, "missing rating")
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.row = 2


def test_contract_accepts_str_and_pathlike(tmp_path):
    p = wjson(tmp_path, [rec(5)])
    assert convert_file(str(p)) == convert_file(p)


def test_contract_convert_file_writes_nothing(tmp_path):
    p = wjson(tmp_path, [rec(5)])
    before = sorted(x.name for x in tmp_path.iterdir())
    convert_file(p)
    assert sorted(x.name for x in tmp_path.iterdir()) == before


@pytest.mark.parametrize("name", ["a.JSON", "a.Json"])
def test_contract_extension_case_insensitive_json(tmp_path, name):
    p = wjson(tmp_path, [rec(5)], name=name)
    assert len(convert_file(p).reviews) == 1


@pytest.mark.parametrize("name", ["a.jsonl", "a.ndjson", "a.NDJSON", "a.JsonL"])
def test_contract_jsonl_extensions(tmp_path, name):
    p = wtext(tmp_path, name, json.dumps(rec(5)) + "\n")
    assert len(convert_file(p).reviews) == 1


def test_contract_csv_extension_upper(tmp_path):
    p = wtext(tmp_path, "a.CSV", "rating,date,text\n5,2026-11-03,hi\n")
    assert convert_file(p).reviews == (Review(D(2026, 11, 3), 5, "hi"),)


def test_contract_xlsx_extension_upper(tmp_path):
    p = xlsx(tmp_path, [["rating", "date", "text"], [5, "2026-11-03", "hi"]], name="a.XLSX")
    assert convert_file(p).reviews == (Review(D(2026, 11, 3), 5, "hi"),)


def test_contract_json_bom_accepted(tmp_path):
    p = tmp_path / "bom.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps([rec(5)]).encode())
    assert len(convert_file(p).reviews) == 1


# ---------------------------------------------------------------- AC-1..AC-6

def test_ac1_google_api_json(tmp_path):
    obj = {"reviews": [
        {"starRating": "FIVE", "comment": "Great soup", "createTime": "2026-11-03T18:22:00Z"},
        {"starRating": "TWO", "comment": "Cold", "createTime": "2026-11-04T01:05:00Z"}],
        "averageRating": 3.5, "totalReviewCount": 2, "nextPageToken": "x"}
    res = convert_file(wjson(tmp_path, obj))
    assert res.reviews == (Review(D(2026, 11, 3), 5, "Great soup"),
                           Review(D(2026, 11, 4), 2, "Cold"))
    assert res.skipped == ()
    assert (res.rating_col, res.text_col, res.date_col) == ("starRating", "comment", "createTime")


def test_ac2_outscraper_json(tmp_path):
    obj = [{"review_rating": 4, "review_text": "Nice",
            "review_datetime_utc": "11/03/2026 18:22:00", "review_timestamp": 1793730120}]
    res = convert_file(wjson(tmp_path, obj))
    assert res.reviews == (Review(D(2026, 11, 3), 4, "Nice"),)
    assert res.date_col == "review_datetime_utc"
    assert res.rating_col == "review_rating"
    assert res.text_col == "review_text"


def test_ac3_jsonl_blank_and_invalid(tmp_path):
    lines = [json.dumps(rec(5, "2026-11-01", "a")), "", "{oops",
             json.dumps(rec(4, "2026-11-02", "b")), json.dumps(rec(3, "2026-11-03", "c"))]
    res = convert_file(wtext(tmp_path, "x.jsonl", "\n".join(lines) + "\n"))
    assert res.reviews == (Review(D(2026, 11, 1), 5, "a"), Review(D(2026, 11, 2), 4, "b"),
                           Review(D(2026, 11, 3), 3, "c"))
    assert res.skipped == (SkippedRow(2, "invalid JSON"),)


def test_ac3_jsonl_not_an_object_line(tmp_path):
    lines = [json.dumps(rec(5)), "[1]", "3", json.dumps(rec(4))]
    res = convert_file(wtext(tmp_path, "x.jsonl", "\n".join(lines)))
    assert len(res.reviews) == 2
    assert res.skipped == (SkippedRow(2, "not an object"), SkippedRow(3, "not an object"))


def test_ac4_excel_dates_empty_row_second_sheet(tmp_path):
    p = xlsx(tmp_path, [
        ["Review Date", "Rating", "Review"],
        [dt.datetime(2026, 11, 3, 23, 0), 5, "Great"],
        [None, None, None],
        [dt.datetime(2026, 11, 4, 1, 0), 3, "Meh"],
    ], extra_sheet=[["Date", "Stars", "Comment"], ["2020-01-01", 1, "ignored"]])
    res = convert_file(p)
    assert res.reviews == (Review(D(2026, 11, 3), 5, "Great"), Review(D(2026, 11, 4), 3, "Meh"))
    assert res.skipped == ()
    assert (res.date_col, res.rating_col, res.text_col) == ("Review Date", "Rating", "Review")
    assert res.columns == ("Review Date", "Rating", "Review")


def test_ac5_csv_semicolon_bom_other_names(tmp_path):
    p = tmp_path / "s.csv"
    p.write_bytes(b"\xef\xbb\xbf" + "Stars;Comment;Published At\n5;Tasty;2026-11-03\n".encode())
    res = convert_file(p)
    assert res.reviews == (Review(D(2026, 11, 3), 5, "Tasty"),)
    assert (res.rating_col, res.text_col, res.date_col) == ("Stars", "Comment", "Published At")
    assert res.columns == ("Stars", "Comment", "Published At")


def test_ac6_nested_fields(tmp_path):
    obj = [{"rating": 5, "text": {"text": "Yum", "languageCode": "en"},
            "publishTime": "2026-10-01T00:00:00Z", "createTime": "2026-09-30T00:00:00Z"}]
    res = convert_file(wjson(tmp_path, obj))
    assert res.reviews == (Review(D(2026, 9, 30), 5, "Yum"),)
    assert res.text_col == "text.text"
    assert res.date_col == "createTime"
    assert res.columns == ("rating", "text.text", "text.languageCode", "publishTime", "createTime")


def test_contract_nested_flatten_deep_and_lists_ignored(tmp_path):
    obj = [{"rating": 5, "date": "2026-11-03", "tags": [1, 2],
            "reviewer": {"displayName": "A", "meta": {"x": 1}}, "text": "t"}]
    res = convert_file(wjson(tmp_path, obj))
    assert res.columns == ("rating", "date", "reviewer.displayName", "reviewer.meta.x", "text")


def test_contract_columns_union_first_seen(tmp_path):
    obj = [{"rating": 5, "date": "2026-11-03"}, {"text": "x", "rating": 4, "date": "2026-11-03", "z": 1}]
    res = convert_file(wjson(tmp_path, obj))
    assert res.columns == ("rating", "date", "text", "z")
    assert [r.text for r in res.reviews] == ["", "x"]


# ---------------------------------------------------------------- AC-7, 19, 20 overrides

def test_ac7_no_override_error_exact(tmp_path):
    p = wtext(tmp_path, "g.csv", "Bewertung,Kommentar,Datum\n5,Gut,2026-11-03\n")
    with pytest.raises(InputError) as e:
        convert_file(p)
    assert str(e.value) == ("Couldn't find the rating column. Columns found: "
                            "Bewertung, Kommentar, Datum. Use --rating-col to choose one.")


def test_ac7_with_overrides(tmp_path):
    p = wtext(tmp_path, "g.csv", "Bewertung,Kommentar,Datum\n5,Gut,2026-11-03\n")
    res = convert_file(p, rating_col="Bewertung", text_col="Kommentar", date_col="Datum")
    assert res.reviews == (Review(D(2026, 11, 3), 5, "Gut"),)
    assert (res.rating_col, res.text_col, res.date_col) == ("Bewertung", "Kommentar", "Datum")


def test_ac7_missing_field_order_text_then_date(tmp_path):
    p = wtext(tmp_path, "g.csv", "rating,Kommentar,Datum\n5,Gut,2026-11-03\n")
    with pytest.raises(InputError) as e:
        convert_file(p)
    assert str(e.value) == ("Couldn't find the text column. Columns found: "
                            "rating, Kommentar, Datum. Use --text-col to choose one.")
    p = wtext(tmp_path, "h.csv", "rating,text,Datum\n5,Gut,2026-11-03\n")
    with pytest.raises(InputError) as e:
        convert_file(p)
    assert str(e.value) == ("Couldn't find the date column. Columns found: "
                            "rating, text, Datum. Use --date-col to choose one.")


def test_ac7_override_arg_is_stripped(tmp_path):
    p = wtext(tmp_path, "g.csv", "Bewertung,Kommentar,Datum\n5,Gut,2026-11-03\n")
    res = convert_file(p, rating_col="  Bewertung ", text_col="Kommentar", date_col="Datum")
    assert res.rating_col == "Bewertung"


def test_ac19_override_absent_column_exact(tmp_path):
    p = wtext(tmp_path, "g.csv", "rating,text,date\n5,x,2026-11-03\n")
    with pytest.raises(InputError) as e:
        convert_file(p, rating_col="Nope")
    assert str(e.value) == 'Column "Nope" not found. Columns found: rating, text, date'


def test_ac19_override_is_case_sensitive(tmp_path):
    p = wtext(tmp_path, "g.csv", "rating,text,date\n5,x,2026-11-03\n")
    with pytest.raises(InputError) as e:
        convert_file(p, text_col="Text")
    assert str(e.value).startswith('Column "Text" not found. Columns found: ')


def test_ac20_same_column_twice(tmp_path):
    p = wtext(tmp_path, "g.csv", "rating,text,date\n5,x,2026-11-03\n")
    with pytest.raises(InputError, match="same column"):
        convert_file(p, text_col="date", date_col="date")


# ---------------------------------------------------------------- AC-8 rating forms

@pytest.mark.parametrize("raw,expected", [
    (5, 5), (5.0, 5), ("5", 5), (" 4.0 ", 4), ("5 stars", 5), ("1 star", 1),
    ("4/5", 4), ("4 / 5", 4), ("3 out of 5", 3), ("FIVE", 5), ("four", 4),
    ("ONE", 1), ("Two", 2), ("three", 3), ("5 STARS", 5), ("2 out of 5", 2), ("5.0", 5),
    ("4.0 stars", 4), ("4 star", 4), ("3/ 5", 3),
])
def test_ac8_rating_forms(tmp_path, raw, expected):
    res = one(tmp_path, rating=raw)
    assert res.skipped == ()
    assert res.reviews[0].rating == expected
    assert isinstance(res.reviews[0].rating, int)


# ---------------------------------------------------------------- AC-9 date forms

@pytest.mark.parametrize("raw", [
    "2026-11-03", "2026-11-03T23:59:59-08:00", "2026-11-03 18:22:00", "11/3/2026",
    "2026-11-03T18:22:00.123Z", "11/03/2026", "11/3/2026 18:22:00", "2026-11-03T00:00:00+14:00",
    1793730120, 1793730120000, "1793730120", 1793730120.5, "1793730120.5", "1793730120000",
])
def test_ac9_date_forms(tmp_path, raw):
    res = one(tmp_path, date=raw)
    assert res.skipped == ()
    assert res.reviews[0].date == D(2026, 11, 3)


def test_ac9_datetime_excel_cell(tmp_path):
    p = xlsx(tmp_path, [["date", "rating", "text"], [dt.datetime(2026, 11, 3, 23, 0), 5, "x"]])
    assert convert_file(p).reviews[0].date == D(2026, 11, 3)


def test_ac9_us_month_day_order(tmp_path):
    assert one(tmp_path, date="01/02/2026").reviews[0].date == D(2026, 1, 2)


# ---------------------------------------------------------------- AC-10 translation

def test_ac10_translated_with_original(tmp_path):
    t = "(Translated by Google) Very good\n\n(Original)\n아주 좋아요"
    assert one(tmp_path, text=t).reviews[0].text == "아주 좋아요"


def test_ac10_translated_without_original(tmp_path):
    assert one(tmp_path, text="(Translated by Google) Very good").reviews[0].text == "Very good"


def test_ac10_first_original_wins(tmp_path):
    t = "(Translated by Google) A (Original) B (Original) C"
    assert one(tmp_path, text=t).reviews[0].text == "B (Original) C"


def test_ac10_marker_must_be_at_start_after_strip(tmp_path):
    assert one(tmp_path, text="  (Translated by Google) Hi  ").reviews[0].text == "Hi"
    t = "Nice (Translated by Google) Hi (Original) Yo"
    assert one(tmp_path, text=t).reviews[0].text == t


def test_ac10_plain_text_stripped_only(tmp_path):
    assert one(tmp_path, text="  Hello\nworld  \n").reviews[0].text == "Hello\nworld"
    assert one(tmp_path, text="(Original) keep").reviews[0].text == "(Original) keep"


def test_contract_text_non_string_str(tmp_path):
    assert one(tmp_path, text=42).reviews[0].text == "42"


# ---------------------------------------------------------------- AC-11

def test_ac11_rating_only_reviews(tmp_path):
    obj = [{"rating": 5, "date": "2026-11-03", "text": None},
           {"rating": 4, "date": "2026-11-03", "text": ""},
           {"rating": 3, "date": "2026-11-03", "text": "x"},
           {"rating": 2, "date": "2026-11-03"}]
    res = convert_file(wjson(tmp_path, obj))
    assert [r.text for r in res.reviews] == ["", "", "x", ""]
    assert [r.rating for r in res.reviews] == [5, 4, 3, 2]
    assert res.skipped == ()


# ---------------------------------------------------------------- AC-12, 36 write

def test_ac12_round_trip(tmp_path):
    revs = [Review(D(2026, 11, 3), 5, 'Good, "really" good\nsecond line, ok 아주 좋아요'),
            Review(D(2026, 11, 4), 1, ""),
            Review(D(2025, 1, 2), 3, 'quote " alone')]
    out = tmp_path / "o.csv"
    write_reviews_csv(revs, out)
    raw = out.read_bytes()
    assert raw.startswith(b"date,rating,text")
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert list(load_reviews(out)) == revs


def test_ac12_write_returns_none_overwrites_and_str_path(tmp_path):
    out = tmp_path / "o.csv"
    out.write_text("junk")
    assert write_reviews_csv([Review(D(2026, 1, 2), 4, "a")], str(out)) is None
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "date,rating,text"
    assert lines[1] == "2026-01-02,4,a"
    assert len(lines) == 2


def test_ac12_write_missing_parent_raises(tmp_path):
    out = tmp_path / "nodir" / "o.csv"
    with pytest.raises(InputError):
        write_reviews_csv([Review(D(2026, 1, 2), 4, "a")], out)
    assert not out.parent.exists()


def test_ac12_write_preserves_order(tmp_path):
    revs = [Review(D(2026, 5, 1), 1, "z"), Review(D(2026, 1, 1), 5, "a")]
    out = tmp_path / "o.csv"
    write_reviews_csv(revs, out)
    assert list(load_reviews(out)) == revs


# ---------------------------------------------------------------- AC-13 CLI success

def test_ac13_cli_success(tmp_path, capsys):
    p = wjson(tmp_path, [rec(5, "2026-11-03", "a"), rec(4, "2026-11-04", "b")])
    out = tmp_path / "o.csv"
    code, so, se = run_cli([p, "--out", out], capsys)
    assert code == 0
    assert so.splitlines() == [f"Converted 2 reviews to {out}.",
                               "Columns used: date=date, rating=rating, text=text."]
    assert se == ""
    assert list(load_reviews(out)) == [Review(D(2026, 11, 3), 5, "a"), Review(D(2026, 11, 4), 4, "b")]


def test_ac13_cli_with_skips(tmp_path, capsys):
    p = wjson(tmp_path, [rec(5, "2026-11-03", "a"), rec("", "2026-11-04", "b"),
                         rec(4, "nope", "c"), "x"])
    out = tmp_path / "o.csv"
    code, so, _ = run_cli([p, "--out", out], capsys)
    assert code == 0
    assert so.splitlines() == [
        f"Converted 1 reviews to {out}.",
        "Columns used: date=date, rating=rating, text=text.",
        "Skipped 3 rows:",
        "  row 2: missing rating",
        "  row 3: invalid date",
        "  row 4: not an object",
    ]


def test_ac13_cli_column_overrides(tmp_path, capsys):
    p = wtext(tmp_path, "g.csv", "Bewertung,Kommentar,Datum\n5,Gut,2026-11-03\n")
    out = tmp_path / "o.csv"
    code, so, _ = run_cli([p, "--out", out, "--rating-col", "Bewertung",
                           "--text-col", "Kommentar", "--date-col", "Datum"], capsys)
    assert code == 0
    assert so.splitlines()[1] == "Columns used: date=Datum, rating=Bewertung, text=Kommentar."
    assert list(load_reviews(out)) == [Review(D(2026, 11, 3), 5, "Gut")]


# ---------------------------------------------------------------- AC-14, 37

def test_ac14_determinism(tmp_path):
    p = wjson(tmp_path, [rec(5, "2026-11-03", "a, b"), rec("x"), rec(3, "11/4/2026", "c")])
    assert convert_file(p) == convert_file(p)
    o1, o2 = tmp_path / "1.csv", tmp_path / "2.csv"
    write_reviews_csv(convert_file(p).reviews, o1)
    write_reviews_csv(convert_file(p).reviews, o2)
    assert o1.read_bytes() == o2.read_bytes()


def test_ac14_cli_outputs_byte_identical(tmp_path, capsys):
    p = wjson(tmp_path, [rec(5, "2026-11-03", "a"), rec(4, "2026-11-04", "b")])
    o1, o2 = tmp_path / "1.csv", tmp_path / "2.csv"
    run_cli([p, "--out", o1], capsys)
    run_cli([p, "--out", o2], capsys)
    assert o1.read_bytes() == o2.read_bytes()


def test_ac37_input_unchanged(tmp_path, capsys):
    paths = [wjson(tmp_path, [rec(5), rec("bad")]),
             wtext(tmp_path, "a.csv", "rating,date,text\n5,2026-11-03,x\n"),
             wtext(tmp_path, "a.jsonl", json.dumps(rec(5)) + "\n{oops\n"),
             xlsx(tmp_path, [["rating", "date", "text"], [5, "2026-11-03", "x"]])]
    for p in paths:
        before = p.read_bytes()
        convert_file(p)
        run_cli([p, "--out", tmp_path / (p.name + ".out.csv")], capsys)
        assert p.read_bytes() == before


# ---------------------------------------------------------------- AC-15, 16 file errors

@pytest.mark.parametrize("name", ["x.txt", "x.xls", "x.html", "x", "x.csv.bak"])
def test_ac15_unsupported_extension(tmp_path, name):
    p = wtext(tmp_path, name, "whatever")
    with pytest.raises(InputError, match="Unsupported file type"):
        convert_file(p)


def test_ac15_cli_unsupported(tmp_path, capsys):
    p = wtext(tmp_path, "x.txt", "whatever")
    out = tmp_path / "o.csv"
    code, so, se = run_cli([p, "--out", out], capsys)
    assert code == 2
    assert se.startswith("Error:") and "Unsupported file type" in se
    assert not out.exists()


def test_ac16_missing_input(tmp_path, capsys):
    p = tmp_path / "nope.json"
    with pytest.raises(InputError):
        convert_file(p)
    out = tmp_path / "o.csv"
    code, _, se = run_cli([p, "--out", out], capsys)
    assert code == 2
    assert se.startswith("Error:")
    assert not out.exists()


# ---------------------------------------------------------------- AC-17, 18

def test_ac17_invalid_json(tmp_path):
    p = wtext(tmp_path, "a.json", '{"reviews": [')
    with pytest.raises(InputError, match="Invalid JSON"):
        convert_file(p)


def test_ac17_invalid_xlsx(tmp_path):
    p = wtext(tmp_path, "x.xlsx", "this is not a zip")
    pytest.importorskip("openpyxl")
    with pytest.raises(InputError, match="Invalid Excel file"):
        convert_file(p)


def test_ac18_no_list_found(tmp_path):
    with pytest.raises(InputError, match="No list of reviews found"):
        convert_file(wjson(tmp_path, {"meta": 1, "items": "none"}))
    with pytest.raises(InputError, match="No list of reviews found"):
        convert_file(wjson(tmp_path, 5, name="five.json"))


# ---------------------------------------------------------------- AC-21 rejected ratings

@pytest.mark.parametrize("raw,reason", [
    (None, "missing rating"), ("", "missing rating"), ("  ", "missing rating"),
    (0, "invalid rating"), (6, "invalid rating"), (4.5, "invalid rating"),
    ("4.5", "invalid rating"), (True, "invalid rating"), (False, "invalid rating"),
    ("STAR_RATING_UNSPECIFIED", "invalid rating"), ("great", "invalid rating"),
    ("10/10", "invalid rating"), ("0 stars", "invalid rating"),
    ("6", "invalid rating"), (-1, "invalid rating"), ("6 stars", "invalid rating"),
])
def test_ac21_rejected_ratings(tmp_path, raw, reason):
    p = wjson(tmp_path, [rec(5, text="good"), {"rating": raw, "date": "2026-11-03", "text": "x"}])
    res = convert_file(p)
    assert len(res.reviews) == 1
    assert res.skipped == (SkippedRow(2, reason),)


def test_ac21_missing_rating_key_in_record(tmp_path):
    p = wjson(tmp_path, [rec(5), {"date": "2026-11-03", "text": "x"}])
    res = convert_file(p)
    assert res.skipped == (SkippedRow(2, "missing rating"),)


# ---------------------------------------------------------------- AC-22 rejected dates

@pytest.mark.parametrize("raw,reason", [
    (None, "missing date"), ("", "missing date"),
    ("2 months ago", "invalid date"), ("03.11.2026", "invalid date"),
    ("2026-02-30", "invalid date"), ("13/01/2026", "invalid date"),
    (True, "invalid date"), (5, "invalid date"),
    ("2026-13-01", "invalid date"), ("2026-02-29", "invalid date"),
])
def test_ac22_rejected_dates(tmp_path, raw, reason):
    p = wjson(tmp_path, [rec(5), {"rating": 5, "date": raw, "text": "x"}])
    res = convert_file(p)
    assert len(res.reviews) == 1
    assert res.skipped == (SkippedRow(2, reason),)


def test_ac22_missing_date_key_in_record(tmp_path):
    p = wjson(tmp_path, [rec(5), {"rating": 5, "text": "x"}])
    assert convert_file(p).skipped == (SkippedRow(2, "missing date"),)


def test_ac22_valid_leap_day(tmp_path):
    assert one(tmp_path, date="2024-02-29").reviews[0].date == D(2024, 2, 29)


# ---------------------------------------------------------------- AC-23

def test_ac23_rating_checked_before_date(tmp_path):
    p = wjson(tmp_path, [rec(5), {"rating": 9, "date": "garbage", "text": "x"},
                         {"rating": "", "date": "", "text": "x"}])
    res = convert_file(p)
    assert res.skipped == (SkippedRow(2, "invalid rating"), SkippedRow(3, "missing rating"))


# ---------------------------------------------------------------- AC-24, 26

def test_ac24_all_skipped_convert_file(tmp_path):
    p = wjson(tmp_path, [rec(0), rec(""), rec(5, "bad")])
    res = convert_file(p)
    assert res.reviews == ()
    assert res.skipped == (SkippedRow(1, "invalid rating"), SkippedRow(2, "missing rating"),
                           SkippedRow(3, "invalid date"))


def test_ac24_cli_all_skipped(tmp_path, capsys):
    p = wjson(tmp_path, [rec(0), rec("")])
    out = tmp_path / "o.csv"
    code, so, se = run_cli([p, "--out", out], capsys)
    assert code == 2
    assert se.startswith("Error:")
    assert "No reviews could be converted." in se
    assert not out.exists()


def test_ac24_existing_output_untouched_on_all_skipped(tmp_path, capsys):
    p = wjson(tmp_path, [rec(0)])
    out = tmp_path / "o.csv"
    out.write_bytes(b"precious,bytes\n")
    code, _, _ = run_cli([p, "--out", out], capsys)
    assert code == 2
    assert out.read_bytes() == b"precious,bytes\n"


def test_ac24_existing_output_untouched_on_input_error(tmp_path, capsys):
    p = wtext(tmp_path, "x.txt", "a")
    out = tmp_path / "o.csv"
    out.write_bytes(b"keep")
    code, _, se = run_cli([p, "--out", out], capsys)
    assert code == 2 and se.startswith("Error:")
    assert out.read_bytes() == b"keep"


def test_ac24_cli_bad_args(tmp_path, capsys):
    p = wjson(tmp_path, [rec(5)])
    code, _, se = run_cli([p], capsys)  # missing required --out
    assert code == 2
    assert se != ""
    code, _, _ = run_cli([], capsys)
    assert code == 2


# ---------------------------------------------------------------- AC-25

def test_ac25_empty_inputs(tmp_path):
    with pytest.raises(InputError, match="No reviews found"):
        convert_file(wtext(tmp_path, "e.json", "[]"))
    with pytest.raises(InputError, match="No reviews found"):
        convert_file(wtext(tmp_path, "h.csv", "rating,text,date\n"))
    with pytest.raises(InputError, match="No reviews found"):
        convert_file(wtext(tmp_path, "e.csv", ""))
    with pytest.raises(InputError, match="No reviews found"):
        convert_file(wtext(tmp_path, "e.jsonl", "\n\n"))


def test_ac25_empty_xlsx(tmp_path):
    p = xlsx(tmp_path, [])
    with pytest.raises(InputError, match="No reviews found"):
        convert_file(p)


def test_ac25_empty_list_in_object(tmp_path):
    with pytest.raises(InputError, match="No list of reviews found"):
        convert_file(wjson(tmp_path, {"reviews": []}))


def test_ac25_all_unusable_records_no_reviews_found(tmp_path):
    with pytest.raises(InputError, match="No reviews found"):
        convert_file(wjson(tmp_path, ["x", 3]))
    with pytest.raises(InputError, match="No reviews found"):
        convert_file(wtext(tmp_path, "b.jsonl", "{oops\n[1]\n"))


def test_ac25_cli_no_reviews(tmp_path, capsys):
    p = wtext(tmp_path, "e.json", "[]")
    out = tmp_path / "o.csv"
    code, _, se = run_cli([p, "--out", out], capsys)
    assert code == 2 and "No reviews found" in se and se.startswith("Error:")
    assert not out.exists()


def test_ac26_missing_out_parent(tmp_path, capsys):
    p = wjson(tmp_path, [rec(5)])
    out = tmp_path / "nodir" / "o.csv"
    code, _, se = run_cli([p, "--out", out], capsys)
    assert code == 2
    assert se.startswith("Error:")
    assert not out.exists() and not out.parent.exists()


# ---------------------------------------------------------------- AC-27 boundaries

@pytest.mark.parametrize("raw,ok", [(0, False), (1, True), (5, True), (6, False)])
def test_ac27_rating_bounds(tmp_path, raw, ok):
    p = wjson(tmp_path, [rec(3), rec(raw)])
    res = convert_file(p)
    if ok:
        assert res.reviews[1].rating == raw and res.skipped == ()
    else:
        assert res.skipped == (SkippedRow(2, "invalid rating"),)


@pytest.mark.parametrize("raw,expected", [
    (631152000, D(1990, 1, 1)),
    (631151999, None),
    (99999999999, None),
    (100000000000, None),
    (4133980799, D(2100, 12, 31)),
    (4133980800, None),
    ("631152000", D(1990, 1, 1)),
    ("631151999", None),
    ("4133980799", D(2100, 12, 31)),
    ("4133980800", None),
    ("100000000000", None),
])
def test_ac27_timestamp_bounds(tmp_path, raw, expected):
    p = wjson(tmp_path, [rec(3), rec(5, date=raw)])
    res = convert_file(p)
    if expected is not None:
        assert res.skipped == ()
        assert res.reviews[1].date == expected
    else:
        assert res.skipped == (SkippedRow(2, "invalid date"),)


def test_ac27_millisecond_threshold_just_above(tmp_path):
    # 100000000000 ms is 1973 (rejected); 631152000000 ms is 1990-01-01.
    assert one(tmp_path, date=631152000000).reviews[0].date == D(1990, 1, 1)


# ---------------------------------------------------------------- AC-28

def test_ac28_first_nonempty_all_object_list(tmp_path):
    obj = {"a": [], "b": [1, 2], "c": [{"rating": 5, "date": "2026-11-03", "text": "from c"}],
           "d": [{"rating": 1, "date": "2026-11-03", "text": "from d"}]}
    res = convert_file(wjson(tmp_path, obj))
    assert [r.text for r in res.reviews] == ["from c"]


def test_ac28_no_qualifying_key(tmp_path):
    with pytest.raises(InputError, match="No list of reviews found"):
        convert_file(wjson(tmp_path, {"c": [{"rating": 5}, 7]}))


def test_ac28_document_order_not_alphabetical(tmp_path):
    p = tmp_path / "o.json"
    p.write_text('{"z": [{"rating": 5, "date": "2026-11-03", "text": "z"}], '
                 '"a": [{"rating": 5, "date": "2026-11-03", "text": "a"}]}', encoding="utf-8")
    assert convert_file(p).reviews[0].text == "z"


# ---------------------------------------------------------------- AC-29 alias priority

def test_ac29_rating_over_stars(tmp_path):
    p = wtext(tmp_path, "a.csv", "stars,rating,text,date\n1,5,x,2026-11-03\n")
    res = convert_file(p)
    assert res.rating_col == "rating" and res.reviews[0].rating == 5


def test_ac29_text_over_comment(tmp_path):
    p = wtext(tmp_path, "a.csv", "comment,text,rating,date\nC,T,5,2026-11-03\n")
    res = convert_file(p)
    assert res.text_col == "text" and res.reviews[0].text == "T"


def test_ac29_date_over_createtime(tmp_path):
    p = wtext(tmp_path, "a.csv", "createTime,date,rating,text\n2020-01-01,2026-11-03,5,x\n")
    res = convert_file(p)
    assert res.date_col == "date" and res.reviews[0].date == D(2026, 11, 3)


def test_ac29_same_alias_first_in_column_order(tmp_path):
    p = wtext(tmp_path, "a.csv", "Rating,rating,text,date\n4,2,x,2026-11-03\n")
    res = convert_file(p)
    assert res.rating_col == "Rating" and res.reviews[0].rating == 4


def test_ac29_normalization_variants(tmp_path):
    for col in ("Review Text", "review_text", "reviewText"):
        p = wtext(tmp_path, "n.csv", f"rating,{col},date\n5,hi,2026-11-03\n")
        assert convert_file(p).text_col == col


# ---------------------------------------------------------------- AC-30, 31 row numbers

def test_ac30_non_object_elements_counted(tmp_path):
    p = wjson(tmp_path, [rec(5), "x", 3, rec("")])
    res = convert_file(p)
    assert len(res.reviews) == 1
    assert res.skipped == (SkippedRow(2, "not an object"), SkippedRow(3, "not an object"),
                           SkippedRow(4, "missing rating"))


def test_ac31_csv_empty_row_not_counted(tmp_path):
    p = wtext(tmp_path, "a.csv", "rating,date,text\n5,2026-11-03,a\n\n,2026-11-04,b\n5,bad,c\n")
    res = convert_file(p)
    assert len(res.reviews) == 1
    assert res.skipped == (SkippedRow(2, "missing rating"), SkippedRow(3, "invalid date"))


def test_ac31_excel_empty_row_not_counted(tmp_path):
    p = xlsx(tmp_path, [["rating", "date", "text"], [5, "2026-11-03", "a"], [None, None, None],
                        [None, "2026-11-04", "b"], [5, "bad", "c"]])
    res = convert_file(p)
    assert len(res.reviews) == 1
    assert res.skipped == (SkippedRow(2, "missing rating"), SkippedRow(3, "invalid date"))


def test_ac31_excel_leading_empty_rows_before_header(tmp_path):
    p = xlsx(tmp_path, [[None, None, None], ["rating", "date", "text"], [5, "2026-11-03", "a"],
                        [0, "2026-11-04", "b"]])
    res = convert_file(p)
    assert res.columns == ("rating", "date", "text")
    assert res.skipped == (SkippedRow(2, "invalid rating"),)


def test_ac31_jsonl_blank_line_not_counted(tmp_path):
    lines = [json.dumps(rec(5)), "", "", json.dumps(rec("")), "", "{oops"]
    res = convert_file(wtext(tmp_path, "a.jsonl", "\n".join(lines)))
    assert res.skipped == (SkippedRow(2, "missing rating"), SkippedRow(3, "invalid JSON"))


# ---------------------------------------------------------------- AC-32 skip cap

def _skip_file(tmp_path, n):
    recs = [rec(5)] + [rec("") for _ in range(n)]
    return wjson(tmp_path, recs)


@pytest.mark.parametrize("n,extra", [(19, None), (20, None), (21, 1), (25, 5)])
def test_ac32_skip_listing_cap(tmp_path, capsys, n, extra):
    p = _skip_file(tmp_path, n)
    out = tmp_path / "o.csv"
    code, so, _ = run_cli([p, "--out", out], capsys)
    assert code == 0
    lines = so.splitlines()
    assert lines[2] == f"Skipped {n} rows:"
    shown = min(n, 20)
    assert lines[3:3 + shown] == [f"  row {r}: missing rating" for r in range(2, 2 + shown)]
    if extra is None:
        assert len(lines) == 3 + shown
        assert "... and" not in so
    else:
        assert lines[3 + shown:] == [f"  ... and {extra} more"]


# ---------------------------------------------------------------- AC-33 delimiters

def test_ac33_tie_comma(tmp_path):
    p = wtext(tmp_path, "t.csv", "date,rating;text\n2026-11-03,5;x\n")
    with pytest.raises(InputError) as e:
        convert_file(p)
    assert "Columns found: date, rating;text" in str(e.value)


def test_ac33_tie_comma_two_each(tmp_path):
    p = wtext(tmp_path, "t.csv", "date,rating,text;x;y\n2026-11-03,5,hi,z\n")
    res = convert_file(p, text_col="text;x;y")
    assert res.columns == ("date", "rating", "text;x;y")


def test_ac33_tab_beats_comma(tmp_path):
    p = wtext(tmp_path, "t.csv", "date\trating\ttext,extra\n2026-11-03\t5\thi, there\n")
    res = convert_file(p, text_col="text,extra")
    assert res.columns == ("date", "rating", "text,extra")
    assert res.reviews == (Review(D(2026, 11, 3), 5, "hi, there"),)


def test_ac33_tab_only(tmp_path):
    p = wtext(tmp_path, "t.csv", "date\trating\ttext\n2026-11-03\t5\thi\n")
    assert convert_file(p).reviews == (Review(D(2026, 11, 3), 5, "hi"),)


def test_ac33_semicolon_beats_comma(tmp_path):
    p = wtext(tmp_path, "t.csv", "date;rating;text,x\n2026-11-03;5;hi\n")
    assert convert_file(p, text_col="text,x").reviews[0].text == "hi"


def test_ac33_quoting(tmp_path):
    p = wtext(tmp_path, "q.csv", 'rating,date,text\n5,2026-11-03,"a, ""b""\nc"\n')
    assert convert_file(p).reviews[0].text == 'a, "b"\nc'


# ---------------------------------------------------------------- AC-34 duplicate headers

def test_ac34_duplicate_csv_headers(tmp_path):
    p = wtext(tmp_path, "d.csv", "rating,text,date,text\n5,first,2026-11-03,second\n")
    res = convert_file(p)
    assert res.reviews[0].text == "first"
    assert res.columns == ("rating", "text", "date")


def test_ac34_duplicate_excel_headers(tmp_path):
    p = xlsx(tmp_path, [["rating", "text", "date", "text", "rating"],
                        [5, "first", "2026-11-03", "second", 1]])
    res = convert_file(p)
    assert res.reviews == (Review(D(2026, 11, 3), 5, "first"),)


def test_ac34_excel_empty_header_column_ignored_and_stripped(tmp_path):
    p = xlsx(tmp_path, [[" rating ", None, "text", "date"], [5, "junk", "t", "2026-11-03"]])
    res = convert_file(p)
    assert res.columns == ("rating", "text", "date")
    assert res.rating_col == "rating"


def test_ac34_csv_header_stripped(tmp_path):
    p = wtext(tmp_path, "s.csv", " rating , text ,date\n5,t,2026-11-03\n")
    assert convert_file(p).columns == ("rating", "text", "date")


# ---------------------------------------------------------------- AC-35 Excel values

def test_ac35_excel_numeric_text_and_mixed_dates(tmp_path):
    p = xlsx(tmp_path, [["Date", "Rating", "Text"],
                        [dt.datetime(2026, 11, 3, 9, 0), 5.0, "a"],
                        ["2026-11-04", "4", "b"],
                        [dt.datetime(2026, 11, 5), 3, 12345]])
    res = convert_file(p)
    assert res.skipped == ()
    assert res.reviews == (Review(D(2026, 11, 3), 5, "a"), Review(D(2026, 11, 4), 4, "b"),
                           Review(D(2026, 11, 5), 3, "12345"))


# ---------------------------------------------------------------- AC-36 long/unicode text

def test_ac36_long_and_unicode_text(tmp_path):
    long = ("abcdefghij" * 1000)
    emoji = "Great \U0001F35C\U0001F60D 맛있어요 \u2603"
    p = wjson(tmp_path, [rec(5, text=long), rec(4, text=emoji)])
    res = convert_file(p)
    assert res.reviews[0].text == long and len(long) == 10000
    assert res.reviews[1].text == emoji
    out = tmp_path / "o.csv"
    write_reviews_csv(res.reviews, out)
    assert list(load_reviews(out)) == list(res.reviews)


def test_ac36_cli_unicode_end_to_end(tmp_path, capsys):
    emoji = "맛있어요 \U0001F35C"
    p = wjson(tmp_path, [rec(5, text=emoji)])
    out = tmp_path / "o.csv"
    assert run_cli([p, "--out", out], capsys)[0] == 0
    assert list(load_reviews(out)) == [Review(D(2026, 11, 3), 5, emoji)]
