"""Deterministic merge governance for RevHive.

This stack answers a different question than the review agents do:

    review agents  → "what is wrong with this code?"   (LLM, advisory)
    governance     → "may this change merge at all?"   (rules, enforced)

Pipeline: diff → deterministic guards → risk score → policy → GitHub check
run + PR comment → audit trail. No LLM call, so it costs nothing per PR and
its verdict is reproducible — which is what a compliance review needs.

Everything here is import-safe without an API key: importing this package
never constructs a model client.
"""

from revhive.governance.config import GovernanceConfig
from revhive.governance.diff.parser import parse_diff
from revhive.governance.policy.engine import PolicyEngine
from revhive.governance.risk.engine import DiffRiskEngine

__all__ = [
    "GovernanceConfig",
    "DiffRiskEngine",
    "PolicyEngine",
    "parse_diff",
]

__version__ = "1.0.0"
