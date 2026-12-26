"""Conditioning: pulse quality gates and estimator, PRV helpers, audio, face geometry and blinks, timebase."""
import math
import numpy as np
import pytest
from argus.conditioning import ppg
from argus.conditioning.audio import AudioProcessor, dbfs, speech_metrics
from argus.conditioning.face import FaceObs, FaceProcessor, detect_blinks
from argus.timebase import ClockMapper, StreamStats


def synth(seconds=8.0, bpm=75.0, fs=100.0, dc=15000.0, amp=2100.0, accel_sd=0.0, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * fs)) / fs
    ir = dc + amp * np.sin(2 * np.pi * bpm / 60 * t)
    acc = rng.normal(0, accel_sd, (3, t.size)) + np.array([[0], [0], [1.0]])
    return t, ir, acc[0], acc[1], acc[2]


# ---- pulse: the v0.1 signal checks, now against the Python estimator ------------------------------------
def test_known_synthetic_pulse_rate():
    for bpm in (52.0, 75.0, 96.5, 140.0):
        est = ppg.estimate_pulse(*synth(bpm=bpm))
        assert est.bpm == pytest.approx(bpm, abs=0.4) and est.reasons == () and est.sqi > 0.9
        assert all(est.components.values())


def test_motion_makes_the_estimate_unavailable():
    est = ppg.estimate_pulse(*synth(accel_sd=0.2))
    assert est.bpm is None and est.reasons == ("motion",) and est.motion_g > 0.08 and est.sqi == 0.0


def test_collecting_flat_weak_clipped_contact_timing():
    t, ir, ax, ay, az = synth()
    assert ppg.estimate_pulse(t[:300], ir[:300], ax[:300], ay[:300], az[:300]).reasons == ("collecting",)
    assert ppg.estimate_pulse(t, np.full_like(ir, 12000.0), ax, ay, az).reasons == ("flatline",)
    assert ppg.estimate_pulse(t, 15000 + 2 * np.sin(t * 8), ax, ay, az).reasons == ("weak_signal",)
    assert ppg.estimate_pulse(t, np.minimum(ir * 20, ppg.IR_MAX), ax, ay, az).reasons == ("clipping",)
    assert ppg.estimate_pulse(t, ir * 0.004, ax, ay, az).reasons == ("poor_contact",)
    gap = t.copy()
    gap[400:] += 0.08                                               # a dropped burst of samples
    assert ppg.estimate_pulse(gap, ir, ax, ay, az).reasons == ("timing_gap",)
    assert ppg.estimate_pulse(t * 2, ir, ax, ay, az, nominal_hz=100.0).bpm is None     # wrong rate vs negotiated
    noise = np.random.default_rng(1).normal(15000, 400, t.size)
    assert ppg.estimate_pulse(t, noise, ax, ay, az).reasons == ("irregular",)


def test_processor_inject_motion_then_recover():
    p = ppg.PulseProcessor()
    t, ir, ax, ay, az = synth(seconds=20, accel_sd=0.003)
    rows = [(1000 + a, b, c, d, e, 0) for a, b, c, d, e in zip(t, ir, ax, ay, az)]
    for r in rows[1000:1400]:                                        # 4 s of hand movement
        i = rows.index(r)
        rows[i] = (r[0], r[1], r[2] + 0.3 * math.sin(i), r[3], r[4], 0)
    p.feed(rows[:900])
    assert p.compute(1009.0)["pulse_rate"][0] == pytest.approx(75, abs=0.5)
    p.feed(rows[900:1300])
    v, q, why, t0, t1 = p.compute(1013.0)["pulse_rate"]
    assert v is None and why == ("motion",) and (t0, t1) == (1008.0, 1013.0)
    p.feed(rows[1300:])
    assert p.compute(1019.99)["pulse_rate"][0] == pytest.approx(75, abs=0.5)
    assert p.compute(1030.0)["pulse_rate"][2] == ("stale",)
    assert ppg.PulseProcessor().compute(5.0)["pulse_rate"][2] == ("no_device",)


def test_processor_flags_window_spanning_a_device_reset():
    p = ppg.PulseProcessor()
    t, ir, ax, ay, az = synth(seconds=6)
    p.feed([(a, b, c, d, e, 0 if a < 3 else 1) for a, b, c, d, e in zip(t, ir, ax, ay, az)])
    assert p.compute(5.99)["pulse_rate"][2] == ("timebase_reset",)


