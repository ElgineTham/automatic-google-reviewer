"""Docker deployment spec: everything checkable without running containers (AC-11, 12, 21, 32 and
the contract). compose.yaml is copied to a temporary folder with a made-up .env, so the project's
real .env is never read."""
import re
import shutil
import uuid

import pytest

from docker_helpers import (
    command_words, has_compose, project_file, resolved, run, write_env,
)

KEY = "sk-ant-test-FAKE-rit-config"
TOKEN = "rit-fake-tunnel-token"
ALWAYS = {"frontend", "backend", "backup"}

needs_compose = pytest.mark.skipif(not has_compose(),
                                   reason="the `docker compose` command is not available")


@pytest.fixture
def compose(tmp_path):
    """compose(*args, env={...}, check=True) on a temporary copy of compose.yaml."""
    folder = tmp_path / "proj"
    folder.mkdir()
    project = "rit-config-" + uuid.uuid4().hex[:8]

    def go(*args, env=None, check=True):
        shutil.copy(project_file("compose.yaml"), folder / "compose.yaml")
        write_env(folder, **({"ANTHROPIC_API_KEY": KEY} if env is None else env))
        return run(["docker", "compose", "-p", project, *args], cwd=folder, check=check)

    go.folder = folder
    return go


def config(compose, *profiles, env=None):
    flags = [x for p in profiles for x in ("--profile", p)]
    return resolved(compose(*flags, "config", "--format", "json", env=env))


def mounts(service):
    return {(v["type"], v["target"]): v["source"] for v in service.get("volumes", [])}


# ================================================================ services and images
@needs_compose
def test_ac1_default_services_have_no_tunnel(compose):
    assert set(config(compose)["services"]) == ALWAYS


@needs_compose
@pytest.mark.parametrize("profile, added", [("trial", "tunnel-trial"), ("online", "tunnel")])
def test_ac11_each_profile_adds_only_its_tunnel(compose, profile, added):
    env = {"ANTHROPIC_API_KEY": KEY, "TUNNEL_TOKEN": TOKEN}
    cfg = config(compose, profile, env=env)
    assert set(cfg["services"]) == ALWAYS | {added}
    assert cfg["services"][added]["profiles"] == [profile]


@needs_compose
def test_contract_images_and_build_contexts(compose):
    s = config(compose)["services"]
    assert s["frontend"]["image"].split(":")[0] == "review-insights-frontend"
    assert s["backend"]["image"].split(":")[0] == "review-insights-backend"
    assert s["backup"]["image"] == s["backend"]["image"]
    root = compose.folder.resolve()
    from pathlib import Path
    assert Path(s["backend"]["build"]["context"]).resolve() == root
    assert Path(s["frontend"]["build"]["context"]).resolve() == root / "frontend"
    assert s["backend"]["build"].get("dockerfile", "Dockerfile") == "Dockerfile"
    assert s["frontend"]["build"].get("dockerfile", "Dockerfile") == "Dockerfile"


@needs_compose
def test_contract_tunnels(compose):
    env = {"ANTHROPIC_API_KEY": KEY, "TUNNEL_TOKEN": TOKEN}
    s = config(compose, "online", "trial", env=env)["services"]
    image = s["tunnel"]["image"]
    assert image.startswith("cloudflare/cloudflared:")
    assert image.split(":", 1)[1] not in ("", "latest")
    assert s["tunnel-trial"]["image"] == image

    def words(name):
        return [w for w in command_words(s[name].get("command"))
                if w not in ("cloudflared", "--no-autoupdate")]

    assert words("tunnel") == ["tunnel", "run"]
    assert words("tunnel-trial") == ["tunnel", "--url", "http://frontend:8080"]


