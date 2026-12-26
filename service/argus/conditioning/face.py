"""Camera conditioning: single-face geometry, head pose, blink detection and gating.

Landmarks describe geometry only. Every measure is a ratio of distances or an angle; nothing
here names an emotion, an intent or a person. Frames are decoded in memory and discarded.

Facial movement measures (brow height, mouth width, visible lip height, jaw drop, iris position,
head movement) say that part of the face moved. They do not say why, and no layer above this
one turns them into a label.
"""
from __future__ import annotations
import math
from collections import deque
from dataclasses import dataclass
import numpy as np

GATES = {
    "min_fps": 5.0,             # effective processed frames per second for eye/mouth/pose
    "min_blink_fps": 10.0,      # blinks last 100-400 ms; below this they are undersampled (blinks labelled by eye on real
                                # 12 fps video were all found, so the earlier limit of 12 was stricter than needed)
    "brightness": (40.0, 225.0),  # mean luma, 0..255
    "max_yaw": 30.0,
    "max_pitch": 25.0,
    "min_valid_share": 0.6,     # share of frames in the window that must pass every gate
    "blink_ratio": 0.70,        # a closure starts when eye opening falls below this share of the recent open level. It was
                                # 0.55: on real video the lid landmarks only reached 61-69 % on two of eleven clear blinks
    "blink_reopen_ratio": 0.80, # ...and ends when it is back above this share, so one long closure is not split into blinks
    "blink_ms": (60.0, 500.0),
    "stale_s": 0.6,
    "min_face_px": 36.0,        # outer-eye-corner distance in the processed frame; below this ratios are mostly noise
    "min_motion_frames": 5,     # posed frames needed for a head-movement estimate
    # Two checks from MediaPipe's face detectors, added after testing on real video (docs/VALIDATION-RECORDED-DATA.md):
    "min_detector_score": 0.8,  # the close-range detector's confidence in the tracked face; lower = part of it is hidden
    "detector_hold_frames": 3,  # how long one detector answer stands (each detector runs on some frames only)
}
# FaceMesh indices: nose tip, chin, left eye outer, right eye outer, mouth left, mouth right


# Display-only contours (FaceMesh indices, ordered so each list draws as one line or closed loop).
CONTOURS: dict[str, tuple[bool, tuple[int, ...]]] = {
    "oval": (True, (10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152, 148, 176, 149,
                    150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109)),
    "eye_a": (True, (33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246)),
    "eye_b": (True, (362, 382, 381, 380, 374, 373, 390, 249, 263, 466, 388, 387, 386, 385, 384, 398)),
    "brow_a": (False, (70, 63, 105, 66, 107)),
    "brow_b": (False, (336, 296, 334, 293, 300)),
    "nose": (False, (168, 6, 197, 195, 5, 4)),
    "lips_outer": (True, (61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39, 40, 185)),
    "lips_inner": (True, (78, 95, 88, 178, 87, 14, 317, 402, 318, 324, 308, 415, 310, 311, 312, 13, 82, 81, 80, 191)),
}
MEASURE_POINTS = {"lid_a": (159, 145), "lid_b": (386, 374), "lip_gap": (13, 14),    # the distances the ratios are made of
                  "mouth_w": (61, 291), "jaw": (2, 152)}
_BROWS = (("brow_a", 105, 33, 133), ("brow_b", 334, 362, 263))                      # brow midpoint, then the two corners of the eye below it
_EYES = ((33, 133, 468), (362, 263, 473))                                           # image-left corner, image-right corner, iris centre
MOVEMENT = {"brow_height": "brow", "mouth_width": "mouth_w", "lip_height": "lip_h", "jaw_drop": "jaw",
            "gaze_h": "gaze_h", "gaze_v": "gaze_v"}                                 # feature id -> FaceObs attribute


def overlay(faces) -> list[dict]:
    """What the operator's preview draws: a box per detected face and, for a single face, its contours.
    Normalised 0-1 coordinates. Used for display only: never stored, logged or exported."""
    out = []
    for pts in faces:
        xs, ys = [p.x for p in pts], [p.y for p in pts]
        face = {"box": [round(min(xs), 4), round(min(ys), 4), round(max(xs), 4), round(max(ys), 4)]}
        if len(faces) == 1:
            face["contours"] = {name: {"closed": closed, "pts": [[round(pts[i].x, 4), round(pts[i].y, 4)] for i in idx]}
                                for name, (closed, idx) in CONTOURS.items()}
            face["measures"] = {name: [[round(pts[a].x, 4), round(pts[a].y, 4)], [round(pts[b].x, 4), round(pts[b].y, 4)]]
                                for name, (a, b) in MEASURE_POINTS.items()}
            for name, brow, c0, c1 in _BROWS:
                face["measures"][name] = [[round(pts[brow].x, 4), round(pts[brow].y, 4)],
                                          [round((pts[c0].x + pts[c1].x) / 2, 4), round((pts[c0].y + pts[c1].y) / 2, 4)]]
            if len(pts) > 473:
                face["iris"] = [[round(pts[i].x, 4), round(pts[i].y, 4)] for _, _, i in _EYES]
        out.append(face)
    return out


