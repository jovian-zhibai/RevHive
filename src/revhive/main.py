"""CLI entry point for RevHive."""

import asyncio
import logging
import sys
from pathlib import Path

import click

from revhive import __version__
from revhive.config import load_config
from revhive.graph.workflow import CodeReviewWorkflow, ReviewReport

logger = logging.getLogger(__name__)

_DEFAULT_MAX_FILE_SIZE = 1 * 1024 * 1024  # 1 MB


@click.group()
@click.version_option(version=__version__)
def cli():
    """RevHive - AI-powered multi-agent code review system."""
    pass


def _run_with_timeout(coro, timeout: int = 600):
    """Run an async coroutine with a timeout (default 10 minutes)."""
    try:
        return asyncio.run(asyncio.wait_for(coro, timeout=timeout))
    except asyncio.TimeoutError:
        click.echo(
            f"Error: Review timed out after {timeout} seconds.\n\n"
            "  Slow providers are usually rate limits, not model latency. Try:\n"
            "    revhive review --file <path> --agents security,logic   # fewer agents\n"
            "    revhive review --file <path> --timeout 1800           # wait longer\n",
            err=True,
        )
        sys.exit(1)


def _validate_file_path(file_path: str, allow_outside_cwd: bool = False) -> Path:
    """Validate and normalize a file path, preventing directory traversal.

    Args:
        file_path: The user-provided file path.
        allow_outside_cwd: If False (default), restrict access to the
            current working directory and its subdirectories.

    Returns:
        Resolved absolute Path.

    Raises:
        click.BadParameter: If the path escapes the CWD sandbox.
    """
    resolved = Path(file_path).resolve()
    if not allow_outside_cwd:
        cwd = Path.cwd().resolve()
        try:
            resolved.relative_to(cwd)
        except ValueError:
            raise click.BadParameter(
                f"Access denied: '{file_path}' is outside the current working directory. "
                f"Use --allow-outside-cwd to override.",
                param_hint="--file",
            ) from None
    return resolved


@cli.command()
@click.argument("file_arg", metavar="[FILE]", required=False, type=click.Path(exists=True))
@click.option("--file", "-f", "file", type=click.Path(exists=True), help="Path to file for review")
@click.option("--diff", "-d", "diff_ref", help="Git diff reference (e.g., HEAD~1)")
@click.option("--model", "-m", default=None, help="LLM model to use")
@click.option("--fallback", default=None,
              help="Comma-separated models to rotate to when the primary is rate-limited.")
@click.option("--output", "-o", type=click.Path(), help="Output file path")
@click.option("--format", "fmt", type=click.Choice(["markdown", "json"]), default="markdown")
@click.option("--timeout", "-t", default=600, type=int, help="Review timeout in seconds")
@click.option("--max-file-size", default=None, type=int,
              help="Max file size in bytes (default: 1MB). Files larger than this are skipped.")
@click.option("--allow-outside-cwd", is_flag=True, default=False,
              help="Allow reading files outside the current working directory.")
@click.option("--allow-plugins", is_flag=True, default=False,
              help="Allow loading plugin agents from the plugins directory.")
@click.option("--agents", default=None,
              help="Comma-separated agents to run, e.g. security,logic. Default: all enabled agents.")
@click.option("--pr-description", default=None,
              help="Pull-request description text to review alongside the diff, "
                   "the way a human reviewer sees the PR description.")
@click.option("--passes", "-p", default=1, type=int,
              help="Run the review N times and report the median-risk pass "
                   "(default: 1). Single-pass severity is noisy; 2-3 passes "
                   "give a stable verdict at N times the token cost.")
