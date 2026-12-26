"""Exports: detailed JSON, event CSV, v0.1-compatible CSV, printable HTML and PDF.

Every number is read from the session document; nothing is recomputed or invented here.
Untrusted text (prompts, answers, annotations, imported strings) is escaped for HTML/PDF
and neutralised against spreadsheet formula injection in CSV. Simulated sessions are
labelled on every page and in every file.
"""
from __future__ import annotations
import csv
import html
import io
import json
import re
from xml.sax.saxutils import escape as xml_escape
from .features import FEATURES, LEGACY_KEYS
from .reasons import explain

KEY = ["pulse_rate", "eye_opening", "mouth_opening", "audio_level"]
MOVES = ["brow_height", "mouth_width", "lip_height", "jaw_drop", "gaze_h", "gaze_v", "head_motion"]     # second table: facial movement
VOICE_NOTE = ("Voice activity is a sound-level and pitch heuristic, not speech recognition: it cannot tell whose voice it is. Stretches the operator marked as their own voice are left out. 'First sound' counts from the moment the prompt appeared.")
MOVES_NOTE = ("Movement measures say that part of the face moved, compared with this person's own baseline. "
              "They do not say why it moved and are not a reading of what the person felt or meant.")
V01_HEADER = "source,event,start_s,duration_s,pulse_delta_bpm,eye_delta,mouth_delta,audio_delta_db,answer,correct,latency_s,status"
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value) -> str:
    """Text cells only. Numbers produced by ARGUS are written as numbers and are never passed here."""
    if value is None:
        return ""
    s = re.sub(r"[\r\n\t]+", " ", str(value))
    return "'" + s if s.startswith(_FORMULA) else s


def _num(v, p=4):
    return "" if v is None else repr(round(float(v), p))


def is_simulated(doc: dict) -> bool:
    s = doc.get("session", {})
    return bool(s.get("simulated")) or (doc.get("origin") or {}).get("source") == "simulated"


def source_label(doc: dict) -> str:
    return "simulated" if is_simulated(doc) else "live"


def filename(doc: dict, ext: str) -> str:
    s = doc.get("session", {})
    sid = re.sub(r"[^A-Za-z0-9]", "", str(s.get("id", "")))[:12] or "session"
    return f"ARGUS-{'SIMULATED' if is_simulated(doc) else s.get('source_mode', 'session')}-{sid}.{ext}"


def to_json(doc: dict, include_samples: bool = True) -> str:
    out = doc if include_samples else {k: v for k, v in doc.items() if k != "samples"}
    return json.dumps(out, indent=2, ensure_ascii=False)


def _task_for(doc, index):
    return next((t for t in doc.get("task_results", []) if t["event_index"] == index), None)


