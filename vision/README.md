# Video pipeline (GPU host only)

Runs offline on a GPU (Lightning AI Studio with an L4, or Colab) and writes bundles the app replays.
Nothing here is installed on the dev machine.

```
video -> sample 2 fps -> RF-DETR-M detect -> ByteTrack -> keyframe gate -> Qwen3-VL-4B (vLLM, JSON schema)
      -> SigLIP2 embedding of each track's best crop -> bundle (frames.jsonl, telemetry, crops, stats.json)
```

## Run

On the GPU host, inside the repo:

```bash
bash vision/gpu_setup.sh
```

First run: installs packages into `.venv-gpu`, downloads RF-DETR-M, SigLIP2 and Qwen3-VL-4B, starts vLLM on port 8001.
Later runs skip install and download (Studio storage persists) and only restart vLLM.

List approved clips in `vision/clips.txt` (format in `clips.example.txt`), then:

```bash
bash vision/run_clips.sh
```

This writes `bundles.tgz`. Unpack it into `./data` on the app machine and start a mission with
`POST /api/v1/missions/video`. Raw videos stay on the GPU host.

Stop the Studio when done: it bills while running.

## Small or distant objects

`--tile 640` runs the detector on overlapping tiles (NMS merges the seams). On Okutama at 720p it lifted person
recall from 13.9% to 17.0%; the real gain needs full-resolution input. Score a labelled Okutama clip with
`python vision/eval_okutama.py --bundle data/bundles/okutama_1_1_1 --labels <path to 1.1.1.txt>`.

## Why these models

- **Qwen3-VL-4B**: fits an L4 with room for the detector; structured JSON output via vLLM.
- **RF-DETR-M**: Apache 2.0, accurate on small aerial objects. YOLO26-s is available only as a comparison (`--detector yolo26-s`, AGPL).
- **SigLIP2**: image embeddings for re-identifying returning people and vehicles.
- **Keyframe gate**: the VLM is called only when the tracked scene changes, recorded per run in `stats.json`.
