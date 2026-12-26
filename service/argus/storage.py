"""Optional encrypted history for explicitly saved, derived sessions.

Default is memory-only: nothing is written unless the operator saves a session that the
participant consented to persist. Each saved session is one AES-256-GCM envelope
(`cryptography` library) in SQLite; the searchable metadata is encrypted too. The data
key is protected by the operating system (Windows DPAPI, or the platform keyring). If no
OS protection is available, history is disabled and the app stays usable in memory.
Raw audio/video never reach this module; only the derived session document is stored.
"""
from __future__ import annotations
import ctypes
import json
import os
import secrets
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


# ------------------------------------------------------------------ key providers
class KeyProvider:
    name = "none"
    os_protected = False

    def load_or_create(self) -> bytes:
        raise NotImplementedError

    def store(self, key: bytes):
        """Put an existing key under this provider's protection."""
        raise NotImplementedError

    def forget(self):
        """Remove the key from this provider (used when protection moves to account passphrases)."""
        raise NotImplementedError


class MemoryKeyProvider(KeyProvider):
    """Tests only: the key lives in this object."""
    name, os_protected = "memory (tests)", False

    def __init__(self, key: bytes | None = None):
        self._key = key or secrets.token_bytes(32)

    def load_or_create(self) -> bytes:
        if self._key is None:
            raise KeyError("no key")
        return self._key

    def store(self, key: bytes):
        self._key = key

    def forget(self):
        self._key = None


class DpapiKeyProvider(KeyProvider):
    """Windows: the key file is sealed with CryptProtectData under the signed-in user."""
    name, os_protected = "Windows DPAPI (current user)", True

    def __init__(self, path: Path):
        self.path = path

    @staticmethod
    def _crypt(data: bytes, protect: bool) -> bytes:
        class Blob(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_uint32), ("pb", ctypes.POINTER(ctypes.c_char))]
        src = Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
        dst = Blob()
        fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
        if not fn(ctypes.byref(src), None, None, None, None, 0x01, ctypes.byref(dst)):      # CRYPTPROTECT_UI_FORBIDDEN
            raise OSError("DPAPI call failed")
        try:
            return ctypes.string_at(dst.pb, dst.cb)
        finally:
            free = ctypes.windll.kernel32.LocalFree
            free.argtypes = [ctypes.c_void_p]                 # 64-bit pointers must not be truncated
            free(ctypes.cast(dst.pb, ctypes.c_void_p))

    def load_or_create(self) -> bytes:
        if self.path.exists():
            return self._crypt(self.path.read_bytes(), False)
        key = secrets.token_bytes(32)
        self.store(key)
        return key

    def store(self, key: bytes):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(self._crypt(key, True))

    def forget(self):
        self.path.unlink(missing_ok=True)


class KeyringKeyProvider(KeyProvider):
    name, os_protected = "OS keyring", True

    def load_or_create(self) -> bytes:
        import keyring
        v = keyring.get_password("ARGUS", "history-key")
        if v is None:
            v = secrets.token_hex(32)
            keyring.set_password("ARGUS", "history-key", v)
        return bytes.fromhex(v)

    def store(self, key: bytes):
        import keyring
        keyring.set_password("ARGUS", "history-key", key.hex())

    def forget(self):
        import keyring
        try:
            keyring.delete_password("ARGUS", "history-key")
        except Exception:
            pass


class DevKeyfileProvider(KeyProvider):
    """Development only (ARGUS_DEV_KEYFILE=1): key in a user-only file, NOT OS-protected."""
    name, os_protected = "development key file (not OS-protected)", False

    def __init__(self, path: Path):
        self.path = path

    def load_or_create(self) -> bytes:
        if not self.path.exists():
            self.store(secrets.token_bytes(32))
        return self.path.read_bytes()

    def store(self, key: bytes):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(key)
        os.chmod(self.path, 0o600)

    def forget(self):
        self.path.unlink(missing_ok=True)


def default_key_provider(data_dir: Path) -> KeyProvider | None:
    if os.environ.get("ARGUS_DEV_KEYFILE") == "1":
        return DevKeyfileProvider(data_dir / "dev-history.key")
    if sys.platform == "win32":
        return DpapiKeyProvider(data_dir / "history.key")
    try:
        import keyring
        from keyring.backends import fail
        if not isinstance(keyring.get_keyring(), fail.Keyring):
            return KeyringKeyProvider()
    except Exception:
        pass
    return None


