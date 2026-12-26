# ARGUS development checklist

Maintained against `ARGUS-Master-Prompt.md`, section by section. Last updated 2026-12-24, version 0.2.0, feature set 2026.12-c.

**Status labels**

| Label | Meaning |
|---|---|
| **Fixture-tested** | Implemented and covered by an automated test using deterministic clocks, generated or recorded inputs |
| **Browser-tested** | Implemented and exercised end to end in Chromium against the real service (fake camera/microphone where devices are involved) |
| **Recorded-data tested** | Also replayed on public recordings of real people through the production code and scored against an independent reference (`docs/VALIDATION-RECORDED-DATA.md`). Small sets, thresholds tuned on the same data, run by hand. **Still not a device check** |
| **Simulated** | Works, and has only ever run on simulated input |
| **Implemented** | Code exists and is used, but has no automated test of its own |
| **Written, not run** | Code or script exists but could not be executed in the build environment (Linux, no Windows, no hardware) |
| **Planned** | Not implemented |
| **Blocked** | Cannot be completed without the named dependency |
| **Device-verified** | Checked on a physical device. **Nothing in this release has this status.** |

Evidence: 143 service tests + 8 browser tests, two of which run the real face model on a scripted camera video (`service/tests`, 151 passing on Linux, Python 3.12), 7 UI unit tests, UI type-check and build,
v0.1's own three checks run unmodified, a frozen-service smoke test (Linux), the measurements in `PERFORMANCE.md` and `PPG-FILTER-COMPARISON.md`, the recorded-data checks in
`VALIDATION-RECORDED-DATA.md`, and a simulated 2½-minute interview driven through the real app in Chromium (twelve runs).
Nothing here was run on Windows or with a real camera, microphone or sensor.

## 1. Product outcome and boundaries

| Requirement | Status | Evidence / note |
|---|---|---|
| What happened, when, and the explicit answer | Fixture-tested | Event log with actual start/end/pauses/status; `task_results` section. `test_engine.py`, `test_acceptance.py` |
| Change against the appropriate personal baseline | Fixture-tested | Signed change per event against quiet rest and neutral speech; `test_signed_change_60_against_70…`, `test_speaking_is_compared…` |
| Which measurements are trustworthy, and why not | Fixture-tested | Every sample and event carries a quality value and a reason code; 46 reason codes in `reasons.py` |
| Replay and export without identifiable recordings | Fixture-tested | Only derived values are stored; no code path writes audio or video. Browser test asserts the document holds no media |
| Physiology, task demand, self-report, performance, recognition kept distinct | Fixture-tested | `task_results[].outcome_kind`; measurements never contain answers (`test_results_are_deterministic…`) |
| No truth score, suspicion ranking, accusation or recommendation | Fixture-tested | No such output exists. `fusion.define_target` refuses those targets; registry is empty (`test_fusion…`) |
| Boundaries stated in dashboard, reports, APIs, exports | Browser-tested | Home, consent, Explain drawer, PDF footer, `limitations` in JSON, `/api/state` |

## 2. Starting point

| Requirement | Status | Evidence / note |
|---|---|---|
| Inspect and preserve v0.1 | Fixture-tested | `legacy/v0.1/` is the zip, byte for byte. `check_face.py` and `check.py` (3 stages) passed unmodified before any change |
| Preserve demo, launcher, exports through migration | Fixture-tested | ~35 s hardware-free demo; `Start-Argus.cmd` kept at the root (new content; original in `legacy/`); v0.1 JSON import and v0.1-column CSV export tested against a real v0.1 export |
| Evidence-labelled feature checklist | Done | This file |
| No wholesale rewrite that breaks the old app | Done | v0.1 still runs on its own from `legacy/v0.1` |

## 3. User experience

