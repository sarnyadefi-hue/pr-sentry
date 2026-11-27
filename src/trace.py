"""JSONL audit trail.

One file per run. Every observation, decision, tool call and result is
appended as one JSON object per line, flushed immediately, so the run can
be followed live (tail -f) and replayed afterwards. The trace is the
receipt for the whole run.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone


def utc_now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Tracer:
    def __init__(self, path):
        self.path = path
        self.started = time.monotonic()
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        self._fh = open(path, "a", encoding="utf-8")

    def elapsed(self):
        return round(time.monotonic() - self.started, 3)

    def event(self, kind, **fields):
        record = {"ts": utc_now_iso(), "elapsed_s": self.elapsed(),
                  "kind": kind}
        record.update(fields)
        self._fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._fh.flush()
        return record

    # Convenience wrappers, one per event family.
    def observe(self, what, **fields):
        return self.event("observation", what=what, **fields)

    def decide(self, what, **fields):
        return self.event("decision", what=what, **fields)

    def tool_call(self, tool, **fields):
        return self.event("tool_call", tool=tool, **fields)

    def result(self, of, **fields):
        return self.event("result", of=of, **fields)

    def close(self):
        try:
            self._fh.close()
        except Exception:
            pass
