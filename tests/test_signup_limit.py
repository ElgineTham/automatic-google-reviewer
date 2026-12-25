"""Docker deployment spec: the sign-up limit on POST /api/auth/signup (AC-13, 14, 15, 23, 24, 25).

Black-box: HTTP API and the admin CLI only; time is moved with create_app's `now` clock.
"""
import hashlib
import sqlite3
import sys
import threading
import time

import pytest

pytest.importorskip("fastapi")

from test_web_auth import (  # noqa: E402,F401
    ADDR_MSG, ADMIN_EMAIL, BIZ_MSG, EMAIL_MSG, EXISTS_MSG, OWNER_PW, PW_MSG,
    Env, cli, clock, db, env, err,
)

LIMIT_MSG = "Too many sign-up requests right now. Try again later."
INVALID = [
    ({"email": "plainaddress"}, EMAIL_MSG),
    ({"password": "short12"}, PW_MSG),
    ({"business_name": "   "}, BIZ_MSG),
    ({"business_address": ""}, ADDR_MSG),
]


def mail(i):
    return f"u{i:03d}@example.com"


def signup_ok(env, email):
    r = env.signup(email=email)
    assert r.status_code == 201, (email, r.text)
    assert r.json() == {"status": "pending"}


def refused(env, email="refused@example.com", **over):
    r = env.signup(email=email, **over)
    err(r, 429, LIMIT_MSG)
    assert "set-cookie" not in r.headers
    return r


def make(env, n, start=0, step=0):
    """n successful sign-ups, moving the clock by `step` seconds after each one."""
    for i in range(start, start + n):
        signup_ok(env, mail(i))
        env.clock.t += step


def make_old_pending(env, n):
    """n pending owners spaced so the hourly limit never applies; then all older than an hour."""
    make(env, n, step=200)  # at most 18 inside any 3600 s window
    env.clock.t += 3600


# ================================================================ AC-13 / AC-23: hourly limit
def test_ac13_21st_signup_within_an_hour_is_429_and_adds_no_account(env):
    make(env, 20, step=10)
    before = env.requests("all")
    refused(env)
    assert env.requests("all") == before
    assert len(before) == 20
    r = env.login(env.client(), "refused@example.com", OWNER_PW)
    assert r.status_code == 401, r.text  # no account exists


def test_ac23_19_in_last_hour_allows_the_next_and_20_refuses(env):
    make(env, 19)
    signup_ok(env, mail(19))
    refused(env)
    assert len(env.requests("all")) == 20


@pytest.mark.parametrize("age, allowed", [(3599, False), (3600, True), (3601, True)])
def test_ac23_account_age_boundary(env, age, allowed):
    t0 = env.clock.t
    make(env, 20)
    env.clock.t = t0 + age
    if allowed:
        signup_ok(env, "late@example.com")
    else:
        refused(env, "late@example.com")


def test_ac23_only_the_accounts_inside_the_window_count(env):
    t0 = env.clock.t
    signup_ok(env, mail(0))
    env.clock.t = t0 + 10
    make(env, 19, start=1)
    env.clock.t = t0 + 3599
    refused(env)
    env.clock.t = t0 + 3600  # mail(0) drops out: 19 left
    signup_ok(env, "one@example.com")
    refused(env, "two@example.com")


def test_ac13_refused_requests_do_not_count(env):
    t0 = env.clock.t
    make(env, 20)
    env.clock.t = t0 + 1800
    for i in range(25):
        refused(env, f"no{i}@example.com")
    env.clock.t = t0 + 3600
    signup_ok(env, "late@example.com")


def test_ac13_400_and_409_requests_do_not_count(env):
    make(env, 19)
    for _ in range(3):
        err(env.signup(email=mail(0)), 409, EXISTS_MSG)
        err(env.signup(email="bad"), 400, EMAIL_MSG)
    signup_ok(env, mail(19))


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_ac13_hourly_limit_counts_owners_of_every_status(env, decision):
    make(env, 20)
    for i in range(20):
        getattr(env, decision)(mail(i))
    refused(env)


def test_ac13_count_survives_a_restart(env, db, clock, cli):
    make(env, 20)
    again = Env(db, clock, cli)
    refused(again)
    clock.t += 3600
    signup_ok(again, "after@example.com")


def test_ac23_reapplication_counts_at_its_new_time(env):
    t0 = env.clock.t
    signup_ok(env, "back@example.com")
    env.reject("back@example.com")
    env.clock.t = t0 + 10_000
    signup_ok(env, "back@example.com")  # applies again
    make(env, 19)
    refused(env)
    env.clock.t = t0 + 13_599
    refused(env)


def test_ac13_reapplication_at_the_limit_is_429_and_changes_nothing(env):
    signup_ok(env, "back@example.com")
    env.reject("back@example.com", "Not a restaurant")
    make(env, 19)
    before = env.requests("all")
    r = env.signup(email="back@example.com", password="a new password", business_name="New Name")
    err(r, 429, LIMIT_MSG)
    assert env.requests("all") == before
    login = env.login(env.client(), "back@example.com", OWNER_PW)
    assert login.status_code == 403 and login.json()["status"] == "rejected", login.text


# ================================================================ AC-25: admins do not count
def test_ac25_admin_accounts_do_not_count(env):
    env.create_admin()
    for i in range(3):
        env.create_admin(email=f"boss{i}@example.com")
    make(env, 20)
    refused(env)


def test_ac25_admins_do_not_count_toward_the_pending_limit(env):
    for i in range(3):
        env.create_admin(email=f"boss{i}@example.com")
    make_old_pending(env, 49)
    signup_ok(env, "fiftieth@example.com")