| Requirement | Status | Evidence / note |
|---|---|---|
| Navy/graphite instrument panel, ARGUS mark, stable trace colours | Browser-tested | Screenshots reviewed at 1366 × 768; colours are v0.1's (`store.ts COLORS`) |
| Text and icons alongside colour | Implemented | `StatusPill`, state chips, banners all carry a word and a symbol |
| Keyboard operation | Browser-tested | Real buttons/inputs throughout, visible focus ring; number keys answer prompts and are ignored while typing a note (asserted). **Not tested with a screen reader** |
| Reduced motion, high contrast, scaling | Browser-tested | Settings toggle root classes and font size; no sideways scroll at 150 % |
| 1366 × 768, controls visible without scrolling | Browser-tested | Bounding boxes of prompt, countdown, Pause/Skip/End, Withdraw and traces asserted inside the viewport |
| No fake readings, dead buttons or fake devices | Implemented | Unavailable values render as “—” with a reason; simulated inputs are labelled on every screen |
| Home | Browser-tested | Demo, live setup, builder, import, history |
| Consent and devices | Browser-tested | Configuration only before consent (no `getUserMedia` call asserted); framing preview with the tracker's landmark overlay, level meter, port list, diagnostics, retry, continue with available |
| Session builder | Browser-tested | Create, duplicate, reorder, edit, validate, preview, import, export; duration, inputs, branching. Hostile template rejected in the UI test |
| Live console | Browser-tested | Prompt + countdown beside traces, device state, values, units, signed change, quality, reasons, markers, elapsed; pause, resume, skip, annotate, end; one-action Withdraw & clear |
| Participant view | Browser-tested | Prompt, timer, withdraw; no traces. Withdrawing there stops the operator window too |
| Review and replay | Browser-tested | Event selection zooms every chart to one window; scrub, play, speed, channel toggles, Explain drawer, quiet/speech comparison, gaps preserved, tasks in their own section |
| History and settings | Browser-tested | Search, compatible-only comparison with reasons, delete, retention, diagnostics, accessibility, export preference |
| Local model management | Implemented (status only) | Shows what is installed. No install/remove UI |

## 4. Architecture

| Requirement | Status | Evidence / note |
|---|---|---|
| Offline-capable local service | Fixture-tested | Session runs with outbound sockets blocked (`test_no_outbound_network…`) |
| Runs on Windows | **Blocked: needs a Windows machine** | Developed and tested on Linux only |
| Browser mode without the desktop shell | Browser-tested | `python -m argus` serves the built UI |
| React + TypeScript UI | Browser-tested | `ui/`, strict type-check clean |
| Python FastAPI + WebSocket service | Fixture-tested | `service/argus/api.py`, `test_api.py` |
| Tauri desktop shell | **Written, not run** | `desktop/src-tauri`. Could not be compiled here (no Windows target, no WebView). Camera/microphone permission in WebView2 is unverified |
| ESP32 C++ firmware | **Written, not run** on a board | Line encoder compiled for the host and checked against the Python parser (`test_firmware_frames.py`). Never compiled for ESP32 or flashed |
| One owner per device | Implemented | Window owns camera and microphone; service owns the serial port |
| Python-side camera/microphone adapter (fallback) | Planned | Only needed if WebView2 capture proves unusable |
| Algorithms independent of UI, typed, versioned, pinned | Fixture-tested | `conditioning/`, `review.py`; `requirements.txt` pinned; schema and feature-set versions in every document |
| CPU-only operation, graceful degradation | Simulated | Measured in `PERFORMANCE.md`; stale frames are dropped, not queued. Not measured on a slow laptop |
| One explicit state machine incl. paused, degraded, failed, withdrawn | Fixture-tested | `session.py TRANSITIONS`; “degraded” is a condition on capture states (see `ARCHITECTURE.md`). `failed` is entered after three consecutive processing faults: capture stops and what was collected stays reviewable (`engine.fail` is tested; the fault counter in the service loop is not) |
| Withdrawal beats pending requests, queued frames, exports, reconnects | Fixture-tested + browser-tested | Acceptance test 2; `test_withdraw_during_initialization…` (5 stages); API test for export after withdraw |
| Never resume capture silently | Fixture-tested + browser-tested | Lost channel and hidden window both require an explicit action |

