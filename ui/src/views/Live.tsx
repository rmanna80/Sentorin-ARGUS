import { useEffect, useState } from "react";
import { act, loadDocument, participantUrl } from "../api";
import { startCamera, startMic } from "../capture";
import { CameraView } from "../CameraView";
import { StatusPill, Trace, TraceMeta } from "../components";
import { clock, pct, signed } from "../format";
import { CHANNEL_ICON, ChannelId, MOVEMENT, PRIMARY, SECONDARY, reasonText, setState, useApp } from "../store";

const WINDOW_S = 30;
const REF: Record<string, string> = { quiet_rest: "quiet rest", neutral_speech: "neutral speech" };

function retryChannel(id: ChannelId) {
  if (id === "camera") return startCamera();
  if (id === "audio") return startMic();
  return act("/api/devices/pulse/start");
}

function BaselineReview() {
  const pr = useApp((s) => s.snapshot.baseline_review);
  const channels = useApp((s) => s.snapshot.channels);
  const [pick, setPick] = useState<Record<string, boolean>>({});
  if (!pr) return null;
  const weak: any[] = pr.weak;
  const chosen = weak.map((w) => w.channel).filter((c) => pick[c] !== false);
  return (
    <section className="panel stack" id="baseline-review" role="alertdialog" aria-label="Baseline needs attention">
      <h3>Baseline needs attention</h3>
      <h2>The {REF[pr.reference]} baseline is not usable for {weak.length === 1 ? "one input" : `${weak.length} inputs`}</h2>
      {pr.ok.length > 0 && <p className="good">✓ Kept as measured: {pr.ok.map((c: string) => channels?.[c as ChannelId]?.label).join(", ")}. Retrying another input does not touch these.</p>}
      {weak.map((w) => {
        const f = w.features[0];
        const top = Object.entries(f.rejections || {})[0] as [string, number] | undefined;
        const live = channels?.[w.channel as ChannelId];
        return (
          <label className="check" key={w.channel} data-weak={w.channel}>
            <input type="checkbox" checked={pick[w.channel] !== false} onChange={(e) => setPick({ ...pick, [w.channel]: e.target.checked })} />
            <span><b>{CHANNEL_ICON[w.channel]} {w.label}</b> — {top ? `${reasonText(top[0])} (${pct(top[1])} of the baseline)` : reasonText(f.reasons?.[0])}<br />
              <small className="num">{f.valid_s ?? 0} s usable of {f.required_valid_s} s needed · coverage {pct(f.coverage)} · now: {live?.text}</small>
              {live && live.status === "unavailable" && <><br /><button className="sm" onClick={(e) => { e.preventDefault(); retryChannel(w.channel); }}>↻ Reconnect {w.label.toLowerCase()} first</button></>}
            </span>
          </label>
        );
      })}
      <div className="controls">
        <button className="primary" id="baseline-retry" disabled={!chosen.length} onClick={() => act("/api/session/baseline", { action: "retry", channels: chosen })}>↻ Retry {chosen.length === weak.length ? "these inputs" : "selected only"}</button>
        <button id="baseline-extend" disabled={!chosen.length} onClick={() => act("/api/session/baseline", { action: "extend", channels: chosen, seconds: 20 })}>+ Extend 20 s</button>
        <button id="baseline-continue" onClick={() => act("/api/session/baseline", { action: "continue" })}>Continue without {weak.length === 1 ? "it" : "them"}</button>
      </div>
      <small>Inputs you leave out continue as unavailable: their changes are shown as missing with this reason, never estimated.</small>
    </section>
  );
}

