import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SRC = str(_ROOT / "src")
if _SRC in sys.path:
    sys.path.remove(_SRC)
sys.path.insert(0, _SRC)

_TESTS = str(Path(__file__).resolve().parent)
if _TESTS not in sys.path:
    sys.path.insert(0, _TESTS)

import pytest  # noqa: E402


@pytest.fixture
def write_csv(tmp_path):
    """Return a function writing text content (UTF-8) to a CSV under tmp_path."""

    def _write(content, name="reviews.csv"):
        p = tmp_path / name
        p.write_bytes(content.encode("utf-8"))
        return p

    return _write


@pytest.fixture(autouse=True)
def _no_api_key(monkeypatch):
    """Default: no API key in the environment (tests opt in explicitly)."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
