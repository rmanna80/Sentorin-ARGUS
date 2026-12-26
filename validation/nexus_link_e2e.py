"""ARGUS and NEXUS together: a simulated interview for a NEXUS case, its record sent from the ARGUS page to a real
NEXUS, and what NEXUS then holds. Also tries the things that must be refused.

Needs a NEXUS test stack on this computer (in the NEXUS repository: scripts/e2e_stack.sh start) and the interview
assets (sim_assets.py). Nothing here uses a real case, person or device.

    python validation/nexus_link_e2e.py [--skip-interview]      # NEXUS at http://127.0.0.1:8000, web at :3000
"""
import copy
import glob
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, WORK, save                              # noqa: E402

NEXUS = os.environ.get("NEXUS_URL", "http://127.0.0.1:8000")
WEB = os.environ.get("NEXUS_WEB_URL", "http://localhost:3000")
EMAIL = os.environ.get("E2E_EMAIL", "investigator@e2e.local")
PASSWORD = os.environ.get("E2E_PASSWORD", "E2e-Investigator-Pass-1")        # the throwaway account NEXUS's own e2e stack creates
OUT = WORK / "nexus-link"
RUN = OUT / "interview"
checks: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = ""):
    checks.append((name, bool(ok), detail))
    print(("ok   " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""), flush=True)


