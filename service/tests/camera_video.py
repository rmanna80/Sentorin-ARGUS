"""Builds a scripted camera video (Motion-JPEG, 640x480, 30 frames/s) for Chromium's fake camera.

The face is Matplotlib's bundled sample portrait, moved and scaled slightly so tracking has something
to follow. Segments are given as (seconds, kind): "face", "empty", "two" (two faces) or "dark".
This is a test input for the real capture path (browser camera -> service -> face model). It is a
picture of a face, not a person in front of a camera, so it proves the software path and nothing more.
"""
from __future__ import annotations
import math
from pathlib import Path
import cv2
import numpy as np

W, H, FPS, STEP = 640, 480, 30, 3          # a new picture every 3 frames (10 distinct pictures per second)


def _background() -> np.ndarray:
    y = np.linspace(70, 120, H, dtype=np.float32)[:, None]
    bg = np.repeat(np.repeat(y, W, axis=1)[:, :, None], 3, axis=2)
    bg[:, :, 0] += 12                        # a faint blue-grey wall
    cv2.rectangle(bg, (40, 60), (150, 200), (95, 100, 108), -1)      # a picture frame, so "empty" is not a blank image
    return np.clip(bg, 0, 255).astype(np.uint8)


def _place(frame: np.ndarray, face: np.ndarray, cx: float, height: float):
    scale = height / face.shape[0]
    img = cv2.resize(face, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    h, w = img.shape[:2]
    x0, y0 = int(cx - w / 2), int((H - h) / 2)
    xa, ya, xb, yb = max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h)
    frame[ya:yb, xa:xb] = img[ya - y0:yb - y0, xa - x0:xb - x0]


def build(path: Path, segments: list[tuple[float, str]]) -> Path:
    import matplotlib
    face = cv2.imread(str(Path(matplotlib.get_data_path()) / "sample_data" / "grace_hopper.jpg"))
    bg = _background()
    with open(path, "wb") as out:
        t = 0.0
        for seconds, kind in segments:
            for i in range(int(round(seconds * FPS / STEP))):
                frame = bg.copy()
                sway = 14 * math.sin(t * 1.1)
                size = 430 * (1 + 0.03 * math.sin(t * 0.7))
                if kind in ("face", "dark"):
                    _place(frame, face, W / 2 + sway, size)
                elif kind == "two":
                    _place(frame, face, W * 0.27 + sway, 300)
                    _place(frame, face, W * 0.73 - sway, 300)
                if kind == "dark":
                    frame = (frame * 0.12).astype(np.uint8)
                jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 72])[1].tobytes()
                out.write(jpeg * STEP)
                t += STEP / FPS
    return path
