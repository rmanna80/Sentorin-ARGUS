"""Plays a converted pulse recording out of a pseudo-terminal as the ESP32 bridge would: A2 frames, 100 Hz, real time.

The service opens the printed port path like any serial port, so the whole live pulse path runs (pyserial read thread,
frame parser, clock mapping, estimator) on recorded real data. Linux/macOS only: Windows has no pseudo-terminals;
there, use a pair of virtual COM ports instead.
"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK                                        # noqa: E402

from argus.serial_protocol import encode_v2                    # noqa: E402


def main():
    rec = np.load(WORK / "pulse" / f"{sys.argv[1]}.npz", allow_pickle=False)
    ir, red, acc = rec["ir"], rec["red"], rec["acc"]
    master, slave = os.openpty()
    os.set_blocking(master, False)
    start_wall, t0 = time.time(), time.perf_counter()
    print(json.dumps({"port": os.ttyname(slave), "first_sample_epoch": start_wall, "samples": int(len(ir))}), flush=True)
    i, dropped = 0, 0
    while i < len(ir):
        due = int((time.perf_counter() - t0) * 100)
        if due <= i:
            time.sleep(0.004)
            continue
        chunk = "".join(encode_v2(k, k * 10000, int(ir[k]), *map(float, acc[k]), red=int(red[k])) + "\n" for k in range(i, min(due, len(ir))))
        try:
            os.write(master, chunk.encode("ascii"))
        except BlockingIOError:                                  # nobody is reading: a real bridge would lose these too
            dropped += due - i
        i = min(due, len(ir))
    print(json.dumps({"done": True, "dropped": dropped}), flush=True)


if __name__ == "__main__":
    main()