## 5. Processing stages

### Stage 1 — Synchronized capture

| Requirement | Status | Evidence / note |
|---|---|---|
| Adapter contract (discover/configure/start/health/stop/cleanup) | Fixture-tested | `adapters/base.py` |
| Camera adapter | Browser-tested (scripted camera video) | Window capture → JPEG → local FaceMesh. `test_browser_face.py` plays a video of a real face through Chromium's camera: tracked, lost, doubled, darkened. Still not a person at a webcam |
| Face tracking shown to the operator | Browser-tested | Landmark contours and the lid/lip measures drawn over the preview in device check and live console. Display only: never stored, cleared on withdrawal, absent from every report (asserted) |
| Microphone adapter | Browser-tested (fake microphone) | AudioWorklet level blocks; raw audio never leaves the page |
| PPG + IMU adapter | Fixture-tested | pyserial adapter on a real pseudo-terminal; never on a real board |
| Simulator adapter | Fixture-tested | Raw-level synthetic inputs through the real pipeline; five scenarios |
| Replay | Fixture-tested | Derived measurements only; never opens a device, never alters the original |
| Demo / replay / live isolation | Fixture-tested | `test_simulated_and_live_inputs_cannot_mix`, `test_a_missing_live_channel_stays_empty…` |
| Monotonic timebase; device time, arrival time, sequence, rate, mapping, uncertainty | Fixture-tested | `timebase.py`; `ClockMapper` offset/jitter/drift test. The mapping now slews instead of stepping: the simulated interview showed false `timing_gap`s on a loaded machine (`test_a_busy_computer_does_not_put_steps_into_sample_times`) |
| Jitter, drift, loss, queue depth, staleness, reconnects measured; gaps marked; timebase segmented on reset | Fixture-tested | `StreamStats`, serial loss/reset test, stale test. Drift is measured, not corrected beyond the running offset |
| Bounded buffers, backpressure, stale preview frames dropped | Fixture-tested / implemented | Bounded deques with drop counters; face worker keeps one queued frame; the page skips frames when the socket is backed up |
| Source interval per estimate; windows spanning prompts flagged and excluded | Fixture-tested | Attribution rule in `review.attribute`; `test_coverage_denominators…` |
| 30 fps camera, 48 kHz microphone, negotiated rates reported | Implemented | Requested as ideals; actual track settings and context rate are recorded. Analysis frames are sent at about 15 fps; effective rate is reported separately. Higher camera rates: planned |
| MAX30102 100 Hz + MPU6050 100 Hz | **Written, not run** | Firmware configuration in `HARDWARE.md`; board, wiring and library call sequence unverified |
| Contec CMS50EA adapter | Planned | Raw access, timing and permissions must be verified on a device first |
| v0.1 serial contract preserved (5 fields, nothing inferred) | Fixture-tested | `test_v01_contract…` uses the README example line |
| Versioned protocol with sequence, time, red, IR, accel, gyro, flags, integrity | Fixture-tested | `SERIAL-PROTOCOL.md`; round-trip, CRC, wrap, overflow, reset, malformed and truncated packets |
| Firmware project, board profile, parts list, wiring, build/flash steps | **Written, not run** | `firmware/argus-bridge`, `HARDWARE.md` |
| Host parser, synthetic sender, captured-format fixtures | Fixture-tested | `serial_protocol.py`, `tools/synthetic_bridge.py`, `samples/bridge-*.txt` (synthetic) |
| Flashing is a separate explicit action | Done | Nothing in the app or scripts flashes |

### Stage 2 — Conditioning and features

