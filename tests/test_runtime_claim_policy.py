"""Tests for the runtime-claim policy.

The failure these guard against is real and public: a review claimed a keyword
argument "is non-standard and raises TypeError in most production environments".
It was CRITICAL, specific, checkable — and wrong. A reader tested it within
minutes. The policy does not try to decide truth; it refuses to let an unverified
runtime claim keep CRITICAL/HIGH.
"""

from revhive.agents.base import BaseReviewAgent, ReviewFinding, Severity
from revhive.utils.claims import looks_like_runtime_claim, repro_is_pinned


class _StubAgent(BaseReviewAgent):
    def get_system_prompt(self) -> str:
        return "stub"

    def get_review_focus(self) -> str:
        return "stub"


def _agent():
    # __init__ builds LLM clients; the policy and the parser only need the name.
    agent = object.__new__(_StubAgent)
    agent.name = "logic"
    return agent


def _finding(**kwargs) -> ReviewFinding:
    base = {
        "agent": "logic",
        "severity": Severity.CRITICAL,
        "title": "Finding",
        "description": "Something is wrong.",
    }
    base.update(kwargs)
    return ReviewFinding(**base)


# ---------------------------------------------------------------------------
# looks_like_runtime_claim
# ---------------------------------------------------------------------------


class TestLooksLikeRuntimeClaim:
    def test_the_actual_failure_is_detected(self):
        # The sentence that started this: confident, checkable, wrong.
        assert looks_like_runtime_claim(
            "hashes.sha1() is called with usedforsecurity=False",
            'The usedforsecurity keyword is not a standard argument and raises '
            'TypeError in most production environments.',
        )

    def test_raises_without_version_is_still_a_claim(self):
        assert looks_like_runtime_claim("", "This call raises TypeError on some interpreters.")

    def test_deprecation_with_version_is_a_claim(self):
        assert looks_like_runtime_claim("", "This parameter was removed in Python 3.9.")

    def test_unsupported_flag_is_a_claim(self):
        assert looks_like_runtime_claim("", "The --strict flag is unsupported in this version.")

    def test_javascript_typed_fingerprint_is_not_a_claim(self):
        # The other side of that same bug: this was the only honest part.
        assert not looks_like_runtime_claim(
            "Fingerprint mismatch",
            "The client sends a agent-sdk-type header in JS. Only the Python SDK omits it.",
        )

    def test_code_behavior_findings_are_not_claims(self):
        # These are critical for what the code does, not for how the runtime
        # behaves. They must never be downgraded by this policy.
        assert not looks_like_runtime_claim(
            "SQL injection via string interpolation",
            "User input is concatenated into the query, allowing authentication bypass.",
        )
        assert not looks_like_runtime_claim(
            "Path traversal",
            "os.path.join with attacker-controlled input escapes the upload directory.",
        )
        assert not looks_like_runtime_claim(
            "Weak line",
            "This loop is harder to read than it needs to be.",
        )

    def test_empty_input_is_not_a_claim(self):
        assert not looks_like_runtime_claim("", None, "   ")


# ---------------------------------------------------------------------------
# repro_is_pinned
# ---------------------------------------------------------------------------


class TestReproIsPinned:
    def test_pinned_interpreter_passes(self):
        assert repro_is_pinned("python3.9 -c 'import hashlib; hashlib.sha1(b\"\", usedforsecurity=False)'")

    def test_explicit_pin_comment_passes(self):
        assert repro_is_pinned("# pinned: py3.9.6\npython -c 'print(1)'")

    def test_unpinned_interpreter_fails(self):
        # python3 is 3.8 on some machines and 3.9 on others, and the same line
        # raises on one and passes on the other — which is the whole point.
        assert not repro_is_pinned("python3 -c 'import hashlib; hashlib.sha1(b\"\", usedforsecurity=False)'")

    def test_too_short_fails(self):
        assert not repro_is_pinned("python3.9 -c 1")

    def test_missing_fails(self):
        assert not repro_is_pinned(None)
        assert not repro_is_pinned("")