def gate_reason(count: int, eye, mouth, yaw, pitch, brightness, face_px=None, hidden: bool = False) -> str | None:
    """Why one frame cannot be used, or None when it passes every gate."""
    if count == 0:
        return "no_face"
    if count > 1:
        return "multiple_faces"
    if brightness is not None and not GATES["brightness"][0] <= brightness <= GATES["brightness"][1]:
        return "low_light"
    if face_px is not None and face_px < GATES["min_face_px"]:
        return "face_too_small"
    if hidden:
        return "occluded"
    if eye is None or mouth is None:
        return "occluded"
    if yaw is not None and (abs(yaw) > GATES["max_yaw"] or abs(pitch or 0) > GATES["max_pitch"]):
        return "pose_out_of_range"
    return None


@dataclass
class FaceObs:
    T: float                    # host time of capture (mapped from the client clock)
    count: int                  # faces detected in the frame
    eye: float | None = None
    mouth: float | None = None
    yaw: float | None = None
    pitch: float | None = None
    roll: float | None = None
    brightness: float | None = None
    face_px: float | None = None    # outer-eye-corner distance in the processed frame (the scale every movement ratio uses)
    brow: float | None = None       # brow midpoint to eye-corner midpoint / face_px, mean of both sides
    mouth_w: float | None = None    # lip corner to lip corner / face_px
    lip_h: float | None = None      # visible upper + lower lip height / face_px
    jaw: float | None = None        # nose base to chin / face_px
    gaze_h: float | None = None     # iris centre between the eye corners, 0 = centred, + = towards image right
    gaze_v: float | None = None     # iris centre offset from the eye-corner line / eye width, + = down
    hidden: bool = False            # the close-range detector doubts the tracked face: part of it is probably covered


def geometry(points, width: int, height: int) -> dict:
    """v0.1's ratios, unchanged: lid gap / eye width (mean of both eyes), inner-lip gap / mouth width."""
    def dist(a, b):
        return math.hypot((points[a].x - points[b].x) * width, (points[a].y - points[b].y) * height)

    def ratio(a, b, c, d):
        return dist(a, b) / max(1.0, dist(c, d))
    eye = (ratio(159, 145, 33, 133) + ratio(386, 374, 362, 263)) / 2
    return {"eye": round(eye, 4), "mouth": round(ratio(13, 14, 61, 291), 4)}


def movement(points, width: int, height: int) -> dict:
    """Facial movement measures from the same landmarks. Distances are taken in 3D (FaceMesh z is on the x scale) and
    divided by the outer-eye-corner distance, which makes them independent of distance to the camera and, as far as
    the model's depth estimate is right, less sensitive to small head turns than 2D ratios. Geometry only."""
    def p(i):
        return np.array((points[i].x * width, points[i].y * height, points[i].z * width), float)

    def d(a, b):
        return float(np.linalg.norm(p(a) - p(b)))
    scale = d(33, 263)
    out = {"face_px": round(scale, 1)}
    if scale < 1.0:
        return out
    out["brow"] = round(sum(float(np.linalg.norm(p(b) - (p(c0) + p(c1)) / 2)) for _, b, c0, c1 in _BROWS) / 2 / scale, 4)
    out["mouth_w"] = round(d(61, 291) / scale, 4)
    out["lip_h"] = round((d(0, 13) + d(14, 17)) / scale, 4)
    out["jaw"] = round(d(2, 152) / scale, 4)
    if len(points) > 473:                                         # iris centres exist only in the attention model
        hs, vs = [], []
        for left, right, iris in _EYES:
            a = np.array((points[left].x * width, points[left].y * height))
            axis = np.array((points[right].x * width, points[right].y * height)) - a
            rel = np.array((points[iris].x * width, points[iris].y * height)) - a
            n2 = float(axis @ axis)
            if n2 < 1.0:
                return out
            hs.append(float(rel @ axis) / n2)
            vs.append(float(axis[0] * rel[1] - axis[1] * rel[0]) / n2)
        out["gaze_h"] = round(sum(hs) / 2 - 0.5, 4)
        out["gaze_v"] = round(sum(vs) / 2, 4)
    return out


