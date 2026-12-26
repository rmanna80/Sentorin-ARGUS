import { useEffect, useMemo, useRef, useState } from "react";
import { discard } from "../actions";
import { act, download, loadDocument } from "../api";
import { Trace } from "../components";
import { NexusSend } from "./NexusSend";
import { clock, fixed, pct, signed } from "../format";
import { COLORS, MOVEMENT, PRIMARY, SECONDARY, reasonText, setState, toast, useApp } from "../store";

const REFS: Record<string, string> = { quiet_rest: "quiet rest", neutral_speech: "neutral speech" };
const STATE_HELP: Record<string, string> = {
  Ready: "Enough usable signal and a usable baseline.", Limited: "Usable, but less than 80% of the window qualified.",
  Recalibrate: "A value exists, but its baseline is missing or recovery drifted past the limit.", Unavailable: "Not enough usable signal to report a value.",
};

function at(series: any, t: number): number | null {
  if (!series) return null;
  let lo = 0, hi = series.t.length - 1, k = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (series.t[m] <= t) { k = m; lo = m + 1; } else hi = m - 1; }
  return k < 0 || t - series.t[k] > 1.5 ? null : series.v[k];
}

function Explain({ doc, ev, fid, refKey, onClose }: { doc: any; ev: any; fid: string; refKey: string; onClose: () => void }) {
  const f = doc.features[fid], m = ev.measurements[fid];
  const ref = refKey === "primary" ? ev.comparison_baseline : refKey;
  const c = m.changes?.[ref] || {}, b = doc.baselines?.[ref]?.[fid] || {};
  const U = (v: any, p = f.precision) => (v === null || v === undefined ? "unknown" : fixed(v, p));
  const isBase = ["quiet_baseline", "speaking_baseline"].includes(ev.type);
  useEffect(() => { const k = (e: KeyboardEvent) => e.key === "Escape" && onClose(); window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k); }, []);
  return (
    <aside className="drawer" role="dialog" aria-label={`How ${f.label} was computed`} id="explain">
      <div className="between"><h2><i className="swatch" style={{ background: COLORS[fid] }} /> {f.label} · {ev.name}</h2><button onClick={onClose} autoFocus>Close</button></div>
      <h3>How it was computed</h3>
      <dl className="kv">
        <dt>Method</dt><dd>{f.algorithm}</dd>
        <dt>Analysis window</dt><dd className="num">{f.window_s} s, one estimate every {f.hop_s} s</dd>
        <dt>Which estimates count</dt><dd>Those whose window ends inside this prompt with at least half of the window inside it. Paused time is excluded.</dd>
      </dl>
      <h3>This prompt</h3>
      <dl className="kv num">
        <dt>Value (mean)</dt><dd>{m.value === null ? `unavailable — ${reasonText(m.reason)}` : `${fixed(m.value, f.precision)} ${f.unit}`}</dd>
        <dt>Usable estimates</dt><dd>{m.n ?? "unknown"}{m.expected ? ` of ${m.expected} possible` : ""} · {m.valid_s ?? "unknown"} s valid · coverage {pct(m.coverage)}</dd>
        <dt>Source window</dt><dd>{m.window ? `${m.window[0]} s – ${m.window[1]} s` : "unknown"}</dd>
        <dt>Signal quality</dt><dd>{m.quality === null || m.quality === undefined ? "unknown" : pct(m.quality)}</dd>
        <dt>State</dt><dd><span className={"state " + m.state}>{m.state}</span> {STATE_HELP[m.state]}</dd>
      </dl>
      {Object.keys(m.rejections || {}).length > 0 && (<><h3>Excluded and why</h3>
        <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>{Object.entries(m.rejections).map(([k, v]) => <li key={k}><span className="num">{pct(v as number)}</span> — {reasonText(k)}</li>)}</ul></>)}
      {!isBase && (<><h3>Comparison with {REFS[ref]}</h3>
        <dl className="kv num">
          <dt>Baseline</dt><dd>{b.value === null || b.value === undefined ? `unavailable — ${(b.reasons || ["baseline_unavailable"]).map(reasonText).join(" ")}` : `${fixed(b.value, f.precision)} ${f.unit}`}</dd>
          <dt>Baseline quality</dt><dd>{U(b.valid_s, 1)} s valid · coverage {pct(b.coverage)} · {b.n ?? "unknown"} estimates{b.intervals ? ` · measured ${b.intervals.map((i: any) => `${i[0]}–${i[1] ?? "?"} s`).join(", ")}` : ""}</dd>
          {m.caution && <><dt>Caution</dt><dd>{reasonText(m.caution)}</dd></>}
          <dt>Signed change</dt><dd>{c.change === null || c.change === undefined ? `unavailable — ${reasonText(c.reason || m.reason)}` : `${fixed(m.value, f.precision)} − ${fixed(c.baseline, f.precision)} = ${signed(c.change, f.precision)} ${f.unit}`}</dd>
          <dt>Standardized</dt><dd>{c.z === null || c.z === undefined ? `not shown — ${reasonText(c.z_reason || "scale_unstable")}` : `${signed(c.z, 2)} robust baseline spreads`}</dd>
          {m.drift !== null && m.drift !== undefined && <><dt>Recovery drift</dt><dd>{m.drift ? `outside ±${fixed(m.drift_limit, f.precision)} ${f.unit}: the baseline is kept as measured; consider recalibrating` : `within ±${fixed(m.drift_limit, f.precision)} ${f.unit}`}</dd></>}
        </dl></>)}
      <p><small>Signal reliability describes the measurement, not the person. It is separate from task performance, and no model or combined score is applied. A change here cannot establish intent or truthfulness.</small></p>
    </aside>
  );
}

