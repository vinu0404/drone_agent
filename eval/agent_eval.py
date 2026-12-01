"""Agent evaluation against the running API (real gpt-5.6-luna). Starts the demo scenario as a
mission, asks every question in agent_questions.jsonl (follow-ups share a thread), and scores:
  - exact checks: required facts present / forbidden claims absent;
  - citation checks: cited alerts/frames exist and are the right ones;
  - LLM judge (gpt-5.6-luna, separate call): grounded + answers the question + actionable advice.

    docker compose run --rm tests python eval/agent_eval.py --base-url http://api:8000
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from openai import OpenAI
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo("Asia/Kolkata")


def local(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(TZ).strftime("%d %b %H:%M")


class Judgement(BaseModel):
    answers_question: bool
    grounded_in_evidence: bool
    recommendations_actionable: bool
    reason: str


JUDGE = """You grade a security analyst assistant. You get the operator's question, the facts that
are true for this patrol, and the assistant's answer. Judge strictly:
- answers_question: it answers what was asked;
- grounded_in_evidence: every factual claim is supported by the facts (no invented times, objects, places);
- recommendations_actionable: the recommendations are concrete next steps (or say what to keep monitoring)."""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--out", default=str(ROOT / "docs" / "results" / "agent_eval.json"))
    args = ap.parse_args()
    c = httpx.Client(base_url=args.base_url, timeout=180)
    judge = OpenAI(api_key=os.environ["OPENAI_API_KEY"], max_retries=4, timeout=90)
    model = os.environ.get("OPENAI_LLM_MODEL", "gpt-5.6-luna")

    m = c.post("/api/v1/missions", json={"name": "agent-eval", "drone_id": "drone-1", "start_date": "2026-11-30",
                                          "scenario_text": (ROOT / "scenarios" / "day_and_night_patrol.txt").read_text()}).json()
    while c.get(f"/api/v1/missions/{m['id']}").json()["status"] not in ("completed", "failed"):
        time.sleep(0.3)
    c.post(f"/api/v1/missions/{m['id']}/summaries/build").raise_for_status()
    alerts = c.get("/api/v1/alerts", params={"mission_id": m["id"], "page_size": 100}).json()["items"]
    logs = c.get(f"/api/v1/missions/{m['id']}/logs", params={"page_size": 100}).json()["items"]
    frames = c.get("/api/v1/frames", params={"mission_id": m["id"], "page_size": 100}).json()["items"]
    entities = c.get("/api/v1/entities", params={"page_size": 100}).json()["items"]
    facts = "\n".join(
        ["ALERTS (id, time, rule, severity, status, frame):"]
        + [f"  alert {a['id']} | {local(a['ts'])} | {a['rule_id']} | {a['severity']} | {a['status']} | frame {a['frame_id']} | {a['message']}" for a in alerts]
        + ["FRAMES (id, time, zone, caption):"]
        + [f"  frame {f['id']} | {local(f['ts'])} | {f['zone_name']} | {f['caption']} | objects: {[o['label'] for o in f['objects']]}" for f in frames]
        + ["EVENT LOG:"] + [f"  {l['message']}" for l in logs]
        + ["TELEMETRY (local times; GPS is OK in every sample unless a line says GPS: lost):"]
        + [f"  {line}" for line in (ROOT / "scenarios" / "day_and_night_patrol.txt").read_text().splitlines() if line.startswith("Time")]
        + ["DISTINCT PEOPLE TRACKED: 4 (black hoodie at the gate, grey jacket in the fuel depot, two workers in orange vests)",
           "DISTINCT VEHICLES: 3 (blue Ford F150 - visited twice, white van, red Toyota Hilux)"]
    )
    rule_by_alert = {a["id"]: a["rule_id"] for a in alerts}
    truck_frames = {f["id"] for f in c.get("/api/v1/frames", params={"mission_id": m["id"], "label": "truck"}).json()["items"]}

    threads, results, transcript = {}, [], {}
    for line in (ROOT / "eval" / "agent_questions.jsonl").read_text().splitlines():
        q = json.loads(line)
        body = {"message": q["question"], "mission_id": m["id"], "thread_id": threads.get(q.get("follow_up_of"))}
        t0 = time.perf_counter()
        r = c.post("/api/v1/agent/chat", json=body)
        latency = time.perf_counter() - t0
        if r.status_code != 200:
            results.append({"id": q["id"], "error": r.text, "passed": False})
            continue
        a = r.json()
        threads[q["id"]] = a["thread_id"]
        transcript[q["id"]] = f"Q: {q['question']}\nA: {a['answer']}"
        history = transcript.get(q.get("follow_up_of"), "")
        text = (a["answer"] + " " + " ".join(a["recommendations"])).lower()
        checks = {}
        if "must_include" in q:
            checks["must_include"] = all(s.lower() in text for s in q["must_include"])
        for key in ("must_include_any", "must_include_any_2"):
            if key in q:
                checks[key] = any(s.lower() in text for s in q[key])
        if "forbid_any" in q:
            checks["forbid_any"] = not any(s.lower() in text for s in q["forbid_any"])
        cited_rules = {rule_by_alert.get(x["id"]) for x in a["citations"] if x["kind"] == "alert"}
        if "must_cite_rules" in q:
            checks["cites_right_alerts"] = set(q["must_cite_rules"]) <= cited_rules
        if "must_cite_frames_with_label" in q:
            cited = {x["id"] for x in a["citations"] if x["kind"] == "frame"}
            checks["cites_right_frames"] = bool(cited) and cited <= truck_frames
        if q.get("needs_recommendations"):
            checks["has_recommendations"] = bool(a["recommendations"])
        checks["no_dropped_citations"] = a.get("dropped_citations", 0) == 0
        verdict = judge.responses.parse(
            model=model, instructions=JUDGE, text_format=Judgement, reasoning={"effort": "low"},
            input=f"EARLIER IN THIS CONVERSATION:\n{history or '(none)'}\n\nQUESTION: {q['question']}\n\n"
                  f"FACTS (frame and alert ids listed here are valid evidence):\n{facts}\n\nANSWER: {a['answer']}\n"
                  f"RECOMMENDATIONS: {a['recommendations']}",
        ).output_parsed
        checks["judge_answers"] = verdict.answers_question
        checks["judge_grounded"] = verdict.grounded_in_evidence
        checks["judge_actionable"] = verdict.recommendations_actionable
        passed = all(checks.values())
        results.append({"id": q["id"], "question": q["question"], "answer": a["answer"],
                        "recommendations": a["recommendations"], "citations": a["citations"], "checks": checks,
                        "judge_reason": verdict.reason, "passed": passed, "latency_s": round(latency, 1),
                        "tool_calls": a["tool_calls"], "input_tokens": a.get("input_tokens"),
                        "output_tokens": a.get("output_tokens")})
        print(f"{q['id']} {'PASS' if passed else 'FAIL'} {latency:5.1f}s {checks if not passed else ''}")

    n = len(results)
    summary = {
        "questions": n, "passed": sum(r["passed"] for r in results),
        "pass_rate": round(sum(r["passed"] for r in results) / n, 3),
        "grounded_rate": round(sum(r.get("checks", {}).get("judge_grounded", False) for r in results) / n, 3),
        "citation_rate": round(sum(bool(r.get("citations")) for r in results) / n, 3),
        "median_latency_s": sorted(r.get("latency_s", 0) for r in results)[n // 2],
        "mean_input_tokens": round(sum(r.get("input_tokens") or 0 for r in results) / n),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "results": results}, indent=2))
    print(json.dumps(summary, indent=2))
    sys.exit(0 if summary["pass_rate"] >= 0.9 else 1)


if __name__ == "__main__":
    main()
