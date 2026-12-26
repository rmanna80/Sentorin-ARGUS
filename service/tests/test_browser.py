"""End-to-end checks in Chromium against the real service and the built UI.

Camera and microphone are Chromium's fake devices (a test pattern with no face, and a tone),
which is exactly the brief's first acceptance case: a usable microphone, no trackable face
and no USB sensor. Nothing here counts as physical-device verification.

Run:  python -m pytest -m browser          (needs `ui/dist`; build it with `npm run build` in ui/)
"""
import csv
import glob
import io
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
import pytest

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[2]
FIX = Path(__file__).parent / "fixtures"
TOKEN = "e2e-token-0123456789abcdefghij"
SHORT = {"schema": "argus.template", "version": 1, "id": "e2e-short", "name": "E2E short", "steps": [
    {"id": "quiet", "type": "quiet_baseline", "name": "Quiet baseline", "prompt": "Rest quietly", "duration_s": 6.0},
    {"id": "speech", "type": "speaking_baseline", "name": "Neutral speech", "prompt": "Read this aloud", "duration_s": 6.0, "spoken": True},
    {"id": "cue", "type": "memory_cue", "name": "Memory cue", "duration_s": 3.0, "generator": {"kind": "cue"}},
    {"id": "sum", "type": "arithmetic", "name": "Timed arithmetic", "duration_s": 5.0, "generator": {"kind": "arithmetic"}},
    {"id": "recall", "type": "recognition", "name": "Recognition", "prompt": "Which word did you see?", "duration_s": 5.0,
     "generator": {"kind": "recognition", "cue": "cue", "alternatives": 3}},
    {"id": "recovery", "type": "recovery", "name": "Recovery", "prompt": "Return to rest", "duration_s": 5.0}]}
