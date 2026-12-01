"""Offline video pipeline for the GPU host (Lightning AI L4 or Colab T4).

    sample (2 fps) -> RF-DETR-M detect -> ByteTrack -> keyframe gate -> Qwen3-VL-4B (vLLM, JSON)
                   -> SigLIP2 embedding of each track's best crop -> bundle for the app

Usage (on the GPU host, after `pip install -r vision/requirements-gpu.txt` and starting vLLM):
    python -m vision.pipeline --video clip.mp4 --zone main_gate --out data/bundles/gate_night \
        --start-s 4 --end-s 34 --vlm-url http://localhost:8001/v1 --vlm-model Qwen/Qwen3-VL-4B-Instruct

The bundle format is documented in src/ingest/bundle_loader.py.
"""

import argparse
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from vision.keyframes import KeyframeGate
from vision.vlm import VLMResult

COCO_TO_CLASS = {
    "person": "person", "car": "vehicle", "truck": "vehicle", "bus": "vehicle", "motorcycle": "vehicle",
    "bicycle": "vehicle", "dog": "animal", "cat": "animal", "horse": "animal", "cow": "animal", "sheep": "animal",
}
ZONE_NAMES = {"main_gate": "main gate", "parking": "parking lot", "garage": "garage", "warehouse": "warehouse",
              "perimeter": "perimeter fence", "restricted_area": "fuel depot", "dock": "drone dock"}


@dataclass
class TrackMemory:
    object_class: str
    label: str
    attributes: dict = field(default_factory=dict)
    best_score: float = 0.0
    best_crop_path: str | None = None
    first_record_idx: int | None = None


