# Release checklist

Tick each line on the machine that will ship the build. An unticked line is a known gap, not a formality.

## Automated (any OS)
- [ ] `python -m pytest -q -m "not browser and not hardware"` in `service/` passes
- [ ] `python -m pytest -q -m browser` passes (Chromium fake devices)
- [ ] `npm test`, `npm run typecheck`, `npm run build` in `ui/` pass, and `ui/dist` is the fresh build
- [ ] `ui/dist/level-worklet.js` is identical to `ui/public/level-worklet.js` (a stale copy silently loses the voice-pitch check)
- [ ] `legacy/v0.1` checks still pass (`check_face.py`, `check.py`)
- [ ] Link to NEXUS: `validation/nexus_link_e2e.py` against a NEXUS test stack passes; on the target network, send one record to the department's NEXUS over https, with an account that uses an authenticator code
- [ ] Recorded-data checks rerun if any estimator or gate changed (`validation/`, see `docs/VALIDATION-RECORDED-DATA.md`); no recording is committed
- [ ] `python -m argus.tools.perf_check` is within budget on the release hardware; `docs/PERFORMANCE.md` updated

## Windows (never yet done for this project)
- [ ] `Start-Argus.cmd` on a clean Windows 10 and 11 machine: first-run install, browser opens, demo completes, PDF saves
- [ ] `scripts\Setup.ps1 -Dev`, `scripts\Test.ps1`, `scripts\Repair.ps1`, `scripts\Uninstall.ps1` each run as documented
- [ ] Real webcam and microphone in Edge/Chrome: framing, level meter, permission denial and retry, device unplug mid-session
- [ ] Minimize during live capture: capture stops; Resume is required
- [ ] History: save, reopen after restart, delete; key file is DPAPI-sealed; second Windows user cannot read it
- [ ] Shared-computer sign-in: turn on, restart ARGUS, confirm history is locked until sign-in; confirm `history.key` is gone from `%LOCALAPPDATA%\ARGUS`; turn off and confirm it returns
- [ ] Face overlay sits on a real face in the device check, in Edge/Chrome and in the app window
- [ ] Facial movement on a real face, watching the device-check readout: raise the brows (brow rises), press the lips (lip height falls), open the jaw (jaw rises), look left and right without turning the head (gaze changes sign), turn the head about 15° (the four ratios should move little; note how much)
- [ ] Same checks with glasses; record whether gaze is usable
- [ ] Covered-face and second-person checks on real people: cover the mouth with a hand, hold a sheet of paper over half the face, have someone stand behind; repeat with a beard, glasses, a head covering and several skin tones (the recorded clips had none of these)
- [ ] Real microphone: type during silence and during speech; confirm typing alone is not shown as voice. Hold **Hold while you speak** while asking a question and confirm the review leaves it out
- [ ] One full real interview with all three inputs on the target laptop, in Edge/Chrome and in the app window; note camera frames/s throughout (the worker-thread frame encoder has only run in headless Chromium)
- [ ] `scripts\Build.ps1`: frozen service passes `scripts\smoke_service.py --face`; installer builds
- [ ] Install on a clean machine with no Python or Node: app starts offline, camera and microphone work inside the app window, service stops when the app closes, uninstall leaves nothing but user data
- [ ] Installer signing: **unsigned** unless a certificate is added. State this in the release notes; SmartScreen will warn

## Hardware (never yet done)
- [ ] Firmware builds (`pio run -e a2`) and flashes; `HARDWARE.md` verification steps 1–6 recorded with the exact board and modules
- [ ] 10-minute run: lost samples, malformed lines, measured rate and clock drift recorded
- [ ] Pulse rate compared with a reference at rest; thresholds in `ALGORITHMS.md` reviewed (they were tuned on public recordings, not on this sensor build)

## Wording
- [ ] Release notes use the status labels from `CHECKLIST.md`; nothing simulated is described as device-verified
- [ ] No claim about truthfulness, deception, diagnosis or screening anywhere in the product or its materials
