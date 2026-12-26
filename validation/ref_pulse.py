"""Step 1 of the pulse validation. Run in the *reference* environment (neurokit2), not the product one.

Turns each public recording into the form the ESP32 bridge would deliver (100 Hz, IR counts, accelerometer in g) and
attaches a reference heart rate that does not come from ARGUS code:
  - NeuroKit resting recording: R peaks found in the simultaneous ECG by neurokit2.
  - TROIKA (IEEE Signal Processing Cup 2015): the dataset's own ECG-derived ground truth (BPM0, 8 s windows every 2 s).
  - Raw MAX30102 finger recordings: no ECG exists; beats found in the same signal by neurokit2's PPG peak detector.
    That is a second opinion from a published method, not ground truth.
"""
import json
import sys
from pathlib import Path

import numpy as np
import scipy.io
from scipy.signal import resample_poly

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, WORK, need      # noqa: E402

import neurokit2 as nk                   # noqa: E402

FS = 100
OUT = WORK / "pulse"
OUT.mkdir(parents=True, exist_ok=True)


def to_counts(x: np.ndarray, dc: float = 60000.0, ac_ratio: float = 0.005) -> np.ndarray:
    """Recordings from other instruments have arbitrary units. Map them onto MAX30102-like counts: a 60 000-count
    DC level and a pulsatile part whose robust spread is 0.5 % of DC. The waveform is untouched; only the two
    amplitude gates (finger present, signal too weak) are made to pass, so those gates are NOT tested by such files."""
    x = np.asarray(x, float)
    med = np.median(x)
    spread = 1.4826 * np.median(np.abs(x - med)) or 1.0
    return np.clip(np.round(dc * (1.0 + ac_ratio * (x - med) / spread)), 1, 262142)


def beats_to_series(beat_t: np.ndarray):
    rr = np.diff(beat_t)
    ok = (rr > 0.3) & (rr < 2.0)
    return beat_t[1:][ok], 60.0 / rr[ok]


def write(name, ir, acc, ref_t, ref_bpm, meta, red=None, beat_t=None):
    n = len(ir)
    acc = np.zeros((n, 3)) if acc is None else acc
    np.savez_compressed(OUT / f"{name}.npz", t=np.arange(n) / FS, ir=ir.astype(np.int32), acc=acc.astype(np.float32),
                        red=(ir if red is None else red).astype(np.int32), ref_t=np.asarray(ref_t, float),
                        ref_bpm=np.asarray(ref_bpm, float), beat_t=np.asarray([] if beat_t is None else beat_t, float),
                        meta=np.array(json.dumps(meta, default=float)))
    print(f"{name:28s} {n / FS:6.1f} s  ref {np.nanmedian(ref_bpm):5.1f} bpm median, {len(ref_bpm)} points  {meta['reference']}")


def neurokit_resting():
    import csv
    rows = list(csv.DictReader(open(need("neurokit", "data", "bio_resting_5min_100hz.csv"), newline="")))
    ecg = np.array([float(r["ECG"]) for r in rows]); ppg = np.array([float(r["PPG"]) for r in rows])
    _, info = nk.ecg_peaks(nk.ecg_clean(ecg, sampling_rate=100), sampling_rate=100)
    beat_t = np.asarray(info["ECG_R_Peaks"]) / 100.0
    rt, rb = beats_to_series(beat_t)
    write("neurokit_resting_5min", to_counts(ppg), None, rt, rb,
          {"source": "NeuroKit2 data/bio_resting_5min_100hz.csv", "sensor": "BIOPAC finger PPG, 100 Hz", "native_hz": 100,
           "counts": "mapped", "motion": "none recorded (seated rest)", "reference": "ECG R peaks (neurokit2)"}, beat_t=beat_t)


def troika():
    folder = need("troika-udacity", "part_1", "datasets", "troika", "training_data")
    for data in sorted(folder.glob("DATA_*.mat")):
        sig = scipy.io.loadmat(data)["sig"]                    # rows: ECG, PPG1, PPG2, accX, accY, accZ at 125 Hz
        bpm0 = scipy.io.loadmat(data.with_name(data.name.replace("DATA", "REF")))["BPM0"].ravel()
        sig100 = resample_poly(sig, 4, 5, axis=1)
        ref_t = 4.0 + 2.0 * np.arange(len(bpm0))               # centre of each 8 s reference window
        for ch, row in (("ppg1", 1), ("ppg2", 2)):
            write(f"troika_{data.stem[5:]}_{ch}", to_counts(sig100[row]), sig100[3:6].T, ref_t, bpm0,
                  {"source": f"TROIKA {data.name}", "sensor": "wrist PPG (green LED), 125 Hz", "native_hz": 125,
                   "counts": "mapped", "motion": "treadmill running, 3-axis accelerometer",
                   "reference": "dataset ground truth from ECG (BPM0)"})


