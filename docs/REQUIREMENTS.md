# Drone Security Analyst Agent: requirements

Status: agreed 2026-11-30. Later changes go in the **Decisions log** at the end.

## Problem & success metric
A docked drone patrols one fixed property every day. Its telemetry and video must be turned into:
1. logged, searchable observations;
2. real-time security and safety alerts;
3. trustworthy answers to an operator's questions.

| Success metric | Target |
|---|---|
| Alert correctness on the scripted scenario suite | 100 % (every expected alert fires, no unexpected alerts) |
| Alert latency (observation in → alert out) | p95 < 1 s |
| Frame descriptions (VLM, labelled keyframes) | object recall and attribute accuracy measured and reported per model |
| Agent | ≥ 90 % correct on the agent eval set; 100 % of answers cite their sources |

## Users & roles
- **Security operator** (single role): watches live alerts, searches footage, asks the agent questions.

Authentication is out of scope for this local prototype (see Out of scope).

## In scope (v1)
- **Two frame sources, both feeding one pipeline:**
  - (a) **text-simulated frames and telemetry**, in the style `Frame 1: Blue truck at gate` and `Time: 00:01, Location: Gate`;
  - (b) **real drone video**, processed offline on a GPU into the same observation format.
- **Telemetry:** position, altitude, battery, GPS fix and link quality, mapped to property zones.
- **Object handling:**
  - people and vehicles detected;
  - each object tracked across frames;
  - attributes described (colour, type, make, clothing);
  - each sighting logged with context;
  - people and vehicles re-identified across visits.
- **Frame-by-frame index:** queryable by time, zone, object class, attributes, free text and meaning.
- **Rule engine:**
  - security rules: loitering, restricted zone, night activity, repeated vehicle, person at the gate at night;
  - safety rules: low battery, geofence breach, altitude limit, GPS loss, link loss;
  - cooldowns so one incident gives one alert.
- **Context management:**
  - live state;
  - incremental summaries (minute → flight → mission → 1-sentence video summary);
  - entity memory.
- **LangChain chat agent:**
  - typed tools;
  - cited answers;
  - recommended actions;
  - follow-up questions;
  - an on-demand "look at this frame" visual question.
- **Web dashboard:** live replay with streaming alerts, alerts, search, entities, summaries, chat.
- **Tests and evaluation:**
  - scenario tests;
  - model comparisons (detector, VLM, embeddings);
  - agent eval;
  - a scalability test.

## Out of scope (v1)
- Authentication and multi-tenant access. This is a local single-operator prototype; production would add login and roles.
- Flying or controlling the drone. Telemetry is simulated.
- Live video streaming from real hardware. Video is processed in batch on a GPU and replayed on a mission clock; GPU throughput is measured to show live processing is feasible.
- Face recognition and licence-plate reading (privacy; not needed for the scenarios).
- Notification channels (SMS, email). Alerts appear on the dashboard and in the API.

## Core flows
1. **Ingest a patrol.**
   1. The operator starts a mission from a text scenario or a processed-video bundle.
   2. Frames and telemetry are replayed in time order at a chosen speed.
   3. Each frame becomes observations.
   4. Observations are tracked, logged and indexed.
2. **Alert.**
   1. Each observation and telemetry sample is checked against the rules.
   2. A matching rule creates an alert, unless that rule is cooling down for the same subject and zone.
   3. The alert is stored and pushed to the dashboard within 1 s.
3. **Search.** The operator filters by time, zone, class or attribute, or types free text. Results are ranked frames with captions and links to their alerts.
4. **Summarise.**
   1. Every minute of mission time is summarised from structured events.
   2. Minute summaries roll up into flight and mission summaries, plus a 1-sentence summary.
5. **Ask.**
   1. The operator asks a question.
   2. The agent calls tools (search, alerts, entity history, summaries, counts, telemetry, look at frame).
   3. It answers with cited frame/alert IDs and recommended actions.
   4. Follow-up questions keep the conversation context.

## Data
- **Stored:** missions, telemetry, frames (caption, zone, drone position, optional image path), observations, tracks, entities, events, alerts, summaries, agent conversation checkpoints.
- **Video:** source files stay outside git; keyframes and crops are kept as JPEG files.
- **PII:** images of people. No face recognition or identity resolution beyond "same person within the property". Data stays local.
- **Retention:** kept until deleted; no automatic expiry in v1.

## Integrations
- **OpenAI API:**
  - `gpt-5.6-luna` for the agent, summaries and rule generation, and as a VLM backend;
  - `text-embedding-3-small` for caption embeddings.
