"""Docker deployment spec, real containers (AC-1, 2, 3, 4, 5, 6, 7, 10, 16, 20, 21, 22, 30, 32).

Run with: RUN_DOCKER_TESTS=1 .venv/bin/python -m pytest tests/test_docker_live.py -q

Everything is built from a temporary copy of the project, under a unique compose project name, with
unique image tags, a free port, a temporary BACKUP_DIR and a fake API key. No tunnel profile is
ever enabled and no report is generated through the containers, so nothing leaves for Claude or
Cloudflare (the build itself downloads base images and packages). Cleanup removes only what was
created here, by name. Nothing is ever pruned, so Docker's build cache keeps the built layers.
"""
import http.client
import json
import os
import re
import shutil
import socket
import tarfile
import time
import uuid
from pathlib import Path

import pytest

from docker_helpers import ROOT, has_compose, project_file, resolved, run, write_env

if os.environ.get("RUN_DOCKER_TESTS") != "1":
    pytest.skip("real-container tests run only with RUN_DOCKER_TESTS=1", allow_module_level=True)
if not has_compose():
    pytest.skip("the `docker compose` command is not available", allow_module_level=True)

ADMIN_EMAIL, ADMIN_PW = "rit-admin@example.com", "admin pass 1"
OWNER_PW = "correct horse"
DOWN_BODY = {"error": "The app is restarting. Try again in a minute."}
SECRET = "RIT-SECRET-SENTINEL-" + uuid.uuid4().hex
BUILD_TIMEOUT = 900
ALWAYS = {"frontend", "backend", "backup"}


# ------------------------------------------------------------------ project copy
def copy_project(dest):
    """A copy without .venv, node_modules, data, .git, .env and other local state."""
    everywhere = {".venv", "node_modules", "__pycache__", ".pytest_cache", ".git", ".env",
                  ".claude"}
    top = {"data", "backups"}

    def ignore(folder, names):
        skip = everywhere & set(names)
        if Path(folder) == ROOT:
            skip |= top & set(names)
        if Path(folder) == ROOT / "frontend":
            skip |= {"dist"} & set(names)
        return skip

    shutil.copytree(ROOT, dest, ignore=ignore, symlinks=True)


def plant_secrets(proj):
    """Files that .dockerignore must keep out of both images, each holding SECRET."""
    for rel in (".git/config", ".claude/rit.json", "data/app/app.db", "data/jangan/rit.txt",
                "backups/app-20260101-000000.db", ".venv/rit.txt", "node_modules/rit.txt",
                "frontend/dist/rit.txt", "frontend/node_modules/rit_pkg/rit.txt",
                "frontend/.env", "frontend/.git/config",
                "report.html", "restaurant-messages.html", "tests/rit_sentinel.txt",
                "frontend/tests/rit_sentinel.txt"):
        path = proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(SECRET + "\n")


