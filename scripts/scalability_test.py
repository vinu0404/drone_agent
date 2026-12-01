"""Scalability test: N drones x H hours of patrol replayed concurrently through the real API.

Measures ingest throughput, per-frame processing (= alert) latency, search latency at the
resulting index size, and, optionally, agent token use on a short vs a long mission to show
that the LLM context stays bounded.

    docker compose run --rm tests python scripts/scalability_test.py --base-url http://api:8000 \
        --drones 10 --hours 24 [--agent]
"""

import argparse
import json
import statistics
import sys
import threading
import time
from datetime import date
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from common.site import load_site  # noqa: E402
from simulation.generator import generate_scenario  # noqa: E402


def pct(values, p):
    values = [v for v in values if v is not None]
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))], 2)


class StreamCollector(threading.Thread):
    """Reads the SSE stream for all missions and records frame/alert timings."""

    def __init__(self, base_url: str):
        super().__init__(daemon=True)
        self.base_url, self.frame_ms, self.alert_ms, self.ready = base_url, [], [], threading.Event()
        self.stop = False

    def run(self):
        with httpx.stream("GET", f"{self.base_url}/api/v1/stream", timeout=None) as r:
            event = None
            for line in r.iter_lines():
                self.ready.set()
                if self.stop:
                    return
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: ") and event in ("frame", "alert"):
                    data = json.loads(line[6:])
                    (self.frame_ms if event == "frame" else self.alert_ms).append(
                        data.get("processing_ms") if event == "frame" else data.get("latency_ms"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--drones", type=int, default=10)
    ap.add_argument("--hours", type=float, default=24)
    ap.add_argument("--agent", action="store_true", help="also measure agent tokens (calls the OpenAI API)")
    ap.add_argument("--out", default=str(ROOT / "docs" / "results" / "scalability.json"))
    args = ap.parse_args()

    site = load_site(ROOT / "config" / "site.yaml")
    client = httpx.Client(base_url=args.base_url, timeout=120)
    collector = StreamCollector(args.base_url)
    collector.start()
    collector.ready.wait(10)

    scenarios = [generate_scenario(site, date(2026, 11, 30), args.hours, seed=100 + i) for i in range(args.drones)]
    print(f"Generated {args.drones} scenarios, {sum(s.count('Frame ') for s in scenarios)} frames total")

    t0 = time.perf_counter()
    ids = []
    for i, text in enumerate(scenarios):
        r = client.post("/api/v1/missions", json={"name": f"scale-{args.drones}x{args.hours}h-{i}", "drone_id": f"drone-{i + 1}",
                                                  "scenario_text": text, "start_date": "2026-11-30", "replay_speed": 0})
        r.raise_for_status()
        ids.append(r.json()["id"])
    pending = set(ids)
    while pending:
        time.sleep(0.5)
        for mid in list(pending):
            m = client.get(f"/api/v1/missions/{mid}").json()
            if m["status"] in ("completed", "failed"):
                if m["status"] == "failed":
                    print("mission failed:", m)
                pending.discard(mid)
    wall = time.perf_counter() - t0
    time.sleep(1)  # let the last SSE messages arrive
    collector.stop = True

    frames = sum(client.get(f"/api/v1/missions/{mid}").json()["frame_count"] for mid in ids)
    alerts_total = sum(client.get("/api/v1/alerts", params={"mission_id": mid, "page_size": 1}).json()["pagination"]["total_count"]
                       for mid in ids)
    frames_total = client.get("/api/v1/frames", params={"page_size": 1}).json()["pagination"]["total_count"]

    queries = ["show all truck events", "person in a black hoodie", "blue ford", "someone near the fence at night",
               "white van parked", "worker carrying a box", "red Toyota Hilux at the garage", "man in a grey jacket"]
    search_ms = []
    for _ in range(3):
        for q in queries:
            s = time.perf_counter()
            client.get("/api/v1/search", params={"q": q, "limit": 10}).raise_for_status()
            search_ms.append((time.perf_counter() - s) * 1000)

    result = {
        "drones": args.drones, "hours_per_drone": args.hours, "missions": len(ids),
        "frames_processed": frames, "frames_in_index_total": frames_total, "alerts_raised": alerts_total,
        "wall_time_s": round(wall, 1), "throughput_frames_per_s": round(frames / wall, 1),
        "mission_hours_per_wall_second": round(args.drones * args.hours / wall, 2),
        "frame_processing_ms": {"p50": pct(collector.frame_ms, 50), "p95": pct(collector.frame_ms, 95),
                                "max": pct(collector.frame_ms, 100), "samples": len(collector.frame_ms)},
        "alert_latency_ms": {"p50": pct(collector.alert_ms, 50), "p95": pct(collector.alert_ms, 95),
                             "samples": len(collector.alert_ms)},
        "search_ms": {"p50": pct(search_ms, 50), "p95": pct(search_ms, 95), "queries": len(search_ms)},
    }

    if args.agent:
        short = generate_scenario(site, date(2026, 12, 2), 1, seed=1)
        r = client.post("/api/v1/missions", json={"name": "agent-1h", "drone_id": "drone-a", "scenario_text": short,
                                                  "start_date": "2026-12-02", "replay_speed": 0}).json()
        while client.get(f"/api/v1/missions/{r['id']}").json()["status"] not in ("completed", "failed"):
            time.sleep(0.5)
        usage = {}
        for label, mid in (("1h", r["id"]), (f"{args.hours}h", ids[0])):
            a = client.post("/api/v1/agent/chat", json={"message": "Which vehicles visited more than once, and were there any night alerts?",
                                                        "mission_id": mid}).json()
            usage[label] = {"input_tokens": a.get("input_tokens"), "output_tokens": a.get("output_tokens"),
                            "tool_calls": a.get("tool_calls")}
        result["agent_tokens_per_answer"] = usage

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
