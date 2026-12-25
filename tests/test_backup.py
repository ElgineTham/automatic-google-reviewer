"""Docker deployment spec: `review_insights.web.backup` (AC-8, 9, 10, 17, 18, 19, 26, 27, 28, 29, 32)."""
import calendar
import importlib
import inspect
import io
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

MOD = "review_insights.web.backup"
NAME = re.compile(r"app-\d{8}-\d{6}\.db")
T0 = calendar.timegm((2026, 12, 20, 23, 30, 5))
T0_NAME = "app-20261220-233005.db"


class _Backup:
    """Imports on first use, so a missing module fails each test instead of breaking collection."""

    def __getattr__(self, name):
        return getattr(importlib.import_module(MOD), name)


backup = _Backup()


# ------------------------------------------------------------------ helpers
def stamp(t):
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime(t))


def bname(t):
    return f"app-{stamp(t)}.db"


def make_db(path, tag="one", rows=20):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT);"
        "CREATE TABLE reports (id INTEGER PRIMARY KEY, owner INTEGER, html TEXT, raw BLOB);"
        "CREATE INDEX reports_owner ON reports(owner);"
        "CREATE TABLE empty_table (x);")
    for i in range(rows):
        conn.execute("INSERT INTO users VALUES (?, ?)", (i + 1, f"{tag}{i}@example.com"))
        conn.execute("INSERT INTO reports VALUES (?, ?, ?, ?)",
                     (i + 1, i + 1, f"<p>{tag} 장안 {i}</p>" * 50, bytes([i % 256]) * 20))
    conn.commit()
    conn.close()
    return path


def dump(path):
    conn = sqlite3.connect(path)
    try:
        schema = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
        return schema, {n: sorted(map(repr, conn.execute(f'SELECT * FROM "{n}"')))
                        for t, n, _ in schema if t == "table"}
    finally:
        conn.close()


def integrity(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA integrity_check").fetchall()
    finally:
        conn.close()


def check_damaged(path):
    """Opens as a database and has `users`, but fails PRAGMA integrity_check."""
    make_db(path, "bad")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE c (x INTEGER CHECK (x > 0))")
    conn.execute("PRAGMA ignore_check_constraints = ON")
    conn.execute("INSERT INTO c VALUES (-1)")
    conn.commit()
    conn.close()
    assert integrity(path) != [("ok",)]
    return path


def page_damaged(path):
    make_db(path, "bad", rows=200)
    data = bytearray(path.read_bytes())
    size = int.from_bytes(data[16:18], "big")
    for off in range(size * 2, len(data), size * 2):
        data[off:off + size] = b"\xa5" * size
    path.write_bytes(bytes(data))
    return path


def text_file(path):
    path.write_text("this is not a database\n" * 100)
    return path


def listing(d):
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def snapshot(d):
    return {p.name: (p.read_bytes() if p.is_file() else None) for p in d.iterdir()}


def fake_backups(d, times):
    d.mkdir(parents=True, exist_ok=True)
    names = []
    for t in times:
        make_db(d / bname(t), "old", rows=1)
        names.append(bname(t))
    return names


def cli(*argv):
    """(exit code, stdout, stderr) from main()."""
    out, errs = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(errs):
        try:
            code = backup.main([str(a) for a in argv])
        except SystemExit as e:
            code = e.code
    return code, out.getvalue(), errs.getvalue()


def child_env():
    """The child process imports the package from the same places as this one (see conftest.py)."""
    return dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))


def sub(*argv):
    return subprocess.run([sys.executable, "-m", MOD, *map(str, argv)], env=child_env(),
                          capture_output=True, text=True, timeout=60)


def one_plain_line(err_text):
    lines = [ln for ln in err_text.splitlines() if ln.strip()]
    assert len(lines) == 1, err_text
    assert "Traceback" not in err_text


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path / "data" / "app.db")


@pytest.fixture
def out(tmp_path):
    return tmp_path / "backups"


# ================================================================ contract
def test_contract_signatures():
    P = inspect.Parameter
    for func, positional, keywords in [
        (backup.make_backup, ["db", "directory"], {"keep": 14, "now": None}),
        (backup.backup_due, ["directory"], {"every_hours": 24, "now": None}),
        (backup.restore_backup, ["file", "db"], {"now": None}),
    ]:
        params = inspect.signature(func).parameters
        assert [n for n, p in params.items() if p.kind is P.POSITIONAL_OR_KEYWORD] == positional
        assert {n: p.default for n, p in params.items() if p.kind is P.KEYWORD_ONLY} == keywords
    assert inspect.signature(backup.main).parameters["argv"].default is None
    assert issubclass(backup.BackupError, Exception)


