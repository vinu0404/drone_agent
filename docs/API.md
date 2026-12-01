# API contract (v1)

**Base path:** `/api/v1`. JSON everywhere except SSE and the HTML dashboard.

**No auth** (local prototype, ADR-008).

**Responses:**
- Success: the response model with a proper status code.
- Error: one shape everywhere:
  ```json
  { "success": false, "message": "Mission not found", "error_code": "MISSION_NOT_FOUND", "details": [] }
  ```

**Lists:** paginated with `page` (≥1, default 1) and `page_size` (1–100, default 20). The response is `{ "items": [...], "pagination": { "current_page", "page_size", "total_count", "total_pages", "has_next", "has_prev" } }`.

**Times:**
- Responses: ISO-8601 with offset.
- Query params `start` and `end`: ISO-8601.

## Health
### GET /health
200 `{ "status": "ok" }`. Liveness; no dependency calls.

### GET /ready
- 200 `{ "status": "ready", "db": "ok" }`.
- 503 `NOT_READY` when the DB is unreachable.

## Missions
### POST /api/v1/missions: start a text-scenario mission
Request:
```json
{ "name": str (1–100), "drone_id": str (1–50), "scenario_text": str (≤ 2 MB),
  "start_date": "YYYY-MM-DD"?, "replay_speed": float (0–10000, 0 = as fast as possible, default 0) }
```
- 202: `MissionResponse`; replay runs in the background.
- Errors: 422 validation · 400 `SCENARIO_INVALID` (with `details`: line numbers and reasons).

### POST /api/v1/missions/video: start a mission from a processed-video bundle
Request: `{ "name", "drone_id", "bundle_dir": str (a path under DATA_DIR), "start_time": iso8601, "replay_speed" }`
- 202: `MissionResponse`.
- Errors: 400 `BUNDLE_INVALID` · 404 `BUNDLE_NOT_FOUND`.

### GET /api/v1/missions
Paginated `MissionResponse` list, newest first.

### GET /api/v1/missions/{mission_id}
- 200: `MissionResponse` = `{ id, name, drone_id, source, status, replay_speed, frame_count, started_at, ended_at, error, created_at }`.
- 404: `MISSION_NOT_FOUND`.

### GET /api/v1/missions/{mission_id}/logs
Paginated event log, oldest first: `{ id, ts, event_type, zone, track_key, frame_id, message }`. `message` is S1 style, e.g. `"Blue Ford F150 spotted at garage, 12:00."`

## Alerts
### GET /api/v1/alerts
- Filters: `mission_id?`, `status?` (open|acknowledged), `severity?`, `rule_id?`, `start?`, `end?`.
- Paginated, newest first: `{ id, mission_id, ts, rule_id, severity, zone, message, track_key, entity_id, frame_id, status, details }`.
- `message` is S2 style, e.g. `"Person loitering at main gate, 00:01."`

### POST /api/v1/alerts/{alert_id}/acknowledge
- 200: the updated alert.
- 404: `ALERT_NOT_FOUND`.

## Frame index
### GET /api/v1/frames
- Filters: `mission_id?`, `start?`, `end?`, `zone?`, `object_class?` (person|vehicle|animal|other), `label?` (e.g. truck; substring match on observation label), `color?`.
- Paginated, ordered by `ts`: `{ id, mission_id, frame_no, ts, zone, caption, image_url, objects: [{ track_key, object_class, label, attributes }] }`.

### GET /api/v1/frames/{frame_id}
- 200: frame + observations + telemetry at that time.
- 404: `FRAME_NOT_FOUND`.

### GET /api/v1/frames/{frame_id}/image
- 200: JPEG.
- 404: `IMAGE_NOT_FOUND` (text-mode frames have no image).

## Search
### GET /api/v1/search
- Query: `q` str (1–300), `mission_id?`, `start?`, `end?`, `zone?`, `object_class?`, `limit` (1–50, default 10).
- 200: `{ "query", "results": [{ frame fields…, "score", "matched_by": ["text","vector","filter"] }], "total_candidates" }`.
- Hybrid (full-text + vector + filters, RRF). When embeddings are unavailable, it degrades to full-text + filters and sets `"degraded": true`.

## Entities
### GET /api/v1/entities
- Filters: `object_class?`, `min_visits?`.
- Paginated: `{ id, object_class, label, attributes, first_seen, last_seen, visit_count }`.

### GET /api/v1/entities/{entity_id}
- 200: entity + `visits: [{ track_key, mission_id, first_seen, last_seen, first_zone, last_zone, best_frame_id }]`.
- 404: `ENTITY_NOT_FOUND`.

## Summaries
### POST /api/v1/missions/{mission_id}/summaries/build
- Builds the missing window summaries, then the rollups.
- 200: `{ "windows_built": int, "mission_summary": str, "one_line": str }`.
- Errors: 404 `MISSION_NOT_FOUND` · 409 `MISSION_NOT_COMPLETED` · 503 `LLM_UNAVAILABLE`.

### GET /api/v1/missions/{mission_id}/summaries
- Query: `level?` (window|segment|mission|one_line), `page`, `page_size`.
- 200: `{ "items": [{ id, level, start_ts, end_ts, text, event_ids }], "pagination": {...} }`, ordered by `start_ts`.

## Agent
### POST /api/v1/agent/chat
Request:
```json
{ "message": str (1–2000), "thread_id": str? (omit to start a new thread), "mission_id": int? }
```
- 200:
  ```json
  { "thread_id": str, "answer": str,
    "citations": [{ "kind": "frame"|"alert"|"event"|"summary", "id": int }],
    "recommendations": [str], "tool_calls": int,
    "dropped_citations": int, "input_tokens": int, "output_tokens": int }
  ```
- `dropped_citations`: citations the model gave that did not match a real frame/alert and were removed.
- `input_tokens`/`output_tokens`: this turn only, to show context stays bounded as missions grow.
- Errors: 422 · 503 `LLM_UNAVAILABLE`.

## Rules
### GET /api/v1/rules
200: the active rules as parsed objects.

### POST /api/v1/rules/generate: draft rules from a plain-English policy (AI-generated component)
Request: `{ "policy": str (1–5000) }`.
- 200: `{ "yaml": str, "rules": [...], "valid": bool, "errors": [str] }`. The rules are **not** applied; a human reviews them first.
- 503: `LLM_UNAVAILABLE`.

## Stream
### GET /api/v1/stream?mission_id=
Server-Sent Events. Event types: `frame`, `telemetry`, `log`, `alert`, `mission`. Each `data:` is JSON. A keep-alive comment is sent every 15 s.

## Dashboard (HTML)
`/`, `/missions/{id}`, `/alerts`, `/search`, `/entities`, `/chat`, `/rules`.

## Changelog
- 2026-11-30: v1 contract created.
