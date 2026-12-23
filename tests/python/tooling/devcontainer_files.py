"""The devcontainer's config and post-create commands, shared by the tooling tests."""
import json
import sys
from pathlib import Path
from unittest import mock

DEVCONTAINER = Path(__file__).resolve().parents[3] / ".devcontainer"
sys.path.insert(0, str(DEVCONTAINER))
import post_create  # noqa: E402
from regenerate_devcontainer_lock import _strip_jsonc  # noqa: E402


def devcontainer_config() -> dict:
    return json.loads(_strip_jsonc((DEVCONTAINER / "devcontainer.json").read_text()))


def post_create_commands() -> list[list[str]]:
    """Every argv post_create.py runs, in start order, without running any. The two venv builds
    are parallel, so their commands can interleave."""
    commands: list[list[str]] = []
    with (
        mock.patch.object(post_create, "run", lambda *argv: commands.append(list(argv))),
        mock.patch.object(post_create, "unset_redundant_hooks_path"),
    ):
        post_create.main()
    return commands