def review(file_arg, file: str, diff_ref: str, model: str, output: str, fmt: str, timeout: int,
           max_file_size: int, allow_outside_cwd: bool, allow_plugins: bool, agents: str,
           fallback: str, pr_description: str, passes: int):
    """Run code review on a file or git diff.

    
    FILE can be given positionally — `revhive review app.py` — or with -f/--file.
    """
    file = file or file_arg
    if file and file_arg and file != file_arg:
        raise click.UsageError("Give the file positionally or with -f/--file, not both.")
    cfg = load_config()
    file_size_limit = max_file_size or _DEFAULT_MAX_FILE_SIZE

    # Rotation matters most on free tiers, which throttle per model rather than
    # per account — a stalled review usually has an idle sibling model sitting
    # right next to it. SenseNova gets a default because its free token plan
    # throttles hard enough that a single-model run times out before finishing.
    fallback_models = [m.strip() for m in (fallback or "").split(",") if m.strip()]
    if fallback_models and fallback_models[0].lower() in ("none", "off"):
        # Explicit opt-out: benchmarking needs the named model's answer or a
        # failure, never a silent substitution.
        fallback_models = []
    if not fallback_models and model and model.startswith("sensenova"):
        fallback_models = ["sensenova-6.8-flash-lite", "sensenova-6.8-flash", "glm-5.3"]

    enabled_agents = None
    if agents:
        enabled_agents = [a.strip() for a in agents.split(",") if a.strip()]
        try:
            from revhive.graph.workflow import _AGENT_CLASSES
        except Exception:  # pragma: no cover - defensive
            _AGENT_CLASSES = {}
        unknown = [a for a in enabled_agents if _AGENT_CLASSES and a not in _AGENT_CLASSES]
        if unknown:
            click.echo(
                f"Error: unknown agent(s): {', '.join(unknown)}. "
                f"Available: {', '.join(sorted(_AGENT_CLASSES))}",
                err=True,
            )
            sys.exit(2)

    try:
        if file:
            if cfg.should_ignore(file):
                click.echo(f"Skipping {file} — matches ignore pattern in .revhive.yml")
                return
            file_path = _validate_file_path(file, allow_outside_cwd)
            try:
                if file_path.stat().st_size > file_size_limit:
                    click.echo(
                        f"Error: {file} exceeds the {file_size_limit // (1024 * 1024)}MB file size limit.",
                        err=True,
                    )
                    sys.exit(1)
                code = file_path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                click.echo(f"Error: {file} is not a valid text file (encoding issue).", err=True)
                sys.exit(1)
            except (PermissionError, OSError) as exc:
                click.echo(f"Error: cannot read {file}: {exc}", err=True)
                sys.exit(1)
            workflow = CodeReviewWorkflow(model=model, config=cfg, allow_plugins=allow_plugins,
                                          enabled_agents=enabled_agents,
                                          fallback_models=fallback_models)
            result = _run_with_timeout(workflow.run(code=code, file_path=str(file_path),
                                                    passes=passes), timeout=timeout)
        elif diff_ref:
            workflow = CodeReviewWorkflow(model=model, config=cfg, allow_plugins=allow_plugins,
                                          enabled_agents=enabled_agents,
                                          fallback_models=fallback_models)
            result = _run_with_timeout(workflow.run_from_diff(diff_ref, pr_description=pr_description,
                                                              passes=passes), timeout=timeout)
        else:
            click.echo("Please specify --file or --diff to review.")
            return
    except ValueError as e:
        msg = str(e)
        if "API key" in msg or "api_key" in msg:
            click.echo(
                "\n  No API key found. Try the demo first — no key needed:\n\n"
                "    revhive demo\n\n"
                "  Or set your LLM API key:\n\n"
                "    export LLM_API_KEY=your-api-key\n\n"
                "  Supported: MiMo, OpenAI, DeepSeek, Anthropic, Qwen, GLM, Kimi\n"
                "  Docs: https://github.com/jovian-zhibai/RevHive#quick-start\n",
                err=True,
            )
            sys.exit(1)
        raise

    report_obj = ReviewReport(result)
    report = report_obj.to_json() if fmt == "json" else report_obj.to_markdown()

    if output:
        Path(output).write_text(report, encoding="utf-8")
        click.echo(f"Report saved to {output}")
    else:
        click.echo(report)

    # Fail the process, not just the report: CI pipelines must not go green
    # on code that was never actually reviewed.
    if getattr(result, "failed", False):
        sys.exit(1)


