"""Loads the homebrew role's modules and runs their real main() against a fake `brew`."""
import importlib
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Callable, List, Tuple

import ansible.module_utils
import pytest
from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.testing import patch_module_args

ROLE = Path(__file__).resolve().parents[3] / "roles" / "homebrew"

# Ansible resolves a role's module_utils/ as part of `ansible.module_utils`.
ansible.module_utils.__path__.append(str(ROLE / "module_utils"))
brewfile = importlib.import_module("ansible.module_utils.brewfile")


def load_module(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROLE / "library" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_main(module: ModuleType, text: str, brew: Callable[[List[str]], Tuple[int, str, str]],
             monkeypatch, capsys, tmp_path: Path, brew_found: bool = True) -> Tuple[int, dict]:
    """Run `module` on a Brewfile holding `text`; return its exit code and result.

    `brew` stands in for AnsibleModule.run_command: argv without the `brew`, to (rc, stdout, stderr).
    With `brew_found` false, the module finds no `brew` on PATH."""
    def run_command(self, args, **kwargs):
        assert args[0] == "brew"
        return brew(args[1:])

    path = tmp_path / "Brewfile"
    path.write_text(text)
    monkeypatch.setattr(AnsibleModule, "run_command", run_command)
    monkeypatch.setattr(
        AnsibleModule, "get_bin_path", lambda self, name: f"/fake/{name}" if brew_found else None)
    with patch_module_args({"brewfile": str(path)}), pytest.raises(SystemExit) as exited:
        module.main()
    return exited.value.code, json.loads(capsys.readouterr().out)
