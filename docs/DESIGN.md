# Drone Security Analyst Agent: design

## Context
Targets:
- alert p95 < 1 s;
- search p95 < 500 ms on 100 k frames;
- 10 drones × 24 h replay;
- bounded LLM context per answer.

Everything local runs in Docker Compose. Vision models run only on a GPU host.

## Architecture
```mermaid
flowchart LR
  subgraph GPU["GPU host (Lightning / Colab, offline)"]
    V["video"] --> S["sample 2 fps"] --> D["RF-DETR-M detect"] --> T["ByteTrack"]
    T --> K["keyframe gate"] --> Q["Qwen3-VL-4B via vLLM<br/>JSON schema output"]
    T --> E["SigLIP2 crop embedding<br/>one per track"]
    Q --> B[("bundle: observations.jsonl<br/>tracks.jsonl, keyframes/, crops/")]
    E --> B
  end
  subgraph HOST["Docker on the host"]
    TXT["text scenario<br/>Frame N / Time lines"] --> P
    B --> IMP["bundle importer"] --> P
    P["pipeline<br/>replay on mission clock"] --> TR["tracker + entity resolver"]
    TR --> R["rule engine<br/>YAML rules, deterministic"]
    TR --> IDX[("Postgres + pgvector<br/>frames, observations, tracks,<br/>entities, events, alerts, summaries")]
    R --> IDX
    P --> BUS["event bus"] --> SSE["SSE stream"] --> UI["dashboard<br/>HTML/CSS/JS"]
    IDX --> SR["hybrid search"]
    IDX --> CTX["summary pyramid<br/>+ entity memory"]
    AG["LangChain agent<br/>gpt-5.6-luna"] --> SR & CTX & IDX
    UI --> AG
  end
  CTX -. summaries .-> OAI[("OpenAI API")]
  AG -. chat .-> OAI
  SR -. embeddings .-> OAI
```

## Components
| Component | Responsibility | Why it exists |
|---|---|---|
| Text scenario parser | Parse `Time:` telemetry lines and `Frame N:` descriptions into frame observations | Requirement R3b (text simulation); deterministic test input |
| Description parser | Turn a frame description into objects (class, colour, make, model, activity) and a zone | Same observation shape as the VLM output |
| Video pipeline (`vision/`) | Detect, track, keyframe, describe, embed; write a bundle | Real video, offline on a GPU |
| Bundle importer | Load a video bundle into the same pipeline | One downstream path for both sources |
| Pipeline / replay | Process frames in time order, paced by a mission clock; one transaction per frame | Real-time behaviour; scalability test |
| Tracker (text mode) | Give the same object across frames the same `track_key` | Loitering needs dwell time; video mode uses ByteTrack ids |
| Entity resolver | Link tracks to people/vehicles across visits | "Same truck entered twice" |
| Rule engine | Evaluate YAML rules on observations and telemetry; cooldown dedup | Real-time alerts; LLM kept out of the alert path |
| Frame index + hybrid search | Filters + full-text + vector, merged with reciprocal-rank fusion | Requirement P4/R4 |
| Context manager | Live state, summary pyramid, entity memory | Long-mission context in a fixed budget |
| Agent | LangChain `create_agent` with typed tools, structured answer | Q&A, follow-ups, recommendations |
| Event bus + SSE | Push frames, logs, alerts, telemetry to the dashboard | Live UI |
| Dashboard | Server-rendered pages + vanilla JS | User's choice |

## Data flow
1. **Ingest.**
   1. `POST /api/v1/missions` creates a mission and schedules a background replay task.
   2. The task reads the scenario (or bundle).
   3. For each frame, in time order:
      - insert telemetry;
      - insert the frame and its observations;
      - assign `track_key`s;
      - resolve entities;
      - emit events (appeared, zone change);
      - evaluate rules;
      - insert alerts.

      All of this is one DB transaction.
   4. After the commit, publish `frame`, `log` and `alert` messages to the bus.
   5. Replay pacing: `sleep((ts_next - ts_now) / speed)`; speed 0 means as fast as possible.
2. **Embeddings.** Caption embeddings are derived data. They are computed in batches after each N frames (and at the end) and written back to `frames.caption_embedding`. A missing embedding only removes that frame from the vector leg of search.
3. **Search.** Three legs, each returning top-k frame ids:
   - full-text (`ts_rank` on `caption_tsv`);
   - vector (cosine on `caption_embedding`);
   - structured (class/attribute/zone/time filters).

   The legs are merged with RRF (k = 60) and paged.
