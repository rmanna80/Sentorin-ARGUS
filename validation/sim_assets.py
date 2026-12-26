"""Builds the camera and microphone files for the simulated interview. Run in the reference environment (scipy only).

Camera: the seated-woman sample video (Intel sample-videos, CC BY 4.0) re-encoded as Motion-JPEG at 30 frames/s, which
is what Chromium's file-backed test camera plays. Microphone: a 48 kHz track of real speech clips with pauses, a
stretch of keyboard typing with nobody speaking, and typing under speech (MS-SNSD test sets). The schedule of what is
in the track is written next to it so the result can be checked.
"""
import json
import sys
import wave
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK, need                       # noqa: E402

OUT = WORK / "interview"
OUT.mkdir(parents=True, exist_ok=True)


def camera():
    import cv2
    cap = cv2.VideoCapture(str(need("intel-videos", "head-pose-face-detection-female.mp4")))
    n = 0
    with open(OUT / "camera.mjpeg", "wb") as out:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            frame = cv2.resize(frame, (640, 360), interpolation=cv2.INTER_AREA)
            jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()
            out.write(jpeg * (3 if n % 2 else 2))               # 12 source frames/s -> 30 played frames/s
            n += 1
    print("camera.mjpeg:", n, "source frames,", round(n / 12, 1), "s")


def microphone():
    rng = np.random.default_rng(11)
    fs = 16000
    def load(*parts):
        f, x = wavfile.read(need("ms-snsd", *parts)); assert f == fs
        return x.astype(np.float64) / 32768.0
    def at_level(x, dbfs):
        return x * 10 ** ((dbfs - 10 * np.log10(np.mean(x ** 2) + 1e-20)) / 20)
    total = 150
    track = rng.normal(0, 10 ** (-64 / 20), total * fs)                     # the room
    schedule = []
    def put(kind, start, x):
        a = int(start * fs); x = x[:len(track) - a]
        track[a:a + len(x)] += x
        schedule.append({"kind": kind, "start_s": start, "end_s": round(start + len(x) / fs, 2)})
    typing = at_level(load("noise_test", "Typing_1.wav"), -34)
    put("speech", 34.0, at_level(load("clean_test", "clnsp3.wav"), -27))    # during the read-aloud baseline
    put("speech", 58.0, at_level(load("clean_test", "clnsp5.wav"), -27))    # answer to the first spoken question
    put("typing", 70.0, typing[:int(9 * fs)])                               # the operator types notes; nobody speaks
    put("operator", 82.6, at_level(load("clean_test", "clnsp20.wav"), -27)[:int(3.0 * fs)])   # the operator reads the second question aloud
    put("speech", 87.0, at_level(load("clean_test", "clnsp8.wav"), -27))    # answer to the second spoken question...
    put("typing", 84.0, typing[int(9 * fs):int(19 * fs)])                   # ...with typing over it
    put("speech", 122.0, at_level(load("clean_test", "clnsp11.wav"), -29))
    pcm = (np.clip(resample_poly(track, 3, 1), -1, 1) * 32767).astype("<i2")
    with wave.open(str(OUT / "microphone.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000); w.writeframes(pcm.tobytes())
    (OUT / "microphone.schedule.json").write_text(json.dumps({"seconds": total, "items": schedule}, indent=1))
    print("microphone.wav:", total, "s;", [(s["kind"], s["start_s"], s["end_s"]) for s in schedule])


if __name__ == "__main__":
    microphone()
    camera()
