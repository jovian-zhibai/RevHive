"""Enforcement Engine — orchestrates the full governance pipeline.

Called from server/worker.py after the webhook receives a PR event.
Runs: diff parsing → risk analysis → policy evaluation → GitHub checks → audit.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from revhive.governance.audit.models import AuditEntry
from revhive.governance.audit.trail import AuditTrail
from revhive.governance.diff.parser import parse_diff
from revhive.governance.enforcement.checks import GitHubChecksClient
from revhive.governance.policy.engine import PolicyEngine
from revhive.governance.policy.models import PolicyDecision
from revhive.governance.risk.engine import DiffRiskEngine

if TYPE_CHECKING:
    from revhive.governance.config import GovernanceConfig

logger = logging.getLogger(__name__)


class EnforcementEngine:
    """Orchestrates the full governance enforcement pipeline."""

    def __init__(
        self,
        config: GovernanceConfig,
        token: str,
        llm_kwargs: dict | None = None,
    ):
        self.config = config
        self.diff_engine = DiffRiskEngine(config=config)
        self.policy_engine = PolicyEngine(config.governance_policy)
        self.checks_client = GitHubChecksClient(token=token)
        self.audit_trail = AuditTrail()

    async def process_pr(
        self,
        repo: str,
        pr_number: int,
        head_sha: str,
        raw_diff: str,
    ) -> PolicyDecision:
        """Full governance pipeline for a PR.

        1. Parse diff into structured data
        2. Run risk analysis
        3. Evaluate against policy
        4. Create GitHub check run
        5. Post PR comment with risk report
        6. Log to audit trail
        """
        # 1. Parse diff
        structured_diff = parse_diff(raw_diff)
        logger.info(
            "Parsed diff for %s#%d: %d files, +%d/-%d lines",
            repo, pr_number, len(structured_diff.files),
            structured_diff.total_additions, structured_diff.total_deletions,
        )

        # 2. Risk analysis
        risk_report = await self.diff_engine.analyze(structured_diff)
        risk_report.pr_number = pr_number
        risk_report.repo = repo
        logger.info(
            "Risk analysis for %s#%d: %d findings, score=%d, decision=%s",
            repo, pr_number, len(risk_report.findings),
            risk_report.risk_score, risk_report.merge_decision.value,
        )

        # 3. Policy evaluation
        policy_decision = self.policy_engine.evaluate(risk_report)
        logger.info(
            "Policy decision for %s#%d: %s, approvals=%s",
            repo, pr_number, policy_decision.action.value,
            policy_decision.required_approvals,
        )

        # 4. GitHub check run
        try:
            await self.checks_client.create_check_run(
                repo=repo,
                head_sha=head_sha,
                report=risk_report,
            )
        except Exception:
            logger.exception("Failed to create check run for %s#%d", repo, pr_number)

        # 5. Post PR comment
        try:
            from revhive.governance.enforcement.comment import format_pr_comment
            comment_body = format_pr_comment(risk_report)
            await self._post_comment(repo, pr_number, comment_body)
        except Exception:
            logger.exception("Failed to post PR comment for %s#%d", repo, pr_number)

        # 6. Audit trail
        self.audit_trail.log(AuditEntry(
            repo=repo,
            pr_number=pr_number,
            head_sha=head_sha,
            merge_decision=policy_decision.action.value,
            risk_score=risk_report.risk_score,
            finding_count=len(risk_report.findings),
            required_approvals=policy_decision.required_approvals,
            deterministic_count=risk_report.deterministic_count,
            llm_count=risk_report.llm_count,
        ))

        return policy_decision

    async def _post_comment(self, repo: str, pr_number: int, body: str) -> None:
        """Post a governance report as a PR comment via GitHub API."""
        import httpx
        url = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments"
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {self.checks_client.token}",
                    "Accept": "application/vnd.github+json",
                },
                json={"body": body},
            )
            resp.raise_for_status()
