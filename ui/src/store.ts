// One shared session state for every view: the service snapshot, the incremental sample
// stream, reference data and the review document. Views subscribe; nothing is duplicated.
import { useSyncExternalStore } from "react";

export type ChannelId = "pulse" | "camera" | "audio";
export interface ChannelState {
  label: string; selected: boolean; status: "off" | "ok" | "limited" | "unavailable" | "starting";
  reason: string | null; text: string; adapter?: string; kind?: string; waived?: boolean;
  health?: Record<string, number | null>;
}
export interface StepState {
  index: number; total: number; event_index: number; id: string; type: string; name: string; prompt: string; guide: string;
  options: string[] | null; answered: boolean; duration_s: number; remaining_s: number; elapsed_s: number; spoken: boolean;
  kind: string; channels: string[] | null; comparison_baseline: string;
}
export interface Latest { value: number | null; quality: number; reason: string | null; baseline: number | null; change: number | null; t: number }
export interface Snapshot {
  state: string; generation: number; capture_active: boolean; condition?: string; simulated?: boolean;
  paused?: { reason: string; resume_state: string } | null;
  session: null | {
    id: string; pseudonym: string; mode: string; scenario: string; template: any; created_utc: string; consent: any;
    history_id: string | null; static: boolean; case_reference?: { case_id: string; case_number: string } | null; steps: { id: string; name: string; type: string; duration_s: number }[];
  };
  elapsed_s?: number | null; step?: StepState | null; channels?: Record<ChannelId, ChannelState>;
  latest?: Record<string, Latest>; comparison_reference?: string; baseline_review?: any; notices?: any[];
  sample_count?: number; events_done?: number; last_withdrawal?: any; operator_voice?: boolean;
}
export interface FeatureInfo { id: string; label: string; unit: string; channel: ChannelId; precision: number; window_s: number; hop_s: number; algorithm: string; enabled: boolean; disabled_reason: string | null }
export interface Series { t: number[]; v: (number | null)[]; r: (string | null)[] }

export interface AppState {
  connected: boolean; authFailed: boolean; snapshot: Snapshot; service: any | null;
  features: Record<string, FeatureInfo>; reasons: Record<string, string>;
  series: Record<string, Series>; seriesVersion: number;
  doc: any | null; docKey: string | null; toast: { kind: "info" | "error" | "ok"; text: string } | null;
  face: any | null;      // newest face contours for the camera preview: display only, never kept
  view: string; local: { camera: string; audio: string; hiddenStop: boolean; cameraLabel?: string; audioLabel?: string };
}

const initial: AppState = {
  connected: false, authFailed: false, snapshot: { state: "idle", generation: 0, capture_active: false, session: null },
  service: null, features: {}, reasons: {}, series: {}, seriesVersion: 0, doc: null, docKey: null, toast: null, face: null,
  view: "home", local: { camera: "off", audio: "off", hiddenStop: false },
};

let state = initial;
const listeners = new Set<() => void>();

export function getState(): AppState { return state; }
export function setState(patch: Partial<AppState> | ((s: AppState) => Partial<AppState>)) {
  state = { ...state, ...(typeof patch === "function" ? patch(state) : patch) };
  listeners.forEach((l) => l());
}
export function useApp<T>(select: (s: AppState) => T): T {
  return useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l); }, () => select(state));
}

export function clearSeries() { setState({ series: {}, seriesVersion: state.seriesVersion + 1 }); }

/** rows: [feature, t, value, reason] from the service. Series are append-only and never interpolated. */
export function appendSamples(rows: [string, number, number | null, string | null][], reset: boolean) {
  const series: Record<string, Series> = reset ? {} : state.series;
  for (const [f, t, v, r] of rows) {
    const s = series[f] || (series[f] = { t: [], v: [], r: [] });
    s.t.push(t); s.v.push(v); s.r.push(r);
  }
  if (rows.length || reset) setState({ series, seriesVersion: state.seriesVersion + 1 });
}

export function toast(text: string, kind: "info" | "error" | "ok" = "info") {
  setState({ toast: { kind, text } });
  const mine = state.toast;
  window.setTimeout(() => { if (state.toast === mine) setState({ toast: null }); }, kind === "error" ? 9000 : 5000);
}

export function reasonText(code: string | null | undefined): string {
  if (!code) return "";
  return state.reasons[code] || code.replace(/_/g, " ");
}

// Stable identity for every measurement, everywhere it is drawn.
export const COLORS: Record<string, string> = {
  pulse_rate: "#64e3c3", eye_opening: "#94bafa", mouth_opening: "#f5bf7f", audio_level: "#cbabf9",
  motion_rms: "#f29fb2", blink_rate: "#8fd3ff", head_yaw: "#c2ccd3", head_pitch: "#9aa9b3", speech_fraction: "#e7c1ff",
  brow_height: "#b7e08a", mouth_width: "#ffb38a", lip_height: "#ff9ec4", jaw_drop: "#e6d36a", gaze_h: "#7fe0e8", gaze_v: "#5fb8d9",
  head_motion: "#d7dde2",
};
// Facial movement: that part of the face moved. Shown as measurements only; nothing in the app names a feeling.
export const MOVEMENT = ["brow_height", "mouth_width", "lip_height", "jaw_drop", "gaze_h", "gaze_v", "head_motion"];
export const PRIMARY = ["pulse_rate", "eye_opening", "mouth_opening", "audio_level"];
export const SECONDARY = ["motion_rms", "blink_rate", "speech_fraction", "head_yaw", "head_pitch", ...MOVEMENT];
export const DEFAULT_RANGE: Record<string, [number, number]> = {
  pulse_rate: [45, 125], eye_opening: [0, 0.5], mouth_opening: [0, 0.8], audio_level: [-90, 0], motion_rms: [0, 0.2],
  blink_rate: [0, 40], head_yaw: [-40, 40], head_pitch: [-40, 40], speech_fraction: [0, 1],
  brow_height: [0.15, 0.45], mouth_width: [0.35, 0.85], lip_height: [0.05, 0.35], jaw_drop: [0.55, 1.05],
  gaze_h: [-0.3, 0.3], gaze_v: [-0.3, 0.3], head_motion: [0, 10],
};
export const CHANNEL_ICON: Record<string, string> = { camera: "◉", audio: "♪", pulse: "♥" };

// Read-only handle for automated UI checks (no secrets live in the store).
(window as any).__argusState = getState;