def test_prv_helpers_against_known_intervals():
    fs, rng = 100.0, np.random.default_rng(4)
    ibis = 800 + rng.normal(0, 35, 80)                              # ms, known ground truth
    beats = np.cumsum(ibis) / 1000.0
    t = np.arange(int((beats[-1] + 1) * fs)) / fs
    ir = 50000 + sum(900 * np.exp(-0.5 * ((t - b) / 0.06) ** 2) for b in beats)
    found = ppg.detect_beats(t, ir, fs)
    assert abs(len(found) - len(beats)) <= 1
    err = [abs(f - beats[np.argmin(abs(beats - f))]) for f in found]
    assert np.median(err) < 0.004, "peak timing within 4 ms on clean synthetic data"
    got = ppg.prv_metrics(np.diff(found) * 1000)
    truth = ppg.prv_metrics(ibis[1:])
    assert got["rmssd"] == pytest.approx(truth["rmssd"], rel=0.12) and got["sdnn"] == pytest.approx(truth["sdnn"], rel=0.12)
    kept, removed = ppg.correct_ibis([800, 810, 1600, 790, 805, 400, 800])
    assert removed == 2 and 1600 not in kept and 400 not in kept
    assert ppg.prv_metrics([800, 800])["rmssd"] is None


# ---- audio -----------------------------------------------------------------------------------------------
def blocks(T0, seconds, db, band=0.2, peak=None):
    rms = 0.0 if db is None else 10 ** (db / 20)
    return [(T0 + (i + 1) * 0.05, 0.05, rms, rms * 2 if peak is None else peak, 0.0, band) for i in range(int(seconds / 0.05))]


def test_audio_level_floor_and_voice_activity():
    a = AudioProcessor()
    a.feed(blocks(0, 5, -60))
    out = a.compute(5.0)
    assert out["audio_level"][0] == pytest.approx(-60, abs=0.01) and out["speech_fraction"][0] == 0.0
    assert a.noise_floor == pytest.approx(-60, abs=0.5)
    a.feed(blocks(5, 2, -30, band=0.7))                             # speech
    assert a.compute(7.0)["speech_fraction"][0] == 1.0
    a.feed(blocks(7, 2, -30, band=0.05))                            # loud but not speech-band: a fan, a door
    assert a.compute(9.0)["speech_fraction"][0] == 0.0
    a.feed(blocks(9, 1, -60))
    st = a.speech_stats(5.0, 10.0)
    # speaking time is the active blocks themselves; the short hold after them smooths the live fraction only
    assert st["speech_time_s"] == pytest.approx(2.0, abs=0.06) and st["voice_onset_latency_s"] == pytest.approx(0.0, abs=0.06)


def vblocks(T0, seconds, db, band=0.5, pitch=0.9):
    """Blocks as the current microphone worklet sends them: with a pitch-periodicity number."""
    return [b + (pitch,) for b in blocks(T0, seconds, db, band)]


def test_typing_and_chewing_are_not_voice_when_the_page_sends_pitch():
    """Found on real recordings: loud, speech-band but unpitched sounds were counted as the participant speaking."""
    a = AudioProcessor()
    a.feed(vblocks(0, 4, -60, pitch=0.1))
    a.feed(vblocks(4, 3, -30, band=0.6, pitch=0.3))                 # keyboard: loud, in the speech band, not periodic
    assert a.compute(7.0)["speech_fraction"][0] == 0.0 and a.speech_stats(0, 7.0)["speech_time_s"] == 0.0
    assert AudioProcessor.__init__ and a.compute(7.0)["audio_level"][0] == pytest.approx(-30, abs=0.1), "the level is still reported"
    legacy = AudioProcessor()                                       # the same sound without a pitch number: the old rule, kept as fallback
    legacy.feed(blocks(0, 4, -60)); legacy.feed(blocks(4, 3, -30, band=0.6))
    assert legacy.compute(7.0)["speech_fraction"][0] == 1.0
    a.feed(vblocks(7, 0.05, -30, pitch=0.95))                       # one stray periodic block is not a voice
    a.feed(vblocks(7.05, 1, -30, pitch=0.2))
    assert a.speech_stats(7.0, 8.05)["speech_time_s"] == 0.0


