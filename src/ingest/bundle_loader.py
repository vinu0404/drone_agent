"""Load a processed-video bundle (written by vision/ on the GPU host) into a MissionTimeline.

Bundle layout:
    manifest.json        {"clip": str, "zone": str (zone id), "fps_sampled": float,
                          "source_url"?: str, "credit"?: str}
    observations.jsonl   one line per sampled frame:
                         {"frame_no": int, "t": float seconds from clip start, "caption": str,
                          "image": "keyframes/000012.jpg" | null, "is_keyframe": bool,
                          "zone"?: str,
                          "objects": [{"track_id": int, "object_class": str, "label": str,
                                       "attributes": {...}, "confidence": float, "bbox": [x1,y1,x2,y2],
                                       "embedding"?: [768 floats]}]}
    telemetry.jsonl      optional; {"t": float, "lat", "lon", "alt_m", "battery_pct", ...}
                         When absent, telemetry is simulated at the zone centroid every 5 s.
"""

import json
from datetime import datetime, timedelta
from pathlib import Path

from common.errors import BadRequestError, NotFoundError
from common.site import Site
from pipeline.models import FrameObservation, MissionTimeline, ObjectObservation, TelemetrySample


class BundleError(BadRequestError):
    error_code = "BUNDLE_INVALID"


def resolve_bundle_dir(data_dir: Path, bundle_dir: str) -> Path:
    """Only directories under DATA_DIR may be read (no path traversal)."""
    base = data_dir.resolve()
    path = (base / bundle_dir).resolve()
    if base != path and base not in path.parents:
        raise BundleError("bundle_dir must be inside the data directory")
    if not (path / "observations.jsonl").is_file() or not (path / "manifest.json").is_file():
        raise NotFoundError("Bundle not found", error_code="BUNDLE_NOT_FOUND")
    return path


def load_bundle(path: Path, site: Site, drone_id: str, start_time: datetime, mission_id_prefix: str) -> MissionTimeline:
    manifest = json.loads((path / "manifest.json").read_text())
    default_zone = manifest.get("zone")
    if default_zone and site.zone(default_zone) is None:
        raise BundleError(f"manifest zone '{default_zone}' is not a site zone")

    frames: list[FrameObservation] = []
    for lineno, line in enumerate((path / "observations.jsonl").read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
            ts = start_time + timedelta(seconds=float(rec["t"]))
            image = rec.get("image")
            if image:
                image_path = (path / image).resolve()
                if path not in image_path.parents or not image_path.is_file():
                    raise ValueError(f"image '{image}' missing or outside the bundle")
                image = str(image_path)
            objects = [
                ObjectObservation(
                    object_class=o["object_class"], label=o["label"], attributes=o.get("attributes", {}),
                    confidence=o.get("confidence"), bbox=o.get("bbox"),
                    track_key=f"{mission_id_prefix}v{int(o['track_id'])}", embedding=o.get("embedding"),
                )
                for o in rec.get("objects", [])
            ]
            frames.append(FrameObservation(
                frame_no=int(rec["frame_no"]), ts=ts, caption=rec.get("caption") or "", zone=rec.get("zone") or default_zone,
                objects=objects, image_path=image, is_keyframe=bool(rec.get("is_keyframe", True)), source="video",
            ))
        except (KeyError, ValueError, TypeError) as e:
            raise BundleError(f"observations.jsonl line {lineno}: {e}") from e
    if not frames:
        raise BundleError("bundle has no frames")
    frames.sort(key=lambda f: (f.ts, f.frame_no))

    telemetry: list[TelemetrySample] = []
    tel_path = path / "telemetry.jsonl"
    if tel_path.is_file():
        for line in tel_path.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                t = start_time + timedelta(seconds=float(rec.pop("t")))
                telemetry.append(TelemetrySample(ts=t, drone_id=drone_id, zone=site.zone_at(rec["lat"], rec["lon"]), **rec))
    else:
        zone = default_zone or site.dock_zone
        lat, lon = site.zone(zone).centroid
        t, end = frames[0].ts, frames[-1].ts
        while t <= end:
            telemetry.append(TelemetrySample(ts=t, drone_id=drone_id, lat=lat, lon=lon, alt_m=40, battery_pct=80, zone=zone))
            t += timedelta(seconds=5)
    return MissionTimeline(drone_id=drone_id, telemetry=telemetry, frames=frames)
