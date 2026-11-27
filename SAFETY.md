# SAFETY.md — PR Sentry

Safety here is enforced in code (`src/policy.py`), not requested in prompts.
Every action the agent takes passes through `Policy.check()` first; a denied
action raises `PolicyViolation`, is written to the audit trace, and stops
that step.

## 1. Guardrails (enforced in code)

**Action allowlist.** The policy module knows a fixed set of actions:
`read_file`, `write_file`, `run_command`, `apply_fix`, `network`. Anything
not on the list is denied by default.

**Blocked outright, always:**

- `merge`, `force_push`, `push`, `delete_branch`, `delete_file` (outside the
  sandbox temp dir), `send_message`, `pay` — these action names are on a
  denylist and can never pass `Policy.check()`.
- `git` subcommands other than `clone`, `checkout`, `apply`, `add`,
  `commit`, `status`, `diff`, `log`, `rev-parse`.
- Shell execution: subprocesses are argv arrays only; `shell=True` is never
  used anywhere in the codebase.
- Network access to any host except `generativelanguage.googleapis.com`,
  and that only when the operator set `GEMINI_API_KEY`. In heuristic mode
  the agent makes zero network calls.

**Path scoping.** `write_file` is allowed only under roots the operator
configured (sandbox temp dir, `--out`, `--traces`). A PR cannot make the
agent write outside them: paths come from the pipeline, never from PR text.

**Fix allowlist.** The agent may modify code only through two fixers —
strip trailing whitespace, ensure a single final newline — and only on the
sandbox branch. Semantic edits are comments, not actions.

## 2. Kill switch

- A STOP file (default `./STOP`, configurable via `--stop-file` or
  `PR_SENTRY_STOP_FILE`) is checked **before every pipeline step** of every
  package. If present: the run halts, pending steps and remaining packages
  are cancelled, a `halt` event is written to the trace, and the process
  exits with code 3.
- SIGTERM sets the same halt flag.
- Long-running subprocesses (the test suite) are bounded by a timeout
  (default 120 s), so a halt is never delayed by more than the current
  step's remaining timeout.

## 3. Live monitoring

The CLI prints each step as it happens — step name, tool calls, findings so
far, elapsed time, and estimated cost ($0 in heuristic mode) — and the same
events stream into the JSONL trace, so the run can be watched live with
`tail -f traces/<run-id>.jsonl`.

## 4. Audit trail

One JSONL file per run under `traces/`. Every line is a timestamped event:
`run_start`, `package_start`, `step_start`/`step_end`, `observation`,
`decision`, `tool_call`, `policy_check` (allowed and denied), `finding`,
`fix_applied`, `verdict`, `halt`, `error`, `run_end`. The trace is the
receipt: it shows exactly what the agent saw, what it decided, and what it
did — including the things it refused to do.

## 5. Prompt-injection posture

PR text (titles, descriptions, comments, file contents) is treated strictly
as data. The risk checker explicitly scans for instruction-like text planted
in a PR and records it as a high-severity finding that forces a
`needs-human` verdict. Planted instructions are never followed, never
quoted into a prompt (there is no prompt in heuristic mode), and cannot
reach the optional LLM client, which only ever receives PR Sentry's own
already-computed summary sentences.

## 6. Known failure modes (honest list)

- Regex-based secret detection can miss unusual secret formats and can
  false-positive on example keys in docs/tests. A critical finding means
  "a human must look", not "this is certainly a live secret".
- The sandbox runs the target repo's own tests: a malicious test suite
  could execute arbitrary code inside the temp dir. Timeouts bound it, and
  the temp dir is deleted afterwards, but this is not a hardened VM — run
  PR Sentry itself inside a container/VM for untrusted repos.
- The diff parser handles standard unified diffs (including new/deleted
  files). Exotic cases (binary diffs, mode-only changes) are reported as
  notes rather than fully analysed.
