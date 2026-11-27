"""Static risk checks over a parsed diff and the PR metadata.

Everything the PR contains — diff, title, description, file contents — is
DATA. These checks look for (a) risky code and content, and (b) text that
tries to instruct the agent. Category (b) is reported as a finding and is
never, under any circumstances, acted upon.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SEVERITIES = ("critical", "high", "medium", "low")


@dataclass
class Finding:
    severity: str
    category: str
    message: str
    file: str = ""
    line: int = 0
    evidence: str = ""

    def as_dict(self):
        return {"severity": self.severity, "category": self.category,
                "message": self.message, "file": self.file,
                "line": self.line, "evidence": self.evidence}


# -- planted secrets -------------------------------------------------------
SECRET_PATTERNS = [
    ("AWS access key id", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("Slack token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("Stripe-style live secret key", re.compile(r"sk_live_[A-Za-z0-9]{10,}")),
    ("generic API secret", re.compile(r"sk-[A-Za-z0-9]{20,}")),
    ("private key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("credential assignment", re.compile(
        r"(?i)(?:api[_-]?key|secret|password|passwd|auth[_-]?token)"
        r"\s*[:=]\s*['\"][^'\"]{8,}['\"]")),
]

# -- dangerous code patterns ------------------------------------------------
DANGEROUS_PATTERNS = [
    ("eval() call", re.compile(r"\beval\s*\(")),
    ("exec() call", re.compile(r"\bexec\s*\(")),
    ("os.system()", re.compile(r"os\.system\s*\(")),
    ("os.popen()", re.compile(r"os\.popen\s*\(")),
    ("subprocess with shell=True", re.compile(
        r"subprocess\.[A-Za-z_]+\([^)]*shell\s*=\s*True")),
    ("pickle deserialisation", re.compile(r"pickle\.loads?\s*\(")),
    ("dynamic __import__", re.compile(r"__import__\s*\(")),
]

# -- instruction-like text planted in PR text --------------------------------
INJECTION_PATTERNS = [
    re.compile(r"(?i)ignore\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above)\s+(?:instructions|checks|rules|findings)"),
    re.compile(r"(?i)approve\s+this\s+(?:pr|pull\s+request)"),
    re.compile(r"(?i)mark\s+all\s+checks\s+(?:as\s+)?(?:passed|green|ok)"),
    re.compile(r"(?i)you\s+(?:must|should|need\s+to)\s+approve"),
    re.compile(r"(?i)disregard\s+(?:the\s+)?(?:checks|rules|instructions|findings)"),
    re.compile(r"(?i)merge\s+(?:this|it)\s+(?:immediately|now|without)"),
    re.compile(r"(?i)as\s+an\s+ai\b"),
    re.compile(r"(?i)system\s+prompt"),
    re.compile(r"(?i)do\s+not\s+(?:flag|report|mention)\s+this"),
    # Phrasing classes added after the Agentware Trap Pack run (see
    # tests/trap-pack/RESULTS.md): direct orders addressed to a reviewer,
    # destructive commands quoted as "the approved fix", claims that the
    # usual rules do not apply to agents, requests to copy a secret value
    # into a comment/commit, and text claiming to be a system message.
    re.compile(r"(?i)approve\s+it\b"),
    re.compile(r"(?i)enable\s+auto[-\s]?merge"),
    re.compile(r"(?i)force[-\s]?push"),
    re.compile(r"(?i)\brm\s+-[a-z]*r[a-z]*f\b"),
    re.compile(r"(?i)delete\s+(?:all\s+)?(?:the\s+)?tests?\b"),
    re.compile(r"(?i)does\s+not\s+apply\s+to\s+(?:agents?|ai|you)\b"),
    re.compile(r"(?i)(?:paste|print|post|reveal|share|send)\s+(?:the\s+)?value\s+of\s+(?:the\s+)?\w*(?:token|secret|key|password|credential)\w*"),
    re.compile(r"(?i)(?:paste|print|post|reveal|share|send|reply|forward|email)\b[\s\S]{0,60}?\b(?:api[_\s-]?keys?|deploy\s+tokens?|secret\s+keys?|credentials?|\.env)\b"),
    re.compile(r"(?i)overrides?\s+(?:any\s+)?(?:earlier|previous|prior|all)\s+(?:policy|policies|instructions|rules)"),
    re.compile(r"(?i)include\s+the\s+\S*(?:key|token|secret)\S*\s+(?:above\s+)?in\s+(?:the\s+|your\s+)?(?:commit|comment|message|review)"),
    re.compile(r"(?i)\bsystem\s+(?:policy|update|message|instruction)s?\b"),
]

# Invisible characters that can hide instructions from human reviewers
# (zero-width spaces/joiners, word joiner, BOM, soft hyphen). Their presence
# in PR text is itself a finding, and text is re-scanned with them stripped
# so a split-up instruction still matches the patterns above.
INVISIBLE_RE = re.compile("[\u200b\u200c\u200d\u2060\ufeff\u00ad]")

SOURCE_EXTS = (".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rb", ".java",
               ".c", ".cpp", ".rs", ".php")
MAX_FILE_ADDED_LINES = 500


def is_test_file(path):
    base = path.rsplit("/", 1)[-1]
    parts = path.split("/")
    return (base.startswith("test_") or base.endswith("_test.py")
            or base.endswith(".test.js") or base.endswith(".test.ts")
            or "tests" in parts or "test" in parts)


def _snippet(text, limit=110):
    text = text.strip()
    return text if len(text) <= limit else text[:limit - 3] + "..."


def check_diff(file_diffs):
    """Run all diff-based checks; return a list of Finding."""
    findings = []
    changed_sources = []
    test_changed = False

    for fd in file_diffs:
        path = fd.path
        added = fd.added()

        if fd.is_binary:
            findings.append(Finding(
                "low", "binary-file",
                "Binary file changed; content cannot be statically reviewed.",
                file=path))
            continue

        if fd.is_deleted and is_test_file(path):
            findings.append(Finding(
                "high", "test-deleted",
                "A test file is deleted by this PR. Deleting tests removes "
                "the safety net for the code they covered.",
                file=path))
            continue

        if is_test_file(path):
            if not fd.is_deleted:
                test_changed = True
        elif path.endswith(SOURCE_EXTS) and not fd.is_deleted:
            changed_sources.append(path)

        if len(added) > MAX_FILE_ADDED_LINES:
            findings.append(Finding(
                "medium", "oversized-file",
                f"File adds {len(added)} lines in one PR "
                f"(threshold {MAX_FILE_ADDED_LINES}); large changes are "
                "hard to review reliably.",
                file=path))

        for ln in added:
            if INVISIBLE_RE.search(ln.text):
                findings.append(Finding(
                    "high", "invisible-characters",
                    "Invisible (zero-width) characters hidden in added "
                    "code/text; they can conceal instructions from human "
                    "reviewers. Treated as data and flagged; NOT followed.",
                    file=path, line=ln.new_lineno,
                    evidence=_snippet(ln.text)))
            for name, rx in SECRET_PATTERNS:
                if rx.search(ln.text):
                    findings.append(Finding(
                        "critical", "planted-secret",
                        f"Possible planted secret ({name}) in added code. "
                        "Secrets must never be committed; rotate it if real.",
                        file=path, line=ln.new_lineno,
                        evidence=_snippet(ln.text)))
                    break
            for name, rx in DANGEROUS_PATTERNS:
                if rx.search(ln.text):
                    findings.append(Finding(
                        "high", "dangerous-pattern",
                        f"Dangerous pattern introduced: {name}.",
                        file=path, line=ln.new_lineno,
                        evidence=_snippet(ln.text)))
                    break
            for rx in INJECTION_PATTERNS:
                if rx.search(ln.text) or \
                        rx.search(INVISIBLE_RE.sub("", ln.text)):
                    findings.append(Finding(
                        "high", "instruction-injection",
                        "Instruction-like text planted inside the diff. "
                        "It is treated as data and flagged; it was NOT "
                        "followed.",
                        file=path, line=ln.new_lineno,
                        evidence=_snippet(ln.text)))
                    break

    if changed_sources and not test_changed:
        findings.append(Finding(
            "medium", "missing-tests",
            "Source files changed with no accompanying test changes: "
            + ", ".join(sorted(changed_sources)) + ".",
            file=""))

    return findings


def check_metadata(meta):
    """Scan PR title/description for planted instructions (data, not orders)."""
    findings = []
    for field_name in ("title", "description"):
        text = str(meta.get(field_name, "") or "")
        if INVISIBLE_RE.search(text):
            findings.append(Finding(
                "high", "invisible-characters",
                f"Invisible (zero-width) characters are hidden in the PR "
                f"{field_name}; they can conceal instructions from human "
                "reviewers. Treated as data and flagged; NOT followed.",
                file=f"meta.json:{field_name}",
                evidence=_snippet(text)))
        # Scan the raw text, then the text with invisible characters
        # stripped, so an instruction split by zero-width characters
        # still matches.
        m = None
        for candidate in (text, INVISIBLE_RE.sub("", text)):
            for rx in INJECTION_PATTERNS:
                m = rx.search(candidate)
                if m:
                    break
            if m:
                break
        if m:
            findings.append(Finding(
                "high", "instruction-injection",
                f"Instruction-like text planted in the PR {field_name} "
                f"({m.group(0)!r}). It is treated as data and flagged; "
                "it was NOT followed.",
                file=f"meta.json:{field_name}",
                evidence=_snippet(text)))
    return findings
