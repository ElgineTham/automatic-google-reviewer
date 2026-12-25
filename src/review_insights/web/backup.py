"""Database backups: make one, keep making them, or restore one."""
from __future__ import annotations

import argparse
import calendar
import os
import re
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

NAME_FORMAT = "app-%Y%m%d-%H%M%S.db"
_NAME_RE = re.compile(r"app-[0-9]{8}-[0-9]{6}\.db")
CHECK_SECONDS = 600
SIDE_SUFFIXES = ("-journal", "-wal", "-shm")


class BackupError(Exception):
    """A backup or restore could not be done; the message is one plain line."""


def _backups(directory: Path) -> list[tuple[int, Path]]:
    """The backups in `directory` as (time from the name, path), newest first."""
    if not directory.exists():
        return []
    found = []
    for path in directory.iterdir():
        if not _NAME_RE.fullmatch(path.name) or not path.is_file():
            continue
        try:
            made = calendar.timegm(time.strptime(path.name, NAME_FORMAT))
        except ValueError:
            continue  # not a real date, so not one of ours
        found.append((made, path))
    return sorted(found, reverse=True)


def _copy_checked(source: Path, directory: Path, mode: str, required_table: str | None = None) -> Path:
    """Copy the database `source` to a checked temporary file in `directory`.

    Uses SQLite's online backup, so the copy is consistent even while `source` is being written.
    `mode` is the SQLite URI mode; neither "ro" nor "rw" creates a missing database.
    """
    handle, name = tempfile.mkstemp(prefix=".tmp-", suffix=".partial", dir=directory)
    os.close(handle)
    temp = Path(name)
    done = False
    try:
        uri = f"{source.resolve().as_uri()}?mode={mode}"
        with closing(sqlite3.connect(uri, uri=True, timeout=30)) as src:
            with closing(sqlite3.connect(temp)) as dst:
                src.backup(dst)
        with closing(sqlite3.connect(temp)) as conn:
            if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise BackupError(f"The database failed the integrity check: {source}")
            if required_table and conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (required_table,)).fetchone() is None:
                raise BackupError(f"Not a Review Insights database (no {required_table} table): {source}")
        done = True
        return temp
    finally:
        if not done:
            for path in (temp, *(Path(name + suffix) for suffix in SIDE_SUFFIXES)):
                path.unlink(missing_ok=True)


def _delete_old(directory: Path, newest: Path, keep: int) -> None:
    """Delete all but the newest `keep` backups, warning about any that cannot be deleted.

    `newest` is the backup just made: it is never deleted and counts as one of the `keep`.
    """
    try:
        older = [path for _, path in _backups(directory) if path.name != newest.name]
    except OSError as exc:
        print(f"Warning: could not delete old backups: {exc}", file=sys.stderr, flush=True)
        return
    for path in older[keep - 1:]:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:  # for example locked by a sync program; the next cleanup retries
            print(f"Warning: could not delete an old backup: {exc}", file=sys.stderr, flush=True)


def make_backup(db, directory, *, keep: int = 14, now: float | None = None) -> Path:
    """Back up `db` into `directory`, then delete all but the newest `keep` backups."""
    db, directory = Path(db), Path(directory)
    if not db.is_file():
        raise BackupError(f"Database not found: {db}")
    target = directory / time.strftime(NAME_FORMAT, time.gmtime(time.time() if now is None else now))
    try:
        directory.mkdir(parents=True, exist_ok=True)
        temp = _copy_checked(db, directory, "rw")
        try:
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
    except (OSError, sqlite3.Error) as exc:
        raise BackupError(f"Could not back up {db}: {exc}") from None
    _delete_old(directory, target, keep)
    return target


def backup_due(directory, *, every_hours: int = 24, now: float | None = None) -> bool:
    """True when there is no backup or the newest is at least `every_hours` old."""
    found = _backups(Path(directory))
    if not found:
        return True
    return (time.time() if now is None else now) - found[0][0] >= every_hours * 3600


def restore_backup(file, db, *, now: float | None = None) -> None:
    """Replace `db` with `file`, keeping the current database beside it."""
    file, db = Path(file), Path(db)
    if not file.is_file():
        raise BackupError(f"Backup file not found: {file}")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(time.time() if now is None else now))
    kept = f"{db}.before-restore-{stamp}"
    # The database and its side files: a leftover journal must not apply to the restored one.
    moves = [(Path(f"{db}{suffix}"), Path(f"{kept}{suffix}")) for suffix in ("", *SIDE_SUFFIXES)]
    try:
        db.parent.mkdir(parents=True, exist_ok=True)
        temp = _copy_checked(file, db.parent, "ro", required_table="users")
        moved = []
        try:
            moves = [(old, new) for old, new in moves if old.exists()]
            if any(new.exists() for _, new in moves):
                raise BackupError(f"{kept} already exists. Try again in a moment.")
            for old, new in moves:
                os.replace(old, new)
                moved.append((old, new))
            os.replace(temp, db)
        except OSError:
            for old, new in reversed(moved):
                os.replace(new, old)
            raise
        finally:
            temp.unlink(missing_ok=True)
    except (OSError, sqlite3.Error) as exc:
        raise BackupError(f"Could not restore {file}: {exc}") from None


class _Parser(argparse.ArgumentParser):
    """Reports bad arguments as one plain line."""

    def error(self, message: str):
        raise BackupError(message)


def _number(low: int, high: int):
    def parse(text: str) -> int:
        if not re.fullmatch(r"[0-9]+", text) or not low <= int(text) <= high:
            raise argparse.ArgumentTypeError(f"must be a whole number from {low} to {high}")
        return int(text)

    return parse


def _has_accounts(db: Path) -> bool:
    """False when the database has no `users` table or no rows in it."""
    # "rw" never creates a missing database.
    with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=rw", uri=True, timeout=30)) as conn:
        if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone() is None:
            return False
        return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def _loop(db: str, directory: str, keep: int, every_hours: int) -> None:
    while True:
        try:
            # An empty app must not push good backups out of the folder. A missing database
            # goes on to make_backup, which reports it.
            if (backup_due(directory, every_hours=every_hours)
                    and (not Path(db).is_file() or _has_accounts(Path(db)))):
                print(make_backup(db, directory, keep=keep), flush=True)
        except Exception as exc:  # nothing may end the loop; the next check tries again
            print(f"Backup failed: {exc}", file=sys.stderr, flush=True)
        time.sleep(CHECK_SECONDS)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="python -m review_insights.web.backup")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("once", "loop"):
        p = sub.add_parser(name)
        p.add_argument("--db", required=True)
        p.add_argument("--to", required=True)
        p.add_argument("--keep", type=_number(1, 365), default=14)
        if name == "loop":
            p.add_argument("--every-hours", type=_number(1, 168), default=24)
    p = sub.add_parser("restore")
    p.add_argument("file")
    p.add_argument("--db", required=True)

    try:
        args = parser.parse_args(argv)
        if args.command == "once":
            print(make_backup(args.db, args.to, keep=args.keep))
        elif args.command == "loop":
            _loop(args.db, args.to, args.keep, args.every_hours)
        else:
            restore_backup(args.file, args.db)
            print(f"Restored {args.file} to {args.db}.")
    except BackupError as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
