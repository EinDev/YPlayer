"""Tests für die Typprüfung (tools/typecheck.py, mypy-baseline.txt)."""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _read(name):
    return (REPO_ROOT / name).read_text(encoding="utf-8")


def test_mypy_baseline_lists_only_yplayer_py():
    lines = _read("mypy-baseline.txt").splitlines()
    assert lines == sorted(lines)
    for line in lines:
        assert line.startswith("YPlayer.py:0: error: "), line
        assert re.search(r"\[[a-z-]+\]$", line), line