| Requirement | Status | Evidence / note |
|---|---|---|
| Pulse: validity, clipping, contact, flatline, motion, periodicity, timing | Fixture-tested | `ppg.estimate_pulse`; thresholds are v0.1's, unvalidated on a sensor |
| Simple pulse estimator | Fixture-tested | 52–140 bpm synthetic within 0.4 bpm |
| NLMS, wavelet, Kalman compared independently with the baseline | Simulated | `PPG-FILTER-COMPARISON.md`. None beat the simple gated estimator; none enabled |
| SQI, thresholds, reasons, coverage documented | Done | `ALGORITHMS.md` |
| PRV (SDNN, RMSSD, pNN50) | Fixture-tested functions, **disabled** | Blocked on beat-timing validation against a reference on hardware |
| ECG-HRV equivalence | Not claimed | — |
| SpO₂ | **Disabled** | Shows what is missing: calibration and reference verification. Red is parsed but unused |
| Camera: single-face tracking, eye and mouth opening, head pose, coverage | Recorded-data tested | Sample-image test; gates for light, pose, rate, face count, face size, covered face, background person. Seven real clips: 81–85 % usable on seated faces; head pose no longer flips; covered-face check is **partial** (23 % of covered estimates still shown) |
| Blink count and duration | Recorded-data tested (small) | Synthetic eye traces; gated on frame rate and tracking. Retuned on real video: 13 of 13 hand-labelled blinks found, 3 extra where the labels are unclear. Labels made by the assistant from eye crops |
| Facial movement: brow height, mouth width, visible lip height, jaw drop, iris position (horizontal, vertical), head movement | Fixture-tested + browser-tested | Added at your request in place of emotion analysis. Distances between landmarks with baseline, gates and reasons like every other measure; shown in device check, live console, review, CSV, JSON, HTML and PDF. **Not verified on a real moving face, with glasses, or against any reference** |
| No emotion or expression label anywhere | Fixture-tested + browser-tested | A test scans feature definitions, the session document, HTML and PDF for such words; `fusion.define_target` refuses such a target |
| Face too small to measure | Fixture-tested | New gate and reason: eyes under 36 px apart in the processed frame |
| Zero or multiple faces suppressed; no identification | Fixture-tested | `test_face_gates…`; no recognition code exists |
| Occlusion gate | Partly | Missing landmarks are caught; there is no dedicated occlusion detector |
| Calibrated gaze, OpenFace action units, CNN-LSTM | Planned (optional) | Not started; licensing and validation come first. The iris-position measure above is uncalibrated and is not a point of regard |
| Audio: dBFS, noise floor, clipping, quiet intervals | Fixture-tested | `audio.py` |
| Voice activity detection | Recorded-data tested | Level + band + voice-pitch periodicity. 474 real mixtures: 95 % of speech found in a quiet room with 1 % false alarms; typing alone 8 % (was 74 %). Other people's voices still count; pause counts are coarse |
| Local transcription (Whisper), speaking rate, pauses, latency, fillers | **Planned / blocked on a local model** | Metric functions are fixture-tested from word timestamps. No engine is wired in, and audio samples are not streamed to the service. Opt-in exists and is disabled with the reason shown |
| Prompt playback excluded from participant speech | Not applicable | Prompts are visual only |
| No words-per-minute from amplitude | Done | Speaking rate is unavailable without transcription |
| Audio features usable without transcription | Fixture-tested | `test_no_outbound_network_and_missing_speech_model…` |

### Stage 3 — Personal calibration

| Requirement | Status | Evidence / note |
|---|---|---|
| 60 s quiet rest + separate neutral read-aloud | Fixture-tested | Standard template |
| Valid seconds, coverage, rejection reasons per feature | Fixture-tested | Baseline entries; shown in review and reports |
| Feature-specific requirements (time, samples, stability, coverage) | Fixture-tested | `FeatureSpec.base_*`, `BaselineManager.compute` |
| Extend, retry weak channels, or continue marked unavailable | Fixture-tested + browser-tested | Acceptance test 1; `test_extend_pools_and_continue…` |
| Successful channels preserved on retry with their reference times | Fixture-tested | Acceptance test 1 asserts the audio entry is unchanged |
| Signed differences in original units (60 vs 70 → −10 bpm) | Fixture-tested | Engine, CSV and UI formatter tests |
| Silence vs quiet rest, speech vs speaking reference | Fixture-tested | `comparison_baseline` per step; both comparisons are kept |
| Robust standardized change only when scale is stable | Fixture-tested | `z` is null with `scale_unstable` otherwise |
| Zero baselines, missing values, near-zero variation | Fixture-tested | `test_zero_and_constant_baselines…` |
| Null plus a reason for unavailable values | Fixture-tested | Throughout |
| Baseline never moves during a task; recovery drift flagged | Fixture-tested | `drift` flag, state `Recalibrate`; baseline value unchanged |

