"""Step 1 of the voice-activity validation. Run in the *reference* environment (webrtcvad), not the product one.

Builds test recordings from real speech and real room noise (MS-SNSD test sets) and labels where the speech is, without
using ARGUS code: a frame is speech when Google's WebRTC voice detector says so on the CLEAN recording and the clean
frame is within 40 dB of that recording's loudest frames. The mixture ARGUS hears is that speech plus real noise at a
chosen speech-to-noise ratio, resampled to 48 kHz as a browser microphone delivers it.
"""
import json
import sys
from pathlib import Path

import numpy as np
import webrtcvad
from scipy.io import wavfile
from scipy.signal import resample_poly

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK, need                       # noqa: E402

OUT = WORK / "audio" / "items"
OUT.mkdir(parents=True, exist_ok=True)
FS, LEAD_S, TAIL_S = 16000, 4.0, 2.0
SPEECH_DBFS = (-26.0, -40.0)                        # a normal and a quiet talker (active speech level)
SNRS = (20, 10, 0)
ROOM_FLOOR_DBFS = -66.0                             # every microphone has a floor; digital silence would be unrealistic
N_SPEECH = 12
NOISES = ("AirConditioner_1", "Babble_1", "CopyMachine_1", "Munching_1", "Neighbor_1", "ShuttingDoor_1", "Typing_1",
          "VacuumCleaner_1", "AirportAnnouncements_1")


def load(path):
    fs, x = wavfile.read(path)
    assert fs == FS, (path, fs)
    x = x.astype(np.float64) / (32768.0 if x.dtype == np.int16 else 1.0)
    return x if x.ndim == 1 else x[:, 0]


def reference_frames(clean: np.ndarray) -> np.ndarray:
    """10 ms frames -> True where the clean recording holds speech."""
    pcm = (np.clip(clean / (np.abs(clean).max() or 1.0) * 0.5, -1, 1) * 32767).astype(np.int16)   # level-normalised copy for the detector
    vad, n10 = webrtcvad.Vad(2), len(pcm) // 160
    flags = np.array([vad.is_speech(pcm[i * 160:(i + 1) * 160].tobytes(), FS) for i in range(n10)])
    e = np.array([np.mean(clean[i * 160:(i + 1) * 160] ** 2) for i in range(n10)]) + 1e-12
    loud = 10 * np.log10(e) > 10 * np.log10(np.percentile(e, 99)) - 40.0
    return flags & loud


def db(x):
    return 10 * np.log10(np.mean(x ** 2) + 1e-20)


def build():
    rng = np.random.default_rng(7)
    speech_dir, noise_dir = need("ms-snsd", "clean_test"), need("ms-snsd", "noise_test")
    items = []
    floor = lambda n: rng.normal(0, 10 ** (ROOM_FLOOR_DBFS / 20), n)
    for k in range(1, N_SPEECH + 1):
        clean = load(speech_dir / f"clnsp{k}.wav")
        ref = reference_frames(clean)
        clean = clean[:len(ref) * 160]                # whole 10 ms frames only
        active = np.repeat(ref, 160)
        lead, tail = int(LEAD_S * FS), int(TAIL_S * FS)
        full_ref = np.concatenate([np.zeros(int(LEAD_S * 100), bool), ref, np.zeros(int(TAIL_S * 100), bool)])
        conds = [("quiet_room", None, None)] + [(nz, snr, None) for nz in NOISES for snr in SNRS]
        for level in SPEECH_DBFS:
            gain = 10 ** ((level - db(clean[active])) / 20)
            sp = np.concatenate([np.zeros(lead), clean[:len(active)] * gain, np.zeros(tail)])
            for nz, snr, _ in (conds if level == SPEECH_DBFS[0] else conds[:1] + [c for c in conds if c[1] == 10]):
                mix = sp + floor(len(sp))
                if nz != "quiet_room":
                    noise = load(noise_dir / f"{nz}.wav")
                    noise = np.tile(noise, int(np.ceil(len(sp) / len(noise))))[:len(sp)]
                    mix = mix + noise * 10 ** ((level - snr - db(noise)) / 20)
                name = f"sp{k:02d}_{'normal' if level == SPEECH_DBFS[0] else 'quiet_talker'}_{nz}" + ("" if snr is None else f"_snr{snr}")
                resample_poly(np.clip(mix, -1, 1), 3, 1).astype("<f4").tofile(OUT / f"{name}.f32")
                np.save(OUT / f"{name}.ref.npy", full_ref)
                items.append({"item": name, "speech_file": f"clnsp{k}.wav", "talker_level_dbfs": level, "noise": nz, "snr_db": snr, "seconds": round(len(sp) / FS, 2)})
    # noise with nobody speaking: anything ARGUS calls voice here is a false alarm
    for nz in NOISES:
        noise = load(noise_dir / f"{nz}.wav")
        noise = np.tile(noise, int(np.ceil(20 * FS / len(noise))))[:20 * FS]
        for level in (-36.0, -50.0):
            mix = noise * 10 ** ((level - db(noise)) / 20) + floor(len(noise))
            name = f"noise_only_{nz}_{int(-level)}"
            resample_poly(np.clip(mix, -1, 1), 3, 1).astype("<f4").tofile(OUT / f"{name}.f32")
            np.save(OUT / f"{name}.ref.npy", np.zeros(20 * 100, bool))
            items.append({"item": name, "speech_file": None, "talker_level_dbfs": None, "noise": nz, "snr_db": None, "noise_level_dbfs": level, "seconds": 20.0})
    (WORK / "audio" / "items.json").write_text(json.dumps(items, indent=1))
    print(len(items), "items,", round(sum(i["seconds"] for i in items) / 60, 1), "minutes of audio")


if __name__ == "__main__":
    build()
