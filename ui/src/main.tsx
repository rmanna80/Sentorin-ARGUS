import { StrictMode, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";
import { act, connect, hasToken, loadReference } from "./api";
import { resumeAfterHidden, stopAll } from "./capture";
import { withdraw } from "./actions";
import { Brand } from "./components";
import { getState, setState, useApp } from "./store";
import { Home } from "./views/Home";
import { Setup } from "./views/Setup";
import { Live } from "./views/Live";
import { Review } from "./views/Review";
import { Builder } from "./views/Builder";
import { History } from "./views/History";
import { Participant } from "./views/Participant";

const RUN = ["quiet_baseline", "speaking_baseline", "tasks", "recovery", "baseline_review", "paused"];
const VIEWS: [string, string][] = [["home", "Home"], ["setup", "Consent & devices"], ["builder", "Session builder"], ["live", "Live console"], ["review", "Review & replay"], ["history", "History & settings"]];

function App() {
  const snap = useApp((s) => s.snapshot);
  const view = useApp((s) => s.view);
  const connected = useApp((s) => s.connected);
  const authFailed = useApp((s) => s.authFailed);
  const toastMsg = useApp((s) => s.toast);
  const service = useApp((s) => s.service);
  const hiddenStop = useApp((s) => s.local.hiddenStop);
  const prev = useRef(snap.state);

  useEffect(() => {
    if (!hasToken()) { setState({ authFailed: true }); return; }
    loadReference().then(connect).catch(() => setState({ authFailed: true }));
  }, []);
  useEffect(() => {                                  // follow the session: the state machine drives which view is in front
    const was = prev.current;
    prev.current = snap.state;
    if (was === snap.state) return;
    if (!["consent", "device_check", ...RUN].includes(snap.state)) stopAll();   // session over: release camera and microphone
    if (RUN.includes(snap.state) && !RUN.includes(was)) setState({ view: "live" });
    else if ((snap.state === "review" && was !== "saved") || snap.state === "failed") setState({ view: "review" });
    else if (["consent", "device_check"].includes(snap.state)) setState({ view: "setup" });
    else if (["idle", "withdrawn"].includes(snap.state) && ["live", "review", "setup"].includes(getState().view)) setState({ view: "home" });
  }, [snap.state]);
  useEffect(() => {
    const st = service?.settings;
    if (!st) return;
    document.documentElement.classList.toggle("contrast", !!st.high_contrast);
    document.documentElement.classList.toggle("calm", !!st.reduced_motion);
    document.documentElement.style.fontSize = (st.ui_scale || 100) + "%";
  }, [service?.settings]);

  const hasSession = !!snap.session;
  const canWithdraw = hasSession && !snap.session!.static && !["idle", "withdrawn"].includes(snap.state);
  const selected = Object.values(snap.channels || {}).filter((c) => c.selected && c.status !== "unavailable").map((c) => c.label.toLowerCase());

  if (authFailed) {
    return (
      <div className="app"><header className="bar"><Brand /></header><div />
        <main><div className="panel" style={{ maxWidth: "40rem", margin: "3rem auto" }}>
          <h1>Open ARGUS from its launcher</h1>
          <p style={{ marginTop: ".6rem" }}>This page needs the one-time key that the ARGUS service creates each time it starts. Close this tab and start ARGUS again with <code>Start-Argus.cmd</code> (or the desktop app); it opens the right address for you.</p>
        </div></main>
      </div>
    );
  }
  return (
    <div className="app">
      <header className="bar">
        <Brand />
        <nav className="tabs" aria-label="Views">
          {VIEWS.map(([id, label]) => <button key={id} aria-current={view === id ? "page" : undefined} onClick={() => setState({ view: id })}>{label}</button>)}
        </nav>
        <div className="grow" />
        {snap.session?.mode === "demo" && <span className="pill sim" title="Signals in this session are generated">▲ SIMULATED</span>}
        {snap.session?.mode === "imported" && <span className="pill off">Imported report</span>}
        {snap.session?.mode === "history" && <span className="pill off">Saved session</span>}
        {snap.capture_active
          ? <span className="pill rec" role="status"><span className="dot" aria-hidden="true" /> Capture active: {selected.join(", ") || "starting"}</span>
          : snap.session?.mode === "live" ? <span className="pill off" role="status">○ Capture off</span>
          : <span className="pill off" title="All processing stays on this computer">● Local only · v{service?.version || ""}</span>}
        {canWithdraw && <button className="danger" id="withdraw" onClick={withdraw} title="Stops capture and clears this session immediately">⏻ Withdraw &amp; clear</button>}
      </header>
      <div>
        {!connected && <div className="banner bad" role="alert">✕ Lost contact with the local ARGUS service. Reconnecting… If it was closed, start ARGUS again.</div>}
        {hiddenStop && snap.state === "paused" && (
          <div className="banner warn" role="alert">! Capture stopped because this window was hidden or minimized. Nothing is being recorded.
            <button className="sm" onClick={resumeAfterHidden}>Resume capture</button>
            <button className="sm" onClick={() => act("/api/session/end")}>End &amp; review</button></div>
        )}
        {snap.state === "withdrawn" && snap.last_withdrawal && view === "home" && <div className="banner info" role="status">✓ {snap.last_withdrawal.note}</div>}
      </div>
      <main className={["live", "review", "builder"].includes(view) ? "fit" : ""} id="main">
        {view === "home" && <Home />}
        {view === "setup" && <Setup />}
        {view === "builder" && <Builder />}
        {view === "live" && <Live />}
        {view === "review" && <Review />}
        {view === "history" && <History />}
      </main>
      {toastMsg && <div className={"toast " + toastMsg.kind} role={toastMsg.kind === "error" ? "alert" : "status"}>{toastMsg.text}</div>}
    </div>
  );
}

const participant = new URLSearchParams(window.location.hash.replace(/^#/, "")).get("view") === "participant";
createRoot(document.getElementById("root")!).render(<StrictMode>{participant ? <Participant /> : <App />}</StrictMode>);
