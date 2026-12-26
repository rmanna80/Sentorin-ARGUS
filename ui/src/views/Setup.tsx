import { useEffect, useState } from "react";
import { discard } from "../actions";
import { act, api } from "../api";
import { startCamera, startMic, stopCamera, stopMic } from "../capture";
import { CameraView } from "../CameraView";
import { StatusPill } from "../components";
import { duration, fixed } from "../format";
import { CHANNEL_ICON, ChannelId, setState, useApp } from "../store";

const INPUTS: { id: ChannelId; title: string; what: string }[] = [
  { id: "camera", title: "Camera — face geometry", what: "Frames are analysed on this computer for landmark geometry: eye and mouth opening, blinks and head pose. Each frame is discarded after analysis. No video is recorded and no one is identified or matched." },
  { id: "audio", title: "Microphone — sound level and voice activity", what: "Audio is reduced to level numbers inside this window (loudness, clipping, speech-band energy). Raw audio is not recorded and does not leave the window." },
  { id: "pulse", title: "Pulse + motion sensor (optional USB bridge)", what: "Infrared pulse samples and hand movement from an ESP32 bridge on a serial port. Leave this off if you do not have one." },
];

function Consent() {
  const service = useApp((s) => s.service);
  const snap = useApp((s) => s.snapshot);
  const [sel, setSel] = useState<Record<string, boolean>>({ camera: true, audio: true, pulse: false });
  const [transcription, setTranscription] = useState(false);
  const [persistence, setPersistence] = useState(false);
  const [caseRecord, setCaseRecord] = useState(false);
  const [agree, setAgree] = useState(false);
  const channels = Object.keys(sel).filter((k) => sel[k]);
  const grant = async () => {
    const out = await act("/api/session/consent", { agree: true, channels, transcription, persistence, case_record: caseRecord });
    if (!out) return;
    if (channels.includes("camera")) await startCamera();
    if (channels.includes("audio")) await startMic();
  };
  const t = snap.session?.template;
  return (
    <div className="setup">
      <div><h1>Consent</h1><p>Nothing is switched on yet. Choose the inputs for “{t?.name}” ({duration(t?.estimated_duration_s || 0)}), read this with the participant, then record their consent.</p>
        {(t?.short_prompts || []).length > 0 && <p id="short-prompts-note"><small>Some prompts in this protocol are too short for every measurement: {t.short_prompts.map((x: any) => `${x.step} (no ${x.measurements.map((m: any) => m.label.toLowerCase()).join(", ")})`).join("; ")}. Those cells will say so in the review.</small></p>}</div>
      <div className="panel stack">
        <h3>Inputs for this session</h3>
        {INPUTS.map((i) => (
          <label className="check" key={i.id}>
            <input type="checkbox" id={"use-" + i.id} checked={!!sel[i.id]} onChange={(e) => setSel({ ...sel, [i.id]: e.target.checked })} />
            <span><b>{i.title}</b><br /><small>{i.what}</small></span>
          </label>
        ))}
      </div>
      <div className="panel stack">
        <h3>Optional, each needs its own yes</h3>
        <label className="check">
          <input type="checkbox" id="opt-transcription" checked={transcription} disabled={!service?.transcriber?.available || !sel.audio} onChange={(e) => setTranscription(e.target.checked)} />
          <span><b>Local transcription for speaking rate and pauses</b><br />
            <small>{service?.transcriber?.available ? "Words are recognised on this computer to time speech. Text is not kept after the measures are computed." : "Not available: no local speech model is installed. Sound level and voice activity still work without it."}</small></span>
        </label>
        <label className="check">
          <input type="checkbox" id="opt-persistence" checked={persistence} disabled={!service?.storage?.available} onChange={(e) => setPersistence(e.target.checked)} />
          <span><b>Allow this session to be saved to encrypted history afterwards</b><br />
            <small>{service?.storage?.available ? `Only derived measurements are saved, encrypted on this computer (${service.storage.protection}). Without this, the session exists only in memory.` : "Not available on this computer, so the session will exist only in memory."}</small></span>
        </label>
        <label className="check">
          <input type="checkbox" id="opt-case-record" checked={caseRecord} onChange={(e) => setCaseRecord(e.target.checked)} />
          <span><b>Allow a record of this interview to be filed with a case{snap.session?.case_reference ? ` (case ${snap.session.case_reference.case_number})` : ""}</b><br />
            <small>The record lists when the interview took place, what was asked, the answers chosen on screen, the interviewer's notes and this consent. It never contains pulse, face or voice measurements. Without this yes, no such record can be made or sent.</small></span>
        </label>
      </div>
      <div className="panel stack">
        <h3>What happens to the data</h3>
        <dl className="kv">
          <dt>Processing</dt><dd>On this computer only. No remote analysis, no analytics, and nothing is ever uploaded on its own.</dd>
          <dt>Case file</dt><dd id="case-record-status">{caseRecord ? `With the yes above, the interviewer may file an interview record${snap.session?.case_reference ? ` with case ${snap.session.case_reference.case_number}` : ""}: the prompts, on-screen answers, notes and this consent. Measurements are never part of it.` : "Nothing from this session goes to a case file."}</dd>
          <dt>Kept</dt><dd>Derived measurements, in memory, until you save, discard or close. No raw audio or video recording.</dd>
          <dt>Withdrawal</dt><dd>The participant can withdraw at any moment with one button. Capture stops and the session is cleared immediately. Files already exported stay where they were saved and cannot be recalled.</dd>
          <dt>Limits</dt><dd>These measurements cannot show whether someone is being truthful. Not for screening, legal, forensic or medical use.</dd>
        </dl>
        <label className="check"><input type="checkbox" id="agree" checked={agree} onChange={(e) => setAgree(e.target.checked)} />
          <span><b>The participant is here, has read this, and consents to capture and processing of the selected inputs.</b></span></label>
        <div className="row">
          <button className="primary big" id="grant" disabled={!agree || !channels.length} onClick={grant}>Record consent and check devices</button>
          <button id="decline" onClick={() => act("/api/session/consent", { agree: false, channels: [] }).then(() => setState({ view: "home" }))}>Cancel — no consent</button>
        </div>
      </div>
    </div>
  );
}

