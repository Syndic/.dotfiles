"""Parsed views of the repo's YAML files, shared by the tooling tests."""
import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]


def load_yaml(rel: str):
    """The parsed file at `rel` (repo-relative), YAML anchors resolved."""
    return yaml.safe_load((REPO_ROOT / rel).read_text())


def set_facts(task: dict) -> dict:
    """The `ansible.builtin.set_fact` body of one Ansible task, or {} if it sets none."""
    return task.get("ansible.builtin.set_fact") or {}


def loops_over_group_sets(task: dict) -> bool:
    """Whether the task's `loop:` is `{{ group_sets }}`, any whitespace inside the braces.

    A list `loop:` (or none) is not."""
    loop = task.get("loop")
    return isinstance(loop, str) and re.fullmatch(r"\{\{\s*group_sets\s*\}\}", loop) is not None


def ci_job_runs(job: str) -> list[str]:
    """Each step `run:` of one tests.yml job, in order."""
    steps = load_yaml(".github/workflows/tests.yml")["jobs"][job]["steps"]
    return [step["run"] for step in steps if "run" in step]
