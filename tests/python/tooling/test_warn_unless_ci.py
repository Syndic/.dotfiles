"""tools/warn_unless_ci.py: checks that can't fix files warn locally and fail in CI.
See CLAUDE.md "Lint"."""

import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[3] / "tools"
sys.path.insert(0, str(TOOLS))
from warn_unless_ci import main  # noqa: E402

PASS = [sys.executable, "-c", "print('tool output'); raise SystemExit(0)"]
FAIL = [sys.executable, "-c", "print('tool finding'); raise SystemExit(3)"]


@pytest.mark.parametrize(
    ("argv", "environ", "expected"),
    [
        pytest.param(PASS, {}, 0, id="pass-local"),
        pytest.param(PASS, {"CI": "true"}, 0, id="pass-ci"),
        pytest.param(FAIL, {}, 0, id="fail-local-warns"),
        pytest.param(FAIL, {"CI": ""}, 0, id="fail-empty-ci-is-local"),
        pytest.param(FAIL, {"CI": "true"}, 3, id="fail-ci-keeps-the-code"),
        pytest.param(FAIL, {"CI": "1"}, 3, id="fail-any-nonempty-ci"),
    ],
)
def test_exit_code(argv, environ, expected) -> None:
    assert main(argv, environ) == expected


def test_local_failure_passes_output_through_and_warns(capfd) -> None:
    main(FAIL, {})
    out, err = capfd.readouterr()
    assert "tool finding" in out
    assert "warning:" in err and "exited 3" in err


def test_passing_tool_prints_no_warning(capfd) -> None:
    main(PASS, {})
    out, err = capfd.readouterr()
    assert "tool output" in out
    assert err == ""


@pytest.mark.parametrize("environ", [{}, {"CI": "true"}], ids=["local", "ci"])
def test_a_tool_that_cannot_start_fails_everywhere(environ, capfd) -> None:
    """A missing tool is a broken setup, not a finding, so it never just warns."""
    assert main(["no-such-tool-for-warn-unless-ci"], environ) == 127
    assert "can't run no-such-tool-for-warn-unless-ci" in capfd.readouterr().err


def test_no_command_is_a_usage_error() -> None:
    assert main([], {}) == 2


@pytest.mark.parametrize(("ci", "expected"), [("", 0), ("true", 3)], ids=["local", "ci"])
def test_script_reads_ci_from_its_environment(ci, expected) -> None:
    result = subprocess.run(
        [sys.executable, str(TOOLS / "warn_unless_ci.py"), *FAIL],
        env={"CI": ci},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == expected
    assert "tool finding" in result.stdout
