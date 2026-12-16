"""The registry tag for the image this directory's Dockerfile builds.

Usage: python3 roles/homebrew/molecule/image_tag.py >> "$GITHUB_OUTPUT"

Prints `value=<tag>`, a GitHub Actions output line, for the publish workflow. tests/run imports
`tag` to pick the image to pull. Who publishes and pulls it: CLAUDE.md "Homebrew molecule
scenarios". Changing the tag's format orphans every published image.

Standard library only: it runs on the runner's own `python3`.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parent / "Dockerfile"


def tag(dockerfile: Path) -> str:
    """`dockerfile-` plus the first 12 hex digits of the file's sha256. Raises OSError if it
    can't be read."""
    return "dockerfile-" + hashlib.sha256(dockerfile.read_bytes()).hexdigest()[:12]


def main() -> int:
    print(f"value={tag(DOCKERFILE)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