# ================================================================ AC-8: once
def test_ac8_make_backup_copies_every_row_of_every_table(db, out):
    before = db.read_bytes()
    path = backup.make_backup(db, out, now=T0)
    assert isinstance(path, Path)
    assert path == out / T0_NAME
    assert listing(out) == [T0_NAME]
    assert dump(path) == dump(db)
    assert integrity(path) == [("ok",)]
    assert db.read_bytes() == before


def test_ac8_accepts_string_paths(db, out):
    path = backup.make_backup(str(db), str(out), now=T0)
    assert isinstance(path, Path) and dump(path) == dump(db)


def test_ac8_name_is_utc_whatever_the_local_zone(db, out, monkeypatch):
    monkeypatch.setenv("TZ", "Pacific/Kiritimati")
    time.tzset()
    try:
        assert backup.make_backup(db, out, now=T0).name == T0_NAME
    finally:
        monkeypatch.undo()
        time.tzset()


def test_ac8_default_time_is_now(db, out):
    before = stamp(time.time())
    path = backup.make_backup(db, out)
    assert NAME.fullmatch(path.name)
    assert before <= path.name[4:-3] <= stamp(time.time())


def test_ac8_once_prints_the_path_and_exits_0(db, tmp_path):
    dest = tmp_path / "not" / "yet" / "there"
    code, stdout, stderr = cli("once", "--db", db, "--to", dest)
    assert code == 0, stderr
    (name,) = listing(dest)
    assert NAME.fullmatch(name)
    assert stdout == f"{dest / name}\n"
    assert dump(dest / name) == dump(db)


def test_ac32_command_line_works_with_spaces_in_paths(tmp_path):
    db = make_db(tmp_path / "my data" / "app.db")
    dest = tmp_path / "My Cloud Folder" / "restaurant backups"
    r = sub("once", "--db", db, "--to", dest)
    assert r.returncode == 0, r.stderr
    (name,) = listing(dest)
    assert r.stdout == f"{dest / name}\n"
    r = sub("restore", dest / name, "--db", db)
    assert r.returncode == 0, r.stderr


def test_contract_written_under_temporary_name_then_renamed(db, out, monkeypatch):
    moves = []
    for fn in ("rename", "replace"):
        real = getattr(os, fn)

        def spy(src, dst, *a, _real=real, **k):
            moves.append((Path(src), Path(dst), Path(dst).exists()))
            return _real(src, dst, *a, **k)

        monkeypatch.setattr(os, fn, spy)
    path = backup.make_backup(db, out, now=T0)
    final = [(s, d, existed) for s, d, existed in moves if d == path]
    assert len(final) == 1, moves
    src, _, existed = final[0]
    assert src.parent == out and not NAME.fullmatch(src.name) and not existed


@pytest.mark.parametrize("mode", ["delete", "wal"])
def test_ac28_backups_during_constant_writes_pass_integrity_check(tmp_path, out, mode):
    db = make_db(tmp_path / "app.db", rows=300)
    conn = sqlite3.connect(db)
    conn.execute(f"PRAGMA journal_mode={mode}")
    conn.executescript("CREATE TABLE a (x); CREATE TABLE b (x);")
    conn.close()
    stop, commits, errors = threading.Event(), [], []

    def write():
        w = sqlite3.connect(db, timeout=30)
        try:
            while not stop.is_set():
                with w:
                    w.execute("INSERT INTO a VALUES (?)", ("y" * 500,))
                    w.execute("INSERT INTO b VALUES (?)", ("y" * 500,))
                commits.append(1)
                stop.wait(0.001)
        except Exception as e:  # reported by the main thread
            errors.append(e)
        finally:
            w.close()

    t = threading.Thread(target=write, daemon=True)
    t.start()
    try:
        deadline = time.monotonic() + 20
        while not commits and time.monotonic() < deadline:
            time.sleep(0.01)
        start = len(commits)
        paths = [backup.make_backup(db, out, keep=100, now=T0 + i) for i in range(8)]
        during = len(commits) - start
    finally:
        stop.set()
        t.join(60)
    assert not errors, errors
    assert during > 0, "the writer never wrote during the backups"
    assert len(set(paths)) == 8
    for p in paths:
        assert integrity(p) == [("ok",)]
        c = sqlite3.connect(p)
        # both inserts are in one transaction, so a consistent copy has equal counts
        assert c.execute("SELECT (SELECT COUNT(*) FROM a) = (SELECT COUNT(*) FROM b)").fetchone()[0]
        c.close()


