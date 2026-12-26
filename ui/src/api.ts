// REST + WebSocket client for the loopback service. The launch token arrives in the URL
// fragment (never sent to a server, stripped immediately) or from the desktop shell.
import { appendSamples, clearSeries, getState, setState, toast } from "./store";
import { safeFileName } from "./format";

declare global { interface Window { __ARGUS__?: { base: string; token: string } } }

const injected = window.__ARGUS__;
export const BASE = injected?.base || (import.meta.env.VITE_ARGUS_BASE as string | undefined) || window.location.origin;
let token = injected?.token || "";
if (!token) {
  const m = /token=([A-Za-z0-9_-]+)/.exec(window.location.hash);
  if (m) {
    token = m[1];
    try { sessionStorage.setItem("argus-token", token); } catch { /* private mode */ }
    history.replaceState(null, "", window.location.pathname + window.location.search + window.location.hash.replace(/#?token=[A-Za-z0-9_-]+&?/, "#"));
  } else {
    try { token = sessionStorage.getItem("argus-token") || ""; } catch { /* ignore */ }
  }
}
export const hasToken = () => !!token;
export const participantUrl = () => `${window.location.origin}${window.location.pathname}#token=${token}&view=participant`;

export class ApiError extends Error { constructor(public code: string, message: string, public status: number) { super(message); } }

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = opts.method || (opts.body !== undefined ? "POST" : "GET");
  const res = await fetch(BASE + path, {
    method, headers: { Authorization: `Bearer ${token}`, ...(method !== "GET" ? { "Content-Type": "application/json" } : {}) },
    body: method !== "GET" ? JSON.stringify(opts.body ?? {}) : undefined, cache: "no-store",
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && data?.error?.code === "forbidden") setState({ authFailed: true });   // the launch key, not a person's sign-in
  if (!res.ok) throw new ApiError(data?.error?.code || "error", data?.error?.message || `Request failed (${res.status})`, res.status);
  return data as T;
}

/** Runs an action, applies the returned snapshot and reports failures in plain words. */
export async function act(path: string, body: unknown = {}, quiet = false): Promise<any | null> {
  try {
    const out = await api(path, { body });
    const snap = out?.snapshot ?? (out?.state ? out : null);
    if (snap?.state) setState({ snapshot: snap });
    return out;
  } catch (e: any) {
    if (!quiet) toast(e.message || "Something went wrong.", "error");
    return null;
  }
}

export async function loadReference() {
  const [st, ref] = await Promise.all([api("/api/state"), api("/api/reference")]);
  setState({ snapshot: st.snapshot, service: st.service, features: ref.features, reasons: ref.reasons });
}

export async function loadDocument(force = false): Promise<any | null> {
  const s = getState();
  const snap = s.snapshot;
  const key = `${snap.generation}:${snap.session?.id}:${snap.state}:${snap.events_done}:${snap.sample_count}`;
  if (!force && s.doc && s.docKey === key) return s.doc;
  try {
    const doc = await api("/api/document");
    setState({ doc, docKey: key });
    return doc;
  } catch {
    setState({ doc: null, docKey: null });
    return null;
  }
}

export async function download(kind: string) {
  try {
    const res = await fetch(`${BASE}/api/export/${kind}`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
    if (!res.ok) throw new Error((await res.json().catch(() => ({})))?.error?.message || "Export failed.");
    const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || `ARGUS-export.${kind}`;
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url; a.download = safeFileName(name); document.body.append(a); a.click(); a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 4000);
    toast(`Saved ${safeFileName(name)}. Exported files stay where you put them; clearing a session cannot recall them.`, "ok");
  } catch (e: any) { toast(e.message, "error"); }
}

// ------------------------------------------------------------------ websocket
let ws: WebSocket | null = null;
let retry = 0;
let lastGen = -1;
const genListeners = new Set<(gen: number) => void>();
export const onGeneration = (fn: (gen: number) => void) => { genListeners.add(fn); return () => genListeners.delete(fn); };

export function connect() {
  if (ws && ws.readyState <= 1) return;
  const sock = new WebSocket(BASE.replace(/^http/, "ws") + "/ws");
  sock.binaryType = "arraybuffer";
  ws = sock;
  sock.onopen = () => {
    sock.send(JSON.stringify({ type: "auth", token }));
    if (wantOverlay) sock.send(JSON.stringify({ type: "overlay", on: true }));
    retry = 0;
    setState({ connected: true });
  };
  sock.onmessage = (e) => {
    if (typeof e.data !== "string") return;
    const m = JSON.parse(e.data);
    if (m.type === "face") { setState({ face: m }); return; }
    if (m.type !== "tick") return;
    const prev = getState().snapshot;
    if (m.snapshot.generation !== lastGen) {
      lastGen = m.snapshot.generation;
      genListeners.forEach((fn) => fn(lastGen));          // withdrawal elsewhere: stop local capture at once
    }
    if (m.reset) clearSeries();
    appendSamples(m.samples, false);
    setState({ snapshot: m.snapshot });
    if (prev.session?.id !== m.snapshot.session?.id) setState({ doc: null, docKey: null });
  };
  sock.onclose = () => {
    if (ws === sock) ws = null;
    setState({ connected: false });
    retry = Math.min(retry + 1, 6);
    window.setTimeout(connect, 400 * retry);
  };
}

let wantOverlay = false;
/** Ask for face contours only while a camera preview is actually on screen. */
export function setOverlay(on: boolean) {
  wantOverlay = on;
  if (!on) setState({ face: null });
  if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "overlay", on }));
}

export function wsReady(): boolean { return !!ws && ws.readyState === 1; }
export function wsBuffered(): number { return ws ? ws.bufferedAmount : 0; }
export function wsSend(data: string | ArrayBuffer | Blob): boolean {
  if (!ws || ws.readyState !== 1) return false;
  ws.send(data);
  return true;
}
