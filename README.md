# ARGUS — local session console

Run a guided session with a consenting participant and review exactly what changed during each prompt: what
happened and when, what they answered, how each measurement moved against that person's own baseline, how
trustworthy each measurement was, and why anything is missing. Everything is processed on this computer.

ARGUS reports observable measurements only. A change in pulse, gaze, voice or movement cannot show whether someone
is lying, guilty or concealing something, and ARGUS produces no truth score, suspicion ranking or recommendation.
It is not for covert monitoring, employee screening, legal or forensic decisions, or medical diagnosis.

> **Status, 0.2.0.** Built and tested on Linux with simulated inputs, fixtures, and a scripted camera video and
> microphone file played through Chromium (the face model runs for real on that video). **Not yet run on Windows,
> with a real camera or microphone, or with the pulse sensor.** The Windows installer has not been built. See [docs/CHECKLIST.md](docs/CHECKLIST.md) for the status of every requirement.

## Try it now (Windows)

1. Install 64-bit **Python 3.12** from python.org, with the “py launcher” option.
2. Double-click **`Start-Argus.cmd`**. The first run installs packages into `.venv` in this folder (a few minutes,
   about 2 GB, internet needed once). Your browser opens at `http://127.0.0.1:8765`. Keep the console window open.
3. Choose **Run demo**. About 35 seconds, no hardware: generated signals, your real answers. Then explore
   **Review & replay** and save a PDF.
4. To see the recovery flow without hardware, pick the demo scenario **face lost**: the app keeps the good baselines,
   explains the camera failure and offers a camera-only retry.
5. For a real session choose **Set up live devices**: select inputs → consent → device check → begin. The device
   check draws the face tracker's outline over the camera preview, so you can see what eye and mouth opening are
   measured from and why a reading is suppressed (no face, a second face, low light, head turned). **Facial movement**
   in the live console adds brow, lip, jaw, iris-position and head-movement traces. They report movement only: ARGUS
   never names an expression or a feeling.
6. On a computer several people use, turn on **Shared computer sign-in** under History & settings: saved sessions
   then open only for a signed-in person, with separate permissions to view, export and delete.

Stop with Ctrl+C in the console window. Nothing is saved unless you choose **Save to history** in review and the
participant agreed to it.

## Commands (PowerShell, from the repository root)

```powershell
.\Start-Argus.cmd                                               # launch (browser mode)
.\Start-Argus.cmd --port 8766 --no-browser                      # another port; do not open a browser
powershell -ExecutionPolicy Bypass -File scripts\Setup.ps1 -Dev # developer setup: Python + UI + test browser
powershell -ExecutionPolicy Bypass -File scripts\Test.ps1       # all automated checks (no hardware is touched)
powershell -ExecutionPolicy Bypass -File scripts\Build.ps1      # frozen service + smoke test + unsigned installer
powershell -ExecutionPolicy Bypass -File scripts\Repair.ps1     # rebuild .venv and the UI from scratch
powershell -ExecutionPolicy Bypass -File scripts\Uninstall.ps1  # remove what ARGUS created here (-RemoveData for saved data)
```

These scripts were written for Windows and have **not been executed on Windows yet**. The equivalent commands run
during development (Linux):

```bash
cd service && python -m pytest -q                 # 143 service tests + 8 browser tests (151)
cd ui && npm ci && npm test && npm run build      # 7 unit tests, type-check, build
cd service && python -m argus                     # start the service and open the app
python -m argus.tools.perf_check                  # measure processing cost on this machine
python -m argus.tools.synthetic_bridge --help     # emit bridge lines without hardware
python scripts/smoke_service.py --python          # smoke-test a running build
```

UI development with hot reload: `python -m argus --no-browser --dev-origin http://localhost:5173`, then in `ui/`
`VITE_ARGUS_BASE=http://127.0.0.1:8765 npm run dev` and open the printed address with the `#token=…` fragment from
the service's first output line.

## What is where

| Path | Contents |
|---|---|
| `service/argus` | Local service: adapters, conditioning, session engine, review, reports, storage, API |
| `service/tests` | pytest suite, including the two acceptance tests and the browser tests |
| `ui` | React + TypeScript interface (`ui/dist` is the built copy the service serves) |
| `desktop/src-tauri` | Desktop shell (Tauri). Written, not yet compiled |
| `firmware/argus-bridge` | ESP32 firmware for the optional MAX30102 + MPU6050 bridge. Written, not yet flashed |
| `packaging`, `scripts`, `.github/workflows` | Frozen-service recipe, Windows scripts, CI |
| `samples` | A simulated session (JSON + PDF), a real v0.1 export, synthetic bridge captures. All labelled |
| `validation` | Scripts that replay public recordings of real pulse, faces and speech through the same processors, and a simulated interview. The recordings are fetched, never committed ([results](docs/VALIDATION-RECORDED-DATA.md)) |
| `docs/NEXUS-LINK.md` | Filing an interview record with a SENTORIN NEXUS case: what is sent (prompts, answers, notes, consent) and what never is (any measurement) |
| `legacy/v0.1` | The original v0.1, untouched and still runnable on its own |
| `docs` | [Checklist](docs/CHECKLIST.md) · [Architecture](docs/ARCHITECTURE.md) · [Algorithms](docs/ALGORITHMS.md) · [Hardware](docs/HARDWARE.md) · [Serial protocol](docs/SERIAL-PROTOCOL.md) · [Performance](docs/PERFORMANCE.md) · [Filter comparison](docs/PPG-FILTER-COMPARISON.md) · [Models](docs/MODELS.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Release checklist](docs/RELEASE-CHECKLIST.md) |

## Data and privacy in one paragraph

The service listens on 127.0.0.1 only and needs a one-time key created at each start. The window owns the camera
and microphone; camera frames are analysed for landmark geometry and discarded, and audio is reduced to level
and pitch-periodicity numbers before it leaves the page. No raw audio or video is recorded. Sessions live in memory; saving is optional,
needs the participant's consent, and stores only derived measurements, encrypted. **Withdraw & clear** stops capture
and discards the session in one action. Reports you export are ordinary files in the place you chose: ARGUS cannot
delete or recall them. There is no telemetry and no network use beyond the loopback address, with one exception that only happens when you press Send: filing an interview record (no measurements) with a SENTORIN NEXUS case ([details](docs/NEXUS-LINK.md)).

## Coming from v0.1

v0.1 JSON reports open through **Import a report**; values are carried over unchanged and anything v0.1 did not
record is shown as unknown. **v0.1 CSV** in the export panel writes v0.1's exact columns. The v0.1 serial line
(`ms,ir,ax,ay,az` at 115200) is still accepted. The fixed session is now the “Standard session” template.