# ================================================================ AC-18: failures
@pytest.mark.parametrize("kind", ["missing", "text", "check", "pages", "directory", "unreadable"])
def test_ac18_failed_backup_leaves_nothing_and_deletes_nothing(tmp_path, out, kind):
    db = tmp_path / "src" / "app.db"
    db.parent.mkdir()
    if kind == "text":
        text_file(db)
    elif kind == "check":
        check_damaged(db)
    elif kind == "pages":
        page_damaged(db)
    elif kind == "directory":
        db.mkdir()
    elif kind == "unreadable":
        if os.geteuid() == 0:
            pytest.skip("root can read anything")
        make_db(db)
        db.chmod(0)
    fake_backups(out, [T0 - 7200, T0 - 3600, T0 - 60])
    (out / "notes.txt").write_text("keep me")
    before = snapshot(out)
    try:
        with pytest.raises(backup.BackupError):
            backup.make_backup(db, out, keep=1, now=T0)
        assert snapshot(out) == before
        code, stdout, stderr = cli("once", "--db", db, "--to", out, "--keep", "1")
        assert code == 2
        assert stdout == ""
        one_plain_line(stderr)
        assert snapshot(out) == before
    finally:
        if kind == "unreadable":
            db.chmod(0o600)
    if kind == "missing":
        assert not db.exists()


def test_ac18_once_with_missing_database_as_a_command(tmp_path):
    db, dest = tmp_path / "nope.db", tmp_path / "dest"
    r = sub("once", "--db", db, "--to", dest)
    assert r.returncode == 2
    assert r.stdout == ""
    one_plain_line(r.stderr)
    assert not db.exists()
    assert listing(dest) == []


# ================================================================ AC-26 / AC-27: cleanup and age
BYSTANDERS = ["notes.txt", "app-old.db", "app-20260101-000000.db.copy", "xapp-20260101-000000.db",
              "app-20260101-000000.db-journal", "app-2026011-000000.db",
              "app.db.before-restore-20260101-000000"]


def bystanders(out):
    out.mkdir(parents=True, exist_ok=True)
    for n in BYSTANDERS:
        (out / n).write_text(n)
    (out / "sub").mkdir()
    (out / "sub" / bname(T0 - 10**7)).write_text("nested")


def assert_bystanders(out):
    for n in BYSTANDERS:
        assert (out / n).read_text() == n, n
    assert (out / "sub" / bname(T0 - 10**7)).read_text() == "nested"


def test_ac26_keep_14_leaves_the_14_newest_and_touches_nothing_else(db, out):
    names = fake_backups(out, [T0 - 86400 * i for i in range(14, 0, -1)])  # oldest first
    bystanders(out)
    for i, n in enumerate(names):  # file times contradict the names; only names count
        os.utime(out / n, (T0 - i * 100, T0 - i * 100))
    new = backup.make_backup(db, out, keep=14, now=T0)
    kept = sorted(n for n in listing(out) if NAME.fullmatch(n) and (out / n).is_file())
    assert kept == sorted(names[1:] + [new.name])
    assert_bystanders(out)


def test_ac26_default_keep_is_14(db, out):
    names = fake_backups(out, [T0 - 86400 * i for i in range(20, 0, -1)])
    new = backup.make_backup(db, out, now=T0)
    assert listing(out) == sorted(names[-13:] + [new.name])


def test_ac26_cli_default_keep_is_14(db, out):
    names = fake_backups(out, [calendar.timegm((2020, 1, d, 0, 0, 0)) for d in range(1, 17)])
    code, stdout, stderr = cli("once", "--db", db, "--to", out)
    assert code == 0, stderr
    assert listing(out) == sorted(names[-13:] + [Path(stdout.strip()).name])


def test_ac26_fewer_than_keep_deletes_nothing(db, out):
    names = fake_backups(out, [T0 - 7200, T0 - 3600])
    backup.make_backup(db, out, keep=3, now=T0)
    assert listing(out) == sorted(names + [T0_NAME])


def test_ac27_keep_1_leaves_only_the_new_backup(db, out):
    fake_backups(out, [T0 - 7200, T0 - 3600, T0 - 1])
    bystanders(out)
    code, stdout, stderr = cli("once", "--db", db, "--to", out, "--keep", "1")
    assert code == 0, stderr
    left = [n for n in listing(out) if NAME.fullmatch(n)]
    assert left == [Path(stdout.strip()).name]
    assert_bystanders(out)


@pytest.mark.parametrize("age, every, due", [
    (24 * 3600 - 60, 24, False), (24 * 3600 - 1, 24, False), (24 * 3600, 24, True),
    (24 * 3600 + 1, 24, True), (3599, 1, False), (3600, 1, True),
    (168 * 3600 - 1, 168, False), (168 * 3600, 168, True),
])
def test_ac27_backup_due_boundaries(out, age, every, due):
    fake_backups(out, [T0 - age])
    assert backup.backup_due(out, every_hours=every, now=T0) is due


