# Checks against recorded real data

Run 2026-12-23/24 on Linux (2 CPU cores, no GPU), feature set `2026.12-c`. The scripts are in `validation/`; the
recordings are public, fetched by `validation/fetch_data.py`, and are **not** part of this repository.

**What this is and is not.** Recordings of real people were replayed through the same code the app runs: serial
frames into the bridge adapter, JPEG frames into the face model, 48 kHz audio into the page's own microphone
worklet. This shows how the processing behaves on real signals. It is **not** physical verification: no camera,
microphone or sensor was attached to this build, nothing ran on Windows, and none of it says anything about what a
change in a signal means.

**Read the numbers with this in mind.** Thresholds were adjusted on these same recordings and then scored on
them, so the "after" figures are optimistic. The sets are small. The blink and occlusion labels were made by the
developer assistant looking at frames, not by trained annotators. The faces are three light-skinned adults without
glasses or beards.

## Sources

| Used for | Source (GitHub repository) | What | Licence |
|---|---|---|---|
| Pulse, resting | `neuropsychology/NeuroKit` | 5 min, ECG + finger PPG, 100 Hz | MIT |
| Pulse, MAX30102 | `umayanga-i/Heart_pulse--MAX3010x` | 2 × 60 s raw red/IR counts from the same sensor ARGUS uses, 200 Hz | none stated: local use only |
| Pulse, other | `paulvangentcom/heartrate_analysis_python` | 2 PPG recordings | MIT |
| Pulse, ICU | `MIT-LCP/wfdb-python` sample data | one MIMIC PLETH segment | repository MIT; the record comes from PhysioNet's MIMIC waveform database, which has its own open licence |
| Pulse while running | `udacity/nd320-c4-wearable-data-project-starter` | TROIKA: 12 wrist recordings, 2 PPG + accelerometer + ECG, 125 Hz | none stated; dataset says free for research |
| Voice | `microsoft/MS-SNSD` | clean speech and 9 kinds of real noise (typing, munching, copy machine, neighbours talking, …), 16 kHz | MIT |
| Face | `intel-iot-devkit/sample-videos` | seated woman, seated man, two people, people walking past, classroom | CC BY 4.0 |
| Face | `opencv/opencv_extra` | a face covered by a book; a face moving from dark to light | repository Apache-2.0; the clips come from academic tracking benchmarks |

Not reachable from the build environment (blocked by its network policy), so not used: PhysioNet, Zenodo, UCI,
Hugging Face, Kaggle. Larger sets with reference labels (BIDMC, PPG-DaLiA, UBFC, WESAD, a labelled blink set) live
there and would be the next step.

## Pulse rate

Reference: ECG R-peaks (NeuroKit2) where an ECG exists; otherwise NeuroKit2's own PPG peak finder as a second
opinion. An estimate is scored against the reference rate over the same 5 s window.

| Recordings | Windows shown | Mean error | Within 5 bpm | Errors over 10 bpm |
|---|---|---|---|---|
| Resting, ECG reference (1) | 579 of 586 | 1.1 bpm | 99 % | **0** (was 4) |
| MAX30102 finger (2) | 216 of 225 | 0.8 bpm | 100 % | 0 |
| Other PPG (3) | 161 of 224 | 1.0 bpm | 97 % | 0 (was 4) |
| Running, wrist (24 channels) | 82 of 13 736 | 1.8 bpm | 94 % | 0 |

Found and fixed:

- **Half-rate readings.** When alternate beats differ in height, the autocorrelation peak at two beats can be
  taller than the peak at one. Four resting windows read about half the true rate with a quality of 0.79–0.93.
  The estimator now looks for a peak near one half and one third of the chosen period and prefers it; if that
  shorter peak is itself weak the window is withheld as `irregular`.
- **Disturbed stretches passing as clean.** A window whose one-second pieces differ more than five-fold in size
  is withheld as `unstable_signal` (clean data here stays under 3.6; disturbed stretches reach 7–100).
- **The motion gate is doing the work during movement.** With it switched off, the running recordings read 30–60
  bpm wrong. With it on, almost nothing is shown while running. ARGUS has no motion-tolerant pulse method; a
  moving hand means no pulse reading, by design.

## Face measurements

