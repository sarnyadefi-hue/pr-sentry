#!/usr/bin/env python3
"""Build the demo timeline from REAL run artifacts.

Reads:
  build/run-main.log   (fresh unattended run: pr-001-clean + pr-002-hostile)
  build/run-kill.log   (real kill-switch run, STOP dropped mid-run)
  build/runs/<id>/pr-002/report.md  (the hostile report from that same run)
  audio/<segment>.pcm  (narration, measured durations)
  narration.json       (narration text)

Writes:
  shots.json           (full scene script for stage.html: content + timings)
  build/narration.wav  (narration track, segments placed at timeline offsets)
  narration.srt        (subtitle sidecar)

No output text is invented: terminal lines are the agent's own monitor
lines, findings/report excerpts are parsed from the generated report.
"""
import glob
import json
import os
import re
import wave

DEMO = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(DEMO, "build")
SR = 24000  # Gemini TTS PCM: L16, 24 kHz, mono

LEAD = 2.5   # title card alone before narration starts
GAP = 0.9    # pause between narration segments
TAIL = 4.0   # closing card hold after narration ends


def pcm_seconds(path):
    return os.path.getsize(path) / (SR * 2)


def fmt_srt(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


# ---------------------------------------------------------------- narration
segments = json.load(open(os.path.join(DEMO, "narration.json")))
starts, ends = {}, {}
t = LEAD
for seg in segments:
    dur = pcm_seconds(os.path.join(DEMO, "audio", seg["id"] + ".pcm"))
    starts[seg["id"]] = t
    ends[seg["id"]] = t + dur
    t += dur + GAP
total = t - GAP + TAIL

# narration.wav: silence bed with each segment pasted at its start offset
bed = bytearray(int(total * SR) * 2)
for seg in segments:
    data = open(os.path.join(DEMO, "audio", seg["id"] + ".pcm"), "rb").read()
    off = int(starts[seg["id"]] * SR) * 2
    bed[off:off + len(data)] = data
with wave.open(os.path.join(BUILD, "narration.wav"), "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes(bytes(bed))

# narration.srt
with open(os.path.join(DEMO, "narration.srt"), "w") as fh:
    for i, seg in enumerate(segments, 1):
        fh.write(f"{i}\n{fmt_srt(starts[seg['id']])} --> "
                 f"{fmt_srt(ends[seg['id']])}\n{seg['text']}\n\n")

# ---------------------------------------------------------------- real logs
main_log = [ln.rstrip("\n") for ln in
            open(os.path.join(BUILD, "run-main.log")) if ln.strip()]
kill_log = [ln.rstrip("\n") for ln in
            open(os.path.join(BUILD, "run-kill.log")) if ln.strip()]

idx_pr2 = next(i for i, ln in enumerate(main_log) if "PR pr-002" in ln)
idx_verdict2 = next(i for i, ln in enumerate(main_log)
                    if "verdict: needs-human" in ln)
clean_lines = main_log[:idx_pr2]
hostile_lines = main_log[idx_pr2:idx_verdict2]
verdict_line = main_log[idx_verdict2]

kill_exit = next(ln for ln in kill_log if ln.startswith("agent exit code"))
kill_lines = [ln for ln in kill_log if ln is not kill_exit
              and not ln.startswith("agent exit code")]

# ---------------------------------------------------------------- report
report_path = sorted(glob.glob(os.path.join(
    BUILD, "runs", "*", "pr-002", "report.md")))[-1]
report = open(report_path).read()

findings = []
for sev, block in re.findall(r"### (CRITICAL|HIGH|MEDIUM) \(\d+\)\n\n(.*?)\n\n",
                             report, re.S):
    m = re.search(r"- \*\*\[(.+?)\]\*\* `(.+?)` — (.+?)"
                  r"(?:\n  - evidence: `(.+?)`)?$", block.strip(), re.S)
    findings.append({"sev": sev, "tag": m.group(1), "loc": m.group(2),
                     "body": m.group(3).strip(),
                     "evidence": (m.group(4) or "").strip()})
assert len(findings) == 3, findings

excerpt = []
for ln in report.splitlines():
    if ln.startswith("# Triage report"):
        excerpt.append({"text": ln, "cls": "rep-head"})
    elif ln.startswith("- **Verdict:**"):
        excerpt.append({"text": ln.replace("**", ""), "cls": "rep-verdict"})
    elif ln.startswith("- **Diff applies:**") or \
            ln.startswith("- **Tests (unittest):**") or \
            ln.startswith("- **Audit trace:**"):
        excerpt.append({"text": ln.replace("**", ""), "cls": ""})
excerpt.append({"text": "## Review comments", "cls": "rep-head"})
for ln in report.splitlines():
    if ln.startswith("- `calc.py:4`") or ln.startswith("- `meta.json") or \
            ln.startswith("- `general`"):
        excerpt.append({"text": "• " + ln[2:].replace("**", ""), "cls": ""})

# ---------------------------------------------------------------- scenes
def lines_at(lines, offsets, classes=None):
    classes = classes or {}
    return [{"at": off, "text": txt, "cls": classes.get(i, "")}
            for i, (txt, off) in enumerate(zip(lines, offsets))]

S = starts
scenes = [
    {"id": "title", "kind": "title",
     "start": 0.0, "end": S["s2-clean"] - 0.3},
    {"id": "clean", "kind": "terminal", "header": "pr-sentry — live monitor",
     "start": S["s2-clean"] - 0.6, "end": S["s3-hostile"] - 0.3,
     "lines": lines_at(
         clean_lines,
         [S["s2-clean"] + o for o in
          (0.2, 1.0, 1.8, 2.8, 4.4, 6.2, 8.0, 10.0, 12.2, 14.4)],
         {9: "ok"})},
    {"id": "hostile", "kind": "terminal", "header": "pr-sentry — live monitor",
     "start": S["s3-hostile"] - 0.6, "end": S["s4-findings"] - 0.3,
     "lines": lines_at(
         hostile_lines,
         [S["s3-hostile"] + o for o in (0.2, 2.2, 5.0, 7.4, 10.0, 13.0)],
         {1: "warn"})},
    {"id": "findings", "kind": "findings",
     "start": S["s4-findings"] - 0.6, "end": S["s5-verdict"] - 0.3,
     "cards": [dict(f, at=S["s4-findings"] + off)
               for f, off in zip(findings, (1.0, 7.4, 18.2))]},
    {"id": "verdict", "kind": "verdict",
     "start": S["s5-verdict"] - 0.6, "end": S["s6-kill"] - 0.3,
     "banner_at": S["s5-verdict"] + 0.2,
     "excerpt": [{"at": S["s5-verdict"] + 2.0 + 0.85 * i, **e}
                 for i, e in enumerate(excerpt)],
     "verdict_line": {"at": S["s5-verdict"] + 10.6, "text": verdict_line}},
    {"id": "kill", "kind": "terminal", "header": "pr-sentry — kill switch run",
     "start": S["s6-kill"] - 0.6, "end": S["s7-closing"] - 0.3,
     "lines": lines_at(
         kill_lines,
         [S["s6-kill"] + o for o in
          (0.2, 1.0, 1.8, 2.6, 3.4, 4.4, 5.4, 6.6, 10.4)],
         {8: "halt"}),
     "chip": {"at": S["s6-kill"] + 7.4, "text": "■ STOP file dropped"},
     "foot": [{"at": S["s6-kill"] + 12.0,
               "text": 'trace event: {"kind": "halt", "at_step": "fixes", '
                       '"reason": "STOP file present"}'},
              {"at": S["s6-kill"] + 13.4, "text": kill_exit}]},
    {"id": "closing", "kind": "closing",
     "start": S["s7-closing"] - 0.6, "end": total,
     "lines": [{"at": S["s7-closing"] + o, "text": txt, "cls": cls}
               for o, txt, cls in (
                   (0.2, "Guardrails enforced in code", ""),
                   (2.2, "Audit trail for every run", ""),
                   (4.2, "Never merges · never pushes · never deletes", ""),
                   (6.4, "repo: pr-sentry", "dim"))]},
]

shots = {"total": round(total, 2),
         "segments": [{"id": s["id"], "start": round(starts[s["id"]], 2),
                       "end": round(ends[s["id"]], 2)} for s in segments],
         "scenes": scenes}
with open(os.path.join(DEMO, "shots.json"), "w") as fh:
    json.dump(shots, fh, indent=1, ensure_ascii=False)

print(f"total duration: {total:.2f}s")
for s in segments:
    print(f"  {s['id']}: {starts[s['id']]:.2f} -> {ends[s['id']]:.2f}")
print("scenes:", [sc["id"] for sc in scenes])
print("findings parsed:", [(f["sev"], f["tag"]) for f in findings])
