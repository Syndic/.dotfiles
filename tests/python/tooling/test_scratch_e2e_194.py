"""Tests for scratch/e2e_194.py (the #194 end-to-end check's scratch helper)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scratch"))
import e2e_194  # noqa: E402


@pytest.mark.parametrize(("text", "n", "expected"), [
    ("a\nb\nc", 1, ["c"]),
    ("a\nb\nc", 2, ["b", "c"]),
    ("a\nb\nc", 5, ["a", "b", "c"]),
    ("a\nb\n", 1, ["b"]),
    ("", 3, []),
    ("a\nb", 0, []),
])
def test_last_n_lines(text: str, n: int, expected: list[str]) -> None:
    assert e2e_194.last_n_lines(text, n) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("", 0), ("a", 1), ("a\n", 1), ("a\nb", 2), ("a\r\nb\r\n", 2),
])
def test_line_count(text: str, expected: int) -> None:
    assert e2e_194.line_count(text) == expected
