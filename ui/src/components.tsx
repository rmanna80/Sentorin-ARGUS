import { useEffect, useRef } from "react";
import { fixed, niceRange, runs, signed } from "./format";
import { COLORS, DEFAULT_RANGE, FeatureInfo, reasonText, Series, useApp } from "./store";

export function Brand() {
  return (
    <div className="brand" aria-label="ARGUS">
      <svg viewBox="0 0 40 40" fill="none" stroke="#63e2c6" strokeLinecap="round" strokeLinejoin="round" strokeWidth="3.2" aria-hidden="true">
        <path d="M3 21h7l5-13 7 24 5-16 3 5h7" />
        <path d="M8 10A16 16 0 0 1 34 13M6 28a16 16 0 0 0 26 2" opacity=".52" />
      </svg>
      ARGUS
    </div>
  );
}

const STATUS_ICON: Record<string, string> = { ok: "✓", limited: "!", unavailable: "✕", off: "–", starting: "…" };
const STATUS_WORD: Record<string, string> = { ok: "Ready", limited: "Limited", unavailable: "Unavailable", off: "Off", starting: "Starting" };
const STATUS_CLASS: Record<string, string> = { ok: "ok", limited: "warn", unavailable: "bad", off: "off", starting: "off" };

/** Status is always icon + word, never colour alone. */
export function StatusPill({ status, word }: { status: string; word?: string }) {
  return <span className={"pill " + (STATUS_CLASS[status] || "off")}><span aria-hidden="true">{STATUS_ICON[status] || "•"}</span>{word || STATUS_WORD[status] || status}</span>;
}

export function Quality({ q }: { q: number | null | undefined }) {
  const v = q === null || q === undefined ? 0 : Math.max(0, Math.min(1, q));
  return <span className="q" role="img" aria-label={`Signal quality ${Math.round(v * 100)}%`} title={`Signal quality ${Math.round(v * 100)}%`}><i style={{ width: v * 100 + "%" }} /></span>;
}

export interface TraceProps {
  feature: string; series?: Series | { t: number[]; v: (number | null)[] }; range: [number, number];
  baseline?: number | null; markers?: { t: number; label: string }[]; span?: [number, number] | null;
  cursor?: number | null; label: string; version?: number; onPick?: (t: number) => void;
}

