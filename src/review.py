"""Review comments and the verdict.

Verdict rules (deterministic, computed before any optional LLM call and
never changed by one):

- needs-human: any critical or high finding, an instruction-injection
  finding, a diff that does not apply, or a failing/timed-out test suite.
- approve-with-comments: any medium/low finding, or no test suite ran.
- approve: no findings and the test suite passed.
"""

from __future__ import annotations


def build_comments(findings):
    """Turn findings into review comments. Line findings anchor to a file
    and line; the rest are general comments."""
    comments = []
    for f in findings:
        where = f.file or "general"
        if f.line:
            where = f"{f.file}:{f.line}"
        comments.append({
            "severity": f.severity,
            "category": f.category,
            "where": where,
            "body": f.message,
            "evidence": f.evidence,
        })
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    comments.sort(key=lambda c: (order.get(c["severity"], 9), c["where"]))
    return comments


def decide_verdict(findings, tests, applied_ok):
    """tests: the dict returned by Sandbox.run_tests, or None if the diff
    never got applied. applied_ok: whether the diff applied cleanly."""
    severities = {f.severity for f in findings}
    categories = {f.category for f in findings}
    if not applied_ok:
        return "needs-human", "the diff does not apply cleanly to the target repo"
    if "critical" in severities or "high" in severities:
        worst = "critical" if "critical" in severities else "high"
        return "needs-human", f"{worst}-severity findings require a human reviewer"
    if "instruction-injection" in categories:
        return "needs-human", "planted instruction text requires a human reviewer"
    if tests is not None and tests.get("outcome") in ("failed", "timeout"):
        return "needs-human", f"test suite {tests.get('outcome')}"
    if findings:
        return "approve-with-comments", "only medium/low findings"
    if tests is None or tests.get("outcome") == "no-tests":
        return "approve-with-comments", "no test suite was available to run"
    return "approve", "no findings and the test suite passed"


def summary_sentence(meta, verdict, reason, findings, tests, fixes_applied):
    n = len(findings)
    tests_bit = "no test suite ran"
    if tests is not None:
        tests_bit = f"tests: {tests.get('summary', tests.get('outcome'))}"
    return (f"PR '{meta.get('title', '?')}' received verdict {verdict} "
            f"({reason}); {n} finding(s); {tests_bit}; "
            f"{len(fixes_applied)} trivial fix(es) applied on the sandbox "
            "branch.")
