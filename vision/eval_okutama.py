"""Score the detector on an Okutama-Action clip against its ground-truth person boxes.

    python vision/eval_okutama.py --bundle data/bundles/okutama_1_1_1 --labels data/raw/1.1.1.txt \
        --src-fps 30 --scale 0.3333 --out docs/results/vision_okutama.json

Label line: track_id xmin ymin xmax ymax frame lost occluded generated "Person" actions...
Boxes are in source (4K) pixels; --scale maps them to the bundle's resolution (720p = 1/3).
Only visible boxes (lost == 0) count. A detection matches a label at IoU >= --iou (greedy, highest IoU first).
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path


def iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def load_labels(path: Path, scale: float) -> dict[int, list[tuple[int, list[float]]]]:
    gt: dict[int, list[tuple[int, list[float]]]] = defaultdict(list)
    for line in path.read_text().splitlines():
        p = line.split()
        if len(p) < 9 or p[6] != "0":  # lost
            continue
        tid, frame = int(p[0]), int(p[5])
        gt[frame].append((tid, [float(v) * scale for v in p[1:5]]))
    return gt


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True, type=Path)
    ap.add_argument("--labels", required=True, type=Path)
    ap.add_argument("--src-fps", type=float, default=30.0)
    ap.add_argument("--scale", type=float, default=1 / 3)
    ap.add_argument("--iou", type=float, default=0.3, help="low because people are ~10-40 px tall")
    ap.add_argument("--label-offset", type=int, default=0,
                    help="label frame = video frame + offset; sample 1.1.1 labels lag the video by ~18 frames")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    gt = load_labels(args.labels, args.scale)
    tp = fp = fn = 0
    heights_hit, heights_miss = [], []
    gt_ids, pred_ids_per_gt = set(), defaultdict(set)
    for line in (args.bundle / "observations.jsonl").read_text().splitlines():
        rec = json.loads(line)
        frame = round(rec["t"] * args.src_fps) + args.label_offset
        truth = gt.get(frame, [])
        preds = [(o["track_id"], o["bbox"]) for o in rec["objects"] if o["object_class"] == "person"]
        pairs = sorted(((iou(g, p), gi, pi) for gi, (_, g) in enumerate(truth) for pi, (_, p) in enumerate(preds)),
                       reverse=True)
        used_g, used_p = set(), set()
        for score, gi, pi in pairs:
            if score < args.iou or gi in used_g or pi in used_p:
                continue
            used_g.add(gi), used_p.add(pi)
            pred_ids_per_gt[truth[gi][0]].add(preds[pi][0])
        tp += len(used_g)
        fp += len(preds) - len(used_p)
        fn += len(truth) - len(used_g)
        for gi, (tid, box) in enumerate(truth):
            gt_ids.add(tid)
            (heights_hit if gi in used_g else heights_miss).append(box[3] - box[1])

    def median(xs):
        return round(sorted(xs)[len(xs) // 2], 1) if xs else None

    matched = [ids for ids in pred_ids_per_gt.values() if ids]
    result = {
        "clip": args.bundle.name,
        "iou_threshold": args.iou,
        "label_offset_frames": args.label_offset,
        "person_boxes_in_sampled_frames": tp + fn,
        "true_positives": tp, "false_positives": fp, "false_negatives": fn,
        "recall": round(tp / (tp + fn), 3) if tp + fn else None,
        "precision": round(tp / (tp + fp), 3) if tp + fp else None,
        "median_height_px_detected": median(heights_hit),
        "median_height_px_missed": median(heights_miss),
        "ground_truth_people": len(gt_ids),
        "people_detected_at_least_once": len(matched),
        "mean_tracker_ids_per_detected_person": round(sum(len(i) for i in matched) / len(matched), 2) if matched else None,
    }
    print(json.dumps(result, indent=2))
    if args.out:
        args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
