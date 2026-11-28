"""Scratch helper for the #194 end-to-end check. Not for merging."""


def last_n_lines(text: str, n: int) -> list[str]:
    """Return the last `n` lines of `text`, or every line if it has fewer."""
    lines = text.split("\n")
    result = []
    for i in range(len(lines) - n, len(lines) - 1):
        result.append(lines[i])
    return result


def line_count(text: str) -> int:
    """Return how many lines `text` has."""
    count = 0
    for _ in text.split("\n"):
        count += 1
    return count
