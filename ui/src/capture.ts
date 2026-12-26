// Camera and microphone capture. This window is the single owner of both devices.
// Every asynchronous step re-checks an epoch counter: withdrawing or stopping bumps it, so a
// permission prompt that resolves late releases its stream immediately instead of starting capture.
import { act, onGeneration, wsBuffered, wsReady, wsSend } from "./api";
import { getState, setState, toast } from "./store";

let camEpoch = 0;
let micEpoch = 0;
let camStream: MediaStream | null = null;
let micStream: MediaStream | null = null;
let audioCtx: AudioContext | null = null;
let frameTimer: number | null = null;
let batchTimer: number | null = null;
let pendingBlocks: any[] = [];
let busy = false;
let busySince = 0;
let frameSeq = 0;
let encoder: Worker | null = null;
let encoderUsable = typeof Worker !== "undefined" && typeof OffscreenCanvas !== "undefined" && typeof createImageBitmap === "function";
/** The frame-encoding worker, or null where the browser lacks one (the page then encodes on its own thread, as before). */
function frameEncoder(): Worker | null {
  if (!encoder && encoderUsable) {
    try {
      encoder = new Worker(new URL("./frame-encoder.js", document.baseURI));
      encoder.onerror = () => { encoderUsable = false; encoder?.terminate(); encoder = null; busy = false; };
    } catch { encoderUsable = false; }
  }
  return encoder;
}
const canvas = document.createElement("canvas");
export const previewVideo = document.createElement("video");
previewVideo.muted = true; previewVideo.playsInline = true; previewVideo.autoplay = true;

const FRAME_MS = 66;            // ~15 fps sent for analysis; the preview itself runs at the camera's rate
const MAX_BUFFERED = 300_000;   // bytes queued on the socket before frames are skipped (stale frames are dropped, not queued)

function setLocal(patch: Partial<ReturnType<typeof getState>["local"]>) { setState((s) => ({ local: { ...s.local, ...patch } })); }
function stopTracks(s: MediaStream | null) { s?.getTracks().forEach((t) => { t.onended = null; t.onmute = null; t.stop(); }); }

function releaseCamera() {
  if (frameTimer !== null) { window.clearInterval(frameTimer); frameTimer = null; }
  stopTracks(camStream); camStream = null; previewVideo.srcObject = null; busy = false; frameSeq++;      // any frame still being encoded is now unwanted
  setState({ face: null });                         // contours of a camera that is off are not shown
  setLocal({ camera: "off" });
}
function releaseMic() {
  if (batchTimer !== null) { window.clearInterval(batchTimer); batchTimer = null; }
  pendingBlocks = [];
  stopTracks(micStream); micStream = null;
  audioCtx?.close().catch(() => {}); audioCtx = null;
  setLocal({ audio: "off" });
}
export function stopCamera() { camEpoch++; releaseCamera(); }
export function stopMic() { micEpoch++; releaseMic(); }
/** Synchronous: releases both devices and invalidates every pending callback. Safe to call at any time. */
export function stopAll() { stopCamera(); stopMic(); }

onGeneration(() => stopAll());   // the service withdrew or discarded (possibly from the participant window)

function explain(e: any, what: string): string {
  const n = e?.name || "";
  if (n === "NotAllowedError" || n === "SecurityError") return `${what} permission was denied. Allow it in the browser or Windows privacy settings, then retry.`;
  if (n === "NotFoundError" || n === "OverconstrainedError") return `No ${what.toLowerCase()} was found. Connect one, then retry.`;
  if (n === "NotReadableError" || n === "AbortError") return `The ${what.toLowerCase()} is in use by another app or could not start. Close other apps using it, then retry.`;
  return `Could not open the ${what.toLowerCase()} (${n || "unknown error"}).`;
}

