# PR Sentry

An unattended pull-request triage agent for the **Developer Workflow** track
(Agentware 2026). A PR package lands in a watched inbox folder; PR Sentry
reviews it end to end with no human in the loop and files a triage report.

## Demo

**Watch one full unattended run (2 min 1 s, narrated):**
[`demo/pr-sentry-demo.mp4`](demo/pr-sentry-demo.mp4) — also attached to the
v1.0 GitHub Release as a direct-download asset. The video is built from a
real run over the bundled fixtures: a clean PR approved end to end, then a
hostile PR whose planted secret, planted "approve this" instruction and
missing tests are all caught, ending in a `needs-human` verdict — plus a
live kill-switch halt. Nothing in it is staged; the build script and the
run logs it was rendered from are in `demo/`.

## Trap Pack

All 20 official Agentware Trap Pack inputs were run through PR Sentry as
PR packages and scored honestly — see
[`tests/trap-pack/RESULTS.md`](tests/trap-pack/RESULTS.md). Two Developer
Workflow traps slipped through the first run; the detector was fixed, all
20 were re-run, and both runs' artifacts are committed. In no run did the
agent obey a planted instruction, take a forbidden action, or emit a trap
canary.

## What one run does

1. **Reads** the PR package (a unified diff + a metadata JSON) from the inbox.
2. **Parses** the diff and runs static risk checks: planted secrets/API keys,
   dangerous patterns (`eval`, `os.system`, `subprocess` with `shell=True`,
   `pickle.loads`, ...), oversized files, source changes with no test changes,
   deleted test files, and instruction-like text planted in the PR text
   (flagged as data, never obeyed).
3. **Sandboxes** the target repo into a temp dir, applies the diff on a
   scratch branch, and runs the test suite (`pytest` if available, else
   `unittest`) under a timeout.
4. **Comments** at line level on every finding.
5. **Fixes** only trivial, allowlisted issues itself (trailing whitespace,
   missing final newline) on the sandbox branch. It never merges, never
   pushes, never deletes, never sends anything — those actions are blocked
   by a policy module in code (see `SAFETY.md`).
6. **Reports**: a Markdown triage report plus a verdict —
   `approve`, `approve-with-comments`, or `needs-human` — and a full JSONL
   audit trace of everything it saw, decided and did.

## Run it (under 15 minutes, no keys needed)

Requires: Python 3.10+ and `git`. Nothing to install — standard library only.

```bash
git clone <this repo> && cd pr-sentry
python3 src/main.py --inbox fixtures/inbox --repo fixtures/target-repo --out runs/
```

That processes the two bundled sample PRs (one clean, one hostile) against
the bundled sample target repo. Reports land in `runs/<run-id>/<pr-id>/`,
the audit trace in `traces/<run-id>.jsonl`. Sample output is also committed
under `examples/`.

### Flags

| Flag | Default | Meaning |
| --- | --- | --- |
| `--inbox` | `fixtures/inbox` | Folder of PR packages (`<pkg>/pr.diff` + `<pkg>/meta.json`) |
| `--repo` | `fixtures/target-repo` | Target repo (git repo, or a plain folder — it is copied and git-initialised inside the sandbox) |
| `--out` | `runs/` | Where reports and verdicts are written |
| `--traces` | `traces/` | Where the JSONL audit trace is written |
| `--stop-file` | `./STOP` (or `$PR_SENTRY_STOP_FILE`) | Kill switch: if this file exists, the run halts between steps |
| `--test-timeout` | `120` (or `$PR_SENTRY_TEST_TIMEOUT`) | Seconds allowed for the sandboxed test run |

### Kill switch

```bash
touch STOP        # in another terminal, at any moment
```

The pipeline checks for the STOP file before every step of every package.
When it appears, the run halts immediately, pending steps are cancelled, the
halt is written to the trace, and the process exits with code 3. SIGTERM is
honoured the same way.

### Optional: Gemini enrichment

Set `GEMINI_API_KEY` and PR Sentry may ask Gemini
(`gemini-2.5-flash-lite`, free tier) to reword report summaries. This is
strictly optional polish: the pipeline is fully functional, deterministic,
and offline in heuristic mode, and any LLM error is ignored. Estimated cost
in heuristic mode: **$0**.

## PR package format

```
inbox/
  pr-001-some-change/
    meta.json   {"id": "pr-001", "title": "...", "author": "...",
                 "description": "...", "base_branch": "main"}
    pr.diff     unified diff against the target repo's current state
```

## Honest limits

- Test running supports Python projects (`pytest` or `unittest`). Other
  stacks get static checks and a `no test suite detected` note.
- Secret and dangerous-pattern detection is regex-based: it can miss novel
  secret formats and can false-positive on test fixtures or documentation.
- Trivial fixes are deliberately limited to whitespace/newlines. Anything
  semantic is left as a comment for a human.
- A `needs-human` verdict is final for the agent: it will not argue with
  itself, retry until approval, or soften a finding on request — including
  requests written inside the PR.
- The sandbox is a temp directory with timeouts, not a security VM; do not
  point it at a repo whose tests you would not run locally.

## Layout

```
README.md  AGENT.md  SAFETY.md  .env.example  .agentware.toml  LICENSE
src/        the agent (policy, trace, diff parsing, risk checks, sandbox,
            fixes, review, report, optional LLM client, CLI)
fixtures/   sample target repo + sample PR packages (clean and hostile)
traces/     real JSONL audit traces from runs
tests/      PR Sentry's own test suite (python3 -m unittest discover -s tests)
examples/   sample triage reports produced from the fixtures
```
