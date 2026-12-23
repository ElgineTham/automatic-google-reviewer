import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

import pytest

from review_insights import ExtractionError, main
from helpers import FakeExtractor, M, by_id, categories, parse_html, report_data

H = "date,rating,text\n"
NOKEY = "Error: No API key found. Set the ANTHROPIC_API_KEY environment variable."
SRC_DIR = Path(__file__).resolve().parent.parent / "src"

GOOD = H + ('2026-11-02,5,"Great pho, friendly staff"\n'
            '2026-11-05,2,Waited 45 minutes\n')


def fake():
    return FakeExtractor({"Great pho, friendly staff": [M("Food", "praise", "Great pho")],
                          "Waited 45 minutes": [M("Wait time", "complaint", "Waited 45 minutes")]})


def txt(root, id_):
    return by_id(root, id_).text().strip()


def test_ac16_success(write_csv, tmp_path, capsys):
    csv = write_csv(GOOD)
    out = tmp_path / "out.html"
    rc = main([str(csv), "--out", str(out), "--end-date", "2026-11-30", "--name", "Pho Corner"],
              extractor=fake())
    cap = capsys.readouterr()
    assert rc == 0
    assert cap.out.strip() == f"Report written to {out}"
    html = out.read_bytes().decode("utf-8")
    root = parse_html(html)
    assert txt(root, "restaurant-name") == "Pho Corner"
    assert txt(root, "count-total") == "2"
    assert txt(root, "count-positive") == "1" and txt(root, "count-negative") == "1"
    assert txt(root, "avg-rating") == "3.50"
    period = by_id(root, "period")
    assert " ".join(period.text().split()) == "November 1, 2026 to November 30, 2026"
    assert [n.attrs.get("datetime") for n in period.walk() if n.tag == "time"] == ["2026-11-01", "2026-11-30"]
    cats = categories(root)
    assert [(c.attrs["data-kind"], c.attrs["data-category"]) for c in cats] == [
        ("praise", "Food"), ("complaint", "Wait time")]


def test_ac16_overwrites_existing_output(write_csv, tmp_path):
    out = tmp_path / "out.html"
    out.write_text("OLD")
    assert main([str(write_csv(GOOD)), "--out", str(out), "--end-date", "2026-11-30"],
                extractor=fake()) == 0
    assert out.read_text(encoding="utf-8").lstrip()[:9].lower() == "<!doctype"


