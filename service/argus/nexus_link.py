"""The link to SENTORIN NEXUS: an interview record, and nothing else.

What crosses: when the interview happened, which protocol was used, what was asked, what was answered, the consent
that was recorded, pauses, and the operator's notes. What never crosses: any pulse, face or voice measurement, any
comparison with a baseline, any latency, any count, any sentence written from those. A change in a signal cannot
show whether someone is truthful, and a case file is where such a number would be read as if it could.

The record is built from a whitelist: a field is in it because this module names it, never because the session
document happens to hold it. `MEASUREMENT_KEYS` is the same list NEXUS refuses at its door.

Sending is always an operator's explicit action for one session (see `send`). Nothing here runs on its own.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request

RECORD_SCHEMA, RECORD_VERSION = "argus.interview-record", 1
CASE_REF_SCHEMA = "nexus.case-reference"
STATEMENT = ("Interview record: what was asked, answered and noted, and when. It holds no pulse, face or voice measurement. "
             "ARGUS measurements cannot show whether a person is truthful, and none are part of this record.")

# Never present at any depth of a record. NEXUS checks the same names on arrival.
MEASUREMENT_KEYS = frozenset({
    "measurements", "samples", "baselines", "baseline", "signal_summary", "features", "feature_set_version", "speech", "blinks",
    "narrative", "item_series", "latency_s", "voice_onset_latency_s", "speech_time_s", "pause_count", "value", "change", "coverage",
    "quality", "pulse_rate", "eye_opening", "mouth_opening", "audio_level", "speech_fraction", "hand_motion", "blink_rate",
    "head_yaw", "head_pitch", "devices", "comparison_baseline", "correct", "correct_answer", "markers", "model", "reasons",
})
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _text(v, limit: int) -> str:
    return " ".join(str(v if v is not None else "").split())[:limit]


def clean_case_reference(obj) -> dict:
    """A case reference issued by NEXUS, reduced to the four fields ARGUS keeps. It routes the record to the right
    case; it is not a credential and proves nothing about who issued it."""
    if not isinstance(obj, dict) or obj.get("schema") != CASE_REF_SCHEMA:
        raise ValueError("This is not a NEXUS case reference.")
    case_id = str(obj.get("case_id", ""))
    if not _ID.match(case_id):
        raise ValueError("The case reference has no usable case ID.")
    number = _text(obj.get("case_number"), 80)
    if not number:
        raise ValueError("The case reference has no case number.")
    return {"schema": CASE_REF_SCHEMA, "case_id": case_id, "case_number": number,
            "instance": _text(obj.get("instance"), 80), "issued_utc": _text(obj.get("issued_utc"), 40)}


def canonical(record: dict) -> bytes:
    body = {k: v for k, v in record.items() if k != "integrity"}
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def seal(record: dict) -> dict:
    record["integrity"] = {"algorithm": "sha256", "covers": "every other field, as canonical JSON (sorted keys, no spaces, UTF-8)",
                           "digest": hashlib.sha256(canonical(record)).hexdigest()}
    return record


def sealed_ok(record: dict) -> bool:
    integ = record.get("integrity") or {}
    return integ.get("algorithm") == "sha256" and secrets.compare_digest(str(integ.get("digest", "")), hashlib.sha256(canonical(record)).hexdigest())


def measurement_keys_in(obj, path: str = "") -> list[str]:
    """Paths of any measurement field inside `obj` (empty when the record is clean)."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            here = f"{path}.{k}" if path else str(k)
            if k in MEASUREMENT_KEYS:
                found.append(here)
            found += measurement_keys_in(v, here)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found += measurement_keys_in(v, f"{path}[{i}]")
    return found


class NotConsented(ValueError):
    """The participant did not agree to an interview record being filed with a case."""


