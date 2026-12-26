"""The real face model, through the real capture path, on a scripted camera video.

Chromium's fake camera plays a Motion-JPEG built by tests/camera_video.py: a real face (Matplotlib's bundled
sample portrait) that is present, absent, doubled or darkened on a schedule. The page captures it like any
webcam, sends frames to the service, and MediaPipe FaceMesh tracks it. This verifies the software path end
to end. It is a picture of a face, not a person at a webcam: it is not physical-device verification.

Run:  python -m pytest -m browser tests/test_browser_face.py
"""
import contextlib
import glob
import json
import os
import time
from pathlib import Path
import pytest
import camera_video
from test_browser import INSTRUMENT, SHORT, TOKEN, answer_until, download, service, state, steady_room_wav, wait_js  # noqa: F401

pytestmark = pytest.mark.browser


@contextlib.contextmanager
def camera(tmp_path, service, segments):
    """A browser whose webcam plays `segments`. The video starts from its first frame when the camera is opened."""
    pytest.importorskip("matplotlib")
    from playwright.sync_api import sync_playwright
    video = camera_video.build(tmp_path / "camera.mjpeg", segments)
    wav = steady_room_wav(tmp_path / "room.wav")
    found = glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome")
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=os.environ.get("ARGUS_CHROME") or (found[0] if found else None),
                               args=["--no-sandbox", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                                     "--disable-component-update", "--disable-background-networking",
                                     f"--use-file-for-fake-video-capture={video}", f"--use-file-for-fake-audio-capture={wav}"])
        ctx = b.new_context(viewport={"width": 1366, "height": 768}, accept_downloads=True)
        ctx.add_init_script(INSTRUMENT)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        service.call("/api/session/withdraw", {})
        page.goto(service.url)
        page.wait_for_selector("#start-demo")
        try:
            yield page
            assert errors == [], errors
        finally:
            b.close()
            video.unlink(missing_ok=True)


def open_camera(page, channels=("camera", "audio")):
    page.select_option("#live-template", "e2e-short")
    page.click("#start-live")
    page.wait_for_selector("#grant")
    for ch in ("camera", "audio", "pulse"):
        page.set_checked(f"#use-{ch}", ch in channels)
    page.check("#agree")
    page.click("#grant")
    started = time.time()                       # the scripted video starts (about) now
    page.wait_for_selector("#begin")
    return started


def face(page):
    return page.evaluate("(() => { const f = window.__argusState().face; return f && {count: f.count, gate: f.gate, eye: f.eye, mouth: f.mouth, "
                         "yaw: f.yaw, brow: f.brow, mouth_w: f.mouth_w, lip_h: f.lip_h, jaw: f.jaw, gaze_h: f.gaze_h, gaze_v: f.gaze_v, "
                         "iris: f.faces[0] && f.faces[0].iris ? f.faces[0].iris.length : 0, measures: f.faces[0] && f.faces[0].measures ? Object.keys(f.faces[0].measures) : [], "
                         "faces: f.faces.length, contours: f.faces[0] && f.faces[0].contours ? Object.keys(f.faces[0].contours).length : 0, "
                         "box: f.faces[0] && f.faces[0].box}; })()")


def wait_track(page, track, faces, timeout=20.0):
    wait_js(page, f"(() => {{ const el = document.querySelector('#camera-view'); return el && el.dataset.track === '{track}' && el.dataset.faces === '{faces}'; }})()", timeout)