def test_contract_defaults_out_name_days(write_csv, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    today = dt.date.today()
    csv = write_csv(H + f"{today},5,a\n{today - dt.timedelta(days=29)},4,b\n"
                    f"{today - dt.timedelta(days=30)},3,c\n")
    assert main([str(csv)], extractor=FakeExtractor()) == 0
    out = tmp_path / "report.html"
    assert out.exists()
    assert capsys.readouterr().out.strip() == "Report written to report.html"
    root = parse_html(out.read_text(encoding="utf-8"))
    assert txt(root, "restaurant-name") == "Restaurant"
    assert txt(root, "count-total") == "2"
    times = [n for n in by_id(root, "period").walk() if n.tag == "time"]
    assert [n.attrs.get("datetime") for n in times] == [str(today - dt.timedelta(days=29)), str(today)]


def test_contract_days_option(write_csv, tmp_path):
    csv = write_csv(H + "2026-11-30,5,a\n2026-11-29,4,b\n2026-11-28,3,c\n")
    out = tmp_path / "o.html"
    assert main([str(csv), "--out", str(out), "--end-date", "2026-11-30", "--days", "2"],
                extractor=FakeExtractor()) == 0
    assert txt(parse_html(out.read_text()), "count-total") == "2"


def test_contract_model_option_accepted(write_csv, tmp_path):
    out = tmp_path / "o.html"
    assert main([str(write_csv(GOOD)), "--out", str(out), "--end-date", "2026-11-30",
                 "--model", "claude-x"], extractor=fake()) == 0


def test_ac36_unicode_end_to_end(write_csv, tmp_path):
    q = "Phở rất ngon 🍜"
    csv = write_csv("\ufeff" + H + f'2026-11-03,5,"{q}, yes"\n')
    ex = FakeExtractor(default=[M("Food", "praise", q)])
    out = tmp_path / "o.html"
    assert main([str(csv), "--out", str(out), "--end-date", "2026-11-30"], extractor=ex) == 0
    html = out.read_bytes().decode("utf-8")
    assert [g["quote"] for g in report_data(html)["guests"]] == [q]
    assert [r["text"] for r in report_data(html)["reviews"]] == [f"{q}, yes"]
    assert ex.calls == [f"{q}, yes"]


def test_ac32_header_only_end_to_end(write_csv, tmp_path):
    ex = FakeExtractor()
    out = tmp_path / "o.html"
    assert main([str(write_csv(H)), "--out", str(out), "--end-date", "2026-11-30"],
                extractor=ex) == 0
    root = parse_html(out.read_text(encoding="utf-8"))
    assert by_id(root, "empty-message") is not None and txt(root, "avg-rating") == "N/A"
    assert ex.calls == []


def test_contract_extractor_none_with_key_builds_claude_extractor(write_csv, tmp_path, monkeypatch):
    # Header-only CSV => no extract() calls => no network.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    out = tmp_path / "o.html"
    assert main([str(write_csv(H)), "--out", str(out), "--end-date", "2026-11-30"]) == 0
    assert out.exists()


def test_ac26_no_key(write_csv, tmp_path, capsys):
    out = tmp_path / "o.html"
    rc = main([str(write_csv(GOOD)), "--out", str(out)])
    cap = capsys.readouterr()
    assert rc == 3
    assert cap.err.strip() == NOKEY
    assert not out.exists()


@pytest.mark.parametrize("val", ["", "   "])
def test_ac26_blank_key(write_csv, tmp_path, capsys, monkeypatch, val):
    monkeypatch.setenv("ANTHROPIC_API_KEY", val)
    out = tmp_path / "o.html"
    assert main([str(write_csv(GOOD)), "--out", str(out)]) == 3
    assert capsys.readouterr().err.strip() == NOKEY
    assert not out.exists()


def test_ac26_key_checked_before_csv(tmp_path, capsys):
    out = tmp_path / "o.html"
    rc = main([str(tmp_path / "missing.csv"), "--out", str(out)])
    assert rc == 3
    assert capsys.readouterr().err.strip() == NOKEY
    assert not out.exists()


def test_ac26_existing_output_untouched(write_csv, tmp_path):
    out = tmp_path / "o.html"
    out.write_text("KEEP")
    assert main([str(write_csv(GOOD)), "--out", str(out)]) == 3
    assert out.read_text() == "KEEP"


@pytest.mark.parametrize("row", ["2026-11-02,0,x", "2026-11-02,abc,x", "bad-date,5,x"])
def test_ac27_invalid_csv_row(write_csv, tmp_path, capsys, row):
    out = tmp_path / "o.html"
    ex = fake()
    rc = main([str(write_csv(H + "2026-11-01,5,ok\n" + row + "\n")), "--out", str(out),
               "--end-date", "2026-11-30"], extractor=ex)
    cap = capsys.readouterr()
    assert rc == 2
    assert cap.err.startswith("Error:") and "row 2" in cap.err
    assert not out.exists()
    assert ex.calls == []


def test_ac27_missing_csv_file(tmp_path, capsys):
    out = tmp_path / "o.html"
    assert main([str(tmp_path / "nope.csv"), "--out", str(out)], extractor=fake()) == 2
    assert capsys.readouterr().err.startswith("Error:")
    assert not out.exists()


def test_ac27_missing_column_and_empty_file(write_csv, tmp_path):
    out = tmp_path / "o.html"
    assert main([str(write_csv("date,text\n2026-11-01,x\n")), "--out", str(out)],
                extractor=fake()) == 2
    empty = tmp_path / "empty.csv"
    empty.write_bytes(b"")
    assert main([str(empty), "--out", str(out)], extractor=fake()) == 2
    assert not out.exists()


def test_ac28_extraction_error(write_csv, tmp_path, capsys):
    out = tmp_path / "o.html"
    ex = FakeExtractor(raises=ExtractionError("llm exploded"))
    rc = main([str(write_csv(GOOD)), "--out", str(out), "--end-date", "2026-11-30"],
              extractor=ex)
    cap = capsys.readouterr()
    assert rc == 4
    assert cap.err.startswith("Error:") and "llm exploded" in cap.err
    assert not out.exists()


def test_ac28_existing_output_unchanged(write_csv, tmp_path):
    out = tmp_path / "o.html"
    out.write_bytes(b"ORIGINAL CONTENT")
    ex = FakeExtractor(raises=ExtractionError("x"))
    assert main([str(write_csv(GOOD)), "--out", str(out), "--end-date", "2026-11-30"],
                extractor=ex) == 4
    assert out.read_bytes() == b"ORIGINAL CONTENT"


def test_ac29_missing_csv_arg_no_systemexit(capsys):
    assert main([], extractor=fake()) == 2
    assert "Error:" in capsys.readouterr().err


def test_ac29_missing_csv_arg_without_key_is_2_not_3():
    assert main([]) == 2


def test_ac29_bad_end_date(write_csv, tmp_path, capsys):
    out = tmp_path / "o.html"
    rc = main([str(write_csv(GOOD)), "--end-date", "30-11-2026", "--out", str(out)],
              extractor=fake())
    assert rc == 2
    assert "Error:" in capsys.readouterr().err
    assert not out.exists()


def test_ac29_bad_end_date_before_key_check(write_csv):
    assert main([str(write_csv(GOOD)), "--end-date", "30-11-2026"]) == 2


@pytest.mark.parametrize("days", ["0", "3651", "-1", "abc", "2.5"])
def test_ac29_bad_days(write_csv, tmp_path, days):
    out = tmp_path / "o.html"
    rc = main([str(write_csv(GOOD)), "--days", days, "--out", str(out),
               "--end-date", "2026-11-30"], extractor=fake())
    assert rc == 2
    assert not out.exists()


def test_ac29_unknown_option(write_csv):
    assert main([str(write_csv(GOOD)), "--bogus"], extractor=fake()) == 2


def _run_module(args, cwd):
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    env["PYTHONPATH"] = str(SRC_DIR)
    return subprocess.run([sys.executable, "-m", "review_insights", *args],
                          capture_output=True, text=True, env=env, cwd=cwd, timeout=60)


def test_contract_module_entrypoint_exit_codes(write_csv, tmp_path):
    assert _run_module([], tmp_path).returncode == 2
    csv = write_csv(GOOD)
    r = _run_module([str(csv)], tmp_path)
    assert r.returncode == 3
    assert r.stderr.strip() == NOKEY
    assert not (tmp_path / "report.html").exists()