def test_a_word_keeps_its_consonants_and_a_long_answer_does_not_raise_its_own_floor():
    a = AudioProcessor()
    a.feed(vblocks(0, 4, -60, pitch=0.1))
    a.feed(vblocks(4.0, 0.1, -32, pitch=0.2))                       # "s": loud, unvoiced, just before the vowel
    a.feed(vblocks(4.1, 0.5, -28, pitch=0.9))                       # vowel
    a.feed(vblocks(4.6, 0.2, -34, pitch=0.25))                      # unvoiced stretch inside the word
    a.feed(vblocks(4.8, 0.4, -28, pitch=0.9))
    a.feed(vblocks(5.2, 1.0, -60, pitch=0.1))
    st = a.speech_stats(4.0, 6.2)
    assert st["voice_onset_latency_s"] == pytest.approx(0.0, abs=0.06), "the leading consonant belongs to the word"
    assert st["speech_time_s"] == pytest.approx(1.2, abs=0.06) and st["pause_count"] == 0
    a.feed(vblocks(6.2, 0.3, -30, band=0.25, pitch=0.9))            # a low-pitched vowel: little energy above 300 Hz, still voice
    assert a.speech_stats(6.2, 6.5)["speech_time_s"] == pytest.approx(0.3, abs=0.06)
    b = AudioProcessor()
    b.feed(vblocks(0, 3, -60, pitch=0.1))
    for k in range(40):                                             # 40 s of talking, alternating louder and quieter syllables
        b.feed(vblocks(3 + k, 0.5, -26, pitch=0.9)); b.feed(vblocks(3.5 + k, 0.5, -42, pitch=0.9))
    assert b.noise_floor == pytest.approx(-60, abs=1.0), "the floor is read from non-voice blocks"
    assert b.compute(43.0)["speech_fraction"][0] == 1.0


# ---- pulse: failures found on real recordings ------------------------------------------------------------------
def alternating(seconds=8.0, period=0.70, small=0.45, fs=100.0, dc=60000.0, amp=600.0):
    """Beats of alternating size. Such a window matches itself better two beats later than one beat later."""
    t = np.arange(int(seconds * fs)) / fs
    k = np.floor(t / period).astype(int)
    size = np.where(k % 2 == 0, 1.0, small)
    phase = (t % period) / period
    beat = np.exp(-((phase - 0.25) / 0.10) ** 2) + 0.3 * np.exp(-((phase - 0.55) / 0.12) ** 2)
    ir = np.round(dc + amp * size * beat + 3 * np.sin(2 * np.pi * 0.25 * t))
    z = np.zeros_like(t)
    return t, ir, z, z, z + 1.0


def test_alternating_beats_do_not_halve_the_reported_rate():
    t, ir, ax, ay, az = alternating()
    est = ppg.estimate_pulse(t, ir, ax, ay, az)
    assert est.bpm == pytest.approx(60 / 0.70, abs=2.0), est
    old = ppg.THRESHOLDS["octave_tolerance"]
    ppg.THRESHOLDS["octave_tolerance"] = -1.0                       # the estimator as it was: the same window gives half the rate
    try:
        before = ppg.estimate_pulse(t, ir, ax, ay, az)
    finally:
        ppg.THRESHOLDS["octave_tolerance"] = old
    assert before.bpm == pytest.approx(30 / 0.70, abs=2.0), "this signal reproduces the fault the check removes"


def test_a_signal_that_changes_size_abruptly_is_withheld():
    t, ir, ax, ay, az = synth(seconds=6.0, bpm=72.0)
    assert ppg.estimate_pulse(t, ir, ax, ay, az).bpm == pytest.approx(72, abs=1.5)
    shifted = ir.copy()
    late = t >= t[-1] - 1.5                                         # the finger shifts: the pulsatile part grows six-fold
    shifted[late] = np.round(ir[late].mean() + 6.0 * (ir[late] - ir[late].mean()))
    est = ppg.estimate_pulse(t, shifted, ax, ay, az)
    assert est.bpm is None and est.reasons == ("unstable_signal",) and est.components["stability"] is False


