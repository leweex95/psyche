"""Loopback-only text UI. Public Pages never receives access to this server."""
import asyncio
import hmac
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer

from .web_assets import ASSETS

MAX_BODY = 128 * 1024
METHODS = {"auto", "cbt", "schema", "supportive"}


class ApiError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def required_text(body, key, limit=20000):
    value = body.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ApiError(400, "Invalid " + key + ".")
    return value.strip()


def active_session(db, sid):
    return next((row for row in db.list_sessions() if row[0] == sid), None)


async def conversation_turn(config, db, sid, message):
    from .llm.cloud import providers_for
    from .conversation.orchestrator import ConversationOrchestrator

    provider = providers_for(config.llm)
    try:
        orchestrator = ConversationOrchestrator(db, provider, config)
        return await orchestrator.process_turn(sid, message)
    finally:
        close = getattr(provider, "aclose", None)
        if close is not None:
            await close()


class LocalApplication:
    def __init__(self, services=None, turn=conversation_turn):
        if services is None:
            from .commands.runtime import services
        self.services = services
        self.turn = turn

    def dispatch(self, path, body):
        if path not in {"/api/sessions", "/api/start", "/api/history", "/api/turn", "/api/end"}:
            raise ApiError(404, "Unknown operation.")
        config, db = self.services()
        try:
            if path == "/api/sessions":
                return {"sessions": [
                    dict(zip(("id", "method", "mode", "started", "status"), row))
                    for row in db.list_sessions()
                ]}
            if path == "/api/start":
                method = required_text(body, "method", 20)
                if method not in METHODS:
                    raise ApiError(400, "Unknown conversation method.")
                return {"id": db.create_session(method, "text")}
            sid = required_text(body, "id", 100)
            session = active_session(db, sid)
            if session is None:
                raise ApiError(404, "Session not found.")
            if path == "/api/history":
                return {"messages": db.get_message_records(sid), "status": session[4]}
            if session[4] != "active" or session[2] != "text":
                raise ApiError(409, "Start or resume an active text session.")
            if path == "/api/end":
                db.end_session(sid)
                return {"status": "completed"}
            if body.get("consent") is not True:
                raise ApiError(403, "Confirm configured provider processing before sending text.")
            if not config.privacy.cloud_processing_allowed or not config.safety.enabled:
                raise ApiError(403, "Cloud processing and safety must be enabled in local settings.")
            if getattr(getattr(config, "extraction", None), "async_enabled", False):
                raise ApiError(409, "Disable automatic extraction for this restricted web release.")
            message = required_text(body, "message")
            asyncio.run(self.turn(config, db, sid, message))
            return {"messages": db.get_message_records(sid), "status": "active"}
        finally:
            db.close()


class LocalServer(HTTPServer):
    def __init__(self, port, app, token=None):
        self.app = app
        self.token = token or secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.expected_host = f"127.0.0.1:{self.server_port}"

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(10)
        return sock, addr

    def handle_error(self, request, client_address):
        # Never print exception details or content-bearing request data.
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "Psyche"
    sys_version = ""

    def log_message(self, *_args):
        pass

    def _send(self, status, data, mime="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "microphone=(), camera=(), geolocation=()")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, value):
        self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"))

    def _check_host(self):
        return self.headers.get_all("Host") == [self.server.expected_host]

    def do_GET(self):
        if not self._check_host():
            self._json(403, {"error": "Invalid host."})
            return
        asset = ASSETS.get(self.path)
        if asset is None:
            self._json(404, {"error": "Not found."})
            return
        mime, content = asset
        self._send(200, content.encode("utf-8"), mime)

    def do_POST(self):
        if (
            not self._check_host()
            or self.headers.get_all("Origin") != [self.server.origin]
            or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
            or self.headers.get("Transfer-Encoding") is not None
            or not hmac.compare_digest(
                self.headers.get("X-Psyche-Token", "").encode("utf-8"),
                self.server.token.encode("utf-8"),
            )
        ):
            self._json(403, {"error": "Access denied."})
            return
        if self.headers.get_content_type() != "application/json":
            self._json(415, {"error": "JSON required."})
            return
        try:
            values = self.headers.get_all("Content-Length") or []
            if len(values) != 1 or not values[0].isascii() or not values[0].isdigit():
                raise ApiError(400, "Invalid request length.")
            length = int(values[0])
            if not 0 < length <= MAX_BODY:
                raise ApiError(413, "Request too large.")
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeError, ValueError):
                raise ApiError(400, "Invalid JSON.") from None
            if not isinstance(body, dict):
                raise ApiError(400, "JSON object required.")
            result = self.server.app.dispatch(self.path, body)
        except ApiError as exc:
            self._json(exc.status, {"error": str(exc)})
            return
        except Exception:
            self._json(500, {"error": "Operation failed. Check local configuration. "
                                       "A partial turn may be saved; refresh before retrying."})
            return
        self._json(200, result)

    def do_OPTIONS(self):
        self._json(403, {"error": "Cross-origin access is disabled."})


def serve(port=8765):
    with LocalServer(port, LocalApplication()) as server:
        print(f"Open {server.origin} in your browser.")
        print("Local access token (expires when server stops; never share):")
        print(server.token)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
