"""Outbound-only cloud bridge; synthetic mode remains the default."""
from contextlib import contextmanager
import getpass
import json
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ORIGIN = re.compile(r"https://psyche-private\.[a-z0-9][a-z0-9-]*\.workers\.dev")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
POLL_SECONDS = 10
MAX_BACKOFF = 60
MAX_RESPONSE = 4096


class BridgeError(RuntimeError):
    """Fixed, content-free error messages only."""


class BridgeConflict(BridgeError):
    """Cloud request no longer exists or cannot be accepted."""


def validate_settings(origin, token):
    if not isinstance(origin, str) or not ORIGIN.fullmatch(origin):
        raise BridgeError("Use the exact HTTPS psyche-private workers.dev URL, without a trailing slash.")
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise BridgeError("The bridge token must be a 43-character URL-safe random token.")
    return origin, token


def settings_path():
    # Separate from the clinical data directory; does not open its database.
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Psyche" / "bridge.dpapi"


def save_settings(path, origin, token):
    origin, token = validate_settings(origin, token)
    if sys.platform != "win32":
        raise BridgeError("Bridge credential storage requires Windows DPAPI.")
    temp = None
    try:
        import win32crypt
        data = json.dumps({"origin": origin, "token": token}, separators=(",", ":")).encode("utf-8")
        protected = win32crypt.CryptProtectData(data, "Psyche bridge configuration", None, None, None, 1)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".bridge-", suffix=".tmp", delete=False) as handle:
            temp = Path(handle.name)
            handle.write(protected)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except Exception:
        raise BridgeError("Could not save Windows-protected bridge settings.") from None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def load_settings(path):
    if sys.platform != "win32":
        raise BridgeError("Bridge credential storage requires Windows DPAPI.")
    try:
        import win32crypt
        raw = path.read_bytes()
        if len(raw) > 16384:
            raise ValueError("size")
        data = json.loads(win32crypt.CryptUnprotectData(raw, None, None, None, 1)[1])
        if not isinstance(data, dict) or set(data) != {"origin", "token"}:
            raise ValueError("shape")
        return validate_settings(data["origin"], data["token"])
    except Exception:
        raise BridgeError("Could not unlock bridge settings. Run --bridge --configure to replace them.") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@contextmanager
def single_instance(path):
    if sys.platform != "win32":
        raise BridgeError("Windows DPAPI is required.")
    import msvcrt
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise BridgeError("A Psyche bridge is already running. Stop it before changing settings.") from None
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


class BridgeClient:
    paths = {"/bridge/poll", "/bridge/ack"}
    max_response = MAX_RESPONSE
    poll_seconds = POLL_SECONDS
    startup_message = "Psyche synthetic bridge running. No personal data or provider requests. Ctrl+C to stop."

    def __init__(self, origin, token, *, opener=None):
        self.origin, self._token = validate_settings(origin, token)
        # Standard certificate and hostname verification; do not forward
        # authentication to a redirect destination or environment proxy.
        self._opener = opener or build_opener(ProxyHandler({}), NoRedirect())

    def _post(self, path, body):
        if path not in self.paths:
            raise BridgeError("Unsupported bridge operation.")
        request = Request(self.origin + path, method="POST",
                          data=json.dumps(body, separators=(",", ":")).encode("utf-8"),
                          headers={"Authorization": "Bearer " + self._token,
                                   "Content-Type": "application/json",
                                   "Accept": "application/json",
                                   "User-Agent": "Psyche-Bridge/1"})
        try:
            with self._opener.open(request, timeout=8) as response:
                if response.status != 200 or response.headers.get_content_type() != "application/json":
                    raise BridgeError("Unexpected bridge response.")
                raw = response.read(self.max_response + 1)
                if len(raw) > self.max_response:
                    raise BridgeError("Bridge response exceeded its limit.")
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise BridgeError("Invalid bridge response.")
                return value
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if status in {401, 403}:
                raise BridgeError("Bridge authorization rejected. Check the shared token.") from None
            if status == 409:
                raise BridgeConflict("Cloud request expired or no longer available.") from None
            if status == 429:
                raise BridgeError("Cloud service rate limited; backing off.") from None
            raise BridgeError("Cloud service unavailable; backing off.") from None
        except (URLError, TimeoutError, OSError, UnicodeError, ValueError):
            raise BridgeError("Bridge connection unavailable; backing off.") from None

    def step(self):
        value = self._post("/bridge/poll", {"protocol": 1})
        if set(value) != {"protocol", "command"} or type(value["protocol"]) is not int or value["protocol"] != 1:
            raise BridgeError("Unsupported bridge protocol.")
        command = value["command"]
        if command is None:
            return False
        # No generic command executor, file access, database, LLM or local
        # HTTP forwarding. Arbitrary cloud input is explicitly rejected.
        if (not isinstance(command, dict) or set(command) != {"op", "id"}
                or command["op"] != "ping" or not isinstance(command["id"], str)
                or not TOKEN.fullmatch(command["id"])):
            raise BridgeError("Unsupported bridge command.")
        result = self._post("/bridge/ack", {"protocol": 1, "id": command["id"]})
        if (set(result) != {"protocol", "accepted"} or type(result["protocol"]) is not int
                or result["protocol"] != 1 or result["accepted"] is not True):
            raise BridgeError("Invalid bridge acknowledgment.")
        return True

    def _wait_next_poll(self, sleep):
        sleep(self.poll_seconds)

    def run(self, *, sleep=time.sleep, report=print, jitter=random.uniform, on_connect=None):
        delay = self.poll_seconds
        connected = False
        opened = False
        report(self.startup_message)
        try:
            while True:
                try:
                    ack = self.step()
                except BridgeError as exc:
                    if connected or delay == self.poll_seconds:
                        report(str(exc))
                    connected = False
                    sleep(delay + jitter(0, 2))
                    delay = min(MAX_BACKOFF, delay * 2)
                else:
                    if not connected:
                        report("Connected to private workspace.")
                    if not opened and on_connect is not None:
                        opened = True
                        try:
                            on_connect(self.origin)
                        except Exception:
                            report("Open the configured private website manually.")
                    if ack:
                        report("Synthetic connection test acknowledged.")
                    connected = True
                    delay = POLL_SECONDS
                    self._wait_next_poll(sleep)
        except KeyboardInterrupt:
            report("Bridge stopped.")


def start_bridge(configure=False, *, open_browser=True, enable_workspace=False,
                 show_pairing=False, disable_workspace=False):
    if show_pairing and not (configure or enable_workspace or disable_workspace):
        # Read-only DPAPI retrieval is safe while the bridge's logon task is
        # running. Do not start a second bridge or open a browser.
        from .remote_bridge import pairing
        pairing(show=True)
        return
    path = settings_path()
    with single_instance(path.with_suffix(".lock")):
        if configure or not path.exists():
            if not sys.stdin.isatty():
                raise BridgeError("First bridge setup requires an interactive Windows terminal.")
            origin = input("Private Worker URL: ").strip()
            token = getpass.getpass("Bridge token (hidden): ").strip()
            save_settings(path, origin, token)
        origin, token = load_settings(path)
        import webbrowser

        from .remote_bridge import pairing

        key = pairing(enable_workspace, show_pairing, disable_workspace)
        if key is not None:
            from .remote_bridge import RemoteBridgeClient
            client = RemoteBridgeClient(origin, token, key)
        else:
            client = BridgeClient(origin, token)
        client.run(on_connect=webbrowser.open if open_browser else None)
