import { useState } from "react";
import { api, download } from "../api";
import { toast } from "../store";

/** Filing an interview record with a NEXUS case. One record, sent only when the operator presses Send, and only
 *  what the preview shows: prompts, answers chosen on screen, notes and consent. Never a measurement. */
export function NexusSend({ doc }: { doc: any }) {
  const simulated = !!doc.session.simulated;
  const allowed = simulated || doc.consent?.case_record === true;
  const ref = doc.session.case_reference;
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<any>(null);
  const [f, setF] = useState({ address: "http://127.0.0.1:8000", email: "", password: "", mfa_code: "", case_id: "", acquired_by: "" });
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<any>(null);
  const why = allowed ? "" : "The participant did not agree to an interview record being filed with a case.";
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  const show = async () => {
    setOpen(true); setError(""); setDone(null);
    try { setPreview(await api("/api/nexus/preview")); } catch (e: any) { setError(e.message); }
  };
  const send = async () => {
    setBusy(true); setError("");
    try {
      const out = await api("/api/nexus/send", { body: { ...f, confirm: true } });
      setDone(out); setConfirm(false);
      toast(`Filed in NEXUS as ${out.evidence_number || "evidence"}.`, "ok");
    } catch (e: any) { setError(e.message); }
    setF((x) => ({ ...x, password: "", mfa_code: "" }));                 // never kept after an attempt
    setBusy(false);
  };

  return (
    <div className="stack" id="nexus-link">
      <div className="controls">
        <button className="sm" id="export-interview-record" disabled={!allowed} title={why || "What was asked, answered and noted. No measurements."} onClick={() => download("interview-record")}>Interview record (for a case file)</button>
        <button className="sm" id="nexus-open" disabled={!allowed} title={why} onClick={open ? () => setOpen(false) : show}>{open ? "Close" : "Send to NEXUS case…"}</button>
      </div>
      {!allowed && <small id="nexus-blocked">{why} The reports above are unaffected.</small>}
      {open && (
        <div className="panel tight stack" id="nexus-send" role="group" aria-label="Send the interview record to NEXUS">
          <p><b>What will be sent{ref ? ` to case ${ref.case_number}` : ""}:</b> {preview ? `${preview.prompts.length} prompts with the answers chosen on screen, ${preview.notes.length} note(s), the consent record and the session's date and time.` : "loading…"} <b>No pulse, face or voice measurement is sent, now or later.</b>{simulated ? " This is a practice session: NEXUS accepts it only in a synthetic case." : ""}</p>
          {preview && <details><summary>Read exactly what will be sent</summary><pre id="nexus-preview" className="mono" style={{ maxHeight: "16rem", overflow: "auto", whiteSpace: "pre-wrap" }}>{JSON.stringify(preview, null, 1)}</pre></details>}
          <label><span className="lbl">NEXUS address</span><input type="text" id="nexus-address" value={f.address} onChange={set("address")} spellCheck={false} />
            <small>This computer (http://127.0.0.1:8000) or your department's server over https.</small></label>
          {!ref && <label><span className="lbl">NEXUS case ID</span><input type="text" id="nexus-case" value={f.case_id} onChange={set("case_id")} spellCheck={false} />
            <small>This session has no case reference. Copy the case ID from NEXUS, or download the record and add it there yourself.</small></label>}
          <label><span className="lbl">Your NEXUS sign-in (e-mail)</span><input type="email" id="nexus-email" value={f.email} onChange={set("email")} autoComplete="off" /></label>
          <label><span className="lbl">NEXUS password</span><input type="password" id="nexus-password" value={f.password} onChange={set("password")} autoComplete="off" />
            <small>Used once to sign in to NEXUS. ARGUS does not store it or write it to any log.</small></label>
          <label><span className="lbl">Authenticator code (only if NEXUS asks for one)</span><input type="text" id="nexus-mfa" inputMode="numeric" maxLength={8} value={f.mfa_code} onChange={set("mfa_code")} autoComplete="off" /></label>
          <label><span className="lbl">Interviewer, as it should appear in the custody record (optional)</span><input type="text" id="nexus-by" maxLength={120} value={f.acquired_by} onChange={set("acquired_by")} /></label>
          <label className="check"><input type="checkbox" id="nexus-confirm" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
            <span>Send this interview record to NEXUS{ref ? ` case ${ref.case_number}` : ""}. Once filed it stays in the case; clearing this session cannot recall it.</span></label>
          {error && <p className="banner warn" id="nexus-error" role="alert">{error}</p>}
          {done && <p id="nexus-done" role="status">Filed as <b>{done.evidence_number}</b> ({done.status}). NEXUS recorded its SHA-256 and the upload in the chain of custody.</p>}
          <div className="controls"><button className="primary sm" id="nexus-send-btn" disabled={busy || !confirm || !f.email || !f.password || (!ref && !f.case_id)} onClick={send}>{busy ? "Sending…" : "Send"}</button></div>
        </div>
      )}
    </div>
  );
}
