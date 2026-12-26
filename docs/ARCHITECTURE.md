# Architecture and the decisions behind it

```
 ┌──────────────── one window (browser tab or desktop shell) ────────────────┐
 │ React + TypeScript UI          owns: camera, microphone (getUserMedia)    │
 │  JPEG frames ~15/s, 50 ms audio LEVEL blocks ──► authenticated WebSocket  │
 └───────────────────────────────────────┬───────────────────────────────────┘
                                loopback only (127.0.0.1)
 ┌───────────────────────────────────────▼───────────────────────────────────┐
 │ Python service (FastAPI)       owns: serial port, face model, session     │
 │  adapters → conditioning → engine (state machine) → review → reports      │
 │  optional encrypted history (SQLite + AES-GCM)                            │
 └───────────────────────────────────────┬───────────────────────────────────┘
                                  USB serial, 115200
                       ESP32 bridge: MAX30102 + MPU6050 (optional)
```

| Folder | What it holds |
|---|---|
| `service/argus` | `adapters/` (inputs), `conditioning/` (pulse, face, audio), `session.py` (engine), `review.py` (baselines, comparisons, document), `reports.py`, `storage.py`, `protocol.py` (templates), `serial_protocol.py`, `v01.py`, `api.py`, `fusion.py` (disabled) |
| `service/tests` | pytest suite, fixtures, browser tests |
| `ui` | React UI, built to `ui/dist` and served by the service |
| `desktop/src-tauri` | Desktop shell that starts the bundled service |
| `firmware/argus-bridge` | ESP32 firmware (PlatformIO) |
| `legacy/v0.1` | The original v0.1, untouched and still runnable |

## Decisions worth knowing

**1. The window owns the camera and microphone; the service owns the serial port.** v0.1 already captured in the
page, the browser handles permission prompts and a live preview for free, and Chromium's fake devices make the whole
capture path testable without hardware. Serial stays in Python because Web Serial is not dependable inside a desktop
webview. Each device has exactly one owner. *Trade-off:* camera/microphone capture depends on WebView2 behaving like
Edge; that is unverified, and a Python capture adapter is the fallback if it does not.

**2. Raw audio never leaves the page.** An AudioWorklet reduces it to four numbers per 50 ms block. This is the
strongest privacy position available and is why transcription is not wired in: it would need audio samples in the
service, behind its own consent.

**3. The service is the only place numbers are computed.** `review.build_document` produces one session document; the
live table, review charts, JSON, CSV, PDF and saved history all read it. Cross-format disagreement is therefore a
bug in one formatter, and a test checks for it.

**4. A windowed estimate belongs to the prompt in which its window ends, if at least half the window lies inside
that prompt.** Nothing that ends after a prompt is borrowed, so a prompt's numbers are final when it completes and
never change later. A prompt too short to hold a majority of a window reports “shorter than the analysis window”
instead of a number (a 3 s memory cue cannot have a 5 s pulse estimate).

**5. “Degraded” is a condition, not a state.** The brief lists paused, degraded, failed and withdrawn states. Paused
and withdrawn are real states. Degraded (a selected input is currently unusable) can be true during any capture
state, so making it a state would fork the prompt flow; it is a flag on the snapshot instead. `failed` exists in
the transition table but nothing enters it today: every failure found so far has a recoverable path.

**6. Nothing restarts by itself.** A lost device, a revoked permission or a hidden window stops that capture, and
only an operator action restarts it. A short stall is different: it is marked stale and the stream continues.

**7. Withdrawal is a generation bump.** Withdrawing increments a counter, closes every adapter and drops the
session object. Late frames, queued callbacks and pending device requests hit a closed adapter or a missing session
and are discarded. The page does the same with per-device counters.

**8. History uses per-session AES-256-GCM envelopes, not SQLCipher.** SQLCipher wheels for Windows are an extra
native dependency with a history of packaging trouble; the `cryptography` library is already required, is widely
audited, and lets the search index be encrypted too. The data key is sealed with Windows DPAPI. *Trade-off:* SQLite
page-level metadata (row count, blob sizes) is visible; contents and index are not.

**9. The demo runs the real pipeline.** The simulator emits raw-level data (bridge samples, face observations,
audio blocks) rather than finished numbers, so the demo exercises the same gates, baselines and reports as a live
session, and scenarios can inject failures. v0.1's demo generated the final values directly.

**10. Pulse uses a 5 s window (v0.1 used 8 s).** With rule 4, an 8 s window cannot produce an estimate for most
short prompts. Five seconds with parabolic peak interpolation holds ±0.4 bpm on synthetic data from 52 to 140 bpm.
This is a default to revisit against a real sensor.

**11. Python 3.12 and mediapipe 0.10.21 are pinned.** That mediapipe release ships its FaceMesh model inside the
package, so nothing is downloaded at run time. Newer releases dropped that API and need a separate model file.