export function Review() {
  const snap = useApp((s) => s.snapshot);
  const doc = useApp((s) => s.doc);
  const service = useApp((s) => s.service);
  const [sel, setSel] = useState<number | null>(null);
  const [refKey, setRefKey] = useState("primary");
  const [off, setOff] = useState<Record<string, boolean>>(() => Object.fromEntries(SECONDARY.map((f) => [f, true])));   // secondary signals start hidden
  const [cursor, setCursor] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [explain, setExplain] = useState<string | null>(null);
  const raf = useRef(0);
  const reviewable = !!snap.session && ["review", "saved", "failed"].includes(snap.state);

  useEffect(() => { if (reviewable) loadDocument(); }, [reviewable, snap.session?.id, snap.state]);
  const end = useMemo(() => (doc ? Math.max(1, ...doc.events.map((e: any) => e.end_s ?? e.start_s + (e.duration_s || 0)), ...Object.values(doc.samples || {}).map((s: any) => s.t[s.t.length - 1] || 0)) : 1), [doc]);
  useEffect(() => {
    if (!playing) return;
    let last = performance.now();
    const tick = (now: number) => {
      const dt = (now - last) / 1000; last = now;
      setCursor((c) => { const n = c + dt * speed; if (n >= end) { setPlaying(false); return end; } return n; });
      raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf.current);
  }, [playing, speed, end]);

  if (!reviewable || !doc) {
    return (
      <div className="panel stack" style={{ maxWidth: "40rem", margin: "2rem auto" }}>
        <h2>Nothing to review yet</h2>
        <p>A session appears here when it ends. You can also import a JSON report or open a saved session; neither starts a device.</p>
        <div className="row"><button className="primary" onClick={() => setState({ view: "home" })}>Go to Home</button></div>
      </div>
    );
  }
  const ev = sel === null ? null : doc.events.find((e: any) => e.index === sel);
  const evEnd = (e: any) => e.end_s ?? e.start_s + (e.duration_s || 0);
  const range: [number, number] = ev ? [Math.max(0, ev.start_s - 0.15 * (evEnd(ev) - ev.start_s) - 1), evEnd(ev) + 0.15 * (evEnd(ev) - ev.start_s) + 1] : [0, end];
  const feats = [...PRIMARY, ...SECONDARY].filter((f) => doc.samples?.[f] || doc.events.some((e: any) => e.measurements[f] && e.measurements[f].reason !== "not_selected"));
  const shown = feats.filter((f) => !off[f]);
  const refFor = (e: any | null) => (refKey === "primary" ? e?.comparison_baseline || "quiet_rest" : refKey);
  const markers = doc.events.map((e: any) => ({ t: e.start_s, label: ev ? e.name : "" }));
  const sim = doc.session.simulated;
  const own = !snap.session!.static;
  const canSave = own && snap.state === "review" && service?.storage?.available && (doc.session.source_mode !== "live" || doc.consent?.persistence === true);
  const pick = (e: any | null) => { setSel(e ? e.index : null); setPlaying(false); if (e) setCursor(e.start_s); };
  const task = ev && doc.task_results.find((t: any) => t.event_index === ev.index);
  const save = async () => { const out = await act("/api/history", {}); if (out) toast("Saved to encrypted history on this computer.", "ok"); };

  return (
    <div className="review">
      <div className="side">
        <section className="panel tight stack">
          <div className="between"><h3>Session</h3>{sim ? <span className="pill sim">▲ SIMULATED</span> : <span className="pill live">{doc.session.source_mode}</span>}</div>
          <dl className="kv" style={{ fontSize: ".76rem" }}>
            <dt>Participant</dt><dd>{doc.session.pseudonym}</dd>
            <dt>Protocol</dt><dd>{doc.session.template?.name || "unknown"}</dd>
            <dt>Created</dt><dd>{String(doc.session.created_utc).replace("T", " ").replace("+00:00", " UTC")}</dd>
            {doc.origin && <><dt>Source</dt><dd>{doc.origin.format}; missing fields are shown as unknown</dd></>}
          </dl>
        </section>
        <section className="panel tight stack grow" style={{ minHeight: 0, display: "flex" }}>
          <div className="between"><h3>Timeline</h3><button className="sm" aria-pressed={sel === null} onClick={() => pick(null)}>Whole session</button></div>
          <div className="timeline" id="timeline">
            {doc.events.map((e: any) => (
              <button key={e.index} aria-pressed={sel === e.index} onClick={() => pick(e)} data-event={e.index}>
                <span>{e.name}</span><span className="t num">{clock(e.start_s)}</span>
                <span className="t">{e.status}{e.pauses?.length ? " · paused" : ""}</span><span className="t num">{fixed(e.duration_s, 1)} s</span>
              </button>
            ))}
          </div>
        </section>
        <section className="panel tight stack">
          <h3>Export</h3>
          <div className="controls" id="exports">
            <button className="sm" id="export-pdf" onClick={() => download("pdf")}>PDF report</button>
            <button className="sm" id="export-csv" onClick={() => download("csv")}>Event CSV</button>
            <button className="sm" id="export-json" onClick={() => download("json")}>Detailed JSON</button>
            <button className="sm" id="export-csv-v01" onClick={() => download("csv-v01")} title="Same columns as ARGUS v0.1">v0.1 CSV</button>
            <button className="sm" id="export-html" onClick={() => download("html")} title="Printable page">Printable HTML</button>
          </div>
          <NexusSend doc={doc} />
          <div className="controls">
            {own && snap.state === "review" && <button className="primary sm" id="save-history" disabled={!canSave} onClick={save}
              title={canSave ? "" : !service?.storage?.available ? "Encrypted history is not available on this computer" : "The participant did not consent to saving"}>Save to history</button>}
            {snap.state === "saved" && <span className="pill ok">✓ Saved</span>}
            <button className="sm" id="discard" onClick={discard}>{own && snap.state === "review" ? "Discard session" : "Close"}</button>
          </div>
          {own && snap.state === "review" && !canSave && <small>{!service?.storage?.available ? service?.storage?.reason : "Saving is off: the participant did not consent to persistence."}</small>}
        </section>
      </div>
      <div className="body">
        {snap.state === "failed" && <div className="notice error" role="alert">This session stopped early because of a processing fault. Capture is off; what was collected is shown as recorded.</div>}
        {doc.signal_summary && doc.signal_summary.status !== "ok" && (
          <section className={"panel tight"} id="signal-summary" role="status">
            <h2>{doc.signal_summary.status === "insufficient" ? "✕ Insufficient signal" : "! Some comparisons are unavailable"}</h2>
            <ul style={{ margin: ".3rem 0 0", paddingLeft: "1.1rem", fontSize: ".8rem" }}>
              {Object.entries(doc.signal_summary.channels).filter(([, c]: any) => c.status !== "ok").map(([ch, c]: any) => (
                <li key={ch}><b>{c.label}</b>: {c.prompts_usable} of {c.prompts_compared} prompts usable. {c.reasons.map(reasonText).join(" ")}{c.recovery.length ? <span className="muted"> What to do: {c.recovery.join(" ")}</span> : null}</li>
              ))}
            </ul>
          </section>
        )}
        <section className="panel tight">
          <div className="transport" id="transport">
            <button id="play" onClick={() => { if (cursor >= range[1] - 0.05) setCursor(range[0]); setPlaying(!playing); }}>{playing ? "❚❚ Pause" : "▶ Play"}</button>
            <label className="row" style={{ gap: ".3rem" }}><small>Speed</small>
              <select id="speed" value={speed} style={{ width: "auto" }} onChange={(e) => setSpeed(Number(e.target.value))}>{[0.5, 1, 2, 4, 8].map((s) => <option key={s} value={s}>{s}×</option>)}</select></label>
            <input type="range" id="scrub" min={range[0]} max={range[1]} step={0.1} value={Math.min(range[1], Math.max(range[0], cursor))} aria-label="Replay position"
              onChange={(e) => { setPlaying(false); setCursor(Number(e.target.value)); }} />
            <span className="num" id="cursor-time">{clock(cursor)} / {clock(end)}</span>
            <div className="seg" role="group" aria-label="Compare against">
              {[["primary", "Prompt's reference"], ["quiet_rest", "Quiet rest"], ["neutral_speech", "Neutral speech"]].map(([k, l]) => <button key={k} aria-pressed={refKey === k} onClick={() => setRefKey(k)}>{l}</button>)}
            </div>
          </div>
          <div className="chips" style={{ marginTop: ".45rem" }} role="group" aria-label="Signals shown">
            {feats.map((f) => <button key={f} className="chip" aria-pressed={!off[f]} onClick={() => setOff({ ...off, [f]: !off[f] })}><i className="swatch" style={{ background: COLORS[f] }} />{doc.features[f]?.label || f}</button>)}
          </div>
        </section>
        <div className="rtraces" id="review-traces">
          {shown.map((fid) => {
            const f = doc.features[fid]; const s = doc.samples?.[fid]; const v = at(s, cursor);
            const base = doc.baselines?.[refFor(ev)]?.[fid]?.value ?? null;
            return (
              <div className="trace" key={fid} data-feature={fid}>
                <div className="meta">
                  <span className="name"><i className="swatch" style={{ background: COLORS[fid] }} />{f.label}</span>
                  <span className="val" style={{ color: COLORS[fid] }}>{fixed(v, f.precision)}<small>{f.unit}</small></span>
                  <span className="delta num">{v !== null && base !== null ? `${signed(v - base, f.precision)} vs ${REFS[refFor(ev)]}` : !s ? "no samples recorded" : v === null ? "no usable sample here" : `no ${REFS[refFor(ev)]} baseline`}</span>
                </div>
                <Trace feature={fid} series={s} range={range} baseline={base} markers={markers} span={ev ? [ev.start_s, evEnd(ev)] : null} cursor={cursor}
                  label={`${f.label}, ${clock(range[0])} to ${clock(range[1])}`} onPick={(t) => { setPlaying(false); setCursor(Math.max(0, Math.min(end, t))); }} />
              </div>
            );
          })}
          <div className="axis"><span>{clock(range[0])}</span><span>All charts share this window · gaps are preserved · click a chart to move the cursor</span><span>{clock(range[1])}</span></div>
        </div>
        {ev ? (
          <section className="panel tight" id="event-detail">
            <div className="between"><h2>{ev.name} <small className="num">· {clock(ev.start_s)} – {clock(evEnd(ev))} · {ev.status}</small></h2>
              <small>{["quiet_baseline", "speaking_baseline"].includes(ev.type) ? "This block is a reference; it has no change of its own." : `Compared with ${REFS[refFor(ev)]}`}</small></div>
            <table>
              <thead><tr><th>Measurement</th><th className="n">Value</th><th className="n">Baseline</th><th className="n">Signed change</th><th className="n">Valid</th><th className="n">Coverage</th><th>Quality</th><th>If missing or limited, why</th><th></th></tr></thead>
              <tbody>
                {feats.flatMap((fid) => {
                  const f = doc.features[fid], m = ev.measurements[fid];
                  if (!m) return [];
                  const firstMove = fid === feats.find((x) => MOVEMENT.includes(x) && ev.measurements[x]);
                  const c = m.changes?.[refFor(ev)] || {}; const isBase = ["quiet_baseline", "speaking_baseline"].includes(ev.type);
                  const why = m.reason || (isBase ? null : c.reason);
                  const left = Object.entries((m.rejections || {}) as Record<string, number>)[0];      // the largest share of this window that was left out, and why
                  return [
                    firstMove && <tr key="movement-group" className="group" id="movement-group"><td colSpan={9}>Facial movement <small>· shows that part of the face moved, not why. No expression or feeling is named.</small></td></tr>,
                    <tr key={fid} data-feature={fid}>
                      <td><i className="swatch" style={{ background: COLORS[fid] }} /> {f.label}</td>
                      <td className="n">{fixed(m.value, f.precision)} <small>{f.unit}</small></td>
                      <td className="n">{isBase ? "—" : fixed(c.baseline, f.precision)}</td>
                      <td className="n" data-change>{isBase ? "—" : signed(c.change, f.precision)}{m.drift ? " ⚠" : ""}</td>
                      <td className="n">{m.valid_s === null || m.valid_s === undefined ? "?" : fixed(m.valid_s, 1) + " s"}</td>
                      <td className="n">{pct(m.coverage)}</td>
                      <td><span className={"state " + m.state} title={STATE_HELP[m.state]}>{m.state}</span></td>
                      <td data-caution={m.caution || ""}>{why ? reasonText(why) + (m.underlying ? ` (${reasonText(m.underlying)})` : "")
                        : m.caution ? `${reasonText(m.caution)} (${Object.entries(m.caution_detail || {}).map(([k, v]) => `${k === "head_yaw" ? "yaw" : "pitch"} ${signed(v as number, 0)}°`).join(", ")})`
                        : m.state === "Limited" && left ? `${reasonText(left[0])} (${Math.round(100 * left[1])}% of this window left out)` : ""}</td>
                      <td><button className="sm" onClick={() => setExplain(fid)} aria-label={`Explain ${f.label}`}>Explain</button></td>
                    </tr>,
                  ];
                })}
              </tbody>
            </table>
            {ev.narrative?.length > 0 && <ul style={{ margin: ".5rem 0 0", paddingLeft: "1.1rem" }} id="narrative">{ev.narrative.map((n: string, i: number) => <li key={i}>{n}</li>)}</ul>}
            <div className="row wrap" style={{ marginTop: ".4rem" }}>
              {ev.speech && <small className="num">Voice activity: {ev.speech.speech_time_s} s speaking · {ev.speech.pause_count} pauses{ev.speech.voice_at_prompt_start ? " · already speaking when the prompt appeared" : ev.speech.voice_onset_latency_s !== null && ev.speech.voice_onset_latency_s !== undefined ? ` · first sound ${ev.speech.voice_onset_latency_s} s after the prompt` : ""}{ev.speech.operator_voice_s ? ` · ${ev.speech.operator_voice_s} s marked as the operator's voice and left out${ev.speech.latency_after_operator_s !== null && ev.speech.latency_after_operator_s !== undefined ? ` (first sound ${ev.speech.latency_after_operator_s} s after the operator stopped)` : ""}` : ""} ({ev.speech.method})</small>}
              {ev.blinks && <small className="num">Blinks: {ev.blinks.count === null ? `unavailable — ${reasonText(ev.blinks.reason)}` : `${ev.blinks.count}${ev.blinks.per_min !== null ? ` (${ev.blinks.per_min}/min)` : ""}`}</small>}
            </div>
            {task && (
              <div style={{ marginTop: ".6rem" }}><h3>Task response for this prompt (recorded answer, not a measurement)</h3>
                <p>{task.prompt} → {task.answer === null ? <b>{task.status.replace("_", " ")}</b> : <><b>{task.answer}</b>{task.correct === null ? "" : task.correct ? " ✓ correct" : " ✕ incorrect"}{task.latency_s !== null ? ` · ${task.latency_s} s` : ""}</>}</p></div>
            )}
          </section>
        ) : (
          <>
            <section className="panel tight" id="baselines">
              <h2>Baselines</h2>
              <table><thead><tr><th>Reference</th><th>Measurement</th><th className="n">Value</th><th className="n">Valid</th><th className="n">Coverage</th><th>Status</th><th>Why / when measured</th></tr></thead>
                <tbody>{Object.entries(doc.baselines || {}).flatMap(([ref, entries]: any) => PRIMARY.filter((f) => entries[f] && !["not_selected"].includes(entries[f].reasons?.[0])).map((fid) => {
                  const b = entries[fid], f = doc.features[fid];
                  return <tr key={ref + fid}><td>{REFS[ref]}</td><td>{f.label}</td><td className="n">{fixed(b.value, f.precision)} <small>{f.unit}</small></td>
                    <td className="n">{b.valid_s === null || b.valid_s === undefined ? "?" : b.valid_s + " s"}</td><td className="n">{pct(b.coverage)}</td>
                    <td><span className={"state " + (b.status === "ok" ? "Ready" : "Unavailable")}>{b.status}</span></td>
                    <td>{(b.reasons || []).map(reasonText).join(" ")}{b.intervals?.length && b.status === "ok" ? `measured ${b.intervals.map((i: any) => `${clock(i[0])}–${i[1] === null ? "?" : clock(i[1])}`).join(", ")}${b.attempts > 1 ? ` (attempt ${b.attempts})` : ""}` : ""}</td></tr>;
                }))}</tbody></table>
            </section>
            <section className="panel tight" id="tasks">
              <h2>Task results <small>· recorded answers, kept apart from measurements</small></h2>
              <table><thead><tr><th>Task</th><th>Kind</th><th>Prompt</th><th>Answer</th><th>Result</th><th className="n">Latency</th><th>Status</th></tr></thead>
                <tbody>{doc.task_results.map((t: any) => <tr key={t.event_index} className="click" onClick={() => pick(doc.events.find((e: any) => e.index === t.event_index))}>
                  <td>{t.name}</td><td>{String(t.outcome_kind).replace(/_/g, " ")}</td><td>{t.prompt}</td><td>{t.answer ?? "—"}</td>
                  <td>{t.correct === null ? "—" : t.correct ? "✓ correct" : "✕ incorrect"}</td><td className="n">{t.latency_s === null ? "—" : t.latency_s + " s"}</td><td>{t.status.replace("_", " ")}</td></tr>)}
                  {!doc.task_results.length && <tr><td colSpan={7} className="muted">No task responses in this session.</td></tr>}</tbody></table>
            </section>
            {doc.item_series?.length > 0 && (
              <section className="panel tight" id="item-series">
                <h2>Items shown one at a time <small>· descriptive changes for each item, with its exact onset</small></h2>
                <table><thead><tr><th>#</th><th>Item</th><th>Shown earlier</th><th className="n">Onset</th>{PRIMARY.filter((f) => doc.features[f] && shown.includes(f)).map((f) => <th className="n" key={f}>{doc.features[f].label} Δ</th>)}</tr></thead>
                  <tbody>{doc.item_series.map((it: any) => { const e = doc.events.find((x: any) => x.index === it.event_index); return (
                    <tr key={it.event_index} className="click" onClick={() => pick(e)}><td className="num">{it.position + 1}</td><td>{it.item}</td><td>{it.was_shown ? "yes" : "no"}</td><td className="n">{clock(it.onset_s)}</td>
                      {PRIMARY.filter((f) => doc.features[f] && shown.includes(f)).map((f) => <td className="n" key={f} title={e.measurements[f]?.reason ? reasonText(e.measurements[f].reason) : ""}>{signed(e.measurements[f]?.change, doc.features[f].precision)}</td>)}</tr>); })}</tbody></table>
                <small>These are measurements beside a label. A difference between items does not show recognition, memory or concealment.</small>
              </section>
            )}
            <section className="panel tight">
              <h2>Notices, annotations and limits</h2>
              <div className="notices" style={{ marginTop: ".4rem" }}>
                {doc.notices.map((n: any, i: number) => <div key={"n" + i} className={"notice " + n.level}>{n.t !== null && n.t !== undefined ? clock(n.t) + " · " : ""}{n.message}</div>)}
                {doc.annotations.map((a: any, i: number) => <div key={"a" + i} className="notice info">Note{a.t !== null && a.t !== undefined ? " at " + clock(a.t) : ""}: {a.text}</div>)}
              </div>
              <ul style={{ margin: ".5rem 0 0", paddingLeft: "1.1rem", color: "var(--muted)", fontSize: ".78rem" }}>{doc.limitations.map((l: string, i: number) => <li key={i}>{l}</li>)}</ul>
            </section>
          </>
        )}
      </div>
      {explain && ev && <Explain doc={doc} ev={ev} fid={explain} refKey={refKey} onClose={() => setExplain(null)} />}
    </div>
  );
}
