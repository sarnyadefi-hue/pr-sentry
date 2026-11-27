# calc — fixture target repo

A tiny arithmetic library. It exists so PR Sentry has something real to
triage: the sample PR packages in `../inbox/` are unified diffs against
this repo's current state, and its test suite (`tests/test_calc.py`,
unittest) is what the agent runs in the sandbox.