def nx(method: str, path: str, token: str = "", body=None, form: dict | None = None, file: tuple[str, bytes] | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    data = None
    if file is not None:
        b = "e2e" + hashlib.sha256(os.urandom(8)).hexdigest()[:16]
        parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in (form or {}).items()]
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="files"; filename="{file[0]}"\r\nContent-Type: application/json\r\n\r\n'.encode() + file[1] + b"\r\n")
        data = b"".join(parts) + f"--{b}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={b}"
    elif body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    req = urllib.request.Request(f"{NEXUS}/api/v1{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def wait_processed(token: str, evidence_id: str) -> dict:
    for _ in range(120):
        _, ev = nx("GET", f"/evidence/{evidence_id}", token)
        if ev.get("status") in ("completed", "requires_review", "failed"):
            return ev
        time.sleep(0.5)
    return ev


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    code, out = nx("POST", "/auth/login", body={"email": EMAIL, "password": PASSWORD})
    assert code == 200 and out.get("access_token"), f"cannot sign in to NEXUS at {NEXUS}: {code} {out}"
    token = out["access_token"]
    tag = time.strftime("%H%M%S")
    _, case = nx("POST", "/cases", token, body={"case_number": f"LINK-{tag}", "title": "ARGUS link check (fictional)"})
    _, other = nx("POST", "/cases", token, body={"case_number": f"LINK-{tag}-B", "title": "Another case (fictional)"})
    code, ref = nx("GET", f"/cases/{case['id']}/argus-reference", token)
    check("NEXUS issues a case reference holding the number and ID only", code == 200 and set(ref) == {"schema", "case_id", "case_number", "instance", "issued_utc"})
    ref_file = OUT / "case-reference.json"
    ref_file.write_text(json.dumps(ref))

    if "--skip-interview" not in sys.argv:
        env = {**os.environ, "ARGUS_SIM_NEXUS": json.dumps({"address": NEXUS, "email": EMAIL, "case_reference_file": str(ref_file)}),
               "ARGUS_SIM_NEXUS_PASSWORD": PASSWORD}
        r = subprocess.run([sys.executable, "-I", str(ROOT / "validation" / "sim_interview.py"), str(RUN)], env=env, capture_output=True, text=True, timeout=600)
        print(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-400:])
    timing = json.loads((RUN / "timing.json").read_text())
    sent = timing.get("nexus") or {}
    check("the ARGUS page reported the record as filed", bool(sent.get("done")) and not sent.get("error"), json.dumps(sent))
    check("the password field was emptied after sending", sent.get("password_field_after") == "")
    record = json.loads((RUN / "interview-record.json").read_text())

    _, listing = nx("GET", f"/evidence?case_id={case['id']}", token)
    items = listing.get("items", [])
    check("exactly one item arrived in the case", len(items) == 1, str(len(items)))
    ev = wait_processed(token, items[0]["id"])
    md = next((m["data"] for m in ev.get("metadata", []) if m["source"] == "argus_interview_record"), None)
    check("NEXUS read it as an interview record with nothing to review", ev.get("status") == "completed" and (ev.get("document") or {}).get("doc_type") == "interview_record",
          f"{ev.get('status')}: {ev.get('status_detail')}")
    check("what NEXUS holds is what ARGUS showed in its preview", md is not None and md["sealed"] and len(md["prompts"]) == len(record["prompts"])
          and [n["text"] for n in md["notes"]] == [n["text"] for n in record["notes"]] and md["case_reference"]["case_number"] == ref["case_number"])
    blob = json.dumps(ev)
    check("no measurement reached NEXUS", not any(w in blob for w in ("pulse_rate", "eye_opening", "bpm", "signal_summary", "latency_s", '"measurements"')))
    check("custody shows who filed it and how", ev.get("acquisition", {}).get("acquired_by") == "Det. E2E" and "no measurements" in ev.get("acquisition", {}).get("method", ""))
    nx("POST", "/analysis/comprehensive", token, body={"case_id": case["id"]})
    tl = {}
    for _ in range(240):
        _, st = nx("GET", f"/analysis/comprehensive?case_id={case['id']}", token)
        if st.get("status") in ("succeeded", "failed"):
            break
        time.sleep(0.5)
    _, tl = nx("GET", f"/timelines?case_id={case['id']}", token)
    sessions = [e for e in tl.get("events", []) if e["kind"] == "interview_session"]
    check("the interview is on the case timeline once, with its start and end", len(sessions) == 1 and sessions[0]["start_utc"][:16] == record["session"]["began_utc"][:16]
          and bool(sessions[0]["end_utc"]), json.dumps(sessions)[:300])
    _, fs = nx("GET", f"/findings?case_id={case['id']}&limit=200", token)
    check("analysis produced no finding about pulse, stress or truthfulness", not [f for f in fs.get("items", []) if any(
        w in (f["title"] + " " + f["description"]).lower() for w in ("pulse", "stress", "truth", "deception", "lying"))])

    # --- what must be refused -------------------------------------------------------------------------------
    def reseal(rec):
        body = {k: v for k, v in rec.items() if k != "integrity"}
        rec["integrity"]["digest"] = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        return rec

    def try_upload(case_id, rec, name):
        _, out = nx("POST", "/evidence/upload", token, form={"case_id": case_id}, file=(name, json.dumps(rec).encode()))
        return (out.get("items") or [{}])[0]

    wrong = try_upload(other["id"], record, "record-for-other-case.json")
    check("the same record is refused in another case", wrong.get("accepted") is False and "different case" in wrong.get("status_detail", ""), json.dumps(wrong)[:200])
    with_numbers = copy.deepcopy(record)
    with_numbers["prompts"][3]["measurements"] = {"pulse_rate": {"value": 91.0, "change": 7.5}}
    refused = try_upload(case["id"], reseal(with_numbers), "record-with-measurements.json")
    check("a record carrying measurements is refused", refused.get("accepted") is False and "measurement data" in refused.get("status_detail", ""), json.dumps(refused)[:200])
    practice = copy.deepcopy(record)
    practice["session"]["source"] = "simulated"
    p = try_upload(case["id"], reseal(practice), "practice.json")
    check("a practice session is refused in a real case", p.get("accepted") is False and "practice session" in p.get("status_detail", ""))
    _, listing2 = nx("GET", f"/evidence?case_id={case['id']}", token)
    check("none of the refused files was stored", len(listing2.get("items", [])) == 1)

    # --- the NEXUS screens ----------------------------------------------------------------------------------
    from playwright.sync_api import sync_playwright
    chrome = os.environ.get("ARGUS_CHROME") or glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome")[0]
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=chrome, args=["--no-sandbox", "--disable-component-update", "--disable-background-networking"])
        page = b.new_context(viewport={"width": 1500, "height": 950}).new_page()
        page.goto(f"{WEB}/login")
        page.fill('input[type="email"]', EMAIL); page.fill('input[type="password"]', PASSWORD); page.keyboard.press("Enter")
        page.wait_for_url(lambda u: "/login" not in u, timeout=30000)
        page.goto(f"{WEB}/cases/{case['id']}/evidence/{items[0]['id']}")
        page.wait_for_selector('[data-testid="interview-record"]', timeout=30000)
        text = page.inner_text('[data-testid="interview-record"]')
        check("the NEXUS evidence page shows the prompts, the note and the consent", "Did you travel here by car today?" in text and "door opened in the corridor" in text
              and "digest matches" in text and "no pulse, face or voice measurement" in text)
        page.screenshot(path=str(OUT / "nexus-interview-record.png"), full_page=True)
        page.goto(f"{WEB}/cases/{case['id']}/timeline")
        page.wait_for_selector("text=interview session", timeout=30000)
        page.screenshot(path=str(OUT / "nexus-timeline.png"))
        page.goto(f"{WEB}/cases/{case['id']}/evidence")
        page.wait_for_selector('[data-testid="argus-panel"]', timeout=30000)
        with page.expect_download() as dl:
            page.click("text=Download case reference for ARGUS")
        got = json.loads(Path(dl.value.path()).read_text())
        check("the case reference downloads from the NEXUS evidence page", got["case_id"] == case["id"] and dl.value.suggested_filename.startswith("nexus-case-reference-LINK-"))
        page.locator('[data-testid="argus-panel"]').scroll_into_view_if_needed()
        page.screenshot(path=str(OUT / "nexus-evidence-vault.png"))
        b.close()

    failed = [c for c in checks if not c[1]]
    save("nexus_link.json", {"checks": [{"name": n, "ok": ok} for n, ok, _ in checks], "failed": len(failed)})
    print(f"\n{len(checks) - len(failed)} of {len(checks)} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
