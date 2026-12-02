"""Tests for the governance config loader and the ignore matcher."""

from pathlib import Path

import pytest

from revhive.governance.config import GovernanceConfig, _glob_to_regex

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "revhive-governance.yml"


def _cfg(ignore):
    return GovernanceConfig(ignore=ignore)


@pytest.mark.parametrize(
    "pattern,path,expected",
    [
        # A trailing ** matches everything below that directory.
        ("docs/**", "docs/a.md", True),
        ("docs/**", "docs/nested/a.md", True),
        ("docs/**", "src/a.py", False),
        # A leading **/ is optional, so root-level files match too.
        ("**/*.md", "a.md", True),
        ("**/*.md", "docs/a.md", True),
        ("**/*.md", "docs/a.py", False),
        # **/x/** matches any depth — this is the case the old matcher
        # got wrong: it returned True for every path in the repository.
        ("**/testdata/**", "src/testdata/x.bin", True),
        ("**/testdata/**", "testdata/x.bin", True),
        ("**/testdata/**", "src/a.py", False),
        ("**/node_modules/**", "a/node_modules/b/c.js", True),
        # * must not cross a path separator.
        ("src/*.py", "src/a.py", True),
        ("src/*.py", "src/sub/a.py", False),
        # ? matches one character.
        ("src/?.py", "src/a.py", True),
        ("src/?.py", "src/ab.py", False),
    ],
)
def test_glob_semantics(pattern, path, expected):
    assert bool(_glob_to_regex(pattern).match(path)) is expected


def test_should_ignore_any_of_the_patterns():
    cfg = _cfg(["docs/**", "**/*.lock"])
    assert cfg.should_ignore("docs/readme.txt") is True
    assert cfg.should_ignore("poetry.lock") is True
    assert cfg.should_ignore("src/main.py") is False


def test_pattern_without_slash_matches_basename():
    cfg = _cfg(["*.md"])
    assert cfg.should_ignore("docs/a.md") is True
    assert cfg.should_ignore("README.md") is True
    assert cfg.should_ignore("src/a.py") is False


def test_empty_config_ignores_nothing():
    assert GovernanceConfig().should_ignore("anything.py") is False


def test_windows_separators_are_normalised():
    cfg = _cfg(["docs/**"])
    assert cfg.should_ignore("docs\\a.md") is True


def test_example_config_parses():
    cfg = GovernanceConfig.load(EXAMPLE)
    policy = cfg.governance_policy

    assert policy.mode == "governance"
    assert len(policy.path_rules) == 3
    assert len(policy.threshold_rules) == 3
    assert len(cfg._raw_custom_guards) == 2
    assert cfg.ignore == ["docs/**", "**/*.md", "**/testdata/**", "**/*.lock"]

    # The example ignores markdown and docs, but not source files.
    assert cfg.should_ignore("docs/index.md") is True
    assert cfg.should_ignore("src/revhive/main.py") is False


def test_missing_config_file_falls_back_to_defaults(tmp_path):
    cfg = GovernanceConfig.load(tmp_path / "nope.yml")
    assert cfg.governance_policy.mode == "governance"
    assert cfg.ignore == []


def test_broken_yaml_falls_back_to_defaults(tmp_path):
    path = tmp_path / "bad.yml"
    path.write_text("governance: [unclosed\n", encoding="utf-8")
    cfg = GovernanceConfig.load(path)
    assert cfg.governance_policy.mode == "governance"


def test_invalid_rule_is_skipped_not_fatal(tmp_path):
    path = tmp_path / "cfg.yml"
    path.write_text(
        """
governance:
  path_rules:
    - paths: ["src/**"]
      action: not_a_real_action
    - paths: ["db/**"]
      action: block
""",
        encoding="utf-8",
    )
    cfg = GovernanceConfig.load(path)
    assert len(cfg.governance_policy.path_rules) == 1
    assert cfg.governance_policy.path_rules[0].paths == ["db/**"]