def test_audio_silence_clipping_and_staleness_are_reasons_not_numbers():
    a = AudioProcessor()
    assert a.compute(1.0)["audio_level"][2] == ("no_device",)
    a.feed(blocks(0, 2, None))
    assert a.compute(2.0)["audio_level"][:3] == (None, 0.0, ("audio_silent",))
    a.feed(blocks(2, 2, -3, peak=1.0))
    assert a.compute(4.0)["audio_level"][2] == ("audio_clipping",)
    assert a.compute(9.0)["audio_level"][2] == ("stale",)
    assert dbfs(0) == -120 and dbfs(1.0) == 0.0


def test_speech_metrics_from_word_timestamps_not_amplitude():
    words = [{"w": "The", "t0": 1.0, "t1": 1.2, "p": 0.9}, {"w": "um,", "t0": 1.3, "t1": 1.5, "p": 0.6},
             {"w": "path", "t0": 2.5, "t1": 2.9, "p": 0.95}, {"w": "around", "t0": 3.0, "t1": 3.4, "p": 0.9}]
    m = speech_metrics(words, prompt_onset_s=0.4)
    assert m["word_count"] == 4 and m["response_latency_s"] == 0.6 and m["pause_count"] == 1 and m["mean_pause_s"] == 1.0
    assert m["filler_count"] == 1 and m["speaking_rate_wpm"] == pytest.approx(100.0) and m["articulation_rate_wpm"] > 100
    assert speech_metrics([], 0.0)["speaking_rate_wpm"] is None


# ---- face ------------------------------------------------------------------------------------------------
def frames(T0, seconds, fps=15.0, count=1, eye=0.3, yaw=0.0, bright=120.0):
    return [FaceObs(T0 + i / fps, count, eye if count == 1 else None, 0.05 if count == 1 else None, yaw, 0.0, 0.0, bright)
            for i in range(int(seconds * fps))]


@pytest.mark.parametrize("kwargs,reason", [
    (dict(count=0), "no_face"), (dict(count=2), "multiple_faces"), (dict(bright=12.0), "low_light"),
    (dict(yaw=48.0), "pose_out_of_range"), (dict(fps=3.0), "low_rate")])
def test_face_gates_suppress_ambiguous_measurements(kwargs, reason):
    f = FaceProcessor()
    f.feed(frames(0, 3, **kwargs))
    out = f.compute(2.95)
    assert out["eye_opening"][0] is None and out["eye_opening"][2] == (reason,)
    assert out["mouth_opening"][0] is None


def test_face_ok_then_stale_and_service_failure():
    f = FaceProcessor()
    assert f.compute(1.0)["eye_opening"][2] == ("no_device",)
    f.feed(frames(0, 3))
    out = f.compute(2.95)
    assert out["eye_opening"][0] == pytest.approx(0.3) and out["head_yaw"][0] == 0.0
    assert f.compute(6.0)["eye_opening"][2] == ("stale",)
    f.service_ok = False
    assert f.compute(2.95)["eye_opening"][2] == ("face_service_unavailable",)


def test_blink_detection_counts_duration_and_rejects_long_closures():
    fps = 30.0
    t = np.arange(0, 12, 1 / fps)
    eye = np.full_like(t, 0.30)
    for onset, dur in [(2.0, 0.15), (5.0, 0.25), (8.0, 0.2)]:
        eye[(t >= onset) & (t < onset + dur)] = 0.05
    eye[(t >= 10.0) & (t < 11.2)] = 0.05                            # eyes closed for 1.2 s: not a blink
    found = detect_blinks(t, eye)
    assert [round(b[0], 1) for b in found] == [2.0, 5.0, 8.0]
    assert [round(b[1] / 50) * 50 for b in found] == [150, 250, 200]
    eye[(t >= 4.9) & (t < 5.4)] = np.nan                            # tracking lost around a closure: ambiguous
    assert len(detect_blinks(t, eye)) == 2


def test_blink_rate_needs_frame_rate_and_tracking():
    f = FaceProcessor()
    f.feed(frames(0, 11, fps=8.0))
    assert f.compute(10.9)["blink_rate"][2] == ("low_rate",)
    f = FaceProcessor()
    f.feed(frames(0, 11, fps=20.0))
    assert f.compute(10.9)["blink_rate"][0] == 0.0
    assert f.compute(4.0)["blink_rate"][2] == ("collecting",)