### Stage 4 — Guided sessions

| Requirement | Status | Evidence / note |
|---|---|---|
| Data-driven steps (ID, type, prompt, duration, options, answer rules, baseline, markers, transitions) | Fixture-tested | `protocol.py` |
| Actual presentation, response, timeout, skip, pause, resume times logged | Fixture-tested | Event records |
| Seeds and displayed order stored | Fixture-tested | `session.template.seed`, `options_displayed`, `target_position` |
| Strict schema; scripts, unsafe paths, unbounded loops rejected | Fixture-tested | 21 rejection cases |
| ~35 s demo; standard 60/15/5/15/15/20 | Fixture-tested | `test_builtins_match_the_brief` |
| Adjustable durations, neutral questions, second task, timed challenge, effort rating | Fixture-tested / browser-tested | Builder and step types |
| Recognition: shown item among 3–5 matched alternatives, randomized, counterbalanced | Fixture-tested | `test_resolution_is_seeded_logged_and_counterbalanced` |
| Selection, accuracy, latency, optional familiarity rating | Fixture-tested | `familiarity_rating` step type |
| Items presented individually with per-item onset | Fixture-tested | “Items shown one at a time” step: the shown item among 3–5 alternatives, one per screen, each with its own onset and measurements; shown-status kept in a separate `item_series` section |
| Shown-status, correct answers, task identity kept out of model inputs | Fixture-tested | Asserted on the measurement and sample sections |
| Separate outcomes; skipped ≠ unanswered ≠ incorrect | Fixture-tested | `test_partial_session_and_skip_no_response_incorrect_are_distinct` |

### Stage 5 — Review and optional models

| Requirement | Status | Evidence / note |
|---|---|---|
| Synchronized event comparisons | Fixture-tested + browser-tested | Review view |
| Value, baseline, signed change, valid duration, coverage, source window, quality, reason for every feature | Fixture-tested | Event measurement record |
| Explanation drawer for every computed output | Browser-tested | Explain button per row |
| Signal reliability separate from model uncertainty and task performance | Implemented | There is no model; the drawer says so |
| “Insufficient signal” with recovery instructions when nothing qualifies | Fixture-tested + browser-tested | `signal_summary` per session and per input, with the cause and what to do; shown in review, HTML and PDF |
| Fusion S = Σ(wᵢ·sᵢ), non-negative weights summing to one, exclusions before normalisation, abstention, logging | Fixture-tested, **disabled** | `fusion.py`. Not called on session data |
| Quality states Ready / Limited / Recalibrate / Unavailable | Fixture-tested | Per measurement |
| Trained or learned model | **Blocked: no labelled data** | Nothing trained, nothing shipped |

## 6. Data, privacy and reporting