INSTRUMENT = """
window.__gum = [];
const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
navigator.mediaDevices.getUserMedia = async (c) => { const s = await real(c); window.__gum.push(s); return s; };
window.__tracks = () => window.__gum.flatMap(s => s.getTracks().map(t => t.kind + ':' + t.readyState));
"""


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def service(tmp_path_factory):
    if not (ROOT / "ui" / "dist" / "index.html").exists():
        pytest.skip("ui/dist is missing: run `npm run build` in ui/")
    pytest.importorskip("playwright")
    port, data = _free_port(), tmp_path_factory.mktemp("argus-data")
    env = {**os.environ, "ARGUS_TOKEN": TOKEN, "ARGUS_DEV_KEYFILE": "1", "PYTHONPATH": str(ROOT / "service")}
    proc = subprocess.Popen([sys.executable, "-m", "argus", "--port", str(port), "--no-browser", "--data-dir", str(data)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    ready = json.loads(proc.stdout.readline())
    assert ready["argus"] == "ready" and TOKEN in ready["url"]
    base = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # loopback only, never via a proxy

    def call(path, body=None, method=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), method=method,
                                     headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
        try:
            return json.loads(opener.open(req, timeout=10).read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())
    call("/api/templates", SHORT)
    yield type("Svc", (), {"base": base, "url": f"{base}/#token={TOKEN}", "call": staticmethod(call), "data": data, "proc": proc})
    proc.terminate()
    proc.wait(timeout=10)


def steady_room_wav(path):
    """Ten seconds of steady low-level noise plus a quiet tone (about -38 dBFS): a stable, non-clipping microphone.
    Chromium's built-in fake microphone emits full-scale beeps, which ARGUS correctly reports as clipping."""
    import math, random, struct, wave
    rng = random.Random(1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(b"".join(struct.pack("<h", int(32767 * (0.012 * math.sin(2 * math.pi * 440 * i / 48000) + rng.gauss(0, 0.006))))
                               for i in range(480000)))
    return path


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    from playwright.sync_api import sync_playwright
    found = glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome")
    exe = os.environ.get("ARGUS_CHROME") or (found[0] if found else None)
    wav = steady_room_wav(tmp_path_factory.mktemp("audio") / "room.wav")
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=exe, args=["--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                                                          "--disable-component-update", "--disable-background-networking",
                                                          f"--use-file-for-fake-audio-capture={wav}"])
        yield b
        b.close()


@pytest.fixture
def page(browser, service):
    ctx = browser.new_context(viewport={"width": 1366, "height": 768}, accept_downloads=True)
    ctx.add_init_script(INSTRUMENT)
    p = ctx.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    # HTTP 4xx answers the app handles (a refused sign-in, a missing permission) are logged by the browser; they are not script errors
    p.on("console", lambda m: p.errors.append(m.text) if m.type == "error" and "favicon" not in m.text and "Failed to load resource" not in m.text else None)
    service.call("/api/session/withdraw", {})                       # start every test from a clean service
    p.goto(service.url)
    p.wait_for_selector("#start-demo")
    assert "token" not in p.url, "the launch key is removed from the address bar"
    yield p
    assert p.errors == [], p.errors
    ctx.close()


def wait_js(page, expr, timeout=20.0):
    """Polls an expression from outside the page: the app's CSP (correctly) forbids eval inside it."""
    end = time.time() + timeout
    while time.time() < end:
        if page.evaluate(expr):
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"condition never became true: {expr}")


def state(page):
    return page.evaluate("window.__argusState().snapshot.state")


def answer_until(page, selector, timeout=70, on_review=None):
    end = time.time() + timeout
    while time.time() < end:
        if page.locator(selector).count():
            return
        if on_review and page.locator("#baseline-review").count():
            on_review()
        elif page.locator("#choices button").count():
            page.locator("#choices button").first.click()
        page.wait_for_timeout(150)
    raise AssertionError(f"{selector} never appeared; state={state(page)}")


def download(page, button):
    with page.expect_download() as dl:
        page.click(button)
    path = Path(dl.value.path())
    return dl.value.suggested_filename, path.read_bytes()


def test_demo_face_lost_retry_review_exports_and_history(page, service):
    page.select_option("#demo-template", "e2e-short")
    page.select_option("#demo-scenario", "face_lost")
    page.click("#start-demo")
    page.wait_for_selector("#traces canvas")
    assert page.locator(".pill.sim").count() >= 1 and page.locator("#devices").inner_text().count("(simulated)") == 3
    # 1366x768: prompt, countdown, session controls and Withdraw are on screen without scrolling
    assert page.evaluate("document.documentElement.scrollHeight <= innerHeight && document.documentElement.scrollWidth <= innerWidth")
    for sel in ("#task", "#countdown", "#pause", "#skip", "#finish", "#withdraw", "#traces"):
        box = page.locator(sel).bounding_box()
        assert box and box["y"] >= 0 and box["y"] + box["height"] <= 768 and box["x"] + box["width"] <= 1366, sel
    page.wait_for_selector("#baseline-review", timeout=15000)
    text = page.locator("#baseline-review").inner_text()
    assert "No face was tracked" in text and "Kept as measured: Pulse + motion, Microphone" in text
    assert page.locator("#baseline-review [data-weak]").count() == 1
    page.click("#baseline-retry")
    wait_js(page, "document.querySelector('#phase')?.textContent.includes('retry')")
    assert "Re-measuring: camera" in page.locator("#prompt").inner_text()
    answer_until(page, "#timeline")
    names = page.locator("#timeline button span:first-child").all_inner_texts()
    assert names == ["Quiet baseline", "Quiet baseline (retry 1: camera)", "Neutral speech", "Memory cue", "Timed arithmetic", "Recognition", "Recovery"]
    doc = service.call("/api/document")
    assert doc["baselines"]["quiet_rest"]["eye_opening"]["events"] == [1] and doc["baselines"]["quiet_rest"]["audio_level"]["events"] == [0]

    # linked review: selecting an event zooms every chart to the same window and shows its numbers
    page.locator("#timeline button", has_text="Timed arithmetic").click()
    page.wait_for_selector("#event-detail")
    assert page.locator("#review-traces canvas").count() == 4
    ev = next(e for e in doc["events"] if e["name"] == "Timed arithmetic")
    shown = page.locator("#event-detail tr[data-feature=pulse_rate] td[data-change]").inner_text().replace("\u2212", "-")
    assert float(shown.replace("+", "").replace("±", "")) == pytest.approx(ev["measurements"]["pulse_rate"]["change"], abs=0.051)
    page.locator("#timeline button", has_text="Quiet baseline").first.click()
    assert "No face was tracked" in page.locator("#event-detail tr[data-feature=eye_opening]").inner_text()
    page.get_by_role("button", name="Explain Eye opening").click()
    drawer = page.locator("#explain").inner_text().lower()
    assert "excluded and why" in drawer and "no face was tracked" in drawer and "cannot establish intent" in drawer
    page.keyboard.press("Escape")
    assert page.locator("#explain").count() == 0
    # replay: scrubbing and playing move one cursor; no device is opened
    page.locator("#timeline button", has_text="Timed arithmetic").click()
    page.click("#play")
    page.wait_for_timeout(700)
    t1 = page.locator("#cursor-time").inner_text()
    page.click("#play")
    assert t1 != "00:00 / " + t1.split(" / ")[1] and page.evaluate("window.__gum.length") == 0

    # exports agree with what is on screen
    name, body = download(page, "#export-csv")
    assert name.startswith("ARGUS-SIMULATED-") and name.endswith(".csv")
    rows = list(csv.DictReader(io.StringIO(body.decode())))
    row = next(r for r in rows if r["event"] == "Timed arithmetic" and r["feature"] == "pulse_rate")
    assert row["source"] == "simulated" and float(row["change"]) == ev["measurements"]["pulse_rate"]["change"]
    name, body = download(page, "#export-json")
    assert json.loads(body)["events"] == doc["events"] and json.loads(body)["session"]["simulated"] is True
    name, body = download(page, "#export-pdf")
    assert body[:4] == b"%PDF" and "SIMULATED" in name
    name, body = download(page, "#export-csv-v01")
    assert body.decode().splitlines()[0].startswith("source,event,start_s,duration_s,pulse_delta_bpm")

    # explicit save -> encrypted history; a simulated session is never listed as live history
    page.click("#save-history")
    page.wait_for_selector(".pill.ok:has-text('Saved')")
    page.get_by_role("button", name="History & settings").click()
    page.wait_for_selector("#history-table")
    assert "Nothing saved" in page.locator("#history-table").inner_text()
    page.check("#show-sim")
    page.wait_for_selector("#history-table .pill.sim")
    assert b"E2E short" not in (service.data / "history.db").read_bytes()
    page.locator("#history-table button", has_text="Delete").click()
    wait_js(page, "document.querySelector('#history-table').innerText.includes('Nothing saved')")


def to_device_check(page, channels=("camera", "audio", "pulse")):
    page.select_option("#live-template", "e2e-short")
    page.fill("#pseudonym", "P-E2E")
    page.click("#start-live")
    page.wait_for_selector("#grant")
    assert page.evaluate("window.__gum.length") == 0 and page.locator("#grant").is_disabled(), "before consent: configuration only"
    for ch in ("camera", "audio", "pulse"):
        page.set_checked(f"#use-{ch}", ch in channels)
    assert page.locator("#opt-transcription").is_disabled(), "no local speech model: the option is off and says why"
    page.check("#agree")
    page.click("#grant")
    page.wait_for_selector("#begin")


def test_live_fake_devices_no_face_no_usb_then_report(page, service):
    to_device_check(page)
    page.wait_for_selector("[data-channel=audio][data-status=ok]", timeout=15000)
    page.wait_for_selector("[data-channel=camera][data-status=limited]", timeout=20000)      # test pattern: no face to track
    page.wait_for_selector("[data-channel=camera] >> text=No face was tracked", timeout=20000)
    assert page.locator("[data-channel=pulse]").get_attribute("data-status") == "unavailable"   # no USB sensor
    assert sorted(page.evaluate("window.__tracks()")) == ["audio:live", "video:live"]
    assert page.locator(".pill.rec").inner_text().startswith("Capture active")
    page.wait_for_selector("#begin >> text=Continue with 1 of 3 inputs", timeout=20000)
    page.click("#begin")
    try:
        page.wait_for_selector("#baseline-review", timeout=20000)
    except Exception:
        raise AssertionError(json.dumps(service.call("/api/state")["snapshot"])[:1500])
    text = page.locator("#baseline-review").inner_text()
    assert "Kept as measured: Microphone" in text and "No face was tracked" in text and "No device is connected" in text
    def carry_on():                                   # the panel can close between seeing it and clicking it
        try:
            page.locator("#baseline-continue").click(timeout=1500)
        except Exception:
            pass
    carry_on()
    answer_until(page, "#timeline", on_review=carry_on)
    assert page.evaluate("window.__tracks().every(t => t.endsWith(':ended'))"), "devices are released when the session ends"
    assert page.locator(".pill.rec").count() == 0
    doc = service.call("/api/document")
    assert doc["session"]["source_mode"] == "live" and doc["session"]["pseudonym"] == "P-E2E" and doc["consent"]["channels"] == ["pulse", "camera", "audio"]
    assert doc["devices"]["audio"]["adapter"] == "webview-microphone" and doc["devices"]["audio"]["sample_rate_hz"] in (44100, 48000)
    assert doc["devices"]["camera"]["stats"]["count"] > 30 and doc["devices"]["camera"]["processing_latency_ms"]["median"] < 500
    assert doc["baselines"]["quiet_rest"]["audio_level"]["status"] == "ok"
    arith = next(e for e in doc["events"] if e["name"] == "Timed arithmetic")["measurements"]
    assert arith["audio_level"]["change"] is not None and arith["eye_opening"]["value"] is None and arith["pulse_rate"]["value"] is None
    assert arith["eye_opening"]["reason"] == "no_face" or arith["eye_opening"]["underlying"] == "no_face"
    assert arith["pulse_rate"]["reason"] == "no_device" or arith["pulse_rate"]["underlying"] == "no_device"
    assert not any(k in json.dumps(doc) for k in ("jpeg", "pcm", "raw_audio")), "only derived values are kept"
    name, body = download(page, "#export-pdf")
    assert name.startswith("ARGUS-live-") and body[:4] == b"%PDF"
    assert page.locator("#save-history").is_disabled(), "the participant did not opt in to saving"
    page.click("#discard")
    page.wait_for_selector("#start-demo")
    assert service.call("/api/state")["snapshot"]["session"] is None


def test_live_withdraw_mid_retry_and_hidden_window(page, service):
    to_device_check(page, channels=("camera", "audio"))
    page.wait_for_selector("[data-channel=audio][data-status=ok]", timeout=15000)
    page.click("#begin")
    page.wait_for_selector("#task")
    # hide the window during live capture: capture stops and only an explicit Resume restarts it
    page.evaluate("Object.defineProperty(document, 'hidden', {get: () => true, configurable: true}); document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_selector("text=Capture stopped because this window was hidden")
    assert page.evaluate("window.__tracks().every(t => t.endsWith(':ended'))") and state(page) == "paused"
    assert page.locator(".pill.rec").count() == 0
    page.wait_for_timeout(1200)
    assert state(page) == "paused", "nothing resumes by itself"
    page.evaluate("Object.defineProperty(document, 'hidden', {get: () => false, configurable: true})")
    page.get_by_role("button", name="Resume capture").click()
    page.wait_for_selector(".pill.rec")
    wait_js(page, "window.__tracks().filter(t => t.endsWith(':live')).length === 2")       # both devices restart, on request only
    assert sorted(t for t in page.evaluate("window.__tracks()") if t.endswith(":live")) == ["audio:live", "video:live"]
    page.wait_for_selector("#baseline-review", timeout=25000)
    page.click("#baseline-retry")
    wait_js(page, "document.querySelector('#phase')?.textContent.includes('retry')")
    page.wait_for_timeout(1500)
    assert service.call("/api/state")["snapshot"]["sample_count"] > 10

    page.click("#withdraw")                                                  # one action

    page.wait_for_selector("#start-demo")
    assert page.evaluate("window.__tracks().every(t => t.endsWith(':ended'))"), "camera and microphone are released"
    assert page.locator(".pill.rec").count() == 0 and page.locator("#withdraw").count() == 0
    assert "cannot be recalled" in page.locator(".banner.info, .toast").first.inner_text()
    snap = service.call("/api/state")["snapshot"]
    assert snap["state"] == "withdrawn" and snap["session"] is None and snap["capture_active"] is False
    assert "error" in service.call("/api/document") and "error" in service.call("/api/export/json")
    assert page.evaluate("(() => { const s = window.__argusState(); return Object.keys(s.series).length === 0 && s.doc === null; })()")
    page.wait_for_timeout(1000)                                              # late frames or blocks do not bring anything back
    assert service.call("/api/state")["snapshot"]["session"] is None
    assert not (service.data / "history.db").exists() or service.call("/api/history?simulated=true")["sessions"] == []
    assert list((service.data / "tmp").glob("*")) == [] if (service.data / "tmp").exists() else True


def test_import_v01_participant_view_builder_and_accessibility(page, service, browser):
    page.set_input_files("#import-file", str(FIX / "v01-demo-export.json"))
    page.wait_for_selector("#timeline")
    assert page.locator("header .pill", has_text="Imported report").count() == 1 and page.locator(".pill.sim").count() >= 1
    assert page.locator("#timeline button").count() == 6 and page.locator("#save-history").count() == 0
    assert page.evaluate("window.__gum.length") == 0 and service.call("/api/session/begin", {})["error"]["code"] in ("bad_state", "bad_transition")
    page.click("#discard")
    page.wait_for_selector("#start-demo")

    # builder: a hostile template is rejected, an edited one is saved and runs
    page.get_by_role("button", name="Session builder").click()
    page.wait_for_selector("#valid")
    bad = dict(SHORT, id="evil", steps=[dict(SHORT["steps"][0], prompt="<script>alert(1)</script>")])
    page.set_input_files("#template-file", {"name": "evil.json", "mimeType": "application/json", "buffer": json.dumps(bad).encode()})
    page.wait_for_selector(".toast.error:has-text('Template rejected')")
    page.click("#new-template")
    page.fill("#tpl-name", "Two step check")
    wait_js(page, "document.querySelector('#est-duration')?.textContent.includes('1 min 20 s')")
    page.click("#add-step")
    wait_js(page, "document.querySelector('#est-duration')?.textContent.includes('1 min 35 s')")
    page.click("#save-template")
    page.wait_for_selector(".toast.ok:has-text('Saved')")
    assert any(t["id"] == "two-step-check" and t["steps"] == 3 for t in service.call("/api/templates")["templates"])

    # participant view: prompt, timer and withdraw only; withdrawing there stops the session everywhere
    page.get_by_role("button", name="Home").click()
    page.select_option("#demo-template", "e2e-short")
    page.click("#start-demo")
    page.wait_for_selector("#traces canvas")
    part = page.context.new_page()
    part.goto(f"{service.base}/#token={TOKEN}&view=participant")
    part.wait_for_selector("#p-task")
    wait_js(part, "document.querySelector('#p-task').textContent === 'Rest quietly'")
    assert part.locator("canvas").count() == 0 and part.locator("#p-countdown").count() == 1 and part.locator("nav").count() == 0
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement !== document.body"), "keyboard focus enters the page"
    part.wait_for_selector("#p-choices button", timeout=30000)
    part.keyboard.press("Tab")
    part.locator("#p-choices button").first.click()
    wait_js(part, "document.querySelector('#p-guide').textContent.includes('Answer recorded')")
    part.click("#p-withdraw")
    wait_js(part, "document.querySelector('#p-task').textContent === 'You have withdrawn'")
    page.wait_for_selector("#start-demo")
    assert state(page) == "withdrawn"
    part.close()

    # accessibility settings apply to the whole app and persist in the service
    page.get_by_role("button", name="History & settings").click()
    page.check("#set-contrast")
    page.check("#set-motion")
    wait_js(page, "document.documentElement.classList.contains('contrast') && document.documentElement.classList.contains('calm')")
    page.locator("#set-scale").fill("150")
    wait_js(page, "document.documentElement.style.fontSize === '150%'")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "no sideways scrolling at 150%"
    assert service.call("/api/settings")["high_contrast"] is True
    page.click("#run-diag")
    page.wait_for_selector("#diag-out")
    for k, v in {"high_contrast": False, "reduced_motion": False, "ui_scale": 100}.items():
        service.call("/api/settings", {k: v}, method="PUT")
