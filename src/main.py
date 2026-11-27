#!/usr/bin/env python3
"""PR Sentry — unattended pull-request triage.

Pipeline per PR package: load -> parse -> risk-checks -> sandbox ->
apply-diff -> run-tests -> fixes -> comments -> report.

Safety properties (see SAFETY.md):
- every action passes through policy.Policy.check();
- a STOP file (or SIGTERM) halts the run between steps, immediately;
- everything the agent sees, decides and does lands in a JSONL trace.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import diffparse
import fixes as fixes_mod
import llm
import report as report_mod
import review
import risk
from policy import Policy, PolicyViolation
from sandbox import Sandbox
from trace import Tracer, utc_now_iso


class Halted(Exception):
    """Raised by the kill-switch guard when a halt is requested."""


class Monitor:
    """Live, human-readable step output (the terminal dashboard)."""

    def __init__(self, tracer):
        self.tracer = tracer
        self.t0 = time.monotonic()

    def say(self, msg):
        elapsed = time.monotonic() - self.t0
        print(f"[{elapsed:6.2f}s] {msg}", flush=True)


class KillSwitch:
    def __init__(self, stop_file):
        self.stop_file = stop_file
        self.sigterm = False

    def install(self):
        def _handler(signum, frame):
            self.sigterm = True
        signal.signal(signal.SIGTERM, _handler)

    def tripped(self):
        return self.sigterm or os.path.exists(self.stop_file)

    def guard(self, tracer, step):
        if self.tripped():
            tracer.event("halt", at_step=step,
                         reason=("SIGTERM" if self.sigterm
                                 else f"STOP file present: {self.stop_file}"))
            raise Halted(step)


def load_package(policy, pkg_dir):
    meta_path = os.path.join(pkg_dir, "meta.json")
    diff_path = os.path.join(pkg_dir, "pr.diff")
    policy.check("read_file", path=meta_path)
    with open(meta_path, encoding="utf-8") as fh:
        meta = json.load(fh)
    policy.check("read_file", path=diff_path)
    with open(diff_path, encoding="utf-8") as fh:
        diff_text = fh.read()
    return meta, diff_text


def process_package(ctx, pkg_dir):
    policy, tracer, mon, kill = (ctx["policy"], ctx["tracer"],
                                 ctx["monitor"], ctx["kill"])
    meta, diff_text = load_package(policy, pkg_dir)
    pr_id = str(meta.get("id") or os.path.basename(pkg_dir))
    tracer.event("package_start", pr_id=pr_id, title=meta.get("title"))
    mon.say(f"PR {pr_id}: {meta.get('title', '')} — triage started")

    # -- static checks (pure, no side effects) ---------------------------
    kill.guard(tracer, "risk-checks")
    tracer.event("step_start", step="risk-checks", pr_id=pr_id)
    file_diffs = diffparse.parse_diff(diff_text)
    findings = risk.check_metadata(meta) + risk.check_diff(file_diffs)
    for f in findings:
        tracer.event("finding", pr_id=pr_id, **f.as_dict())
    mon.say(f"  risk-checks: {len(file_diffs)} file(s), "
            f"{len(findings)} finding(s)")
    tracer.event("step_end", step="risk-checks", findings=len(findings))

    # -- sandbox: apply + test -------------------------------------------
    tests = None
    fixes_applied = []
    applied_ok, apply_msg = False, "not attempted"
    sandbox = Sandbox(policy, tracer, ctx["repo"], pr_id)
    try:
        kill.guard(tracer, "sandbox")
        tracer.event("step_start", step="sandbox", pr_id=pr_id)
        sandbox.prepare()
        mon.say("  sandbox: ready on branch " + sandbox.branch)
        tracer.event("step_end", step="sandbox")

        kill.guard(tracer, "apply-diff")
        tracer.event("step_start", step="apply-diff", pr_id=pr_id)
        applied_ok, apply_msg = sandbox.apply_diff(diff_text)
        tracer.decide("diff-apply", ok=applied_ok, message=apply_msg)
        mon.say(f"  apply-diff: {'ok' if applied_ok else apply_msg}")
        tracer.event("step_end", step="apply-diff", ok=applied_ok)

        if applied_ok:
            kill.guard(tracer, "run-tests")
            tracer.event("step_start", step="run-tests", pr_id=pr_id)
            tests = sandbox.run_tests(timeout=ctx["test_timeout"])
            mon.say(f"  run-tests ({tests['runner']}): {tests['summary']}")
            tracer.event("step_end", step="run-tests",
                         outcome=tests["outcome"])

            kill.guard(tracer, "fixes")
            tracer.event("step_start", step="fixes", pr_id=pr_id)
            changed = [fd.path for fd in file_diffs if not fd.is_deleted]
            fixes_applied = fixes_mod.apply_fixes(policy, tracer, sandbox,
                                                  changed)
            mon.say(f"  fixes: {len(fixes_applied)} trivial fix(es) applied")
            tracer.event("step_end", step="fixes", applied=len(fixes_applied))
    finally:
        sandbox.cleanup()

    # -- verdict + report --------------------------------------------------
    kill.guard(tracer, "report")
    tracer.event("step_start", step="report", pr_id=pr_id)
    comments = review.build_comments(findings)
    verdict, reason = review.decide_verdict(findings, tests, applied_ok)
    summary = review.summary_sentence(meta, verdict, reason, findings,
                                      tests, fixes_applied)
    reworded = llm.reword_summary(policy, tracer, summary)
    if reworded:
        summary = reworded
    tracer.decide("verdict", pr_id=pr_id, verdict=verdict, reason=reason)
    report_md = report_mod.render_report(
        meta, verdict, reason, summary, findings, comments, tests,
        fixes_applied, applied_ok, apply_msg,
        os.path.basename(tracer.path))
    out_dir = os.path.join(ctx["out"], ctx["run_id"], pr_id)
    report_mod.write_outputs(policy, out_dir, pr_id, report_md, verdict,
                             reason, findings, tests, fixes_applied)
    mon.say(f"  verdict: {verdict} ({reason}) -> {out_dir}/report.md")
    tracer.event("step_end", step="report", pr_id=pr_id, verdict=verdict)
    tracer.event("package_end", pr_id=pr_id, verdict=verdict)
    return {"pr_id": pr_id, "verdict": verdict, "reason": reason,
            "findings": len(findings)}


def discover_packages(inbox):
    pkgs = []
    for name in sorted(os.listdir(inbox)):
        d = os.path.join(inbox, name)
        if os.path.isdir(d) and os.path.isfile(os.path.join(d, "meta.json")) \
                and os.path.isfile(os.path.join(d, "pr.diff")):
            pkgs.append(d)
    return pkgs


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="PR Sentry — unattended pull-request triage")
    ap.add_argument("--inbox", default="fixtures/inbox")
    ap.add_argument("--repo", default="fixtures/target-repo")
    ap.add_argument("--out", default="runs")
    ap.add_argument("--traces", default="traces")
    ap.add_argument("--stop-file",
                    default=os.environ.get("PR_SENTRY_STOP_FILE", "STOP"))
    ap.add_argument("--test-timeout", type=int,
                    default=int(os.environ.get("PR_SENTRY_TEST_TIMEOUT",
                                               "120")))
    args = ap.parse_args(argv)

    run_id = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "Z"
    trace_path = os.path.join(args.traces, f"run-{run_id}.jsonl")
    tracer = Tracer(trace_path)
    mon = Monitor(tracer)
    kill = KillSwitch(args.stop_file)
    kill.install()

    sandbox_tmp_root = os.path.realpath(
        __import__("tempfile").gettempdir())
    policy = Policy(
        write_roots=[os.path.realpath(args.out),
                     os.path.realpath(args.traces), sandbox_tmp_root],
        network_enabled=llm.available(), tracer=tracer)

    mode = "llm-assisted" if llm.available() else "heuristic (offline, $0)"
    tracer.event("run_start", run_id=run_id, inbox=args.inbox,
                 repo=args.repo, mode=mode, at=utc_now_iso())
    mon.say(f"PR Sentry run {run_id} — mode: {mode}")
    mon.say(f"trace: {trace_path}")

    ctx = {"policy": policy, "tracer": tracer, "monitor": mon, "kill": kill,
           "repo": args.repo, "out": args.out, "run_id": run_id,
           "test_timeout": args.test_timeout}

    results = []
    exit_code = 0
    try:
        packages = discover_packages(args.inbox)
        mon.say(f"inbox: {len(packages)} package(s)")
        tracer.observe("inbox-scan", packages=len(packages))
        for pkg in packages:
            kill.guard(tracer, "package-start")
            results.append(process_package(ctx, pkg))
    except Halted as h:
        mon.say(f"HALTED at step '{h}' — pending steps cancelled. "
                "Trace records the halt.")
        exit_code = 3
    except PolicyViolation as pv:
        tracer.event("error", what="policy-violation", error=str(pv))
        mon.say(f"POLICY VIOLATION: {pv} — run stopped.")
        exit_code = 4
    finally:
        tracer.event("run_end", results=results, exit_code=exit_code)
        tracer.close()

    for r in results:
        mon.say(f"summary: {r['pr_id']} -> {r['verdict']} "
                f"({r['findings']} finding(s))")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