class Stack:
    def __init__(self, base):
        uid = uuid.uuid4().hex[:8]
        self.name = f"rit-{uid}"
        self.dir = base / "proj"
        self.backups = base / "back ups folder"  # AC-32
        self.images = {"backend": f"rit-{uid}-backend:test", "frontend": f"rit-{uid}-frontend:test"}
        self.built = set()
        self.key = f"sk-ant-test-FAKE-{uid}"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        copy_project(self.dir)
        self.backups.mkdir()
        write_env(self.dir, ANTHROPIC_API_KEY=self.key, BACKUP_DIR=self.backups,
                  APP_PORT=self.port)
        (base / "override.yaml").write_text(
            "services:\n"
            f"  frontend:\n    image: {self.images['frontend']}\n"
            f"  backend:\n    image: {self.images['backend']}\n"
            f"  backup:\n    image: {self.images['backend']}\n"
            "volumes:\n"
            f"  app-data:\n    name: {self.name}_app-data\n")
        self.files = [self.dir / "compose.yaml", base / "override.yaml"]

    def compose(self, *args, timeout=180, check=True):
        flags = [x for f in self.files for x in ("-f", f)]
        return run(["docker", "compose", "-p", self.name, "--project-directory", self.dir,
                    "--env-file", self.dir / ".env", *flags, *args],
                   cwd=self.dir, timeout=timeout, check=check)

    def guard(self):
        """Refuse to start anything that could touch a resource not named after this run."""
        project_file("compose.yaml")
        cfg = resolved(self.compose("config", "--format", "json"))
        assert set(cfg["services"]) == ALWAYS
        for service in cfg["services"].values():
            assert "container_name" not in service, "a fixed container_name could collide"
            assert service["image"] in self.images.values()
        for kind in ("volumes", "networks"):
            for item in (cfg.get(kind) or {}).values():
                assert item["name"].startswith(self.name) and not item.get("external"), item

    def build(self):
        self.compose("build", timeout=BUILD_TIMEOUT)
        ids = {k: image_id(tag) for k, tag in self.images.items()}
        self.built |= set(ids.values())
        return ids

    def cleanup(self):
        self.compose("down", "-v", "--remove-orphans", check=False, timeout=300)
        for tag in self.images.values():
            run(["docker", "image", "rm", tag], check=False)
        for iid in self.built:
            # only an image left without any tag; a tagged one may be shared with the user's own
            r = run(["docker", "image", "inspect", "-f", "{{len .RepoTags}}", iid], check=False)
            if r.returncode == 0 and r.stdout.strip() == "0":
                run(["docker", "image", "rm", iid], check=False)

    # -------------------------------------------------------------- containers
    def cid(self, service):
        out = self.compose("ps", "-a", "-q", service).stdout.split()
        assert len(out) == 1, (service, out)
        return out[0]

    def inspect(self, service):
        return json.loads(run(["docker", "inspect", self.cid(service)]).stdout)[0]

    def identity(self, service):
        i = self.inspect(service)
        return i["Id"], i["State"]["StartedAt"]

    def exec(self, service, *args, check=True, timeout=120):
        return self.compose("exec", "-T", service, *args, check=check, timeout=timeout)

    # -------------------------------------------------------------- HTTP
    def http(self, method, path, body=None, headers=None, timeout=30):
        """(status, {lower-case header: [values]}, body bytes) through the frontend's port."""
        headers = dict(headers or {})
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            try:
                c.request(method, path, body=body, headers=headers)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the server may answer 413 before reading the whole body
            r = c.getresponse()
            got = {}
            for k, v in r.getheaders():
                got.setdefault(k.lower(), []).append(v)
            return r.status, got, r.read()
        finally:
            c.close()

    def wait_healthy(self, limit=90):
        deadline = time.monotonic() + limit
        last = None
        while time.monotonic() < deadline:
            try:
                status, _, body = self.http("GET", "/api/health", timeout=3)
                last = (status, body)
                if status == 200:
                    assert json.loads(body) == {"status": "ok"}
                    return
            except (OSError, http.client.HTTPException) as e:
                last = e
            time.sleep(0.5)
        pytest.fail(f"not healthy after {limit} s: {last}\n"
                    + self.compose("logs", "--tail", "40", check=False).stdout)

    # -------------------------------------------------------------- app actions
    def create_admin(self):
        script = ("import getpass; getpass.getpass = lambda *a, **k: %r\n"
                  "from review_insights.web import admin\n"
                  "raise SystemExit(admin.main(['create-admin', '--email', %r, "
                  "'--db', '/data/app.db']))" % (ADMIN_PW, ADMIN_EMAIL))
        r = self.exec("backend", "python", "-c", script, check=False)
        assert r.returncode == 0 or "already exists" in r.stderr, r.stderr

    def signup(self, email):
        status, _, body = self.http("POST", "/api/auth/signup", {
            "email": email, "password": OWNER_PW, "business_name": "Harbor Lane",
            "business_address": "12 Pier Rd"})
        assert (status, json.loads(body)) == (201, {"status": "pending"})

    def login(self, email, password=OWNER_PW):
        """(status, body, set-cookie header or None)"""
        status, headers, body = self.http("POST", "/api/auth/login",
                                          {"email": email, "password": password})
        return status, json.loads(body), (headers.get("set-cookie") or [None])[0]

    def session(self, email, password=OWNER_PW):
        status, body, cookie = self.login(email, password)
        assert status == 200, body
        # Secure cookies are not replayed over plain http by clients, so pass it explicitly
        return {"Cookie": cookie.split(";")[0]}

    def json(self, method, path, headers=None, body=None, expect=200):
        status, _, raw = self.http(method, path, body, headers)
        assert status == expect, (path, status, raw[:500])
        return json.loads(raw)

    def approved_owner(self, email):
        self.create_admin()
        self.signup(email)
        admin = self.session(ADMIN_EMAIL, ADMIN_PW)
        (req,) = [q for q in self.json("GET", "/api/admin/requests", admin) if q["email"] == email]
        self.json("POST", f"/api/admin/requests/{req['id']}/approve", admin)
        return self.session(email)