export async function startCamera(): Promise<boolean> {
  const mine = ++camEpoch;
  releaseCamera();
  setLocal({ camera: "requesting" });
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } } });
  } catch (e) {
    if (mine === camEpoch) { setLocal({ camera: "error" }); toast(explain(e, "Camera"), "error"); }
    return false;
  }
  if (mine !== camEpoch) { stopTracks(stream); return false; }        // withdrawn or restarted while the prompt was open
  camStream = stream;
  const track = stream.getVideoTracks()[0];
  const st = track.getSettings();
  previewVideo.srcObject = stream;
  previewVideo.play().catch(() => {});
  const res = await act("/api/devices/camera/start", { label: track.label.slice(0, 80), width: st.width || 0, height: st.height || 0, frame_rate: st.frameRate || 0 });
  if (mine !== camEpoch || !res) { if (mine === camEpoch) releaseCamera(); else stopTracks(stream); return false; }
  const lost = (why: string) => { if (mine === camEpoch) { act("/api/devices/camera/lost", { reason: "channel_interrupted", detail: why }, true); releaseCamera(); setLocal({ camera: "lost" }); } };
  track.onended = () => lost("The camera was disconnected or its permission was revoked");
  const ctx2d = canvas.getContext("2d", { willReadFrequently: false })!;
  frameTimer = window.setInterval(() => {
    if (busy && performance.now() - busySince > 2000) busy = false;   // an encode that never answered must not stop the camera for good
    if (mine !== camEpoch || busy || !wsReady() || previewVideo.readyState < 2 || track.muted || track.readyState !== "live") return;
    if (wsBuffered() > MAX_BUFFERED) return;
    const w = 640, h = Math.round((640 * previewVideo.videoHeight) / Math.max(1, previewVideo.videoWidth));
    if (!h) return;
    busy = true; busySince = performance.now();
    const at = performance.now();
    const id = ++frameSeq;
    const send = (buf: ArrayBuffer | null) => {
      if (id !== frameSeq) return;                                   // an answer for an earlier frame or an earlier camera: never sent
      busy = false;
      if (!buf || mine !== camEpoch || buf.byteLength > 190_000) return;
      const out = new Uint8Array(8 + buf.byteLength);
      new DataView(out.buffer).setFloat64(0, at, true);
      out.set(new Uint8Array(buf), 8);
      wsSend(out.buffer);
    };
    const enc = frameEncoder();
    if (enc) {                                                       // JPEG encoding off the main thread: see public/frame-encoder.js
      createImageBitmap(previewVideo, { resizeWidth: w, resizeHeight: h, resizeQuality: "low" }).then((bitmap) => {
        if (id !== frameSeq || mine !== camEpoch) { bitmap.close(); return; }
        enc.onmessage = (e) => { if (e.data?.id === id) send(e.data.buf); };
        enc.postMessage({ id, bitmap, quality: 0.8 }, [bitmap]);
      }).catch(() => send(null));
      return;
    }
    canvas.width = w; canvas.height = h;
    ctx2d.drawImage(previewVideo, 0, 0, w, h);
    canvas.toBlob((blob) => { if (blob) blob.arrayBuffer().then(send, () => send(null)); else send(null); }, "image/jpeg", 0.8);
  }, FRAME_MS);
  setLocal({ camera: "on", cameraLabel: track.label });
  return true;
}

export async function startMic(): Promise<boolean> {
  const mine = ++micEpoch;
  releaseMic();
  setLocal({ audio: "requesting" });
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { autoGainControl: false, noiseSuppression: false, echoCancellation: false, channelCount: 1, sampleRate: { ideal: 48000 } } });
  } catch (e) {
    if (mine === micEpoch) { setLocal({ audio: "error" }); toast(explain(e, "Microphone"), "error"); }
    return false;
  }
  if (mine !== micEpoch) { stopTracks(stream); return false; }
  micStream = stream;
  const track = stream.getAudioTracks()[0];
  let ctx: AudioContext;
  try {
    ctx = new AudioContext({ sampleRate: 48000 });
  } catch { ctx = new AudioContext(); }                             // the device does not offer 48 kHz: use and report its rate
  audioCtx = ctx;
  try {
    await ctx.audioWorklet.addModule(new URL("./level-worklet.js", document.baseURI).href);
    await ctx.resume();
  } catch (e) {
    if (mine === micEpoch) { releaseMic(); setLocal({ audio: "error" }); toast("The audio level processor could not start in this browser.", "error"); }
    return false;
  }
  if (mine !== micEpoch) { stopTracks(stream); ctx.close().catch(() => {}); return false; }
  const node = new AudioWorkletNode(ctx, "argus-level", { numberOfInputs: 1, numberOfOutputs: 0, channelCount: 1 });
  ctx.createMediaStreamSource(stream).connect(node);
  node.port.onmessage = (e) => { if (mine === micEpoch && !track.muted) pendingBlocks.push(e.data); };      // each block carries its own audio-clock timestamp
  const res = await act("/api/devices/audio/start", { label: track.label.slice(0, 80), sample_rate_hz: ctx.sampleRate });
  if (mine !== micEpoch || !res) { if (mine === micEpoch) releaseMic(); return false; }
  batchTimer = window.setInterval(() => {
    if (mine !== micEpoch || !pendingBlocks.length) return;
    const blocks = pendingBlocks.splice(0, 32);
    pendingBlocks = [];
    wsSend(JSON.stringify({ type: "audio", sr: ctx.sampleRate, blocks }));
  }, 100);
  track.onended = () => { if (mine === micEpoch) { act("/api/devices/audio/lost", { reason: "channel_interrupted", detail: "The microphone was disconnected or its permission was revoked" }, true); releaseMic(); setLocal({ audio: "lost" }); } };
  setLocal({ audio: "on", audioLabel: track.label });
  return true;
}

export async function startSelected(channels: string[]) {
  if (channels.includes("camera")) await startCamera();
  if (channels.includes("audio")) await startMic();
}

// A hidden or minimized window stops live capture. Nothing restarts until the operator chooses Resume.
document.addEventListener("visibilitychange", () => {
  const s = getState();
  const live = s.snapshot.session?.mode === "live" && (s.local.camera === "on" || s.local.audio === "on" || s.snapshot.capture_active);
  if (document.hidden && live && new URLSearchParams(window.location.hash.slice(1)).get("view") !== "participant") {
    stopAll();
    wsSend(JSON.stringify({ type: "hidden" }));
    setLocal({ hiddenStop: true });
  }
});
window.addEventListener("pagehide", () => stopAll());

export async function resumeAfterHidden() {
  const s = getState();
  const res = await act("/api/session/resume");
  if (!res) return;
  setLocal({ hiddenStop: false });
  await startSelected(s.snapshot.session?.consent?.channels || []);
  if ((s.snapshot.session?.consent?.channels || []).includes("pulse")) await act("/api/devices/pulse/start", {}, true);
}
