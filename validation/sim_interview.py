"""A simulated interview, end to end, on recorded real inputs.

Everything a live session touches runs for real: the app in Chromium, the camera path (a real video played as the
browser's camera), the microphone worklet (a real speech-and-typing track played as the microphone), and the serial
pulse path (a recorded PPG played out of a pseudo-terminal by replay_bridge.py). A scripted operator and participant
click and press keys. Nobody is being interviewed and no hardware is attached: this checks that the whole product
runs and reports sensibly on real signals, not that it has been used on a person.

    python -I validation/sim_interview.py <output folder>
"""
import glob
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, WORK                                   # noqa: E402

PLAIN = "--plain" in sys.argv                                    # no screenshots, default traces only
_dirs = [a for a in sys.argv[1:] if not a.startswith("--")]
OUT = Path(_dirs[0] if _dirs else WORK / "interview" / "run")
OUT.mkdir(parents=True, exist_ok=True)
PY, PORT, TOKEN = sys.executable, 8791, "interview-sim-token-abcdefghijkl"
LINK = json.loads(os.environ["ARGUS_SIM_NEXUS"]) if os.environ.get("ARGUS_SIM_NEXUS") else None   # {"address", "email", "case_reference_file"}; see nexus_link_e2e.py
MIC_LEAD_S = 12.0          # Begin is pressed this long after the microphone opens, so the audio schedule lines up with the prompts
TEMPLATE = {"schema": "argus.template", "version": 1, "id": "interview-sim", "name": "Interview (simulated)",
            "description": "Baselines, three spoken questions, a yes/no question, memory and arithmetic prompts, an item series.",
            "steps": [
    {"id": "quiet", "type": "quiet_baseline", "name": "Quiet baseline", "prompt": "Rest quietly and look at the screen", "duration_s": 20.0},
    {"id": "speech", "type": "speaking_baseline", "name": "Neutral speech", "prompt": "Read this aloud: the weather today is mild and the roads are clear.", "duration_s": 14.0, "spoken": True},
    {"id": "cue", "type": "memory_cue", "name": "Memory cue", "duration_s": 4.0, "generator": {"kind": "cue"}},
    {"id": "yn", "type": "question", "name": "Yes or no", "prompt": "Did you travel here by car today?", "duration_s": 6.0, "options": ["Yes", "No"]},
    {"id": "q1", "type": "question", "name": "Question 1", "prompt": "Describe what you did this morning, in order.", "duration_s": 14.0, "spoken": True},
    {"id": "sum", "type": "arithmetic", "name": "Timed arithmetic", "duration_s": 9.0, "generator": {"kind": "arithmetic"}},
    {"id": "recall", "type": "recognition", "name": "Recognition", "prompt": "Which word did you see?", "duration_s": 3.0, "generator": {"kind": "recognition", "cue": "cue", "alternatives": 3}},
    {"id": "q2", "type": "question", "name": "Question 2", "prompt": "Tell me about the last place you worked.", "duration_s": 16.0, "spoken": True},
    {"id": "items", "type": "item_series", "name": "Item", "duration_s": 4.0, "generator": {"kind": "series", "cue": "cue", "alternatives": 3}},
    {"id": "effort", "type": "effort_rating", "name": "Effort rating", "prompt": "How much effort did that take?", "guide": "1 = very little, 7 = a great deal.", "duration_s": 6.0, "options": ["1", "2", "3", "4", "5", "6", "7"]},
    {"id": "q3", "type": "question", "name": "Question 3", "prompt": "Is there anything you would like to add?", "duration_s": 20.0, "spoken": True},
    {"id": "recovery", "type": "recovery", "name": "Recovery", "prompt": "Return to rest", "duration_s": 20.0}]}

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(path, body=None, raw=False):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    data = opener.open(req, timeout=30).read()
    return data if raw else json.loads(data)


