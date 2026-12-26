# Measurements, quality gates and thresholds

Every threshold here is an engineering default. **None has been validated against a reference instrument or on a
physical sensor.** All features are emitted on one 0.5 s grid. Feature set version: `2026.12-b`.

## Measurements shown

| Measurement | Unit | Window | Method | Unavailable when |
|---|---|---|---|---|
| Pulse rate | bpm | 5 s | IR, 1 s moving-mean detrend, normalised autocorrelation, first peak ≥ 0.6 and ≥ 90 % of the best, then an octave check (a peak near ½ or ⅓ of that period, at least half as tall, is preferred), parabolic refinement | window not full; sample timing off by > 30 %; DC < 100 counts or a sample < 2 (contact); a sample at 262143 (clipping); hand motion above the limit; pulsatile part too small; one-second pieces of the window differ more than 5-fold in size (`unstable_signal`); no clear peak, or the shorter period found by the octave check is itself weak (`irregular`) |
| Hand motion | g | 1 s | accelerometer RMS about the window mean | fewer than 10 samples |
| Eye opening | ratio | 1 s | FaceMesh (attention model) lid gap ÷ eye width, mean of both eyes (v0.1 definition; the model changed in feature set 2026.12-b, so values are not comparable with v0.1 or earlier 0.2 sessions) | fewer than 5 frames/s; < 60 % of frames pass: exactly one face, brightness 40–225, outer-eye-corner distance ≥ 36 px in the processed frame, |yaw| ≤ 30°, |pitch| ≤ 25°, landmarks present |
| Mouth opening | ratio | 1 s | inner-lip gap ÷ mouth width. Geometry only | as eye opening |
| Head yaw / pitch | deg | 1 s | from the face mesh's own 3D axes: x from outer eye corner to outer eye corner, down from forehead to chin, forward = x × down. Yaw + = turned towards image right, pitch + = tipped up. (Replaced `solvePnP` on six points, which flipped by about 25° on still faces in recorded video) | as above (still reported when pose is the only failed gate) |
| Blink rate | /min | 10 s | a closure starts below 70 % of the 75th-percentile opening and ends above 80 % of it, lasting 60–500 ms, bounded by open frames (retuned on recorded video: 55 % missed quick blinks and split long ones) | < 10 frames/s; < 80 % of frames usable; window not full |
| Sound level | dBFS | 1 s | mean of 50 ms block RMS levels | < 0.5 s of blocks; all blocks digital silence; > 20 % of blocks clipped |
| Voice activity | ratio | 1 s | a 50 ms block is voice when it is > room level + 10 dB and > −60 dBFS, ≥ 20 % of its energy is in 300–3400 Hz, and voice pitch is present: 2 of the last 4 blocks have a pitch periodicity ≥ 0.6 (normalised autocorrelation over 75–400 Hz, computed in the audio thread). A confirmed voice carries loud blocks for 0.3 s past its last pitched block and takes in the two loud blocks before it (opening consonant). The room level is the 10th percentile of non-voice blocks over 30 s. Without the pitch number (simulator, v0.1 imports) the older rule applies: level and ≥ 35 % in-band. A 200 ms hold smooths the live value only | as sound level; also withheld over a stretch the operator marked as their own voice (`operator_speaking`) |

### Facial movement

