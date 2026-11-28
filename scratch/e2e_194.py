"""Scratch helper for the #194 end-to-end check. Not for merging."""


def last_n_lines(text: str, n: int) -> list[str]:
    """Return the last `n` lines of `text`, or every line if it has fewer."""
    # [-0:] would return every line, hence the guard.
    return text.splitlines()[-n:] if n > 0 else []


def line_count(text: str) -> int:
    """Return how many lines `text` has."""
    return len(text.splitlines())