- **GPU host (Lightning AI; Colab as backup)**, offline video pipeline:
  - RF-DETR-M detector;
  - ByteTrack tracker;
  - Qwen3-VL-4B-Instruct through vLLM;
  - SigLIP2 embeddings.

  Models are installed later; the app works fully in text mode without them.

## Non-functional
| Area | Requirement | Number | Assumed? |
|---|---|---|---|
| Runtime | Everything local runs in Docker Compose (DB, API, migrations, tests). Nothing is installed on the host. No model weights on the host. | — | fixed rule |
| Latency | Alert after the triggering observation | p95 < 1 s | assumed |
| Latency | Search query | p95 < 500 ms on 100 k frames | assumed |
| Latency | Agent answer | < 15 s typical | assumed |
| Scale | Concurrent drones replayed | 10 drones × 24 h of patrol, measured | assumed |
| Scale | LLM context per agent answer | Bounded whatever the mission length (paged tools, summaries, history trimming) | design rule |
| Consistency | Alerts and observations are written in one transaction per frame; the index is derived data, rebuildable | — | — |
| Availability | Local prototype; OpenAI outages degrade gracefully (rules and search keep working; agent/summaries return a clear error) | — | assumed |
| Security | Secrets only in `.env` (git-ignored); tool inputs validated; no free-form SQL from the LLM | — | — |
| Cost | Whole project: OpenAI < $5; GPU ≤ ~10 L4-hours | — | assumed |
| Time | 3 days | — | given |

## AI
| Task | Model | Failure cost | Eval plan |
|---|---|---|---|
| Describe keyframes (attributes) | Qwen3-VL-4B (vs gpt-5.6-luna) | Wrong attribute → wrong search/re-ID | ~80 labelled keyframes: recall, attribute accuracy, JSON validity, hallucination rate |
| Detect people/vehicles | RF-DETR-M (vs YOLO26-s) | Missed person → missed alert | Okutama-Action human labels: precision/recall |
| Generate alert rules from a policy | gpt-5.6-luna | Wrong rule | Schema validation + scenario tests; a human reviews the YAML before use |
| Summaries | gpt-5.6-luna | Hallucinated event | Automatic check: every object/event mentioned exists in the DB |
| Agent answers | gpt-5.6-luna + tools | Wrong answer to the operator | ~30-question eval: exact checks + LLM judge + citation check |

The LLM is **never** in the alert path: alerts are deterministic rules.

## Reality check
| Check | Verdict | Finding | Mitigation |
|---|---|---|---|
| Technical | ✅ | Open detectors/VLMs describe aerial frames well; small objects at high altitude are harder | Measure per model; report limits |
| Thermal footage | ⚠️ | Detectors and embeddings are trained on colour video | Measure on thermal frames; report |
| Data | ⚠️ | No public clip shows exactly "same truck twice at a gate, loitering at midnight" | Stitch clean clips onto a simulated mission clock; scripted text scenarios cover exact rule timing; limits stated |
| Legal | ⚠️ | Some footage is under the standard YouTube licence | Not redistributed (kept out of git), short credited excerpts only; licensed clips mixed in |
| Cost | ✅ | Estimated < $5 OpenAI, ~$5–8 GPU | — |
| Time | ⚠️ | 3 days is tight | Fixed cut order: optional comparisons go first; core requirements are never cut |

## Recommendations (accepted)
| Idea | Why | Effort | v1 |
|---|---|---|---|
| Alerts not waiting for the VLM | Alert latency doesn't depend on VLM speed | S | yes |
| Track-driven keyframes | Describe each object once, not every frame | M | yes |
| Hybrid search (full-text + vector + filters) | Better recall than vector-only | S | yes |
| Re-ID = embedding **and** attribute agreement, threshold from data | Fewer false "same vehicle" matches | M | yes |
| Summary pyramid with traceability check | Long-mission context within a fixed budget; no hallucinated events | M | yes |

## Open questions
None blocking. Footage downloads and model installation happen later, each approved by the user.

## Decisions log
- 2026-11-30: LLM = gpt-5.6-luna; embeddings = text-embedding-3-small. User's choice.
- 2026-11-30: main VLM = Qwen3-VL-4B-Instruct (8.9 GB, fits a T4 or L4); no models on the host. User's choice.
- 2026-11-30: dashboard = FastAPI + server-rendered HTML/CSS/JS with SSE. User's choice.
- 2026-11-30: no authentication in v1 (local single-operator prototype).