def to_event_csv(doc: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["source", "session_id", "pseudonym", "event_index", "event", "type", "status", "start_s", "duration_s",
                "feature", "unit", "value", "baseline_reference", "baseline", "change", "robust_z", "valid_s", "coverage",
                "state", "reason", "answer", "correct", "latency_s"])
    s = doc["session"]
    for ev in doc["events"]:
        task = _task_for(doc, ev["index"]) or {}
        for fid, m in ev["measurements"].items():
            unit = (doc.get("features", {}).get(fid) or {}).get("unit", "")
            reason = m.get("reason") or m.get("change_reason")
            w.writerow([source_label(doc), safe_cell(s.get("id")), safe_cell(s.get("pseudonym")), ev["index"],
                        safe_cell(ev["name"]), safe_cell(ev["type"]), safe_cell(ev["status"]), _num(ev["start_s"], 3),
                        _num(ev["duration_s"], 3), fid, safe_cell(unit), _num(m.get("value")),
                        ev.get("comparison_baseline", ""), _num(m.get("baseline")), _num(m.get("change")), _num(m.get("z"), 2),
                        _num(m.get("valid_s"), 2), _num(m.get("coverage"), 3), safe_cell(m.get("state")), safe_cell(reason),
                        safe_cell(task.get("answer")), "" if task.get("correct") is None else str(task["correct"]).lower(),
                        _num(task.get("latency_s"), 3)])
        sp, bl = ev.get("speech") or {}, ev.get("blinks") or {}
        extra = [("voice_speaking_time", "s", sp.get("speech_time_s"), None), ("voice_onset_latency", "s", sp.get("voice_onset_latency_s"),
                 "voice_at_prompt_start" if sp.get("voice_at_prompt_start") else None),
                 ("voice_onset_after_operator", "s", sp.get("latency_after_operator_s"), None), ("voice_pause_count", "count", sp.get("pause_count"), None),
                 ("operator_voice_time", "s", sp.get("operator_voice_s"), None), ("blink_count", "count", bl.get("count"), bl.get("reason")),
                 ("paused_time", "s", round(sum((b or a) - a for a, b in ev.get("pauses") or []), 3), None)]
        for name, unit, value, why in extra if (sp or bl) else []:
            w.writerow([source_label(doc), safe_cell(s.get("id")), safe_cell(s.get("pseudonym")), ev["index"],
                        safe_cell(ev["name"]), safe_cell(ev["type"]), safe_cell(ev["status"]), _num(ev["start_s"], 3),
                        _num(ev["duration_s"], 3), name, unit, _num(value), "", "", "", "", "", "", "", safe_cell(why), "", "", ""])
    return buf.getvalue()


def to_v01_csv(doc: dict) -> str:
    """Exactly v0.1's columns and semantics: one row per event, signed change from quiet rest."""
    buf = io.StringIO()
    buf.write(V01_HEADER + "\r\n")
    w = csv.writer(buf, lineterminator="\r\n")
    for ev in doc["events"]:
        task = _task_for(doc, ev["index"]) or {}
        deltas = []
        for fid in KEY:
            m = ev["measurements"].get(fid) or {}
            base = ev["type"] == "quiet_baseline"
            ch = None if base else ((m.get("changes") or {}).get("quiet_rest") or {}).get("change")
            deltas.append(_num(ch))
        w.writerow([source_label(doc), safe_cell(ev["name"]), _num(ev["start_s"], 3), _num(ev["duration_s"], 3), *deltas,
                    safe_cell(task.get("answer")), "" if task.get("correct") is None else str(task["correct"]).lower(),
                    _num(task.get("latency_s"), 3), safe_cell(ev["status"])])
    return buf.getvalue()


# --------------------------------------------------------------------------------------
# Shared view model for HTML and PDF
# --------------------------------------------------------------------------------------
def _fmt(v, fid, signed=False):
    if v is None:
        return "—"
    p = FEATURES[fid].precision if fid in FEATURES else 2
    if round(v, p) == 0:                               # never print "-0.0"
        return f"±{0:.{p}f}" if signed else f"{0:.{p}f}"
    return f"{v:+.{p}f}" if signed else f"{v:.{p}f}"


