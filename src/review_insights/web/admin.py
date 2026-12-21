"""Terminal admin commands: create-admin and reset-password."""
from __future__ import annotations

import argparse
import getpass
import sys
import time
from pathlib import Path

from . import accounts


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def _read_password() -> tuple[str, str]:
    first = getpass.getpass("Password: ")
    second = getpass.getpass("Repeat password: ")
    return first, second


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m review_insights.web.admin")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("create-admin", "reset-password"):
        p = sub.add_parser(name)
        p.add_argument("--email", required=True)
        p.add_argument("--db", default="data/app/app.db")
    args = parser.parse_args(argv)

    email = accounts.normalize_email(args.email)
    db = Path(args.db)

    if args.command == "create-admin":
        if not accounts.email_valid(email):
            return _fail(accounts.EMAIL_MESSAGE)
        first, second = _read_password()
        if first != second:
            return _fail("Passwords do not match.")
        if not accounts.password_valid(first):
            return _fail(accounts.PASSWORD_MESSAGE)
        db.parent.mkdir(parents=True, exist_ok=True)
        accounts.init_schema(db)
        if not accounts.create_admin(db, email, first, time.time()):
            return _fail(accounts.EXISTS_MESSAGE)
        print(f"Admin account created for {email}.")
        return 0

    # reset-password
    db.parent.mkdir(parents=True, exist_ok=True)
    accounts.init_schema(db)
    conn = accounts.connect(db)
    try:
        known = accounts.get_user_by_email(conn, email) is not None
    finally:
        conn.close()
    if not known:
        return _fail("No account with this email.")
    first, second = _read_password()
    if first != second:
        return _fail("Passwords do not match.")
    if not accounts.password_valid(first):
        return _fail(accounts.PASSWORD_MESSAGE)
    if not accounts.reset_password(db, email, first):
        return _fail("No account with this email.")
    print(f"Password updated for {email}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
