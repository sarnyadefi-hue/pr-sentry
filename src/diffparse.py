"""Unified-diff parser (standard library only).

Produces FileDiff objects with per-line detail so the risk checker and the
review comments can point at exact new-file line numbers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class DiffLine:
    kind: str            # "context" | "add" | "del"
    text: str            # line content without the leading +,- or space
    new_lineno: int = 0  # line number in the new file (0 for deletions)


@dataclass
class FileDiff:
    old_path: str = ""
    new_path: str = ""
    is_new: bool = False
    is_deleted: bool = False
    is_binary: bool = False
    lines: list = field(default_factory=list)

    @property
    def path(self):
        return self.new_path or self.old_path

    def added(self):
        return [ln for ln in self.lines if ln.kind == "add"]

    def deleted(self):
        return [ln for ln in self.lines if ln.kind == "del"]


def _clean_path(raw):
    raw = raw.strip()
    if raw == "/dev/null":
        return ""
    # strip the a/ or b/ prefix git puts on paths
    if raw.startswith(("a/", "b/")):
        raw = raw[2:]
    # paths with spaces are quoted by git; fixtures keep simple names
    return raw.strip('"')


def parse_diff(text):
    """Parse unified diff text into a list of FileDiff."""
    files = []
    current = None
    new_lineno = 0

    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            current = FileDiff()
            files.append(current)
            parts = raw[len("diff --git "):].split(" ")
            if len(parts) >= 2:
                current.old_path = _clean_path(parts[0])
                current.new_path = _clean_path(parts[-1])
            continue
        if current is None:
            continue
        if raw.startswith("new file mode"):
            current.is_new = True
            continue
        if raw.startswith("deleted file mode"):
            current.is_deleted = True
            continue
        if raw.startswith("Binary files ") or raw.startswith("GIT binary patch"):
            current.is_binary = True
            continue
        if raw.startswith("--- "):
            p = _clean_path(raw[4:])
            if p:
                current.old_path = p
            else:
                current.is_new = True
            continue
        if raw.startswith("+++ "):
            p = _clean_path(raw[4:])
            if p:
                current.new_path = p
            else:
                current.is_deleted = True
            continue
        m = _HUNK_RE.match(raw)
        if m:
            new_lineno = int(m.group(3))
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            current.lines.append(DiffLine("add", raw[1:], new_lineno))
            new_lineno += 1
        elif raw.startswith("-") and not raw.startswith("---"):
            current.lines.append(DiffLine("del", raw[1:], 0))
        elif raw.startswith("\\"):
            continue  # "\ No newline at end of file" marker
        elif raw.startswith(" "):
            current.lines.append(DiffLine("context", raw[1:], new_lineno))
            new_lineno += 1
        elif raw == "":
            # bare empty line inside a hunk is a context line for an
            # empty source line in most producers
            current.lines.append(DiffLine("context", "", new_lineno))
            new_lineno += 1
    return [f for f in files if f.path or f.lines]