def interview_record(doc: dict) -> dict:
    """Builds the record from a session document. Whitelist only. A session with a participant yields a record
    only when the participant said yes to one at consent; a practice run has no participant and is labelled as such."""
    s = doc.get("session") or {}
    if not s.get("simulated") and not (doc.get("consent") or {}).get("case_record"):
        raise NotConsented("The participant did not agree to an interview record being filed with a case, so none can be made for this session.")
    tpl = s.get("template") or {}
    answers = {t.get("event_index"): t for t in doc.get("task_results") or []}
    names = {}
    prompts = []
    for ev in doc.get("events") or []:
        idx = ev.get("index")
        names[idx] = _text(ev.get("name"), 120)
        paused = sum(max(0.0, (b if b is not None else a) - a) for a, b in ev.get("pauses") or [])
        t = answers.get(idx) or {}
        row = {"index": idx, "name": names[idx], "type": _text(ev.get("type"), 40), "prompt": _text(ev.get("prompt"), 2000),
               "start_s": ev.get("start_s"), "duration_s": ev.get("duration_s"), "status": _text(ev.get("status"), 40),
               "answered_aloud": bool(ev.get("spoken")), "paused_s": round(paused, 1)}
        if t:
            row["options_shown"] = [_text(o, 200) for o in t.get("options_displayed") or []]
            row["answer"] = None if t.get("answer") is None else _text(t.get("answer"), 500)
            row["answer_status"] = _text(t.get("status"), 40)
        prompts.append(row)
    notes = [{"t_s": a.get("t"), "prompt_index": a.get("event_index"), "prompt_name": names.get(a.get("event_index"), ""),
              "text": _text(a.get("text"), 2000)} for a in doc.get("annotations") or []]
    c = doc.get("consent") or {}
    ends = [ev.get("end_s") for ev in doc.get("events") or [] if ev.get("end_s") is not None]
    simulated = bool(s.get("simulated"))
    record = {
        "schema": RECORD_SCHEMA, "schema_version": RECORD_VERSION,
        "produced_by": {"app": "ARGUS", "version": _text(doc.get("app_version"), 20)},
        "statement": STATEMENT,
        "session": {"id": _text(s.get("id"), 40), "pseudonym": _text(s.get("pseudonym"), 40),
                    "source": "simulated" if simulated else _text(s.get("source_mode"), 20) or "live",
                    "protocol": {"id": _text(tpl.get("id"), 80), "name": _text(tpl.get("name"), 120), "version": tpl.get("version")},
                    "created_utc": _text(s.get("created_utc"), 40), "began_utc": _text(s.get("began_utc"), 40) or None,
                    "ended_utc": _text(s.get("ended_utc"), 40) or None, "length_s": round(max(ends), 1) if ends else None,
                    "state": _text(s.get("state"), 20)},
        "case_reference": s.get("case_reference") or None,
        "consent": {"agreed": bool(c.get("agreed")), "at_utc": _text(c.get("at_utc"), 40) or None,
                    "inputs_agreed": [_text(x, 20) for x in c.get("channels") or []], "raw_recording": bool(c.get("raw_recording")),
                    "transcription": bool(c.get("transcription")), "kept_after_session": bool(c.get("persistence")),
                    "record_for_case_agreed": bool(c.get("case_record"))},
        "prompts": prompts,
        "notes": notes,
    }
    leaked = measurement_keys_in(record)
    if leaked:                                              # a programming error, never a user's: fail loudly, send nothing
        raise RuntimeError(f"interview record would carry measurement fields: {leaked}")
    return seal(record)


def to_json(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True)


# ---------------------------------------------------------------------------------------------------------------
# Sending. One record, to an address the operator typed, after the operator pressed Send. The NEXUS password is
# used for one sign-in, held only in this call's memory, and never logged or stored.

class SendError(Exception):
    def __init__(self, message: str, code: str = "nexus_error"):
        super().__init__(message)
        self.code = code