# ------------------------------------------------------------------ store
class HistoryUnavailable(Exception):
    pass


class HistoryStore:
    def __init__(self, db_path: Path | None, provider: KeyProvider | None, locked: bool = False):
        self.db_path, self.provider = db_path, provider
        self._aes = None
        self.key: bytes | None = None
        self.locked = locked                    # shared installation: the key is only available after sign-in
        self.error: str | None = None
        if db_path is None or (provider is None and not locked):
            self.error = "No OS-protected key storage is available, so history is off. Sessions stay in memory."
            return
        if locked:
            self.error = "Sign in to open saved history."
            return
        try:
            self.unlock(provider.load_or_create())
        except Exception as exc:
            self._aes = None
            self.error = f"History could not be opened ({type(exc).__name__}). Sessions stay in memory."

    def unlock(self, key: bytes):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self._aes, self.key, self.error = AESGCM(key), key, None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, schema INTEGER NOT NULL, "
                       "meta_nonce BLOB NOT NULL, meta BLOB NOT NULL, doc_nonce BLOB NOT NULL, doc BLOB NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS info (k TEXT PRIMARY KEY, v TEXT)")
            db.execute("INSERT OR IGNORE INTO info VALUES ('store_version', '1')")

    def lock(self):
        """Forget the key in memory. Saved sessions stay on disk, unreadable until the next sign-in."""
        self._aes, self.key, self.error = None, None, "Sign in to open saved history."

    @property
    def available(self) -> bool:
        return self._aes is not None

    def status(self) -> dict:
        return {"available": self.available, "reason": self.error, "locked": self.locked and not self.available,
                "protection": "account passphrase (scrypt)" if self.locked else (self.provider.name if self.provider else None),
                "os_protected": bool(self.provider and self.provider.os_protected) and not self.locked,
                "passphrase_protected": self.locked,
                "cipher": "AES-256-GCM per session" if self.available else None}

    def _db(self):
        db = sqlite3.connect(self.db_path)
        db.execute("PRAGMA secure_delete=ON")
        return db

    def _need(self):
        if not self.available:
            raise HistoryUnavailable(self.error or "History is unavailable.")

    def _seal(self, obj, sid: str) -> tuple[bytes, bytes]:
        nonce = secrets.token_bytes(12)
        return nonce, self._aes.encrypt(nonce, json.dumps(obj, ensure_ascii=False).encode(), sid.encode())

    def _open(self, nonce: bytes, blob: bytes, sid: str):
        return json.loads(self._aes.decrypt(nonce, blob, sid.encode()))

    @staticmethod
    def meta_of(doc: dict) -> dict:
        s = doc.get("session", {})
        devices = doc.get("devices") if isinstance(doc.get("devices"), dict) else {}
        return {"pseudonym": s.get("pseudonym"), "created_utc": s.get("created_utc"),
                "saved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "source_mode": s.get("source_mode"), "simulated": bool(s.get("simulated")),
                "protocol_id": (s.get("template") or {}).get("id"), "protocol_name": (s.get("template") or {}).get("name"),
                "events": len(doc.get("events", [])), "feature_set_version": doc.get("feature_set_version"),
                "inputs": [c for c, v in (doc.get("channels") or {}).items() if v.get("selected")],
                "adapters": {c: d.get("adapter") for c, d in devices.items()},
                "duration_s": max([e.get("end_s") or 0 for e in doc.get("events", [])] or [0])}

    def save(self, doc: dict) -> str:
        self._need()
        s = doc.get("session", {})
        consent = doc.get("consent") or {}
        if s.get("source_mode") == "live" and consent.get("persistence") is not True:
            raise PermissionError("The participant did not consent to saving this session.")
        sid = secrets.token_hex(8)
        stored = {**doc, "session": {**s, "history_id": sid}}
        mn, mb = self._seal(self.meta_of(doc), sid)
        dn, db_ = self._seal(stored, sid)
        with self._db() as db:
            db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?)", (sid, int(doc.get("schema_version", 0)), mn, mb, dn, db_))
        return sid

    def list(self, query: str = "", include_simulated: bool = False) -> list[dict]:
        """Live history by default. Simulated sessions are only listed when asked for, and always flagged."""
        self._need()
        with self._db() as db:
            rows = db.execute("SELECT id, meta_nonce, meta FROM sessions").fetchall()
        out = []
        q = query.strip().lower()
        for sid, n, b in rows:
            try:
                m = self._open(n, b, sid)
            except Exception:
                out.append({"id": sid, "unreadable": True})
                continue
            if m.get("simulated") and not include_simulated:
                continue
            hay = " ".join(str(m.get(k) or "") for k in ("pseudonym", "created_utc", "saved_utc", "protocol_id", "protocol_name")).lower()
            if q and q not in hay:
                continue
            out.append({"id": sid, **m})
        return sorted(out, key=lambda m: m.get("saved_utc") or "", reverse=True)

    def get(self, sid: str) -> dict:
        self._need()
        with self._db() as db:
            row = db.execute("SELECT doc_nonce, doc FROM sessions WHERE id=?", (sid,)).fetchone()
        if row is None:
            raise KeyError(sid)
        return self._open(row[0], row[1], sid)

    def delete(self, sid: str) -> bool:
        self._need()
        with self._db() as db:
            n = db.execute("DELETE FROM sessions WHERE id=?", (sid,)).rowcount
        db = self._db()
        db.execute("VACUUM")
        db.close()
        return bool(n)

    def purge_older_than(self, days: int) -> int:
        self._need()
        if days <= 0:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        old = [m["id"] for m in self.list(include_simulated=True) if (m.get("saved_utc") or "9999") < cutoff]
        for sid in old:
            self.delete(sid)
        return len(old)


