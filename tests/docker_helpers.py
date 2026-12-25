"""Shared by test_docker_config.py and test_docker_live.py: run docker compose on a temporary copy
of the compose file, with an environment scrubbed of anything that could change its values."""
import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_DROP = ("ANTHROPIC_", "TUNNEL_", "BACKUP_DIR", "APP_PORT", "COMPOSE_")


def scrubbed_env():
    return {k: v for k, v in os.environ.items() if not k.startswith(_DROP)}


def has_compose():
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "compose", "version"], capture_output=True,
                          timeout=60).returncode == 0


def run(args, *, cwd=None, timeout=120, check=True):
    r = subprocess.run([str(a) for a in args], cwd=cwd, env=scrubbed_env(), capture_output=True,
                       text=True, timeout=timeout)
    if check:
        assert r.returncode == 0, f"{' '.join(map(str, args))}\n{r.stdout[-3000:]}\n{r.stderr[-6000:]}"
    return r


def project_file(name):
    path = ROOT / name
    assert path.is_file(), f"{name} is missing"
    return path


def write_env(folder, **values):
    (folder / ".env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))


def resolved(result):
    return json.loads(result.stdout)


def command_words(value):
    """A compose or image command (list, string or None) as a list of words."""
    if value is None:
        return []
    return value.split() if isinstance(value, str) else list(value)
