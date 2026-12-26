"""Contact sheet of analysed frames with the tracker's outline and the gate result. For looking at, not for scoring."""
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK, need                                         # noqa: E402
from run_face import JPEG_Q, VIDEOS, frames_of                        # noqa: E402

from argus.conditioning.face import FaceMeshEngine                     # noqa: E402


def sheet(name: str, t0: float, t1: float, every: float, cols: int = 8, tile_w: int = 320, zoom: bool = False) -> Path:
    engine, tiles, nxt = FaceMeshEngine(), [], t0
    for t, frame in frames_of(need(*VIDEOS[name])):
        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_Q])
        res = engine.process_jpeg(jpg.tobytes())
        if t + 1e-6 < nxt or t > t1:
            continue
        nxt += every
        img = frame.copy(); h, w = img.shape[:2]
        for f in res.get("overlay") or []:
            for c in (f.get("contours") or {}).values():
                pts = np.array([[p[0] * w, p[1] * h] for p in c["pts"]], np.int32)
                cv2.polylines(img, [pts], bool(c.get("closed")), (255, 220, 60), 1, cv2.LINE_AA)
            x0, y0, x1, y1 = f["box"]
            cv2.rectangle(img, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), (60, 220, 255) if len(res["overlay"]) == 1 else (60, 60, 255), 1)
        if zoom and res.get("overlay"):
            x0, y0, x1, y1 = res["overlay"][0]["box"]; cx, cy = (x0 + x1) / 2 * w, (y0 + y1) / 2 * h; r = max(x1 - x0, y1 - y0) * w * 0.8
            a, b, c, d = int(max(0, cx - r)), int(max(0, cy - r)), int(min(w, cx + r)), int(min(h, cy + r))
            img = img[b:d, a:c]
        hh = int(tile_w * img.shape[0] / img.shape[1]) if not zoom else tile_w
        img = cv2.resize(img, (tile_w, hh))
        label = f"{t:5.1f}s {res.get('gate') or 'ok'}"
        vals = f"eye {res['eye']:.2f} mo {res['mouth']:.2f} yaw {res.get('yaw', 0):.0f}" if res.get("eye") is not None else ""
        cv2.rectangle(img, (0, 0), (tile_w, 30), (0, 0, 0), -1)
        cv2.putText(img, label, (3, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(img, vals, (3, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (180, 255, 180), 1, cv2.LINE_AA)
        tiles.append(img)
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    out = WORK / "face" / f"{name}.sheet_{t0:.0f}_{t1:.0f}.jpg"
    cv2.imwrite(str(out), np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]), [cv2.IMWRITE_JPEG_QUALITY, 80])
    return out


if __name__ == "__main__":
    name, t0, t1, every = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
    print(sheet(name, t0, t1, every, cols=int(sys.argv[5]) if len(sys.argv) > 5 else 8, tile_w=int(sys.argv[6]) if len(sys.argv) > 6 else 320, zoom=len(sys.argv) > 7))