| Requirement | Status | Evidence / note |
|---|---|---|
| Local processing only | Fixture-tested | Loopback bind; no outbound connection during a session (`test_no_outbound_network…`). The one outbound call that exists is the operator's explicit send of an interview record to NEXUS (section 7b) |
| Consent scoped to devices, transcription, persistence | Fixture-tested + browser-tested | Unconsented input refused; saving refused without persistence consent |
| Active capture shown continuously | Browser-tested | Header indicator |
| Hidden or minimized → stop, explicit restart | Fixture-tested + browser-tested | Browser test dispatches the visibility event. **Real minimize on Windows is unverified** |
| Withdrawal releases camera, audio, serial, sockets; cancels timers and workers; invalidates callbacks; discards data; removes temp files | Fixture-tested + browser-tested | Acceptance test 2; track state asserted `ended` in the browser. WebSocket stays open by design (it carries state, not capture) |
| End-and-review distinct from withdrawal | Fixture-tested | — |
| Prior exports cannot be recalled (explained) | Browser-tested | Consent text, export toast, withdrawal banner |
| Memory-only default, raw recording off | Fixture-tested | No raw-recording code exists |
| Encrypted SQLite history | Fixture-tested | AES-256-GCM envelope per session, encrypted index, tamper and wrong-key tests. Not SQLCipher: see `ARCHITECTURE.md` |
| OS-protected keys | **Written, not run** | Windows DPAPI provider cannot run on Linux. Tests use an in-memory key; browser tests use a development key file that the UI labels “not OS-protected” |
| Memory-only mode when secure storage is unavailable | Fixture-tested | `test_memory_only_mode…` |
| Secrets, transcripts, biometric samples, names out of logs | Implemented | Access log off; token never logged or stored. No automated log audit |
| Local authentication and permissions for shared installations | Fixture-tested + browser-tested | Optional shared-computer sign-in: local accounts with view / export / delete / manage permissions enforced by the service; the history key exists only wrapped under each person's passphrase (scrypt + AES-GCM); lockout after 5 failures, sign-out after 15 idle minutes, locked after restart. No recovery if every manager passphrase is lost |
| Loopback bind, Host and exact Origin validation, authenticated requests and sockets, size limits, unexpected content rejected | Fixture-tested | `test_api.py` |
| No telemetry, remote inference or silent uploads | Fixture-tested | — |
| Versioned session, protocol, event, feature, quality, consent, report schemas | Implemented | One document version (2) covers session, events, quality and report; template version 1; consent version 2; feature-set version string |
| Source mode, units, algorithm versions, sampling metadata, timebase recorded | Fixture-tested | Document sections |
| v0.1 JSON import, unknowns preserved | Fixture-tested | Real v0.1 export fixture; hostile and partial files |
| Replay without devices or modifying the original | Fixture-tested | — |
| v0.1 CSV columns preserved | Fixture-tested | Compared with v0.1's own CSV for the same session |
| Escaping and formula-injection protection | Fixture-tested | — |
| Printable report with PDF, event CSV, detailed JSON | Fixture-tested + browser-tested | PDF opened and read back in tests and checked by eye. Known limit: the PDF uses the built-in Helvetica font, so prompt or note text outside Latin-1 (for example Chinese or Arabic) will not render there; HTML, CSV and JSON are unaffected |
| Report content (settings, source, timeline, baselines, changes, tasks, coverage, exclusions, drift, limitations) | Fixture-tested | — |
| Simulated pages and files labelled | Fixture-tested | Every PDF page, file names, CSV source column |
| Every number derived from session data | Fixture-tested | Cross-format agreement test |

## 7. Verification and release gates

| Requirement | Status | Evidence / note |
|---|---|---|
| pytest, frontend unit tests, Playwright, firmware/parser fixtures | Done | 99 + 4, 7, parser and host-compiled encoder |
| Windows CI build | **Written, not run** | `.github/workflows/windows.yml`; the repository had no commits to trigger it |
| Deterministic clocks and synthetic fixtures | Done | `ManualClock`, `tests/support.py` |
| Hardware tests kept separate | Done (marker only) | `hardware` marker; no hardware tests exist yet |
| Failure cases: consent denial, withdraw during init, permission loss, multiple faces, silence, clipped audio, flat/noisy pulse, motion, resets, packet loss, drift, stale, zero baseline, invalid templates, pauses, partial sessions, offline start, missing models | Fixture-tested | One or more tests each |
| Imports cannot start capture; late callbacks cannot repopulate | Fixture-tested | — |
| Signed changes, coverage denominators, ordering, cross-format consistency | Fixture-tested | — |
| Known synthetic pulse, then motion → unavailable | Fixture-tested | — |
| Demo traces never enter live history | Fixture-tested + browser-tested | — |
| Latency, drops, CPU, memory, queue size; sustained session; start/stop cycles; budgets | Simulated | `PERFORMANCE.md`, on a 2-core Linux container. **Not measured on the target laptop or with a real camera** |
| Trained-model evaluation protocol | Not applicable | No model. `MODELS.md` records the protocol to follow |
| MDPE, GAME, DDPM, MuDD, WESAD and the named repositories | **Not verified, not used** | No identity, licence or label check was done. No code or data was copied. Models stay disabled |
| PowerShell setup, launch, test, build, repair, uninstall | **Written, not run** | `scripts/*.ps1`, `Start-Argus.cmd`. PowerShell was not available to execute them |
| Dependency locks, model provenance, hardware setup, troubleshooting, sample data, release checklist | Done | `requirements*.txt`, `package-lock.json`, `docs/`, `samples/` |
| Packaged Windows installer with bundled service | **Blocked: needs a Windows build** | PyInstaller recipe verified on Linux (frozen service passes the smoke test including the face model). Installer never built |
| Clean Windows install verified | **Blocked** | Not done; the product is not described as Windows-tested |
| Signing status | Unsigned | No certificate |

