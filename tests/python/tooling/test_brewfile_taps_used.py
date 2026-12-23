"""Every third-party tap in a Brewfile has a fully qualified entry from it.

The homebrew role trusts only qualified `brew`/`cask` entries and their
dependencies, so a tap with none is either unused or used only through
unqualified names the role won't trust. See CLAUDE.md ▸ Conventions
("Third-party Brewfile entries are trusted by the role").
"""
from pathlib import Path
from typing import List

from homebrew_modules import brewfile, load_module

REPO = Path(__file__).resolve().parents[3]
BREWFILES = REPO / "brewfiles"
trust = load_module("trust_brewfile_entries")


def unused_taps(text: str) -> List[str]:
    entries = brewfile.parse_brewfile(text)
    used = {trust.tap_of(e.name).lower() for e in entries
            if e.kind != "tap" and trust.is_third_party(e.name)}
    return [e.name for e in entries
            if e.kind == "tap" and not trust.is_official(e.name) and e.name.lower() not in used]


def test_tap_with_a_qualified_entry_is_used() -> None:
    text = 'tap "acme/tap", "https://example.invalid/acme.git"\nbrew "Acme/Tap/tool"\n'
    assert unused_taps(text) == []


def test_tap_with_only_unqualified_or_commented_entries_is_unused() -> None:
    assert unused_taps('tap "acme/tap"\nbrew "tool"\n# brew "acme/tap/x"\n') == ["acme/tap"]


def test_a_qualified_cask_counts() -> None:
    assert unused_taps('tap "acme/tap"\ncask "acme/tap/app"\n') == []


def test_official_taps_are_exempt() -> None:
    assert unused_taps('tap "homebrew/cask-fonts"\ncask "font-x"\n') == []


def test_repo_brewfiles_use_every_third_party_tap() -> None:
    brewfiles = sorted(BREWFILES.rglob("*.Brewfile"))
    assert brewfiles
    found = [f"{p.relative_to(REPO)}: tap {tap!r} has no qualified brew/cask entry"
             for p in brewfiles for tap in unused_taps(p.read_text())]
    assert not found, "\n".join(found)
