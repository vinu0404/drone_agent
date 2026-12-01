#!/usr/bin/env bash
# Join the recorded scenes into one silent 1080p MP4 (H.264, 30 fps) for the voiceover.
# Runs ffmpeg in Docker: docker compose --profile demo run --rm ffmpeg
set -euo pipefail
cd /work/demo/out
rm -f list.txt
for f in scenes/[0-9]*.webm; do
  n=$(basename "$f" .webm)
  ffmpeg -y -loglevel error -i "$f" -vf "fps=30,scale=1920:1080,format=yuv420p" -c:v libx264 -preset medium -crf 20 -an "scenes/$n.mp4"
  echo "file 'scenes/$n.mp4'" >> list.txt
done
ffmpeg -y -loglevel error -f concat -safe 0 -i list.txt -c copy demo.mp4
ffprobe -v error -show_entries format=duration -of csv=p=0 demo.mp4