def head_pose(points, width: int, height: int) -> dict | None:
    """Approximate head angles in degrees, from the face mesh's own 3D shape.

    The face's sideways axis runs between the outer eye corners and its downward axis from the top of the forehead to
    the chin; their cross product is the direction the face points. Yaw is positive when the face turns towards the
    right of the (unmirrored) image, pitch is positive when it tips up, roll is positive when the image-right eye is
    lower. A person's neutral pitch is not zero: it depends on their face and on where the camera sits.

    This replaced a six-point solvePnP fit, which on real video flipped between two answers about 25 degrees apart on
    a face that was not moving (docs/VALIDATION-RECORDED-DATA.md)."""
    def p(i):
        return np.array((points[i].x * width, points[i].y * height, points[i].z * width), float)
    ex, down = p(263) - p(33), p(152) - p(10)
    n = float(np.linalg.norm(ex))
    if n < 1e-6:
        return None
    ex /= n
    ez = np.cross(ex, down)
    n = float(np.linalg.norm(ez))
    if n < 1e-6:
        return None
    ez /= n
    yaw = math.degrees(math.atan2(-ez[0], ez[2]))
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, float(ez[1])))))
    roll = math.degrees(math.atan2(ex[1], ex[0]))
    return {"yaw": round(yaw, 1), "pitch": round(pitch, 1), "roll": round(roll, 1)}