def max30102_fingers():
    import csv
    for path in sorted(need("max30102-umayanga", "data").glob("subject*.csv")):
        seen, red, ir = set(), [], []
        for r in csv.DictReader(open(path, newline="")):       # the files contain repeated rows: keep each sample index once
            if r["idx"] in seen:
                continue
            seen.add(r["idx"]); red.append(float(r["red"])); ir.append(float(r["ir"]))
        ir200, red200 = np.array(ir), np.array(red)
        ir100, red100 = resample_poly(ir200, 1, 2), resample_poly(red200, 1, 2)
        edge = 20                                               # resampling rings at the ends of a signal with a large DC level
        ir100, red100 = ir100[edge:-edge], red100[edge:-edge]
        peaks = nk.ppg_findpeaks(nk.ppg_clean(ir100, sampling_rate=FS), sampling_rate=FS)["PPG_Peaks"]
        beat_t = np.asarray(peaks) / FS
        rt, rb = beats_to_series(beat_t)
        write(f"max30102_{path.stem}", np.round(ir100), None, rt, rb,
              {"source": f"umayanga-i/Heart_pulse--MAX3010x data/{path.name}", "sensor": "MAX30102 finger, raw counts, 200 Hz",
               "native_hz": 200, "counts": "raw", "motion": "none recorded (seated)",
               "reference": "PPG peaks in the same signal (neurokit2); second opinion, not ground truth"},
              red=np.round(red100), beat_t=beat_t)


def second_opinion(name, x, fs_native, meta):
    """A PPG file with no ECG: resample to 100 Hz, map to counts, and take neurokit2's PPG peaks as the second opinion."""
    from fractions import Fraction
    f = Fraction(FS / fs_native).limit_denominator(200)
    x100 = resample_poly(np.asarray(x, float), f.numerator, f.denominator)[20:-20]
    peaks = nk.ppg_findpeaks(nk.ppg_clean(x100, sampling_rate=FS), sampling_rate=FS)["PPG_Peaks"]
    beat_t = np.asarray(peaks) / FS
    rt, rb = beats_to_series(beat_t)
    write(name, to_counts(x100), None, rt, rb, {**meta, "native_hz": fs_native, "counts": "mapped", "motion": "not recorded",
                                               "reference": "PPG peaks in the same signal (neurokit2); second opinion, not ground truth"}, beat_t=beat_t)


def heartpy_files():
    import csv
    folder = need("heartpy", "heartpy", "data")
    a = np.array([float(r[0]) for r in csv.reader(open(folder / "data.csv", newline="")) if r and r[0].replace(".", "").replace("-", "").isdigit()])
    second_opinion("heartpy_data1", a, 100.0, {"source": "HeartPy heartpy/data/data.csv", "sensor": "finger PPG, 100 Hz (HeartPy documentation)"})
    rows = list(csv.DictReader(open(folder / "data2.csv", newline="")))
    hr = np.array([float(r["hr"]) for r in rows]); tm = np.array([float(r["timer"]) for r in rows])
    fs2 = 1000.0 * (len(tm) - 1) / (tm[-1] - tm[0])            # the file carries a millisecond timer
    second_opinion("heartpy_data2", hr, round(fs2, 2), {"source": "HeartPy heartpy/data/data2.csv", "sensor": f"finger PPG, {fs2:.1f} Hz from the file's timer"})


def mimic_pleth():
    raw = np.frombuffer(need("wfdb-python", "sample-data", "multi-segment", "p000878", "3269321_0001.dat").read_bytes(), dtype=np.uint8)
    second_opinion("mimic_pleth_16s", raw.astype(float) - 128.0, 125.0,
                   {"source": "wfdb-python sample-data p000878/3269321_0001 (MIMIC-III waveform excerpt)", "sensor": "bedside pulse oximeter PLETH, 125 Hz, 8-bit"})


if __name__ == "__main__":
    neurokit_resting(); max30102_fingers(); heartpy_files(); mimic_pleth(); troika()
