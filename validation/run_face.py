"""Face validation on real video. Run in the product environment.

Each video is fed to the same face engine and processor the live camera path uses: frames are scaled to the capture
size, JPEG-encoded at the app's quality, analysed, and turned into the 0.5 s measurements. Nothing here is a
ground-truth comparison except where a file says so; most of it measures behaviour (what is tracked, what is
withheld and why, how steady the numbers are, how they move when the head turns).
"""
import json
import sys
import time
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK, need, save                                   # noqa: E402

from argus.conditioning.face import MOVEMENT, FaceMeshEngine, FaceProcessor, detect_blinks, gate_reason, obs_from_result   # noqa: E402

OUT = WORK / "face"
OUT.mkdir(parents=True, exist_ok=True)
CAPTURE_W, JPEG_Q, SEND_FPS = 640, 80, 15.0
FRAME_KEYS = ("count", "gate", "eye", "mouth", "yaw", "pitch", "roll", "brightness", "face_px", "brow", "mouth_w", "lip_h", "jaw", "gaze_h", "gaze_v", "hidden", "background_faces")
VIDEOS = {
    "seated_woman": ("intel-videos", "head-pose-face-detection-female.mp4"),
    "seated_man": ("intel-videos", "head-pose-face-detection-male.mp4"),
    "two_people": ("intel-videos", "head-pose-face-detection-female-and-male.mp4"),
    "walk_past_and_pause": ("intel-videos", "face-demographics-walking-and-pause.mp4"),
    "classroom": ("intel-videos", "classroom.mp4"),
    "occlusion_book": ("opencv-tracking", "faceocc2", "data", "faceocc2.webm"),
    "dark_to_light": ("opencv-tracking", "david", "data", "david.webm"),
}


# Blinks labelled by looking at enlarged eye crops, frame by frame, in two stretches of video. The labels were made by
# the assistant that wrote this validation, from the pictures, without ARGUS's eye-opening numbers in view. They are a
# small independent check, not a published reference. Frame numbers are those of the 12 fps source files.
BLINK_LABELS = {
    "seated_man": {"span_s": (0.0, 40.0), "blinks": [26, 45, 178, 195, 220, 311, 319, 347, 455], "long_closures": [(382, 394)],
                   "unclear": []},
    "seated_woman": {"span_s": (24.0, 41.2), "blinks": [319, 338, 416, 453], "long_closures": [],
                     "unclear": [(362, 372), (376, 393)]},      # head tipped down, then a narrowed-eyes expression
}


def blink_check(name: str, onsets_s: list[float], fps: float = 12.0) -> dict | None:
    lab = BLINK_LABELS.get(name)
    if not lab:
        return None
    lo, hi = lab["span_s"]
    got = [int(round(t * fps)) for t in onsets_s if lo <= t < hi]
    near = lambda f, targets: any(abs(f - x) <= 2 for x in targets)
    in_span = lambda f, spans: any(a - 2 <= f <= b + 2 for a, b in spans)
    found = [b for b in lab["blinks"] if near(b, got)]
    extra = [f for f in got if not near(f, lab["blinks"])]
    return {"labelled_seconds": round(hi - lo, 1), "labelled_blinks": len(lab["blinks"]), "found": len(found),
            "missed_frames": [b for b in lab["blinks"] if b not in found],
            "extra_detections": len(extra), "extra_inside_long_closure": sum(in_span(f, lab["long_closures"]) for f in extra),
            "extra_where_label_is_unclear": sum(in_span(f, lab["unclear"]) for f in extra),
            "note": "labels made by eye from enlarged eye crops; small sample"}


def frames_of(path: Path):
    """Yields (t_seconds, BGR frame at capture width), thinned to at most the app's send rate."""
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step, nxt, i = 1.0 / SEND_FPS, 0.0, 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = i / fps
        i += 1
        if fps > SEND_FPS + 0.5:
            if t + 1e-9 < nxt:
                continue
            nxt += step
        h, w = frame.shape[:2]
        if w != CAPTURE_W:
            frame = cv2.resize(frame, (CAPTURE_W, int(round(h * CAPTURE_W / w))), interpolation=cv2.INTER_AREA if w > CAPTURE_W else cv2.INTER_LINEAR)
        yield t, frame
    cap.release()


def extract(name: str, force: bool = False) -> dict:
    cache = OUT / f"{name}.frames.json"
    if cache.exists() and not force:
        return json.loads(cache.read_text())
    path = need(*VIDEOS[name])
    engine, rows, ms = FaceMeshEngine(), [], []
    for t, frame in frames_of(path):
        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
        t0 = time.perf_counter()
        res = engine.process_jpeg(jpg.tobytes())
        ms.append(1000 * (time.perf_counter() - t0))
        res.pop("overlay", None)
        rows.append([round(t, 4)] + [res.get(k) for k in FRAME_KEYS])
    engine.close() if hasattr(engine, "close") else None
    out = {"name": name, "file": "/".join(VIDEOS[name]), "rows": rows, "ms_median": round(float(np.median(ms)), 1), "ms_p95": round(float(np.percentile(ms, 95)), 1)}
    cache.write_text(json.dumps(out))
    return out


