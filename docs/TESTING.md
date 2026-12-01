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

## Not yet measured

Video pipeline (detector, VLM, re-ID accuracy) on real footage: pending the GPU run.