def test_face_is_tracked_and_each_gate_is_shown_with_its_reason(tmp_path, service):
    with camera(tmp_path, service, [(8, "face"), (6, "empty"), (6, "two"), (6, "dark"), (40, "face")]) as page:
        open_camera(page)
        # --- one face: tracked, drawn, measured ---------------------------------------------------------
        wait_track(page, "ok", 1)
        f = face(page)
        assert f["count"] == 1 and f["gate"] is None and f["contours"] == 8 and f["faces"] == 1
        assert 0.15 < f["eye"] < 0.45 and 0 <= f["mouth"] < 0.3 and abs(f["yaw"]) < 25
        x0, y0, x1, y1 = f["box"]
        assert 0.25 < (x0 + x1) / 2 < 0.75 and 0.15 < x1 - x0 < 0.6, "the box sits on the face in the middle of the frame"
        page.wait_for_selector("[data-channel=camera][data-status=ok]", timeout=15000)
        assert "Tracking one face" in page.locator("#camera-view").inner_text()
        # facial movement: measured from the same landmarks, drawn, and shown as plain numbers
        assert 0.15 < f["brow"] < 0.5 and 0.35 < f["mouth_w"] < 0.9 and 0.05 < f["lip_h"] < 0.4 and 0.5 < f["jaw"] < 1.1
        assert abs(f["gaze_h"]) < 0.25 and abs(f["gaze_v"]) < 0.25 and f["iris"] == 2
        assert {"brow_a", "brow_b", "mouth_w", "jaw", "lid_a", "lip_gap"} <= set(f["measures"])
        readout = page.locator("#movement-readout").inner_text()
        assert all(w in readout for w in ("brow", "mouth width", "lip height", "jaw", "gaze"))
        ink = page.evaluate("(() => { const c = document.querySelector('#camera-view canvas'); const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;"
                            " let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 200 && d[i + 1] > 180 && d[i] < 140) n++; return n; })()")
        assert ink > 300, "landmark contours are actually painted over the preview"
        # --- no face -----------------------------------------------------------------------------------
        wait_track(page, "limited", 0)
        assert "No face in view" in page.locator("#camera-view").inner_text() and face(page)["faces"] == 0
        page.wait_for_selector("[data-channel=camera] >> text=No face was tracked", timeout=15000)
        # --- a second face: boxes only, readings suppressed -------------------------------------------------
        wait_track(page, "limited", 2)
        f = face(page)
        assert f["gate"] == "multiple_faces" and f["eye"] is None and f["faces"] == 2 and f["contours"] == 0
        assert f["brow"] is None and f["gaze_h"] is None and f["iris"] == 0 and page.locator("#movement-readout").count() == 0
        assert "2 faces in view: readings suppressed" in page.locator("#camera-view").inner_text()
        page.wait_for_selector("[data-channel=camera] >> text=More than one face", timeout=15000)
        # --- too dark: a face is found but the reading is withheld -----------------------------------------
        wait_js(page, "(() => { const f = window.__argusState().face; return f && f.gate === 'low_light'; })()")
        assert "too dark" in page.locator("#camera-view").inner_text()
        # --- back to normal, then withdraw: nothing of the face remains anywhere ---------------------------
        wait_track(page, "ok", 1)
        page.wait_for_selector("[data-channel=camera][data-status=ok]", timeout=15000)
        health = service.call("/api/state")["snapshot"]["channels"]["camera"]["health"]
        assert 8 <= health["rate_hz"] <= 20 and health["newest_data_age_ms"] < 1500
        page.click("#withdraw")
        page.wait_for_selector("#start-demo")
        assert page.evaluate("window.__argusState().face === null && window.__tracks().every(t => t.endsWith(':ended'))")
        assert service.call("/api/state")["snapshot"]["session"] is None