def _render_demo_rich(result) -> None:
    """Render demo review as a rich terminal panel."""
    from rich import box
    from rich.console import Console
    from rich.panel import Panel
    from rich.text import Text

    from revhive.agents.base import Severity

    console = Console()
    score = result.risk_score
    findings = result.findings

    risk_text = Text()
    if score is None:
        # Fail-closed: coverage was partial, no verdict exists. Showing 0
        # here would render an unreviewed diff as clean.
        risk_text.append("🚫 Risk Score: withheld (incomplete coverage)\n", style="bold red")
        risk_text.append("░" * 40 + " no verdict — see summary\n", style="red")
    else:
        # Risk score line
        if score <= 20:
            emoji, level, bar_color = "✅", "LOW", "green"
        elif score <= 50:
            emoji, level, bar_color = "⚠️", "MEDIUM", "yellow"
        elif score <= 80:
            emoji, level, bar_color = "🔴", "HIGH", "orange3"
        else:
            emoji, level, bar_color = "🚨", "CRITICAL", "red"

        filled = int(score / 100 * 40)
        bar = "█" * filled + "░" * (40 - filled)

        risk_text.append(f"{emoji} Risk Score: {score}/100 {level}\n", style=f"bold {bar_color}")
        risk_text.append(f"{bar} {score}%\n", style=bar_color)

    # Severity counts
    counts: dict[str, int] = {}
    for f in findings:
        counts[f.severity.value] = counts.get(f.severity.value, 0) + 1

    sev_icons = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🟢"}
    sev_line = Text()
    for sev in ("critical", "high", "medium", "low"):
        if sev in counts:
            sev_line.append(f"{sev_icons[sev]} {sev.upper()} ×{counts[sev]}   ")
    sev_line.append("\n")

    # Build body
    body = Text()
    body.append_text(risk_text)
    body.append("\n")
    body.append_text(sev_line)
    body.append("\n")

    # Critical / High findings table
    critical_high = [f for f in findings if f.severity in (Severity.CRITICAL, Severity.HIGH)]
    if critical_high:
        body.append("── Critical/High Findings ──────────────────────\n", style="dim")
        for f in critical_high:
            icon = "🔴" if f.severity == Severity.CRITICAL else "🟠"
            body.append(f"{icon} {f.title}\n", style="bold")
            loc = f.agent
            if f.line_number:
                loc += f" · Line {f.line_number}"
            body.append(f"  {loc}\n", style="dim")
            desc = f.description[:100] + ("..." if len(f.description) > 100 else "")
            body.append(f"  {desc}\n")
        body.append("\n")

    # Medium — titles only
    medium = [f for f in findings if f.severity == Severity.MEDIUM]
    if medium:
        body.append("── Medium Findings ────────────────────────────\n", style="dim")
        for f in medium:
            body.append(f"🟡 {f.title}\n")
        body.append("\n")

    # Low — count only
    low_count = counts.get("low", 0)
    if low_count:
        body.append(f"🟢 Low: {low_count} finding{'s' if low_count != 1 else ''} (not shown)\n\n")

    # Footer
    agent_count = len({f.agent for f in findings})
    tokens = result.token_usage or 0
    body.append(f"{agent_count} agents · {len(findings)} findings", style="dim")
    if tokens:
        body.append(f" · ~{tokens:,} tokens", style="dim")
    body.append("\n")
    body.append("⚡ Demo mode — no API key required", style="dim cyan")
    body.append("\n")
    body.append("🖥️ Automate on every PR → ", style="cyan")
    body.append("https://github.com/apps/revhive-review", style="cyan link https://github.com/apps/revhive-review")

    panel = Panel(body, title="[bold]🛡️ RevHive Review Report[/bold]", box=box.ROUNDED)
    console.print(panel)

    # Star prompt
    star_text = Text()
    star_text.append("\n⭐ Like RevHive? ", style="bold")
    star_text.append("Star us on GitHub", style="bold yellow link https://github.com/jovian-zhibai/RevHive")
    star_text.append(" — helps more developers find this tool!", style="dim")
    console.print(star_text)


@cli.command()
@click.option("--format", "fmt", type=click.Choice(["markdown", "json"]), default="markdown")
@click.option("--output", "-o", type=click.Path(), help="Output file path")
def demo(fmt: str, output: str):
    """Run a demo review with mock findings (no API key needed)."""
    from revhive.demo import DemoReviewWorkflow
    from revhive.graph.workflow import ReviewReport

    demo_wf = DemoReviewWorkflow()
    result = demo_wf.run()

    if fmt == "json" or output:
        report_obj = ReviewReport(result)
        report = report_obj.to_json() if fmt == "json" else report_obj.to_markdown()
        if output:
            Path(output).write_text(report, encoding="utf-8")
            click.echo(f"Report saved to {output}")
        else:
            click.echo(report)
        return

    # Rich terminal output
    try:
        _render_demo_rich(result)
    except ImportError:
        click.echo(ReviewReport(result).to_markdown())


