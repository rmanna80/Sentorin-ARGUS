# Argus 0.1 • Local session console

## Try it in 35 seconds

Extract the whole folder. Open **Argus.html** in Chrome or Edge and select **Run demo**. The signals are generated. Your answers and timing are real. Complete the two choices, wait for recovery, then save the CSV timeline or the more detailed JSON. No installation is needed for the demo.

## Use your camera and microphone on Windows

1. Install 64-bit Python 3.12 or 3.11 with the Windows py launcher. Unzip the folder to a writable location.
2. Double-click **Start-Argus.cmd**. The first launch downloads Python packages into a virtual environment. Allow a few minutes and approximately 2 GB of free space. Keep the window open. The browser opens at http://127.0.0.1:8765/ . If needed, open that address in Chrome or Edge.
3. Choose **Live devices**, then **Set up live devices**. Use only as the consenting participant. Select camera and/or microphone. Leave USB unchecked without a compatible data stream. Consent, allow browser access, and keep the tab visible. On some computers, only one app can use a camera at a time.
4. Sit facing the webcam in even light during the 60-second baseline. Follow the neutral reading, memory cue, timed addition, word choice and recovery prompts. The live sequence takes about 130 seconds. Use **End & review** for a partial report or **Withdraw & clear** to stop capture and discard in-memory session data. Hiding a running live tab ends capture and retains a partial report.
5. Save reports if desired. **Clear & start over** removes the current session from the page. Close the tab and press Ctrl+C in the terminal to stop the local service.

For a manual launch, create a Python 3.12 virtual environment in the extracted folder, activate it, run `python -m pip install -r requirements.txt`, then run `python app.py`. The full app needs its exact loopback address. Opening the HTML directly skips the local camera service.

## Inputs and reports

- Browser audio is sampled approximately ten times a second and summarized as sound level. Speech and ambient noise both contribute. No audio is transcribed.
- MediaPipe receives individual JPEG frames over a loopback WebSocket. It returns two ratios describing visible eye and mouth opening when one face is tracked. Frame timing is approximate. Neither ratio measures emotion or muscle tension.
- USB is optional. The app expects a custom serial bridge at 115200 baud, sending one ASCII line per sample at 100 Hz with five comma-separated values in this order — monotonic device milliseconds, raw infrared PPG count, acceleration X, Y and Z in g. Example line — `12540,45329,0.01,0.03,0.99`. The bridge and firmware are not included. This is not a direct driver for a commercial pulse oximeter.
- Pulse is a rough periodicity estimate from the previous eight seconds, updated about twice a second. Windows may span multiple prompts. A heuristic rejects missing samples, low amplitude, excessive motion and weak periodicity. Thresholds are unvalidated. This version does not measure oxygen saturation, ECG-derived HRV or clinical vital signs.
- Each event shows the signed mean difference from quiet rest for that channel. At least half the expected samples and five valid readings are required. Missing values stay blank. Recovery is another comparison with the baseline. The speaking block is contextual and does not redefine the baseline.
- The CSV contains event summaries. JSON adds the consent timestamp for live sessions, task order and answers, timing, derived traces, signal coverage and warnings. These files can be sensitive. They stay wherever you choose to download them. Clearing the page cannot delete prior downloads. No raw audio or camera recording is saved by the app. No external analytics.
- Use only for voluntary personal practice. The recognition exercise scores an explicit selection. The app cannot infer concealed knowledge, deception, intent or guilt. No validated arousal, workload, or multimodal prediction model is included. Do not use for employment, investigative, legal, medical or covert evaluation.

## Developer checks

Run `python check_face.py` in the installed environment to check a bundled Matplotlib sample image. For UI tests, start the app and run `python -m pip install playwright`, `python -m playwright install chromium`, then `python check.py` from a second activated terminal in this directory. The checks use fake media devices, write a local demo screenshot, and exercise exports, missing face behavior, withdrawal and synthetic pulse quality checks. The development environment ran these checks on Linux with Chromium. Windows, physical sensors and actual participant sessions still require verification.

The HTML is self-contained and includes the full interface and processing source. The Python service handles face geometry. The separate build prompt describes planned product capabilities, including features that are absent from this version.