def view_model(doc: dict) -> dict:
    s = doc["session"]
    feats = [f for f in KEY if any(f in ev["measurements"] for ev in doc["events"])]
    moves = [f for f in MOVES if any((ev["measurements"].get(f) or {}).get("reason") != "not_selected" and f in ev["measurements"]
                                     for ev in doc["events"])]
    units = {f: (doc.get("features", {}).get(f) or {}).get("unit", "") for f in feats + moves}
    labels = {f: (doc.get("features", {}).get(f) or {}).get("label", f) for f in feats + moves}
    tmpl = s.get("template") or {}
    settings = [
        ("Source", "SIMULATED (generated signals)" if is_simulated(doc) else str(s.get("source_mode", "unknown"))),
        ("Session", f"{s.get('id', 'unknown')} · participant {s.get('pseudonym', 'unknown')}"),
        ("Created (UTC)", str(s.get("created_utc", "unknown"))),
        ("Protocol", f"{tmpl.get('name', 'unknown')} ({tmpl.get('id', 'unknown')})"),
        ("Inputs", ", ".join(c["label"] for c in doc.get("channels", {}).values() if c.get("selected")) or "none"),
        ("Feature set", str(doc.get("feature_set_version", "unknown"))),
    ]
    consent = doc.get("consent") or {}
    if consent.get("at_utc"):
        settings.append(("Consent", f"recorded {consent['at_utc']}; transcription "
                         f"{'on' if consent.get('transcription') is True else 'off' if consent.get('transcription') is False else 'unknown'}; "
                         f"raw recording off"))
    if doc.get("origin"):
        settings.append(("Imported from", f"{doc['origin'].get('format')} — fields absent from the source are shown as unknown"))
    baselines = []
    for ref, entries in doc.get("baselines", {}).items():
        for f in feats:
            b = entries.get(f) or {}
            baselines.append({"reference": ref.replace("_", " "), "feature": labels[f], "unit": units[f],
                              "value": _fmt(b.get("value"), f), "valid_s": "—" if b.get("valid_s") is None else f"{b['valid_s']:.1f}",
                              "coverage": "—" if b.get("coverage") is None else f"{round(100 * b['coverage'])}%",
                              "status": b.get("status", "unknown"),
                              "why": "; ".join(explain(r) for r in (b.get("reasons") or []))})
    timeline, move_timeline, drift = [], [], []
    for ev in doc["events"]:
        row = {"name": ev["name"], "start": f"{ev['start_s']:.1f}", "dur": f"{ev['duration_s']:.1f}" if ev.get("duration_s") is not None else "—",
               "status": ev["status"], "ref": str(ev.get("comparison_baseline", "")).replace("_", " "), "cells": []}
        move_row = {**row, "cells": []}
        for f in feats + moves:
            m = ev["measurements"].get(f) or {}
            is_base = ev["type"] in ("quiet_baseline", "speaking_baseline")
            txt = _fmt(m.get("value"), f) if is_base else _fmt(m.get("change"), f, True)
            cov = "" if m.get("coverage") is None else f"{round(100 * m['coverage'])}%"
            why = m.get("reason") or (None if is_base else m.get("change_reason"))
            if why and m.get("underlying"):
                why_txt = f"{explain(why).rstrip('.')} ({explain(m['underlying']).rstrip('.').lower()})"
            else:
                why_txt = explain(why) if why else ""
            # the small line under each cell: the reason when there is no number, otherwise usable coverage
            (row if f in feats else move_row)["cells"].append(
                {"text": txt, "coverage": cov, "why": why_txt, "state": m.get("state", ""),
                 "note": why_txt if txt == "—" and why_txt else (
                     "head angle differed from baseline" if m.get("caution") == "head_angle_changed" else f"{cov} usable" if cov else "")})
            if m.get("drift"):
                drift.append(f"{labels[f]}: {_fmt(m['changes']['quiet_rest']['change'], f, True)} {units[f]} from quiet rest "
                             f"during {ev['name'].lower()} (limit ±{_fmt(m.get('drift_limit'), f)})")
        timeline.append(row)
        move_timeline.append(move_row)
    voice = []
    for ev in doc["events"]:
        sp, bl = ev.get("speech") or {}, ev.get("blinks") or {}
        if not sp and not bl and not ev.get("pauses"):
            continue
        onset = ("already speaking" if sp.get("voice_at_prompt_start") else "—" if sp.get("voice_onset_latency_s") is None
                 else f"{sp['voice_onset_latency_s']:.1f} s")
        if sp.get("latency_after_operator_s") is not None:
            onset += f" ({sp['latency_after_operator_s']:.1f} s after the operator)"
        paused = sum((b or a) - a for a, b in ev.get("pauses") or [])
        voice.append({"name": ev["name"], "speaking": f"{sp['speech_time_s']:.1f} s" if sp.get("speech_time_s") is not None else "—",
                      "onset": onset, "pauses": "—" if sp.get("pause_count") is None else str(sp["pause_count"]),
                      "operator": f"{sp['operator_voice_s']:.1f} s" if sp.get("operator_voice_s") else "—",
                      "blinks": (f"{bl['count']}" + (f" ({bl['per_min']:.0f}/min)" if bl.get("per_min") is not None else "")) if bl.get("count") is not None
                      else (explain(bl["reason"]).rstrip(".") if bl.get("reason") else "—"),
                      "paused": f"{paused:.1f} s" if paused > 0 else "—"})
    names = {ev["index"]: ev["name"] for ev in doc["events"]}
    notes = []
    for a in doc.get("annotations", []):
        when = "" if a.get("t") is None else f"{int(a['t'] // 60)}:{int(a['t'] % 60):02d}"
        where = names.get(a.get("event_index"), "")
        notes.append((f"Note at {when}" if when else "Note added in review") + (f" during {where}" if where and when else "") + f": {a.get('text', '')}")
    tasks = [{"name": t["name"], "kind": str(t.get("outcome_kind", "")).replace("_", " "), "prompt": t.get("prompt") or "",
              "answer": "—" if t.get("answer") is None else t["answer"],
              "correct": "—" if t.get("correct") is None else ("correct" if t["correct"] else "incorrect"),
              "latency": "—" if t.get("latency_s") is None else f"{t['latency_s']:.2f} s", "status": t.get("status", "")}
             for t in doc.get("task_results", [])]
    summary = doc.get("signal_summary") or {}
    signal = [summary.get("headline", "")] if summary.get("status") in ("partial", "insufficient") else []
    for c in (summary.get("channels") or {}).values():
        if c["status"] != "ok":
            signal.append(f"{c['label']}: {c['prompts_usable']} of {c['prompts_compared']} prompts usable. "
                          + " ".join(explain(r) for r in c["reasons"]) + (" What to do: " + " ".join(c["recovery"]) if c["recovery"] else ""))
    return {"simulated": is_simulated(doc), "signal": signal, "settings": settings, "feats": feats, "labels": labels, "units": units,
            "baselines": baselines, "timeline": timeline, "moves": moves, "move_timeline": move_timeline, "tasks": tasks, "drift": drift,
            "narrative": [(ev["name"], ev.get("narrative") or []) for ev in doc["events"]],
            "notices": [n.get("message", "") for n in doc.get("notices", [])],
            "annotations": notes, "voice": voice,
            "limitations": doc.get("limitations", [])}


