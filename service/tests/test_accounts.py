"""Shared-installation sign-in: accounts, permissions, passphrase-wrapped history key, lockout, restart."""
import json
import pytest
from starlette.testclient import TestClient
from argus import accounts as acc
from argus.accounts import AccountError, AccountStore
from argus.api import create_app
from argus.storage import MemoryKeyProvider
from argus.timebase import ManualClock

BASE, TOKEN = "http://127.0.0.1:8765", "test-token-0123456789"
ADMIN, ADMIN_PW = "Lead operator", "correct horse battery"
N = 2 ** 10                     # fast key derivation for tests; the product default is 2**15


def make(tmp_path, provider):
    clock = ManualClock()
    app = create_app(port=8765, token=TOKEN, data_dir=tmp_path, clock=clock, key_provider=provider, run_loop=False,
                     ui_dir=tmp_path / "no-ui", scrypt_n=N)
    c = TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}", "Origin": BASE})
    c.clock, c.engine = clock, app.state.engine
    return c


def run_demo(c, save=True):
    c.post("/api/session", json={"mode": "demo", "template_id": "demo-short", "seed": 3})
    c.post("/api/session/begin", json={})
    while c.engine.state != "review":
        c.clock.advance(0.1)
        c.engine.tick()
    return c.post("/api/history", json={}) if save else None


def test_store_rules_lockout_and_idle_sign_out(tmp_path):
    t = [0.0]
    s = AccountStore(tmp_path / "a.json", N, now=lambda: t[0])
    key = b"k" * 32
    assert s.require("delete") is None and not s.enabled, "off by default: nothing is gated"
    for name, pw, code in [("", ADMIN_PW, "bad_name"), ("../x", ADMIN_PW, "bad_name"), (ADMIN, "short", "weak_passphrase")]:
        with pytest.raises(AccountError) as e:
            s.enable(name, pw, key)
        assert e.value.code == code
    s.enable(ADMIN, ADMIN_PW, key)
    raw = (tmp_path / "a.json").read_text()
    assert ADMIN_PW not in raw and key.hex() not in raw and "passphrase" not in raw
    assert s.current()["permissions"] == list(acc.PERMISSIONS)
    s.add_user("Viewer", "viewer passphrase", ["view"], key)
    with pytest.raises(AccountError) as e:
        s.add_user("Viewer", "another passphrase", ["view"], key)
    assert e.value.code == "exists"
    with pytest.raises(AccountError) as e:
        s.remove_user(ADMIN)
    assert e.value.code == "last_manager"
    s.logout()
    with pytest.raises(AccountError) as e:
        s.require("view")
    assert e.value.code == "sign_in_required" and e.value.status == 401
    assert s.login("Viewer", "viewer passphrase") == key, "each person's passphrase unwraps the same history key"
    with pytest.raises(AccountError) as e:
        s.require("delete")
    assert e.value.code == "not_permitted" and s.require("view")["name"] == "Viewer"
    assert "users" not in s.public(), "only managers see the account list"
    t[0] += acc.IDLE_S + 1
    assert s.current() is None, "signed out after the idle period"
    for i in range(acc.MAX_FAILURES):
        with pytest.raises(AccountError) as e:
            s.login(ADMIN, "wrong passphrase")
        assert e.value.code == "bad_credentials"
    with pytest.raises(AccountError) as e:
        s.login(ADMIN, ADMIN_PW)                         # even the right passphrase waits out the lockout
    assert e.value.code == "locked_out" and e.value.status == 429
    with pytest.raises(AccountError) as e:
        s.login("Nobody", "whatever passphrase")
    assert e.value.code == "bad_credentials", "unknown names fail the same way as wrong passphrases"
    t[0] += acc.LOCKOUT_S + 1
    assert s.login(ADMIN, ADMIN_PW) == key
    again = AccountStore(tmp_path / "a.json", N)
    assert again.enabled and again.current() is None and again.login(ADMIN, ADMIN_PW) == key
    (tmp_path / "a.json").write_text("{broken")
    broken = AccountStore(tmp_path / "a.json", N)
    assert broken.enabled and broken.public()["corrupt"], "a damaged accounts file fails closed, not open"


