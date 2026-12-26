import { useEffect, useRef, useState } from "react";
import { discard, importReport, startDemo, startLive } from "../actions";
import { api } from "../api";
import { duration } from "../format";
import { setState, useApp, toast } from "../store";

export function Home() {
  const snap = useApp((s) => s.snapshot);
  const service = useApp((s) => s.service);
  const [templates, setTemplates] = useState<any[]>([]);
  const [demoT, setDemoT] = useState("demo-short");
  const [liveT, setLiveT] = useState("standard");
  const [scenario, setScenario] = useState("clean");
  const [pseudonym, setPseudonym] = useState("");
  const [caseRef, setCaseRef] = useState<any>(null);
  const loadCaseRef = async (file: File | undefined) => {
    if (!file) return;
    try {
      const obj = JSON.parse(await file.text());
      if (obj?.schema !== "nexus.case-reference" || !obj.case_id || !obj.case_number) throw new Error();
      setCaseRef(obj);
    } catch { setCaseRef(null); toast("That file is not a case reference from NEXUS.", "error"); }
  };
  const file = useRef<HTMLInputElement>(null);
  useEffect(() => { api("/api/templates").then((r) => setTemplates(r.templates.filter((t: any) => !t.invalid))).catch(() => {}); }, []);
  useEffect(() => { if (service?.settings?.default_template) setLiveT(service.settings.default_template); }, [service?.settings?.default_template]);

  const open = snap.session && !["idle", "withdrawn", "saved", "discarded"].includes(snap.state);
  const inReview = snap.state === "review" && snap.session && !snap.session.static;
  const blocked = !!open && !snap.session!.static;
  const tOpt = (t: any) => <option key={t.id} value={t.id}>{t.name} · {duration(t.estimated_duration_s)}</option>;

  return (
    <div className="home">
      <div className="between wrap">
        <div>
          <h1>Session console</h1>
          <p>Run a guided session with a consenting participant and review exactly what changed during each prompt. Everything is processed on this computer.</p>
        </div>
      </div>
      {blocked && (
        <div className="panel between wrap" role="status">
          <div><h2>{inReview ? "A session is waiting in review" : "A session is in progress"}</h2>
            <p>{inReview ? "Save or discard it before starting another." : `State: ${snap.state.replace(/_/g, " ")}.`}</p></div>
          <div className="row">
            <button className="primary" onClick={() => setState({ view: inReview ? "review" : ["consent", "device_check", "setup"].includes(snap.state) ? "setup" : "live" })}>Go to it</button>
            {(inReview || ["setup", "consent", "device_check"].includes(snap.state)) && <button onClick={discard}>Discard</button>}
          </div>
        </div>
      )}
      <div className="cards">
        <section className="panel card" aria-labelledby="h-demo">
          <h3 id="h-demo">No hardware needed</h3>
          <h2>Start a demo</h2>
          <p>About 35 seconds with generated signals. Your answers and timing are real. Nothing is captured.</p>
          <label><span className="lbl">Template</span>
            <select value={demoT} onChange={(e) => setDemoT(e.target.value)} id="demo-template">{templates.map(tOpt)}</select></label>
          <label><span className="lbl">What the simulation does</span>
            <select value={scenario} onChange={(e) => setScenario(e.target.value)} id="demo-scenario">
              {Object.entries(service?.scenarios || { clean: "" }).map(([k, v]) => <option key={k} value={k}>{k.replace(/_/g, " ")} — {String(v)}</option>)}
            </select></label>
          <div className="foot"><button className="primary big" id="start-demo" disabled={blocked} onClick={() => startDemo(demoT, scenario)}>▶ Run demo</button>
            <span className="pill sim">▲ SIMULATED</span></div>
        </section>
        <section className="panel card" aria-labelledby="h-live">
          <h3 id="h-live">Camera · microphone · optional pulse sensor</h3>
          <h2>Set up a live session</h2>
          <p>You choose the inputs, the participant consents, then you check each device before anything is measured.</p>
          <label><span className="lbl">Template</span>
            <select value={liveT} onChange={(e) => setLiveT(e.target.value)} id="live-template">{templates.map(tOpt)}</select></label>
          <label><span className="lbl">Participant ID (a pseudonym, not a name)</span>
            <input type="text" value={pseudonym} maxLength={40} placeholder="Leave blank to generate one" onChange={(e) => setPseudonym(e.target.value)} id="pseudonym" /></label>
          <label><span className="lbl">Case reference from NEXUS (optional)</span>
            {caseRef
              ? <span id="case-ref-loaded">Case <b>{String(caseRef.case_number)}</b> <button className="sm" id="case-ref-clear" onClick={() => setCaseRef(null)}>Remove</button></span>
              : <input type="file" id="case-ref" accept=".json,application/json" onChange={(e) => { loadCaseRef(e.target.files?.[0]); e.target.value = ""; }} />}
            <small>Only used to file an interview record with the right case, and only if the participant agrees. It holds a case number and ID, nothing else.</small></label>
          <div className="foot"><button className="primary big" id="start-live" disabled={blocked} onClick={() => startLive(liveT, pseudonym.trim(), caseRef)}>Set up live devices</button></div>
        </section>
        <section className="panel card" aria-labelledby="h-more">
          <h3 id="h-more">Sessions and reports</h3>
          <h2>Edit, import or reopen</h2>
          <p>Build your own prompts, open a JSON report (including v0.1 files) for replay, or search sessions you saved.</p>
          <div className="foot">
            <button onClick={() => setState({ view: "builder" })}>Edit a session</button>
            <button id="import-btn" disabled={blocked} onClick={() => file.current?.click()}>Import a report…</button>
            <button onClick={() => setState({ view: "history" })}>Saved history</button>
            <input ref={file} id="import-file" type="file" accept=".json,application/json" hidden
              onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) importReport(f); }} />
          </div>
        </section>
      </div>
      <section className="panel" aria-labelledby="h-what">
        <h3 id="h-what">What ARGUS does and does not do</h3>
        <dl className="kv" style={{ marginTop: ".5rem" }}>
          <dt>Shows</dt><dd>What happened and when, the participant's explicit answers, and how each measurement changed against that person's own baseline, with its quality and the reason whenever it is missing.</dd>
          <dt>Never shows</dt><dd>A truth score, suspicion ranking, accusation or recommendation. A change in pulse, gaze or a pause cannot tell anyone whether a person is lying, guilty or concealing something.</dd>
          <dt>Not for</dt><dd>Covert monitoring, employee screening, legal or forensic decisions, or medical diagnosis.</dd>
          <dt>Data</dt><dd>Memory only by default. No raw audio or video is recorded. Nothing leaves this computer on its own; an interview record (never measurements) goes to a NEXUS case only if the participant agrees and you send it.{" "}
            {service && (service.storage.available ? `Saving is optional and encrypted (${service.storage.protection}).` : "Saved history is off on this computer; sessions stay in memory.")}</dd>
        </dl>
      </section>
    </div>
  );
}