# ================================================================ ports, volumes, restart, logs
@needs_compose
@pytest.mark.parametrize("extra, port", [({}, "8000"), ({"APP_PORT": "8765"}, "8765")])
def test_ac21_only_frontend_publishes_and_only_on_loopback(compose, extra, port):
    env = {"ANTHROPIC_API_KEY": KEY, "TUNNEL_TOKEN": TOKEN, **extra}
    s = config(compose, "online", "trial", env=env)["services"]
    for name, service in s.items():
        if name != "frontend":
            assert not service.get("ports"), name
        assert service.get("network_mode") != "host", name
    (p,) = s["frontend"]["ports"]
    assert (p.get("host_ip"), str(p["published"]), p["target"], p.get("protocol", "tcp")) == (
        "127.0.0.1", port, 8080, "tcp")


@needs_compose
def test_contract_data_volume_and_default_backup_folder(compose):
    cfg = config(compose)
    s = cfg["services"]
    assert mounts(s["backend"]) == {("volume", "/data"): "app-data"}
    backup = mounts(s["backup"])
    assert backup.pop(("volume", "/data")) == "app-data"
    assert set(backup) == {("bind", "/backups")}
    from pathlib import Path
    assert Path(backup[("bind", "/backups")]).resolve() == compose.folder.resolve() / "backups"
    assert mounts(s["frontend"]) == {}
    assert "app-data" in cfg["volumes"]


@needs_compose
def test_ac32_backup_dir_with_spaces(compose, tmp_path):
    folder = tmp_path / "My Cloud Folder" / "restaurant backups"
    folder.mkdir(parents=True)
    s = config(compose, env={"ANTHROPIC_API_KEY": KEY, "BACKUP_DIR": str(folder)})["services"]
    assert mounts(s["backup"])[("bind", "/backups")] == str(folder)
    for name in ("frontend", "backend"):
        assert str(folder) not in mounts(s[name]).values()


@needs_compose
def test_contract_restart_and_log_rotation_on_every_service(compose):
    env = {"ANTHROPIC_API_KEY": KEY, "TUNNEL_TOKEN": TOKEN}
    for name, service in config(compose, "online", "trial", env=env)["services"].items():
        assert service.get("restart") == "unless-stopped", name
        logging = service.get("logging") or {}
        assert logging.get("driver") == "json-file", name
        assert logging.get("options") == {"max-size": "10m", "max-file": "3"}, name


@needs_compose
def test_contract_backup_command(compose):
    b = config(compose)["services"]["backup"]
    words = command_words(b.get("entrypoint")) + command_words(b.get("command"))
    text = " ".join(words)
    assert "review_insights.web.backup loop" in text
    assert "--db /data/app.db" in text
    assert "--to /backups" in text


@needs_compose
def test_contract_health_check_and_frontend_does_not_wait_for_it(compose):
    s = config(compose)["services"]
    check = s["backend"]["healthcheck"]
    assert not check.get("disable")
    assert "/api/health" in " ".join(command_words(check["test"]))
    dep = (s["frontend"].get("depends_on") or {}).get("backend", {})
    assert dep.get("condition") != "service_healthy"


# ================================================================ secrets
@needs_compose
def test_ac22_api_key_goes_to_backend_only(compose):
    env = {"ANTHROPIC_API_KEY": KEY, "TUNNEL_TOKEN": TOKEN}
    s = config(compose, "online", "trial", env=env)["services"]
    assert s["backend"]["environment"]["ANTHROPIC_API_KEY"] == KEY
    assert [n for n, v in s.items() if KEY in repr(v)] == ["backend"]


@needs_compose
def test_contract_tunnel_token_goes_to_tunnel_only(compose):
    env = {"ANTHROPIC_API_KEY": KEY, "TUNNEL_TOKEN": TOKEN}
    s = config(compose, "online", "trial", env=env)["services"]
    assert [n for n, v in s.items() if TOKEN in repr(v)] == ["tunnel"]


@needs_compose
@pytest.mark.parametrize("profiles", [(), ("trial",)])
def test_contract_tunnel_token_not_needed_without_online(compose, profiles):
    r = compose(*[x for p in profiles for x in ("--profile", p)], "config", "--quiet")
    assert r.returncode == 0


