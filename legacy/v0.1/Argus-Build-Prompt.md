# ARGUS • Product engineering brief

Act as my lead product engineer for a Windows desktop app with a local FastAPI service, WebSocket dashboard, computer vision, audio processing and optional USB sensors. Build working software from the current repository. Inspect it first. Keep working features, make the requested changes, run tests and give me exact launch steps. If no repository exists, scaffold it. I want to operate the product on my laptop. Skip literature reviews, thesis outlines and proposals unless I request them.

## What the user does

1. Open the app. Choose a clearly labeled hardware-free simulation or a live session. Review exactly which devices and data are used. Obtain the participant's revocable consent before access. Show separate device health, quality, latency and errors. Never substitute demo readings into a live session.
2. Check framing, microphone levels and pulse contact. Guide the user through 60 seconds of quiet calibration and a neutral speaking block. Extend or retry weak channels. Retain the reason when a measurement is unavailable.
3. Guide a participant through a customizable, timestamped session. Support neutral prompts, a benign familiar-item recognition exercise (one previously shown item among matched alternatives), and a separate timed mental task. Randomize order where appropriate, log actual order, allow skip, and include recovery. Allow the participant to withdraw immediately.
4. Show synchronized traces, the current prompt, time remaining and signed changes from baseline. Mark speech and movement so a change can be interpreted in context. Keep technical details one click away.
5. Review each event alongside its baseline, latency, signal coverage and missing-data reasons. Show task answers and accuracy separately from sensor measurements. Support local JSON and CSV export, deletion and replay of derived traces. Never save raw audio or video by default.

## Five modules

- Capture — Use a monotonic session clock. Timestamp both acquisition and arrival where available. Account for buffering, dropped frames, device resets and drift. Use bounded queues. Support webcam, microphone, MAX30102 red/IR at a supported native rate such as 100 Hz and a colocated MPU6050. Verify Contec model access and timing before claiming compatibility.
- Conditioning — Extract eye opening, blink events, mouth opening and face tracking quality from landmarks. Distinguish mouth geometry from muscle tension. Measure sound levels and quiet intervals. Add local speech detection and transcription for speaking rate and pauses only with specific consent. For PPG, begin with simple quality checks, motion flags and pulse extraction. Validate beat timing independently before enabling PRV metrics. Gate SpO2 on a verified calibrated implementation. Show unavailable features as unavailable. Test each filter against the simpler pipeline.
- Baseline — Use stable, feature-specific reference windows. Preserve direction and units. Handle zero variance and missing samples. Compare speech against speaking. Recheck drift after recovery. Exclude unreliable intervals from comparisons and show coverage.
- Protocol — Make prompts, timing and transitions data-driven. Keep experiment assignments out of feature inputs. Separate task difficulty, observed performance and recognition responses. Record event timestamps, skips, interruptions and the participant's explicit answers.
- Fusion — Start with a synchronized, quality-aware comparison of the available measurements for each event. Keep target-specific outputs separate. Before shipping a learned score, define its label, unit, validation data and abstention rule. Compare simple baselines and equal weighting with quality-aware models using held-out participants. Check calibration, subgroup errors, motion sensitivity, missing-channel performance and coverage. Fit preprocessing on training data only. Use PyTorch only when it adds measurable value.

## Product boundaries

The app may report observable responses, participant-reported familiarity, task performance and separately validated estimates of task demand. Do not infer truthfulness, guilt, intent to conceal or knowledge from arousal. No suspicion tiers or judgments about a person. Never use it for employment screening, forensic or legal decisions, medical diagnosis or covert monitoring. Keep processing on the user's machine. Bind services to loopback and validate origin. No cloud analytics. Make permission withdrawal stop capture and clear in-memory data. Explain that prior exports remain under the user's control. Never expose raw biometric material in logs.

## How to work

Deliver vertical slices. For each, include complete files, launch instructions, an automated test, a manual acceptance check and remaining device dependencies. Distinguish implemented, simulated, tested with fixtures, verified on real hardware and pending. Keep the UI usable when a sensor is missing. Test rejection of invalid samples, consent cancellation during initialization, disconnects, calibration failure, timing and export consistency. Never fabricate benchmarks or pretend a device was tested.

## First assignment

Run the existing app and tests if present. For a new project, ship a complete demo from consent through report plus real microphone and camera capture. If those already work, implement the next missing end-to-end feature. Prioritize reliable live signal quality, channel-specific calibration retries, a session editor, replay and a tested device adapter. Keep the demo and live paths isolated. Do the implementation now. Ask only about a decision that actually blocks the work.
