import datetime as dt
import pathlib

import pytest

from review_insights import InputError, Review, load_reviews

H = "date,rating,text\n"


def test_ac1_basic_load(write_csv):
    p = write_csv(H + '2026-11-02,5,"Great pho, friendly staff"\n2026-11-05,2,Waited 45 minutes\n')
    assert load_reviews(p) == [
        Review(dt.date(2026, 11, 2), 5, "Great pho, friendly staff"),
        Review(dt.date(2026, 11, 5), 2, "Waited 45 minutes"),
    ]


def test_contract_accepts_str_and_pathlike_and_returns_list(write_csv):
    p = write_csv(H + "2026-11-02,5,ok\n")
    a = load_reviews(str(p))
    b = load_reviews(pathlib.Path(p))
    assert isinstance(a, list) and a == b
    assert type(a[0].date) is dt.date and type(a[0].rating) is int


def test_contract_file_order_preserved(write_csv):
    p = write_csv(H + "2026-11-05,1,b\n2026-11-02,5,a\n2026-11-09,3,c\n")
    assert [r.text for r in load_reviews(p)] == ["b", "a", "c"]


def test_ac2_column_order_and_extra_column(write_csv):
    p = write_csv("text,extra,rating,date\nhello,zzz,4,2026-11-03\n")
    assert load_reviews(p) == [Review(dt.date(2026, 11, 3), 4, "hello")]


def test_contract_header_whitespace_stripped(write_csv):
    p = write_csv(" date , rating ,text \n2026-11-03,4,hi\n")
    assert load_reviews(p) == [Review(dt.date(2026, 11, 3), 4, "hi")]


@pytest.mark.parametrize("header", ["Date,rating,text", "date,Rating,text", "date,rating,TEXT"])
def test_contract_header_case_sensitive(write_csv, header):
    p = write_csv(header + "\n2026-11-03,4,hi\n")
    with pytest.raises(InputError):
        load_reviews(p)


def test_ac18_nonexistent_path(tmp_path):
    with pytest.raises(InputError):
        load_reviews(tmp_path / "nope.csv")


def test_contract_directory_unreadable(tmp_path):
    with pytest.raises(InputError):
        load_reviews(tmp_path)


@pytest.mark.parametrize("header", ["date,text", "date,rating", "rating,text"])
def test_ac19_missing_required_column(write_csv, header):
    p = write_csv(header + "\n")
    with pytest.raises(InputError):
        load_reviews(p)


def test_ac19_missing_rating_column_with_rows(write_csv):
    p = write_csv("date,text\n2026-11-03,hi\n")
    with pytest.raises(InputError):
        load_reviews(p)


@pytest.mark.parametrize("bad", ["0", "6", "4.0", "abc", "", "-1", "10"])
def test_ac20_invalid_rating_reports_row(write_csv, bad):
    p = write_csv(H + "2026-11-01,5,a\n2026-11-02,4,b\n" + f"2026-11-03,{bad},c\n")
    with pytest.raises(InputError) as e:
        load_reviews(p)
    assert "row 3" in str(e.value)


def test_ac20_invalid_rating_first_row(write_csv):
    p = write_csv(H + "2026-11-01,9,a\n2026-11-02,4,b\n")
    with pytest.raises(InputError) as e:
        load_reviews(p)
    assert "row 1" in str(e.value)


@pytest.mark.parametrize("good,val", [("1", 1), ("5", 5), ("3", 3)])
def test_ac20_boundary_ratings_valid(write_csv, good, val):
    p = write_csv(H + f"2026-11-03,{good},c\n")
    assert load_reviews(p)[0].rating == val


@pytest.mark.parametrize("bad", ["2026-13-01", "11/05/2026", "2026-02-30", "", "2026-11-5", "tomorrow", "20261105", "2026-W45-3"])
def test_ac21_invalid_date_reports_row(write_csv, bad):
    p = write_csv(H + "2026-11-01,5,a\n" + f"{bad},4,b\n")
    with pytest.raises(InputError) as e:
        load_reviews(p)
    assert "row 2" in str(e.value)


def test_contract_fails_on_first_bad_row(write_csv):
    p = write_csv(H + "2026-11-01,5,a\n2026-11-02,0,b\nbad,9,c\n")
    with pytest.raises(InputError) as e:
        load_reviews(p)
    msg = str(e.value)
    assert "row 2" in msg and "row 3" not in msg


def test_contract_row_number_counts_records_not_lines(write_csv):
    p = write_csv(H + '2026-11-01,5,"line1\nline2\nline3"\n2026-11-02,0,b\n')
    with pytest.raises(InputError) as e:
        load_reviews(p)
    assert "row 2" in str(e.value)


def test_ac22_empty_file(tmp_path):
    p = tmp_path / "empty.csv"
    p.write_bytes(b"")
    with pytest.raises(InputError):
        load_reviews(p)


def test_ac32_header_only(write_csv):
    assert load_reviews(write_csv(H)) == []
    assert load_reviews(write_csv("date,rating,text", name="b.csv")) == []


def test_ac35_rating_and_text_whitespace(write_csv):
    p = write_csv(H + '2026-11-03, 4 ,"  spaced out \n"\n')
    assert load_reviews(p) == [Review(dt.date(2026, 11, 3), 4, "spaced out")]


def test_contract_empty_text_allowed(write_csv):
    p = write_csv(H + "2026-11-03,4,\n2026-11-04,3,   \n")
    assert [r.text for r in load_reviews(p)] == ["", ""]


def test_ac36_bom_quotes_newlines_unicode(write_csv):
    content = "\ufeff" + H + '2026-11-03,5,"Phở rất ngon 🍜"\n2026-11-04,2,"a, b\nsecond ""line"""\n'
    got = load_reviews(write_csv(content))
    assert got[0] == Review(dt.date(2026, 11, 3), 5, "Phở rất ngon 🍜")
    assert got[1] == Review(dt.date(2026, 11, 4), 2, 'a, b\nsecond "line"')


def test_contract_read_only(write_csv):
    p = write_csv(H + "2026-11-03,4,hi\n")
    before = p.read_bytes()
    load_reviews(p)
    assert p.read_bytes() == before