def compare_sessions(a: dict, b: dict) -> dict:
    """Side-by-side changes for two sessions, feature by feature, only where the comparison is like-for-like."""
    sa, sb = a.get("session", {}), b.get("session", {})
    blockers = []
    if bool(sa.get("simulated")) != bool(sb.get("simulated")) or sa.get("source_mode") != sb.get("source_mode"):
        blockers.append("One session is simulated or imported and the other is not; their signals are not comparable.")
    features = {}
    da = a.get("devices") if isinstance(a.get("devices"), dict) else {}
    db_ = b.get("devices") if isinstance(b.get("devices"), dict) else {}
    for fid in sorted(set(a.get("features", {})) & set(b.get("features", {}))):
        fa, fb = a["features"][fid], b["features"][fid]
        if not fa.get("enabled", True) or not fb.get("enabled", True):
            continue
        why = []
        if fa.get("unit") != fb.get("unit"):
            why.append(f"units differ ({fa.get('unit')} vs {fb.get('unit')})")
        if fa.get("algorithm") != fb.get("algorithm") or a.get("feature_set_version") != b.get("feature_set_version"):
            why.append("computed by different feature versions")
        ch = fa.get("channel")
        if (da.get(ch) or {}).get("adapter") != (db_.get(ch) or {}).get("adapter"):
            why.append("captured with different devices")
        for ref in ("quiet_rest",):
            oka = (a.get("baselines", {}).get(ref, {}).get(fid) or {}).get("status") == "ok"
            okb = (b.get("baselines", {}).get(ref, {}).get(fid) or {}).get("status") == "ok"
            if not (oka and okb):
                why.append("a quiet-rest baseline is missing in one session")
        features[fid] = {"label": fa.get("label", fid), "unit": fa.get("unit"), "compatible": not why and not blockers,
                         "why_not": why + blockers}
    rows = []
    by_step = {e["step_id"]: e for e in b.get("events", []) if e.get("kind", "step") == "step"}
    for ea in a.get("events", []):
        eb = by_step.get(ea["step_id"])
        if ea.get("kind", "step") != "step" or eb is None:
            continue
        cells = {}
        for fid, f in features.items():
            if f["compatible"]:
                cells[fid] = {"a": (ea["measurements"].get(fid) or {}).get("change"), "b": (eb["measurements"].get(fid) or {}).get("change")}
        rows.append({"step_id": ea["step_id"], "name": ea["name"], "cells": cells})
    return {"a": {"id": sa.get("history_id") or sa.get("id"), "pseudonym": sa.get("pseudonym"), "created_utc": sa.get("created_utc")},
            "b": {"id": sb.get("history_id") or sb.get("id"), "pseudonym": sb.get("pseudonym"), "created_utc": sb.get("created_utc")},
            "comparable": not blockers and any(f["compatible"] for f in features.values()),
            "blockers": blockers, "features": features, "rows": rows,
            "same_protocol": (sa.get("template") or {}).get("id") == (sb.get("template") or {}).get("id")}
