#!/usr/bin/env python3
"""English narration TTS for the PR Sentry demo.

Same Gemini connector path as ~/workspace/tools/tts-gemini.py, but with
languageCode en-US and one PCM file per narration segment, so the video
timeline can be built from measured segment durations.

Usage: tts_en.py <model> <voice> <narration.json> <out-dir>
Writes <out-dir>/<segment-id>.pcm (PCM L16, 24 kHz, mono) per segment and
prints each segment's measured duration in seconds.
"""
import base64
import importlib.util
import json
import os
import sys

sys.path.insert(0, "/home/hatch/workspace/custom-connectors/custom.google-gemini/bin")
spec = importlib.util.spec_from_file_location(
    "gemini_helper",
    "/home/hatch/workspace/custom-connectors/custom.google-gemini/bin/gemini.py")
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)

model, voice, narration_path, out_dir = sys.argv[1:5]
segments = json.load(open(narration_path, encoding="utf-8"))
os.makedirs(out_dir, exist_ok=True)

for seg in segments:
    payload = {
        "contents": [{"parts": [{"text": seg["text"]}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"languageCode": "en-US",
                             "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    out = h.call("POST", f"{h.BASE}/models/{model}:generateContent",
                 payload, timeout=180)
    h.log_usage(model, "tts-demo-en", len(seg["text"]),
                out.get("usageMetadata"), True)
    audio = None
    for cand in out.get("candidates", []):
        for part in cand.get("content", {}).get("parts", []):
            if "inlineData" in part:
                audio = base64.b64decode(part["inlineData"]["data"])
    if audio is None:
        print(f"NO AUDIO for {seg['id']}:", json.dumps(out)[:500])
        sys.exit(1)
    path = os.path.join(out_dir, seg["id"] + ".pcm")
    with open(path, "wb") as fh:
        fh.write(audio)
    print(f"{seg['id']}: {len(audio)} bytes = {len(audio) / 48000:.2f}s")
print("TTS DONE")