def sample_frames(video: Path, fps: float, start_s: float, end_s: float | None, max_side: int):
    """Yield (t_seconds, BGR frame) at `fps`, resized so the longer side <= max_side."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise SystemExit(f"cannot open {video}")
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, round(src_fps / fps))
    cap.set(cv2.CAP_PROP_POS_MSEC, start_s * 1000)
    idx = int(start_s * src_fps)
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = idx / src_fps
        if end_s is not None and t > end_s:
            break
        if (idx - int(start_s * src_fps)) % step == 0:
            h, w = frame.shape[:2]
            scale = min(1.0, max_side / max(h, w))
            if scale < 1.0:
                frame = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
            yield t - start_s, frame
        idx += 1
    cap.release()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True, type=Path)
    ap.add_argument("--zone", required=True, choices=sorted(ZONE_NAMES))
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--fps", type=float, default=2.0)
    ap.add_argument("--start-s", type=float, default=0.0)
    ap.add_argument("--end-s", type=float, default=None)
    ap.add_argument("--max-side", type=int, default=1280)
    ap.add_argument("--det-threshold", type=float, default=0.4)
    ap.add_argument("--detector", choices=["rfdetr-m", "yolo26-s"], default="rfdetr-m")
    ap.add_argument("--tile", type=int, default=0,
                    help="detect on overlapping tiles of this size (px) for small/distant objects; 0 = whole frame")
    ap.add_argument("--vlm-url", default="http://localhost:8001/v1", help="OpenAI-compatible base URL (vLLM)")
    ap.add_argument("--no-vlm", action="store_true", help="detector/tracker only (for detector evaluation runs)")
    ap.add_argument("--vlm-model", default="Qwen/Qwen3-VL-4B-Instruct")
    ap.add_argument("--vlm-api-key", default="not-needed")
    ap.add_argument("--embed-model", default="google/siglip2-base-patch16-224")
    ap.add_argument("--source-url", default="")
    ap.add_argument("--credit", default="")
    args = ap.parse_args()

    import cv2
    import supervision as sv

    from vision.vlm import VLMDescriber

    out = args.out
    (out / "keyframes").mkdir(parents=True, exist_ok=True)
    (out / "crops").mkdir(exist_ok=True)
    detect = _load_detector(args.detector, args.det_threshold)
    if args.tile:
        import numpy as np
        import supervision as sv

        whole = detect
        slicer = sv.InferenceSlicer(callback=whole, slice_wh=args.tile, overlap_wh=args.tile // 5, iou_threshold=0.5)

        def detect(frame):  # tiles upscale small objects relative to the detector input; NMS merges seams
            dets = slicer(frame)
            if "class_name" not in dets.data:
                dets.data["class_name"] = np.array([], dtype=str)
            return dets
    # ByteTrack only starts tracks above its own activation threshold (+0.1); tie it to ours so
    # --det-threshold really controls what gets through
    tracker = sv.ByteTrack(track_activation_threshold=args.det_threshold, frame_rate=int(round(args.fps)))
    gate = KeyframeGate()
    vlm = None if args.no_vlm else VLMDescriber(args.vlm_url, args.vlm_model, args.vlm_api_key)
    zone_name = ZONE_NAMES[args.zone]

    tracks: dict[int, TrackMemory] = {}
    records: list[dict] = []
    stats = {"frames": 0, "keyframes": 0, "vlm_calls": 0, "vlm_invalid": 0, "objects_described": 0,
             "object_sightings": 0, "detect_s": 0.0, "vlm_s": 0.0, "embed_s": 0.0, "vlm_input_tokens": 0,
             "vlm_output_tokens": 0}
    last_caption = ""
    wall0 = time.perf_counter()

    for frame_no, (t, frame) in enumerate(sample_frames(args.video, args.fps, args.start_s, args.end_s, args.max_side), start=1):
        stats["frames"] += 1
        t0 = time.perf_counter()
        dets = detect(frame)
        dets = tracker.update_with_detections(dets)
        stats["detect_s"] += time.perf_counter() - t0

        boxes = []
        for xyxy, cls_name, conf, tid in zip(dets.xyxy, dets.data.get("class_name", []), dets.confidence, dets.tracker_id, strict=False):
            obj_class = COCO_TO_CLASS.get(str(cls_name))
            if obj_class is None or tid is None:
                continue
            boxes.append((int(tid), obj_class, str(cls_name), [float(v) for v in xyxy], float(conf)))
        decision = gate.decide(t, [b[0] for b in boxes])

        image_rel = None
        if decision.is_keyframe:
            ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            image_rel = f"keyframes/{frame_no:06d}.jpg"
            (out / image_rel).write_bytes(jpeg.tobytes())
            to_describe = [(b[0], b[2], b[3]) for b in boxes if b[0] in decision.describe_track_ids]
            res = vlm.describe(jpeg.tobytes(), zone_name, to_describe) if vlm else VLMResult("", {}, 0.0, 0, 0, True)
            stats["keyframes"] += 1
            stats["vlm_calls"] += 1
            stats["vlm_s"] += res.latency_s
            stats["vlm_input_tokens"] += res.input_tokens or 0
            stats["vlm_output_tokens"] += res.output_tokens or 0
            if not res.valid:
                stats["vlm_invalid"] += 1
            if res.caption:
                last_caption = res.caption
            box_by_id = {b[0]: b for b in boxes}
            for tid, attrs in res.objects.items():
                if tid not in box_by_id:  # VLM invented a box id
                    continue
                # a track seen for the first time is described before its memory exists, so create it here
                mem = tracks.setdefault(tid, TrackMemory(object_class=box_by_id[tid][1], label=box_by_id[tid][2]))
                stats["objects_described"] += 1
                label = str(attrs.pop("label", mem.label)).lower()
                mem.label = label or mem.label
                mem.attributes.update({k: str(v).lower() if k == "color" else v for k, v in attrs.items()})

        objects = []
        for tid, obj_class, cls_name, xyxy, conf in boxes:
            mem = tracks.setdefault(tid, TrackMemory(object_class=obj_class, label=cls_name))
            if mem.first_record_idx is None:
                mem.first_record_idx = len(records)
            area = max(1.0, (xyxy[2] - xyxy[0]) * (xyxy[3] - xyxy[1]))
            score = area * conf
            if score > mem.best_score:  # keep the clearest crop for re-ID
                x1, y1, x2, y2 = (int(v) for v in xyxy)
                crop = frame[max(0, y1):y2, max(0, x1):x2]
                if crop.size:
                    path = out / "crops" / f"track{tid}.jpg"
                    cv2.imwrite(str(path), crop)
                    mem.best_score, mem.best_crop_path = score, str(path)
            objects.append({"track_id": tid, "object_class": obj_class, "label": mem.label,
                            "attributes": dict(mem.attributes), "confidence": round(conf, 3),
                            "bbox": [round(v, 1) for v in xyxy]})
            stats["object_sightings"] += 1
        records.append({"frame_no": frame_no, "t": round(t, 3), "caption": last_caption or f"{zone_name} patrol view",
                        "image": image_rel, "is_keyframe": decision.is_keyframe, "objects": objects})

    # Re-ID embeddings: one per track, attached to the track's first observation so the app can
    # link it to a known identity as soon as the track appears.
    t0 = time.perf_counter()
    embeddings = _embed_crops(args.embed_model, {tid: m.best_crop_path for tid, m in tracks.items() if m.best_crop_path})
    stats["embed_s"] = time.perf_counter() - t0
    for tid, vec in embeddings.items():
        rec = records[tracks[tid].first_record_idx]
        for o in rec["objects"]:
            if o["track_id"] == tid:
                o["embedding"] = vec

    with (out / "observations.jsonl").open("w") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")
    (out / "manifest.json").write_text(json.dumps({
        "clip": args.video.name, "zone": args.zone, "fps_sampled": args.fps, "start_s": args.start_s,
        "end_s": args.end_s, "detector": args.detector, "vlm_model": args.vlm_model, "embed_model": args.embed_model,
        "source_url": args.source_url, "credit": args.credit,
    }, indent=2))
    stats["wall_s"] = round(time.perf_counter() - wall0, 2)
    stats["tracks"] = len(tracks)
    stats["sampled_fps_throughput"] = round(stats["frames"] / max(stats["wall_s"], 1e-9), 2)
    stats["vlm_calls_saved_vs_every_frame"] = stats["frames"] - stats["vlm_calls"]
    stats["gpu"] = _gpu_name()
    (out / "stats.json").write_text(json.dumps(stats, indent=2))
    print(json.dumps(stats, indent=2))


def _load_detector(name: str, threshold: float):
    """Returns frame(BGR) -> sv.Detections with data['class_name']."""
    import numpy as np
    import supervision as sv

    if name == "rfdetr-m":
        from rfdetr import RFDETRMedium
        try:
            from rfdetr.utilities.class_names import COCO_CLASSES  # rfdetr >= 1.9
        except ImportError:
            from rfdetr.util.coco_classes import COCO_CLASSES

        model = RFDETRMedium()
        if hasattr(model, "optimize_for_inference"):  # removed in rfdetr 1.9
            model.optimize_for_inference()

        def detect(frame):
            dets = model.predict(frame[:, :, ::-1].copy(), threshold=threshold, include_source_image=False)  # RF-DETR expects RGB
            dets.data["class_name"] = np.array([COCO_CLASSES.get(int(c), "other") for c in dets.class_id])
            return dets
        return detect

    from ultralytics import YOLO  # YOLO26 (AGPL-3.0): used only for the comparison run

    model = YOLO("yolo26s.pt")

    def detect(frame):
        res = model.predict(frame, conf=threshold, verbose=False)[0]
        dets = sv.Detections.from_ultralytics(res)
        dets.data["class_name"] = np.array([res.names[int(c)] for c in dets.class_id])
        return dets
    return detect


def _embed_crops(model_name: str, crops: dict[int, str]) -> dict[int, list[float]]:
    if not crops:
        return {}
    import torch
    from PIL import Image
    from transformers import AutoModel, AutoProcessor

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = AutoModel.from_pretrained(model_name).to(device).eval()
    processor = AutoProcessor.from_pretrained(model_name)
    out: dict[int, list[float]] = {}
    items = list(crops.items())
    for i in range(0, len(items), 32):
        batch = items[i : i + 32]
        images = [Image.open(p).convert("RGB") for _, p in batch]
        with torch.no_grad():
            inputs = processor(images=images, return_tensors="pt").to(device)
            feats = model.get_image_features(**inputs)
            if not torch.is_tensor(feats):  # transformers 5 returns an output object
                feats = feats.pooler_output
            feats = torch.nn.functional.normalize(feats, dim=-1).cpu().tolist()
        for (tid, _), vec in zip(batch, feats, strict=True):
            out[tid] = [round(x, 6) for x in vec]
    return out


def _gpu_name() -> str:
    try:
        import torch

        return torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"
    except Exception:
        return "unknown"


if __name__ == "__main__":
    main()
