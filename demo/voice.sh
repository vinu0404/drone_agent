#!/usr/bin/env bash
# Put the voiceover on the video, one audio file per scene, kept in sync.
#   demo/voice/01.m4a … 11.m4a   (any of m4a/mp3/wav; a missing file = silent scene)
# If a recording is longer than its scene, the scene's last frame is held until the voice ends,
# so no words are ever cut. Output: demo/out/demo_voiced.mp4
# Run: docker compose --profile demo run --rm --entrypoint bash ffmpeg /work/demo/voice.sh
set -euo pipefail
cd /work/demo
mkdir -p out/voiced
rm -f out/voiced/list.txt
dur() { ffprobe -v error -show_entries format=duration -of csv=p=0 "$1"; }
for v in out/scenes/[0-9]*.mp4; do
  n=$(basename "$v" .mp4); num=${n%%_*}
  a=$(ls voice/"$num".* 2>/dev/null | head -1 || true)
  vd=$(dur "$v")
  if [[ -n "$a" ]]; then
    ad=$(dur "$a")
    # 0.4 s lead-in before speaking, 0.6 s breath after
    total=$(awk -v v="$vd" -v a="$ad" 'BEGIN{t=a+1.0; print (t>v)?t:v}')
    hold=$(awk -v v="$vd" -v t="$total" 'BEGIN{print t-v}')
    ffmpeg -y -loglevel error -i "$v" -i "$a" -filter_complex \
      "[0:v]tpad=stop_mode=clone:stop_duration=${hold}[v];[1:a]adelay=400:all=1,loudnorm=I=-16:TP=-1.5,aresample=48000,apad[a]" \
      -map "[v]" -map "[a]" -t "$total" -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -c:a aac -b:a 160k -ar 48000 "out/voiced/$n.mp4"
    echo "$n: scene ${vd}s, voice ${ad}s -> ${total}s"
  else
    ffmpeg -y -loglevel error -i "$v" -f lavfi -i anullsrc=r=48000:cl=stereo -map 0:v -map 1:a -shortest \
      -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -c:a aac -b:a 160k "out/voiced/$n.mp4"
    echo "$n: no voice file, silent"
  fi
  echo "file '$n.mp4'" >> out/voiced/list.txt
done
cd out && ffmpeg -y -loglevel error -f concat -safe 0 -i voiced/list.txt -c copy demo_voiced.mp4
echo "demo_voiced.mp4: $(dur demo_voiced.mp4)s"
