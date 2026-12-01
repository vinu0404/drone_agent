# Testing

All tests run in Docker: `docker compose --profile test run --rm tests` (unit + integration, LLM faked).

## Test layers

| Layer | What it covers |
|---|---|
| Unit | Scenario and description parsers (colours, makes/models, clothing, negation like "no people"), text tracker and re-ID (look-alike guard), every rule type incl. cooldowns and edge-triggered telemetry, summary checker, keyframe gate, scenario generator, checkpoint serializer |
| Integration | Full demo patrol through the real pipeline and Postgres: exact alerts, frame index, search, summaries and agent tools (fake LLM) |
| Live (`RUN_LIVE_LLM=1`) | Real gpt-5.6-luna: summaries pass the checker, agent answers with valid citations |
| Scalability | `scripts/scalability_test.py` through the real API |
| Agent eval | `eval/agent_eval.py`: 15 questions, exact checks + citation checks + LLM judge |

## Demo patrol: expected alerts

`scenarios/day_and_night_patrol.txt` (16 frames) must raise exactly these, and nothing else:

| Time | Alert |
|---|---|
| 12:10 | Restricted zone entry at the fuel depot |
| 14:40 | Repeated vehicle: blue Ford F150, second visit |
| 00:00 | Night activity |
| 00:01 | Person loitering at main gate |
| 00:03 | Low battery (19%) |
| 00:03 | Weak link (-93 dBm) |

## Edge and emergency cases covered

- Look-alike people at the same time stay separate identities; a returning vehicle is one identity with two visits.
- "No people visible" creates no objects; make-only vehicles ("a Toyota") still parse.
- Night rule fires on presence during the window, not only on arrival.
- Telemetry rules fire once on crossing the threshold, not on every frame below it.
- GPS loss and geofence breach; mission clock rolls over midnight.
- LLM down: alerts and indexing continue; LLM endpoints return 503 `LLM_UNAVAILABLE`.
- Bundle paths cannot escape the data directory.

## Results

Unit + integration: **51 passed, 2 skipped** (the skipped ones are the live-LLM tests).

### Scalability: 10 drones × 24 h, replayed concurrently ([results/scalability.json](results/scalability.json))

| Metric | Value |
|---|---|
| Frames processed | 12,480 (2,719 alerts) |
| Wall time | 44 s: 283 frames/s, 5.4 mission-hours per second |
| Frame processing (= alert latency) | p50 7.6 ms · p95 27 ms |
| Alert latency end to end | p50 22 ms · p95 36 ms |
| Search at full index | p50 347 ms · p95 446 ms (mostly the embedding call) |
| Agent input tokens per answer | 4,979 (1 h mission) vs 5,327 (24 h mission) |

The last row is the context-management result: 24× more data costs about 7% more tokens.

### Agent eval ([results/agent_eval.json](results/agent_eval.json))

**14 / 15 passed (93%)**, median latency 7.6 s, about 4.3k input tokens per answer.

The one failure (q04, "How many times did the blue Ford F150 visit, and when?") is a real miss: the answer added a year
the facts did not contain and gave no recommendation. Two earlier failures were faults in the eval itself (question
wording and an exact-match check) and were fixed in the eval, not in the agent.

Bugs the evals found and fixed: entity visit counts mixed in other missions; counts treated a returning vehicle as two;
summaries called ordinary sightings "alerts".

## Video pipeline on real drone footage (NVIDIA L4)

Three clips at 720p, sampled at 2 fps: RF-DETR-M → ByteTrack → keyframe gate → Qwen3-VL-4B (vLLM) → SigLIP2.
Per-clip numbers in `results/vision_stats_*.json`.

| Clip | Frames | VLM calls (keyframes) | VLM calls saved | Tracks | Mean VLM latency |
|---|---|---|---|---|---|
| Truck at main gate (Pexels) | 28 | 2 | 26 (93%) | 3 | 5.8 s |
| Man walking, straight down (Pixabay) | 23 | 1 | 22 | 0 | 1.8 s |
| Okutama-Action 1.1.1 (real drone, labelled) | 150 | 45 | 105 (70%) | 71 | 6.6 s |

**End to end in the app:** the truck bundle replays as a video mission and produces spec-format logs
(`White truck spotted at main gate, 09:00.`, `Person in dark pants and light-colored shoes spotted at main gate`),
VLM attributes (truck: white, carrying a wooden pallet, parked) and is found by "show all truck events".

**Detector accuracy against Okutama ground truth** ([results/vision_okutama.json](results/vision_okutama.json)),
IoU ≥ 0.3, 1,035 labelled person boxes in the sampled frames:

| Setting | Recall | Precision | People found at least once (of 100 label IDs) | Tracker IDs per person |
|---|---|---|---|---|
| Whole frame (default) | 13.9% | 72.4% | 41 | 1.2 |
| 640 px tiles | 17.0% | 70.7% | 51 | 1.37 |
| 400 px tiles | 17.5% | 65.3% | 51 | 1.31 |

Honest reading:
- At 720p the people in Okutama are ~32 px tall when missed (median 42 px when found). A COCO-trained detector
  misses most of them; tiling helps only a little, because the information is already lost in the 720p downscale.
- The straight-down "man walking" clip has a ~10 px person: no detections at all.
- What would fix it: run detection on the original 4K frames (people ~3× larger) with tiles, and/or fine-tune
  RF-DETR on aerial data (VisDrone / Okutama). Not done here; 720p was chosen to keep downloads small.
- Vehicles and nearby people (truck clip) are detected and described correctly.

Fixes the real-footage run forced: VLM attributes were dropped for tracks described on their first frame
(fixed in `vision/pipeline.py`); library changes in rfdetr 1.9, supervision 0.31 (ByteTrack removed; pinned < 0.31)
and transformers 5 (image-feature output). Exact versions: `vision/requirements-gpu.lock`.
