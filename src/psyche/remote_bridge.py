"""Opt-in remote client; one bounded encrypted operation at a time."""
from concurrent.futures import ThreadPoolExecutor, wait
import secrets
import sys
import time

from .cloud_bridge import BridgeClient, BridgeError, BridgeConflict, TOKEN
from .remote_crypto import (ReplayGuard, key_bytes, protected_path, read_protected,
                            write_protected, seal, unseal)
from .remote_workspace import RemoteApplication
from .web import ApiError

MAX_PACKET = 1_000_000


def pairing(enable=False, show=False, disable=False):
    path = protected_path("workspace.dpapi")
    saved = read_protected(path) if path.exists() else None
    if saved is not None and (set(saved) != {"enabled", "key"} or type(saved["enabled"]) is not bool):
        raise BridgeError("Local workspace pairing configuration is invalid.")
    if sum(map(bool, (enable, show, disable))) > 1:
        raise BridgeError("Choose only one workspace pairing action.")
    if enable:
        if not sys.stdin.isatty():
            raise BridgeError("Enable remote access from an interactive Windows terminal.")
        print("Remote workspace allows the paired browser to access your local Psyche data.")
        print("Cloudflare relays encrypted data, but its served JavaScript must be trusted.")
        print("Model providers receive consented text. Independent security review is outstanding.")
        if input("Type ENABLE to explicitly authorize remote workspace access: ").strip() != "ENABLE":
            raise BridgeError("Remote workspace was not enabled.")
        saved = {"enabled": True, "key": secrets.token_urlsafe(32)}
        key_bytes(saved["key"])
        write_protected(path, saved)
        show = True
    if disable:
        if saved:
            saved["enabled"] = False
            write_protected(path, saved)
        print("Remote workspace disabled. The synthetic connection remains available.")
        return None
    if show:
        if not sys.stdin.isatty() or not saved or saved.get("enabled") is not True:
            raise BridgeError("Enable the workspace locally before displaying its pairing key.")
        key_bytes(saved["key"])
        print("Workspace pairing key (use in your private website; never send to chat or Cloudflare):")
        print(saved["key"])
    if saved and saved.get("enabled") is True:
        return key_bytes(saved["key"])
    return None


class RemoteBridgeClient(BridgeClient):
    paths = BridgeClient.paths | {"/bridge/workspace/poll", "/bridge/workspace/result"}
    max_response = MAX_PACKET
    poll_seconds = 3
    startup_message = "Psyche paired workspace bridge running. Ctrl+C to stop."

    def __init__(self, origin, token, key, *, app=None, guard=None, opener=None):
        super().__init__(origin, token, opener=opener)
        self.key = key
        self.app = app or RemoteApplication()
        self.guard = guard or ReplayGuard()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="psyche-remote")
        self.future = None
        self.job = None
        self.voice = None

    def execute(self, command):
        ident, expires = command["id"], command["expires"]
        try:
            request = unseal(self.key, "request", ident, expires, command["packet"])
            if set(request) != {"path", "body"} or not isinstance(request["path"], str) or not isinstance(request["body"], dict):
                raise BridgeError("Invalid encrypted request.")
            self.guard.claim(ident, expires)
            path = request["path"]
            from psyche.restricted_beta import restricted
            if restricted():
                # No existing owner workspace is a disposable synthetic fixture.
                # The connection-only ping remains available outside this path.
                raise ApiError(403, "Restricted synthetic acceptance disables remote workspace operations.")
            if path == "/api/voice-prepare":
                if self.voice is None:
                    from .remote_voice import RemoteVoice
                    self.voice = RemoteVoice(self.origin, self._token, self.key, self.app)
                data = self.voice.prepare(ident, request["body"])
            elif self.voice is not None and self.voice.active:
                raise ApiError(409, "End voice mode before changing workspace state.")
            else:
                data = self.app.dispatch(path, request["body"])
            result = {"ok": True, "data": data}
        except ApiError as exc:
            result = {"ok": False, "error": str(exc), "status": exc.status}
        except BridgeError:
            result = {"ok": False, "error": "Workspace pairing, request expiry or replay protection rejected the operation.",
                      "status": 403}
        except Exception:
            result = {"ok": False, "error": "Local operation failed. Refresh its status before retrying.", "status": 500}
        try:
            return seal(self.key, "response", ident, expires, result)
        except Exception:
            return seal(self.key, "response", ident, expires,
                        {"ok": False, "error": "Result exceeds transport limit. Use a smaller page.", "status": 413})

    def step(self):
        if self.future is not None and self.future.done():
            ident, expires = self.job["id"], self.job["expires"]
            if int(time.time() * 1000) >= expires:
                self.future, self.job = None, None
            else:
                packet = self.future.result()
                try:
                    result = self._post("/bridge/workspace/result",
                                        {"protocol": 2, "id": ident, "expires": expires, "packet": packet})
                except BridgeConflict:
                    # An expired/revoked/consumed request must never be rerun.
                    self.future, self.job = None, None
                else:
                    if result != {"protocol": 2, "accepted": True}:
                        raise BridgeError("Unexpected encrypted response acknowledgment.")
                    self.future, self.job = None, None
        value = self._post("/bridge/workspace/poll", {"protocol": 2, "busy": self.future is not None})
        if set(value) != {"protocol", "command", "job"} or type(value["protocol"]) is not int or value["protocol"] != 2:
            raise BridgeError("Unsupported workspace bridge protocol.")
        ping = value["command"]
        acknowledged = False
        if ping is not None:
            if (not isinstance(ping, dict) or set(ping) != {"op", "id"} or ping["op"] != "ping"
                    or not isinstance(ping["id"], str) or not TOKEN.fullmatch(ping["id"])):
                raise BridgeError("Unsupported bridge command.")
            ack = self._post("/bridge/ack", {"protocol": 1, "id": ping["id"]})
            if ack != {"protocol": 1, "accepted": True}:
                raise BridgeError("Invalid synthetic acknowledgment.")
            acknowledged = True
        job = value["job"]
        if job is not None:
            if (self.future is not None or not isinstance(job, dict) or set(job) != {"id", "expires", "packet"}
                    or not isinstance(job["id"], str) or not TOKEN.fullmatch(job["id"])
                    or type(job["expires"]) is not int or not isinstance(job["packet"], dict)):
                raise BridgeError("Unsupported encrypted workspace command.")
            self.job = job
            self.future = self.executor.submit(self.execute, job)
        return acknowledged

    def _wait_next_poll(self, sleep):
        # Wake as soon as the claimed local operation finishes. Idle polling
        # and network-error backoff remain unchanged; no extra idle requests.
        future = self.future
        if future is None:
            super()._wait_next_poll(sleep)
        else:
            wait((future,), timeout=self.poll_seconds)

    def run(self, **kwargs):
        try:
            if self.voice is None:
                from .remote_voice import RemoteVoice
                self.voice = RemoteVoice(self.origin, self._token, self.key, self.app)
            self.voice.warm()
            super().run(**kwargs)
        finally:
            self.executor.shutdown(wait=True, cancel_futures=False)
            if self.voice is not None:
                self.voice.stop()
            self.app.close()