@needs_compose
@pytest.mark.parametrize("env", [{}, {"ANTHROPIC_API_KEY": ""}], ids=["missing", "empty"])
@pytest.mark.parametrize("args", [("config",), ("--dry-run", "up", "-d")], ids=["config", "up"])
def test_ac12_missing_or_empty_api_key_fails_and_names_it(compose, env, args):
    r = compose(*args, env=env, check=False)
    assert r.returncode != 0, r.stdout[-2000:]
    assert "ANTHROPIC_API_KEY" in r.stderr


# ================================================================ committed files and guide
def test_contract_env_example():
    lines = project_file(".env.example").read_text(encoding="utf-8").splitlines()
    values = {}
    for i, line in enumerate(lines):
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            value, _, inline = value.partition("#")
            values[key.strip()] = value.strip()
            above = i > 0 and lines[i - 1].lstrip().startswith("#")
            assert above or inline.strip(), f"{key} has no comment"
    assert values == {"ANTHROPIC_API_KEY": "", "TUNNEL_TOKEN": "", "BACKUP_DIR": "./backups",
                      "APP_PORT": "8000"}


def test_contract_gitignore_covers_env_and_backups():
    lines = {ln.strip() for ln in project_file(".gitignore").read_text().splitlines()}
    assert lines & {".env", "/.env"}, ".env is not ignored"
    assert lines & {"backups/", "/backups/", "backups", "/backups"}, "backups/ is not ignored"


def test_contract_guide_covers_the_listed_topics_and_readme_links_to_it():
    guide = project_file("docs/laptop-setup.md").read_text(encoding="utf-8").lower()
    for word in ("windows 11", "docker desktop", "sign", ".env", "create-admin", "restore",
                 "trial", "online", "backup_dir", "frontend", "backend", "windows update",
                 "offline", "spending", "email", "review"):
        assert word in guide, f"the guide does not mention {word!r}"
    assert "docs/laptop-setup.md" in project_file("README.md").read_text(encoding="utf-8")


# ================================================================ Clarification 8
def guide_parts():
    """(headings as (line number, level, text), fenced code blocks as (line number, text), lines)"""
    lines = project_file("docs/laptop-setup.md").read_text(encoding="utf-8").splitlines()
    headings, blocks, fence, start, body = [], [], None, 0, []
    for i, line in enumerate(lines):
        mark = re.match(r"\s*(```+|~~~+)", line)
        if fence:
            if mark and mark.group(1).startswith(fence):
                blocks.append((start, "\n".join(body)))
                fence = None
            else:
                body.append(line)
        elif mark:
            fence, start, body = mark.group(1), i, []
        elif (h := re.match(r"(#{1,6})\s+(.*)", line)):
            headings.append((i, len(h.group(1)), h.group(2)))
    assert fence is None, "unclosed code block"
    return headings, blocks, lines


def test_clarification8_never_two_up_commands_in_one_code_block():
    up = re.compile(r"docker[ -]compose\b[^\n&;|#]*?\s(up)(?![\w-])")
    _, blocks, _ = guide_parts()
    counts = {line + 1: len(up.findall(re.sub(r"[\\`]\n\s*", " ", text)))
              for line, text in blocks}
    assert any(counts.values()), "no `docker compose ... up` command found in any code block"
    assert {line: n for line, n in counts.items() if n > 1} == {}


def test_clarification8_recovery_on_a_new_laptop():
    headings, blocks, lines = guide_parts()
    found = [(i, level) for i, level, text in headings
             if re.search(r"\b(new|another|replacement)\b.*\b(laptop|computer|pc)\b", text, re.I)]
    assert found, "no section about a new laptop"
    start, level = found[0]
    end = next((i for i, lv, _ in headings if i > start and lv <= level), len(lines))
    section = " ".join(lines[start:end]).lower()
    assert "backup" in section and "restore" in section
    assert re.search(r"\bbefore\b[^.]*\b(account|admin)|\b(account|admin)[^.]*\bbefore\b",
                     section), "does not say to restore before creating any account"
    code = "\n".join(text for i, text in blocks if start < i < end)
    restore = re.search(r"\brestore\b", code)
    assert restore, "no restore command in the section"
    assert "create-admin" not in code[:restore.start()]
