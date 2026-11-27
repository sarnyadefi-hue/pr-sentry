"""Optional Gemini enrichment.

Used ONLY to reword PR Sentry's own already-computed summary sentences.
It receives no PR text, makes no decisions, and every failure mode —
no key, no network, bad response, timeout — returns None and the caller
carries on with the deterministic heuristic text.
"""

from __future__ import annotations

import json
import os
import urllib.request

HOST = "generativelanguage.googleapis.com"
MODEL = "gemini-2.5-flash-lite"
_URL = ("https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-2.5-flash-lite:generateContent")


def available():
    return bool(os.environ.get("GEMINI_API_KEY"))


def reword_summary(policy, tracer, sentence):
    """Return a reworded sentence, or None. Never raises."""
    if not available():
        return None
    try:
        policy.check("network", host=HOST)
    except Exception:
        return None
    payload = {
        "contents": [{
            "parts": [{
                "text": ("Rewrite this code-review summary in one clear "
                         "sentence, keeping every fact and number exactly: "
                         + sentence),
            }],
        }],
    }
    req = urllib.request.Request(
        _URL, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "x-goog-api-key": os.environ["GEMINI_API_KEY"]},
        method="POST")
    try:
        tracer.tool_call("llm-reword", model=MODEL)
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = (data["candidates"][0]["content"]["parts"][0]["text"]
                .strip())
        tracer.result("llm-reword", ok=True)
        return text or None
    except Exception as exc:  # LLM failure must never break the run
        tracer.event("error", what="llm-reword-failed",
                     error=f"{type(exc).__name__}: {exc}")
        return None