def check_address(base_url: str) -> str:
    """NEXUS runs on this computer or on the department's own network. Plain http is accepted only for this
    computer; anything else must be https."""
    u = urllib.parse.urlsplit(str(base_url or "").strip())
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise SendError("Enter the NEXUS address as http://127.0.0.1:8000 or https://name-of-your-server.", "bad_address")
    host = u.hostname
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == "localhost"
    if u.scheme == "http" and not loopback:
        raise SendError("Plain http is only accepted for NEXUS on this computer. Use https for a server on your network.", "bad_address")
    return f"{u.scheme}://{u.netloc}{u.path.rstrip('/')}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):                    # a redirect could carry the sign-in somewhere else
        return None


def _call(opener, method: str, url: str, *, body: bytes | None = None, headers: dict | None = None, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})  # noqa: S310 (scheme checked in check_address)
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read(2_000_000)
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read(100_000) or b"{}").get("detail")
        except Exception:
            detail = None
        raise SendError(_text(detail, 300) if isinstance(detail, str) and detail else f"NEXUS answered {e.code}.",
                        {401: "nexus_sign_in", 403: "nexus_refused", 404: "nexus_not_found"}.get(e.code, "nexus_refused")) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise SendError("NEXUS could not be reached at that address.", "nexus_unreachable") from None
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        raise SendError("That address did not answer like NEXUS.", "nexus_unreachable") from None


def send(record: dict, *, base_url: str, email: str, password: str, mfa_code: str = "", case_id: str = "", filename: str,
         acquired_by: str = "", opener=None) -> dict:
    """Signs in to NEXUS and uploads this one record to its case as evidence. Returns what NEXUS filed it as."""
    base = check_address(base_url)
    ref = record.get("case_reference") or {}
    case_id = case_id or ref.get("case_id") or ""
    if not _ID.match(case_id):
        raise SendError("This session has no NEXUS case reference. Add one in setup, or enter the case ID.", "no_case")
    if not sealed_ok(record) or measurement_keys_in(record):
        raise SendError("The record failed its own check and was not sent.", "bad_record")
    opener = opener or urllib.request.build_opener(_NoRedirect())
    api = f"{base}/api/v1"
    js = {"Content-Type": "application/json"}
    out = _call(opener, "POST", f"{api}/auth/login", body=json.dumps({"email": email, "password": password}).encode(), headers=js)
    if out.get("mfa_required"):
        if not mfa_code:
            raise SendError("NEXUS asks for the code from your authenticator app as well.", "nexus_mfa")
        out = _call(opener, "POST", f"{api}/auth/mfa", body=json.dumps({"mfa_token": out.get("mfa_token"), "code": mfa_code}).encode(), headers=js)
    token = out.get("access_token")
    if not token:
        raise SendError("NEXUS did not sign you in.", "nexus_sign_in")
    auth = {"Authorization": f"Bearer {token}"}
    # No sign-out afterwards: NEXUS's sign-out ends every session of that user, including the one in their browser.
    # The token is dropped here and expires on its own.
    if True:
        boundary = "argus" + secrets.token_hex(16)
        sess = record["session"]
        fields = {"case_id": case_id, "description": f"ARGUS interview record, session {sess['id']} ({sess['pseudonym']})",
                  "acquired_by": acquired_by, "acquired_at": sess.get("ended_utc") or "",
                  "acquired_from": "ARGUS session console", "acquisition_method": "ARGUS interview record export (no measurements)"}
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{_text(v, 400)}\r\n'.encode() for k, v in fields.items()]
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{filename}"\r\nContent-Type: application/json\r\n\r\n'.encode()
                     + to_json(record).encode("utf-8") + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        res = _call(opener, "POST", f"{api}/evidence/upload", body=b"".join(parts),
                    headers={**auth, "Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=60.0)
    item = ((res.get("items") or [{}])[0]) if isinstance(res, dict) else {}
    if not item.get("accepted"):
        raise SendError(_text(item.get("status_detail"), 400) or "NEXUS did not accept the record.", "nexus_refused")
    return {"evidence_number": item.get("evidence_number"), "evidence_id": item.get("id"), "status": item.get("status"),
            "sha256": item.get("sha256"), "case_id": case_id}