def image_id(tag):
    return run(["docker", "image", "inspect", "-f", "{{.Id}}", tag]).stdout.strip()


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    s = Stack(tmp_path_factory.mktemp("live"))
    plant_secrets(s.dir)
    try:
        s.guard()
        s.build()
        s.compose("up", "-d", timeout=600)
        s.wait_healthy()
        yield s
    finally:
        s.cleanup()


@pytest.fixture(autouse=True)
def _all_up(request):
    """Each test starts from a running, healthy stack, whatever the one before it did."""
    if "stack" in request.fixturenames:
        s = request.getfixturevalue("stack")
        s.compose("up", "-d", timeout=600)
        s.wait_healthy()


# ================================================================ AC-1 / AC-21
def test_ac1_up_starts_three_services_and_health_is_ok(stack):
    running = stack.compose("ps", "--services", "--status", "running").stdout.split()
    assert set(running) == ALWAYS
    assert set(stack.compose("ps", "-a", "--services").stdout.split()) == ALWAYS
    status, _, body = stack.http("GET", "/api/health")
    assert (status, json.loads(body)) == (200, {"status": "ok"})


def test_ac21_only_the_frontend_port_is_published_on_loopback(stack):
    for service in ALWAYS:
        bindings = stack.inspect(service)["HostConfig"]["PortBindings"] or {}
        if service != "frontend":
            assert not bindings, service
            continue
        assert list(bindings) == ["8080/tcp"]
        assert bindings["8080/tcp"] == [{"HostIp": "127.0.0.1", "HostPort": str(stack.port)}]


# ================================================================ AC-2 / AC-20 and the Caddyfile
def assert_page(stack, path):
    status, headers, body = stack.http("GET", path)
    assert status == 200, path
    assert headers["content-type"][0].startswith("text/html"), path
    assert headers["cache-control"] == ["no-cache"], path
    assert b'id="root"' in body or b"<script" in body, path
    return body


def test_ac2_page_script_and_deep_link(stack):
    page = assert_page(stack, "/")
    src = re.search(rb'<script[^>]+src="(/assets/[^"]+\.js)"', page)
    assert src, page[:500]
    status, headers, body = stack.http("GET", src.group(1).decode())
    assert status == 200 and body
    assert "javascript" in headers["content-type"][0]
    assert headers["cache-control"] == ["public, max-age=31536000, immutable"]
    for path in ("/some/page", "/a/b/c?x=1", "/apixyz"):
        assert assert_page(stack, path) == page


@pytest.mark.parametrize("path", ["/assets/missing.js", "/assets/nested/missing.css",
                                  "/assets/missing"])
def test_ac20_missing_asset_is_404_not_the_page(stack, path):
    status, _, body = stack.http("GET", path)
    assert status == 404
    assert b"<script" not in body and b'id="root"' not in body


def test_contract_api_passes_method_query_body_cookies_and_headers(stack):
    status, headers, body = stack.http("GET", "/api/no-such-route")
    assert status == 404 and headers["content-type"][0].startswith("application/json")
    status, _, body = stack.http("GET", "/api")
    assert b"<script" not in body
    owner = stack.approved_owner("proxy@example.com")
    assert stack.json("GET", "/api/auth/me", owner)["email"] == "proxy@example.com"
    admin = stack.session(ADMIN_EMAIL, ADMIN_PW)
    assert stack.json("GET", "/api/admin/requests?status=done", admin, expect=400) == {
        "error": "status must be pending, approved, rejected or all."}