def test_ac9_backup_due_default_is_24_hours(out):
    fake_backups(out, [T0])
    assert backup.backup_due(out, now=T0 + 86399) is False
    assert backup.backup_due(out, now=T0 + 86400) is True


def test_ac9_backup_due_uses_the_newest_name_not_file_times(out):
    old, new = fake_backups(out, [T0 - 10 * 86400, T0 - 3600])
    os.utime(out / old, (T0, T0))
    os.utime(out / new, (T0 - 10**7, T0 - 10**7))
    assert backup.backup_due(out, now=T0) is False


def test_ac9_backup_due_without_any_backup(out):
    assert backup.backup_due(out, now=T0) is True  # folder missing
    out.mkdir()
    assert backup.backup_due(out, now=T0) is True
    for n in ("notes.txt", "app-old.db", bname(T0) + ".copy"):
        (out / n).write_text("x")
    assert backup.backup_due(out, now=T0) is True


# ================================================================ AC-9: loop
# Runs `loop` in a child process with sleeping replaced by a virtual clock. ASSUMES the loop waits
# with time.sleep or threading.Event.wait(timeout), and measures time with time.time/monotonic.
DRIVER = r'''
import json, os, shutil, sys, threading, time
from pathlib import Path
cfg = json.loads(sys.argv[1])
out, db = Path(cfg["to"]), Path(cfg["db"])
virtual = [0.0]
events = []
real_time, real_mono = time.time, time.monotonic
time.time = lambda: real_time() + virtual[0]
time.monotonic = lambda: real_mono() + virtual[0]

def step(seconds):
    files = sorted(p.name for p in out.glob("app-*.db")) if out.is_dir() else []
    events.append([virtual[0], files])
    if len(events) == 1:
        if cfg.get("action") == "delete":
            for n in files:
                (out / n).unlink()
        elif cfg.get("action") == "create_db":
            shutil.copy(cfg["seed"], db)
    if virtual[0] >= cfg["until"] or len(events) > 200000:
        sys.stdout.write("\nRIT " + json.dumps(events) + "\n")
        sys.stdout.flush(); sys.stderr.flush()
        os._exit(0)
    virtual[0] += max(float(seconds), 0.001)

time.sleep = step
def wait(self, timeout=None):
    if timeout is None:
        raise RuntimeError("loop waits without a timeout")
    step(timeout)
    return self.is_set()
threading.Event.wait = wait

from review_insights.web import backup
code = backup.main(cfg["argv"])
sys.stdout.write("\nRIT-RETURNED %r\n" % (code,))
'''


def run_loop(db, to, *extra, until=1300, action=None, seed=None):
    cfg = {"db": str(db), "to": str(to), "until": until, "action": action,
           "seed": str(seed) if seed else None,
           "argv": ["loop", "--db", str(db), "--to", str(to), *map(str, extra)]}
    try:
        r = subprocess.run([sys.executable, "-c", DRIVER, json.dumps(cfg)], env=child_env(),
                           capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail("loop did not wait with time.sleep or Event.wait (see DRIVER)")
    assert "RIT-RETURNED" not in r.stdout, ("loop ended", r.stdout, r.stderr)
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("RIT ")]
    assert lines, (r.returncode, r.stdout, r.stderr)
    return json.loads(lines[-1][4:]), r.stderr


def test_ac9_loop_makes_a_backup_at_start_when_there_is_none(db, out):
    events, _ = run_loop(db, out)
    at_first_wait = events[0][1]
    assert len(at_first_wait) == 1 and events[0][0] == 0, events[:2]
    assert events[-1][1] == at_first_wait, "no second backup within 24 h"
    assert dump(out / at_first_wait[0]) == dump(db)


@pytest.mark.parametrize("every, age", [(24, 23 * 3600), (1, 3600 - 2400), (168, 167 * 3600)])
def test_ac9_loop_makes_none_when_the_newest_is_younger_than_h(db, out, every, age):
    names = fake_backups(out, [int(time.time()) - age])
    events, _ = run_loop(db, out, "--every-hours", every)
    assert [e[1] for e in events] == [names] * len(events)


@pytest.mark.parametrize("args, age", [((), 24 * 3600 + 5), (("--every-hours", 1), 3605),
                                       (("--every-hours", 168), 168 * 3600 + 5)])
def test_ac9_loop_makes_one_at_start_when_the_newest_is_old_enough(db, out, args, age):
    (old,) = fake_backups(out, [int(time.time()) - age])
    events, _ = run_loop(db, out, *args)
    assert len(events[0][1]) == 2 and old in events[0][1], events[0]