def col(rows, key):
    i = 1 + FRAME_KEYS.index(key)
    return np.array([np.nan if r[i] is None else r[i] for r in rows], float)


def features(rows):
    """Runs the processor over the frames exactly as the engine does: feed, then compute on the 0.5 s grid."""
    proc, out, k = FaceProcessor(), [], 0
    T = 0.5
    end = rows[-1][0]
    while T <= end + 1e-9:
        batch = []
        while k < len(rows) and rows[k][0] <= T:
            batch.append(obs_from_result(rows[k][0], dict(zip(FRAME_KEYS, rows[k][1:]))))
            k += 1
        proc.feed(batch)
        out.append((T, proc.compute(T)))
        T += 0.5
    return out


def summarise(name: str) -> dict:
    ex = extract(name)
    rows = ex["rows"]
    t = np.array([r[0] for r in rows])
    count = col(rows, "count")
    gates = Counter("ok" if r[2] is None else r[2] for r in rows)
    feats = features(rows)
    fids = ("eye_opening", "mouth_opening", "blink_rate", "head_yaw", *MOVEMENT, "head_motion")
    avail = {f: round(float(np.mean([v[f][0] is not None for _, v in feats])), 3) for f in fids}
    why = Counter(r for _, v in feats for r in v["eye_opening"][2])
    usable = np.array([r[2] is None for r in rows])
    eye = np.where(usable, col(rows, "eye"), np.nan)
    blinks = detect_blinks(t, eye)
    res = {"video": name, "file": ex["file"], "frames": len(rows), "seconds": round(float(t[-1]), 1), "frame_rate": round(len(rows) / max(t[-1], 1e-9), 1),
           "ms_per_frame_median": ex["ms_median"], "ms_per_frame_p95": ex["ms_p95"],
           "frames_by_gate": {k: round(v / len(rows), 3) for k, v in gates.most_common()},
           "faces_seen": {str(int(c)): round(float((count == c).mean()), 3) for c in sorted(set(count.tolist()))},
           "half_second_estimates": len(feats), "available_share": avail, "eye_opening_withheld_for": dict(why.most_common()),
           "blinks_detected": len(blinks), "blink_onsets_s": [round(b[0], 2) for b in blinks], "blink_durations_ms": [round(b[1]) for b in blinks]}
    check = blink_check(name, [b[0] for b in blinks])
    if check:
        res["blinks_against_labels"] = check
        old = detect_blinks(t, eye, ratio=0.55, reopen=0.55)
        res["blinks_against_labels_before"] = blink_check(name, [b[0] for b in old])
    # how steady each ratio is, and how much of its variation goes with head angle (pose leakage) on usable frames
    if usable.sum() > 100:
        yaw, pitch = col(rows, "yaw")[usable], col(rows, "pitch")[usable]
        leak = {}
        for fid, key in (("eye_opening", "eye"), ("mouth_opening", "mouth"), *((f, a) for f, a in MOVEMENT.items())):
            v = col(rows, key)[usable]
            ok = np.isfinite(v) & np.isfinite(yaw) & np.isfinite(pitch)
            if ok.sum() < 50:
                continue
            A = np.column_stack([np.ones(ok.sum()), yaw[ok], np.abs(yaw[ok]), pitch[ok]])
            coef, *_ = np.linalg.lstsq(A, v[ok], rcond=None)
            fit = A @ coef
            leak[fid] = {"median": round(float(np.median(v[ok])), 4), "sd": round(float(v[ok].std()), 4),
                         "share_of_variance_explained_by_head_angle": round(float(1 - ((v[ok] - fit) ** 2).sum() / ((v[ok] - v[ok].mean()) ** 2).sum()), 3),
                         "change_per_10deg_yaw_away_from_camera": round(float(10 * coef[2]), 4), "change_per_10deg_pitch": round(float(10 * coef[3]), 4)}
        res["steadiness_and_pose"] = leak
        res["head_angle_range_usable_frames"] = {"yaw": [round(float(np.nanmin(yaw)), 1), round(float(np.nanmax(yaw)), 1)],
                                                 "pitch": [round(float(np.nanmin(pitch)), 1), round(float(np.nanmax(pitch)), 1)]}
    return res


if __name__ == "__main__":
    names = sys.argv[1:] or list(VIDEOS)
    results = [summarise(n) for n in names]
    if not sys.argv[1:]:
        save("face.json", {"videos": results})
    for r in results:
        print(f"\n{r['video']}: {r['frames']} frames, {r['seconds']} s at {r['frame_rate']} fps, {r['ms_per_frame_median']} ms/frame")
        print("  frames by gate:", r["frames_by_gate"], " faces seen:", r["faces_seen"])
        print("  available:", r["available_share"])
        print("  blinks:", r["blinks_detected"], r["blink_onsets_s"][:40])
