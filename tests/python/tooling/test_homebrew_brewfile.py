"""roles/homebrew/module_utils/brewfile.py, the parser the homebrew role's modules share."""
from homebrew_modules import brewfile


def parse(text: str) -> list:
    return [tuple(entry) for entry in brewfile.parse_brewfile(text)]


def test_reads_taps_formulae_and_casks_in_order():
    text = 'tap "acme/tap"\nbrew "jq"\ncask "firefox"\nbrew "acme/tap/tool"\n'
    assert parse(text) == [
        ("tap", "acme/tap", None),
        ("formula", "jq", None),
        ("cask", "firefox", None),
        ("formula", "acme/tap/tool", None),
    ]


def test_reads_a_taps_remote():
    assert parse('tap "acme/tap", "https://example.invalid/acme.git"\n') == [
        ("tap", "acme/tap", "https://example.invalid/acme.git")]


def test_reads_indented_lines_and_ignores_options_and_trailing_comments():
    text = '  brew "jq", args: ["HEAD"]\n\tcask  "app", greedy: true # why\n'
    assert parse(text) == [("formula", "jq", None), ("cask", "app", None)]


def test_skips_comments_blanks_and_other_directives():
    text = '# brew "commented"\n\nmas "Xcode", id: 497799835\nbrewery "x"\nvscode "ms.python"\n'
    assert parse(text) == []