def test_shared_mode_gates_history_and_exports_by_permission_and_survives_restart(tmp_path):
    provider = MemoryKeyProvider()
    c = make(tmp_path, provider)
    saved = run_demo(c).json()["id"]
    assert c.get("/api/state").json()["service"]["accounts"]["enabled"] is False
    assert c.post("/api/accounts/enable", json={"name": ADMIN, "passphrase": "short"}).status_code == 400
    r = c.post("/api/accounts/enable", json={"name": ADMIN, "passphrase": ADMIN_PW}).json()
    assert r["accounts"]["signed_in"]["name"] == ADMIN and r["storage"]["passphrase_protected"] and not r["storage"]["os_protected"]
    with pytest.raises(KeyError):
        provider.load_or_create()                        # the OS-protected copy of the key is gone
    assert c.post("/api/accounts/users", json={"name": "Viewer", "passphrase": "viewer passphrase", "permissions": ["view"]}).status_code == 200
    assert c.post("/api/accounts/users", json={"name": "Auditor", "passphrase": "auditor passphrase", "permissions": ["view", "export"]}).status_code == 200
    assert [u["name"] for u in c.get("/api/accounts").json()["users"]] == ["Auditor", ADMIN, "Viewer"]
    c.post("/api/session/discard", json={})

    # --- signed out: nothing about saved sessions is reachable ------------------------------------------
    c.post("/api/accounts/logout", json={})
    for method, path in [("get", "/api/history"), ("post", f"/api/history/{saved}/open"), ("delete", f"/api/history/{saved}"),
                         ("post", "/api/history/purge"), ("post", "/api/accounts/users")]:
        r = getattr(c, method)(path, **({} if method in ("get", "delete") else {"json": {}}))
        assert r.status_code == 401 and r.json()["error"]["code"] == "sign_in_required", path
    assert c.get("/api/state").json()["service"]["storage"]["locked"] is True
    run_demo(c, save=False)                              # sessions still run; exporting needs a signed-in person
    assert c.get("/api/document").status_code == 200 and c.get("/api/export/pdf").status_code == 401
    assert c.post("/api/history", json={}).status_code == 401
    assert c.post("/api/accounts/login", json={"name": "Viewer", "passphrase": "nope nope nope"}).status_code == 401

    # --- viewer: can see, cannot export or delete -------------------------------------------------------
    assert c.post("/api/accounts/login", json={"name": "Viewer", "passphrase": "viewer passphrase"}).status_code == 200
    assert [m["id"] for m in c.get("/api/history", params={"simulated": "true"}).json()["sessions"]] == [saved]
    assert c.get("/api/export/pdf").json()["error"]["code"] == "not_permitted"
    assert c.delete(f"/api/history/{saved}").status_code == 403 and c.post("/api/accounts/users", json={}).status_code == 403
    assert "users" not in c.get("/api/accounts").json()
    # --- auditor: can export, cannot delete -------------------------------------------------------------
    c.post("/api/accounts/login", json={"name": "Auditor", "passphrase": "auditor passphrase"})
    assert c.get("/api/export/pdf").content[:4] == b"%PDF" and c.delete(f"/api/history/{saved}").status_code == 403
    c.post("/api/session/discard", json={})
    assert c.post(f"/api/history/{saved}/open", json={}).json()["session"]["mode"] == "history"
    c.post("/api/accounts/logout", json={})
    assert c.engine.s is None, "signing out closes a saved session that was open for review"

    # --- restart: locked until someone signs in; the passphrase is the only way to the key -----------------
    c2 = make(tmp_path, provider)
    st = c2.get("/api/state").json()["service"]
    assert st["storage"]["locked"] and not st["storage"]["available"] and st["accounts"]["signed_in"] is None
    assert c2.get("/api/history").status_code == 401
    files = b"".join(p.read_bytes() for p in tmp_path.iterdir() if p.is_file())
    assert b"Short demo" not in files and ADMIN_PW.encode() not in files
    assert c2.post("/api/accounts/login", json={"name": ADMIN, "passphrase": ADMIN_PW}).status_code == 200
    assert len(c2.get("/api/history", params={"simulated": "true"}).json()["sessions"]) == 1
    assert c2.post(f"/api/history/{saved}/open", json={}).status_code == 200
    c2.post("/api/session/discard", json={})

    # --- idle sign-out re-locks; a manager can remove people and turn the feature off ---------------------
    c2.app.state.accounts._seen -= acc.IDLE_S + 5
    assert c2.get("/api/history").status_code == 401 and c2.get("/api/state").json()["service"]["storage"]["locked"]
    c2.post("/api/accounts/login", json={"name": ADMIN, "passphrase": ADMIN_PW})
    assert c2.delete("/api/accounts/users/Viewer").status_code == 200 and c2.delete(f"/api/accounts/users/{ADMIN}").status_code == 409
    assert c2.post("/api/accounts/disable", json={"passphrase": "wrong passphrase"}).status_code == 401
    r = c2.post("/api/accounts/disable", json={"passphrase": ADMIN_PW}).json()
    assert r["accounts"]["enabled"] is False and r["storage"]["available"] and not r["storage"]["passphrase_protected"]
    assert provider.load_or_create() and c2.delete(f"/api/history/{saved}").json() == {"deleted": True}
    assert json.loads((tmp_path / "accounts.json").read_text())["users"] == {}


def test_enabling_needs_working_history_and_names_are_not_paths(tmp_path):
    c = make(tmp_path, None)                              # no protected storage on this computer
    r = c.post("/api/accounts/enable", json={"name": ADMIN, "passphrase": ADMIN_PW})
    assert r.status_code == 409 and r.json()["error"]["code"] == "history_unavailable"
    c = make(tmp_path / "b", MemoryKeyProvider())
    assert c.post("/api/accounts/enable", json={"name": "..\\evil", "passphrase": ADMIN_PW}).json()["error"]["code"] == "bad_name"
    assert c.post("/api/accounts/login", json={"name": ADMIN, "passphrase": ADMIN_PW}).json()["error"]["code"] == "not_enabled"
    assert c.post("/api/accounts/nope", json={}).status_code == 404