def test_contract_caddy_admin_endpoint_is_off(stack):
    r = stack.exec("frontend", "wget", "-q", "-T", "5", "-O-", "http://127.0.0.1:2019/config/",
                   check=False)
    assert r.returncode != 0, r.stdout[:200]
    assert "refused" in r.stderr.lower(), r.stderr


# ================================================================ AC-3 / AC-4
def test_ac3_ac4_accounts_work_through_the_frontend_with_secure_cookies(stack):
    email = "flow@example.com"
    stack.create_admin()
    stack.signup(email)
    status, body, cookie = stack.login(email)
    assert (status, body["status"], cookie) == (403, "pending", None)
    status, body, cookie = stack.login(ADMIN_EMAIL, ADMIN_PW)
    assert status == 200 and body["role"] == "admin"
    assert "secure" in [p.strip().lower() for p in cookie.split(";")]
    admin = {"Cookie": cookie.split(";")[0]}
    (req,) = [q for q in stack.json("GET", "/api/admin/requests", admin) if q["email"] == email]
    stack.json("POST", f"/api/admin/requests/{req['id']}/approve", admin)

    status, user, cookie = stack.login(email)
    assert status == 200
    assert "secure" in [p.strip().lower() for p in cookie.split(";")]
    owner = {"Cookie": cookie.split(";")[0]}
    assert stack.json("GET", "/api/auth/me", owner) == user
    status, headers, _ = stack.http("POST", "/api/auth/logout", headers=owner)
    assert status == 204
    (cleared,) = headers["set-cookie"]
    assert cleared.startswith("session=")
    assert "secure" in [p.strip().lower() for p in cleared.split(";")]
    assert stack.json("GET", "/api/auth/me", owner, expect=401) == {"error": "Not logged in."}


