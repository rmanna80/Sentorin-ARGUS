"""Local sign-in for shared installations.

Off by default: on a personal computer the Windows account already protects saved history (DPAPI).
When several people share one Windows account, turn this on. Each person then has a local name,
a passphrase and permissions (view, export, delete, manage), and the history key exists ONLY wrapped
under each person's passphrase: without a valid passphrase saved sessions cannot be decrypted, even
by someone with full access to the files. There is no recovery if every manager's passphrase is lost.

Passphrases are never stored or logged; only an scrypt verifier and the wrapped key are kept.
Accounts are local to this computer. Nothing is sent anywhere.
"""
from __future__ import annotations
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

PERMISSIONS = ("view", "export", "delete", "manage")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,31}$")
MIN_PASSPHRASE = 10
MAX_FAILURES, LOCKOUT_S, IDLE_S = 5, 60.0, 15 * 60.0


class AccountError(Exception):
    def __init__(self, code: str, message: str, status: int = 403):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _derive(passphrase: str, salt: bytes, n: int) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=64, n=n, r=8, p=1).derive(passphrase.encode("utf-8"))


class AccountStore:
    def __init__(self, path: Path, scrypt_n: int = 2 ** 15, now=time.monotonic):
        self.path, self.n, self._now = path, scrypt_n, now
        self.data = {"version": 1, "enabled": False, "users": {}}
        if path.exists():
            try:
                loaded = json.loads(path.read_text("utf-8"))
                if loaded.get("version") == 1 and isinstance(loaded.get("users"), dict):
                    self.data = loaded
            except Exception:
                self.data = {"version": 1, "enabled": True, "users": {}, "corrupt": True}    # fail closed
        self.user: str | None = None
        self._seen = 0.0
        self._failures: dict[str, tuple[int, float]] = {}

    # ---- state ---------------------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return bool(self.data.get("enabled"))

    def current(self) -> dict | None:
        if self.user and self._now() - self._seen > IDLE_S:
            self.user = None                                   # signed out after 15 idle minutes
        if not self.user or self.user not in self.data["users"]:
            return None
        return {"name": self.user, "permissions": list(self.data["users"][self.user]["permissions"])}

    def public(self) -> dict:
        me = self.current()
        out = {"enabled": self.enabled, "signed_in": me, "permissions": list(PERMISSIONS), "min_passphrase": MIN_PASSPHRASE,
               "idle_sign_out_min": int(IDLE_S // 60), "corrupt": bool(self.data.get("corrupt"))}
        if me and "manage" in me["permissions"]:
            out["users"] = [{"name": n, "permissions": u["permissions"]} for n, u in sorted(self.data["users"].items())]
        return out

    def require(self, permission: str | None = None) -> dict | None:
        """No-op when sign-in is off. Otherwise the signed-in person must hold `permission`."""
        if not self.enabled:
            return None
        me = self.current()
        if me is None:
            raise AccountError("sign_in_required", "Sign in to continue. This computer is set up for shared use.", 401)
        if permission and permission not in me["permissions"]:
            raise AccountError("not_permitted", f"Your account does not have the “{permission}” permission.")
        self._seen = self._now()
        return me

    # ---- persistence -----------------------------------------------------------------------------
    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1), "utf-8")
        os.replace(tmp, self.path)

    def _check_new(self, name: str, passphrase: str, permissions: list[str]) -> list[str]:
        if not NAME_RE.match(name or ""):
            raise AccountError("bad_name", "Names are 1-32 letters, digits, spaces, dots, dashes or underscores.", 400)
        if len(passphrase or "") < MIN_PASSPHRASE or len(passphrase) > 256:
            raise AccountError("weak_passphrase", f"Use a passphrase of at least {MIN_PASSPHRASE} characters.", 400)
        perms = [p for p in PERMISSIONS if p in set(permissions)]
        if not perms:
            raise AccountError("bad_permissions", "Choose at least one permission.", 400)
        return perms

    def _record(self, name: str, passphrase: str, permissions: list[str], key: bytes) -> dict:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
        d = _derive(passphrase, salt, self.n)                    # first half verifies, second half wraps the history key
        return {"permissions": permissions, "salt": salt.hex(), "n": self.n, "verifier": d[:32].hex(), "nonce": nonce.hex(),
                "wrapped_key": AESGCM(d[32:]).encrypt(nonce, key, name.encode()).hex()}

    def _open(self, name: str, passphrase: str) -> bytes:
        """Returns the history key, or raises. Constant-time comparison; lockout after repeated failures."""
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        count, until = self._failures.get(name, (0, 0.0))
        if self._now() < until:
            raise AccountError("locked_out", f"Too many attempts. Try again in {int(until - self._now()) + 1} seconds.", 429)
        u = self.data["users"].get(name)
        # derive even for an unknown name so timing does not reveal which names exist
        d = _derive(passphrase or "", bytes.fromhex(u["salt"]) if u else b"\x00" * 16, u["n"] if u else self.n)
        if not u or not hmac.compare_digest(d[:32], bytes.fromhex(u["verifier"])):
            count += 1
            self._failures[name] = (0, self._now() + LOCKOUT_S) if count >= MAX_FAILURES else (count, 0.0)
            raise AccountError("bad_credentials", "That name and passphrase do not match.", 401)
        self._failures.pop(name, None)
        return AESGCM(d[32:]).decrypt(bytes.fromhex(u["nonce"]), bytes.fromhex(u["wrapped_key"]), name.encode())

    # ---- operations ------------------------------------------------------------------------------
    def enable(self, name: str, passphrase: str, key: bytes):
        if self.enabled:
            raise AccountError("already_enabled", "Shared sign-in is already on.", 409)
        self._check_new(name, passphrase, ["manage"])
        self.data = {"version": 1, "enabled": True, "users": {name: self._record(name, passphrase, list(PERMISSIONS), key)}}
        self._save()
        self.user, self._seen = name, self._now()

    def login(self, name: str, passphrase: str) -> bytes:
        if not self.enabled:
            raise AccountError("not_enabled", "Shared sign-in is not turned on.", 409)
        key = self._open(name, passphrase)
        self.user, self._seen = name, self._now()
        return key

    def logout(self):
        self.user = None

    def add_user(self, name: str, passphrase: str, permissions: list[str], key: bytes):
        self.require("manage")
        perms = self._check_new(name, passphrase, permissions)
        if name in self.data["users"]:
            raise AccountError("exists", "That name is already in use.", 409)
        self.data["users"][name] = self._record(name, passphrase, perms, key)
        self._save()

    def remove_user(self, name: str):
        me = self.require("manage")
        if name not in self.data["users"]:
            raise AccountError("not_found", "No such account.", 404)
        managers = [n for n, u in self.data["users"].items() if "manage" in u["permissions"] and n != name]
        if not managers:
            raise AccountError("last_manager", "Keep at least one account that can manage accounts.", 409)
        del self.data["users"][name]
        self._save()
        if me and me["name"] == name:
            self.user = None

    def disable(self, passphrase: str) -> bytes:
        """Returns the history key so the caller can hand protection back to the operating system."""
        me = self.require("manage")
        key = self._open(me["name"], passphrase)
        self.data = {"version": 1, "enabled": False, "users": {}}
        self._save()
        self.user = None
        return key