## 7a. Recorded real data and the simulated interview (added 2026-12-24)

| Item | Status | Evidence / note |
|---|---|---|
| Public recordings of real pulse, faces and speech found and fetched | Done | 8 GitHub-hosted sources, listed with licences in `VALIDATION-RECORDED-DATA.md`. PhysioNet, Zenodo, UCI, Hugging Face and Kaggle were blocked in the build environment |
| Pulse rate against ECG and a second PPG method | Recorded-data tested | 1.1 bpm mean error at rest, no error over 10 bpm after the octave check and the stability gate; 0.8 bpm on real MAX30102 finger data. During running almost nothing is shown: the motion gate, by design |
| Half-rate pulse readings | Fixed, fixture-tested | `test_alternating_beats_do_not_halve_the_reported_rate` (also shows the old estimator halves) |
| Disturbed pulse window shown as clean | Fixed, fixture-tested | `unstable_signal`; `test_a_signal_that_changes_size_abruptly_is_withheld` |
| Head angles | Fixed, fixture-tested | Mesh-axis method; `test_head_angles_follow_a_turn_of_the_face_and_do_not_flip` |
| Covered face | Partly fixed, fixture-tested | `occluded` via a second detector; `test_a_face_the_close_range_detector_doubts_is_gated_as_occluded`. Not tested with beards, glasses, masks or varied skin tones |
| Person in the background | Fixed, fixture-tested | `test_someone_in_the_background_suppresses_the_readings` |
| Head angle changes the face ratios | Flagged, fixture-tested | `head_angle_changed` caution in review, reports and narrative; `test_a_prompt_answered_at_a_different_head_angle_is_marked_not_hidden` |
| Typing, chewing, machines counted as voice | Fixed, fixture-tested | Pitch periodicity from the worklet; `test_typing_and_chewing_are_not_voice_when_the_page_sends_pitch` |
| Simulated interview through the real app | Browser-tested (by hand-run script) | `validation/sim_interview.py`: real video as camera, real speech/typing as microphone, real pulse replayed over a pseudo-terminal; `check_interview.py` compares the report with what was played. Pulse within 0.9 bpm of ECG on average |
| Operator's own voice | New, fixture-tested + exercised in the interview | **Hold while you speak (V)**; `test_the_operators_marked_voice_is_not_counted_as_the_participants`, `test_the_marker_needs_a_running_session_and_releases_itself`. Depends on the operator using it |
| Voice carried over from the previous prompt | New, fixture-tested | `voice_at_prompt_start`; `test_voice_carried_over_from_the_previous_prompt_is_not_an_onset` |
| Reports: voice time, first sound, gaps, blinks, pauses, timed notes | New, fixture-tested | New section in HTML and PDF, rows in the CSV; `test_report_notes_carry_their_time_and_prompt` |
| A Limited row in the review says what was left out and how much | New, seen in the interview review | Review table's reason column; **no automated test of its own** |
| Prompts too short for a measurement are named before the session | New, fixture-tested | Builder Check panel and consent page; `test_a_protocol_says_which_prompts_are_too_short_for_a_measurement`. **The two UI notes have no browser test** |
| Camera delivery fell to ~7 frames/s in three of the first eight interview runs | Fixed, browser-tested (headless Chromium only) | Cause measured: `canvas.toBlob` waits for main-thread idle time. Frames are now encoded in a worker (`ui/public/frame-encoder.js`); four further runs held 15 frames/s. The eight browser tests pass on the new path. **Not checked in Edge or WebView2** |
| Typing next to speech counted as voice for about a second | **Open, known limit** | About 8 % of typing blocks pass the voice check. Stricter settings were tried and lose as much speech as they remove typing (`VALIDATION-RECORDED-DATA.md`) |
| Larger labelled sets (BIDMC, PPG-DaLiA, UBFC, a blink set), more faces | **Blocked: hosts not reachable here** | Allow PhysioNet/Zenodo in the environment, or run `validation/` on a machine that can reach them |

