"""Accounts: schema, password hashing, validation and user storage (shared by the app and the admin CLI)."""
from __future__ import annotations

import datetime
import hashlib
import hmac
import os
import re
import secrets
import sqlite3

EMAIL_MESSAGE = "Enter a valid email address."
PASSWORD_MESSAGE = "Password must be 8-128 characters."
BUSINESS_NAME_MESSAGE = "Enter the business name (1-100 characters)."
BUSINESS_ADDRESS_MESSAGE = "Enter the business address (1-200 characters)."
EXISTS_MESSAGE = "An account with this email already exists."

SESSION_SECONDS = 2_592_000
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_name TEXT NOT NULL,
    restaurant_type TEXT,
    file_name TEXT NOT NULL,
    end_date TEXT NOT NULL,
    days INTEGER NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    review_count INTEGER NOT NULL,
    skipped_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    html TEXT
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    business_name TEXT,
    business_address TEXT,
    reason TEXT,
    created_at REAL NOT NULL,
    decided_at REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS saved_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    rating INTEGER NOT NULL,
    text TEXT NOT NULL,
    draft TEXT,
    drafted_at TEXT
);
CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER PRIMARY KEY,
    reply_tone TEXT NOT NULL,
    reply_sign_off TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_costs (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    report_id INTEGER,
    kind TEXT NOT NULL,
    nanousd INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS report_steps (
    report_id INTEGER,
    step INTEGER,
    PRIMARY KEY (report_id, step)
);
"""

def connect(path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_schema(path) -> None:
    """Create or migrate the tables. Reports from before accounts keep a NULL owner."""
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(reports)")]
        if "owner_id" not in cols:
            conn.execute("ALTER TABLE reports ADD COLUMN owner_id INTEGER")
        if "reviews_saved" not in cols:
            conn.execute("ALTER TABLE reports ADD COLUMN reviews_saved INTEGER NOT NULL DEFAULT 0")
        if "handled_at" not in cols:
            conn.execute("ALTER TABLE reports ADD COLUMN handled_at TEXT DEFAULT NULL")
        # owner_id is stored after the report's HTML; without this, looking an owner's reports
        # up means reading through all of it.
        conn.execute("CREATE INDEX IF NOT EXISTS reports_owner_status "
                     "ON reports(owner_id, status, created_at, id)")
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        if "report_limit" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN report_limit INTEGER NOT NULL DEFAULT 5")
        conn.commit()
    finally:
        conn.close()


def normalize_email(value) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def email_valid(email: str) -> bool:
    return len(email) <= 254 and _EMAIL_RE.fullmatch(email) is not None


def password_valid(password) -> bool:
    return isinstance(password, str) and 8 <= len(password) <= 128


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode("utf-8", "surrogatepass"), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.scrypt(password.encode("utf-8", "surrogatepass"),
                                salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
        return hmac.compare_digest(digest, bytes.fromhex(digest_hex))
    except Exception:
        return False


_DUMMY_HASH = hash_password("dummy password for timing")


def burn_hash(password: str) -> None:
    """Spend the same time as a real check (used for unknown emails)."""
    verify_password(password, _DUMMY_HASH)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def fmt_time(ts) -> str | None:
    if ts is None:
        return None
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def user_object(row) -> dict:
    return {
        "id": row["id"], "email": row["email"], "role": row["role"], "status": row["status"],
        "business_name": row["business_name"], "business_address": row["business_address"],
    }


def request_object(row) -> dict:
    return {
        "id": row["id"], "email": row["email"], "business_name": row["business_name"],
        "business_address": row["business_address"], "status": row["status"],
        "reason": row["reason"] if row["status"] == "rejected" else None,
        "created_at": fmt_time(row["created_at"]), "decided_at": fmt_time(row["decided_at"]),
    }


def get_user_by_email(conn, email: str):
    return conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()


def create_admin(path, email: str, password: str, now: float) -> bool:
    """Insert an approved admin. Returns False if the email is taken."""
    conn = connect(path)
    try:
        conn.execute(
            "INSERT INTO users (email, password_hash, role, status, created_at) "
            "VALUES (?, ?, 'admin', 'approved', ?)",
            (email, hash_password(password), now),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def reset_password(path, email: str, password: str) -> bool:
    conn = connect(path)
    try:
        row = get_user_by_email(conn, email)
        if row is None:
            return False
        conn.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(password), row["id"]))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
        conn.commit()
        return True
    finally:
        conn.close()
