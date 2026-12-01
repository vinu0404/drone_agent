"""Record the demo video scene by scene from the real running app (no mock data).

Runs in Docker next to the API (see the `recorder` service in docker-compose.yml):

    docker compose --profile demo run --rm recorder                 # all scenes
    docker compose --profile demo run --rm recorder python demo/record.py --only 08_chat

Each scene is one browser context recorded at 1920x1080 -> demo/out/scenes/<name>.webm.
Timings for the voiceover go to demo/out/scenes.json. The database is reset first so the
patrol and alerts shown are produced live by the pipeline during the recording.
"""

import argparse
import json
import os
import time
from pathlib import Path

import httpx
import psycopg
from playwright.sync_api import Page, sync_playwright

BASE = os.environ.get("APP_URL", "http://api:8000")
OUT = Path(__file__).parent / "out"
SCENES_DIR = OUT / "scenes"
W, H = 1920, 1080
ROOT = Path(__file__).resolve().parents[1]

# A visible cursor: headless recordings don't draw the OS pointer.
CURSOR_JS = """
window.addEventListener('DOMContentLoaded', () => {
  const c = document.createElement('div');
  c.id = '__cursor';
  c.style.cssText = 'position:fixed;z-index:2147483647;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;' +
    'background:rgba(255,255,255,.85);border:2px solid #0ea5e9;box-shadow:0 0 0 6px rgba(14,165,233,.18);pointer-events:none;' +
    'transition:transform .12s ease;left:-50px;top:-50px';
  document.body.appendChild(c);
  document.addEventListener('mousemove', e => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true);
  document.addEventListener('mousedown', () => c.style.transform = 'scale(.7)', true);
  document.addEventListener('mouseup', () => c.style.transform = 'scale(1)', true);
});
"""


class Director:
    """Human-paced actions: visible mouse travel, typing at reading speed, pauses for narration."""

    def __init__(self, page: Page):
        self.page, self.x, self.y = page, W / 2, H / 2

    def hold(self, seconds: float) -> None:
        self.page.wait_for_timeout(int(seconds * 1000))

    def move_to(self, selector: str) -> None:
        box = self.page.locator(selector).first.bounding_box()
        tx, ty = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.page.mouse.move(tx, ty, steps=28)
        self.x, self.y = tx, ty
        self.hold(0.25)

    def click(self, selector: str, pause: float = 0.6) -> None:
        self.move_to(selector)
        self.page.locator(selector).first.click()
        self.hold(pause)

    def type(self, selector: str, text: str, clear: bool = True) -> None:
        self.click(selector, 0.3)
        if clear:
            self.page.locator(selector).first.fill("")
        self.page.locator(selector).first.press_sequentially(text, delay=55)
        self.hold(0.5)

    def scroll(self, dy: int, steps: int = 12) -> None:
        for _ in range(steps):
            self.page.mouse.wheel(0, dy / steps)
            self.hold(0.04)


# ---- scenes -----------------------------------------------------------------------------

def card(d: Director, title: str, lines: list[str], seconds: float, diagram: str = "") -> None:
    # staggered fade-in + a pulsing accent: keeps the screen changing so the recorder writes frames
    items = "".join(f"<li style='opacity:0;animation:in .6s ease {0.4 + i * 0.5:.1f}s forwards'>{line}</li>"
                    for i, line in enumerate(lines))
    d.page.set_content(f"""<html><body style="margin:0;background:#0b1118;color:#e6edf3;font-family:Inter,Segoe UI,system-ui,sans-serif;
      display:grid;place-items:center;height:100vh"><style>@keyframes in{{to{{opacity:1}}}}@keyframes pulse{{50%{{opacity:.35}}}}</style>
      <div style="width:1400px">
      <div style="color:#38bdf8;letter-spacing:.18em;font-size:20px;text-transform:uppercase"><span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:#38bdf8;margin-right:12px;animation:pulse 1.6s ease-in-out infinite"></span>Drone Security Analyst Agent</div>
      <h1 style="font-size:64px;margin:14px 0 26px">{title}</h1>
      <ul style="font-size:30px;line-height:1.6;color:#b6c2cf;padding-left:30px">{items}</ul>{diagram}</div></body></html>""")
    d.hold(seconds)