def test_ac9_loop_checks_again_every_10_minutes(db, out):
    events, _ = run_loop(db, out, action="delete")
    back = [t for t, files in events[1:] if files]
    assert back, "no new backup after the only one disappeared"
    assert 590 <= back[0] <= 601, back[0]


def test_ac9_loop_retries_a_missing_database(tmp_path, out):
    seed = make_db(tmp_path / "seed" / "app.db")
    db = tmp_path / "later.db"
    events, stderr = run_loop(db, out, action="create_db", seed=seed)
    assert stderr.strip(), "the failure was not printed to stderr"
    assert events[0][1] == []
    made = [t for t, files in events if files]
    assert made and 590 <= made[0] <= 601, events[-1]


def test_ac9_loop_with_a_database_that_stays_missing_never_ends(tmp_path, out):
    db = tmp_path / "never.db"
    events, stderr = run_loop(db, out, until=2000)
    assert events[-1][0] >= 2000 and all(files == [] for _, files in events)
    assert len([ln for ln in stderr.splitlines() if ln.strip()]) >= 3, stderr
    assert not db.exists()
    assert listing(out) == []


def test_ac9_loop_survives_an_unusable_backup_folder(db, tmp_path):
    to = tmp_path / "a-file"
    to.write_text("not a folder")
    events, stderr = run_loop(db, to, until=1300)
    assert events[-1][0] >= 1300
    assert stderr.strip()
    assert to.read_text() == "not a folder"


def test_ac27_loop_respects_keep(db, out):
    fake_backups(out, [int(time.time()) - 90000, int(time.time()) - 100000])
    events, _ = run_loop(db, out, "--keep", 1)
    assert len(events[0][1]) == 1


# ================================================================ AC-19 and bad arguments
@pytest.mark.parametrize("keep", ["0", "366", "-1", "abc", "1.5"])
def test_ac19_once_keep_out_of_range_exits_2(db, out, keep):
    r = sub("once", "--db", db, "--to", out, "--keep", keep)
    assert r.returncode == 2, (r.stdout, r.stderr)
    one_plain_line(r.stderr)
    assert listing(out) == []


@pytest.mark.parametrize("keep", ["1", "365"])
def test_ac19_once_keep_boundaries_are_accepted(db, out, keep):
    code, _, stderr = cli("once", "--db", db, "--to", out, "--keep", keep)
    assert code == 0, stderr
    assert len(listing(out)) == 1


@pytest.mark.parametrize("args", [["--keep", "0"], ["--keep", "366"], ["--every-hours", "0"],
                                  ["--every-hours", "169"], ["--every-hours", "x"]])
def test_ac19_loop_out_of_range_exits_2(db, out, args):
    r = sub("loop", "--db", db, "--to", out, *args)
    assert r.returncode == 2, (r.stdout, r.stderr)
    one_plain_line(r.stderr)
    assert listing(out) == []


@pytest.mark.parametrize("args", [["--keep", "1"], ["--keep", "365"], ["--every-hours", "1"],
                                  ["--every-hours", "168"]])
def test_ac19_loop_boundaries_are_accepted(db, out, args):
    events, _ = run_loop(db, out, *args, until=1)
    assert len(events[0][1]) == 1


@pytest.mark.parametrize("args", [
    [], ["frobnicate"], ["once"], ["once", "--db", "{db}"], ["once", "--to", "{out}"],
    ["restore", "{db}"], ["restore", "--db", "{db}"],
    ["once", "--db", "{db}", "--to", "{out}", "--nope"],
])
def test_contract_bad_arguments_exit_2_with_one_line(db, out, args):
    before = db.read_bytes()
    r = sub(*[a.format(db=db, out=out) for a in args])
    assert r.returncode == 2, (r.stdout, r.stderr)
    one_plain_line(r.stderr)
    assert db.read_bytes() == before
    assert listing(out) == []


# ================================================================ AC-10 / AC-29: restore
@pytest.fixture
def pair(tmp_path):
    """(current database, backup file with different rows, under an arbitrary name)"""
    db = make_db(tmp_path / "data" / "app.db", "current", rows=5)
    src = make_db(tmp_path / "elsewhere" / "my copy.sqlite3", "restored", rows=9)
    return db, src


def before_name(t=T0):
    return f"app.db.before-restore-{stamp(t)}"