**12. Shared-computer sign-in wraps the history key; it is not a login screen in front of readable data.** When
several people share one Windows account, DPAPI cannot tell them apart. Turning sign-in on removes the DPAPI-sealed
key and keeps the history key only wrapped under each person's passphrase, so the files cannot be decrypted
without one. Permissions (view, export, delete, manage) are checked in the service, not in the page. *Trade-off:*
there is no recovery path if every manager's passphrase is lost, and running a new session stays possible without
signing in (only exporting and saved history are gated).

**13. The face overlay is display-only.** The service sends the operator's window the tracker's contours for the
newest frame so the operator can see what the measurements are made from. They are not written to the session,
the history or any export, and they are dropped on withdrawal.

**14. Facial movement is measured; emotion is not inferred.** Brow height, mouth width, visible lip height, jaw
drop, iris position and head movement are distances and angles between landmarks, handled like every other
measurement: personal baseline, quality gate, reason when missing. Nothing above them maps movement to a feeling or
an expression name, a test fails if such a word appears in a feature, report or session file, and the fusion module
refuses a target named after one. *Why:* the measurement is checkable against the picture; the label is not, and
beside a prompt it would be read as a verdict. *Trade-off:* a reviewer gets more columns and has to do their own
interpreting.

**15. One face model, the attention variant.** Iris centres only exist in MediaPipe's attention model, so the
service now runs that one model for everything (about 1 ms more per frame here). *Trade-off:* eye and mouth opening
come out a little different from v0.1 and from sessions saved before feature set 2026.12-b; session comparison
already refuses to compare across feature versions and says why.

**16. Recorded real data is a test tier of its own.** `validation/` replays public recordings of real people
through the production processors and scores them against independent references computed in a separate Python
environment. *Why:* generated signals only contain what their author thought of; the recordings found a half-rate
pulse error, flipping head angles, typing counted as speech and several other faults that 118 passing tests had not.
*Trade-off:* the recordings cannot be redistributed, so these checks are run by hand and are not part of
`pytest`; each fault they found has a small generated regression test that is.

**17. A second opinion for the face mesh.** The mesh always returns a full face, even over a hand or a book, and
does not see small faces. Two bundled face detectors now cross-check it: one must agree the tracked face looks
like a face, the other looks for anyone else in the room. *Trade-off:* about 6 ms more per frame, and a blurred
or very small face can be withheld as covered.

**18. The operator marks their own voice; nothing guesses it.** A held key or button says "this is me talking".
The stretch is withheld from the sound readings and left out of the participant's speaking time. *Why not detect
the speaker:* telling two voices apart from one microphone is unreliable, and a wrong guess would silently move
speech from one person to the other. *Trade-off:* it depends on the operator using it; an unmarked question is
counted as voice, and the review cannot tell.

**19. Device time sets sample spacing; arrival time only sets the offset.** The clock mapping slews instead of
stepping (see ALGORITHMS, Timing). *Trade-off:* after a real change in delay, timestamps are off by up to that
change (a few milliseconds) for some seconds.

**20. Camera frames are encoded off the page's main thread.** A small worker (`frame-encoder.js`) turns each frame
into JPEG; the page only hands it a bitmap and forwards the bytes. *Why:* the browser's built-in `canvas.toBlob`
waits for idle time on the main thread, so a busy live view halved the camera rate. *Trade-off:* one more file that
must ship with the UI; where workers or `OffscreenCanvas` are missing the page falls back to the old path. Frames
are still never stored anywhere.

**21. NEXUS gets an interview record, never a measurement.** The link to the case platform carries what was asked,
answered and noted, built from a whitelist and checked again by NEXUS. *Why:* in a case file a pulse or gaze number
would be read as evidence about a person, which the specification rules out and the science does not support.
*Trade-off:* an investigator cannot see ARGUS's readings from NEXUS at all; they stay in ARGUS's own review.
Sending is one explicit action by the operator and needs the participant's separate yes (`docs/NEXUS-LINK.md`).

## Security model

Bound to 127.0.0.1. Every `/api` call and the WebSocket need the per-launch token (in memory only; passed to the page
in the URL fragment and removed immediately, or to the desktop shell in an environment variable). The `Host` header
must be the loopback address (blocks DNS rebinding) and a browser `Origin` must be on an exact allow-list. Bodies are
capped at 4 MB, socket messages at 256 kB, frames at 200 kB, and only JSON is accepted. The page runs under a strict
Content-Security-Policy with no inline or evaluated script. The service opens no outbound connection on its own. The single exception is the operator's explicit "Send to NEXUS case" for one interview record (decision 21, `NEXUS-LINK.md`): to this computer or over https only, never repeated or queued.

Not covered: another program running as the same Windows user can read this process's memory (and, when shared
sign-in is off, the DPAPI-sealed key).