ARCH = """<div style="display:flex;gap:14px;align-items:center;margin-top:34px;font-size:22px">""" + "".join(
    f"""<div style="border:1px solid #2b3a4a;background:#111a24;border-radius:10px;padding:16px 18px;text-align:center;min-width:150px">{t}</div>
    {'<div style="color:#38bdf8;font-size:28px">→</div>' if i < 5 else ''}"""
    for i, t in enumerate(["Drone frames<br><small style='color:#7d8b99'>text or video</small>",
                           "Vision (GPU)<br><small style='color:#7d8b99'>detect · track · VLM</small>",
                           "Rules engine<br><small style='color:#7d8b99'>real-time alerts</small>",
                           "Frame index<br><small style='color:#7d8b99'>Postgres + pgvector</small>",
                           "Summaries<br><small style='color:#7d8b99'>bounded context</small>",
                           "Agent<br><small style='color:#7d8b99'>LangChain + gpt-5.6-luna</small>"])) + "</div>"


def s01_title(d: Director, ctx: dict) -> None:
    card(d, "Watching a property from a patrolling drone", [
        "Indexes every frame, raises security alerts in real time",
        "Answers questions about what happened, with evidence",
        "Same pipeline for text-simulated patrols and real drone video",
    ], 9, ARCH)


def s02_live_patrol(d: Director, ctx: dict) -> None:
    d.page.goto(f"{BASE}/")
    d.hold(2.5)
    d.page.locator("#scenario-pick").select_option("day_and_night_patrol.txt")
    d.hold(1.5)
    d.move_to("#scenario-text")
    d.hold(3)
    d.type("input[name=name]", "Day and night patrol")
    d.page.locator("select[name=replay_speed]").select_option("60")
    d.click("#start-form button[type=submit]", 0.5)
    d.page.wait_for_url("**/missions/*", timeout=15000)
    ctx["patrol_id"] = int(d.page.url.rstrip("/").split("/")[-1])
    # watch the real replay: frames, map, telemetry, alerts arrive over SSE
    deadline = time.time() + 120
    while time.time() < deadline:
        if d.page.locator("#status").inner_text().strip() == "completed":
            break
        d.hold(1)
    d.hold(2)
    d.move_to("#alerts")
    d.hold(4)
    d.move_to("#map")
    d.hold(2)


def s03_video(d: Director, ctx: dict) -> None:
    d.page.goto(f"{BASE}/")
    d.hold(2)
    d.page.locator("#bundle-pick").select_option("truck_gate")
    d.hold(1.5)
    d.type("input[name=name]", "Truck at main gate (drone video)")
    d.page.locator("input[name=drone_id]").fill("drone-2")
    d.page.locator("select[name=replay_speed]").select_option("1")
    d.click("#start-form button[type=submit]", 0.5)
    d.page.wait_for_url("**/missions/*", timeout=15000)
    ctx["video_id"] = int(d.page.url.rstrip("/").split("/")[-1])
    deadline = time.time() + 90
    while time.time() < deadline and d.page.locator("#status").inner_text().strip() != "completed":
        d.hold(1)
    d.hold(2)
    d.move_to("#log")
    d.hold(5)


def s04_alerts(d: Director, ctx: dict) -> None:
    d.page.goto(f"{BASE}/alerts")
    d.hold(4)
    d.page.locator("#f-sev").select_option("critical")
    d.hold(3)
    d.page.locator("#f-sev").select_option("")
    d.hold(1.5)
    d.click("#rows tr:has-text('loitering') button", 1.5)
    d.hold(3)


def s05_search(d: Director, ctx: dict) -> None:
    d.page.goto(f"{BASE}/search")
    d.hold(2)
    d.type("#q", "show all truck events")
    d.page.keyboard.press("Enter")
    d.page.wait_for_selector("#results .result", timeout=30000)
    d.hold(6)
    d.type("#q", "person in a black hoodie at night")
    d.page.keyboard.press("Enter")
    d.hold(2)
    d.page.wait_for_selector("#results .result", timeout=30000)
    d.hold(5)


def s06_entities(d: Director, ctx: dict) -> None:
    d.page.goto(f"{BASE}/entities")
    d.hold(3)
    d.click("#repeat", 2)
    d.move_to("#cards .card")
    d.hold(4)


def s07_summaries(d: Director, ctx: dict) -> None:
    d.page.goto(f"{BASE}/missions/{ctx['patrol_id']}")
    d.hold(2)
    d.scroll(500)
    d.click("#build-sum", 0.5)
    d.page.wait_for_function("document.getElementById('sum-mission').textContent.trim().length > 0", timeout=240000)
    d.hold(1)
    d.page.locator("#sum-mission").evaluate("el => el.scrollIntoView({behavior: 'smooth', block: 'end'})")
    d.hold(1.5)
    d.move_to("#sum-one")
    d.hold(8)


def ask(d: Director, question: str) -> None:
    n = d.page.locator(".msg.bot:not(.sub)").count()
    d.type("#q", question)
    d.page.keyboard.press("Enter")
    d.page.wait_for_function(f"document.querySelectorAll('.msg.bot:not(.sub)').length > {n}", timeout=120000)
    d.hold(1.5)
    d.page.locator(".msg.bot").last.scroll_into_view_if_needed()
    d.hold(6)


