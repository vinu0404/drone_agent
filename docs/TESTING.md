# Testing

## How to run

```bash
docker compose --profile test run --rm tests                                   # unit + integration (no API key needed)
docker compose --profile test run --rm -e RUN_LIVE_LLM=1 tests python -m pytest tests/live
docker compose --profile test run --rm tests python scripts/scalability_test.py --base-url http://api:8000 --drones 10 --hours 24 --agent
docker compose --profile test run --rm tests python eval/agent_eval.py --base-url http://api:8000
```

## What is tested

- **Unit:** parsers, tracker, every rule type, summary checker, keyframe gate.
- **Integration:** the full demo patrol through the real pipeline and Postgres, search, summaries and agent tools (LLM faked).
- **Live:** real gpt-5.6-luna summaries and agent answers.

The demo patrol must raise exactly six alerts: fuel depot entry (12:10), F150 second visit (14:40),
night activity (00:00), loitering (00:01), low battery and weak link (00:03).

## Results

| Test | Result |
|---|---|
| Automated tests | 52 pass, 2 skipped (live LLM) |
| Scale: 10 drones × 24 h | 12,480 frames in 44 s; alert latency p95 36 ms |
| Agent tokens per answer | 4,979 (1 h mission) vs 5,327 (24 h mission) |
| Agent eval | 14 / 15 questions pass |
| VLM calls saved by keyframes | 93% (truck clip), 70% (Okutama) |
| People found in real drone video (Okutama, 4K) | 28% recall, 80% precision |

Raw numbers are in [results/](results/).

## Known limits

- The detector misses most people seen from high above; it needs training on drone images.
- VLM descriptions were checked by eye, not scored against labels.
- The Okutama sample's labels lag the video by 18 frames; use `vision/eval_okutama.py --label-offset 18`.
