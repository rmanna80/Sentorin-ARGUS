import { useEffect, useRef, useState } from "react";
import { startDemo, startLive } from "../actions";
import { api } from "../api";
import { duration, safeFileName } from "../format";
import { toast, useApp } from "../store";

const TYPES: [string, string][] = [["quiet_baseline", "Quiet baseline"], ["speaking_baseline", "Neutral speech baseline"], ["memory_cue", "Memory cue"],
  ["arithmetic", "Timed arithmetic"], ["recognition", "Recognition (choose among options)"], ["item_series", "Items shown one at a time"], ["question", "Neutral question"], ["challenge", "Timed challenge"],
  ["effort_rating", "Effort rating"], ["familiarity_rating", "Familiarity rating"], ["prompt", "Plain prompt"], ["recovery", "Recovery"]];
const GEN: Record<string, string> = { memory_cue: "cue", arithmetic: "arithmetic", recognition: "recognition", item_series: "series" };
const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 36) || "session";

export function Builder() {
  const snap = useApp((s) => s.snapshot);
  const [list, setList] = useState<any[]>([]);
  const [tpl, setTpl] = useState<any | null>(null);
  const [builtin, setBuiltin] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [check, setCheck] = useState<any | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const refresh = () => api("/api/templates").then((r) => setList(r.templates)).catch(() => {});
  const open = async (id: string) => { const r = await api(`/api/templates/${id}`); setTpl(r.template); setBuiltin(r.builtin); setDirty(false); };
  useEffect(() => { refresh(); open("standard"); }, []);
  useEffect(() => {
    if (!tpl) return;
    const h = window.setTimeout(() => api("/api/templates/validate", { body: tpl }).then(setCheck).catch(() => {}), 250);
    return () => window.clearTimeout(h);
  }, [tpl]);

  const edit = (patch: any) => { setTpl({ ...tpl, ...patch }); setDirty(true); };
  const editStep = (i: number, patch: any) => edit({ steps: tpl.steps.map((s: any, j: number) => (j === i ? clean({ ...s, ...patch }) : s)) });
  const clean = (s: any) => { const o: any = {}; for (const [k, v] of Object.entries(s)) if (v !== undefined && v !== "" && !(Array.isArray(v) && !v.length && k !== "markers")) o[k] = v; if (!o.name) o.name = ""; return o; };
  const move = (i: number, d: number) => { const s = [...tpl.steps]; const j = i + d; if (j < 0 || j >= s.length) return; [s[i], s[j]] = [s[j], s[i]]; edit({ steps: s }); };
  const uniqueId = (base: string, taken: string[]) => { let id = base, n = 2; while (taken.includes(id)) id = `${base}-${n++}`; return id; };
  const addStep = () => edit({ steps: [...tpl.steps.slice(0, -1), { id: uniqueId("step", tpl.steps.map((s: any) => s.id)), type: "question", name: "Neutral question", prompt: "Describe the room you are in.", duration_s: 15, spoken: true }, ...tpl.steps.slice(-1)] });
  const dupStep = (i: number) => { const s = [...tpl.steps]; s.splice(i + 1, 0, { ...s[i], id: uniqueId(s[i].id + "-copy", s.map((x: any) => x.id)), transitions: undefined }); edit({ steps: s.map(clean) }); };
  const duplicate = () => { const ids = list.map((t) => t.id); const id = uniqueId(slug(tpl.id + "-copy"), ids); setTpl({ ...tpl, id, name: tpl.name + " (copy)" }); setBuiltin(false); setDirty(true); };
  const blank = () => { setTpl({ schema: "argus.template", version: 1, id: uniqueId("my-session", list.map((t) => t.id)), name: "My session", description: "", steps: [
    { id: "quiet", type: "quiet_baseline", name: "Quiet baseline", prompt: "Rest quietly", guide: "Sit comfortably and keep your head and hand still.", duration_s: 60 },
    { id: "recovery", type: "recovery", name: "Recovery", prompt: "Return to rest", guide: "Relax and stay quiet until the timer ends.", duration_s: 20 }] }); setBuiltin(false); setDirty(true); };
  const save = async () => {
    try { await api("/api/templates", { body: tpl }); toast(`Saved “${tpl.name}”.`, "ok"); setDirty(false); refresh(); }
    catch (e: any) { toast(e.message, "error"); }
  };
  const remove = async () => { try { await api(`/api/templates/${tpl.id}`, { method: "DELETE" }); toast("Template deleted.", "ok"); refresh(); open("standard"); } catch (e: any) { toast(e.message, "error"); } };
  const exportJson = () => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(tpl, null, 2)], { type: "application/json" })); a.download = safeFileName(`ARGUS-template-${tpl.id}.json`); a.click(); };
  const importJson = async (f: File) => {
    if (f.size > 200_000) return toast("That file is too large to be a template.", "error");
    let data: any; try { data = JSON.parse(await f.text()); } catch { return toast("That file is not valid JSON.", "error"); }
    const r = await api("/api/templates/validate", { body: data });
    if (!r.valid) return toast(`Template rejected: ${r.error}`, "error");
    if (list.some((t) => t.id === data.id && t.builtin)) data.id = uniqueId(data.id + "-imported", list.map((t) => t.id));
    setTpl(data); setBuiltin(false); setDirty(true); toast("Template checked and loaded. Review it, then save.", "ok");
  };
  const busy = !!snap.session && !["idle", "withdrawn", "saved", "discarded"].includes(snap.state) && !snap.session.static;
  const saved = !dirty && list.some((t) => t.id === tpl?.id);

  return (
    <div className="builder">
      <aside className="panel tight tlist" aria-label="Templates">
        <h3 style={{ marginBottom: ".5rem" }}>Templates</h3>
        {list.map((t) => (
          <button key={t.id} aria-pressed={tpl?.id === t.id} onClick={() => !t.invalid && open(t.id)} disabled={!!t.invalid}>
            <b>{t.name}</b>{t.builtin && <span className="pill off" style={{ marginLeft: ".4rem" }}>built-in</span>}<br />
            <small>{t.invalid ? `Invalid file: ${t.invalid}` : `${t.steps} steps · ${duration(t.estimated_duration_s)}`}</small>
          </button>
        ))}
        <div className="controls" style={{ marginTop: ".5rem" }}>
          <button className="sm" id="new-template" onClick={blank}>+ New</button>
          <button className="sm" id="import-template" onClick={() => file.current?.click()}>Import…</button>
          <input ref={file} type="file" id="template-file" accept=".json,application/json" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) importJson(f); }} />
        </div>
      </aside>
      {tpl && (
        <section className="panel" aria-label="Template editor">
          <div className="between wrap">
            <h2>{builtin ? "Built-in template (read-only)" : "Edit template"}</h2>
            <div className="controls">
              <button className="sm" id="duplicate-template" onClick={duplicate}>Duplicate</button>
              <button className="sm" onClick={exportJson}>Export JSON</button>
              {!builtin && list.some((t) => t.id === tpl.id) && <button className="sm" onClick={remove}>Delete</button>}
              <button className="primary sm" id="save-template" disabled={builtin || !dirty || !check?.valid} onClick={save}>Save</button>
            </div>
          </div>
          <fieldset disabled={builtin} style={{ border: 0, padding: 0, margin: ".6rem 0 0" }}>
            <div className="step" style={{ background: "transparent" }}>
              <div className="grid2" style={{ marginTop: 0 }}>
                <label><span className="lbl">Name</span><input type="text" id="tpl-name" value={tpl.name} maxLength={80} onChange={(e) => edit({ name: e.target.value, ...(list.some((t) => t.id === tpl.id) ? {} : { id: slug(e.target.value) }) })} /></label>
                <label><span className="lbl">ID (file name)</span><input type="text" value={tpl.id} maxLength={40} onChange={(e) => edit({ id: e.target.value })} /></label>
              </div>
              <label style={{ marginTop: ".45rem" }}><span className="lbl">Description</span><input type="text" value={tpl.description || ""} maxLength={400} onChange={(e) => edit({ description: e.target.value })} /></label>
            </div>
            {tpl.steps.map((s: any, i: number) => {
              const gen = GEN[s.type]; const later = tpl.steps.slice(i + 1);
              const cues = tpl.steps.slice(0, i).filter((x: any) => x.type === "memory_cue");
              return (
                <div className="step" key={i} data-step={s.id}>
                  <div className="between">
                    <b className="num">{i + 1}. {s.name || "(unnamed)"}</b>
                    <div className="row">
                      <button className="sm ghost" aria-label="Move up" disabled={i === 0} onClick={() => move(i, -1)}>↑</button>
                      <button className="sm ghost" aria-label="Move down" disabled={i === tpl.steps.length - 1} onClick={() => move(i, 1)}>↓</button>
                      <button className="sm ghost" onClick={() => dupStep(i)}>Duplicate</button>
                      <button className="sm ghost" disabled={tpl.steps.length <= 1} onClick={() => edit({ steps: tpl.steps.filter((_: any, j: number) => j !== i) })}>Remove</button>
                    </div>
                  </div>
                  <div className="grid">
                    <label><span className="lbl">Type</span><select value={s.type} onChange={(e) => editStep(i, { type: e.target.value, generator: undefined, options: undefined, correct: undefined, ...(GEN[e.target.value] ? { generator: { kind: GEN[e.target.value], ...(["recognition", "item_series"].includes(e.target.value) ? { cue: cues[cues.length - 1]?.id || "cue" } : {}) } } : {}), ...(["effort_rating", "familiarity_rating"].includes(e.target.value) ? { options: ["1", "2", "3", "4", "5", "6", "7"] } : {}) })}>{TYPES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
                    <label><span className="lbl">Name</span><input type="text" value={s.name} maxLength={60} onChange={(e) => editStep(i, { name: e.target.value })} /></label>
                    <label><span className="lbl">{s.type === "item_series" ? "Seconds each" : "Seconds"}</span><input type="number" min={1} max={1800} value={s.duration_s} onChange={(e) => editStep(i, { duration_s: Number(e.target.value) })} /></label>
                  </div>
                  <div className="grid2">
                    <label><span className="lbl">Prompt shown{s.generator ? " (filled in automatically)" : ""}</span><input type="text" value={s.prompt || ""} maxLength={400} disabled={s.generator?.kind === "cue" || s.generator?.kind === "arithmetic"} onChange={(e) => editStep(i, { prompt: e.target.value })} /></label>
                    <label><span className="lbl">Guidance</span><input type="text" value={s.guide || ""} maxLength={400} onChange={(e) => editStep(i, { guide: e.target.value })} /></label>
                  </div>
                  <div className="row wrap" style={{ marginTop: ".45rem" }}>
                    <label className="row"><input type="checkbox" checked={!!s.spoken} onChange={(e) => editStep(i, { spoken: e.target.checked || undefined })} /> Participant speaks</label>
                    <label className="row"><small>Compare with</small>
                      <select style={{ width: "auto" }} value={s.comparison_baseline || ""} onChange={(e) => editStep(i, { comparison_baseline: e.target.value || undefined })}>
                        <option value="">automatic ({s.spoken ? "neutral speech" : "quiet rest"})</option><option value="quiet_rest">quiet rest</option><option value="neutral_speech">neutral speech</option></select></label>
                    {gen && <label className="row"><input type="checkbox" checked={!!s.generator} disabled={gen === "series"} onChange={(e) => editStep(i, e.target.checked ? { generator: { kind: gen, ...(["recognition", "series"].includes(gen) ? { cue: cues[cues.length - 1]?.id || "cue" } : {}) }, options: undefined, correct: undefined } : { generator: undefined, ...(gen !== "cue" ? { options: ["A", "B", "C"], correct: "A" } : {}) })} /> Generate {gen === "cue" ? "the word" : gen === "arithmetic" ? "the sum and options" : gen === "series" ? "the shown item among matched alternatives, one per screen" : "matched alternatives"} (seeded, logged)</label>}
                    {["recognition", "series"].includes(s.generator?.kind) && <label className="row"><small>Alternatives</small><select style={{ width: "auto" }} value={s.generator.alternatives || 4} onChange={(e) => editStep(i, { generator: { ...s.generator, alternatives: Number(e.target.value) } })}>{[3, 4, 5].map((n) => <option key={n}>{n}</option>)}</select>
                      <small>Shown item from</small><select style={{ width: "auto" }} value={s.generator.cue} onChange={(e) => editStep(i, { generator: { ...s.generator, cue: e.target.value } })}>{cues.map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>}
                  </div>
                  {!s.generator && !["quiet_baseline", "speaking_baseline", "recovery", "memory_cue", "prompt"].includes(s.type) && (
                    <div className="grid2">
                      <label><span className="lbl">Options (one per line; leave empty for none)</span><textarea value={(s.options || []).join("\n")} onChange={(e) => { const o = e.target.value.split("\n").map((x) => x.trim()).filter(Boolean).slice(0, 8); editStep(i, { options: o.length ? o : undefined, correct: o.includes(s.correct) ? s.correct : undefined }); }} /></label>
                      <label><span className="lbl">Correct answer (optional)</span><select value={s.correct || ""} onChange={(e) => editStep(i, { correct: e.target.value || undefined })}><option value="">none — record the answer only</option>{(s.options || []).map((o: string) => <option key={o}>{o}</option>)}</select>
                        <label className="row" style={{ marginTop: ".3rem" }}><input type="checkbox" checked={!!s.randomize_options} onChange={(e) => editStep(i, { randomize_options: e.target.checked || undefined })} /> Shuffle option order</label></label>
                    </div>
                  )}
                  {(s.options || s.generator) && later.length > 0 && (
                    <div className="row wrap" style={{ marginTop: ".45rem" }}>
                      <small>Branch (forward only):</small>
                      {(s.transitions || []).map((t: any, k: number) => (
                        <span className="row" key={k}>
                          <select style={{ width: "auto" }} value={t.on} onChange={(e) => editStep(i, { transitions: s.transitions.map((x: any, q: number) => (q === k ? { ...x, on: e.target.value } : x)) })}>{["correct", "incorrect", "no_response", "skipped"].map((o) => <option key={o} value={o}>if {o.replace("_", " ")}</option>)}</select>
                          <select style={{ width: "auto" }} value={t.goto} onChange={(e) => editStep(i, { transitions: s.transitions.map((x: any, q: number) => (q === k ? { ...x, goto: e.target.value } : x)) })}>{later.map((l: any) => <option key={l.id} value={l.id}>go to {l.name}</option>)}</select>
                          <button className="sm ghost" aria-label="Remove branch" onClick={() => editStep(i, { transitions: s.transitions.filter((_: any, q: number) => q !== k) })}>✕</button>
                        </span>
                      ))}
                      <button className="sm" onClick={() => editStep(i, { transitions: [...(s.transitions || []), { on: "correct", goto: later[later.length - 1].id }] })}>+ Add rule</button>
                    </div>
                  )}
                </div>
              );
            })}
            <button id="add-step" onClick={addStep}>+ Add a step before the last one</button>
          </fieldset>
        </section>
      )}
      <aside className="panel tight stack" aria-label="Validation and preview" id="validation">
        <h3>Check</h3>
        {!check ? <p>Checking…</p> : check.valid ? (
          <>
            <p className="good" id="valid">✓ Valid template</p>
            <dl className="kv" style={{ fontSize: ".78rem" }}>
              <dt>Estimated duration</dt><dd className="num" id="est-duration">{duration(check.summary.estimated_duration_s)}</dd>
              <dt>Inputs it can use</dt><dd>{check.summary.inputs.join(", ")}</dd>
              <dt>Quiet baseline</dt><dd>{check.summary.has_quiet_baseline ? "yes" : "none — changes from quiet rest will be unavailable"}</dd>
              <dt>Speaking reference</dt><dd>{check.summary.has_speaking_baseline ? "yes" : "none — spoken prompts will have no like-for-like reference"}</dd>
              <dt>Short prompts</dt><dd id="short-prompts">{(check.summary.short_prompts || []).length === 0 ? "none — every prompt is long enough for every measurement"
                : check.summary.short_prompts.map((x: any) => `${x.step} (${x.duration_s} s): no ${x.measurements.map((m: any) => `${m.label.toLowerCase()} (needs ${m.needs_s} s)`).join(", ")}`).join("; ")}</dd>
              <dt>Branching</dt><dd>{check.summary.branching.length ? check.summary.branching.join("; ") : "none (runs top to bottom)"}</dd>
            </dl>
            <h3>Preview (example seed)</h3>
            <ol style={{ margin: 0, paddingLeft: "1.2rem", fontSize: ".78rem" }} id="preview">
              {check.preview.map((p: any) => <li key={p.id}><b>{p.name}</b> · {p.duration_s} s<br /><span className="muted">{p.prompt}{p.options ? ` — ${p.options.join(" / ")}` : ""}</span></li>)}
            </ol>
            <div className="controls">
              <button className="sm" id="run-demo" disabled={!saved || busy} title={saved ? "" : "Save the template first"} onClick={() => startDemo(tpl.id, "clean")}>▶ Try as demo</button>
              <button className="sm" disabled={!saved || busy} title={saved ? "" : "Save the template first"} onClick={() => startLive(tpl.id, "")}>Use for a live session</button>
            </div>
          </>
        ) : <p className="err" role="alert" id="invalid">✕ {check.error}</p>}
        <small>Imported templates are checked against a strict schema. Markup, scripts, unknown fields, unsafe IDs and backward jumps are rejected.</small>
      </aside>
    </div>
  );
}
