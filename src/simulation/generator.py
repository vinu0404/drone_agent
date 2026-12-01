"""Deterministic scenario generator for long, multi-drone patrols (scalability tests).

Each drone patrols every `patrol_every_min` minutes, visits a random route of zones, and
writes a frame every `frame_every_s` seconds. Visitors come from a fixed pool, so some
vehicles return several times a day (exercising re-identification and repeat-visit
alerts); intruders sometimes appear at night and may loiter. Same seed -> same text.
"""

import random
from datetime import date, datetime, timedelta

from common.site import Site

VEHICLES = [
    "Blue Ford F150 pickup truck", "White Tata Ace truck", "Red Toyota Hilux", "Silver Maruti Swift car",
    "Black Mahindra Thar", "Grey Ashok truck", "White van", "Yellow bus", "Green Honda City car",
]
PEOPLE = ["person in a black hoodie", "man in a grey jacket", "woman in a red coat", "worker in an orange vest",
          "guard in a blue uniform", "man in a white shirt"]
ACTIONS_V = ["entering", "parked", "leaving", "idling"]
ACTIONS_P = ["walking", "standing", "carrying a box", "looking around"]


def generate_scenario(site: Site, day: date, hours: float, seed: int, patrol_every_min: int = 15,
                      frame_every_s: int = 30, patrol_len_min: int = 6) -> str:
    rng = random.Random(seed)
    zones = [z for z in site.zones if z.id != site.dock_zone]
    lines = [f"# generated: seed={seed} hours={hours}", f"Date: {day.isoformat()}"]
    t = datetime.combine(day, datetime.min.time())
    end = t + timedelta(hours=hours)
    frame_no, battery = 1, 100.0
    while t < end:
        lines.append(f"Time: {t:%H:%M:%S}, Location: {site.dock_zone}, Altitude: 0, Battery: {battery:.0f}, Link: -50")
        lines.append(f"Frame {frame_no}: Drone docked, no activity")
        frame_no += 1
        battery = 100.0
        route = rng.sample(zones, k=min(len(zones), 3))
        night = t.hour < 5
        ft = t + timedelta(seconds=frame_every_s)
        steps = (patrol_len_min * 60) // frame_every_s
        intruder = rng.choice(PEOPLE[:3]) if night and rng.random() < 0.3 else None
        for i in range(steps):
            zone = route[min(i * len(route) // steps, len(route) - 1)]
            battery -= rng.uniform(0.3, 0.8)
            link = rng.randint(-80, -55) if rng.random() > 0.02 else -95
            lines.append(f"Time: {ft:%H:%M:%S}, Location: {zone.name}, Altitude: {rng.randint(30, 60)}, "
                         f"Battery: {max(battery, 5):.0f}, Link: {link}")
            if intruder and zone.id in ("main_gate", "perimeter"):
                desc = f"{intruder.capitalize()} {rng.choice(ACTIONS_P)} at the {zone.name}"
            elif rng.random() < 0.35:
                if rng.random() < 0.6:
                    desc = f"{rng.choice(VEHICLES)} {rng.choice(ACTIONS_V)} at the {zone.name}"
                else:
                    desc = f"{rng.choice(PEOPLE).capitalize()} {rng.choice(ACTIONS_P)} at the {zone.name}"
            else:
                desc = f"{zone.name.capitalize()} clear, no people"
            lines.append(f"Frame {frame_no}: {desc}")
            frame_no += 1
            ft += timedelta(seconds=frame_every_s)
        t += timedelta(minutes=patrol_every_min)
    return "\n".join(lines) + "\n"
