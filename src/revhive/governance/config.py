"""Governance configuration for RevHive.

Deliberately standalone from the review pipeline: the governance stack
(deterministic guards → policy → enforcement) only needs a policy object,
an ignore list and the raw custom-guard definitions. It does not import
the agent framework, so it can be used from the CLI, from the server
worker, or from a GitHub Action without loading any LLM code.

Config file: ``.revhive-governance.yml`` in the working directory.
``.mergewall.yml`` is still read as a fallback so repositories that
already adopt the standalone RevHive package keep working unchanged.
"""

from __future__ import annotations

import fnmatch
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from revhive.governance.policy.models import (
    GovernancePolicy,
    PathRule,
    PolicyAction,
    ThresholdRule,
)

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_FILENAMES = (".revhive-governance.yml", ".mergewall.yml")


@dataclass
class GovernanceConfig:
    """Everything the governance stack reads from YAML."""

    model: str | None = None
    ignore: list[str] = field(default_factory=list)
    governance_policy: GovernancePolicy = field(
        default_factory=GovernancePolicy
    )
    # Raw ``custom_guards`` list, consumed by risk.guards.plugin.
    _raw_custom_guards: list = field(default_factory=list)

    @property
    def governance_mode(self) -> bool:
        return self.governance_policy.mode == "governance"

    def should_ignore(self, file_path: str) -> bool:
        """Return *True* if *file_path* matches any ignore pattern.

        Patterns use gitignore-ish semantics: ``*`` stops at a path separator,
        ``**`` crosses them, ``**/x/**`` matches any path containing an ``x``
        directory. A pattern without a slash is also matched against the
        basename, so ``*.md`` ignores ``docs/a.md``.
        """
        normalized = file_path.replace("\\", "/")
        basename = normalized.rsplit("/", 1)[-1]

        for pat in self.ignore:
            if "/" not in pat:
                if fnmatch.fnmatch(basename, pat):
                    return True
                continue
            if _glob_to_regex(pat).match(normalized):
                return True

        return False

    # ---- constructors ----

    @classmethod
    def from_dict(cls, raw: dict | None) -> GovernanceConfig:
        """Build a config from an already-parsed YAML mapping."""
        if not isinstance(raw, dict):
            return cls()

        ignore: list[str] = []
        raw_ignore = raw.get("ignore", [])
        if isinstance(raw_ignore, list):
            ignore = [str(p) for p in raw_ignore]

        raw_guards = raw.get("custom_guards", [])
        if not isinstance(raw_guards, list):
            raw_guards = []

        return cls(
            model=raw.get("model"),
            ignore=ignore,
            governance_policy=_parse_governance(raw.get("governance", {})),
            _raw_custom_guards=raw_guards,
        )

    @classmethod
    def load(cls, path: str | Path | None = None) -> GovernanceConfig:
        """Load the governance config, falling back to defaults.

        Never raises: a missing or malformed file yields a default config so
        callers never have to handle ``None``.
        """
        resolved = Path(path) if path else _find_config_file()
        if resolved is None:
            return cls()

        try:
            raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            logger.warning(
                "Cannot read governance config %s: %s — using defaults",
                resolved,
                exc,
            )
            return cls()

        if not isinstance(raw, dict):
            return cls()

        # Validate when the file is the governance config itself.
        try:
            from revhive.governance.policy.validator import (
                validate_config_dict,
            )

            validate_config_dict(raw, resolved)
        except Exception as exc:  # noqa: BLE001 — validation is advisory here
            logger.warning("Governance config %s: %s", resolved, exc)

        cfg = cls.from_dict(raw)
        logger.debug("Loaded governance config from %s", resolved)
        return cfg


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a gitignore-ish glob into an anchored regex.

    ``*`` never crosses a ``/``; ``**`` does. ``**/`` at the start is optional
    so ``**/*.md`` also matches a root-level ``README.md``.
    """
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def _find_config_file() -> Path | None:
    """Return the first existing config file in CWD, or ``None``."""
    for name in DEFAULT_CONFIG_FILENAMES:
        candidate = Path.cwd() / name
        if candidate.is_file():
            return candidate
    return None


def _parse_governance(raw: dict | None) -> GovernancePolicy:
    """Parse the ``governance`` section of the YAML into a policy object."""
    if not raw or not isinstance(raw, dict):
        return GovernancePolicy()

    try:
        mode = raw.get("mode", "governance")
        min_confidence = float(raw.get("min_confidence", 0.7))
        default_action = PolicyAction(raw.get("default_action", "allow"))
    except (ValueError, TypeError) as exc:
        logger.warning("Invalid governance section (%s) — using defaults", exc)
        return GovernancePolicy()

    path_rules: list[PathRule] = []
    for pr in raw.get("path_rules") or []:
        if not isinstance(pr, dict):
            continue
        try:
            path_rules.append(
                PathRule(
                    paths=pr.get("paths", ["**"]),
                    risk_categories=pr.get("risk_categories", ["*"]),
                    min_level=pr.get("min_level", "high"),
                    action=PolicyAction(pr.get("action", "block")),
                    require_approval_from=pr.get("require_approval_from", []),
                )
            )
        except (ValueError, TypeError) as exc:
            logger.warning("Skipping invalid path rule %s: %s", pr, exc)

    threshold_rules: list[ThresholdRule] = []
    for tr in raw.get("threshold_rules") or []:
        if not isinstance(tr, dict):
            continue
        try:
            threshold_rules.append(
                ThresholdRule(
                    min_score=tr.get("min_score", 0),
                    action=PolicyAction(
                        tr.get("action", "require_approval")
                    ),
                    require_approval_from=tr.get("require_approval_from", []),
                )
            )
        except (ValueError, TypeError) as exc:
            logger.warning("Skipping invalid threshold rule %s: %s", tr, exc)

    return GovernancePolicy(
        mode=mode,
        path_rules=path_rules,
        threshold_rules=threshold_rules,
        default_action=default_action,
        min_confidence=min_confidence,
    )
