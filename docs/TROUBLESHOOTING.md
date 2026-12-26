# Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| `Start-Argus.cmd` says Python is missing | No 64-bit Python 3.12/3.11 with the `py` launcher | Install Python 3.12 from python.org (tick “py launcher”), then run it again |
| First start takes minutes | It is installing about 2 GB of packages into `.venv` | Wait; later starts are quick. Needs internet once |
| “Port 8765 … already in use” | ARGUS is already running, or another program has the port | Close the other window, or run `Start-Argus.cmd --port 8766` |
| Page says “Open ARGUS from its launcher” | The page was opened without this launch's one-time key (bookmark, reload after a restart) | Close the tab and start ARGUS again |
| “Lost contact with the local ARGUS service” | The console window was closed | Start ARGUS again. An unsaved session is gone: it lived in memory only |
| “The interface files are missing (ui\dist)” | The built UI was deleted | `powershell -ExecutionPolicy Bypass -File scripts\Setup.ps1` (needs Node.js 22+) |
| Camera: “permission was denied” | Browser or Windows privacy setting | Allow the camera for `127.0.0.1` in the browser's site settings; Windows Settings → Privacy & security → Camera; then **Retry camera** |
| Camera: “in use by another app” | Teams, Zoom or the Camera app holds it | Close that app, then **Retry camera** |
| Camera: “No face was tracked” | No face, face too small, strong backlight | Centre one face in the oval with even light from the front |
| Camera: “More than one face” | Someone else is in frame | Only the participant should be visible; readings are suppressed until then |
| Camera: “head was turned too far” / “too dark or too bright” | Pose or exposure outside the gates | Face the camera; fix the lighting |
| Microphone level sits at the far left | Muted or wrong input device | Choose the right input in Windows sound settings; **Retry microphone** |
| Microphone: “clipping” | Input gain too high | Lower the input level in Windows sound settings |
| Pulse: no serial ports listed | Driver missing or a charge-only cable | Install the CP210x or CH340 driver; use a data cable; **Rescan ports** |
| Pulse: “Could not open COMx (in use or access denied)” | A serial monitor has the port | Close Arduino/PlatformIO monitors; **Connect** again |
| Pulse: “poor contact”, “weak”, “irregular” | Finger placement or pressure | Light, steady pressure; warm hands; keep still for 5 s |
| Pulse: “Movement exceeded the limit” | The hand moved | Rest the hand on the table |
| “Baseline needs attention” | Too little usable signal during the baseline | Fix the cause shown, then Retry or Extend; or Continue without that input |
| Capture stopped when I switched windows | The window was hidden or minimized: capture stops by design | Bring it back and choose **Resume capture** |
| “Save to history” is disabled | No consent to persistence, or no protected key storage on this computer | Export a report instead. History is optional |
| A saved session “could not be decrypted” | The history key belongs to another Windows user or was removed | It cannot be recovered on this account. Delete it |
| “Sign in to continue” when exporting or opening history | Shared-computer sign-in is on | History & settings → Shared computer sign-in. Running a session does not need it; exporting and saved history do |
| “Too many attempts” at sign-in | Five wrong passphrases | Wait one minute. There is no reset: if every manager passphrase is lost, saved sessions cannot be opened |
| The face outline is drawn but readings say “Limited” | A gate failed for most of the last two seconds | The chip under the preview names it: light, head turn, a second face |
| Camera readings say “The face was too small in the picture” | The eyes are fewer than about 36 pixels apart in the processed frame | Sit closer, or choose a higher camera resolution |
| Head movement never reads zero | The head-angle estimate jitters by about a degree even on a still face | Expected. Compare with the baseline; ignore changes of about a degree |
| Gaze values look wrong with glasses | Reflections and frames disturb the iris landmarks | Treat gaze as unreliable with glasses; this has not been verified |
| Camera: “part of the face was covered” | A hand, cup, mask or paper is in front of the face, or the picture is very blurred | Uncover the face. A second detector has to agree it is a face before any number is shown |
| Preview shows a box around someone behind the participant | A second person is in view, even far away | Readings stay suppressed until only the participant is visible |
| A cell says “head angle differed from baseline” | The head was tipped or turned more than 8° from where it was during the baseline | Read that comparison with caution: the angle alone moves eye, mouth and movement ratios. Ask the participant to face the screen as in the baseline |
| Pulse: “signal changed size abruptly” | The finger shifted or pressure changed within the window | Keep light, steady pressure; the reading returns about 5 s after it settles |
| Pulse is blank for short prompts | A prompt under 4.5 s cannot hold a pulse estimate | Lengthen the prompt. The session builder's Check panel lists prompts that are too short |
| Pulse is blank for a few seconds after Resume | The 5 s pulse window has to refill | Avoid pausing near the end of a prompt you want measured |
| My own questions are counted as the participant speaking | The microphone cannot tell voices apart | Hold **Hold while you speak** (or the V key) while you talk; that stretch is left out |
| Typing shows up as a little voice activity | About one block in twelve of keyboard noise passes the voice check, more right next to speech | Avoid typing during spoken answers; add notes between prompts |
| First sound says “already speaking” | The participant was still talking when the prompt appeared | Expected: no onset time is given for that prompt |
| “The participant did not agree to an interview record…” | The case-record option was not ticked at consent | Nothing to fix afterwards: the record cannot be made for that session. The ordinary reports still export |
| NEXUS says the record “was made for a different case” | The case reference loaded in ARGUS belongs to another case | Upload it to the case it names. A reference cannot be changed after the session |
| “Plain http is only accepted for NEXUS on this computer” | The NEXUS address is another machine without https | Use the server's https address, or save the record file and upload it in NEXUS |
| Speaking rate is always unavailable | No local speech model is installed | Expected. See `MODELS.md` |

**Reset everything in this folder:** `scripts\Repair.ps1`. **Remove:** `scripts\Uninstall.ps1` (add `-RemoveData` to
also delete templates, settings and saved history in `%LOCALAPPDATA%\ARGUS`).

**Diagnostics:** History & settings → Diagnostics → Run. It contains versions, timings and storage status, and no
participant data.
