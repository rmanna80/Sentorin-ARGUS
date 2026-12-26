import { useEffect } from "react";
import { act, connect, hasToken, loadReference } from "../api";
import { Brand } from "../components";
import { clock } from "../format";
import { setState, useApp } from "../store";

/** What the participant sees: the prompt, the timer and the way out. No live readings or interpretation. */
export function Participant() {
  const snap = useApp((s) => s.snapshot);
  const connected = useApp((s) => s.connected);
  useEffect(() => { if (hasToken()) loadReference().then(connect).catch(() => setState({ authFailed: true })); }, []);
  const step = snap.step;
  const live = snap.session && !snap.session.static;
  const paused = snap.state === "paused";
  let title = "Waiting for the session to start", guide = "";
  if (snap.state === "withdrawn") { title = "You have withdrawn"; guide = "Capture has stopped and this session was cleared."; }
  else if (snap.state === "review" || snap.state === "saved") { title = "Session complete"; guide = "Thank you. Capture has stopped."; }
  else if (snap.state === "baseline_review") { title = "One moment"; guide = "The operator is checking a device."; }
  else if (paused) { title = "Paused"; guide = "The timer is stopped."; }
  else if (step) { title = step.prompt || step.name; guide = step.answered ? "Answer recorded. Wait for the next prompt." : step.guide; }
  return (
    <div className="participant">
      <div className="between">
        <Brand />
        <div className="row">
          {snap.session?.mode === "demo" && <span className="pill sim">▲ SIMULATED</span>}
          {snap.capture_active && <span className="pill rec"><span className="dot" aria-hidden="true" /> Capture active</span>}
          {!connected && <span className="pill bad">✕ Disconnected</span>}
        </div>
      </div>
      <div className="center" aria-live="polite">
        {step && !paused && <div className="count num" style={{ fontSize: "2.4rem" }} id="p-countdown">{clock(Math.ceil(step.remaining_s))}</div>}
        <div className="task" id="p-task">{title}</div>
        <div className="guide" id="p-guide">{guide}</div>
        {step?.options && !paused && (
          <div className="choices" id="p-choices">{step.options.map((o) => <button key={o} onClick={() => act("/api/session/respond", { answer: o })}>{o}</button>)}</div>
        )}
      </div>
      <div className="between">
        <small>You can stop at any time. Withdrawing ends capture immediately and clears this session.</small>
        {live && !["withdrawn", "idle", "review", "saved"].includes(snap.state) && <button className="danger big" id="p-withdraw" onClick={() => act("/api/session/withdraw")}>⏻ Withdraw &amp; clear</button>}
      </div>
    </div>
  );
}
