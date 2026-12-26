"""Synthetic pulse/motion bridge: emits the same lines the ESP32 firmware does.

Use it to exercise the serial path without hardware:

    python -m argus.tools.synthetic_bridge --proto a2 --seconds 30 > capture.txt
    python -m argus.tools.synthetic_bridge --proto v01 --port COM7      (other end of a virtual COM pair)

Everything it produces is synthetic. It is a development tool and is never used by the app.
"""
from __future__ import annotations
import argparse
import math
import random
import sys
import time
from ..serial_protocol import encode_v01, encode_v2

INFO = "#ARGUS-BRIDGE,proto=2,fw=synthetic,ppg_hz=100,imu_hz=100,board=synthetic"


def generate(proto: str = "a2", seconds: float = 10.0, bpm: float = 75.0, fs: float = 100.0, start_us: int = 0, seq0: int = 0,
             motion=lambda t: False, contact=lambda t: True, gyro: bool = True, red: bool = True, seed: int = 3,
             drop=lambda i: False):
    """Yields (device_seconds, line). `motion`, `contact` and `drop` are functions of time / sample index."""
    rng = random.Random(seed)
    n = int(round(seconds * fs))
    for i in range(n):
        t = i / fs
        if drop(i):
            continue
        wave = math.sin(2 * math.pi * bpm / 60 * t) + 0.3 * math.sin(4 * math.pi * bpm / 60 * t - 0.5)
        moving = motion(t)
        ir = 800 if not contact(t) else int(50000 + 600 * wave + rng.gauss(0, 10) + (rng.gauss(0, 2500) if moving else 0))
        sd = 0.15 if moving else 0.004
        ax, ay, az = rng.gauss(0, sd), rng.gauss(0, sd), 1 + rng.gauss(0, sd)
        t_us = start_us + int(round(t * 1e6))
        if proto == "v01":
            yield t, encode_v01(t_us // 1000, ir, ax, ay, az)
        else:
            g = (rng.gauss(0, 30 if moving else 0.4),) * 3 if gyro else None
            yield t, encode_v2(seq0 + i, t_us, ir, ax, ay, az, red=int(ir * 0.82) if red else None, gyro=g,
                               flags=0x01 if contact(t) else 0x00)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--proto", choices=["v01", "a2"], default="a2")
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--bpm", type=float, default=72.0)
    ap.add_argument("--port", help="serial port to write to in real time; omit to print to stdout")
    args = ap.parse_args(argv)
    out = None
    if args.port:
        import serial
        out = serial.Serial(args.port, 115200)
    emit = (lambda s: out.write((s + "\n").encode())) if out else (lambda s: sys.stdout.write(s + "\n"))
    if args.proto == "a2":
        emit(INFO)
    t0 = time.monotonic()
    for t, line in generate(args.proto, args.seconds, args.bpm):
        if out:
            delay = t - (time.monotonic() - t0)
            if delay > 0:
                time.sleep(delay)
        emit(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