def test_ac10_restore_replaces_database_and_keeps_the_previous_one(pair):
    db, src = pair
    old, wanted, src_bytes = dump(db), dump(src), src.read_bytes()
    assert backup.restore_backup(src, db, now=T0) is None
    assert dump(db) == wanted
    assert integrity(db) == [("ok",)]
    assert listing(db.parent) == ["app.db", before_name()]
    assert dump(db.parent / before_name()) == old
    assert src.read_bytes() == src_bytes
    assert listing(src.parent) == [src.name]


def test_ac10_restore_command(pair):
    db, src = pair
    old, wanted = dump(db), dump(src)
    r = sub("restore", src, "--db", db)
    assert r.returncode == 0, r.stderr
    assert dump(db) == wanted
    (kept,) = [n for n in listing(db.parent) if n != "app.db"]
    assert re.fullmatch(r"app\.db\.before-restore-\d{8}-\d{6}", kept)
    assert dump(db.parent / kept) == old


def test_ac10_app_shows_accounts_and_reports_from_the_backup(tmp_path):
    pytest.importorskip("fastapi")
    from test_web_auth import Clock, Env, upload

    clock = Clock()
    db = tmp_path / "app.db"

    def approve_and_login(e, email):
        assert e.signup(email=email).status_code == 201
        conn = sqlite3.connect(e.db)
        conn.execute("UPDATE users SET status = 'approved' WHERE email = ?", (email,))
        conn.commit()
        conn.close()
        c = e.client()
        r = e.login(c, email)
        assert r.status_code == 200, r.text
        return c

    env = Env(db, clock, None)
    c = approve_and_login(env, "kept@example.com")
    assert upload(c).status_code == 202
    saved = c.get("/api/reports").json()
    assert len(saved) == 1
    copy = backup.make_backup(db, tmp_path / "b", now=T0)
    assert upload(c).status_code == 202
    assert env.signup(email="later@example.com").status_code == 201

    backup.restore_backup(copy, db, now=T0 + 1)
    again = Env(db, clock, None)
    c2 = again.client()
    assert again.login(c2, "kept@example.com").status_code == 200
    assert c2.get("/api/reports").json() == saved
    assert again.login(again.client(), "later@example.com").status_code == 401


def test_ac29_restore_when_no_database_exists(tmp_path):
    src = make_db(tmp_path / "src" / "b.db")
    db = tmp_path / "fresh" / "app.db"
    db.parent.mkdir()
    backup.restore_backup(src, db, now=T0)
    assert dump(db) == dump(src)
    assert listing(db.parent) == ["app.db"]


@pytest.mark.parametrize("damage", [text_file, check_damaged, page_damaged])
def test_ac29_restore_over_a_broken_current_database(tmp_path, damage):
    src = make_db(tmp_path / "src" / "b.db")
    (tmp_path / "data").mkdir()
    db = damage(tmp_path / "data" / "app.db")
    broken = db.read_bytes()
    backup.restore_backup(src, db, now=T0)
    assert dump(db) == dump(src)
    assert (db.parent / before_name()).read_bytes() == broken


def test_ac29_leftover_hot_journal_does_not_affect_the_restored_database(tmp_path):
    db = make_db(tmp_path / "data" / "app.db", "current", rows=200)
    src = make_db(tmp_path / "src" / "b.db", "restored", rows=200)
    crash = (
        "import os, sqlite3, sys\n"
        "c = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
        "c.execute('PRAGMA cache_size=1'); c.execute('BEGIN IMMEDIATE')\n"
        "c.execute(\"UPDATE reports SET html = replace(html, 'current', 'crashed')\")\n"
        "os._exit(0)\n")
    subprocess.run([sys.executable, "-c", crash, str(db)], check=True, timeout=30)
    journal = db.parent / "app.db-journal"
    assert journal.is_file() and journal.stat().st_size > 512, "test setup: no hot journal"
    journal_bytes = journal.read_bytes()
    wanted = dump(src)
    backup.restore_backup(src, db, now=T0)
    assert not journal.exists()
    assert dump(db) == wanted
    assert integrity(db) == [("ok",)]
    kept = [p for p in db.parent.iterdir() if p.name.startswith(before_name())]
    assert any(p.read_bytes() == journal_bytes for p in kept), "the journal was not kept"


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_ac29_side_files_are_moved_with_the_old_database(pair, suffix):
    db, src = pair
    side = db.parent / ("app.db" + suffix)
    marker = b"rit side file " + suffix.encode() * 64
    side.write_bytes(marker)
    wanted = dump(src)
    backup.restore_backup(src, db, now=T0)
    assert not side.exists()
    kept = [p for p in db.parent.iterdir() if p.name.startswith(before_name())]
    assert any(p.read_bytes() == marker for p in kept), listing(db.parent)
    assert dump(db) == wanted