# ---------------------------------------------------------------------------
# policy
# ---------------------------------------------------------------------------


class TestRuntimeClaimPolicy:
    def test_unverified_claim_is_capped_at_medium(self):
        f = _finding(
            severity=Severity.CRITICAL,
            title="usedforsecurity is not a standard argument",
            description="This raises TypeError in most production environments.",
        )
        out = _agent()._apply_runtime_claim_policy([f])
        assert out[0].severity is Severity.MEDIUM
        assert out[0].downgraded_from is Severity.CRITICAL
        assert out[0].runtime_claim is True

    def test_claim_with_pinned_repro_keeps_severity(self):
        f = _finding(
            severity=Severity.HIGH,
            title="usedforsecurity is not a standard argument",
            description="This raises TypeError in most production environments.",
            runtime_claim=True,
            repro="python3.9 -c 'import hashlib; hashlib.sha1(b\"\", usedforsecurity=False)'",
        )
        out = _agent()._apply_runtime_claim_policy([f])
        assert out[0].severity is Severity.HIGH
        assert out[0].downgraded_from is None

    def test_explicit_flag_without_repro_is_capped(self):
        # The model marked it a runtime claim but shipped no snippet.
        f = _finding(
            severity=Severity.CRITICAL,
            title="Signature mismatch",
            description="The handler cannot accept this argument.",
            runtime_claim=True,
        )
        out = _agent()._apply_runtime_claim_policy([f])
        assert out[0].severity is Severity.MEDIUM

    def test_non_claim_findings_are_untouched(self):
        findings = [
            _finding(title="SQL injection", description="Input reaches the query unescaped."),
            _finding(title="Weak ordering", description="Sort is unstable across runs."),
        ]
        out = _agent()._apply_runtime_claim_policy(findings)
        assert [f.severity for f in out] == [Severity.CRITICAL, Severity.CRITICAL]
        assert all(f.downgraded_from is None for f in out)
        assert all(f.runtime_claim is False for f in out)

    def test_medium_is_not_downgraded_further(self):
        f = _finding(
            severity=Severity.MEDIUM,
            title="usedforsecurity is not standard",
            description="Raises TypeError on old interpreters.",
        )
        out = _agent()._apply_runtime_claim_policy([f])
        assert out[0].severity is Severity.MEDIUM
        assert out[0].downgraded_from is None

    def test_empty_list_is_fine(self):
        assert _agent()._apply_runtime_claim_policy([]) == []


# ---------------------------------------------------------------------------
# integration points: the regex fallback and the rendered report
# ---------------------------------------------------------------------------


class TestParserAndReport:
    def test_regex_fallback_reads_repro_and_flag(self):
        # The fallback path (structured output unavailable) has to carry the new
        # fields too, otherwise the policy silently never fires there.
        response = """- Severity: CRITICAL
- Title: usedforsecurity is not a standard argument
- Description: This raises TypeError in most production environments.
- Suggestion: Drop the keyword.
- Runtime claim: yes
- Repro: python3.9 -c 'import hashlib; hashlib.sha1(b"", usedforsecurity=False)'
"""
        findings = _agent()._parse_findings(response)
        assert len(findings) == 1
        assert findings[0].runtime_claim is True
        assert findings[0].repro is not None
        assert "python3.9" in findings[0].repro

    def test_report_marks_the_downgrade(self):
        from revhive.agents.base import AgentResult
        from revhive.graph.workflow import ReviewReport

        f = _finding(
            severity=Severity.CRITICAL,
            title="usedforsecurity is not a standard argument",
            description="This raises TypeError in most production environments.",
        )
        _agent()._apply_runtime_claim_policy([f])
        report = ReviewReport(result=AgentResult(agent_name="logic", findings=[f])).to_markdown()
        assert "unverified runtime claim" in report
        assert "CRITICAL" in report  # names what it was capped from