export function Live() {
  const snap = useApp((s) => s.snapshot);
  const series = useApp((s) => s.series);
  const version = useApp((s) => s.seriesVersion);
  const features = useApp((s) => s.features);
  const doc = useApp((s) => s.doc);
  const [more, setMore] = useState(false);
  const [moves, setMoves] = useState(false);
  const [showCam, setShowCam] = useState(true);
  const [note, setNote] = useState("");
  const step = snap.step;
  const running = ["quiet_baseline", "speaking_baseline", "tasks", "recovery"].includes(snap.state);
  const active = running || snap.state === "paused" || snap.state === "baseline_review";

  useEffect(() => { if (snap.session && !snap.session.static && (snap.events_done || 0) > 0) loadDocument(); }, [snap.events_done, snap.session?.id]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || e.ctrlKey || e.metaKey || e.altKey) return;
      const n = Number(e.key);
      if (step?.options && n >= 1 && n <= step.options.length) act("/api/session/respond", { answer: step.options[n - 1] });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [step?.options?.join("|")]);

  // "I am speaking": held by the operator while they talk, so their voice is not counted as the participant's.
  const micInUse = !!snap.channels?.audio?.selected;
  const canMark = running && micInUse;
  const speaking = (on: boolean) => { if (on ? canMark && !snap.operator_voice : snap.operator_voice) act("/api/session/operator_voice", { on }, true); };
  useEffect(() => {
    if (!canMark) return;
    const typing = (e: KeyboardEvent) => { const el = e.target as HTMLElement; return el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || e.ctrlKey || e.metaKey || e.altKey; };
    const down = (e: KeyboardEvent) => { if (e.key.toLowerCase() === "v" && !e.repeat && !typing(e)) act("/api/session/operator_voice", { on: true }, true); };
    const up = (e: KeyboardEvent) => { if (e.key.toLowerCase() === "v") act("/api/session/operator_voice", { on: false }, true); };
    const lost = () => act("/api/session/operator_voice", { on: false }, true);      // a key released in another window is never seen here
    window.addEventListener("keydown", down); window.addEventListener("keyup", up); window.addEventListener("blur", lost);
    return () => { window.removeEventListener("keydown", down); window.removeEventListener("keyup", up); window.removeEventListener("blur", lost); };
  }, [canMark]);

  if (!snap.session || snap.session.static || !active) {
    return (
      <div className="panel stack" style={{ maxWidth: "40rem", margin: "2rem auto" }}>
        <h2>No session is running</h2>
        <p>{snap.state === "review" ? "The last session has ended and is ready to review." : "Start a demo or set up a live session from Home."}</p>
        <div className="row"><button className="primary" onClick={() => setState({ view: snap.state === "review" ? "review" : "home" })}>{snap.state === "review" ? "Open review" : "Go to Home"}</button></div>
      </div>
    );
  }
  const now = snap.elapsed_s || 0;
  const range: [number, number] = [Math.max(0, now - WINDOW_S), Math.max(WINDOW_S, now)];
  const markers = ((snap as any).timeline || []).map((e: any) => ({ t: e.start_s, label: e.name }));
  const refLabel = REF[snap.comparison_reference || "quiet_rest"];
  const sel = snap.channels || ({} as any);
  const shown = [...PRIMARY, ...(more ? SECONDARY.filter((f) => !MOVEMENT.includes(f)) : []), ...(moves ? MOVEMENT : [])]
    .filter((f) => features[f] && sel[features[f].channel]?.selected);
  const events: any[] = (doc?.events || []).filter((e: any) => e.end_s !== null);
  const paused = snap.state === "paused";

  return (
    <div className="console">
      <div className="left">
        {snap.state === "baseline_review" ? <BaselineReview /> : (
          <section className="panel prompt" aria-live="polite" id="prompt">
            <div className="between">
              <h3 id="phase">{step ? `${step.index + 1} / ${step.total} · ${step.name}` : paused ? "Paused" : "…"}</h3>
              <span className="count num" id="countdown" aria-label="Time remaining">{clock(step ? Math.ceil(step.remaining_s) : null)}</span>
            </div>
            <div className="bar-track" aria-hidden="true"><div style={{ width: step ? `${Math.min(100, (100 * step.elapsed_s) / step.duration_s)}%` : 0 }} /></div>
            <div className="task" id="task">{step?.prompt || step?.name}</div>
            <p id="guide">{paused ? "Paused. The prompt timer is stopped." : step?.answered ? "Answer recorded. Wait for the next prompt." : step?.guide}</p>
            {step?.options && !paused && (
              <div className="choices" id="choices" role="group" aria-label="Answer options">
                {step.options.map((o, i) => <button key={o} title={`Press ${i + 1}`} onClick={() => act("/api/session/respond", { answer: o })}>{o}</button>)}
              </div>
            )}
            {step?.channels && <small>Re-measuring: {step.channels.join(", ")}. Other inputs keep the baseline they already have.</small>}
          </section>
        )}
        <section className="panel tight">
          <div className="controls" id="controls">
            {paused
              ? <button className="primary" id="resume" onClick={() => act("/api/session/resume")} disabled={snap.paused?.reason === "hidden"}>▶ Resume</button>
              : <button id="pause" disabled={!running} onClick={() => act("/api/session/pause", { reason: "user" })}>❚❚ Pause</button>}
            <button id="skip" disabled={!running} onClick={() => act("/api/session/skip")}>⤼ Skip prompt</button>
            {micInUse && (
              <button id="operator-voice" className={snap.operator_voice ? "held" : ""} aria-pressed={!!snap.operator_voice} disabled={!canMark}
                title="Hold while you are the one talking (or hold V). That stretch is left out of the participant's voice measures. It marks time; it does not recognise voices."
                onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); speaking(true); }} onPointerUp={() => speaking(false)} onPointerCancel={() => speaking(false)}
                onKeyDown={(e) => { if ((e.key === " " || e.key === "Enter") && !e.repeat) speaking(true); }} onKeyUp={(e) => { if (e.key === " " || e.key === "Enter") speaking(false); }}>
                {snap.operator_voice ? "● Marking your voice…" : "🎙 Hold while you speak (V)"}
              </button>
            )}
            <button id="finish" onClick={() => act("/api/session/end")}>■ End &amp; review</button>
            <button id="participant-view" onClick={() => window.open(participantUrl(), "argus-participant", "popup,width=1100,height=720")} title="Opens the prompt, timer and withdraw button in a separate window, without live readings">⧉ Participant view</button>
          </div>
          <form className="row" style={{ marginTop: ".45rem" }} onSubmit={(e) => { e.preventDefault(); if (note.trim()) act("/api/session/annotate", { text: note }).then(() => setNote("")); }}>
            <input type="text" id="note" value={note} maxLength={500} placeholder="Add a note at this moment…" aria-label="Annotation" onChange={(e) => setNote(e.target.value)} />
            <button className="sm" id="annotate" disabled={!note.trim()}>Annotate</button>
          </form>
        </section>
        <section className="panel tight" aria-label="Devices">
          <div className="devs" id="devices">
            {(Object.keys(sel) as ChannelId[]).map((id) => {
              const c = sel[id];
              return (
                <div className="dev" key={id} data-channel={id} data-status={c.status}>
                  <span aria-hidden="true">{CHANNEL_ICON[id]}</span><span>{c.label}{c.kind === "simulated" ? " (simulated)" : ""}</span>
                  <span className="row">{c.selected && ["unavailable"].includes(c.status) && snap.session?.mode === "live" && <button className="sm" onClick={() => retryChannel(id)}>↻ Retry</button>}<StatusPill status={c.status} /></span>
                  {c.selected && c.status !== "ok" && <span className="why">{c.text}{c.waived ? " — continuing without it." : ""}</span>}
                </div>
              );
            })}
          </div>
        </section>
        {snap.session?.mode === "live" && sel.camera?.selected && (
          <section className="panel tight" aria-label="Camera tracking">
            <div className="between"><h3>Camera tracking</h3><button className="sm" id="toggle-camera" aria-pressed={showCam} onClick={() => setShowCam(!showCam)}>{showCam ? "Hide" : "Show"}</button></div>
            {showCam && <div style={{ marginTop: ".4rem" }}><CameraView compact /></div>}
          </section>
        )}
        <div className="notices" id="notices" aria-live="polite">
          {(snap.notices || []).slice(-3).reverse().map((n: any, i: number) => <div key={i} className={"notice " + n.level}>{n.message}</div>)}
        </div>
      </div>
      <div className="rightcol">
        <div className="between">
          <h2>Synchronized traces <small className="num">· elapsed {clock(now)}</small></h2>
          <div className="row">
            {snap.condition === "degraded" && <span className="pill warn">! Degraded: an input is unusable</span>}
            {sel.camera?.selected && <button className="sm" id="toggle-movement" aria-pressed={moves} title="Brow, lips, jaw, iris position and head movement. Measurements only: no expression or feeling is named." onClick={() => setMoves(!moves)}>{moves ? "Hide facial movement" : "Facial movement"}</button>}
            <button className="sm" aria-pressed={more} onClick={() => setMore(!more)}>{more ? "Fewer signals" : "More signals"}</button>
          </div>
        </div>
        <div className="traces" id="traces">
          {shown.map((fid) => {
            const f = features[fid], l = snap.latest?.[fid];
            return (
              <div className="trace" key={fid} data-feature={fid}>
                <TraceMeta f={f} value={l?.value} change={l?.change} quality={l?.quality} reason={l?.reason || (sel[f.channel]?.status !== "ok" ? sel[f.channel]?.reason : null)} refLabel={refLabel} />
                <Trace feature={fid} series={series[fid]} range={range} baseline={l?.baseline} markers={markers} version={version} label={`${f.label} over the last ${WINDOW_S} seconds`} />
              </div>
            );
          })}
        </div>
        <div className="axis"><span>{clock(range[0])}</span><span>Dashed line: baseline · amber ticks: unusable samples · gaps are left as gaps</span><span>{clock(range[1])}</span></div>
        <section className="panel tight" style={{ maxHeight: "9.5rem", overflow: "auto" }} aria-label="Completed prompts">
          <table id="events">
            <thead><tr><th>Event</th><th className="n">Start</th>{PRIMARY.filter((f) => features[f]).map((f) => <th className="n" key={f}>{features[f].label} Δ</th>)}<th>Answer</th></tr></thead>
            <tbody>
              {events.map((e) => {
                const task = doc.task_results.find((t: any) => t.event_index === e.index);
                const base = ["quiet_baseline", "speaking_baseline"].includes(e.type);
                return (
                  <tr key={e.index}><td>{e.name}{e.status !== "finished" ? ` (${e.status})` : ""}</td><td className="n">{clock(e.start_s)}</td>
                    {PRIMARY.filter((f) => features[f]).map((f) => { const m = e.measurements[f]; return <td className="n" key={f} title={m?.reason || m?.change_reason ? reasonText(m.reason || m.change_reason) : ""}>{base ? "baseline" : signed(m?.change, features[f].precision)}</td>; })}
                    <td>{task ? (task.answer === null ? task.status.replace("_", " ") : `${task.answer} ${task.correct === null ? "" : task.correct ? "✓" : "✕"}`) : "—"}</td></tr>
                );
              })}
              {!events.length && <tr><td colSpan={7} className="muted">Completed prompts and their signed changes from baseline appear here.</td></tr>}
            </tbody>
          </table>
        </section>
      </div>
    </div>
  );
}