def to_html(doc: dict) -> str:
    vm, e = view_model(doc), html.escape
    banner = '<div class="sim">SIMULATED SESSION — signals were generated, not measured</div>' if vm["simulated"] else ""
    head = "".join(f"<th>{e(vm['labels'][f])} Δ<br><small>{e(vm['units'][f])}</small></th>" for f in vm["feats"])
    rows = ""
    for r in vm["timeline"]:
        cells = "".join(f"<td title=\"{e(c['why'])}\">{e(c['text'])}<br><small>{e(c['note'])}</small></td>" for c in r["cells"])
        rows += f"<tr><td>{e(r['name'])}</td><td>{r['start']}</td><td>{r['dur']}</td><td>{e(r['status'])}</td>{cells}</tr>"
    mhead = "".join(f"<th>{e(vm['labels'][f])} Δ<br><small>{e(vm['units'][f])}</small></th>" for f in vm["moves"])
    mrows = ""
    for r in vm["move_timeline"]:
        cells = "".join(f"<td title=\"{e(c['why'])}\">{e(c['text'])}<br><small>{e(c['note'])}</small></td>" for c in r["cells"])
        mrows += f"<tr><td>{e(r['name'])}</td>{cells}</tr>"
    moves = (f"<h2>Facial movement — signed change from each prompt's reference</h2><table><tr><th>Event</th>{mhead}</tr>{mrows}</table>"
             f"<p><small>{e(MOVES_NOTE)}</small></p>") if vm["moves"] else ""
    base = "".join(f"<tr><td>{e(b['reference'])}</td><td>{e(b['feature'])}</td><td>{e(b['value'])} {e(b['unit'])}</td><td>{b['valid_s']}</td>"
                   f"<td>{b['coverage']}</td><td>{e(b['status'])}</td><td>{e(b['why'])}</td></tr>" for b in vm["baselines"])
    tasks = "".join(f"<tr><td>{e(t['name'])}</td><td>{e(t['kind'])}</td><td>{e(t['prompt'])}</td><td>{e(t['answer'])}</td><td>{t['correct']}</td>"
                    f"<td>{t['latency']}</td><td>{e(t['status'])}</td></tr>" for t in vm["tasks"])
    vrows = "".join(f"<tr><td>{e(v['name'])}</td><td>{e(v['speaking'])}</td><td>{e(v['onset'])}</td><td>{e(v['pauses'])}</td><td>{e(v['operator'])}</td>"
                    f"<td>{e(v['blinks'])}</td><td>{e(v['paused'])}</td></tr>" for v in vm["voice"])
    voice = (f"<h2>Voice activity, blinks and pauses per prompt</h2><table><tr><th>Event</th><th>Voice time</th><th>First sound</th><th>Gaps</th>"
             f"<th>Operator voice (marked)</th><th>Blinks</th><th>Session paused</th></tr>{vrows}</table><p><small>{e(VOICE_NOTE)}</small></p>") if vm["voice"] else ""
    narr = "".join(f"<h3>{e(n)}</h3><ul>{''.join(f'<li>{e(x)}</li>' for x in lines)}</ul>" for n, lines in vm["narrative"] if lines)
    lst = lambda items: "".join(f"<li>{e(x)}</li>" for x in items) or "<li>None</li>"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>ARGUS session report</title>
