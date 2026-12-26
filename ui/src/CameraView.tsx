import { useEffect, useRef, useState } from "react";
import { setOverlay } from "./api";
import { previewVideo } from "./capture";
import { StatusPill } from "./components";
import { fixed } from "./format";
import { COLORS, reasonText, useApp } from "./store";

const STALE_MS = 700;
// which measurement each drawn segment belongs to, so the bar has that measurement's colour everywhere in the app
const MEASURE_FEATURE: Record<string, string> = {
  lid_a: "eye_opening", lid_b: "eye_opening", lip_gap: "mouth_opening", brow_a: "brow_height", brow_b: "brow_height",
  mouth_w: "mouth_width", jaw: "jaw_drop",
};

/** Camera preview with the face tracker's own contours drawn on top, so the operator can see what the
 *  measurements are made from. The contours are sent for display only and are never stored or exported. */
export function CameraView({ compact = false }: { compact?: boolean }) {
  const face = useApp((s) => s.face);
  const cam = useApp((s) => s.local.camera);
  const holder = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [aspect, setAspect] = useState(4 / 3);
  const [, setNow] = useState(0);

  useEffect(() => {
    const h = holder.current!;
    h.prepend(previewVideo);
    const size = () => { if (previewVideo.videoWidth) setAspect(previewVideo.videoWidth / previewVideo.videoHeight); };
    previewVideo.addEventListener("loadedmetadata", size);
    size();
    setOverlay(true);
    const timer = window.setInterval(() => setNow((n) => n + 1), 300);      // lets a stale overlay disappear
    return () => { previewVideo.removeEventListener("loadedmetadata", size); previewVideo.remove(); setOverlay(false); window.clearInterval(timer); };
  }, []);

  const fresh = face && cam === "on" && performance.now() - face.t < STALE_MS ? face : null;
  useEffect(() => {
    const c = canvas.current;
    if (!c) return;
    const w = c.clientWidth, h = c.clientHeight, dpr = Math.min(2, window.devicePixelRatio || 1);
    if (!w || !h) return;
    c.width = Math.round(w * dpr); c.height = Math.round(h * dpr);
    const g = c.getContext("2d")!;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    if (!fresh) return;
    const ok = fresh.count === 1 && !fresh.gate;
    const line = ok ? "#63e2c6" : "#f5bf7f";
    g.lineJoin = "round"; g.lineCap = "round";
    const k = Math.max(0.55, Math.min(1.5, w / 340));                          // thinner lines on a small preview
    const stroke = (color: string, width: number, path: () => void) => {      // dark halo first so lines read on any background
      g.strokeStyle = "#04121bcc"; g.lineWidth = (width + 2) * k; g.beginPath(); path(); g.stroke();
      g.strokeStyle = color; g.lineWidth = width * k; g.beginPath(); path(); g.stroke();
    };
    for (const f of fresh.faces as any[]) {
      const [x0, y0, x1, y1] = f.box;
      g.setLineDash(fresh.count > 1 ? [] : [6, 5]);
      stroke(line, fresh.count > 1 ? 3 : 1.4, () => g.rect(x0 * w, y0 * h, (x1 - x0) * w, (y1 - y0) * h));
      g.setLineDash([]);
      for (const [name, c2] of Object.entries(f.contours || {}) as [string, any][]) {
        stroke(line, name.startsWith("eye") || name.startsWith("lips") ? 2.2 : 1.6, () => {
          c2.pts.forEach(([x, y]: number[], i: number) => (i ? g.lineTo(x * w, y * h) : g.moveTo(x * w, y * h)));
          if (c2.closed) g.closePath();
        });
      }
      for (const [name, seg] of Object.entries(f.measures || {}) as [string, number[][]][]) {
        const fid = MEASURE_FEATURE[name] || "eye_opening";
        const fine = fid !== "eye_opening" && fid !== "mouth_opening";              // movement measures are drawn thinner than the two key ones
        stroke(COLORS[fid], fine ? 1.8 : 3.2, () => { g.moveTo(seg[0][0] * w, seg[0][1] * h); g.lineTo(seg[1][0] * w, seg[1][1] * h); });
      }
      for (const [x, y] of (f.iris || []) as number[][]) {
        stroke(COLORS.gaze_h, 1.6, () => g.arc(x * w, y * h, 2.6 * k, 0, 2 * Math.PI));
      }
    }
  });

  let status = "starting", word = "Waiting for frames";
  if (cam !== "on") { status = "off"; word = cam === "requesting" ? "Waiting for camera permission" : "Camera is off"; }
  else if (fresh) {
    if (fresh.count === 1 && !fresh.gate) { status = "ok"; word = "Tracking one face"; }
    else { status = "limited"; word = fresh.count > 1 ? (fresh.background > 0 ? "Someone else is in view behind the participant: readings suppressed" : `${fresh.count} faces in view: readings suppressed`)
      : fresh.count === 0 ? "No face in view" : reasonText(fresh.gate); }
  }
  return (
    <div className="stack" style={{ gap: ".4rem" }} id="camera-view" data-track={status} data-faces={fresh ? fresh.count : ""}>
      <div className={"preview" + (compact ? " compact" : "")} ref={holder} style={{ aspectRatio: String(aspect) }}>
        <canvas ref={canvas} aria-hidden="true" />
        {!compact && <div className="guide" />}
      </div>
      <div className="track" role="status">
        <StatusPill status={status} word={word} />
        {fresh && fresh.count === 1 && (
          <span className="num">
            <i className="swatch" style={{ background: COLORS.eye_opening }} /> eye {fixed(fresh.eye, 3)} ·{" "}
            <i className="swatch" style={{ background: COLORS.mouth_opening }} /> mouth {fixed(fresh.mouth, 3)} · yaw {fixed(fresh.yaw, 0)}° · pitch {fixed(fresh.pitch, 0)}° · light {fixed(fresh.brightness, 0)}
          </span>
        )}
      </div>
      {!compact && fresh && fresh.count === 1 && fresh.brow != null && (
        <div className="track" id="movement-readout">
          <span className="num">
            <i className="swatch" style={{ background: COLORS.brow_height }} /> brow {fixed(fresh.brow, 3)} ·{" "}
            <i className="swatch" style={{ background: COLORS.mouth_width }} /> mouth width {fixed(fresh.mouth_w, 3)} ·{" "}
            <i className="swatch" style={{ background: COLORS.lip_height }} /> lip height {fixed(fresh.lip_h, 3)} ·{" "}
            <i className="swatch" style={{ background: COLORS.jaw_drop }} /> jaw {fixed(fresh.jaw, 3)} ·{" "}
            <i className="swatch" style={{ background: COLORS.gaze_h }} /> gaze {fixed(fresh.gaze_h, 2)} / {fixed(fresh.gaze_v, 2)}
          </span>
        </div>
      )}
      {!compact && <small>The lines are the tracker's landmarks: outline, brows, eyes, nose and lips. The coloured bars are the distances the measurements are made of: lid and lip gaps, brow height, mouth width, nose to chin; the rings are the iris centres. These are distances only. ARGUS does not name an expression or a feeling, no one is identified, and the picture is not kept.</small>}
    </div>
  );
}
