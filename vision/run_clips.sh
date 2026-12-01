#!/usr/bin/env bash
# Download the approved clips and turn each into a bundle for the app.
# clips file: one line per clip -> name|url|zone|start_s|end_s|credit  (url may be file:<path>)
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv-gpu/bin/activate
CLIPS=${1:-vision/clips.txt}
mkdir -p data/raw data/bundles
while IFS='|' read -r name url zone start end credit; do
  [[ -z "$name" || "$name" == \#* ]] && continue
  if [[ "$url" == file:* ]]; then out="${url#file:}"; url=""   # already downloaded (e.g. transcoded to 720p)
  else out="data/raw/$name.mp4"; fi
  [[ -f "$out" ]] || yt-dlp -f 'bv*[height<=1080][ext=mp4]+ba/b[height<=1080]' --merge-output-format mp4 -o "$out" "$url"
  python -m vision.pipeline --video "$out" --zone "$zone" --out "data/bundles/$name" \
    --start-s "$start" --end-s "$end" --source-url "${url:-local}" --credit "$credit"
done < "$CLIPS"
tar czf bundles.tgz -C data bundles
echo "Done: bundles.tgz (download it and unpack into ./data on the Mac). Raw videos stay on this host."
