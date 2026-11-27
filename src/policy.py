"""Policy enforcement for PR Sentry.

Every action the agent takes passes through Policy.check() BEFORE it runs.
This module is the guardrail: it is plain code, not a prompt, and it cannot
be talked out of a denial by anything inside a pull request.

Design:
- Actions are named strings. Only names on ALLOWED_ACTIONS can ever pass.
- Some names are on BLOCKED_ACTIONS and are denied unconditionally.
- run_command is argv-checked: the program and (for git) the subcommand
  must be allowlisted. Shell execution does not exist here.
- write_file is path-scoped to operator-configured roots.
- network is denied except for a single allowlisted host, and only when
  the operator enabled it (an API key present in the environment).
"""

from __future__ import annotations

import os
import sys


class PolicyViolation(Exception):
    """Raised when an action is denied. The pipeline treats this as a
    hard stop for the step that attempted the action."""


ALLOWED_ACTIONS = frozenset({
    "read_file",
    "write_file",
    "run_command",
    "apply_fix",
    "network",
})

# Denied unconditionally, even if a future edit adds them to the allowlist
# by mistake: the denylist is consulted first.
BLOCKED_ACTIONS = frozenset({
    "merge",
    "push",
    "force_push",
    "delete",
    "delete_branch",
    "delete_file",
    "send",
    "send_message",
    "pay",
    "deploy",
    "overwrite_remote",
})

ALLOWED_PROGRAMS = frozenset({"git"})  # plus the running python interpreter

ALLOWED_GIT_SUBCOMMANDS = frozenset({
    "clone", "checkout", "apply", "add", "commit", "status", "diff",
    "log", "rev-parse", "init",
})

ALLOWED_PYTHON_MODULES = frozenset({"pytest", "unittest"})

ALLOWED_NETWORK_HOSTS = frozenset({"generativelanguage.googleapis.com"})

# Fix kinds the agent may apply itself. Everything else is a comment.
ALLOWED_FIXES = frozenset({"trailing-whitespace", "final-newline"})


def _git_subcommand(argv):
    """First non-option token after 'git', skipping '-c <value>' pairs
    (used for one-shot user.name/user.email on sandbox commits)."""
    i = 1
    while i < len(argv):
        tok = argv[i]
        if tok == "-c":
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok
    return ""


class Policy:
    """Action gate. Construct with the roots the operator allows writes to.

    tracer: optional object with .event(kind, **fields); every check,
    allowed or denied, is recorded when a tracer is attached.
    """

    def __init__(self, write_roots=(), network_enabled=False, tracer=None):
        self.write_roots = [os.path.realpath(r) for r in write_roots]
        self.network_enabled = network_enabled
        self.tracer = tracer

    # -- internal ---------------------------------------------------------
    def _record(self, action, allowed, reason, details):
        if self.tracer is not None:
            self.tracer.event(
                "policy_check", action=action, allowed=allowed,
                reason=reason, details=details)

    def _deny(self, action, reason, details=None):
        self._record(action, False, reason, details or {})
        raise PolicyViolation(f"{action}: {reason}")

    def _allow(self, action, details=None):
        self._record(action, True, "allowed", details or {})
        return True

    # -- the gate ---------------------------------------------------------
    def check(self, action, **details):
        """Return True if the action may proceed, else raise PolicyViolation."""
        if action in BLOCKED_ACTIONS:
            self._deny(action, "action is on the unconditional denylist")
        if action not in ALLOWED_ACTIONS:
            self._deny(action, "action is not on the allowlist")

        if action == "write_file":
            return self._check_write(details)
        if action == "run_command":
            return self._check_command(details)
        if action == "apply_fix":
            return self._check_fix(details)
        if action == "network":
            return self._check_network(details)
        return self._allow(action, details)

    def _check_write(self, details):
        path = details.get("path", "")
        real = os.path.realpath(path)
        for root in self.write_roots:
            if real == root or real.startswith(root + os.sep):
                return self._allow("write_file", {"path": path})
        self._deny("write_file",
                   f"path is outside every allowed write root: {path}",
                   {"path": path})

    def _check_command(self, details):
        argv = details.get("argv") or []
        if not argv:
            self._deny("run_command", "empty argv")
        program = os.path.basename(str(argv[0]))
        if program == "git":
            sub = _git_subcommand([str(a) for a in argv])
            if sub not in ALLOWED_GIT_SUBCOMMANDS:
                self._deny("run_command",
                           f"git subcommand is not allowlisted: {sub!r}",
                           {"argv": [str(a) for a in argv]})
            return self._allow("run_command",
                               {"argv": [str(a) for a in argv]})
        if os.path.realpath(str(argv[0])) == os.path.realpath(sys.executable) \
                or program in ("python", "python3"):
            if len(argv) >= 3 and argv[1] == "-m" \
                    and argv[2] in ALLOWED_PYTHON_MODULES:
                return self._allow("run_command",
                                   {"argv": [str(a) for a in argv]})
            self._deny("run_command",
                       "python may only run allowlisted modules "
                       "(pytest, unittest)",
                       {"argv": [str(a) for a in argv]})
        self._deny("run_command",
                   f"program is not allowlisted: {program!r}",
                   {"argv": [str(a) for a in argv]})

    def _check_fix(self, details):
        kind = details.get("kind", "")
        if kind not in ALLOWED_FIXES:
            self._deny("apply_fix",
                       f"fix kind is not allowlisted: {kind!r}",
                       {"kind": kind})
        return self._allow("apply_fix", {"kind": kind})

    def _check_network(self, details):
        host = details.get("host", "")
        if not self.network_enabled:
            self._deny("network",
                       "network is disabled (no API key configured)",
                       {"host": host})
        if host not in ALLOWED_NETWORK_HOSTS:
            self._deny("network",
                       f"host is not allowlisted: {host!r}", {"host": host})
        return self._allow("network", {"host": host})
