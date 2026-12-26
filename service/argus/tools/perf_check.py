"""Measure processing cost on this machine and compare with the engineering budgets.

    python -m argus.tools.perf_check [--minutes 10] [--cycles 50]

Uses the simulator at full data rates (100 Hz bridge, 15 fps face observations, 20 Hz audio blocks)
through the real engine, plus the real face model on a bundled sample image when available.
Budgets are engineering targets, not guarantees. Report the numbers with the hardware they came from.
"""
from __future__ import annotations
import argparse
import json
import os
import platform
import sys
import threading
import time
import numpy as np
from .. import protocol
from ..session import Engine
from ..timebase import ManualClock

BUDGET = {"tick_ms_p99": 20.0, "tick_ms_mean": 5.0, "rss_growth_mb_per_10min": 30.0, "rss_growth_mb_per_50_cycles": 15.0,
          "face_ms_median": 60.0, "realtime_cpu_share": 0.25}


def rss_mb() -> float:
    """Peak resident memory of this process in MB."""
    if sys.platform == "win32":                           # no `resource` module on Windows (this branch is untested there)
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
        c = Counters()
        c.cb = ctypes.sizeof(c)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        ctypes.windll.psapi.GetProcessMemoryInfo(wintypes.HANDLE(k32.GetCurrentProcess()), ctypes.byref(c), c.cb)
        return c.PeakWorkingSetSize / (1024 * 1024)
    import resource
    kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return kb / (1024 * 1024 if sys.platform == "darwin" else 1024)


def long_template(minutes: float) -> protocol.Template:
    t = json.loads(json.dumps(protocol.BUILTINS["standard"]))
    t["id"] = "perf"
    extra = max(0.0, minutes * 60 - 130)
    n = int(extra // 30)
    t["steps"][5:5] = [{"id": f"q{i}", "type": "question", "name": f"Question {i + 1}", "prompt": "Describe your day.", "duration_s": 30.0,
                        "spoken": i % 2 == 0} for i in range(n)]
    return protocol.validate_template(t)


def sustained(minutes: float) -> dict:
    clock = ManualClock()
    e = Engine(clock)
    e.create_session("demo", long_template(minutes), seed=1)
    e.begin()
    r0 = rss_mb()
    ticks = []
    cpu0 = time.process_time()
    while e.state != "review":
        clock.advance(0.05)
        t0 = time.perf_counter()
        e.tick()
        ticks.append(1000 * (time.perf_counter() - t0))
        if e.state == "baseline_review":
            e.baseline_decision("continue")
    cpu = time.process_time() - cpu0
    session_s = e.s.events[-1].end
    t0 = time.perf_counter()
    doc = e.document()
    doc_ms = 1000 * (time.perf_counter() - t0)
    a = np.array(ticks)
    return {"session_s": round(session_s, 1), "ticks": len(ticks), "tick_ms_mean": round(float(a.mean()), 3),
            "tick_ms_p99": round(float(np.percentile(a, 99)), 3), "tick_ms_max": round(float(a.max()), 3),
            "realtime_cpu_share": round(cpu / session_s, 4), "samples": sum(len(s["t"]) for s in doc["samples"].values()),
            "document_build_ms": round(doc_ms, 1), "document_json_mb": round(len(json.dumps(doc)) / 1e6, 2),
            "rss_growth_mb": round(rss_mb() - r0, 1),
            "dropped_by_full_buffers": sum(d["stats"]["dropped"] for d in doc["devices"].values()),
            "max_queue_depth": {ch: d["stats"]["max_queue"] for ch, d in doc["devices"].items()}}


def cycles(n: int) -> dict:
    clock = ManualClock()
    e = Engine(clock)
    tpl = protocol.validate_template(protocol.BUILTINS["demo-short"])
    r0, th0 = rss_mb(), threading.active_count()
    for i in range(n):
        e.create_session("demo", tpl, seed=i)
        e.begin()
        for _ in range(60):
            clock.advance(0.05)
            e.tick()
        e.withdraw()
        assert e.s is None and not e.adapters
    return {"cycles": n, "rss_growth_mb": round(rss_mb() - r0, 1), "threads_before": th0, "threads_after": threading.active_count()}


def face(n: int = 60) -> dict | None:
    try:
        import cv2
        import matplotlib
        from ..conditioning.face import FaceMeshEngine
    except Exception:
        return None
    from pathlib import Path
    img = cv2.imread(str(Path(matplotlib.get_data_path()) / "sample_data" / "grace_hopper.jpg"))
    img = cv2.resize(img, (640, int(640 * img.shape[0] / img.shape[1])))
    jpeg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
    eng = FaceMeshEngine()
    try:
        for _ in range(5):
            eng.process_jpeg(jpeg)
        ms = []
        for _ in range(n):
            t0 = time.perf_counter()
            eng.process_jpeg(jpeg)
            ms.append(1000 * (time.perf_counter() - t0))
    finally:
        eng.close()
    return {"frames": n, "frame_px": f"{img.shape[1]}x{img.shape[0]}", "jpeg_kb": round(len(jpeg) / 1024, 1),
            "face_ms_median": round(float(np.median(ms)), 1), "face_ms_p95": round(float(np.percentile(ms, 95)), 1),
            "max_sustainable_fps": round(1000 / float(np.percentile(ms, 95)), 1)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=10.0)
    ap.add_argument("--cycles", type=int, default=50)
    args = ap.parse_args(argv)
    out = {"hardware": {"machine": platform.machine(), "processor": platform.processor() or "unknown", "cpu_count": os.cpu_count(),
                        "system": f"{platform.system()} {platform.release()}", "python": platform.python_version()},
           "conditions": "simulated inputs at full rate, deterministic clock, single process, CPU only",
           "sustained": sustained(args.minutes), "start_stop": cycles(args.cycles), "face": face(), "budget": BUDGET}
    s, c, f = out["sustained"], out["start_stop"], out["face"]
    out["within_budget"] = {
        "tick_ms_p99": s["tick_ms_p99"] <= BUDGET["tick_ms_p99"], "tick_ms_mean": s["tick_ms_mean"] <= BUDGET["tick_ms_mean"],
        "realtime_cpu_share": s["realtime_cpu_share"] <= BUDGET["realtime_cpu_share"],
        "rss_growth_sustained": s["rss_growth_mb"] <= BUDGET["rss_growth_mb_per_10min"] * max(1.0, args.minutes / 10),
        "rss_growth_cycles": c["rss_growth_mb"] <= BUDGET["rss_growth_mb_per_50_cycles"], "threads_stable": c["threads_after"] == c["threads_before"],
        "face_ms_median": None if f is None else f["face_ms_median"] <= BUDGET["face_ms_median"]}
    print(json.dumps(out, indent=2))
    return 0 if all(v is not False for v in out["within_budget"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