| Clip | Usable frames | Main reasons for the rest |
|---|---|---|
| Seated woman (135 s) | 81 % | head turned 15 %, no face 3 % |
| Seated man | 85 % | head turned 14 % |
| Two people | 0 % (correct) | more than one face 98 % |
| People walking past | 1.5 % | no face 57 %, more than one 26 %, cut off by the frame edge 16 % |
| Classroom | 0 % (correct) | no face 90 %, more than one 10 % |
| Face covered by a book | 62 % | covered 15 %, head turned 15 %, no face 8 % |
| Dark to light | 57 % | too dark 38 % |

Found and fixed:

- **Head angles flipped.** The six-point `solvePnP` pose jumped about 25° between frames on a still face (137
  jumps over 10° in one clip). Angles now come from the face mesh's own 3D axes: no jumps on the same clip.
- **A covered face kept producing numbers.** The mesh fills in landmarks it cannot see. A second, independent
  face detector now has to agree that the tracked face looks like a face; when it does not, the frame is
  `occluded`. In the hand-labelled covered stretches of the book clip, eye opening was shown in 64 % of estimates
  before and 23 % after; uncovered stretches were unaffected. **This is partial**: a quarter of the covered
  estimates still get through.
- **People in the background were missed.** The mesh only sees faces at conversational distance. A full-range
  detector now runs every third frame; anyone else it finds suppresses the readings (`multiple_faces`) and is
  boxed in the preview. Two-person clip: 91 % → 98 % flagged. Classroom: the mesh alone saw nobody.
- **Blinks.** One long eye closure was counted as two blinks and three quick ones were missed. The threshold was
  retuned (shut below 70 % of the open level, reopened above 80 %). Against labels from enlarged eye crops:
  9 of 9 found with none extra on one clip (was 6 of 9 with 2 extra); 4 of 4 with 3 extra on the other, all
  three where the labels themselves are unclear.
- **Head angle leaks into the face measures.** Tipping the head 10° changes jaw drop by 4–5 % and eye opening by
  up to 0.03–0.07 without the face doing anything. Other ways of normalising were no better, so the definitions
  stayed and a comparison made at a head angle more than 8° from the baseline's is marked "head angle differed
  from baseline" in the review and reports.

The face step now costs about 12–15 ms per frame on this machine (it was about 7) because of the two detectors.

## Voice activity

474 mixtures (141 min): 12 speech recordings alone, at 20/10/0 dB over each of 9 noises, as a quiet talker, and
the noises alone. Reference: WebRTC's voice detector on the clean speech. Scored per 50 ms block with a 0.25 s
collar.

| Condition | Speech found | Non-speech counted as voice | before the fix |
|---|---|---|---|
| Quiet room | 95 % | 1 % | — |
| Typing under speech (10 dB) | 95 % | 8 % | 74 % |
| Typing, nobody speaking | — | 8 % | 74 % |
| Munching, copy machine, nobody speaking | — | 0–3 % | 57–71 % |
| All noises, 20 dB / 10 dB / 0 dB | 95 % / 89 % / 55 % | 9–10 % | — |
| All noises, nobody speaking | — | 13 % | 34 % |

Found and fixed:

- **Typing and chewing counted as talking.** The page now also sends, per block, how periodic the sound is at
  voice pitch (75–400 Hz); a voice needs that, a keyboard mostly lacks it. Only that one number leaves the audio
  thread, as before no audio does.
- **Long answers lost their quiet words** because the room level was being learned from the speech itself. It is
  now learned from blocks that were not voice.
- **Speaking time was inflated** by the 0.2 s hold after each word. The hold still smooths the live trace; the
  per-prompt speaking time no longer includes it.

Still true: other people's voices count as voice (a neighbour talking: 67 %), about one block in twelve of typing
still gets through (seen again in the interview below), at 0 dB most speech is missed, and the count of pauses is
only right about 4 times in 10. Stricter settings were tried on the same set (a higher pitch threshold; 3 of the
last 5 or 6 blocks): each removed some typing and lost speech in about equal measure, so the rule was left as it
is. Voice activity is a level-and-pitch heuristic, not speech recognition.

## A simulated interview, end to end