## 7b. Link to SENTORIN NEXUS (added 2026-12-25)

| Item | Status | Evidence / note |
|---|---|---|
| Interview record: prompts, on-screen answers, notes, consent, times; no measurements | Fixture-tested | `nexus_link.py` whitelist + scan; `test_the_record_holds_what_was_asked_and_noted_and_nothing_measured`, `test_a_leak_into_the_record_is_an_error_not_a_quiet_extra_field` |
| Participant's separate yes for a case record | Fixture-tested | Consent option, off by default; `test_a_record_of_a_real_session_needs_the_participants_yes`, `test_the_api_refuses_a_record_the_participant_did_not_agree_to` |
| Case reference from NEXUS on a session | Fixture-tested | `test_a_case_reference_is_checked_and_reduced` |
| Send to NEXUS: explicit, confirmed, this computer or https only, password never kept, no redirect, no sign-out of the user's browser | Fixture-tested against a stand-in NEXUS | `test_send_signs_in_uploads_one_file_and_does_not_sign_the_user_out`, `test_send_handles_the_second_sign_in_step_refusals_and_redirects`, `test_only_this_computer_or_https_is_accepted_as_a_nexus_address` |
| Whole path with a real NEXUS: simulated interview, sent from the page, read on NEXUS's pages, refusals | Browser-tested (hand-run script, Linux, one computer) | `validation/nexus_link_e2e.py`: 16 of 16 checks |
| Home, consent and review screens for the link | Browser-exercised by that script | **No test in `pytest` drives these screens** |
| NEXUS over https on another machine; authenticator code against a real NEXUS; Windows | **Not tested** | |

## 8. Execution order

| Step | Status |
|---|---|
| 1. Baseline established | Done |
| 2. Per-channel quality, baseline retries, speaking references, reasons through export | Done; both acceptance tests pass in the engine and in the browser |
| 3. Session editor, deterministic playback, v0.1 import, linked review | Done |
| 4. Serial simulator, firmware, sensor adapters | Host side done; firmware written, not run |
| 5. Blink and speech features, reporting, encrypted history, packaging | Blink, voice activity, reports, history and shared sign-in done. Transcription and the installer are open |
| 6. Optional validated models | Not started, by design |

## Next unresolved dependencies, in order

1. A Windows 10/11 machine: run `Start-Argus.cmd`, `scripts\Test.ps1`, `scripts\Build.ps1`; confirm camera and microphone in the browser and in WebView2; confirm DPAPI history.
2. A real webcam and microphone: sanity-check face gates (including covered face and second person on varied faces), level meter, the voice rule against real typing, and the thresholds in `ALGORITHMS.md`. Run one full real interview and watch the camera frame rate.
3. ESP32 + MAX30102 + MPU6050: build, flash, confirm the wiring table and 100 Hz timing, then compare pulse rate with a reference.
4. A local speech model (and your decision to let audio samples reach the service under separate consent) for speaking rate and word-level pauses.
