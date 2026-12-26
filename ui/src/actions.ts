// Session actions shared by several views.
import { act, api, loadDocument } from "./api";
import { stopAll } from "./capture";
import { clearSeries, setState, toast } from "./store";

/** One action: release devices first, then tell the service, then clear everything held in this window. */
export async function withdraw() {
  stopAll();
  clearSeries();
  setState({ doc: null, docKey: null });
  const out = await act("/api/session/withdraw");
  if (out) toast("Capture stopped and this session was cleared. Files you already exported stay where you saved them and cannot be recalled.", "ok");
  setState({ view: "home" });
}

export async function startDemo(templateId: string, scenario: string) {
  clearSeries();
  const made = await act("/api/session", { mode: "demo", template_id: templateId, scenario });
  if (made) await act("/api/session/begin");
}

export async function startLive(templateId: string, pseudonym: string, caseReference: unknown = null) {
  clearSeries();
  const made = await act("/api/session", { mode: "live", template_id: templateId, pseudonym: pseudonym || undefined, case_reference: caseReference || undefined });
  if (made) await act("/api/session/consent-open");
}

export async function discard() {
  stopAll();
  clearSeries();
  setState({ doc: null, docKey: null });
  await act("/api/session/discard");
  setState({ view: "home" });
}

export async function importReport(file: File) {
  if (file.size > 4 * 1024 * 1024) { toast("That file is larger than 4 MB and was not opened.", "error"); return; }
  let data: unknown;
  try { data = JSON.parse(await file.text()); } catch { toast("That file is not valid JSON.", "error"); return; }
  clearSeries();
  setState({ doc: null, docKey: null });
  const out = await act("/api/import", data);
  if (out) { await loadDocument(true); toast("Report opened for review. Imported reports are read-only and never start a device.", "ok"); }
}

export async function refreshService() {
  const st = await api("/api/state");
  setState({ service: st.service, snapshot: st.snapshot });
}