def test_single_face_landmarks_pose_on_a_sample_image():
    """v0.1's check_face.py, plus head pose. Uses Matplotlib's bundled sample photo; no camera."""
    mpl = pytest.importorskip("matplotlib")
    pytest.importorskip("mediapipe")
    from pathlib import Path
    from argus.conditioning.face import FaceMeshEngine
    jpeg = (Path(mpl.get_data_path()) / "sample_data" / "grace_hopper.jpg").read_bytes()
    eng = FaceMeshEngine()
    try:
        r = eng.process_jpeg(jpeg)
        assert r["count"] == 1 and 0.1 < r["eye"] < 0.6 and 0 <= r["mouth"] < 0.5
        assert abs(r["yaw"]) < 45 and abs(r["pitch"]) < 45 and 20 < r["brightness"] < 235
        assert 0.15 < r["brow"] < 0.5 and 0.35 < r["mouth_w"] < 0.9 and abs(r["gaze_h"]) < 0.25 and r["gate"] is None
        assert len(r["overlay"][0]["iris"]) == 2 and {"brow_a", "brow_b", "mouth_w", "jaw"} <= set(r["overlay"][0]["measures"])
        assert eng.process_jpeg(b"not a jpeg")["count"] == 0
    finally:
        eng.close()


def _sample_landmarks():
    """Real landmarks for the sample photo as plain points that a test can move."""
    mpl = pytest.importorskip("matplotlib")
    mp = pytest.importorskip("mediapipe")
    import cv2
    from pathlib import Path
    from types import SimpleNamespace
    img = cv2.imread(str(Path(mpl.get_data_path()) / "sample_data" / "grace_hopper.jpg"))
    h, w = img.shape[:2]
    mesh = mp.solutions.face_mesh.FaceMesh(max_num_faces=1, refine_landmarks=True)
    try:
        pts = mesh.process(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)).multi_face_landmarks[0].landmark
    finally:
        mesh.close()
    return [SimpleNamespace(x=p.x, y=p.y, z=p.z) for p in pts], w, h


def test_movement_measures_follow_the_landmarks_they_are_made_of():
    from argus.conditioning.face import movement
    pts, w, h = _sample_landmarks()
    base = movement(pts, w, h)
    assert 0.15 < base["brow"] < 0.5 and 0.35 < base["mouth_w"] < 0.9 and 0.05 < base["lip_h"] < 0.4 and 0.5 < base["jaw"] < 1.1
    assert abs(base["gaze_h"]) < 0.25 and abs(base["gaze_v"]) < 0.25 and base["face_px"] > 36

    def moved(changes):
        out = [type(p)(x=p.x, y=p.y, z=p.z) for p in pts]
        for i, (dx, dy) in changes.items():
            out[i].x += dx / w; out[i].y += dy / h
        return movement(out, w, h)
    same = lambda a, b, keys: all(a[k] == pytest.approx(b[k], abs=1e-4) for k in keys)
    px = base["face_px"]
    up = moved({105: (0, -0.05 * px), 334: (0, -0.05 * px)})                 # both brows 5% of the face scale higher
    assert up["brow"] > base["brow"] + 0.03 and same(up, base, ("mouth_w", "lip_h", "jaw", "gaze_h", "gaze_v"))
    wide = moved({61: (-0.04 * px, 0), 291: (0.04 * px, 0)})                 # lip corners apart
    assert wide["mouth_w"] > base["mouth_w"] + 0.06 and same(wide, base, ("brow", "lip_h", "jaw", "gaze_h"))
    drop = moved({152: (0, 0.08 * px)})                                      # chin down
    assert drop["jaw"] > base["jaw"] + 0.06 and same(drop, base, ("brow", "mouth_w", "lip_h", "gaze_h"))
    press = moved({0: (0, 0.03 * px), 17: (0, -0.03 * px)})                  # outer lip edges towards the lip line
    assert press["lip_h"] < base["lip_h"] - 0.03 and same(press, base, ("brow", "mouth_w", "jaw"))
    right = moved({468: (0.02 * px, 0), 473: (0.02 * px, 0)})                # both irises towards image right
    left = moved({468: (-0.02 * px, 0), 473: (-0.02 * px, 0)})
    assert right["gaze_h"] > base["gaze_h"] + 0.03 > left["gaze_h"] + 0.06 and same(right, base, ("brow", "mouth_w", "jaw"))
    down = moved({468: (0, 0.02 * px), 473: (0, 0.02 * px)})
    assert down["gaze_v"] > base["gaze_v"] + 0.03