def test_acceptance_lost_face_then_camera_only_retry_with_the_real_model(tmp_path, service):
    """Brief, section 8, in the real path: stable microphone, a face that is temporarily lost, no USB sensor."""
    with camera(tmp_path, service, [(9, "face"), (14, "empty"), (70, "face")]) as page:
        started = open_camera(page, channels=("camera", "audio", "pulse"))
        page.wait_for_selector("[data-channel=camera][data-status=ok]", timeout=15000)
        page.wait_for_selector("[data-channel=audio][data-status=ok]", timeout=15000)
        assert page.locator("[data-channel=pulse]").get_attribute("data-status") == "unavailable"
        page.wait_for_timeout(max(0, int(1000 * (started + 7.0 - time.time()))))     # begin ~2 s before the face leaves
        page.click("#begin")
        page.wait_for_selector("#toggle-camera")
        assert page.locator("#camera-view.stack, #camera-view").count() == 1, "the live console shows the tracker too"
        assert page.locator("#traces [data-feature=brow_height]").count() == 0
        page.click("#toggle-movement")
        for fid in ("brow_height", "mouth_width", "lip_height", "jaw_drop", "gaze_h", "gaze_v", "head_motion"):
            page.wait_for_selector(f"#traces [data-feature={fid}]")
        page.wait_for_selector("#baseline-review", timeout=20000)
        text = page.locator("#baseline-review").inner_text()
        assert "Kept as measured: Microphone" in text and "No face was tracked" in text and "No device is connected" in text
        before = service.call("/api/document")["baselines"]["quiet_rest"]
        assert before["audio_level"]["status"] == "ok" and before["eye_opening"]["status"] == "insufficient"
        assert next(iter(before["eye_opening"]["rejections"])) == "no_face"
        # the face comes back; retry the camera only (leave the pulse sensor out)
        wait_track(page, "ok", 1, timeout=30)
        page.wait_for_selector("#devices [data-channel=camera][data-status=ok]", timeout=15000)
        page.locator("#baseline-review [data-weak=pulse] input").uncheck()
        page.click("#baseline-retry")
        wait_js(page, "document.querySelector('#phase')?.textContent.includes('retry')")
        assert "Re-measuring: camera" in page.locator("#prompt").inner_text()

        def carry_on():
            try:
                page.locator("#baseline-continue").click(timeout=1500)
            except Exception:
                pass
        answer_until(page, "#timeline", timeout=90, on_review=carry_on)
        doc = service.call("/api/document")
        q = doc["baselines"]["quiet_rest"]
        assert q["audio_level"] == before["audio_level"], "the microphone baseline is untouched by the camera retry"
        assert q["eye_opening"]["status"] == "ok" and q["eye_opening"]["events"] == [1] and q["eye_opening"]["attempts"] == 2
        assert 0.15 < q["eye_opening"]["value"] < 0.45 and q["pulse_rate"]["value"] is None
        names = [e["name"] for e in doc["events"]]
        assert names[:2] == ["Quiet baseline", "Quiet baseline (retry 1: camera)"] and names[-1] == "Recovery"
        first = doc["events"][0]["measurements"]["eye_opening"]
        assert first["value"] is None and (first["reason"] == "no_face" or first["underlying"] == "no_face")
        arith = next(e for e in doc["events"] if e["name"] == "Timed arithmetic")["measurements"]
        assert arith["eye_opening"]["change"] is not None and abs(arith["eye_opening"]["change"]) < 0.08
        assert arith["audio_level"]["change"] is not None and arith["pulse_rate"]["value"] is None
        # facial movement on a still picture: measured, compared with the retried baseline, and close to no change
        for fid, limit in (("brow_height", 0.04), ("mouth_width", 0.05), ("lip_height", 0.04), ("jaw_drop", 0.05), ("gaze_h", 0.08), ("gaze_v", 0.08)):
            assert q[fid]["status"] == "ok" and q[fid]["events"] == [1], fid
            assert arith[fid]["change"] is not None and abs(arith[fid]["change"]) < limit, (fid, arith[fid]["change"])
        assert arith["head_motion"]["value"] is not None and arith["head_motion"]["value"] < 4.0, "a still picture barely moves"
        assert doc["events"][0]["measurements"]["brow_height"]["value"] is None
        page.locator("#timeline button", has_text="Timed arithmetic").click()
        page.wait_for_selector("#movement-group")
        assert "No expression or feeling is named" in page.locator("#movement-group").inner_text()
        assert page.locator("#event-detail tr[data-feature=brow_height] [data-change]").inner_text().strip()[0] in "+-−±"
        assert doc["devices"]["camera"]["processing_latency_ms"]["median"] < 400
        blob = json.dumps(doc)
        assert not any(w in blob.lower() for w in ("emotion", "angry", "afraid", "nervous", "happy", "surprise", "smile", "frown"))
        assert "contours" not in blob and "overlay" not in blob and '"box"' not in blob, "landmarks are display-only and never reach the report"
        name, body = download(page, "#export-pdf")
        assert body[:4] == b"%PDF" and name.startswith("ARGUS-live-")
        assert page.evaluate("window.__tracks().every(t => t.endsWith(':ended'))")