# ================================================================ AC-17: invalid restore files
def no_users(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE reports (id INTEGER)")
    conn.commit()
    conn.close()
    return path


def empty_file(path):
    path.write_bytes(b"")
    return path


def a_directory(path):
    path.mkdir()
    return path


def missing(path):
    return path


@pytest.mark.parametrize("make", [missing, text_file, check_damaged, page_damaged, no_users,
                                  empty_file, a_directory])
def test_ac17_invalid_restore_file_is_refused_and_nothing_changes(tmp_path, make):
    db = make_db(tmp_path / "data" / "app.db")
    (tmp_path / "src").mkdir()
    src = make(tmp_path / "src" / "bad.db")
    src_bytes = src.read_bytes() if src.is_file() else None
    current, files = db.read_bytes(), listing(db.parent)

    with pytest.raises(backup.BackupError):
        backup.restore_backup(src, db, now=T0)
    assert db.read_bytes() == current and listing(db.parent) == files

    r = sub("restore", src, "--db", db)
    assert r.returncode == 2, (r.stdout, r.stderr)
    one_plain_line(r.stderr)
    assert db.read_bytes() == current and listing(db.parent) == files
    if src_bytes is None:
        assert not src.is_file()
    else:
        assert src.read_bytes() == src_bytes


def test_ac17_invalid_restore_creates_no_database(tmp_path):
    db = tmp_path / "app.db"
    with pytest.raises(backup.BackupError):
        backup.restore_backup(tmp_path / "nope.db", db, now=T0)
    assert not db.exists()


# ================================================================ Clarification 5: later dates
def test_clarification5_new_backup_survives_14_files_with_later_dates(db, out):
    later = fake_backups(out, [T0 + 86400 * i for i in range(1, 15)])  # oldest first
    new = backup.make_backup(db, out, now=T0)
    assert new == out / T0_NAME
    assert new.is_file(), "cleanup deleted the backup it had just made"
    assert dump(new) == dump(db)
    # whether the folder then holds 14 or 15 is not specified; at most the oldest later one goes
    assert set(later[1:]) <= set(listing(out))


def test_clarification5_once_keep_1_survives_a_later_dated_file(db, out):
    fake_backups(out, [calendar.timegm((2090, 1, 1, 0, 0, 0))])
    code, stdout, stderr = cli("once", "--db", db, "--to", out, "--keep", "1")
    assert code == 0, stderr
    new = Path(stdout.strip())
    assert new.is_file() and dump(new) == dump(db)


# ================================================================ Clarification 2: same second
SIDES = ("-journal", "-wal", "-shm")


def side_files(db, label):
    made = {}
    for suffix in SIDES:
        data = f"rit {label} {suffix} ".encode() * 64
        (db.parent / (db.name + suffix)).write_bytes(data)
        made[suffix] = data
    return made


def test_clarification2_kept_side_files_have_exact_names(pair):
    db, src = pair
    current, sides = db.read_bytes(), side_files(db, "old")
    backup.restore_backup(src, db, now=T0)
    kept = before_name()
    assert listing(db.parent) == sorted(["app.db", kept] + [kept + s for s in SIDES])
    assert (db.parent / kept).read_bytes() == current
    for suffix, data in sides.items():
        assert (db.parent / (kept + suffix)).read_bytes() == data, suffix


@pytest.mark.parametrize("new_side_files", [False, True], ids=["plain", "with-side-files"])
def test_clarification2_second_restore_in_the_same_second_is_refused(pair, tmp_path,
                                                                    new_side_files):
    db, src = pair
    side_files(db, "old")
    backup.restore_backup(src, db, now=T0)
    other = make_db(tmp_path / "third" / "c.db", "third", rows=3)
    if new_side_files:
        side_files(db, "new")
    before = snapshot(db.parent)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(other, db, now=T0)
    assert snapshot(db.parent) == before


# ================================================================ failed swap is rolled back
@pytest.mark.parametrize("with_sides", [False, True], ids=["plain", "with-side-files"])
def test_contract_failed_final_replace_puts_everything_back(pair, monkeypatch, with_sides):
    db, src = pair
    if with_sides:
        side_files(db, "old")
    before, src_bytes = snapshot(db.parent), src.read_bytes()
    real, failed = os.replace, []

    def replace(a, b, *args, **kwargs):
        # the final step puts the new database in place; putting the old one back is allowed
        if (os.path.abspath(b) == str(db)
                and not Path(a).name.startswith("app.db.before-restore-")):
            failed.append(a)
            raise OSError(28, "No space left on device")
        return real(a, b, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    # the spec does not name the exception for an I/O failure here, so either is accepted
    with pytest.raises((backup.BackupError, OSError)):
        backup.restore_backup(src, db, now=T0)
    monkeypatch.undo()
    assert failed, "os.replace onto the database was never called"
    assert snapshot(db.parent) == before
    assert src.read_bytes() == src_bytes


# ================================================================ Clarification 6: stuck old file
@contextmanager
def undeletable(path):
    """The file system itself refuses to delete or rename the file, whichever function is used."""
    if not hasattr(os, "chflags"):
        pytest.skip("needs the BSD/macOS immutable file flag")
    os.chflags(path, stat.UF_IMMUTABLE)
    try:
        with pytest.raises(PermissionError):
            os.unlink(path)
        yield
    finally:
        if path.exists():
            os.chflags(path, 0)


def five_old(out):
    """Five old backups, oldest first. The second is the one to make stuck, so that others are
    deleted after it whichever order cleanup uses."""
    return fake_backups(out, [T0 - 86400 * i for i in range(5, 0, -1)])


def test_clarification6_make_backup_skips_an_undeletable_file(db, out, capsys):
    names = five_old(out)
    with undeletable(out / names[1]):
        new = backup.make_backup(db, out, keep=2, now=T0)
        assert new == out / T0_NAME and dump(new) == dump(db)
        assert listing(out) == sorted([names[1], names[4], T0_NAME])
        one_plain_line(capsys.readouterr().err)
    backup.make_backup(db, out, keep=2, now=T0 + 1)  # deletable again
    assert listing(out) == sorted([T0_NAME, bname(T0 + 1)])


def test_clarification6_once_exits_0_prints_the_path_and_warns(db, out):
    names = five_old(out)
    with undeletable(out / names[1]):
        r = sub("once", "--db", db, "--to", out, "--keep", "2")
        assert r.returncode == 0, r.stderr
        new = Path(r.stdout.strip())
        assert r.stdout == f"{new}\n" and new.parent == out and NAME.fullmatch(new.name)
        assert dump(new) == dump(db)
        one_plain_line(r.stderr)
        assert listing(out) == sorted([names[1], names[4], new.name])
    time.sleep(1.1)  # a new second, so a new name
    r = sub("once", "--db", db, "--to", out, "--keep", "2")
    assert r.returncode == 0, r.stderr
    assert r.stderr == ""
    assert listing(out) == sorted([new.name, Path(r.stdout.strip()).name])


def test_clarification6_loop_does_not_treat_it_as_a_failed_backup(db, out):
    names = five_old(out)
    with undeletable(out / names[1]):
        events, stderr = run_loop(db, out, "--keep", 2)
        (new,) = set(events[-1][1]) - set(names)  # one backup only, not one per check
        assert events[-1][1] == sorted([names[1], names[4], new])
        one_plain_line(stderr)


# ================================================================ Clarification 7: empty app
def users_empty(path):
    return make_db(path, rows=0)


def users_missing(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE reports (id INTEGER)")
    conn.commit()
    conn.close()
    return path


EMPTY_APPS = [users_empty, users_missing, empty_file]


@pytest.mark.parametrize("make", EMPTY_APPS)
def test_clarification7_loop_leaves_an_empty_app_alone(tmp_path, out, make):
    db = make(tmp_path / "app.db")
    fake_backups(out, [int(time.time()) - 86400 * i for i in (4, 3, 2)])  # due, and over keep=1
    (out / "notes.txt").write_text("keep me")
    before = snapshot(out)
    events, stderr = run_loop(db, out, "--keep", 1, until=2000)
    assert events[-1][0] >= 2000
    assert snapshot(out) == before
    assert stderr == ""


@pytest.mark.parametrize("make", EMPTY_APPS)
def test_clarification7_loop_backs_up_once_an_account_exists(tmp_path, out, make):
    db = make(tmp_path / "app.db")
    seed = make_db(tmp_path / "seed" / "app.db", "first", rows=1)
    events, stderr = run_loop(db, out, action="create_db", seed=seed)
    assert events[0][1] == []
    made = [t for t, files in events if files]
    assert made and 590 <= made[0] <= 601, events[-1]
    (name,) = events[-1][1]
    assert dump(out / name) == dump(seed)
    assert stderr == ""


@pytest.mark.parametrize("make", [users_empty, users_missing])
def test_clarification7_once_and_make_backup_still_work_on_an_empty_app(tmp_path, out, make):
    db = make(tmp_path / "app.db")
    path = backup.make_backup(db, out, now=T0)
    assert dump(path) == dump(db)
    code, stdout, stderr = cli("once", "--db", db, "--to", out)
    assert code == 0, stderr
    assert dump(Path(stdout.strip())) == dump(db)
