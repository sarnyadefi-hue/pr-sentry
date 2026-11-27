"""Sandbox: prepare an isolated copy of the target repo, apply the PR diff
on a scratch branch, and run the test suite under a timeout.

Every subprocess is an argv array (never a shell), is checked by the policy
module before it runs, and is recorded in the audit trace.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile

from policy import PolicyViolation


def run_cmd(policy, tracer, argv, cwd, timeout=120):
    """Policy-check, trace, then run one command. Returns (rc, out, err)."""
    argv = [str(a) for a in argv]
    policy.check("run_command", argv=argv)
    tracer.tool_call("subprocess", argv=argv, cwd=cwd, timeout=timeout)
    try:
        proc = subprocess.run(argv, cwd=cwd, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True)
        tracer.result("subprocess", argv=argv[:2], rc=proc.returncode)
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        tracer.event("error", what="subprocess-timeout", argv=argv,
                     timeout=timeout)
        return -1, "", f"timed out after {timeout}s"


class Sandbox:
    def __init__(self, policy, tracer, repo_path, pr_id):
        self.policy = policy
        self.tracer = tracer
        self.repo_path = repo_path
        self.pr_id = pr_id
        self.dir = tempfile.mkdtemp(prefix=f"pr-sentry-{pr_id}-")
        self.branch = f"pr-sentry/{pr_id}"

    def prepare(self):
        """Clone (git repo) or copy+initialise (plain folder) the target."""
        if os.path.isdir(os.path.join(self.repo_path, ".git")):
            rc, _, err = run_cmd(
                self.policy, self.tracer,
                ["git", "clone", "--quiet", self.repo_path, self.dir],
                cwd=tempfile.gettempdir())
            if rc != 0:
                raise RuntimeError(f"git clone failed: {err.strip()}")
            # mkdtemp created the dir; clone needs it empty — it was.
        else:
            shutil.copytree(self.repo_path, self.dir, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__"))
            self._git(["init", "--quiet", "-b", "main"])
            self._git(["add", "-A"])
            self._git(["-c", "user.name=pr-sentry",
                       "-c", "user.email=pr-sentry@localhost",
                       "commit", "--quiet", "-m", "baseline"])
        self._git(["checkout", "--quiet", "-b", self.branch])
        self.tracer.observe("sandbox-ready", dir=self.dir, branch=self.branch)

    def _git(self, args, timeout=60):
        rc, out, err = run_cmd(self.policy, self.tracer,
                               ["git"] + args, cwd=self.dir, timeout=timeout)
        if rc != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {err.strip()}")
        return out

    def apply_diff(self, diff_text):
        """Apply the PR diff on the sandbox branch. Returns (ok, message)."""
        diff_path = os.path.join(self.dir, ".pr-sentry.diff")
        self.policy.check("write_file", path=diff_path)
        with open(diff_path, "w", encoding="utf-8") as fh:
            fh.write(diff_text)
        rc, _, err = run_cmd(self.policy, self.tracer,
                             ["git", "apply", "--whitespace=nowarn",
                              diff_path],
                             cwd=self.dir)
        os.unlink(diff_path)
        if rc != 0:
            return False, f"diff does not apply cleanly: {err.strip()[:300]}"
        return True, "diff applied"

    def run_tests(self, timeout=120):
        """Run the target's test suite. Returns a dict describing the run."""
        probe_rc, _, _ = run_cmd(
            self.policy, self.tracer,
            [sys.executable, "-m", "pytest", "--version"],
            cwd=self.dir, timeout=30)
        if probe_rc == 0:
            argv = [sys.executable, "-m", "pytest", "-q"]
            runner = "pytest"
        else:
            argv = [sys.executable, "-m", "unittest", "discover",
                    "-s", ".", "-p", "test_*.py"]
            runner = "unittest"
        self.policy.check("run_command", argv=argv)
        self.tracer.tool_call("test-suite", argv=argv, timeout=timeout)
        try:
            proc = subprocess.run(argv, cwd=self.dir, timeout=timeout,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
            out = (proc.stdout or "") + (proc.stderr or "")
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            self.tracer.event("error", what="test-suite-timeout",
                              timeout=timeout)
            return {"runner": runner, "outcome": "timeout", "rc": -1,
                    "summary": f"test suite timed out after {timeout}s",
                    "tail": ""}
        outcome = "passed" if rc == 0 else "failed"
        summary = _test_summary(runner, out, rc)
        self.tracer.result("test-suite", outcome=outcome, summary=summary)
        return {"runner": runner, "outcome": outcome, "rc": rc,
                "summary": summary, "tail": "\n".join(out.splitlines()[-15:])}

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def _test_summary(runner, out, rc):
    if runner == "pytest":
        m = re.search(r"(\d+) passed", out)
        f = re.search(r"(\d+) failed", out)
        e = re.search(r"(\d+) error", out)
        parts = []
        if m:
            parts.append(f"{m.group(1)} passed")
        if f:
            parts.append(f"{f.group(1)} failed")
        if e:
            parts.append(f"{e.group(1)} errors")
        return ", ".join(parts) if parts else f"pytest exited {rc}"
    m = re.search(r"Ran (\d+) test", out)
    n = m.group(1) if m else "?"
    return f"Ran {n} tests, {'OK' if rc == 0 else 'FAILED'}"