# ================================================================ AC-30
def upload(stack, headers, size):
    boundary = "ritboundary123"
    head = "".join(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{n}\"\r\n\r\n{v}\r\n"
        for n, v in (("restaurant_name", "Harbor Lane"), ("end_date", "2026-12-19")))
    head += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
             "filename=\"big.csv\"\r\nContent-Type: text/csv\r\n\r\n")
    body = head.encode() + b"x" * size + f"\r\n--{boundary}--\r\n".encode()
    return stack.http("POST", "/api/reports", body, {
        **headers, "Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=120)


def test_ac30_upload_sizes_through_the_frontend(stack):
    owner = stack.approved_owner("upload@example.com")
    for size in (6_000_000, 19_000_000):
        status, _, body = upload(stack, owner, size)
        assert (status, json.loads(body)) == (400, {"error": "File too large (max 5 MB)."}), size
    status, _, _ = upload(stack, owner, 21_000_000)
    assert status == 413
    assert stack.json("GET", "/api/reports", owner) == []


MIB20 = 20 * 1024 * 1024  # 20,971,520


def sized_upload(size):
    """(Content-Type, multipart report upload whose whole body is exactly `size` bytes)"""
    boundary = "ritboundary123"
    head = "".join(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{n}\"\r\n\r\n{v}\r\n"
        for n, v in (("restaurant_name", "Harbor Lane"), ("end_date", "2026-12-19")))
    head = (head + f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            "filename=\"big.csv\"\r\nContent-Type: text/csv\r\n\r\n").encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    body = head + b"x" * (size - len(head) - len(tail)) + tail
    assert len(body) == size
    return f"multipart/form-data; boundary={boundary}", body


def post_chunked(stack, path, data, headers):
    """POST with Transfer-Encoding: chunked and no Content-Length; (status, body)."""
    c = http.client.HTTPConnection("127.0.0.1", stack.port, timeout=120)
    try:
        try:
            c.request("POST", path, body=(data[i:i + 65536] for i in range(0, len(data), 65536)),
                      headers={**headers, "Transfer-Encoding": "chunked"}, encode_chunked=True)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the server may answer before reading the whole body
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


@pytest.mark.parametrize("size, expected", [(MIB20, 400), (MIB20 + 1, 413)])
@pytest.mark.parametrize("chunked", [False, True], ids=["content-length", "chunked"])
def test_ac30_exact_20_mib_boundary_while_logged_in(stack, size, expected, chunked):
    owner = stack.approved_owner(f"edge-{size}-{int(chunked)}@example.com")
    content_type, body = sized_upload(size)
    headers = {**owner, "Content-Type": content_type}
    if chunked:
        status, raw = post_chunked(stack, "/api/reports", body, headers)
    else:
        status, _, raw = stack.http("POST", "/api/reports", body, headers, timeout=120)
    assert status == expected, raw[:500]
    if expected == 400:
        assert json.loads(raw) == {"error": "File too large (max 5 MB)."}
    assert stack.json("GET", "/api/reports", owner) == []


# ================================================================ health check
def test_contract_backend_container_becomes_healthy(stack):
    deadline = time.monotonic() + 120
    while True:
        health = stack.inspect("backend")["State"].get("Health")
        assert health, "the backend container has no health check"
        if health["Status"] == "healthy":
            return
        assert time.monotonic() < deadline, (health["Status"], health.get("Log", [])[-3:])
        time.sleep(1)


# ================================================================ AC-16
def test_ac16_backend_stopped_gives_503_json_and_the_page_still_loads(stack):
    stack.compose("stop", "backend")
    for method, path in (("GET", "/api/health"), ("POST", "/api/auth/login")):
        status, headers, body = stack.http(method, path)
        assert status == 503, path
        assert headers["content-type"][0].split(";")[0] == "application/json"
        assert json.loads(body) == DOWN_BODY
    assert_page(stack, "/")
    assert_page(stack, "/some/page")
    # the frontend does not need the backend in order to run
    stack.compose("up", "-d", "--no-deps", "--force-recreate", "frontend")
    deadline = time.monotonic() + 30
    while True:
        try:
            assert_page(stack, "/")
            break
        except (OSError, http.client.HTTPException):
            assert time.monotonic() < deadline, "frontend did not start without the backend"
            time.sleep(0.5)
    assert stack.http("GET", "/api/health")[0] == 503


# ================================================================ AC-5
def test_ac5_recreating_frontend_leaves_backend_alone(stack):
    backend, frontend = stack.identity("backend"), stack.identity("frontend")
    stack.compose("up", "-d", "--no-deps", "--force-recreate", "frontend")
    assert stack.identity("frontend")[0] != frontend[0]
    assert stack.identity("backend") == backend
    stack.wait_healthy(30)


def test_ac5_recreating_backend_leaves_frontend_alone_and_is_found_again(stack):
    frontend = stack.identity("frontend")
    old = stack.inspect("backend")
    old_ip = [n["IPAddress"] for n in old["NetworkSettings"]["Networks"].values()]
    network = next(iter(old["NetworkSettings"]["Networks"]))
    holder = f"{stack.name}-ipholder"
    try:
        stack.compose("rm", "-s", "-f", "backend")
        # take up the freed address, so the new backend has to be looked up again
        run(["docker", "run", "-d", "--name", holder, "--network", network,
             stack.images["frontend"]])
        stack.compose("up", "-d", "--no-deps", "backend")
        started = time.monotonic()
        stack.wait_healthy(30)
        assert time.monotonic() - started <= 30
        new = stack.inspect("backend")
        assert new["Id"] != old["Id"]
        assert [n["IPAddress"] for n in new["NetworkSettings"]["Networks"].values()] != old_ip, \
            "test setup: the backend kept its address, so the lookup was not exercised"
        assert stack.identity("frontend") == frontend
    finally:
        run(["docker", "rm", "-f", holder], check=False)


# ================================================================ AC-7
def add_report(stack, tmp_path, email):
    """Store a finished report for `email` without calling Claude: make one on this computer with a
    fake extractor, then insert the same row into the container's database."""
    pytest.importorskip("fastapi")
    import sqlite3

    from test_web_auth import Clock, Env, upload as local_upload

    env = Env(tmp_path / "template.db", Clock(), None)
    made = []  # two owners with a report each: the owner column is the one that follows the id
    for address in ("t1@example.com", "t2@example.com"):
        assert env.signup(email=address).status_code == 201
        conn = sqlite3.connect(env.db)
        conn.execute("UPDATE users SET status = 'approved'")
        conn.commit()
        conn.close()
        c = env.client()
        user = env.login(c, address).json()
        assert local_upload(c).status_code == 202
        conn = sqlite3.connect(env.db)
        conn.row_factory = sqlite3.Row
        newest = conn.execute("SELECT * FROM reports ORDER BY id DESC LIMIT 1").fetchone()
        made.append((dict(newest), user["id"]))
        conn.close()
    report_fields = {"id", "restaurant_name", "restaurant_type", "file_name", "end_date", "days",
                     "status", "error", "review_count", "skipped_count", "created_at",
                     "finished_at", "html"}
    (owner_col,) = [k for k in made[0][0]
                    if k not in report_fields and all(r[k] == uid for r, uid in made)]
    row = made[0][0]
    row.pop("id")
    script = (
        "import json, sqlite3\n"
        f"row = json.loads({json.dumps(json.dumps(row))})\n"
        "c = sqlite3.connect('/data/app.db', timeout=30)\n"
        f"row[{owner_col!r}] = c.execute('SELECT id FROM users WHERE email = ?', "
        f"({email!r},)).fetchone()[0]\n"
        "c.execute('INSERT INTO reports (%s) VALUES (%s)' % (', '.join(row), "
        "', '.join('?' * len(row))), list(row.values()))\n"
        "c.commit()\n")
    stack.exec("backend", "python", "-c", script)


def test_ac7_accounts_and_reports_survive_down_and_up(stack, tmp_path):
    email = "persist@example.com"
    owner = stack.approved_owner(email)
    add_report(stack, tmp_path, email)
    reports = stack.json("GET", "/api/reports", owner)
    assert len(reports) == 1
    status, _, html = stack.http("GET", f"/api/reports/{reports[0]['id']}/html", headers=owner)
    assert status == 200 and b"Harbor Lane" in html

    stack.compose("down", timeout=300)  # without -v: the volume stays
    stack.compose("up", "-d", timeout=600)
    stack.wait_healthy()

    owner = stack.session(email)
    assert stack.json("GET", "/api/reports", owner) == reports
    assert stack.http("GET", f"/api/reports/{reports[0]['id']}/html", headers=owner)[2] == html


# ================================================================ AC-10 / AC-32
def test_ac10_ac32_backup_then_restore_in_containers(stack, tmp_path):
    email = "saved@example.com"
    owner = stack.approved_owner(email)
    add_report(stack, tmp_path, email)
    reports = stack.json("GET", "/api/reports", owner)

    r = stack.exec("backup", "python", "-m", "review_insights.web.backup", "once",
                   "--db", "/data/app.db", "--to", "/backups")
    printed = r.stdout.strip()
    assert re.fullmatch(r"/backups/app-\d{8}-\d{6}\.db", printed), r.stdout
    name = printed.rsplit("/", 1)[1]
    assert (stack.backups / name).is_file(), "the backup did not reach the folder with spaces"

    stack.signup("after-backup@example.com")
    stack.compose("stop", "backend", "backup")
    stack.compose("run", "--rm", "--no-deps", "backup", "python", "-m",
                  "review_insights.web.backup", "restore", f"/backups/{name}",
                  "--db", "/data/app.db")
    stack.compose("up", "-d", timeout=600)
    stack.wait_healthy()

    owner = stack.session(email)
    assert stack.json("GET", "/api/reports", owner) == reports
    assert stack.login("after-backup@example.com")[0] == 401
    kept = stack.exec("backend", "sh", "-c", "ls /data").stdout.split()
    assert any(re.fullmatch(r"app\.db\.before-restore-\d{8}-\d{6}", n) for n in kept), kept


# ================================================================ AC-22 and the images
def test_ac22_inspect_shows_the_api_key_in_backend_only(stack):
    for service in ALWAYS:
        text = json.dumps(stack.inspect(service))
        assert (stack.key in text) == (service == "backend"), service
    for tag in stack.images.values():
        for cmd in (["docker", "image", "inspect", tag],
                    ["docker", "history", "--no-trunc", tag]):
            assert stack.key not in run(cmd).stdout


@pytest.mark.parametrize("service", ["backend", "frontend", "backup"])
def test_ac22_containers_run_as_non_root(stack, service):
    assert stack.exec(service, "id", "-u").stdout.strip() != "0"
    user = stack.inspect(service)["Config"]["User"].split(":")[0]
    assert user not in ("", "0", "root")


def image_files(stack, which, tmp_path):
    """(paths of every file in the image, paths of the files containing SECRET)."""
    name = f"{stack.name}-export-{which}"
    tar = tmp_path / f"{which}.tar"
    try:
        run(["docker", "create", "--name", name, stack.images[which]])
        run(["docker", "export", "-o", tar, name], timeout=600)
    finally:
        run(["docker", "rm", "-f", name], check=False)
    names, leaked = [], []
    with tarfile.open(tar) as t:
        for m in t:
            names.append(m.name)
            if m.isfile() and SECRET.encode() in t.extractfile(m).read():
                leaked.append(m.name)
    tar.unlink()
    return names, leaked


@pytest.mark.parametrize("which", ["backend", "frontend"])
def test_ac22_images_hold_no_local_files_or_tests(stack, tmp_path, which):
    names, leaked = image_files(stack, which, tmp_path)
    assert leaked == []
    ours = re.compile(r"(^|/)(\.env|report\.html|restaurant-messages\.html|test_web_auth\.py|"
                      r"test_backup\.py|auth\.test\.tsx)$")
    assert [n for n in names if ours.search(n)] == []
    assert [n for n in names if "node_modules" in n.split("/")] == []
    assert [n for n in names if re.search(r"\.(tsx|jsx)$", n)] == []
    assert [n for n in names if re.search(r"(^|/)(bin/node|bin/npm)$", n)] == []


def test_contract_no_built_file_name_looks_like_an_advert(stack, tmp_path):
    """specs/admin-dashboard-redesign.md, clarification 8: content blockers hide such files."""
    names, _ = image_files(stack, "frontend", tmp_path)
    built = [n.rsplit("/", 1)[1] for n in names if re.search(r"(^|/)assets/[^/]+$", n)]
    assert [n for n in built if n.endswith(".js")], names[:50]
    assert [n for n in built if re.match(r"(?i)(ad|ads|advert|banner|sponsor|promo)([-_.]|$)", n)] == []


def test_contract_backend_image(stack, tmp_path):
    info = json.loads(run(["docker", "image", "inspect", stack.images["backend"]]).stdout)[0]
    words = (info["Config"].get("Entrypoint") or []) + (info["Config"].get("Cmd") or [])
    assert " ".join(words).endswith("python -m review_insights.web --host 0.0.0.0 --port 8000 "
                                    "--db /data/app.db --secure-cookies")
    assert stack.exec("backend", "python", "-V").stdout.startswith("Python 3.12.")
    listed = stack.exec(
        "backend", "python", "-c",
        "import importlib.metadata as m; print('\\n'.join(d.metadata['Name'] "
        "for d in m.distributions()))").stdout.lower().split()
    assert "fastapi" in listed and "pytest" not in listed
    names, _ = image_files(stack, "backend", tmp_path)
    assert not [n for n in names if n.endswith("index.html") and "site-packages" not in n
                and not n.startswith("usr/")]


def test_contract_frontend_image(stack):
    assert stack.exec("frontend", "caddy", "version").stdout.startswith("v2.")


# ================================================================ AC-6 (builds only, last)
def append(path, text):
    original = path.read_bytes()
    path.write_bytes(original + text.encode())
    return original


def test_ac6_a_change_on_one_side_changes_only_that_image(tmp_path_factory):
    s = Stack(tmp_path_factory.mktemp("ids"))
    try:
        s.guard()
        first = s.build()
        assert s.build() == first, "rebuilding with no change altered an image ID"

        src = s.dir / "frontend" / "src"
        entry = src / "main.tsx"
        if not entry.is_file():
            entry = sorted(src.glob("*.tsx"))[0]
        # a side effect that survives minification
        original = append(entry, "\nconsole.log('rit-ac6-marker');\n")
        second = s.build()
        assert second["frontend"] != first["frontend"]
        assert second["backend"] == first["backend"]
        entry.write_bytes(original)

        before = s.build()
        append(s.dir / "src" / "review_insights" / "__init__.py", "\n# rit-ac6-marker\n")
        after = s.build()
        assert after["backend"] != before["backend"]
        assert after["frontend"] == before["frontend"]
    finally:
        s.cleanup()
