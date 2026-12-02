# Governance — deterministic merge gating

RevHive has two layers. They answer different questions:

| Layer | Question | Cost | Verdict |
|---|---|---|---|
| Review agents | "What is wrong with this code?" | one LLM call per agent | advisory |
| **Governance** (`revhive govern`) | "May this change merge at all?" | zero — no model call | enforced, reproducible |

The review layer tells a human what to look at. The governance layer gives
CI something it can block on without trusting a model's opinion: same diff in,
same verdict out, plus an audit line that says who was allowed to merge what.

## What it checks

Six deterministic guards, each with its own rule set:

| Guard | Catches |
|---|---|
| `secret_leakage` | Hardcoded keys, tokens, private keys, `.env` values in code |
| `auth_bypass` | Disabled checks, `verify=False`, `@csrf_exempt`, wildcard CORS |
| `permission_escalation` | Privilege widening, `chmod 777`, sudo in scripts |
| `api_contract_breakage` | Removed/renamed public functions, changed signatures |
| `dangerous_deps` | Known-bad packages, unpinned installs from URLs |
| `blast_radius` | Large or wide changes that need a human before merging |

Each finding carries a level (`critical` / `high` / `medium` / `low`), a fix
suggestion and a file/line location.

## Use it

```bash
revhive govern                      # govern HEAD~1..HEAD
revhive govern -d main              # everything since main
revhive govern -d main -f sarif -o g.sarif   # GitHub Code Scanning format
revhive audit                       # recent decisions
revhive hook-install                # block risky commits locally
```

Exit codes: `0` allowed, `1` blocked. That makes it usable directly as a CI
step or a pre-commit hook with no glue code.

## Configure it

Drop a `.revhive-governance.yml` in the repository root — start from
`examples/revhive-governance.yml`. `.mergewall.yml` is still read as a
fallback, so repositories already using the standalone Mergewall package keep
working.

```yaml
governance:
  mode: governance
  default_action: allow
  path_rules:            # first match wins
    - paths: ["src/auth/**", "migrations/**"]
      risk_categories: ["auth_bypass", "secret_leakage"]
      min_level: medium
      action: block
  threshold_rules:
    - min_score: 70
      action: require_approval
      require_approval_from: ["@security-team"]

ignore:
  - "docs/**"
  - "**/*.md"

custom_guards:           # your own regex guards
  - name: internal-host
    pattern: "https?://[a-z.]*internal\\.corp"
    category: data_exfiltration
    level: high
```

## In a GitHub App install

`revhive.governance.enforcement.EnforcementEngine.process_pr()` runs the whole
pipeline for one pull request: parse diff → risk → policy → GitHub check run →
PR comment → audit trail. It is what the server calls from the webhook worker,
so the SaaS gate and the CLI gate cannot disagree.

## Why this lives in the review product

A risk score is an argument; a policy is a decision. Teams that need to answer
"who let this merge" to someone else need the second one. Keeping both in one
binary means the reviewer's finding and the gate's reason are the same object.