# ================================================================ AC-14 / AC-23: pending limit
def test_ac23_49_pending_allows_the_next_and_50_refuses(env):
    make_old_pending(env, 49)
    signup_ok(env, "fiftieth@example.com")
    env.clock.t += 3600
    before = env.requests("all")
    assert len(before) == 50
    refused(env)
    assert env.requests("all") == before


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_ac14_after_one_decision_the_next_signup_succeeds(env, decision):
    make_old_pending(env, 50)
    refused(env)
    getattr(env, decision)(mail(7))
    signup_ok(env, "next@example.com")
    env.clock.t += 3600
    refused(env, "another@example.com")  # 50 pending again


def test_ac14_pending_limit_survives_a_restart(env, db, clock, cli):
    make_old_pending(env, 50)
    refused(Env(db, clock, cli))


# ================================================================ AC-15: order of checks
def fill_hourly(env):
    make(env, 20)


def fill_pending(env):
    make_old_pending(env, 50)


@pytest.mark.parametrize("fill", [fill_hourly, fill_pending])
def test_ac15_invalid_fields_still_return_400_at_the_limit(env, fill):
    fill(env)
    for over, message in INVALID:
        err(env.signup(**{"email": "new@example.com", **over}), 400, message)


@pytest.mark.parametrize("fill", [fill_hourly, fill_pending])
def test_ac15_existing_email_at_the_limit_returns_429(env, fill):
    env.admin()
    signup_ok(env, "approved@example.com")
    env.approve("approved@example.com")
    env.clock.t += 3600
    fill(env)
    before = env.requests("all")
    for email in (mail(0), "approved@example.com", ADMIN_EMAIL, " U000@Example.com "):
        err(env.signup(email=email), 429, LIMIT_MSG)
    assert env.requests("all") == before


def test_ac15_existing_email_under_the_limit_is_still_409(env):
    make(env, 19)
    err(env.signup(email=mail(3)), 409, EXISTS_MSG)


# ================================================================ contract: no hashing when refused
def patch_scrypt(monkeypatch, real, replacement):
    """Replace the password hash named in web-accounts.md, however the app imported it."""
    monkeypatch.setattr(hashlib, "scrypt", replacement)
    for name, mod in list(sys.modules.items()):
        if name.startswith("review_insights"):
            for attr, value in list(vars(mod).items()):
                if value is real:
                    monkeypatch.setattr(mod, attr, replacement)


@pytest.mark.parametrize("fill", [fill_hourly, fill_pending])
def test_ac13_refused_signup_does_no_password_hashing(env, monkeypatch, fill):
    env.admin()
    calls = []
    real = hashlib.scrypt

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)

    patch_scrypt(monkeypatch, real, spy)
    signup_ok(env, "probe@example.com")
    assert calls, "the spy does not see password hashing; the check below would be empty"
    env.approve("probe@example.com")
    env.clock.t += 3600
    fill(env)
    del calls[:]
    refused(env)
    refused(env, mail(0))  # existing email
    assert calls == []


# ================================================================ AC-24: simultaneous requests
def race(env, n=5, gate=None):
    clients = [env.client() for _ in range(n)]
    results = [None] * n
    start = threading.Barrier(n)

    def go(i):
        start.wait(10)
        results[i] = env.signup(clients[i], email=f"race{i}@example.com")

    threads = [threading.Thread(target=go, args=(i,), daemon=True) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not any(t.is_alive() for t in threads), "a sign-up hung"
    return results


def hold_in_hashing(monkeypatch, n=5):
    """Hold every request inside password hashing until all n have arrived, so all of them have
    passed any check made before the write transaction."""
    barrier = threading.Barrier(n)
    real = hashlib.scrypt

    def held(*a, **k):
        try:
            barrier.wait(timeout=5)
        except threading.BrokenBarrierError:
            pass
        return real(*a, **k)

    patch_scrypt(monkeypatch, real, held)


def check_one_winner(env, results, total_before):
    assert sorted(r.status_code for r in results) == [201, 429, 429, 429, 429], [
        r.text for r in results]
    for r in results:
        if r.status_code == 429:
            assert r.json() == {"error": LIMIT_MSG}
    assert len(env.requests("all")) == total_before + 1


def test_ac24_five_simultaneous_after_19_give_one_201_and_four_429(env, monkeypatch):
    env.admin()
    make(env, 19)
    hold_in_hashing(monkeypatch)
    check_one_winner(env, race(env), 19)


def test_ac24_five_simultaneous_with_49_pending_give_one_201_and_four_429(env, monkeypatch):
    env.admin()
    make_old_pending(env, 49)
    hold_in_hashing(monkeypatch)
    check_one_winner(env, race(env), 49)


def test_ac24_five_simultaneous_without_instrumentation(env):
    env.admin()
    make(env, 19)
    check_one_winner(env, race(env), 19)


def test_ac24_limit_is_checked_again_inside_the_write_transaction(env, db):
    """Another connection holds the write lock while five sign-ups arrive: all can still read
    19 sign-ups, and none can write until the lock is released."""
    env.admin()
    make(env, 19)
    clients = [env.client() for _ in range(5)]
    results = [None] * 5

    def go(i):
        results[i] = env.signup(clients[i], email=f"race{i}@example.com")

    threads = [threading.Thread(target=go, args=(i,), daemon=True) for i in range(5)]
    holder = sqlite3.connect(db, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        for t in threads:
            t.start()
        time.sleep(3)
        answered_while_locked = [r.status_code for r in results if r is not None]
        holder.execute("COMMIT")
    finally:
        holder.close()
    for t in threads:
        t.join(60)
    assert not any(t.is_alive() for t in threads), "a sign-up hung"
    assert answered_while_locked == [], "test setup: a sign-up did not wait for the lock"
    assert all(r is not None for r in results), "a sign-up raised"
    check_one_winner(env, results, 19)
