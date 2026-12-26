import { useState } from "react";
import { refreshService } from "../actions";
import { api } from "../api";
import { setState, toast, useApp } from "../store";

/** Sign-in for a computer several people share. Off by default. */
export function Accounts() {
  const service = useApp((s) => s.service);
  const a = service?.accounts;
  const [name, setName] = useState("");
  const [pass, setPass] = useState("");
  const [again, setAgain] = useState("");
  const [perms, setPerms] = useState<string[]>(["view"]);
  const [offPass, setOffPass] = useState("");
  if (!a) return null;
  const call = async (path: string, body: any, ok: string, method = "POST") => {
    try {
      await api(path, { method, body });
      setPass(""); setAgain(""); setOffPass("");
      setState({ doc: null, docKey: null });
      await refreshService();
      toast(ok, "ok");
      return true;
    } catch (e: any) { toast(e.message, "error"); return false; }
  };
  const field = (id: string, label: string, value: string, set: (v: string) => void, secret = false) => (
    <label><span className="lbl">{label}</span>
      <input id={id} type={secret ? "password" : "text"} value={value} autoComplete={secret ? "new-password" : "off"} maxLength={secret ? 256 : 32} onChange={(e) => set(e.target.value)} /></label>
  );
  const me = a.signed_in;
  return (
    <section className="panel stack" aria-labelledby="h-shared" id="accounts">
      <div className="between wrap"><h2 id="h-shared">Shared computer sign-in</h2>
        {a.enabled ? <span className="pill ok">✓ On{me ? ` · signed in as ${me.name}` : " · signed out"}</span> : <span className="pill off">– Off</span>}</div>
      {!a.enabled && (
        <>
          <p>If only you use this Windows account, leave this off: Windows already protects saved history. Turn it on when several people share one Windows account. Each person then signs in with their own passphrase and has their own permissions, and saved sessions can only be decrypted after a sign-in.</p>
          <p className="err">! There is no recovery. If every manager's passphrase is lost, saved sessions cannot be opened by anyone.</p>
          <div className="step" style={{ background: "transparent" }}>
            <div className="grid2" style={{ marginTop: 0 }}>{field("acc-name", "Your name on this computer (first manager)", name, setName)}
              {field("acc-pass", `Passphrase (at least ${a.min_passphrase} characters)`, pass, setPass, true)}</div>
            <div className="grid2">{field("acc-again", "Repeat the passphrase", again, setAgain, true)}<span /></div>
          </div>
          <div className="row"><button id="acc-enable" disabled={!service.storage.available || !name.trim() || pass.length < a.min_passphrase || pass !== again}
            onClick={() => call("/api/accounts/enable", { name: name.trim(), passphrase: pass }, "Shared sign-in is on. You are signed in as the first manager.")}>Turn on shared sign-in</button>
            {!service.storage.available && <small>Needs saved history to be available on this computer.</small>}
            {pass && again && pass !== again && <small className="err">The two passphrases differ.</small>}</div>
        </>
      )}
      {a.enabled && !me && (
        <>
          <p>{a.corrupt ? "The accounts file is damaged, so sign-in is locked. Restore it from a backup." : "Sign in to view, export or delete saved sessions. Running a new session does not need a sign-in; exporting it does."}</p>
          <form className="row wrap" onSubmit={(e) => { e.preventDefault(); call("/api/accounts/login", { name: name.trim(), passphrase: pass }, "Signed in."); }}>
            <div style={{ width: "14rem" }}>{field("acc-name", "Name", name, setName)}</div>
            <div style={{ width: "18rem" }}>{field("acc-pass", "Passphrase", pass, setPass, true)}</div>
            <button className="primary" id="acc-login" disabled={!name.trim() || !pass} style={{ alignSelf: "end" }}>Sign in</button>
          </form>
        </>
      )}
      {a.enabled && me && (
        <>
          <div className="row wrap"><span>Permissions: {me.permissions.join(", ")}</span>
            <button id="acc-logout" onClick={() => call("/api/accounts/logout", {}, "Signed out. Saved history is locked.")}>Sign out</button>
            <small>You are signed out automatically after {a.idle_sign_out_min} idle minutes.</small></div>
          {a.users && (
            <>
              <table id="acc-users"><thead><tr><th>Person</th><th>Can</th><th></th></tr></thead>
                <tbody>{a.users.map((u: any) => <tr key={u.name}><td>{u.name}</td><td>{u.permissions.join(", ")}</td>
                  <td className="right"><button className="sm" disabled={u.name === me.name && a.users.filter((x: any) => x.permissions.includes("manage")).length < 2}
                    onClick={() => call(`/api/accounts/users/${encodeURIComponent(u.name)}`, undefined, `Removed ${u.name}.`, "DELETE")}>Remove</button></td></tr>)}</tbody></table>
              <div className="step" style={{ background: "transparent" }}>
                <b>Add a person</b>
                <div className="grid2">{field("acc-new-name", "Name", name, setName)}{field("acc-new-pass", `Their passphrase (at least ${a.min_passphrase} characters)`, pass, setPass, true)}</div>
                <div className="row wrap" style={{ marginTop: ".45rem" }} role="group" aria-label="Permissions">
                  {a.permissions.map((p: string) => <label className="row" key={p}><input type="checkbox" id={"perm-" + p} checked={perms.includes(p)} onChange={(e) => setPerms(e.target.checked ? [...perms, p] : perms.filter((x) => x !== p))} />
                    {{ view: "View saved sessions", export: "Export reports", delete: "Delete saved sessions", manage: "Manage people" }[p] || p}</label>)}
                  <button id="acc-add" disabled={!name.trim() || pass.length < a.min_passphrase || !perms.length}
                    onClick={() => call("/api/accounts/users", { name: name.trim(), passphrase: pass, permissions: perms }, `Added ${name.trim()}.`).then((ok) => ok && setName(""))}>Add</button>
                </div>
              </div>
              <div className="row wrap"><div style={{ width: "18rem" }}>{field("acc-off-pass", "Your passphrase, to turn shared sign-in off", offPass, setOffPass, true)}</div>
                <button id="acc-disable" className="danger" disabled={!offPass} style={{ alignSelf: "end" }}
                  onClick={() => call("/api/accounts/disable", { passphrase: offPass }, "Shared sign-in is off. Windows protects saved history again.")}>Turn off</button></div>
            </>
          )}
        </>
      )}
    </section>
  );
}
