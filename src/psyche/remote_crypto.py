"""Versioned browser/Windows encryption; no cloud key material.

This is a defense-in-depth transport, not protection against malicious
JavaScript served by the authenticated application origin.
"""
import base64
import json
import os
import re
import time
from pathlib import Path
import tempfile
import sys

from .cloud_bridge import BridgeError

B64 = re.compile(r"[A-Za-z0-9_-]+")
IDENT = re.compile(r"[A-Za-z0-9_-]{43}")
MAX_PLAIN = 700_000
MAX_CIPHER = 950_000
MAX_AGE = 300_000


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64(value, limit):
    if not isinstance(value, str) or not 1 <= len(value) <= limit or not B64.fullmatch(value):
        raise BridgeError("Invalid encrypted packet.")
    try:
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except ValueError:
        raise BridgeError("Invalid encrypted packet.") from None
    if b64(raw) != value:
        raise BridgeError("Invalid encrypted packet.")
    return raw


def key_bytes(secret):
    key = unb64(secret, 43)
    if len(key) != 32:
        raise BridgeError("Invalid workspace pairing key.")
    return key


def aad(direction, ident, expires):
    if direction not in {"request", "response"} or not isinstance(ident, str) or not IDENT.fullmatch(ident):
        raise BridgeError("Invalid encrypted packet.")
    if type(expires) is not int or not 0 < expires < 10**14:
        raise BridgeError("Invalid encrypted packet.")
    return f"psyche-remote-v1|{direction}|{ident}|{expires}".encode("ascii")


def seal(key, direction, ident, expires, value):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    plain = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(plain) > MAX_PLAIN:
        raise BridgeError("Encrypted result exceeds limit. Use a smaller page.")
    nonce = os.urandom(12)
    return {"nonce": b64(nonce), "cipher": b64(AESGCM(key).encrypt(nonce, plain, aad(direction, ident, expires)))}


def unseal(key, direction, ident, expires, packet, *, now=None):
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    now = int(time.time() * 1000) if now is None else now
    if type(expires) is not int or not now < expires <= now + MAX_AGE + 5000:
        raise BridgeError("Encrypted request expired.")
    if not isinstance(packet, dict) or set(packet) != {"nonce", "cipher"}:
        raise BridgeError("Invalid encrypted packet.")
    nonce = unb64(packet["nonce"], 16)
    ciphertext = unb64(packet["cipher"], MAX_CIPHER)
    if len(nonce) != 12 or not 16 <= len(ciphertext) <= MAX_PLAIN + 16:
        raise BridgeError("Invalid encrypted packet.")
    try:
        value = json.loads(AESGCM(key).decrypt(nonce, ciphertext, aad(direction, ident, expires)))
    except (InvalidTag, ValueError, UnicodeError):
        raise BridgeError("Workspace pairing or encrypted packet invalid.") from None
    if not isinstance(value, dict):
        raise BridgeError("Invalid encrypted packet.")
    return value


def protected_path(name):
    if name not in {"workspace.dpapi", "remote-settings.dpapi", "remote-replay.dpapi", "n8n-monitoring.dpapi"}:
        raise BridgeError("Invalid local vault name.")
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Psyche" / name


def read_protected(path):
    if sys.platform != "win32":
        raise BridgeError("Windows DPAPI is required.")
    try:
        import win32crypt
        if not path.exists():
            return None
        raw = path.read_bytes()
        if len(raw) > 2_000_000:
            raise ValueError("size")
        value = json.loads(win32crypt.CryptUnprotectData(raw, None, None, None, 1)[1])
        if not isinstance(value, dict):
            raise ValueError("shape")
        return value
    except Exception:
        raise BridgeError("Could not unlock local protected settings.") from None


def write_protected(path, value):
    if sys.platform != "win32":
        raise BridgeError("Windows DPAPI is required.")
    temp = None
    try:
        import win32crypt
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        protected = win32crypt.CryptProtectData(raw, "Psyche remote workspace", None, None, None, 1)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".psyche-", suffix=".tmp", delete=False) as handle:
            temp = Path(handle.name)
            handle.write(protected)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except Exception:
        raise BridgeError("Could not save local protected settings.") from None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


class ReplayGuard:
    """Persist only request IDs/expiry before dispatch; fail closed after crash."""
    def __init__(self, path=None, read=read_protected, write=write_protected):
        self.path = path or protected_path("remote-replay.dpapi")
        self.read, self.write = read, write

    def claim(self, ident, expires, now=None):
        now = int(time.time() * 1000) if now is None else now
        aad("request", ident, expires)
        if not now < expires <= now + MAX_AGE + 5000:
            raise BridgeError("Encrypted request expired.")
        previous = self.read(self.path) or {}
        if any(not IDENT.fullmatch(k) or type(v) is not int for k, v in previous.items()):
            raise BridgeError("Local replay protection is invalid.")
        kept = {k: v for k, v in previous.items() if v > now}
        if ident in kept or len(kept) >= 1024:
            raise BridgeError("Duplicate or too many remote requests.")
        kept[ident] = expires
        self.write(self.path, kept)