4. **Summaries.**
   1. `POST /missions/{id}/summaries/build` summarises each closed 1-minute window once, from its structured events (not raw captions).
   2. Window summaries roll up into segment summaries (10 windows each), then a mission summary, then a 1-sentence summary.
   3. Each summary stores the event ids it used.
   4. A checker rejects any summary that mentions an object class or zone not present in its own source text.
5. **Agent.**
   1. The agent runs `create_agent(model=ChatOpenAI(gpt-5.6-luna), tools, response_format=AgentAnswer, middleware=[context editing, summarization, tool-call limit, model retry], checkpointer=PostgresSaver)`.
   The checkpointer's serializer revives only our own `AgentAnswer`/`Citation` types plus LangGraph's safe built-ins (strict msgpack allowlist).
   2. Tools call managers.
   3. Tool results are capped (top-k + total count).

## Modules (backend, `src/`)
| Module | Owns tables | Notes |
|---|---|---|
| `missions` | `missions` | start/replay missions |
| `telemetry` | `telemetry` | samples + zone lookup |
| `frames` | `frames`, `observations` | the frame index; caption embeddings |
| `tracking` | `tracks`, `entities` | text tracker, entity resolver |
| `events` | `events` | event log + log-line formatting (S1) |
| `alerts` | `alerts` | storage, list, acknowledge |
| `rules` | — | YAML loader, engine, AI rule generation |
| `search` | — | hybrid search |
| `context` | `summaries` | summary pyramid, live state |
| `agent` | (LangGraph checkpoint tables) | tools + agent |
| `pipeline` | — | orchestrator, event bus, replay |
| `ingest` | — | text scenario parser, description parser, bundle importer |
| `llm` | — | OpenAI chat/embedding/VLM clients (timeouts, retries) |
| `dashboard` | — | HTML pages + SSE |

### Table specs
All tables have `id` (integer identity), `created_at` and `updated_at` (timestamptz, UTC).

**missions**: `drone_id` str not null · `name` str not null · `source` str CHECK in (text, video) · `status` str CHECK in (pending, running, completed, failed) · `replay_speed` float ≥ 0 · `started_at`, `ended_at` timestamptz null · `frame_count` int default 0 · `error` str null.

**telemetry**: `mission_id` FK missions ON DELETE CASCADE · `drone_id` · `ts` timestamptz · `lat`, `lon` float · `alt_m` float · `heading_deg`, `speed_mps` float null · `battery_pct` float null CHECK 0–100 · `gps_fix` bool · `link_rssi_dbm` float null · `zone` str null. Indexes: `(mission_id, ts)`, `(drone_id, ts)`.

**frames**:
- `mission_id` FK cascade · `drone_id` · `frame_no` int · `ts` timestamptz · `zone` str null · `lat`, `lon`, `alt_m` float null;
- `caption` text · `source` str · `image_path` str null · `is_keyframe` bool;
- `caption_tsv` tsvector **generated** from caption · `caption_embedding` vector(1536) null.

UNIQUE `(mission_id, frame_no)`. Indexes: `(mission_id, ts)`, `(drone_id, ts)`, GIN `caption_tsv`, HNSW `caption_embedding vector_cosine_ops`.

**observations**:
- `frame_id` FK frames cascade · `mission_id` FK · `ts` · `zone`;
- `track_key` str · `object_class` str CHECK in (person, vehicle, animal, other) · `label` str (e.g. "pickup truck");
- `attributes` JSONB (color, make, model, clothing, carrying, activity…) · `confidence` float null · `bbox` JSONB null.

Indexes: `(mission_id, ts)`, `(object_class, ts)`, `(track_key)`, GIN `attributes`.

**tracks**:
- `mission_id` FK · `track_key` str UNIQUE · `object_class` · `label` · `attributes` JSONB;
- `first_seen`, `last_seen` timestamptz · `first_zone`, `last_zone`;
- `entity_id` FK entities null · `embedding` vector(768) null · `best_frame_id` FK frames null · `observation_count` int.

Index `(mission_id, last_seen)`.

**entities**: `object_class` · `label` · `signature` str (attribute signature) · `attributes` JSONB · `first_seen`, `last_seen` · `visit_count` int · `embedding` vector(768) null. Index `(object_class, signature)`.

**events**:
- `mission_id` FK · `ts` · `event_type` str CHECK in (object_appeared, zone_entered, object_left, telemetry_alert) · `track_key` null · `zone` null;
- `frame_id` FK null · `message` text (the log line) · `payload` JSONB.

Index `(mission_id, ts)`.