These say that part of the face moved, relative to the person's own baseline. They do not say why. ARGUS attaches no
expression or feeling to them, in the app, the reports or the files, and `fusion.define_target` refuses any target
named after one. All use the same gates as eye opening. Distances are taken between FaceMesh landmarks in 3D (the
model's depth is on the image-width scale) and divided by the distance between the outer eye corners, so they do not
change with distance to the camera.

| Measurement | Unit | Window | Method (landmark numbers) | Notes |
|---|---|---|---|---|
| Brow height | ratio | 1 s | brow midpoint (105, 334) to the midpoint of the eye corners below it (33/133, 362/263), mean of both sides | rises when the brows are raised, falls when they are lowered |
| Mouth width | ratio | 1 s | lip corner to lip corner (61–291) | changes with speech as well as with the lip corners |
| Visible lip height | ratio | 1 s | upper lip outer to inner edge (0–13) plus lower lip inner to outer edge (14–17) | falls when the lips are pressed together or drawn in |
| Jaw drop | ratio | 1 s | nose base to chin (2–152) | rises when the jaw opens; also moves with speech |
| Gaze, horizontal | ratio | 1 s | iris centre (468, 473) projected on the line between the eye corners, minus 0.5, mean of both eyes | 0 = centred, + = towards the right of the unmirrored camera image. Position of the iris in the eye opening, **not** a point of regard: nothing says what the person looked at |
| Gaze, vertical | ratio | 1 s | iris centre offset from the eye-corner line ÷ eye width, mean of both eyes | + = down. Lids move with the eye, so this is coarse |
| Head movement | deg | 1 s | combined spread (SD) of head yaw, pitch and roll within the window, ≥ 5 posed frames | how much the head moved, not where it pointed |

Measured on the sample portrait played through the scripted camera (a still picture, 15 frames/s): prompt-to-prompt
changes stayed within ±0.005 for the six ratios, and head movement read about 1.3–1.6° although nothing moved. That
floor is jitter in the six-landmark pose estimate; treat head-movement changes of about a degree as noise.

What is guaranteed by construction and tested: each measure follows the landmarks it is made of and no other; the
ratios do not change when the face is half the size; a rigid 15° turn of the landmark cloud leaves the four distance
ratios unchanged. **Not verified:** how well that holds on a real turning head (it depends on the model's depth
estimate), behaviour with glasses, facial hair or masks, and agreement with any reference coding of facial movement.

Per prompt, also reported: blink count (withheld if eye tracking covered < 80 % of the prompt), speaking time, pause
count and first-sound latency from voice activity. These are not word-level measures.

Signal quality (0–1): pulse = autocorrelation at the chosen lag when every gate passes, else 0; camera = share of
frames passing every gate; audio = covered share × (1 − clipped share).

### What the camera checks before any face number is shown

One face, large enough (≥ 36 px between the outer eye corners), bright enough, facing the camera (|yaw| and
|pitch| within range), at ≥ 5 frames/s. Two further checks were added after tests on recorded video:

- **Covered face** (`occluded`): the mesh draws landmarks it cannot see, so a separate short-range face detector
  has to score the tracked face ≥ 0.8; a lower score, held for three frames, withholds the frame.
- **Someone else in view** (`multiple_faces`): a full-range detector runs every third frame; a face it finds that
  is not the tracked one counts as a second person, is boxed in the preview and suppresses the readings.

**Head angle caution.** Tipping or turning the head changes the face ratios on its own (measured on recorded
video: about 4–5 % of jaw drop and up to 0.03–0.07 of eye opening per 10° of pitch). When a prompt's median yaw or
pitch is more than 8° from the baseline's, its eye, mouth and movement comparisons are marked
`head_angle_changed`, shown as Limited, and the sentence in "What changed" says so.

### Per-prompt voice summary

Speaking time, first sound, gaps and their mean length come from the voice blocks inside the prompt, without the
200 ms hold. Pauses of the session and stretches the operator marked with **Hold while you speak** are cut out
first. If voice was already going 0.15 s before the prompt appeared, no onset is given
(`voice_at_prompt_start`). When the operator spoke before the participant's first sound,
`latency_after_operator_s` counts from the end of the marked stretch. None of this recognises words or speakers.

## Gated measurements (not shown)

| Measurement | Why it is off | What would turn it on |
|---|---|---|
| PRV: SDNN, RMSSD, pNN50 | Beat timing has only been checked on synthetic pulses (median error < 4 ms) | Beat detection, artifact correction and window length each validated against a reference on real hardware |
| SpO₂ | No calibration curve, no reference verification | Red + IR acquisition confirmed on the board, an empirically fitted calibration, comparison with a reference oximeter |
| Speaking rate, word-level pauses, fillers | No local speech model; audio samples do not reach the service | A local engine, a separate consent, and a sample path. The metric functions already exist and are tested |

PPG-derived interval metrics are pulse rate variability. No equivalence with ECG-derived HRV is claimed.

## Timing

- Camera frames are stamped with the page clock at capture (and encoded to JPEG in a worker thread, so a busy page does not slow them); audio blocks with the audio clock inside the audio
  thread; bridge samples with the device's own microsecond clock. Each stream is mapped onto the session's monotonic
  clock by a minimum-delay filter, which also reports jitter and drift. Arrival time is kept separately.
  Once the filter's window has filled, the offset it applies moves by at most 2 ms per second, so the spacing
  between samples stays the device's own; a lasting change of more than 50 ms is applied at once. (Following the
  shortest delay in steps produced false `timing_gap`s on a loaded machine.)
- A grid point is computed 0.25 s after its time so that late or bursty live data can arrive first (it is computed
  immediately at the end of a baseline and at session end). Displayed values therefore lag by about a quarter second.
- A device's status only changes to “limited” when most of the last two seconds were unusable, so one late window
  does not flicker the display. Every individual sample still records its own reason.

## Attribution, baselines and comparisons

- **Attribution.** An estimate counts for a prompt when its window ends inside the prompt's active time and at least
  half the window lies inside it. Paused time is excluded. Expected estimates per prompt = ⌊(active − window/2) ÷ 0.5⌋.
- **Event value.** Mean of usable estimates, reported when coverage ≥ 50 % and at least 4 estimates qualify.
- **Baseline.** Usable when: the block ran at least half its scheduled time; ≥ 5 estimates and ≥ min(20 s, half the
  attainable time) of valid signal; coverage ≥ 50 %; robust spread (1.4826 × MAD) within the feature limit (pulse 12 bpm,
  eye 0.12, mouth 0.25, sound 15 dB). Otherwise the baseline is “insufficient” with the reasons and top rejection causes.
- **Retry / extend.** A retry replaces the baseline for the chosen inputs only; an extension pools both blocks. Other
  inputs keep their original baseline and reference times.
- **Change.** Event mean − baseline mean, in original units, against both quiet rest and neutral speech. The prompt's
  own reference (speech for spoken prompts) is the primary one.
- **Standardized change.** (event median − baseline median) ÷ robust spread, only when the baseline has ≥ 20
  estimates and a non-zero spread; otherwise null with `scale_unstable`.
- **Recovery drift.** Flagged when |change from quiet rest| exceeds max(feature limit, 2 × baseline spread); limits:
  pulse 6 bpm, eye 0.05, mouth 0.05, sound 6 dB. The baseline is never altered.
- **States.** Ready (value, baseline, coverage ≥ 80 %), Limited (coverage 50–80 %), Recalibrate (value but no baseline,
  or drift), Unavailable.