/** Canvas trace. Missing samples and time gaps are left as gaps; unusable samples are ticked along the bottom edge. */
export function Trace({ feature, series, range, baseline, markers, span, cursor, label, version, onPick }: TraceProps) {
  const ref = useRef<HTMLCanvasElement>(null);
  const draw = () => {
    const c = ref.current;
    if (!c) return;
    const w = c.clientWidth, h = c.clientHeight, dpr = Math.min(2, window.devicePixelRatio || 1);
    if (!w || !h) return;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
    const g = c.getContext("2d")!;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    const [x0, x1] = range;
    const X = (t: number) => ((t - x0) / (x1 - x0)) * w;
    const t = series?.t || [], v = series?.v || [];
    let i0 = 0;
    while (i0 < t.length && t[i0] < x0 - 2) i0++;
    let i1 = i0;
    while (i1 < t.length && t[i1] <= x1 + 2) i1++;
    const tt = t.slice(i0, i1), vv = v.slice(i0, i1);
    const [lo, hi] = niceRange(vv, DEFAULT_RANGE[feature] || [0, 1], baseline);
    const Y = (y: number) => Math.min(h - 3, Math.max(3, h - 3 - ((h - 6) * (y - lo)) / (hi - lo)));
    if (span) { g.fillStyle = "#63e2c61a"; g.fillRect(X(span[0]), 0, Math.max(1, X(span[1]) - X(span[0])), h); }
    g.strokeStyle = "#24404f"; g.lineWidth = 1; g.beginPath();
    for (let j = 1; j < 4; j++) { g.moveTo(0, (j * h) / 4); g.lineTo(w, (j * h) / 4); }
    g.stroke();
    for (const m of markers || []) {
      if (m.t < x0 || m.t > x1) continue;
      g.strokeStyle = "#5f7c8c"; g.beginPath(); g.moveTo(X(m.t) + 0.5, 0); g.lineTo(X(m.t) + 0.5, h); g.stroke();
      if (m.label) { g.fillStyle = "#9fb6c2"; g.font = "10px Segoe UI, system-ui, sans-serif"; g.fillText(m.label, Math.min(w - 4 - g.measureText(m.label).width, X(m.t) + 4), 10); }
    }
    if (baseline !== null && baseline !== undefined && Number.isFinite(baseline)) {
      g.strokeStyle = "#8fa9b5"; g.setLineDash([4, 5]); g.beginPath(); g.moveTo(0, Y(baseline)); g.lineTo(w, Y(baseline)); g.stroke(); g.setLineDash([]);
    }
    g.fillStyle = "#f5bf7f";
    for (let i = 0; i < tt.length; i++) if (vv[i] === null && tt[i] >= x0 && tt[i] <= x1) g.fillRect(X(tt[i]) - 1, h - 3, 2, 3);
    g.strokeStyle = COLORS[feature] || "#cfe0ea"; g.lineWidth = 2; g.lineJoin = "round"; g.lineCap = "round";
    for (const run of runs(tt, vv, 1.3)) {
      g.beginPath();
      run.forEach(([a, b], i) => (i ? g.lineTo(X(a), Y(b)) : g.moveTo(X(a), Y(b))));
      if (run.length === 1) g.arc(X(run[0][0]), Y(run[0][1]), 1.2, 0, 7);
      g.stroke();
    }
    if (cursor !== null && cursor !== undefined) { g.strokeStyle = "#ffffff"; g.lineWidth = 1; g.beginPath(); g.moveTo(X(cursor) + 0.5, 0); g.lineTo(X(cursor) + 0.5, h); g.stroke(); }
  };
  const latest = useRef(draw);
  latest.current = draw;                              // a resize must repaint the current data, never a stale closure
  useEffect(draw);
  useEffect(() => {
    const c = ref.current;
    if (!c || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => latest.current());
    ro.observe(c);
    return () => ro.disconnect();
  }, []);
  void version;
  return (
    <div className="plot">
      <canvas ref={ref} role="img" aria-label={label} data-feature={feature}
        onClick={onPick ? (e) => { const r = e.currentTarget.getBoundingClientRect(); onPick(range[0] + ((e.clientX - r.left) / r.width) * (range[1] - range[0])); } : undefined}
        style={onPick ? { cursor: "crosshair" } : undefined} />
    </div>
  );
}

/** Left-hand block of a trace row: name, value + unit, signed change, quality, and the reason when unavailable. */
export function TraceMeta({ f, value, change, quality, reason, refLabel }: { f: FeatureInfo; value: number | null | undefined; change?: number | null; quality?: number | null; reason?: string | null; refLabel?: string }) {
  return (
    <div className="meta">
      <span className="name"><i className="swatch" style={{ background: COLORS[f.id] }} />{f.label} <Quality q={value === null || value === undefined ? 0 : quality} /></span>
      <span className="val" style={{ color: COLORS[f.id] }}>{fixed(value, f.precision)}<small>{f.unit}</small></span>
      {value !== null && value !== undefined
        ? <span className="delta num">{change === null || change === undefined ? `no ${refLabel || "baseline"} yet` : `${signed(change, f.precision)} ${f.unit} vs ${refLabel}`}</span>
        : <span className="why">{reason ? reasonText(reason) : "Unavailable"}</span>}
    </div>
  );
}

export function Modal({ title, children, onClose }: { title: string; children: React.ReactNode; onClose?: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { (ref.current?.querySelector("button, input, select, textarea") as HTMLElement | null)?.focus(); }, []);
  return (
    <div className="modal-back" onKeyDown={(e) => { if (e.key === "Escape" && onClose) onClose(); }}>
      <div className="modal" role="dialog" aria-modal="true" aria-label={title} ref={ref}>
        <h2>{title}</h2>
        {children}
      </div>
    </div>
  );
}

export function useFeatures(): Record<string, FeatureInfo> { return useApp((s) => s.features); }