def s08_chat(d: Director, ctx: dict) -> None:
    d.page.goto(f"{BASE}/chat?mission_id={ctx['patrol_id']}")
    d.hold(2.5)
    ask(d, "What happened at the main gate last night?")
    cite = d.page.locator(".msg.bot").last.locator("button.chip").first
    if cite.count():
        d.move_to(".msg.bot >> nth=-1 >> button.chip >> nth=0")
        cite.click()
        d.hold(5)
    ask(d, "Was that person still there at 00:05?")
    ask(d, "How many times did the blue Ford F150 visit, and when?")
    ask(d, "What should the guard do now?")


def s09_rules(d: Director, ctx: dict) -> None:
    d.page.goto(f"{BASE}/rules")
    d.hold(3)
    d.move_to("#policy")
    d.hold(3)
    d.click("#go", 0.5)
    d.page.wait_for_selector("#valid:not([hidden])", timeout=180000)
    d.hold(1)
    d.move_to("#yaml")
    d.hold(7)


def s10_results(d: Director, ctx: dict) -> None:
    sc = json.loads((ROOT / "docs/results/scalability.json").read_text())
    ev = json.loads((ROOT / "docs/results/agent_eval.json").read_text())["summary"]
    vi = max(json.loads((ROOT / "docs/results/vision_okutama_4k.json").read_text())["runs"], key=lambda r: r["recall"])
    tok = sc["agent_tokens_per_answer"]
    long_key = next(k for k in tok if k != "1h")
    card(d, "Measured, not claimed", [
        f"{sc['drones']} drones × {sc['hours_per_drone']:.0f} h = {sc['frames_processed']:,} frames in {sc['wall_time_s']:.0f} s"
        f" · alert latency p95 {sc['alert_latency_ms']['p95']:.0f} ms",
        f"Agent input tokens per answer: {tok['1h']['input_tokens']:,} (1 h mission) vs {tok[long_key]['input_tokens']:,} (24 h mission)",
        f"Agent eval: {ev['passed']}/{ev['questions']} questions pass, median {ev['median_latency_s']} s",
        f"Detector on real drone footage (Okutama, 4K, tiled): precision {vi['precision']:.0%}, recall {vi['recall']:.0%}"
        " — people seen from above need an aerial-trained detector",
    ], 14)


def s11_close(d: Director, ctx: dict) -> None:
    d.page.goto(f"{BASE}/docs")
    d.hold(5)
    card(d, "Thank you", ["Code, tests and results: github.com/vinu0404/drone_agent",
                          "README → run it with one docker compose command"], 6)


SCENES = [("01_title", s01_title), ("02_live_patrol", s02_live_patrol), ("03_video", s03_video),
          ("04_alerts", s04_alerts), ("05_search", s05_search), ("06_entities", s06_entities),
          ("07_summaries", s07_summaries), ("08_chat", s08_chat), ("09_rules", s09_rules),
          ("10_results", s10_results), ("11_close", s11_close)]


def reset_database() -> None:
    with psycopg.connect(os.environ["DB_URL"], autocommit=True) as conn:
        conn.execute("TRUNCATE alerts, events, observations, tracks, entities, summaries, telemetry, frames, missions "
                     "RESTART IDENTITY CASCADE")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="scene names to (re)record; others are kept")
    args = ap.parse_args()
    SCENES_DIR.mkdir(parents=True, exist_ok=True)
    state_path = OUT / "state.json"
    ctx = json.loads(state_path.read_text()) if state_path.exists() else {}
    timings = json.loads((OUT / "scenes.json").read_text()) if (OUT / "scenes.json").exists() else {}
    httpx.get(f"{BASE}/health", timeout=10).raise_for_status()
    if not args.only:
        reset_database()
        ctx = {}

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for name, fn in SCENES:
            if args.only and name not in args.only:
                continue
            context = browser.new_context(viewport={"width": W, "height": H}, color_scheme="dark",
                                          record_video_dir=str(SCENES_DIR / "_tmp"), record_video_size={"width": W, "height": H})
            context.add_init_script(CURSOR_JS)
            page = context.new_page()
            started = time.time()
            fn(Director(page), ctx)
            duration = round(time.time() - started, 1)
            video = page.video
            context.close()
            Path(video.path()).replace(SCENES_DIR / f"{name}.webm")
            timings[name] = duration
            state_path.write_text(json.dumps(ctx))
            (OUT / "scenes.json").write_text(json.dumps(timings, indent=2))
            print(f"{name}: {duration}s", flush=True)
        browser.close()


if __name__ == "__main__":
    main()