<style>body{{font:13px/1.5 "Segoe UI",system-ui,sans-serif;color:#142b37;margin:28px;max-width:960px}}h1{{letter-spacing:3px;font-size:20px;margin:0}}
h2{{font-size:15px;margin:22px 0 6px;border-bottom:1px solid #cfd8dd;padding-bottom:3px}}h3{{font-size:13px;margin:10px 0 2px}}
table{{border-collapse:collapse;width:100%}}th,td{{text-align:left;padding:5px 8px 5px 0;border-bottom:1px solid #e3e9ec;vertical-align:top}}
th{{font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:#536875}}small{{color:#536875}}ul{{margin:2px 0 0 18px;padding:0}}
.sim{{background:#fdf0d7;color:#7a4a12;border:2px solid #c98a2b;font-weight:700;padding:8px 12px;margin:10px 0;letter-spacing:.5px}}
@media print{{body{{margin:12mm}}.sim{{position:fixed;top:0;left:0;right:0}}}}</style></head><body>
<h1>ARGUS</h1><div>Session report</div>{banner}
<h2>Session settings</h2><table>{''.join(f'<tr><th>{e(k)}</th><td>{e(v)}</td></tr>' for k, v in vm['settings'])}</table>
{('<h2>Signal summary</h2><ul>' + ''.join(f'<li>{e(x)}</li>' for x in vm['signal']) + '</ul>') if vm['signal'] else ''}
<h2>Baselines</h2><table><tr><th>Reference</th><th>Measurement</th><th>Value</th><th>Valid s</th><th>Coverage</th><th>Status</th><th>Why</th></tr>{base}</table>
<h2>Event timeline — signed change from each prompt's reference</h2>
<table><tr><th>Event</th><th>Start s</th><th>Dur s</th><th>Status</th>{head}</tr>{rows}</table>
<p><small>Baseline rows show the measured value. A dash means no comparison, with the reason beneath it. Percentages are usable coverage.</small></p>
{moves}
{voice}
<h2>What changed</h2>{narr or '<p>No comparisons available.</p>'}
<h2>Task responses (recorded answers, separate from measurements)</h2>
<table><tr><th>Task</th><th>Kind</th><th>Prompt</th><th>Answer</th><th>Result</th><th>Latency</th><th>Status</th></tr>{tasks or '<tr><td colspan=7>No task responses.</td></tr>'}</table>
<h2>Recovery drift</h2><ul>{lst(vm['drift']) if vm['drift'] else '<li>No measurement exceeded its drift limit, or recovery was not measured.</li>'}</ul>
<h2>Notices and annotations</h2><ul>{lst(vm['notices'] + vm['annotations'])}</ul>
<h2>Limitations</h2><ul>{lst(vm['limitations'])}</ul></body></html>"""


def to_pdf(doc: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    vm = view_model(doc)
    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=8.5, leading=11)
    small = ParagraphStyle("s", parent=body, fontSize=7, leading=9, textColor=colors.HexColor("#536875"))
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=11, spaceBefore=10, spaceAfter=4, textColor=colors.HexColor("#102736"))
    P = lambda text, style=body: Paragraph(xml_escape(str(text)), style)
    grid = TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                       ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d5dde1")),
                       ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f4")), ("LEFTPADDING", (0, 0), (-1, -1), 3)])

    def page(canvas, d):
        canvas.saveState()
        canvas.setFont("Helvetica-Bold", 9)
        canvas.setFillColor(colors.HexColor("#102736"))
        canvas.drawString(15 * mm, A4[1] - 10 * mm, "A R G U S   ·   Session report")
        if vm["simulated"]:
            canvas.setFillColor(colors.HexColor("#fdf0d7"))
            canvas.rect(15 * mm, A4[1] - 17.5 * mm, A4[0] - 30 * mm, 5.5 * mm, fill=1, stroke=0)
            canvas.setFillColor(colors.HexColor("#7a4a12"))
            canvas.drawString(17 * mm, A4[1] - 16 * mm, "SIMULATED SESSION — signals were generated, not measured")
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#536875"))
        canvas.drawString(15 * mm, 8 * mm, "Observable changes only. Cannot establish intent, truthfulness or concealed knowledge.")
        canvas.drawRightString(A4[0] - 15 * mm, 8 * mm, f"Page {d.page}")
        canvas.restoreState()

    out = io.BytesIO()
    pdf = SimpleDocTemplate(out, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=22 * mm, bottomMargin=14 * mm,
                            title="ARGUS session report", author="ARGUS")
    W = A4[0] - 30 * mm
    flow = [Paragraph("Session settings", h2),
            Table([[P(k, small), P(v)] for k, v in vm["settings"]], colWidths=[32 * mm, W - 32 * mm], style=grid)]
    if vm["signal"]:
        flow.append(Paragraph("Signal summary", h2))
        flow += [P("• " + line) for line in vm["signal"]]
    flow += [Paragraph("Baselines", h2),
             Table([[P(x, small) for x in ("Reference", "Measurement", "Value", "Valid s", "Coverage", "Status", "Why")]] +
                   [[P(b["reference"]), P(b["feature"]), P(f"{b['value']} {b['unit']}"), P(b["valid_s"]), P(b["coverage"]), P(b["status"]), P(b["why"], small)]
                    for b in vm["baselines"]], colWidths=[22 * mm, 28 * mm, 24 * mm, 14 * mm, 16 * mm, 20 * mm, W - 124 * mm], style=grid, repeatRows=1)]
    n = len(vm["feats"])
    fw = (W - 72 * mm) / max(1, n)
    head = [P(x, small) for x in ("Event", "Start", "Dur", "Status")] + [P(f"{vm['labels'][f]} change ({vm['units'][f]})", small) for f in vm["feats"]]
    rows = [[P(r["name"]), P(r["start"]), P(r["dur"]), P(r["status"])] +
            [Paragraph(f"{xml_escape(c['text'])}<br/><font size=6 color='#536875'>{xml_escape(c['note'])}</font>", body) for c in r["cells"]]
            for r in vm["timeline"]]
    flow += [Paragraph("Event timeline — signed change from each prompt's reference", h2),
             Table([head] + rows, colWidths=[34 * mm, 11 * mm, 11 * mm, 16 * mm] + [fw] * n, style=grid, repeatRows=1),
             P("Baseline rows show the measured value. A dash means no comparison, with the reason beneath it. Percentages are usable coverage.", small)]
    if vm["moves"]:
        k = len(vm["moves"])
        mw = (W - 34 * mm) / k
        short = {"lip_height": "Lip height", "gaze_h": "Gaze horiz.", "gaze_v": "Gaze vert.", "head_motion": "Head movem."}
        mhead = [P("Event", small)] + [P(f"{short.get(f, vm['labels'][f])} ({vm['units'][f]})", small) for f in vm["moves"]]
        mrows = [[P(r["name"])] + [Paragraph(f"{xml_escape(c['text'])}<br/><font size=6 color='#536875'>{xml_escape(c['note'])}</font>", body)
                                   for c in r["cells"]] for r in vm["move_timeline"]]
        flow += [Paragraph("Facial movement — signed change from each prompt's reference", h2),
                 Table([mhead] + mrows, colWidths=[34 * mm] + [mw] * k, style=grid, repeatRows=1), P(MOVES_NOTE, small)]
    if vm["voice"]:
        vw = [34 * mm, 20 * mm, 40 * mm, 12 * mm, 24 * mm, 0, 20 * mm]
        vw[5] = W - sum(vw)
        flow += [Paragraph("Voice activity, blinks and pauses per prompt", h2),
                 Table([[P(x, small) for x in ("Event", "Voice time", "First sound", "Gaps", "Operator voice (marked)", "Blinks", "Session paused")]] +
                       [[P(v[k]) for k in ("name", "speaking", "onset", "pauses", "operator", "blinks", "paused")] for v in vm["voice"]],
                       colWidths=vw, style=grid, repeatRows=1), P(VOICE_NOTE, small)]
    flow.append(Paragraph("What changed", h2))
    any_line = False
    for name, lines in vm["narrative"]:
        for line in lines:
            any_line = True
            flow.append(Paragraph(f"<b>{xml_escape(name)}.</b> {xml_escape(line)}", body))
    if not any_line:
        flow.append(P("No comparisons available."))
    flow.append(Paragraph("Task responses (recorded answers, separate from measurements)", h2))
    if vm["tasks"]:
        flow.append(Table([[P(x, small) for x in ("Task", "Kind", "Prompt", "Answer", "Result", "Latency", "Status")]] +
                          [[P(t["name"]), P(t["kind"]), P(t["prompt"]), P(t["answer"]), P(t["correct"]), P(t["latency"]), P(t["status"])] for t in vm["tasks"]],
                          colWidths=[28 * mm, 26 * mm, W - 136 * mm, 22 * mm, 18 * mm, 18 * mm, 24 * mm], style=grid, repeatRows=1))
    else:
        flow.append(P("No task responses."))
    flow.append(Paragraph("Recovery drift", h2))
    for line in vm["drift"] or ["No measurement exceeded its drift limit, or recovery was not measured."]:
        flow.append(P("• " + line))
    flow.append(Paragraph("Notices and annotations", h2))
    for line in (vm["notices"] + vm["annotations"]) or ["None"]:
        flow.append(P("• " + line))
    flow.append(Paragraph("Limitations", h2))
    for line in vm["limitations"]:
        flow.append(P("• " + line))
    flow.append(Spacer(1, 4))
    pdf.build(flow, onFirstPage=page, onLaterPages=page)
    return out.getvalue()