def test_movement_ratios_ignore_distance_to_the_camera_and_a_rigid_head_turn():
    """Guaranteed by construction (3D distances over a 3D scale). How well it holds on a real turning head depends on
    the model's depth estimate and is not verified here."""
    import math as m
    from types import SimpleNamespace
    from argus.conditioning.face import movement
    pts, w, h = _sample_landmarks()
    base = movement(pts, w, h)
    keys = ("brow", "mouth_w", "lip_h", "jaw")
    far = [SimpleNamespace(x=0.5 + (p.x - 0.5) * 0.5, y=0.5 + (p.y - 0.5) * 0.5, z=p.z * 0.5) for p in pts]   # half the size
    got = movement(far, w, h)
    assert got["face_px"] == pytest.approx(base["face_px"] / 2, rel=0.01)
    assert all(got[k] == pytest.approx(base[k], abs=2e-3) for k in keys) and got["gaze_h"] == pytest.approx(base["gaze_h"], abs=2e-3)
    c, s = m.cos(m.radians(15)), m.sin(m.radians(15))                        # rotate the point cloud 15 degrees about the vertical axis
    turned = []
    for p in pts:
        X, Z = (p.x - 0.5) * w, p.z * w
        turned.append(SimpleNamespace(x=0.5 + (c * X + s * Z) / w, y=p.y, z=(-s * X + c * Z) / w))
    got = movement(turned, w, h)
    assert all(got[k] == pytest.approx(base[k], abs=2e-3) for k in keys)
    assert "gaze_h" not in movement(pts[:468], w, h), "no iris landmarks, no gaze value"


def test_movement_features_are_gated_like_every_other_camera_measure():
    def obs(T, **kw):
        d = dict(eye=0.3, mouth=0.05, yaw=0.0, pitch=0.0, roll=0.0, brightness=120.0, face_px=96.0, brow=0.29, mouth_w=0.58,
                 lip_h=0.19, jaw=0.76, gaze_h=0.0, gaze_v=-0.06); d.update(kw)
        return FaceObs(T, 1, **d)
    f = FaceProcessor(); f.feed([obs(i / 15) for i in range(45)])
    out = f.compute(2.95)
    assert out["brow_height"][0] == pytest.approx(0.29) and out["jaw_drop"][0] == pytest.approx(0.76) and out["gaze_v"][0] == pytest.approx(-0.06)
    assert out["head_motion"][0] == pytest.approx(0.0) and out["head_motion"][2] == ()
    f = FaceProcessor(); f.feed([obs(i / 15, yaw=6.0 * math.sin(i / 15 * 6.0)) for i in range(45)])            # head turning side to side
    assert 2.0 < f.compute(2.95)["head_motion"][0] < 8.0
    f = FaceProcessor(); f.feed([obs(i / 15, face_px=20.0) for i in range(45)])                                # face far away
    out = f.compute(2.95)
    assert out["brow_height"][2] == ("face_too_small",) and out["eye_opening"][2] == ("face_too_small",)
    f = FaceProcessor(); f.feed([obs(i / 15, gaze_h=None, gaze_v=None) for i in range(45)])                    # iris not tracked
    out = f.compute(2.95)
    assert out["gaze_h"][0] is None and out["gaze_h"][2] == ("occluded",) and out["brow_height"][0] is not None
    for kw, reason in ((dict(count=0), "no_face"), (dict(count=2), "multiple_faces"), (dict(bright=12.0), "low_light")):
        f = FaceProcessor(); f.feed(frames(0, 3, **kw))
        out = f.compute(2.95)
        assert all(out[k][0] is None and out[k][2] == (reason,) for k in ("brow_height", "mouth_width", "jaw_drop", "gaze_h", "head_motion"))


