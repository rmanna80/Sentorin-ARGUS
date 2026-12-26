import { useEffect, useState } from "react";
import { refreshService } from "../actions";
import { act, api, loadDocument } from "../api";
import { duration, signed } from "../format";
import { setState, toast, useApp } from "../store";
import { Accounts } from "./Accounts";

export function History() {
  const service = useApp((s) => s.service);
  const snap = useApp((s) => s.snapshot);
  const [rows, setRows] = useState<any[]>([]);
  const [q, setQ] = useState("");
  const [sim, setSim] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [cmp, setCmp] = useState<any | null>(null);
  const [diag, setDiag] = useState<any | null>(null);
  const storage = service?.storage;
  const st = service?.settings || {};
  const load = () => { if (storage?.available) api(`/api/history?q=${encodeURIComponent(q)}&simulated=${sim}`).then((r) => setRows(r.sessions)).catch(() => setRows([])); };
  useEffect(load, [q, sim, storage?.available, snap.state, service?.accounts?.signed_in?.name]);
  const put = async (patch: any) => {
    setState((s) => ({ service: s.service ? { ...s.service, settings: { ...s.service.settings, ...patch } } : s.service }));   // apply at once, then persist
    try { await api("/api/settings", { method: "PUT", body: patch }); await refreshService(); } catch (e: any) { toast(e.message, "error"); } };
  const openSaved = async (id: string) => { setState({ doc: null, docKey: null }); const out = await act(`/api/history/${id}/open`, {}); if (out) { await loadDocument(true); setState({ view: "review" }); } };
  const del = async (id: string) => { try { await api(`/api/history/${id}`, { method: "DELETE" }); toast("Deleted from this computer. Copies you exported earlier are not affected.", "ok"); setPicked(picked.filter((p) => p !== id)); setCmp(null); load(); } catch (e: any) { toast(e.message, "error"); } };
  const compare = async () => { try { setCmp(await api("/api/history/compare", { body: { a: picked[0], b: picked[1] } })); } catch (e: any) { toast(e.message, "error"); } };
  const toggle = (id: string) => { setCmp(null); setPicked(picked.includes(id) ? picked.filter((p) => p !== id) : [...picked.slice(-1), id]); };
  const busy = !!snap.session && !snap.session.static && !["idle", "withdrawn", "saved", "discarded"].includes(snap.state);

  return (
    <div className="home">
      <h1>History &amp; settings</h1>
      <section className="panel stack" aria-labelledby="h-hist">
        <div className="between wrap"><h2 id="h-hist">Saved sessions</h2>
          {storage?.available ? <span className={"pill " + (storage.os_protected || storage.passphrase_protected ? "ok" : "warn")}>{storage.os_protected || storage.passphrase_protected ? "✓" : "!"} {storage.cipher} · key: {storage.protection}</span> : <span className="pill warn">! {storage?.locked ? "Locked: sign in" : "History is off"}</span>}</div>
        {!storage?.available ? <p id="history-off">{storage?.reason} {storage?.locked ? "Use Shared computer sign-in below." : "You can still run sessions and export reports."}</p> : (
          <>
            <div className="row wrap">
              <input type="search" id="history-search" placeholder="Search by participant ID, date or protocol" value={q} onChange={(e) => setQ(e.target.value)} style={{ maxWidth: "24rem" }} aria-label="Search saved sessions" />
              <label className="row"><input type="checkbox" checked={sim} onChange={(e) => setSim(e.target.checked)} id="show-sim" /> Also list simulated sessions</label>
              <button id="compare" disabled={picked.length !== 2} onClick={compare}>Compare the two selected</button>
            </div>
            <table id="history-table">
              <thead><tr><th></th><th>Participant</th><th>Saved (UTC)</th><th>Protocol</th><th>Source</th><th>Inputs</th><th className="n">Length</th><th></th></tr></thead>
              <tbody>
                {rows.map((r) => r.unreadable ? <tr key={r.id}><td colSpan={8} className="err">A saved session could not be decrypted with this computer's key.</td></tr> : (
                  <tr key={r.id} className={picked.includes(r.id) ? "sel" : ""}>
                    <td><input type="checkbox" aria-label={`Select ${r.pseudonym} for comparison`} checked={picked.includes(r.id)} onChange={() => toggle(r.id)} /></td>
                    <td>{r.pseudonym}</td><td className="num">{String(r.saved_utc).replace("T", " ").replace("+00:00", "")}</td><td>{r.protocol_name}</td>
                    <td>{r.simulated ? <span className="pill sim">▲ SIMULATED</span> : r.source_mode}</td><td>{(r.inputs || []).join(", ")}</td><td className="n">{duration(r.duration_s || 0)}</td>
                    <td className="right"><button className="sm" disabled={busy} onClick={() => openSaved(r.id)}>Open</button> <button className="sm danger" onClick={() => del(r.id)}>Delete</button></td>
                  </tr>
                ))}
                {!rows.length && <tr><td colSpan={8} className="muted">{q ? "No saved session matches." : "Nothing saved. A session is saved only when the participant agreed to it and you choose Save in review."}</td></tr>}
              </tbody>
            </table>
            {cmp && (
              <div id="comparison" className="stack">
                <h3>Comparison · {cmp.a.pseudonym} vs {cmp.b.pseudonym}</h3>
                {cmp.blockers.map((b: string, i: number) => <p className="err" key={i}>✕ {b}</p>)}
                {!cmp.same_protocol && <p className="muted">! Different protocols: only prompts with the same step are lined up.</p>}
                <table><thead><tr><th>Measurement</th><th>Comparable?</th><th>Why not</th></tr></thead>
                  <tbody>{Object.entries(cmp.features).map(([fid, f]: any) => <tr key={fid}><td>{f.label}</td><td>{f.compatible ? "✓ yes" : "✕ no"}</td><td>{f.why_not.join("; ")}</td></tr>)}</tbody></table>
                {cmp.comparable && <table><thead><tr><th>Prompt</th>{Object.entries(cmp.features).filter(([, f]: any) => f.compatible).map(([fid, f]: any) => <th className="n" key={fid}>{f.label} Δ ({f.unit})<br />A · B</th>)}</tr></thead>
                  <tbody>{cmp.rows.map((r: any) => <tr key={r.step_id}><td>{r.name}</td>{Object.entries(cmp.features).filter(([, f]: any) => f.compatible).map(([fid]: any) => <td className="n" key={fid}>{signed(r.cells[fid]?.a, 2)} · {signed(r.cells[fid]?.b, 2)}</td>)}</tr>)}</tbody></table>}
              </div>
            )}
            <div className="row wrap">
              <label className="row"><small>Delete saved sessions older than</small>
                <input type="number" id="retention" min={0} max={3650} style={{ width: "5.5rem" }} value={st.retention_days ?? 0} onChange={(e) => put({ retention_days: Math.max(0, Number(e.target.value) || 0) })} /> <small>days (0 = keep until deleted)</small></label>
              <button className="sm" disabled={!st.retention_days} onClick={() => api("/api/history/purge", { body: {} }).then((r) => { toast(`${r.deleted} session(s) deleted.`, "ok"); load(); })}>Apply now</button>
            </div>
          </>
        )}
      </section>
      <Accounts />
      <div className="cards">
        <section className="panel stack" aria-labelledby="h-acc">
          <h2 id="h-acc">Accessibility</h2>
          <label className="check"><input type="checkbox" id="set-contrast" checked={!!st.high_contrast} onChange={(e) => put({ high_contrast: e.target.checked })} /><span>High contrast</span></label>
          <label className="check"><input type="checkbox" id="set-motion" checked={!!st.reduced_motion} onChange={(e) => put({ reduced_motion: e.target.checked })} /><span>Reduce motion</span></label>
          <label><span className="lbl">Text and layout size: {st.ui_scale || 100}%</span>
            <input type="range" id="set-scale" min={80} max={160} step={10} value={st.ui_scale || 100} onChange={(e) => put({ ui_scale: Number(e.target.value) })} /></label>
          <small>Every control works from the keyboard. During a prompt, number keys choose an answer. Status is always shown with a word and an icon, not colour alone.</small>
        </section>
        <section className="panel stack" aria-labelledby="h-exp">
          <h2 id="h-exp">Export &amp; defaults</h2>
          <label className="check"><input type="checkbox" checked={st.export_include_samples !== false} onChange={(e) => put({ export_include_samples: e.target.checked })} /><span>Include the derived sample traces in JSON exports<br /><small>Needed to replay a report later. Turn off for a smaller, summary-only file.</small></span></label>
          <small>Exports are files you place yourself. ARGUS cannot delete or recall them later, including after a withdrawal.</small>
        </section>
        <section className="panel stack" aria-labelledby="h-models">
          <h2 id="h-models">Local models</h2>
          <dl className="kv" style={{ fontSize: ".8rem" }}>
            <dt>Face landmarks</dt><dd>{service?.face?.available ? "✓ MediaPipe FaceMesh, bundled, runs on CPU" : `✕ unavailable (${service?.face?.error || "not installed"})`}</dd>
            <dt>Speech-to-text</dt><dd>{service?.transcriber?.available ? `${service.transcriber.engine} — ${service.transcriber.note}` : "✕ none installed. Speaking rate stays unavailable; level and voice activity still work."}</dd>
            <dt>Combined score</dt><dd>None. No learned or combined model is included.</dd>
          </dl>
          <small>Nothing is downloaded automatically. See docs/MODELS.md for provenance and how to add a local speech model.</small>
        </section>
      </div>
      <section className="panel stack" aria-labelledby="h-diag">
        <div className="between"><h2 id="h-diag">Diagnostics</h2><button className="sm" id="run-diag" onClick={() => api("/api/diagnostics").then(setDiag)}>Run</button></div>
        {diag && <pre className="num" style={{ margin: 0, fontSize: ".74rem", whiteSpace: "pre-wrap", color: "var(--muted)" }} id="diag-out">{JSON.stringify({ version: diag.service.version, python: diag.python, platform: diag.platform, uptime_s: diag.uptime_s, processing_tick_ms: diag.tick, face_latency_ms: diag.face_latency_ms, face_frames_dropped: diag.face_frames_dropped, connected_windows: diag.ws_clients, storage: diag.service.storage, data_folder: diag.data_dir }, null, 2)}</pre>}
        <small>Diagnostics contain no participant data, transcripts or samples.</small>
      </section>
    </div>
  );
}
