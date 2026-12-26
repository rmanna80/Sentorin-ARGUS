// Pure formatting helpers. Signed values keep their sign and unit; missing values never become zero.

export const MINUS = "\u2212";

export function fixed(v: number | null | undefined, precision: number): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const s = Math.abs(v).toFixed(precision);
  return (v < 0 && Number(s) !== 0 ? MINUS : "") + s;
}

/** Signed change in original units: 60 against 70 -> "−10.0". Zero shows "±0". */
export function signed(v: number | null | undefined, precision: number): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const s = Math.abs(v).toFixed(precision);
  if (Number(s) === 0) return "±" + s;
  return (v < 0 ? MINUS : "+") + s;
}

export function clock(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "--:--";
  const s = Math.max(0, Math.floor(seconds));
  return String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
}

export function pct(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : Math.round(100 * v) + "%";
}

export function duration(seconds: number): string {
  const m = Math.floor(seconds / 60), s = Math.round(seconds % 60);
  return m ? `${m} min ${s ? s + " s" : ""}`.trim() : `${s} s`;
}

/** Splits a series into drawable runs. A null value or a time gap longer than maxGap ends a run: gaps are never bridged. */
export function runs(t: number[], v: (number | null)[], maxGap: number): [number, number][][] {
  const out: [number, number][][] = [];
  let cur: [number, number][] = [];
  for (let i = 0; i < t.length; i++) {
    const y = v[i];
    if (y === null || y === undefined || !Number.isFinite(y) || (cur.length && t[i] - cur[cur.length - 1][0] > maxGap)) {
      if (cur.length) out.push(cur);
      cur = [];
      if (y === null || y === undefined || !Number.isFinite(y)) continue;
    }
    cur.push([t[i], y]);
  }
  if (cur.length) out.push(cur);
  return out;
}

export function niceRange(values: (number | null)[], fallback: [number, number], include?: number | null): [number, number] {
  let lo = Infinity, hi = -Infinity;
  for (const v of values) if (v !== null && Number.isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; }
  if (include !== null && include !== undefined && Number.isFinite(include)) { lo = Math.min(lo, include); hi = Math.max(hi, include); }
  if (!Number.isFinite(lo)) return fallback;
  const minSpan = (fallback[1] - fallback[0]) * 0.12;
  const span = Math.max(hi - lo, minSpan);
  const mid = (hi + lo) / 2;
  return [mid - span * 0.65, mid + span * 0.65];
}

export function safeFileName(name: string): string {
  return name.replace(/[^A-Za-z0-9 ._-]/g, "").trim() || "ARGUS-export";
}