**alerts**:
- `mission_id` FK · `ts` · `rule_id` str · `severity` str CHECK in (low, medium, high, critical) · `zone` null;
- `message` text (S2 format) · `track_key` null · `entity_id` null · `frame_id` null;
- `details` JSONB · `status` str CHECK in (open, acknowledged) default open · `dedup_key` str.

Indexes: `(mission_id, ts)`, `(status, ts)`, `(rule_id)`.

**summaries**:
- `mission_id` FK · `level` str CHECK in (window, segment, mission, one_line) · `start_ts`, `end_ts` · `text`;
- `event_ids` int[] · `model` str · `input_tokens`, `output_tokens` int null.

UNIQUE `(mission_id, level, start_ts)` (each window is summarised once). The `event_ids` array holds the ids used, kept for traceability.

## Decisions (ADRs)
### ADR-001: One observation format for text and video
- Status: accepted.
- Context: the requirements ask for both text-simulated frames and VLM descriptions.
- Decision: both sources produce `FrameObservation(ts, frame_no, zone, caption, objects[track_key?, class, label, attributes, bbox?])`. Everything downstream is shared.
- Consequences: text mode tests the whole system without a GPU.

### ADR-002: Postgres + pgvector as the only store
- Options: Postgres + a separate vector DB; Postgres only.
- Decision: Postgres only. Filters, full-text and vectors live in one SQL engine, so hybrid queries need no cross-store joins.
- Consequences: one backup/migration path. Scale path: partition `frames`/`observations` by month and drone.

### ADR-003: Alerts from deterministic rules; the LLM is not in the alert path
- Decision: rules are YAML, evaluated in Python on each observation/telemetry sample. The LLM may *draft* rules from a policy (offline, human-reviewed) but never decides an alert.
- Consequences: alerts are fast, repeatable and testable to the second.

### ADR-004: Track-driven keyframes for the VLM
- Context: a VLM call costs ~100× a detector call. A moving drone camera defeats pixel-diff frame skipping.
- Decision: describe a track when it appears, when it changes zone, or on a heartbeat. Reuse the description in between.
- Consequences: VLM calls scale with *new objects*, not frames.

### ADR-005: Replay on a mission clock as "real time"
- Decision: video inference is a batch job on the GPU host. The host replays frames at a chosen speed; alerts are produced as frames arrive. GPU throughput is measured to show the batch could run live.
- Consequences: demos are repeatable and independent of the GPU being up.

### ADR-006: Bounded LLM context
- Decision:
  - tools return capped, paged results (top-k + totals);
  - long missions are read through the summary pyramid;
  - chat history is trimmed by summarization middleware;
  - summaries are built incrementally, once per window.
- Consequences: token cost per answer stays flat as missions grow; this is measured in the scalability test.

### ADR-007: Agent framework
- Decision: LangChain `create_agent` (langchain 1.5, built on LangGraph) with a structured `AgentAnswer` response, a Postgres checkpointer for conversation memory and middleware for limits and retries.
- Consequences: API workers are stateless; conversations survive restarts.

### ADR-008: No authentication in v1
- Decision: local single-operator prototype. All endpoints are open on localhost.
- Consequences: must add auth before any network exposure (documented).

### ADR-009: In-process event bus
- Decision: an asyncio pub/sub inside the API process.
- shortcut: a single process only. Upgrade path: swap in Redis Streams behind the same `EventBus` interface when running more than one API/worker process.

## Failure modes
| Dependency | Timeout | Retry | When down |
|---|---|---|---|
| Postgres | 5 s connect | none in request; replay marks the mission `failed` with an error | `/ready` fails; the API returns 503 |
| OpenAI chat | 60 s | 3× exponential backoff on 429/5xx/timeouts | agent/summaries return `LLM_UNAVAILABLE`; rules, search (full-text + filters) keep working |
| OpenAI embeddings | 30 s | 3× | frames stay without embeddings; search falls back to full-text + filters |
| VLM (look_at_frame) | 60 s | 2× | the tool returns "visual lookup unavailable"; the agent answers from the index |

## Scale path
| At 10× | Breaks first | Planned fix |
|---|---|---|
| Ingest | single-process replay and event bus | Redis Streams + worker processes partitioned by `drone_id` |
| Storage | `frames`/`observations` size | monthly partitions; HNSW tuned (`ef_search`) |
| LLM cost | summaries per window | longer windows for quiet periods (skip empty windows, already done) |

## Open risks
- Thermal footage reduces detector/embedding quality (to be measured).
- gpt-5.6-luna is a small model; agent quality is measured, with a fallback model if needed.
