"""roles/homebrew/molecule/image_tag.py: the content-addressed tag CI pulls and the publish
workflow pushes. See CLAUDE.md "Homebrew molecule scenarios"."""

import hashlib
import subprocess
import sys
from pathlib import Path

IMAGE_DIR = Path(__file__).resolve().parents[3] / "roles" / "homebrew" / "molecule"
sys.path.insert(0, str(IMAGE_DIR))

from image_tag import DOCKERFILE, tag  # noqa: E402


def test_tag_is_dockerfile_plus_the_first_12_hex_of_the_sha256(tmp_path):
    """The format published images are tagged with; changing it orphans them all."""
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_bytes(b"FROM scratch\n")
    assert hashlib.sha256(b"FROM scratch\n").hexdigest().startswith("bb57c7da220a")
    assert tag(dockerfile) == "dockerfile-bb57c7da220a"


def test_tag_changes_when_the_dockerfile_does(tmp_path):
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("FROM scratch\n")
    first = tag(dockerfile)
    dockerfile.write_text("FROM scratch\nLABEL x=y\n")
    assert tag(dockerfile) != first


def test_script_hashes_the_dockerfile_beside_it():
    assert DOCKERFILE == IMAGE_DIR / "Dockerfile"


def test_script_prints_a_github_output_line_from_any_cwd(tmp_path):
    """The publish workflow appends stdout to $GITHUB_OUTPUT as-is."""
    out = subprocess.run(
        [sys.executable, str(IMAGE_DIR / "image_tag.py")],
        cwd=tmp_path, check=True, capture_output=True, text=True,
    ).stdout
    assert out == f"value={tag(IMAGE_DIR / 'Dockerfile')}\n"
