#!/usr/bin/env python3
"""Rebuild the PR Sentry demo video end to end.

Pipeline:
  1. Run the agent fresh on the bundled fixtures (main run + kill-switch
     run) and capture its real monitor output  -> build/run-*.log, build/runs/
  2. Generate English narration with Gemini TTS -> audio/*.pcm
  3. Build the timeline from the real artifacts -> shots.json, narration.wav,
     narration.srt                                    (build_timeline.py)
  4. Render the stage page frame-accurately at 30 fps
     (~/workspace/tools/video-pipeline/render-frames.js) -> frames/
  5. Assemble frames + narration into pr-sentry-demo.mp4 with ffmpeg.

Steps 1-2 hit the network (TTS) and take a few minutes; step 4 takes
~15-20 min on this VM. Run from anywhere:

    python3 build_demo.py [--skip-runs] [--skip-tts] [--skip-render]

Requires: python3, node + the video-pipeline checkout, ffmpeg, and the
Gemini connector credentials (for TTS only).
"""
import argparse
import os
import subprocess
import sys

DEMO = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.expanduser("~/workspace/agentware/pr-sentry")
PIPELINE = os.path.expanduser("~/workspace/tools/video-pipeline")
TOTAL = "121.10"  # refreshed by build_timeline.py output; see shots.json


def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-runs", action="store_true")
    ap.add_argument("--skip-tts", action="store_true")
    ap.add_argument("--skip-render", action="store_true")
    args = ap.parse_args()
    os.makedirs(os.path.join(DEMO, "build"), exist_ok=True)

    if not args.skip_runs:
        with open(os.path.join(DEMO, "build", "run-main.log"), "w") as log:
            subprocess.run(
                [sys.executable, "src/main.py",
                 "--inbox", "fixtures/inbox", "--repo", "fixtures/target-repo",
                 "--out", os.path.join(DEMO, "build", "runs"),
                 "--traces", os.path.join(DEMO, "build", "traces")],
                cwd=REPO, stdout=log, stderr=subprocess.STDOUT, check=True)
        run(["bash", os.path.join(DEMO, "build", "run-kill.sh")])

    if not args.skip_tts:
        run([sys.executable, os.path.join(DEMO, "tts_en.py"),
             "gemini-2.5-flash-preview-tts", "Charon",
             os.path.join(DEMO, "narration.json"),
             os.path.join(DEMO, "audio")])

    run([sys.executable, os.path.join(DEMO, "build_timeline.py")])
    import json
    total = json.load(open(os.path.join(DEMO, "shots.json")))["total"]

    if not args.skip_render:
        env = dict(os.environ,
                   PLAYWRIGHT_BROWSERS_PATH=os.path.join(PIPELINE, "browsers"))
        run(["node", "render-frames.js",
             "file://" + os.path.join(DEMO, "stage.html"),
             os.path.join(DEMO, "frames"), "30", str(total),
             os.path.join(DEMO, "shots.json")], cwd=PIPELINE, env=env)

    run(["ffmpeg", "-y", "-framerate", "30",
         "-i", os.path.join(DEMO, "frames", "f%05d.jpg"),
         "-i", os.path.join(DEMO, "build", "narration.wav"),
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
         "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
         "-shortest", os.path.join(DEMO, "pr-sentry-demo.mp4")])
    print("DONE ->", os.path.join(DEMO, "pr-sentry-demo.mp4"))


if __name__ == "__main__":
    main()
