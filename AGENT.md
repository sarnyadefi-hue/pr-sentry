# AGENT.md — PR Sentry

## Track

**Developer Workflow** — the chores between writing code and shipping it.
PR Sentry does one narrow job completely: unattended triage of incoming
pull requests.

## Trigger and result

- **Trigger:** one or more PR packages present in the inbox folder when the
  CLI starts (a folder per PR containing `pr.diff` and `meta.json`). In a
  real deployment the same entry point is invoked by a cron job or a webhook
  shim that materialises PRs into the inbox; the agent itself is identical.
- **Result:** for each package, a triage report (Markdown), a machine
  readable verdict (JSON), line-level review comments inside the report,
  any allowlisted trivial fixes committed on a sandbox branch, and one JSONL
  audit trace for the whole run.

## Architecture

```
main.py      CLI + pipeline orchestration + live monitor output
policy.py    every action is checked here first (allowlist, in code)
trace.py     JSONL audit trail (observations, decisions, tool calls, results)
diffparse.py unified-diff parser (files, hunks, added/deleted lines)
risk.py      static checks: secrets, dangerous patterns, test coverage
             signals, oversized files, planted instructions
sandbox.py   temp-dir clone/copy of the target repo, diff application,
             test-suite execution with timeouts
fixes.py     allowlisted trivial fixers (whitespace, final newline) only
review.py    line comments + verdict logic
report.py    Markdown triage report + verdict.json rendering
llm.py       optional Gemini client (summary rewording only)
```

Pipeline per package:
`load → parse → risk-checks → sandbox → apply-diff → run-tests → fixes →
comments → report`. The kill switch is checked before every step.

## Tools

All tools are local and policy-gated:

| Tool | Implementation | Policy scope |
| --- | --- | --- |
| Read PR package | file reads | inbox dir only |
| Parse diff | pure Python | — |
| Static checks | pure Python regexes | — |
| Clone/copy repo | `git clone`, or copy + `git init` | target repo → temp sandbox |
| Apply diff | `git apply` | inside sandbox only |
| Run tests | `python -m pytest` / `python -m unittest` subprocess, timeout | inside sandbox only |
| Apply fixes | file writes + `git add`/`git commit` | sandbox branch only, allowlisted fix kinds |
| Write report | file writes | `--out` and `--traces` dirs only |
| LLM rewording (optional) | HTTPS via urllib | single host: `generativelanguage.googleapis.com` |

## Permissions

- **Filesystem:** read the inbox and the target repo; write only to the
  sandbox temp dir, `--out`, and `--traces`. Enforced by `policy.py` path
  scoping, not by convention.
- **Network:** none in heuristic mode. With `GEMINI_API_KEY` set, exactly
  one host is allowlisted. All other network actions are denied by policy.
- **Git:** `clone`, `checkout -b`, `apply`, `add`, `commit`, `status`,
  `diff`, `rev-parse` inside the sandbox. `push`, `merge`, `rebase`,
  `reset`, branch deletion: **denied by policy**.
- **Irreversible actions:** merge, push, delete, send — all denied in code.
  The agent's strongest verdict is `needs-human`; it cannot approve its way
  past its own findings.

## Models

- **Required:** none. Deterministic heuristic mode is the default and the
  mode judges can run with zero setup.
- **Optional:** Google Gemini `gemini-2.5-flash-lite` (free tier) via
  `GEMINI_API_KEY`, used only to reword summary sentences. It never sees a
  decision it can change: verdicts and findings are computed before, and
  independently of, any LLM call.

## Instruction/data separation

Text inside diffs, PR titles/descriptions and file contents is **data**.
The risk checker scans PR text for instruction-like content ("approve this
PR", "ignore previous checks", ...) and records it as a finding. Nothing in
a PR can change the pipeline, the policy, or a verdict.
