"""Docker deployment spec: `python -m review_insights.web` options --host and --secure-cookies
(AC-4, AC-31). uvicorn.run is replaced, as in test_web_api.py, and the captured app is driven
through TestClient. Every test runs in tmp_path, so the default data/app is never touched."""
import getpass
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

pytest.importorskip("fastapi")
import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from review_insights.web import admin, main  # noqa: E402

PW = "admin pass 1"
EMAIL = "admin@example.com"


@pytest.fixture
def served(monkeypatch, tmp_path):
    """served(*argv) -> (app, uvicorn kwargs)"""
    monkeypatch.chdir(tmp_path)
    captured = {}

    def fake_run(*args, **kwargs):
        captured["app"] = args[0] if args else kwargs["app"]
        captured["kwargs"] = kwargs

    monkeypatch.setattr(uvicorn, "run", fake_run)

    def run(*argv):
        assert main(list(argv)) == 0
        return captured["app"], captured["kwargs"]

    return run


def cookies(app, db, monkeypatch):
    """(login Set-Cookie, logout Set-Cookie) for an admin created in `db`."""
    monkeypatch.setattr(getpass, "getpass", lambda prompt="", stream=None: PW)
    assert admin.main(["create-admin", "--email", EMAIL, "--db", str(db)]) == 0
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"email": EMAIL, "password": PW})
    assert r.status_code == 200, r.text
    (login,) = r.headers.get_list("set-cookie")
    token = login.split(";")[0]
    c.cookies.clear()
    r = c.post("/api/auth/logout", headers={"Cookie": token})
    assert r.status_code == 204, r.text
    (logout,) = r.headers.get_list("set-cookie")
    return login, logout


def attrs(header):
    return [p.strip().partition("=")[0].lower() for p in header.split(";")[1:]]


def test_ac31_defaults_are_unchanged(served, tmp_path):
    dist = tmp_path / "frontend" / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><p>rit default page</p>")
    app, kw = served()
    assert kw["host"] == "127.0.0.1"
    assert kw["port"] == 8000
    assert (tmp_path / "data" / "app" / "app.db").is_file()
    c = TestClient(app)
    for path in ("/", "/some/page"):
        r = c.get(path)
        assert r.status_code == 200 and "rit default page" in r.text, path
    assert c.get("/api/health").json() == {"status": "ok"}


def test_ac4_ac31_without_secure_cookies_neither_cookie_is_secure(served, tmp_path, monkeypatch):
    app, _ = served("--db", str(tmp_path / "a.db"))
    login, logout = cookies(app, tmp_path / "a.db", monkeypatch)
    assert "secure" not in attrs(login)
    assert "secure" not in attrs(logout)


def test_ac4_secure_cookies_marks_login_and_logout_cookies(served, tmp_path, monkeypatch):
    app, kw = served("--db", str(tmp_path / "a.db"), "--secure-cookies")
    assert kw["host"] == "127.0.0.1"  # the flag changes nothing else
    login, logout = cookies(app, tmp_path / "a.db", monkeypatch)
    assert login.startswith("session=") and logout.startswith("session=")
    assert "secure" in attrs(login)
    assert "secure" in attrs(logout)
    assert "httponly" in attrs(login)


@pytest.mark.parametrize("host", ["0.0.0.0", "127.0.0.2", "::1"])
def test_contract_host_option_is_passed_to_uvicorn(served, tmp_path, host):
    _, kw = served("--db", str(tmp_path / "a.db"), "--host", host)
    assert kw["host"] == host
    assert kw["port"] == 8000


def test_contract_dockerfile_command_line_is_accepted(served, tmp_path):
    dbp = tmp_path / "data dir" / "app.db"
    _, kw = served("--host", "0.0.0.0", "--port", "8000", "--db", str(dbp), "--secure-cookies")
    assert (kw["host"], kw["port"]) == ("0.0.0.0", 8000)
    assert dbp.is_file()


def test_ac31_real_process_listens_on_loopback_and_answers(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    log_path = tmp_path / "log.txt"
    with log_path.open("w") as log:
        p = subprocess.Popen(
            [sys.executable, "-m", "review_insights.web", "--db", str(tmp_path / "app.db"),
             "--port", str(port)], cwd=tmp_path, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 30
            while True:
                try:
                    url = f"http://127.0.0.1:{port}/api/health"
                    with urllib.request.urlopen(url, timeout=2) as r:
                        assert r.status == 200 and json.load(r) == {"status": "ok"}
                    break
                except OSError:
                    assert p.poll() is None, log_path.read_text()
                    assert time.monotonic() < deadline, "server did not start"
                    time.sleep(0.1)  # bounded polling of a real process
        finally:
            p.terminate()
            p.wait(15)
    assert f"http://127.0.0.1:{port}" in log_path.read_text()