def main():
    from playwright.sync_api import sync_playwright
    assets = WORK / "interview"
    log, problems = [], []
    note = lambda *a: (log.append(" ".join(str(x) for x in a)), print(*a, flush=True))
    bridge = subprocess.Popen([PY, "-I", str(ROOT / "validation" / "replay_bridge.py"), "neurokit_resting_5min"], stdout=subprocess.PIPE, text=True)
    info = json.loads(bridge.stdout.readline())
    data_dir = OUT / "service-data"
    subprocess.run(["rm", "-rf", str(data_dir)])
    env = {**os.environ, "ARGUS_TOKEN": TOKEN, "ARGUS_DEV_KEYFILE": "1", "PYTHONPATH": str(ROOT / "service")}
    svc = subprocess.Popen([PY, "-m", "argus", "--port", str(PORT), "--no-browser", "--data-dir", str(data_dir)], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    note("service:", svc.stdout.readline().strip())
    chrome = os.environ.get("ARGUS_CHROME") or glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome")[0]
    timing = {"bridge": info}
    try:
        call("/api/templates", TEMPLATE)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=chrome, args=[
                "--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--disable-component-update",
                "--disable-background-networking", f"--use-file-for-fake-video-capture={assets / 'camera.mjpeg'}",
                f"--use-file-for-fake-audio-capture={assets / 'microphone.wav'}"])
            ctx = browser.new_context(viewport={"width": 1366, "height": 900}, device_scale_factor=1.5, accept_downloads=True)
            ctx.add_init_script("""window.__micAt = null; const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
                navigator.mediaDevices.getUserMedia = async (c) => { const s = await real(c); if (c && c.audio && window.__micAt === null) window.__micAt = Date.now(); return s; };
                window.__cap = { blobs: 0, blobMs: 0, sends: 0, buffered: 0 };
                const tb = HTMLCanvasElement.prototype.toBlob;
                HTMLCanvasElement.prototype.toBlob = function (cb, ...rest) { const t = performance.now(); return tb.call(this, (b) => { window.__cap.blobs++; window.__cap.blobMs += performance.now() - t; cb(b); }, ...rest); };
                const cib = window.createImageBitmap.bind(window); let asked = null;       // the page hands frames to its encoder worker through this
                window.createImageBitmap = (...a) => { asked = performance.now(); return cib(...a); };
                const snd = WebSocket.prototype.send;
                WebSocket.prototype.send = function (d) { if (typeof d !== "string") { window.__cap.sends++; window.__cap.buffered = Math.max(window.__cap.buffered, this.bufferedAmount);
                    if (asked !== null) { window.__cap.blobs++; window.__cap.blobMs += performance.now() - asked; asked = null; } } return snd.call(this, d); };
                let last = performance.now(); window.__lag = 0;
                setInterval(() => { const n = performance.now(); window.__lag = Math.max(window.__lag, n - last - 50); last = n; }, 50);""")
            page = ctx.new_page()
            page.on("console", lambda m: problems.append(f"console {m.type}: {m.text[:200]}") if m.type == "error" and "status of 4" not in m.text else None)
            page.on("pageerror", lambda e: problems.append(f"page error: {str(e)[:200]}"))
            shot = lambda name: page.screenshot(path=str(OUT / f"{name}.png"))
            page.goto(f"http://127.0.0.1:{PORT}/#token={TOKEN}")
            page.wait_for_selector("#start-live")
            page.select_option("#live-template", "interview-sim")
            page.fill("#pseudonym", "P-INT01")
            if LINK:                                                   # the interview is for a NEXUS case: load its reference
                page.set_input_files("#case-ref", LINK["case_reference_file"])
                page.wait_for_selector("#case-ref-loaded")
            page.click("#start-live")
            page.wait_for_selector("#grant")
            for ch in ("camera", "audio", "pulse"):
                page.set_checked(f"#use-{ch}", True)
            page.check("#agree")
            if LINK:
                page.check("#opt-case-record")                         # the participant agrees to an interview record for the case
                shot("01b-consent-case-record")
            if page.locator("#opt-persistence").count():
                page.check("#opt-persistence")                       # the participant agrees to the session being saved
            shot("01-consent")
            page.click("#grant")
            page.wait_for_selector("#begin")
            call("/api/devices/pulse/start", {"port": info["port"]})   # the page lists real serial ports only; the pseudo-terminal is named here
            for ch in ("camera", "audio", "pulse"):
                page.wait_for_selector(f"[data-channel={ch}][data-status=ok]", timeout=40000)
            mic_at = page.evaluate("window.__micAt") / 1000.0
            shot("02-device-check")
            wait = mic_at + MIC_LEAD_S - time.time()
            note(f"devices ready {time.time() - mic_at:.1f} s after the microphone opened; waiting {max(wait, 0):.1f} s more")
            if wait < 0:
                problems.append(f"device check took {-wait:.1f} s longer than the audio schedule allows; speech will be late in every prompt")
            time.sleep(max(0.0, wait))
            page.click("#begin")
            timing.update(begin_epoch=time.time(), mic_open_epoch=mic_at)
            page.wait_for_selector("#traces canvas")
            if not PLAIN:
                page.click("#toggle-movement")
            answered, noted, paused, shots = set(), False, False, set()
            marking = False
            load, next_load = [], time.time() + 5
            end = time.time() + 260
            while time.time() < end:
                snap = call("/api/state")["snapshot"]
                state, step = snap["state"], snap.get("step") or {}
                if state == "review":
                    break
                if state == "baseline_review":
                    note("baseline review:", json.dumps(snap.get("baseline_review"))[:300])
                    shot("baseline-review"); page.click("#baseline-continue"); continue
                key = step.get("id")
                if time.time() >= next_load:                           # how hard the page and the camera path are working, every 5 s
                    cam = (snap.get("channels") or {}).get("camera") or {}
                    load.append({"t": round(snap.get("elapsed_s") or 0, 1), "step": key, "camera_hz": (cam.get("stats") or cam.get("health") or {}).get("rate_hz"),
                                 "page_lag_ms": round(page.evaluate("(() => { const v = window.__lag; window.__lag = 0; return v; })()")),
                                 **page.evaluate("""(() => { const c = window.__cap; const v = document.querySelector('video'); const q = v && v.getVideoPlaybackQuality ? v.getVideoPlaybackQuality().totalVideoFrames : null;
                                     const out = { frames_encoded: c.blobs, encode_ms: c.blobs ? Math.round(c.blobMs / c.blobs) : null, frames_sent: c.sends, socket_buffered: c.buffered, camera_frames_total: q, video_ready: v ? v.readyState : null,
                                                   track: v && v.srcObject ? v.srcObject.getVideoTracks().map((t) => (t.muted ? "muted" : t.readyState)).join(",") : null, visible: document.visibilityState };
                                     window.__cap = { blobs: 0, blobMs: 0, sends: 0, buffered: 0 }; return out; })()""")})
                    next_load = time.time() + 5
                if step.get("options") and not step.get("answered") and key not in answered and (step.get("remaining_s") or 9) < 2.0:
                    page.keyboard.press("1")                           # the participant answers a little before the prompt ends
                    answered.add(key)
                reading = key == "q2" and 0.2 <= (step.get("elapsed_s") or 0) < 3.7      # the operator reads question 2 aloud, holding V
                if reading != marking:
                    (page.keyboard.down if reading else page.keyboard.up)("v")
                    marking = reading
                    timing.setdefault("operator_key", []).append([time.time(), "down" if reading else "up"])
                if key == "q1" and not noted and (step.get("remaining_s") or 0) < 8:
                    page.fill("#note", "Participant paused before answering; door opened in the corridor.")
                    page.click("#annotate"); noted = True
                if not PLAIN and key in ("q1", "sum", "q2") and key not in shots and (step.get("remaining_s") or 0) < 5:
                    shot(f"03-live-{key}"); shots.add(key)
                if key == "effort" and not paused and (step.get("remaining_s") or 0) < 3.5:
                    page.click("#pause"); page.wait_for_selector("#resume"); timing["pause_epoch"] = time.time()
                    shot("04-paused")
                    time.sleep(4.0)
                    page.click("#resume"); timing["resume_epoch"] = time.time(); paused = True
                time.sleep(0.2)
            else:
                problems.append("the session did not reach review in time")
            page.wait_for_selector("#timeline")
            timing["review_epoch"] = time.time()
            page.set_viewport_size({"width": 1366, "height": 1700})
            page.locator("#timeline button", has_text="Question 2").first.click()
            page.wait_for_selector("#event-detail")
            for label in ("Brow height", "Jaw drop", "Voice activity", "Head yaw"):
                chip = page.locator(".chips .chip", has_text=label).first
                if chip.count():
                    chip.click()
            page.wait_for_timeout(600)
            shot("05-review-question-2")
            doc = call("/api/document")
            (OUT / "session.json").write_text(json.dumps(doc, indent=1))
            for kind, ext in (("json", "json"), ("csv", "csv"), ("html", "html"), ("pdf", "pdf")):
                (OUT / f"report.{ext}").write_bytes(call(f"/api/export/{kind}", raw=True))
            if LINK:                                                   # file the interview record with the case, through the page
                (OUT / "interview-record.json").write_bytes(call("/api/export/interview-record", raw=True))
                page.click("#nexus-open"); page.wait_for_selector("#nexus-preview", state="attached")
                page.fill("#nexus-address", LINK["address"]); page.fill("#nexus-email", LINK["email"])
                page.fill("#nexus-password", os.environ["ARGUS_SIM_NEXUS_PASSWORD"]); page.fill("#nexus-by", "Det. E2E")
                page.check("#nexus-confirm"); page.click("#nexus-send-btn")
                page.wait_for_selector("#nexus-done, #nexus-error", timeout=60000)
                timing["nexus"] = {"done": page.locator("#nexus-done").inner_text() if page.locator("#nexus-done").count() else None,
                                   "error": page.locator("#nexus-error").inner_text() if page.locator("#nexus-error").count() else None,
                                   "password_field_after": page.input_value("#nexus-password")}
                page.locator("#nexus-link").scroll_into_view_if_needed(); shot("06-sent-to-nexus")
                if timing["nexus"]["error"]:
                    problems.append("NEXUS send: " + timing["nexus"]["error"])
            if page.locator("#save-history:not([disabled])").count():
                page.click("#save-history"); page.wait_for_timeout(800)
                timing["saved_to_history"] = len(call("/api/history").get("sessions", []))
            else:
                timing["saved_to_history"] = "button disabled"
            timing["state_after"] = call("/api/state")["snapshot"]["state"]
            timing["load"] = load
            browser.close()
    finally:
        svc.terminate(); bridge.terminate()
        (OUT / "timing.json").write_text(json.dumps(timing, indent=1))
        (OUT / "driver.log").write_text("\n".join(log + ["PROBLEMS:"] + problems))
    note("problems seen by the driver:", problems or "none")


if __name__ == "__main__":
    main()