function Diag({ health }: { health?: Record<string, number | null> }) {
  if (!health) return null;
  return (
    <details><summary><small>Diagnostics</small></summary>
      <dl className="kv num" style={{ fontSize: ".74rem", marginTop: ".3rem" }}>
        {Object.entries(health).map(([k, v]) => <span key={k} style={{ display: "contents" }}><dt>{k.replace(/_/g, " ")}</dt><dd>{v === null ? "—" : String(v)}</dd></span>)}
      </dl>
    </details>
  );
}

function DeviceCheck() {
  const snap = useApp((s) => s.snapshot);
  const local = useApp((s) => s.local);
  const features = useApp((s) => s.features);
  const [ports, setPorts] = useState<any[]>([]);
  const [port, setPort] = useState("");
  const ch = snap.channels!;
  const latest = snap.latest || {};
  const selected = (id: ChannelId) => ch[id]?.selected;
  const scan = () => api("/api/devices/pulse/discover").then((r) => { setPorts(r.devices); if (!port && r.devices[0]) setPort(r.devices[0].port); }).catch(() => {});
  useEffect(() => { if (selected("pulse")) scan(); }, []);
  const ready = Object.values(ch).filter((c) => c.selected && c.status === "ok").length;
  const wanted = Object.values(ch).filter((c) => c.selected).length;
  const level = latest.audio_level?.value;
  const t = snap.session?.template;
  const val = (id: string) => latest[id]?.value;
  return (
    <div className="setup">
      <div className="between wrap">
        <div><h1>Device check</h1><p>Consent is recorded. Frame the camera, check the microphone level and sensor contact. Nothing is measured against a baseline until you begin.</p></div>
        <div className="row">
          <button id="cancel-setup" onClick={discard}>Cancel</button>
          <button className="primary big" id="begin" disabled={!ready} onClick={() => act("/api/session/begin")}>
            {ready === wanted ? "Begin session" : ready ? `Continue with ${ready} of ${wanted} inputs` : "Waiting for a device…"}
          </button>
        </div>
      </div>
      <div className="devgrid">
        {(["camera", "audio", "pulse"] as ChannelId[]).map((id) => {
          const c = ch[id];
          if (!c.selected) return <section className="panel stack" key={id}><div className="between"><h2>{CHANNEL_ICON[id]} {c.label}</h2><StatusPill status="off" word="Not selected" /></div><p>Not part of this session.</p></section>;
          return (
            <section className="panel stack" key={id} data-channel={id} data-status={c.status}>
              <div className="between"><h2><span aria-hidden="true">{CHANNEL_ICON[id]}</span> {c.label}</h2><StatusPill status={c.status} /></div>
              <p role="status">{c.text}</p>
              {id === "camera" && (
                <>
                  <CameraView />
                  <small>Centre one face in the oval, in even light. {local.cameraLabel || ""}</small>
                  <div className="row"><button id="retry-camera" onClick={() => startCamera()}>↻ Retry camera</button><button className="ghost" onClick={() => { stopCamera(); act("/api/devices/camera/stop"); }}>Turn off</button></div>
                </>
              )}
              {id === "audio" && (
                <>
                  <div className="meter" role="img" aria-label={`Level ${fixed(level, 1)} dBFS`}><i style={{ width: `${Math.max(0, Math.min(100, ((level ?? -90) + 90) / 0.9))}%` }} /></div>
                  <small className="num">{fixed(level, 1)} dBFS · voice activity {fixed(val("speech_fraction"), 2)} · {c.health?.rate_hz ?? "—"} blocks/s<br />Speak normally: the bar should move well clear of its resting position without reaching the end. {local.audioLabel || ""}</small>
                  <div className="row"><button id="retry-audio" onClick={() => startMic()}>↻ Retry microphone</button><button className="ghost" onClick={() => { stopMic(); act("/api/devices/audio/stop"); }}>Turn off</button></div>
                </>
              )}
              {id === "pulse" && (
                <>
                  <label><span className="lbl">Serial port (115200 baud)</span>
                    <select id="port" value={port} onChange={(e) => setPort(e.target.value)}>
                      {!ports.length && <option value="">No serial ports found</option>}
                      {ports.map((p) => <option key={p.port} value={p.port}>{p.port} — {p.description}</option>)}
                    </select></label>
                  <small className="num">Pulse {fixed(val("pulse_rate"), 1)} bpm · motion {fixed(val("motion_rms"), 3)} g · {c.health?.rate_hz ?? "—"} samples/s</small>
                  <small>Rest a fingertip on the sensor with light, steady pressure and keep the hand still. The first reading needs about 5 seconds.</small>
                  <div className="row"><button id="connect-pulse" disabled={!port} onClick={() => act("/api/devices/pulse/start", { port })}>Connect</button><button onClick={scan}>↻ Rescan ports</button>
                    <button className="ghost" onClick={() => act("/api/devices/pulse/stop")}>Turn off</button></div>
                </>
              )}
              <Diag health={c.health} />
            </section>
          );
        })}
      </div>
      <p><small>“{t?.name}” · {duration(t?.estimated_duration_s || 0)}. An input that is not ready stays unavailable in the session and is reported with its reason; it is never filled in with made-up values.</small></p>
    </div>
  );
}

export function Setup() {
  const snap = useApp((s) => s.snapshot);
  if (snap.state === "consent") return <Consent />;
  if (snap.state === "device_check" && snap.channels) return <DeviceCheck />;
  return (
    <div className="setup"><div className="panel stack">
      <h2>{snap.state === "setup" && snap.session?.mode === "live" ? "Ready for consent" : "No live session is being set up"}</h2>
      <p>Before consent this screen shows configuration only. Devices are switched on only after the participant consents.</p>
      <div className="row">{snap.state === "setup" && snap.session?.mode === "live"
        ? <button className="primary" onClick={() => act("/api/session/consent-open")}>Continue to consent</button>
        : <button className="primary" onClick={() => setState({ view: "home" })}>Go to Home</button>}</div>
    </div></div>
  );
}
