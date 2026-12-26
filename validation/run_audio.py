"""Step 3 of the voice-activity validation. Run in the product environment.

Feeds the level blocks produced by the app's own microphone worklet (run_worklet.mjs) to AudioProcessor, as a live
session does, and compares its voice-activity decisions with the reference labels from ref_audio.py.
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK, save                                  # noqa: E402

from argus.conditioning.audio import VAD, AudioProcessor       # noqa: E402

NO_PITCH = "--no-pitch" in sys.argv   # score the level-and-band rule alone, as ARGUS was before this validation
COLLAR_S = 0.25          # ARGUS holds "voice" for 0.2 s after the last active block by design; not counted as false alarm


def segments(flags: np.ndarray, step: float, min_gap: float):
    segs, start = [], None
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        if not f and start is not None:
            segs.append([start * step, i * step]); start = None
    if start is not None:
        segs.append([start * step, len(flags) * step])
    merged = []
    for a, b in segs:
        if merged and a - merged[-1][1] < min_gap:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    return merged


def run_item(item: dict) -> dict:
    blocks = json.loads((WORK / "audio" / "blocks" / f"{item['item']}.blocks.json").read_text())
    ref10 = np.load(WORK / "audio" / "items" / f"{item['item']}.ref.npy", allow_pickle=False)
    proc, kept = AudioProcessor(keep_s=10 ** 6), []
    for t, d, rms, peak, clip, band, pitch in blocks:
        proc.feed([(t / 1000.0, d / 1000.0, rms, peak, clip, band) + (() if NO_PITCH else (pitch,))])
    got = np.array([b.speech for b in proc.blocks])              # read at the end: a word's first consonant is marked a moment later
    ref = np.array([ref10[i * 5:(i + 1) * 5].mean() >= 0.5 if (i + 1) * 5 <= len(ref10) else False for i in range(len(got))])
    near = np.zeros(len(ref), bool)                              # non-speech blocks inside the collar after speech
    k = int(round(COLLAR_S / 0.05))
    for i in np.flatnonzero(ref):
        near[i + 1:i + 1 + k] = True
    near &= ~ref
    quiet = ~ref & ~near
    out = {"item": item["item"], "blocks": int(len(got)), "ref_speech_blocks": int(ref.sum()),
           "hit": int((got & ref).sum()), "false_alarm": int((got & quiet).sum()), "quiet_blocks": int(quiet.sum())}
    if ref.any():
        end = len(got) * 0.05
        st = proc.speech_stats(0.0, end)
        rs = segments(ref10, 0.01, VAD["min_pause_s"])
        out.update(ref_speech_s=round(sum(b - a for a, b in rs), 2), speech_s=st["speech_time_s"],
                   ref_onset_s=round(rs[0][0], 2), onset_s=st["voice_onset_latency_s"],
                   ref_pauses=len(rs) - 1, pauses=st["pause_count"])
    return out


def pool(rows):
    hit, refn = sum(r["hit"] for r in rows), sum(r["ref_speech_blocks"] for r in rows)
    fa, q = sum(r["false_alarm"] for r in rows), sum(r["quiet_blocks"] for r in rows)
    out = {"recordings": len(rows), "speech_found": round(hit / refn, 3) if refn else None, "false_alarm_rate": round(fa / q, 3) if q else None}
    sp = [r for r in rows if "ref_speech_s" in r]
    if sp:
        onset = [r["onset_s"] - r["ref_onset_s"] for r in sp if r["onset_s"] is not None]
        out.update(speaking_time_error_s_median=round(float(np.median([r["speech_s"] - r["ref_speech_s"] for r in sp])), 2),
                   speaking_time_abs_error_s_median=round(float(np.median([abs(r["speech_s"] - r["ref_speech_s"]) for r in sp])), 2),
                   speaking_time_ref_s_median=round(float(np.median([r["ref_speech_s"] for r in sp])), 2),
                   onset_error_s_median=round(float(np.median(onset)), 2) if onset else None,
                   onset_within_300ms=round(float(np.mean([abs(o) <= 0.3 for o in onset])), 2) if onset else None,
                   no_voice_found=sum(r["onset_s"] is None for r in sp),
                   pause_count_error_median=float(np.median([r["pauses"] - r["ref_pauses"] for r in sp])),
                   pause_count_exact=round(float(np.mean([r["pauses"] == r["ref_pauses"] for r in sp])), 2))
    return out


def evaluate():
    items = json.loads((WORK / "audio" / "items.json").read_text())
    rows = [{**it, **run_item(it)} for it in items]
    groups = defaultdict(list)
    for r in rows:
        if r["speech_file"] is None:
            groups[f"noise only: {r['noise'].split('_')[0]}"].append(r); groups["noise only: all"].append(r)
        elif r["talker_level_dbfs"] < -30:
            groups["quiet talker: " + ("quiet room" if r["snr_db"] is None else "all noises at 10 dB")].append(r)
        elif r["snr_db"] is None:
            groups["quiet room"].append(r)
        else:
            groups[f"{r['noise'].split('_')[0]} at {r['snr_db']} dB"].append(r); groups[f"all noises at {r['snr_db']} dB"].append(r)
    return {k: pool(v) for k, v in sorted(groups.items())}, rows


if __name__ == "__main__":
    summary, rows = evaluate()
    save("audio_before_pitch.json" if NO_PITCH else "audio.json", {"settings": dict(VAD), "collar_s": COLLAR_S, "summary": summary})
    for k, v in summary.items():
        print(f"{k:34s} n={v['recordings']:3d} found {v['speech_found']}  false alarms {v['false_alarm_rate']}  "
              + (f"time err {v['speaking_time_error_s_median']:+.2f}s of {v['speaking_time_ref_s_median']}s  onset {v['onset_error_s_median']} s ({v['onset_within_300ms']} within 0.3)  none found {v['no_voice_found']}  pauses exact {v['pause_count_exact']}" if "onset_error_s_median" in v else ""))
