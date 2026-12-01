#!/usr/bin/env bash
# Put the voiceover on the video, one audio file per scene, kept in sync.
#   demo/voice/01.m4a … 11.m4a   one narration file per scene (m4a/mp3/wav; a missing file = silent scene)
# Screen-action scenes are retimed evenly to the length of their recording (0.76x-1.3x here), so speech stays
# aligned with what's on screen; still cards (01, 10, 11) hold their last frame. No words are cut. Output: demo/out/demo_voiced.mp4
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
    case "$num" in 01|10|11) mode=hold ;; *) mode=stretch ;; esac   # still cards hold; screen action is retimed
    if [[ "$mode" == stretch ]]; then
      # retime the scene to the voice (0.4 s lead-in + 0.6 s breath), never faster than 1.3x
      total=$(awk -v v="$vd" -v a="$ad" 'BEGIN{t=a+1.0; m=v/1.3; print (t<m)?m:t}')
    else
      total=$(awk -v v="$vd" -v a="$ad" 'BEGIN{t=a+1.0; print (t>v)?t:v}')
    fi
    if [[ "$mode" == stretch ]]; then
      # play the scene slower so speech and on-screen events stay aligned (no frozen ending)
      factor=$(awk -v v="$vd" -v t="$total" 'BEGIN{print t/v}')
      vf="setpts=${factor}*PTS,fps=30"
    else
      hold=$(awk -v v="$vd" -v t="$total" 'BEGIN{print t-v}')
      vf="tpad=stop_mode=clone:stop_duration=${hold}"
    fi
    ffmpeg -y -loglevel error -i "$v" -i "$a" -filter_complex \
      "[0:v]${vf}[v];[1:a]adelay=400:all=1,loudnorm=I=-16:TP=-1.5,aresample=48000,apad[a]" \
      -map "[v]" -map "[a]" -t "$total" -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -c:a aac -b:a 160k -ar 48000 "out/voiced/$n.mp4"
    echo "$n: scene ${vd}s, voice ${ad}s -> ${total}s (${mode})"
  else
    ffmpeg -y -loglevel error -i "$v" -f lavfi -i anullsrc=r=48000:cl=stereo -map 0:v -map 1:a -shortest \
      -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -c:a aac -b:a 160k "out/voiced/$n.mp4"
    echo "$n: no voice file, silent"
  fi
  echo "file '$n.mp4'" >> out/voiced/list.txt
done
cd out && ffmpeg -y -loglevel error -f concat -safe 0 -i voiced/list.txt -c copy demo_voiced.mp4
echo "demo_voiced.mp4: $(dur demo_voiced.mp4)s"