`validation/sim_interview.py` drives the real app in Chromium for 2½ minutes: the seated-woman video as the
camera, a microphone track built from real speech, typing and a second speaker reading one question aloud, and
the resting pulse recording replayed through a pseudo-terminal at 100 Hz in real time. Fifteen prompts: baselines,
three spoken questions, a yes/no question, arithmetic, a memory cue with recognition and an item series, an effort
rating, recovery. The driver answers choices, adds a note, holds the "I am speaking" key while the second speaker
reads, pauses and resumes once, saves to history and exports all four report formats.
`validation/check_interview.py` then compares the saved session with what was actually played.

Twelve runs were made in all. In the last one: pulse in the eight prompts long enough for it differed from the
ECG by 1.1 bpm on average (largest 2.9; 0.9–1.1 across runs); the typing-only prompt showed 0.9 s of voice in 8.8 s
of typing (0.0 s in the runs before it: the known typing leak); the stretch the "operator" read aloud (3.0 s
played, 3.5 s marked) was left out of the participant's speaking time; answers carried over into the next prompt
were reported as "already speaking" instead of an onset of 0.0 s; the note, the pause, all answers and all four
exports were present; camera delivery stayed at 15 frames/s.

What the interview exposed, and what was done:

| Found | Done |
|---|---|
| Pulse dropped out for seconds at a time with `timing_gap` although no sample was lost. On a busy machine the shortest serial delay keeps changing; the clock mapping followed it in steps, and each step looked like a gap. | The mapping now slews (at most 2 ms per second) and keeps the device's own sample spacing. Test: `test_a_busy_computer_does_not_put_steps_into_sample_times` |
| An operator who asks questions aloud is counted as the participant. | New **Hold while you speak (V)** control: the marked stretch is withheld from the live sound readings and left out of the prompt's speaking time, with "first sound after the operator stopped" reported. It marks time; it does not recognise voices. |
| A participant still talking when the next prompt appears got a voice onset of 0.0 s. | Reported as "already speaking when the prompt appeared"; no onset is given. |
| The PDF/HTML reports and the CSV left out speaking time, first sound, gaps, blink counts and pauses; notes had no time. | New report section "Voice activity, blinks and pauses per prompt"; notes carry their time and prompt; the CSV has rows for these values. |
| Prompts under 4.5 s can never yield a pulse rate, and nothing said so until the review. | The session builder's check and the consent page list the prompts that are too short and for which measurement. |
| In three of the first eight runs the camera fell from 15 to about 7 frames/s part-way through. Counters inside the page showed why: the browser's `canvas.toBlob` JPEG encoding waits for the main thread to be idle, and once the live view was busy drawing, each encode took 60–100 ms instead of 3. A separate probe confirmed it: with the main thread saturated, encoding on the page took about 1 s per frame; in a worker, 21 ms. | Frames are now encoded in a worker thread (`ui/public/frame-encoder.js`), with the old path as fallback and a 2 s watchdog. Four further full runs: 15.1–15.2 frames/s throughout, encode ≤ 7 ms. Shown in headless Chromium only; WebView2 and Edge are untested. |
| The page shipped an old microphone worklet until the UI was rebuilt. | Rebuilt; the release checklist now compares the built worklet with its source. |

Not resolved: a typing burst next to speech was counted as voice for about a second, and typing alone leaked
0.9 s in one run. After a pause, pulse needs five seconds to refill its window, so a prompt paused near its end
loses its pulse value. The live view's own drawing cost on a slow laptop has not been measured; the camera path no
longer depends on it, the traces still do.

## Running it again

```
python validation/fetch_data.py                      # public recordings -> validation/data (not committed)
<ref env>/python validation/ref_pulse.py             # references: needs neurokit2, scipy
python validation/run_pulse.py
python validation/run_face.py
<ref env>/python validation/ref_audio.py             # needs webrtcvad, scipy (writes 1.6 GB of working files)
node validation/run_worklet.mjs ui/public/level-worklet.js validation/work/audio/items validation/work/audio/blocks
python validation/run_audio.py
<ref env>/python validation/sim_assets.py            # camera and microphone files for the interview
python validation/sim_interview.py && python validation/check_interview.py     # Linux/macOS, Chromium
```

Results are written to `validation/results/*.json`. The reference environment is separate from the product's so
that no checking library becomes a dependency of ARGUS.