def test_head_angles_follow_a_turn_of_the_face_and_do_not_flip():
    """The earlier six-point fit jumped about 25 degrees between frames of a still face on real video."""
    import math as m
    from types import SimpleNamespace
    from argus.conditioning.face import head_pose
    pts, w, h = _sample_landmarks()
    base = head_pose(pts, w, h)

    def turned(deg, axis):
        c, s_ = m.cos(m.radians(deg)), m.sin(m.radians(deg))
        out = []
        for p in pts:
            X, Y, Z = (p.x - 0.5) * w, (p.y - 0.5) * h, p.z * w
            if axis == "yaw":
                X, Z = c * X - s_ * Z, s_ * X + c * Z              # nose (most negative z) moves towards image right for deg > 0
            else:
                Y, Z = c * Y + s_ * Z, -s_ * Y + c * Z             # nose moves up for deg > 0
            out.append(SimpleNamespace(x=0.5 + X / w, y=0.5 + Y / h, z=Z / w))
        return head_pose(out, w, h)
    for deg in (-25, -10, 10, 25):
        assert turned(deg, "yaw")["yaw"] - base["yaw"] == pytest.approx(deg, abs=1.5)
        assert turned(deg, "pitch")["pitch"] - base["pitch"] == pytest.approx(deg, abs=2.5)
    jitter = [head_pose([SimpleNamespace(x=p.x + dx, y=p.y, z=p.z) for p in pts], w, h)["yaw"] for dx in (0.0, 0.001, -0.001, 0.002)]
    assert max(jitter) - min(jitter) < 0.5, "a pixel of landmark shift must not move the answer by degrees"


def test_a_face_the_close_range_detector_doubts_is_gated_as_occluded():
    from argus.conditioning.face import gate_reason
    assert gate_reason(1, 0.3, 0.05, 0.0, 0.0, 120.0, 96.0, hidden=True) == "occluded"
    assert gate_reason(1, 0.3, 0.05, 0.0, 0.0, 120.0, 96.0, hidden=False) is None
    f = FaceProcessor(); f.feed([FaceObs(i / 15, 1, 0.3, 0.05, 0.0, 0.0, 0.0, 120.0, 96.0, 0.29, 0.58, 0.19, 0.76, 0.0, -0.06, hidden=True) for i in range(45)])
    out = f.compute(2.95)
    assert out["eye_opening"][0] is None and out["eye_opening"][2] == ("occluded",) and out["brow_height"][2] == ("occluded",)


def test_someone_in_the_background_suppresses_the_readings():
    """The mesh does not see small, distant faces; the long-range detector does (found on real video)."""
    mpl = pytest.importorskip("matplotlib")
    pytest.importorskip("mediapipe")
    import cv2
    from pathlib import Path
    from argus.conditioning.face import FaceMeshEngine
    img = cv2.imread(str(Path(mpl.get_data_path()) / "sample_data" / "grace_hopper.jpg"))
    img = cv2.resize(img, (300, int(img.shape[0] * 300 / img.shape[1])))
    canvas = np.full((img.shape[0], 640, 3), 128, np.uint8)
    canvas[:, :300] = img
    alone = cv2.imencode(".jpg", canvas)[1].tobytes()
    small = cv2.resize(img, None, fx=0.42, fy=0.42, interpolation=cv2.INTER_AREA)      # the same picture, far smaller, off to the side
    canvas[40:40 + small.shape[0], 480:480 + small.shape[1]] = small
    together = cv2.imencode(".jpg", canvas)[1].tobytes()
    engine = FaceMeshEngine()
    try:
        last = [engine.process_jpeg(alone) for _ in range(4)][-1]
        assert last["count"] == 1 and last["gate"] is None and last["background_faces"] == 0 and last["hidden"] is False
        assert all("background" not in f for f in last["overlay"])
        results = [engine.process_jpeg(together) for _ in range(6)]
    finally:
        engine.close()
    seen = [r for r in results if r["count"] >= 2]
    assert len(seen) >= 3, [r["count"] for r in results]
    r = seen[-1]
    assert r["gate"] == "multiple_faces" and r.get("eye") is None and r["background_faces"] >= 1
    assert any(f.get("background") for f in r["overlay"]) and all("contours" not in f for f in r["overlay"])


# ---- timebase --------------------------------------------------------------------------------------------
def test_clock_mapper_offset_jitter_drift_and_reset():
    rng = np.random.default_rng(2)
    m = ClockMapper()
    for i in range(6000):                                           # 60 s at 100 Hz, device clock 200 ppm fast
        dev = i * 0.01 * (1 + 200e-6)
        T, reset = m.map(dev, 500.0 + i * 0.01 + 0.002 + abs(rng.normal(0, 0.001)))
        assert not reset
    assert T == pytest.approx(500.0 + 59.99 + 0.002, abs=0.004)
    assert m.uncertainty_s < 0.003 and m.drift_ppm == pytest.approx(-200, abs=60) and m.segment == 0
    T, reset = m.map(0.05, 561.0)                                   # device rebooted: clock back near zero
    assert reset and m.segment == 1 and m.resets == 1 and T == pytest.approx(561.0)


