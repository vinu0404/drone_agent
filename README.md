# Drone Security Analyst Agent

An agent that watches a property through a patrolling drone's frames and telemetry, indexes every frame, raises
security alerts in real time, and answers questions about what happened ("show all truck events", "anything at the
gate last night?").

It works on two kinds of input, both turned into the same `FrameObservation` record:
- **Text-simulated patrols**: lines such as `Time: 00:01, Location: Main Gate` / `Frame 1: Person in a black hoodie loitering`.
- **Real drone video**: processed offline on a GPU (detector + tracker + VLM) into a bundle the app replays (see [vision/README.md](vision/README.md)).

## What it does

| Capability | How |
|---|---|
| Frame-by-frame indexing | Postgres + pgvector: one row per frame and per object, full-text index, HNSW vector index |
| Real-time alerts | Deterministic YAML rules (loitering, restricted zone, night activity, repeat vehicle, low battery, altitude, GPS lost, weak link, geofence). Alerts never depend on the LLM. |
| Tracking and re-identification | Each object keeps an identity across frames; returning vehicles/people are matched across visits |
| Search | Hybrid: full-text + vector + structured filters, merged with reciprocal rank fusion |
| Context for long missions | Summary pyramid: 1-minute window → 10-minute segment → mission → one line; each summary is checked against its own source text |
| Q&A agent | LangChain `create_agent` on gpt-5.6-luna with 10 typed tools, verified citations and recommendations; conversation state in Postgres |
| AI-generated rules | `POST /api/v1/rules/generate` turns a plain-English security policy into validated YAML rules for human review (never auto-applied) |
| Dashboard | FastAPI + HTML/CSS: live patrol (map, telemetry, streaming alerts over SSE), alerts, search, people & vehicles, chat, rules from policy |

## Run it

Everything runs in Docker; nothing is installed on the host.

```bash
cp .env.example .env            # then set OPENAI_API_KEY
docker compose up -d --build    # db, migrations, api
```

Open http://localhost:8000, pick the `day_and_night_patrol` scenario and start the mission. API docs: http://localhost:8000/docs.

Tests (unit + integration; the LLM is faked, no key needed):

```bash
docker compose --profile test run --rm tests
```

Live-LLM tests, scalability test and agent eval (API running, key set):

```bash
docker compose --profile test run --rm -e RUN_LIVE_LLM=1 tests python -m pytest tests/live
docker compose --profile test run --rm tests python scripts/scalability_test.py --base-url http://api:8000 --drones 10 --hours 24 --agent
docker compose --profile test run --rm tests python eval/agent_eval.py --base-url http://api:8000
```

## Deploy (free: Render + Neon)

1. Create a free [Neon](https://neon.tech) Postgres project and copy its connection string.
2. On [Render](https://render.com), create a Blueprint from this repo (`render.yaml`), then set `DATABASE_URL` (Neon) and `OPENAI_API_KEY`.
3. On first start the app runs migrations and loads the demo patrol and drone videos, so you can search and chat right away.
   AI calls and new missions are capped per day (`DAILY_AI_LIMIT`, `DAILY_MISSION_LIMIT`) to keep a public demo's costs bounded.
   The free service sleeps after 15 minutes idle; the first visit after that takes about a minute.

## Layout

```
config/        site map (zones, geofence), rules.yaml, security policy
scenarios/     text-simulated patrols
src/           FastAPI app: controller -> manager -> db_models per module
  ingest/        scenario + description parsers, video bundle loader
  pipeline/      per-frame unit of work, mission runner, SSE event bus
  tracking/      text tracker, entities and visits
  rules/         rule engine, AI rule generator
  frames/ search/ alerts/ events/ missions/
  context/       summary pyramid + checker
  agent/         tools, agent manager
  dashboard/     HTML templates and static assets
vision/        GPU-only video pipeline (never installed locally)
eval/ scripts/ tests/
docs/          DESIGN (with ADRs), API, TESTING, results/
```

## Key design decisions

- **One observation format** for text and video, so rules, tracking, search and the agent never care about the source.
- **Rules decide alerts; the LLM explains.** Alerts are deterministic, testable and fast (p95 36 ms). The LLM does summaries, Q&A and rule drafting.
- **One transaction per frame**: frame, objects, track updates, events and alerts commit together.
- **Bounded LLM context**: the agent sees capped tool results and summaries, not raw frames, so input tokens per answer stay about flat as missions grow (4,979 on a 1-hour mission vs 5,327 on 24 hours).
- **Cost-aware vision**: a keyframe gate calls the VLM only when the scene changes, not on every frame.

Full reasoning and trade-offs: [docs/DESIGN.md](docs/DESIGN.md). Test results: [docs/TESTING.md](docs/TESTING.md).

## AI tools used

- **gpt-5.6-luna** (OpenAI) in the product: agent, summaries, rule drafting. **text-embedding-3-small** for search.
- **Qwen3-VL-4B**, **RF-DETR-M** and **SigLIP2** in the offline video pipeline.
- **Claude Code** as a coding assistant during development, working from my plan, stack choices and reviews. Details are in the report.