class FaceMeshEngine:
    """MediaPipe FaceMesh with the bundled attention model (refined eyes and lips, iris centres), CPU.
    max_num_faces=2 so a second face is detected and suppressed.

    Two bundled face detectors run beside it, on alternating frames, because the mesh alone was not enough on real video:
      - the long-range detector counts people further back, whom the mesh does not see (a face about 35 px wide in a
        640 px frame was found by it and missed by the mesh). Any second person suppresses the readings.
      - the close-range detector gives a second opinion on the tracked face. The mesh keeps drawing a complete face
        when a book or a hand covers half of it; the detector's confidence drops in about a third of such frames and
        did not drop on uncovered faces. That is a partial occlusion check, not a complete one."""
    MAX_SIDE = 640
    FAR_EVERY = 3

    def __init__(self):
        import mediapipe as mp
        self._mesh = mp.solutions.face_mesh.FaceMesh(max_num_faces=2, refine_landmarks=True)
        fd = mp.solutions.face_detection
        self._near = fd.FaceDetection(model_selection=0, min_detection_confidence=0.3)
        self._far = fd.FaceDetection(model_selection=1, min_detection_confidence=0.5)
        self._n = 0
        self._far_boxes: list[list[float]] = []
        self._far_age = self._near_age = 10 ** 6
        self._near_score: float | None = None

    def close(self):
        for m in (self._mesh, self._near, self._far):
            m.close()

    @staticmethod
    def _boxes(result) -> list[tuple[list[float], float]]:
        out = []
        for d in result.detections or []:
            b = d.location_data.relative_bounding_box
            out.append(([b.xmin, b.ymin, b.xmin + b.width, b.ymin + b.height], float(d.score[0])))
        return out

    def _second_opinions(self, rgb, faces) -> tuple[list[list[float]], bool]:
        """Returns (boxes of other people, tracked face probably covered)."""
        hold = GATES["detector_hold_frames"]
        self._n += 1
        self._far_age += 1
        self._near_age += 1
        centres = []
        for f in faces:
            xs, ys = [q.x for q in f.landmark], [q.y for q in f.landmark]
            centres.append((sum(xs) / len(xs), sum(ys) / len(ys)))
        centre = centres[0] if len(centres) == 1 else None
        holds = lambda b, c: b[0] <= c[0] <= b[2] and b[1] <= c[1] <= b[3]
        if self._n % self.FAR_EVERY == 0 or self._far_age > 10 ** 5:
            self._far_boxes = [b for b, _ in self._boxes(self._far.process(rgb))]
            self._far_age = 0
        elif centre:
            inside = [sc for b, sc in self._boxes(self._near.process(rgb)) if holds(b, centre)]
            self._near_score, self._near_age = (max(inside) if inside else 0.0), 0
        if not centre:
            self._near_score = None
        others = []
        if self._far_age <= hold:
            others = [b for b in self._far_boxes if not any(holds(b, c) for c in centres)]
            if not centres and len(others) < 2:              # nobody tracked and at most one distant face: that is "no face", not "several"
                others = []
        hidden = bool(centre and self._near_score is not None and self._near_age <= hold
                      and self._near_score < GATES["min_detector_score"])
        return others, hidden

    def process_jpeg(self, jpeg: bytes) -> dict:
        import cv2
        frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if frame is None or max(frame.shape[:2]) > self.MAX_SIDE * 2:
            return {"count": 0, "error": "undecodable"}
        if max(frame.shape[:2]) > self.MAX_SIDE:
            frame = cv2.resize(frame, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        h, w = frame.shape[:2]
        brightness = float(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean())
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        faces = self._mesh.process(rgb).multi_face_landmarks or []
        others, hidden = self._second_opinions(rgb, faces)
        count = len(faces) + len(others)                       # distinct people: tracked faces plus anyone only the long-range detector sees
        out = {"count": count, "brightness": round(brightness, 1), "hidden": hidden, "background_faces": len(others) if faces else 0}
        if count == 1:
            pts = faces[0].landmark
            out.update(geometry(pts, w, h))
            out.update(movement(pts, w, h))
            out.update(head_pose(pts, w, h) or {})
        out["gate"] = gate_reason(out["count"], out.get("eye"), out.get("mouth"), out.get("yaw"), out.get("pitch"), brightness,
                                  out.get("face_px"), hidden)
        out["overlay"] = overlay([f.landmark for f in faces])
        if count != 1:                                         # several people: the mesh outline of one of them is not "the" face
            for f in out["overlay"]:
                f.pop("contours", None); f.pop("measures", None); f.pop("iris", None)
        out["overlay"] += [{"box": [round(v, 4) for v in b], "background": True} for b in others]
        return out


def obs_from_result(T: float, result: dict) -> "FaceObs":
    """One processed frame -> the observation the processor consumes. Shared by the live camera path and the
    recorded-data validation so both feed the processor identically."""
    g = result.get
    return FaceObs(T, int(g("count", 0)), g("eye"), g("mouth"), g("yaw"), g("pitch"), g("roll"), g("brightness"),
                   g("face_px"), g("brow"), g("mouth_w"), g("lip_h"), g("jaw"), g("gaze_h"), g("gaze_v"), bool(g("hidden", False)))


def detect_blinks(times, eye, ratio: float | None = None, ms=None, reopen: float | None = None) -> list[tuple[float, float]]:
    """Returns [(onset_time, duration_ms)]. `eye` may contain NaN for frames without a usable face."""
    ratio = GATES["blink_ratio"] if ratio is None else ratio
    reopen = max(ratio, GATES["blink_reopen_ratio"]) if reopen is None else reopen
    ms = GATES["blink_ms"] if ms is None else ms
    times, eye = np.asarray(times, float), np.asarray(eye, float)
    valid = np.isfinite(eye)
    if valid.sum() < 8:
        return []
    open_level = float(np.percentile(eye[valid], 75))
    closed = np.zeros(len(eye), bool)
    shut = False
    for k in range(len(eye)):                              # hysteresis: shut below `ratio`, open again above `reopen`
        if not valid[k]:
            shut = False
            continue
        shut = eye[k] < (reopen if shut else ratio) * open_level
        closed[k] = shut
    out, i, n = [], 0, len(eye)
    while i < n:
        if closed[i]:
            j = i
            while j + 1 < n and closed[j + 1]:
                j += 1
            # a closure bounded by missing frames is ambiguous: require open frames on both sides
            if i > 0 and j + 1 < n and valid[i - 1] and valid[j + 1]:
                dur = 1000.0 * (times[j + 1] - times[i])
                if ms[0] <= dur <= ms[1]:
                    out.append((float(times[i]), dur))
            i = j + 1
        else:
            i += 1
    return out


class FaceProcessor:
    channel = "camera"

    def __init__(self, keep_s: float = 14.0):
        self.keep_s = keep_s
        self.obs: deque[FaceObs] = deque()
        self.blinks: list[tuple[float, float]] = []      # (host time, duration ms), deduplicated
        self.service_ok = True

    def clear(self):
        self.obs.clear()
        self.blinks = []

    def feed(self, items: list[FaceObs]):
        self.obs.extend(items)
        while self.obs and self.obs[0].T < self.obs[-1].T - self.keep_s:
            self.obs.popleft()

    def _gate(self, o: FaceObs) -> str | None:
        return gate_reason(o.count, o.eye, o.mouth, o.yaw, o.pitch, o.brightness, o.face_px, o.hidden)

    def compute(self, T: float, window_s: float = 1.0) -> dict:
        ids = ("eye_opening", "mouth_opening", "head_yaw", "head_pitch", "blink_rate", *MOVEMENT, "head_motion")
        t0 = T - window_s
        def all_null(reason, q=0.0):
            return {i: (None, q, (reason,), T - 10.0 if i == "blink_rate" else t0, T) for i in ids}
        if not self.service_ok:
            return all_null("face_service_unavailable")
        if not self.obs:
            return all_null("no_device")
        win = [o for o in self.obs if t0 < o.T <= T + 1e-9]
        if not win or self.obs[-1].T < T - GATES["stale_s"]:
            return all_null("stale")
        if len(win) / window_s < GATES["min_fps"]:
            return all_null("low_rate")
        gates = [self._gate(o) for o in win]
        good = [o for o, g in zip(win, gates) if g is None]
        share = len(good) / len(win)
        out = {}
        if share < GATES["min_valid_share"]:
            bad = [g for g in gates if g]
            top = max(set(bad), key=bad.count)
            out = all_null(top, round(share, 3))
            # pose is still meaningful when the only problem is the pose itself
            posed = [o for o in win if o.count == 1 and o.yaw is not None]
            if top == "pose_out_of_range" and len(posed) / len(win) >= GATES["min_valid_share"]:
                out["head_yaw"] = (float(np.mean([o.yaw for o in posed])), round(len(posed) / len(win), 3), (), t0, T)
                out["head_pitch"] = (float(np.mean([o.pitch for o in posed])), round(len(posed) / len(win), 3), (), t0, T)
            return out
        q = round(share, 3)
        out["eye_opening"] = (float(np.mean([o.eye for o in good])), q, (), t0, T)
        out["mouth_opening"] = (float(np.mean([o.mouth for o in good])), q, (), t0, T)
        posed = [o for o in good if o.yaw is not None]
        for fid, attr in (("head_yaw", "yaw"), ("head_pitch", "pitch")):
            out[fid] = ((float(np.mean([getattr(o, attr) for o in posed])), q, (), t0, T) if posed
                        else (None, 0.0, ("occluded",), t0, T))
        for fid, attr in MOVEMENT.items():
            vals = [getattr(o, attr) for o in good if getattr(o, attr) is not None]
            have = len(vals) / len(good)
            out[fid] = ((float(np.mean(vals)), round(q * have, 3), (), t0, T) if have >= GATES["min_valid_share"]
                        else (None, round(q * have, 3), ("occluded",), t0, T))
        if len(posed) >= GATES["min_motion_frames"]:
            # combined spread of the three head angles inside the window: how much the head moved, not where it pointed
            spread = math.sqrt(sum(float(np.var([getattr(o, a) or 0.0 for o in posed])) for a in ("yaw", "pitch", "roll")))
            out["head_motion"] = (spread, q, (), t0, T)
        else:
            out["head_motion"] = (None, 0.0, ("occluded",), t0, T)
        out["blink_rate"] = self._blink_rate(T)
        return out

    def _blink_rate(self, T: float, window_s: float = 10.0):
        t0 = T - window_s
        win = [o for o in self.obs if t0 < o.T <= T + 1e-9]
        span = win[-1].T - win[0].T if len(win) > 1 else 0.0
        fps = (len(win) - 1) / span if span > 0 else 0.0
        if span < 1.0:
            return (None, 0.0, ("collecting",), t0, T)
        if fps < GATES["min_blink_fps"]:
            return (None, 0.0, ("low_rate",), t0, T)
        eye = np.array([o.eye if self._gate(o) is None else np.nan for o in win], float)
        found = detect_blinks([o.T for o in win], eye)
        for b in found:                                   # event list for per-prompt counts
            if not any(abs(b[0] - k[0]) < 0.05 for k in self.blinks):
                self.blinks.append(b)
        if span < 0.9 * window_s:
            return (None, 0.0, ("collecting",), t0, T)
        share = float(np.isfinite(eye).mean())
        if share < 0.8:
            bad = [g for g in (self._gate(o) for o in win) if g]
            return (None, round(share, 3), (max(set(bad), key=bad.count),), t0, T)
        return (len(found) * 60.0 / window_s, round(share, 3), (), t0, T)