def test_a_busy_computer_does_not_put_steps_into_sample_times():
    """Found by the simulated interview: on a loaded machine serial data arrives in bursts whose shortest
    delay changes from moment to moment. Sample spacing comes from the device clock; the offset only slews."""
    from argus.conditioning.ppg import THRESHOLDS
    rng = np.random.default_rng(5)
    m, times = ClockMapper(), []
    for i in range(6000):                                           # 60 s at 100 Hz
        dev = i * 0.01
        floor = 0.002 if (i // 700) % 2 == 0 else 0.009            # the best-case delay moves by 7 ms every 7 s
        burst = (9 - i % 10) * 0.01                                 # delivered ten samples at a time
        T, reset = m.map(dev, 300.0 + dev + floor + burst + abs(rng.normal(0, 0.002)))
        assert not reset
        times.append(T)
    dt = np.diff(times[500:])
    assert np.all(np.abs(dt - 0.01) <= 0.5 * THRESHOLDS["max_dt_dev"] * 0.01), "no step the pulse estimator would call a timing gap"
    assert abs(times[-1] - (300.0 + 59.99)) < 0.02, "and the mapping still follows the host clock"
    for i in range(6000, 6500):                                     # a lasting change larger than slewing should hide is applied at once,
        T, _ = m.map(i * 0.01, 300.0 + i * 0.01 + 0.2)              # when the window no longer holds any earlier arrival
    assert T == pytest.approx(300.0 + 64.99 + 0.2, abs=0.01)


def test_stream_stats_rate_jitter_staleness():
    s = StreamStats(100.0)
    for i in range(200):
        s.arrived(10 + i * 0.01 + (0.002 if i % 2 else 0.0))
    assert s.rate_hz == pytest.approx(100, rel=0.01) and 1.5 < s.jitter_ms < 2.5
    assert s.stale_s(13.0) == pytest.approx(1.008, abs=0.01) and s.public(13.0)["count"] == 200


def test_overlay_contours_come_from_the_same_landmarks_and_are_display_only():
    mpl = pytest.importorskip("matplotlib")
    pytest.importorskip("mediapipe")
    from pathlib import Path
    from argus.conditioning.face import CONTOURS, FaceMeshEngine, gate_reason
    jpeg = (Path(mpl.get_data_path()) / "sample_data" / "grace_hopper.jpg").read_bytes()
    eng = FaceMeshEngine()
    try:
        r = eng.process_jpeg(jpeg)
    finally:
        eng.close()
    assert r["gate"] is None and len(r["overlay"]) == 1
    face = r["overlay"][0]
    x0, y0, x1, y1 = face["box"]
    assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1 and set(face["contours"]) == set(CONTOURS)
    for name, c in face["contours"].items():
        assert len(c["pts"]) == len(CONTOURS[name][1]) and all(x0 - 0.01 <= x <= x1 + 0.01 and y0 - 0.01 <= y <= y1 + 0.01 for x, y in c["pts"]), name
    eye_y = sum(y for _, y in face["contours"]["eye_a"]["pts"]) / 16
    lips_y = sum(y for _, y in face["contours"]["lips_outer"]["pts"]) / 20
    brow_y = sum(y for _, y in face["contours"]["brow_a"]["pts"]) / 5
    assert brow_y < eye_y < lips_y, "contours are anatomically ordered top to bottom"
    (ax, ay), (bx, by) = face["measures"]["lid_a"]
    assert abs(ay - by) > 0.003 and abs(ax - bx) < 0.02, "the lid-gap measure is a short vertical segment"
    assert gate_reason(0, None, None, None, None, 120) == "no_face" and gate_reason(2, None, None, None, None, 120) == "multiple_faces"
    assert gate_reason(1, 0.3, 0.05, 2, 1, 10) == "low_light" and gate_reason(1, 0.3, 0.05, 45, 0, 120) == "pose_out_of_range"
    assert gate_reason(1, None, None, 0, 0, 120) == "occluded" and gate_reason(1, 0.3, 0.05, 5, 5, 120) is None