@cli.command()
@click.option(
    "--diff",
    "-d",
    "diff_ref",
    default="HEAD~1",
    help="Git diff reference to govern (default: HEAD~1)",
)
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["markdown", "json", "sarif"]),
    default="markdown",
)
@click.option("--output", "-o", type=click.Path(), help="Write the report here")
@click.option(
    "--config",
    "config_path",
    type=click.Path(exists=True),
    default=None,
    help="Governance config (default: .revhive-governance.yml)",
)
def govern(diff_ref: str, fmt: str, output: str, config_path: str):
    """Enforce merge governance on a diff (deterministic, no LLM call).

    Exits 1 when the policy decides BLOCK, so it can be used directly as a
    pre-commit hook or a CI gate.
    """
    import json
    import subprocess
    from dataclasses import asdict

    from revhive.governance.config import GovernanceConfig
    from revhive.governance.diff.parser import parse_diff
    from revhive.governance.risk.engine import DiffRiskEngine
    from revhive.governance.risk.models import MergeDecision

    try:
        raw_diff = subprocess.check_output(
            ["git", "diff", diff_ref], stderr=subprocess.STDOUT, text=True
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        detail = getattr(exc, "output", str(exc))
        click.echo(f"Error running git diff: {detail}", err=True)
        sys.exit(1)

    if not raw_diff.strip():
        click.echo("No changes detected.")
        return

    cfg = GovernanceConfig.load(config_path)
    structured = parse_diff(raw_diff)
    report = _run_with_timeout(
        DiffRiskEngine(config=cfg).analyze(structured)
    )
    report.repo = "local"

    if fmt == "json":
        text = json.dumps(asdict(report), indent=2, default=str)
    elif fmt == "sarif":
        from revhive.governance.output import to_sarif

        text = json.dumps(to_sarif(report), indent=2)
    else:
        text = report.to_markdown()

    if output:
        Path(output).write_text(text, encoding="utf-8")
        click.echo(f"Governance report saved to {output}")
    else:
        click.echo(text)

    # The audit trail is a side effect, never a reason to fail the run.
    try:
        from revhive.governance.audit.models import AuditEntry
        from revhive.governance.audit.trail import AuditTrail

        AuditTrail().log(
            AuditEntry(
                repo="local",
                pr_number=0,
                head_sha=diff_ref,
                merge_decision=report.merge_decision.value,
                risk_score=report.risk_score,
                finding_count=len(report.findings),
                deterministic_count=report.deterministic_count,
                llm_count=report.llm_count,
            )
        )
    except Exception:  # noqa: BLE001
        logger.warning("Failed to write governance audit entry", exc_info=True)

    if report.merge_decision == MergeDecision.BLOCK:
        sys.exit(1)


@cli.command()
@click.option("--limit", "-n", default=20, type=int, help="How many entries to show")
def audit(limit: int):
    """Show the recent governance audit trail."""
    from revhive.governance.audit.trail import AuditTrail

    entries = AuditTrail().query()
    if not entries:
        click.echo("No governance audit entries found.")
        return

    header = (
        f"{'Timestamp':<20} {'Repo':<24} {'Decision':<18} "
        f"{'Score':<7} {'Findings':<9}"
    )
    click.echo(header)
    click.echo("-" * len(header))
    for entry in entries[-limit:]:
        ts = entry.timestamp[:19] if entry.timestamp else "-"
        click.echo(
            f"{ts:<20} {entry.repo:<24} {entry.merge_decision:<18} "
            f"{entry.risk_score:<7} {entry.finding_count:<9}"
        )


@cli.command("hook-install")
def hook_install():
    """Install a pre-commit hook that runs governance checks."""
    from revhive.governance.hooks import install_hook

    install_hook()


@cli.command("hook-run")
def hook_run():
    """Run governance checks on staged changes (called by the hook)."""
    from revhive.governance.hooks import pre_commit_hook

    sys.exit(pre_commit_hook())


if __name__ == "__main__":
    cli()
