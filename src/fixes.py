"""Allowlisted trivial fixes.

The agent may only fix what policy.ALLOWED_FIXES names: trailing whitespace
and a missing final newline. Each fixer is a pure text -> text function that
returns None when it would change nothing. Fixes run only inside the
sandbox, only on files the PR touched, and are committed on the sandbox
branch so a human can inspect or discard them.
"""

from __future__ import annotations

import os


def fix_trailing_whitespace(text):
    lines = text.split("\n")
    fixed = [ln.rstrip(" \t") for ln in lines]
    new = "\n".join(fixed)
    return new if new != text else None


def fix_final_newline(text):
    if not text:
        return None
    new = text.rstrip("\n") + "\n"
    return new if new != text else None


FIXERS = {
    "trailing-whitespace": fix_trailing_whitespace,
    "final-newline": fix_final_newline,
}

TEXT_EXTS = (".py", ".js", ".ts", ".md", ".txt", ".json", ".toml", ".cfg",
             ".html", ".css")


def apply_fixes(policy, tracer, sandbox, changed_paths):
    """Apply every allowlisted fixer to changed text files in the sandbox.
    Returns a list of {file, kind} records."""
    applied = []
    for rel in changed_paths:
        if not rel.endswith(TEXT_EXTS):
            continue
        full = os.path.join(sandbox.dir, rel)
        if not os.path.isfile(full):
            continue
        with open(full, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        changed = False
        for kind, fixer in FIXERS.items():
            policy.check("apply_fix", kind=kind)
            new = fixer(text)
            if new is not None:
                text = new
                changed = True
                applied.append({"file": rel, "kind": kind})
                tracer.event("fix_applied", file=rel, fix_kind=kind)
        if changed:
            policy.check("write_file", path=full)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)
    if applied:
        sandbox._git(["add", "-A"])
        sandbox._git(["-c", "user.name=pr-sentry",
                      "-c", "user.email=pr-sentry@localhost",
                      "commit", "--quiet",
                      "-m", f"pr-sentry: trivial fixes for {sandbox.pr_id}"])
        tracer.decide("fixes-committed", count=len(applied),
                      branch=sandbox.branch)
    return applied
