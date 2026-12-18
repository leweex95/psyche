"""Loopback-only private workspace. Public Pages never receives access to this server."""
import asyncio
import copy
import hashlib
import hmac
import json
import secrets
from time import monotonic
from http.server import BaseHTTPRequestHandler, HTTPServer

from .web_assets import ASSETS
from .web_voice import VoiceController, enumerate_audio_devices
from .web_tasks import LocalTaskController, extraction_config

MAX_BODY = 1024 * 1024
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
    orchestrator = None
    try:
        orchestrator = ConversationOrchestrator(db, provider, config)
        await orchestrator.start_extraction_worker()
        return await orchestrator.process_turn(sid, message)
    finally:
        try:
            if orchestrator is not None:
                await orchestrator.close_extraction_worker()
        finally:
            close = getattr(provider, "aclose", None)
            if close is not None:
                await close()


def require_provider(config, body):
    if body.get("consent") is not True:
        raise ApiError(403, "Confirm configured provider processing before sending text.")
    if not config.privacy.cloud_processing_allowed or not config.safety.enabled:
        raise ApiError(403, "Cloud processing and safety must be enabled in local settings.")


def conversation_config(config, body):
    require_provider(config, body)
    opted_in = body.get("auto_extract") is True
    if getattr(getattr(config, "extraction", None), "async_enabled", False) and not opted_in:
        raise ApiError(409, "Confirm automatic extraction or disable it in local configuration.")
    # A missing flag preserves the local UI/CLI's existing behavior; the
    # paired workspace injects False by default before dispatch.
    use_stored = body.get("use_stored_context", getattr(config.privacy, "stored_context_allowed", True))
    if type(use_stored) is not bool:
        raise ApiError(400, "Invalid stored-context choice.")
    if use_stored and not getattr(config.privacy, "stored_context_allowed", True):
        raise ApiError(403, "Stored context is disabled by local privacy settings.")
    effective = extraction_config(config, opted_in)
    effective.privacy = copy.copy(config.privacy)
    effective.privacy.stored_context_allowed = use_stored
    if not use_stored and hasattr(config, "longitudinal"):
        effective.longitudinal = copy.copy(config.longitudinal)
        effective.longitudinal.enabled = False
    return effective


async def extract_document(config, db, document, progress=None):
    from .llm.cloud import providers_for
    from .memory.durable_extraction import DurableExtractor

    registry = providers_for(config.llm)
    try:
        verify = getattr(config, "verification", None)
        extractor = DurableExtractor(
            registry.for_operation("extraction"), db,
            verification_provider=registry.for_operation("verification") if getattr(verify, "enabled", False) else None,
            verification_config=verify, cloud_processing_allowed=True,
        )
        return await extractor.process_source(
            "imported_document", document[0], document[2], cloud_processing_allowed=True, require_source=True,
            progress=progress,
        )
    finally:
        close = getattr(registry, "aclose", None)
        if close is not None:
            await close()


def memory_snapshot(db):
    memories = []
    for row in db.list_memories():
        if row[6] not in {"pending", "approved", "quarantined"}:
            continue
        item = db.get_memory(row[0])
        item["sources"] = [
            {"id": source[0], "type": source[1], "span": source[2]}
            for source in db.get_memory_sources(row[0])
        ]
        item["audits"] = [
            {"verdict": a["verdict"], "reasons": a["reasons"], "partial_reviewed": a["partial_reviewed"]}
            for a in db.list_verification_audits(row[0])
        ]
        memories.append(item)
    ids = {item["id"] for item in memories}
    relations = [
        {"id": row[0], "from": row[1], "to": row[3], "type": row[5],
         "direction": row[6], "epistemic_status": row[10], "status": row[11], "rationale": row[12]}
        for row in db.list_memory_relations(None)
        if row[1] in ids and row[3] in ids and row[11] in {"pending", "accepted"}
    ]
    proposals = [
        {k: p[k] for k in ("id", "candidate_memory_id", "existing_memory_id", "classification",
                           "rationale", "status", "proposed_relation_type")}
        for p in db.list_consolidation_proposals("pending")
        if p["candidate_memory_id"] in ids and p["existing_memory_id"] in ids
    ]
    return {"memories": memories, "relations": relations, "proposals": proposals}


async def suggest_connections(config, db, mid):
    from .llm.cloud import providers_for
    from .memory.consolidation import SemanticConsolidator

    registry = providers_for(config.llm)
    try:
        engine = SemanticConsolidator(registry.for_operation("consolidation"), db,
                                      candidate_limit=5, cloud_processing_allowed=True)
        return await engine.classify_candidate(mid)
    finally:
        close = getattr(registry, "aclose", None)
        if close is not None:
            await close()


async def suggest_document_connections(config, db, document_id, offset, limit, progress=None):
    """Bounded, source-specific batch; never auto-accept proposals."""
    from .llm.cloud import providers_for
    from .memory.consolidation import SemanticConsolidator

    ids = sorted(row[0] for row in db.list_memories()
                 if row[6] in {"pending", "approved"}
                 and any(source[0] == document_id and source[1] == "imported_document"
                         for source in db.get_memory_sources(row[0])))
    batch = ids[offset:offset + limit]
    if not batch:
        return {"count": 0, "processed": 0, "total": len(ids), "next_offset": None}
    registry = providers_for(config.llm)
    count = 0
    try:
        engine = SemanticConsolidator(registry.for_operation("consolidation"), db,
                                      candidate_limit=5, cloud_processing_allowed=True)
        for index, mid in enumerate(batch):
            count += len(await engine.classify_candidate(mid))
            if progress is not None:
                progress(index + 1, len(batch))
    finally:
        await registry.aclose()
    next_offset = offset + len(batch)
    return {"count": count, "processed": len(batch), "total": len(ids),
            "next_offset": next_offset if next_offset < len(ids) else None}


async def probe_provider(config):
    """Fixed synthetic probes only; return booleans, never response content."""
    from pydantic import BaseModel

    from .llm.base import LLMMessage, build_request, request_provider, stream_provider
    from .llm.cloud import providers_for

    class ProbeResult(BaseModel):
        ok: bool

    registry = providers_for(config.llm)
    result = {"generation": False, "streaming": False, "structured": False,
              "model_match": False, "safety": False}
    identities = []
    try:
        conversation = registry.for_operation("conversation")
        message = [LLMMessage(role="user", content="Synthetic connectivity probe. Reply only OK.")]
        response = await request_provider(conversation, build_request(
            conversation, message, temperature=0, max_output_tokens=16, prompt_version="web-probe-v1",
        ))
        result["generation"] = bool((response.text or "").strip())
        identities.append(bool(response.requested_model and response.served_model
                               and response.requested_model.casefold() == response.served_model.casefold()))
        streamed = False
        stream_models = set()
        request = build_request(conversation, message, temperature=0, max_output_tokens=16,
                                prompt_version="web-probe-v1")
        async for event in stream_provider(conversation, request):
            streamed = streamed or bool(event.delta.strip())
            if event.served_model:
                stream_models.add(event.served_model.casefold())
        result["streaming"] = streamed
        identities.append(bool(response.requested_model and stream_models == {response.requested_model.casefold()}))
        for operation, key in (("conversation", "structured"), ("safety", "safety")):
            provider = registry.for_operation(operation)
            response = await request_provider(provider, build_request(
                provider, [LLMMessage(role="user", content='Synthetic probe. Return JSON: {"ok": true}')],
                response_model=ProbeResult, max_output_tokens=32, prompt_version="web-probe-v1",
            ))
            result[key] = bool(response.structured and response.structured.ok)
            identities.append(bool(response.requested_model and response.served_model
                                   and response.requested_model.casefold() == response.served_model.casefold()))
        result["model_match"] = all(identities)
    except Exception:
        # Keep individual successful checks but never expose provider exceptions.
        pass
    finally:
        await registry.aclose()
    result["ready"] = all(result.values())
    return result


async def prepare_voice_models(config):
    from .voice.synthesis import LocalPiperSynthesizer
    from .voice.transcription import LocalWhisperTranscriber

    LocalWhisperTranscriber(config.voice.stt_model, config.data_dir / "models" / "faster-whisper").prepare()
    LocalPiperSynthesizer(config.voice.tts_voice, config.data_dir / "models" / "piper").prepare()
    return {"ready": True}


def provider_readiness(config):
    """Local configuration check only; no provider call and no credential values."""
    import os
    from importlib.util import find_spec

    llm = config.llm
    result = {}
    for operation in ("conversation", "safety", "extraction", "verification", "consolidation"):
        override = (getattr(llm, "operations", {}) or {}).get(operation)
        provider = (getattr(override, "provider", None) or llm.provider).casefold()
        adapters = getattr(llm, "http_adapters", {}) or {}
        if provider in adapters:
            ready = bool(os.getenv(adapters[provider].key_env))
        elif provider == "vio":
            ready = all(os.getenv(key) for key in ("VIO_BASE_URL", "VIO_API_KEY", "VIO_AGENT"))
        elif provider == "deepseek":
            ready = bool(os.getenv("DEEPSEEK_API_KEY"))
        elif provider == "openai":
            ready = bool(os.getenv("OPENAI_API_KEY"))
        elif provider in {"textgenhub.chatgpt", "textgenhub_chatgpt", "textgenhub-chatgpt"}:
            ready = find_spec("textgenhub") is not None
        else:
            ready = False
        result[operation] = ready
    return result


def longitudinal_snapshot(db, body):
    """Bounded view of recorded exploration, not inferred psychological themes."""
    offset, limit = body.get("offset", 0), body.get("limit", 20)
    if set(body) - {"offset", "limit"} or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
        raise ApiError(400, "Invalid timeline page.")
    allowed = {"active", "reopened", "closed", "deferred", "abandoned", "expired"}
    records = [
        item for item in db.list_longitudinal_items(include_inactive=True)
        if item["lifecycle_status"] in allowed and item.get("source_message_ids")
    ]
    records.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    # Exact stored topic labels only. No provider, speculative grouping or
    # inference from message text; repeated labels across sessions are counts.
    themes = {}
    for item in records:
        topic = item.get("topic")
        if isinstance(topic, str) and topic.strip():
            summary = themes.setdefault(topic, {"topic": topic, "sessions": set(), "items": 0})
            summary["sessions"].add(item["session_id"])
            summary["items"] += 1
    counts = sorted(
        ({"topic": row["topic"], "session_count": len(row["sessions"]), "item_count": row["items"]}
         for row in themes.values()),
        key=lambda row: (-row["session_count"], -row["item_count"], row["topic"]),
    )
    fields = ("id", "session_id", "category", "content", "epistemic_status", "lifecycle_status",
              "topic", "uncertainty", "created_at", "updated_at", "last_confirmed_at", "answer")
    page = []
    for item in records[offset:offset + limit]:
        row = {key: item.get(key) for key in fields}
        row["sources"] = item.get("sources", [])[:20]
        row["source_count"] = len(item["source_message_ids"])
        page.append(row)
    return {"items": page, "total": len(records), "offset": offset, "limit": limit,
            "themes": counts[:30], "theme_count": len(counts)}


def longitudinal_evidence(db, body):
    if set(body) != {"id", "message_id"}:
        raise ApiError(400, "Select a recorded timeline source.")
    item_id = required_text(body, "id", 100)
    message_id = required_text(body, "message_id", 100)
    item = next((row for row in db.list_longitudinal_items(include_inactive=True)
                 if row["id"] == item_id and row["lifecycle_status"] not in
                 {"rejected", "removed", "invalidated", "superseded"}), None)
    if item is None or message_id not in item.get("source_message_ids", []):
        raise ApiError(404, "Timeline evidence unavailable.")
    source = db.get_source_message(message_id)
    if source is None or source["role"] != "user":
        raise ApiError(404, "Timeline evidence unavailable.")
    return source


def memory_dispatch(path, body, config, db):
    if path == "/api/longitudinal":
        return longitudinal_snapshot(db, body)
    if path == "/api/longitudinal-evidence":
        return longitudinal_evidence(db, body)
    if path == "/api/memory":
        return memory_snapshot(db)
    if path == "/api/extraction-status":
        jobs = db.list_extraction_jobs()
        return {"jobs": [
            {key: job[key] for key in ("id", "source_type", "status", "completed_chunks", "total_chunks")}
            for job in jobs
        ]}
    if path == "/api/documents":
        return {"documents": [{"id": row[0], "name": row[1]} for row in db.documents()]}
    if path == "/api/import":
        from .commands.imports import _import_source

        content = required_text(body, "essay", 100000)
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        result = _import_source(db, "Personal essay", content, digest)
        if result is None:
            raise ApiError(409, "Identical essay already imported. Select its existing source.")
        doc, added, linked, unchanged = result
        return {"id": doc, "added": added, "linked": linked, "unchanged": unchanged}
    mid = required_text(body, "id", 100)
    if path in {"/api/document", "/api/extract", "/api/delete-document", "/api/document-connections"}:
        document = db.get_document(mid)
        if document is None:
            raise ApiError(404, "Document not found.")
        if path == "/api/document":
            return {"id": document[0], "name": document[1], "content": document[2]}
        if path == "/api/extract":
            require_provider(config, body)
            return asyncio.run(extract_document(config, db, document, progress=body.get("_progress")))
        if path == "/api/document-connections":
            require_provider(config, body)
            offset, limit = body.get("offset", 0), body.get("limit", 20)
            if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
                raise ApiError(400, "Invalid connection batch.")
            return asyncio.run(suggest_document_connections(config, db, mid, offset, limit, body.get("_progress")))
        if body.get("confirm") is not True:
            raise ApiError(400, "Confirm source deletion.")
        return {"deleted": db.delete_document(mid)}
    if path == "/api/relation-review":
        if not isinstance(body.get("accept"), bool):
            raise ApiError(400, "Choose accept or dismiss.")
        if not db.review_memory_relation(mid, body["accept"]):
            raise ApiError(409, "Relationship is no longer pending.")
        return memory_snapshot(db)
    if path == "/api/proposal-review":
        proposal = db.get_consolidation_proposal(mid)
        if proposal is None or proposal["status"] != "pending":
            raise ApiError(409, "Proposal is no longer pending.")
        if not isinstance(body.get("accept"), bool):
            raise ApiError(400, "Choose accept or dismiss.")
        if body["accept"] and proposal["classification"] not in {"RELATED", "CONTRADICTION", "EVOLUTION"}:
            raise ApiError(409, "Use the CLI to review proposals that merge or supersede memories.")
        if not db.review_consolidation_proposal(mid, body["accept"]):
            raise ApiError(409, "Proposal review failed.")
        if body["accept"] and not db.apply_consolidation_proposal(mid):
            raise ApiError(409, "Proposal was accepted but could not be applied.")
        return memory_snapshot(db)
    memory = db.get_memory(mid)
    if memory is None or memory["status"] not in {"pending", "approved", "quarantined"}:
        raise ApiError(404, "Active memory not found.")
    if path == "/api/suggest-connections":
        require_provider(config, body)
        if memory["status"] not in {"approved", "pending"}:
            raise ApiError(409, "Select a pending or approved memory.")
        proposals = asyncio.run(suggest_connections(config, db, mid))
        return {"count": len(proposals)}
    if path == "/api/memory-review":
        action = required_text(body, "action", 20)
        if action not in {"approved", "rejected"} or memory["status"] != "pending":
            raise ApiError(409, "Only pending candidates can be reviewed.")
        if action == "approved":
            audits = [a for a in db.list_verification_audits(mid)
                      if a["verdict"] == "partially_supported" and not a["partial_reviewed"]]
            if audits:
                note = required_text(body, "note", 2000)
                if not db.review_partial_verification(mid, note):
                    raise ApiError(400, "A substantive review note is required.")
        if not db.set_memory_status(mid, action):
            raise ApiError(409, "Memory review was blocked.")
    elif path == "/api/memory-correct":
        if memory["status"] != "approved" or body.get("confirm") is not True:
            raise ApiError(409, "Explicitly confirm a correction to an approved memory.")
        if not db.correct_memory(mid, required_text(body, "statement", 2000)):
            raise ApiError(409, "Correction failed.")
    elif path == "/api/memory-forget":
        if body.get("confirm") is not True:
            raise ApiError(400, "Confirm memory removal.")
        if not db.set_memory_status(mid, "deleted"):
            raise ApiError(409, "Removal failed.")
    else:
        raise ApiError(404, "Unknown memory operation.")
    return memory_snapshot(db)


MEMORY_PATHS = {
    "/api/memory", "/api/documents", "/api/import", "/api/document", "/api/extract",
    "/api/delete-document", "/api/memory-review", "/api/memory-correct", "/api/memory-forget",
    "/api/relation-review", "/api/suggest-connections", "/api/proposal-review",
    "/api/document-connections", "/api/extraction-status", "/api/longitudinal", "/api/longitudinal-evidence",
}


class LocalApplication:
    def __init__(self, services=None, turn=conversation_turn):
        if services is None:
            from .commands.runtime import services
        self.services = services
        self.turn = turn
        self.voice = VoiceController(self.services)
        self.tasks = LocalTaskController()

    def dispatch(self, path, body):
        if path == "/api/task-status":
            return self.tasks.snapshot()
        reads = {"/api/memory", "/api/documents", "/api/document", "/api/history",
                 "/api/sessions", "/api/settings", "/api/extraction-status",
                 "/api/longitudinal", "/api/longitudinal-evidence"}
        if self.tasks.active and path not in reads:
            raise ApiError(409, "Wait for the current local operation to finish.")
        if path in {"/api/turn", "/api/extract", "/api/document-connections", "/api/prepare-voice", "/api/provider-probe"} and body.get("background") is True:
            if self.voice.active:
                raise ApiError(409, "Stop voice before starting another operation.")
            # Validate consent/settings before accepting work. The worker checks
            # again against a fresh local config before any provider request.
            config, db = self.services()
            try:
                if path == "/api/turn":
                    conversation_config(config, body)
                    sid = required_text(body, "id", 100)
                    session = active_session(db, sid)
                    if session is None or session[2] != "text" or session[4] != "active":
                        raise ApiError(409, "Start or resume an active text session.")
                    required_text(body, "message")
                elif path == "/api/prepare-voice":
                    if body.get("confirm") is not True:
                        raise ApiError(403, "Confirm local model downloads.")
                else:
                    require_provider(config, body)
                    if path in {"/api/extract", "/api/document-connections"}:
                        if db.get_document(required_text(body, "id", 100)) is None:
                            raise ApiError(404, "Document not found.")
            finally:
                db.close()
            args = dict(body)
            args.pop("background", None)
            args["_progress"] = self.tasks.progress
            return self.tasks.start(path.removeprefix("/api/"), lambda: self._dispatch(path, args))
        return self._dispatch(path, {key: value for key, value in body.items() if not key.startswith("_")})

    def _dispatch(self, path, body):
        if path == "/api/voice-status":
            return self.voice.snapshot()
        if path == "/api/voice-stop":
            self.voice.stop()
            return self.voice.snapshot()
        if path not in {"/api/sessions", "/api/start", "/api/history", "/api/turn", "/api/end",
                        "/api/settings", "/api/voice-start", "/api/prepare-voice", "/api/settings-save", "/api/provider-probe",
                        "/api/voice-test-start", "/api/audio-devices", "/api/audio-devices-save",
                        "/api/model-setup"} | MEMORY_PATHS:
            raise ApiError(404, "Unknown operation.")
        if self.voice.active and path not in {"/api/memory", "/api/documents", "/api/document",
                                               "/api/history", "/api/sessions", "/api/settings", "/api/extraction-status"}:
            raise ApiError(409, "Stop voice before modifying the workspace.")
        config, db = self.services()
        try:
            if path in MEMORY_PATHS:
                return memory_dispatch(path, body, config, db)
            if path == "/api/audio-devices":
                return {"devices": enumerate_audio_devices(), "input": config.voice.input_device,
                        "output": config.voice.output_device}
            if path == "/api/audio-devices-save":
                from .config import save_voice_devices
                if body.get("confirm") is not True:
                    raise ApiError(403, "Confirm audio device selection.")
                devices = enumerate_audio_devices()
                updates = {}
                for key, capability in (("input", "inputs"), ("output", "outputs")):
                    if key not in body:
                        continue
                    value = body[key]
                    if value is not None and (type(value) is not int or not any(
                            d["id"] == value and d[capability] > 0 for d in devices)):
                        raise ApiError(400, "Selected device does not support this direction.")
                    updates[key + "_device"] = value
                if not updates:
                    raise ApiError(400, "No device changes supplied.")
                save_voice_devices(updates)
                return {"saved": True}
            if path == "/api/voice-test-start":
                if body.get("confirm") is not True:
                    raise ApiError(403, "Confirm temporary local microphone and playback testing.")
                from .commands.sessions import audio_ready_for_session
                if not audio_ready_for_session():
                    raise ApiError(409, "Voice dependencies missing. Run the Windows launcher.")
                self.voice.start("auto", diagnostic=True)
                return self.voice.snapshot()
            if path == "/api/settings-save":
                from .config import save_llm_settings
                provider = required_text(body, "provider", 80)
                model = required_text(body, "model", 160)
                allowed = {"deepseek", "openai", "vio", "textgenhub.chatgpt"} | set(getattr(config.llm, "http_adapters", {}) or {})
                if provider not in allowed or any(ch.isspace() for ch in provider + model):
                    raise ApiError(400, "Unsupported provider or model identifier.")
                if body.get("confirm") is not True:
                    raise ApiError(403, "Confirm provider selection.")
                save_llm_settings(provider=provider, model=model)
                return {"saved": True}
            if path == "/api/provider-probe":
                require_provider(config, body)
                return asyncio.run(probe_provider(config))
            if path == "/api/prepare-voice":
                if body.get("confirm") is not True:
                    raise ApiError(403, "Confirm local model downloads.")
                return asyncio.run(prepare_voice_models(config))
            if path == "/api/model-setup":
                from .model_setup import catalog, prepare
                return catalog(config) if not body else prepare(config, body)
            if path == "/api/settings":
                from .commands.sessions import audio_ready_for_session
                return {"provider": config.llm.provider, "model": config.llm.model,
                        "cloud": config.privacy.cloud_processing_allowed, "safety": config.safety.enabled,
                        "voice_ready": audio_ready_for_session(),
                        "automatic_extraction": bool(getattr(config.extraction, "async_enabled", False)),
                        "provider_ready": provider_readiness(config),
                        "providers": sorted({"deepseek", "openai", "vio", "textgenhub.chatgpt"}
                                            | set(getattr(config.llm, "http_adapters", {}) or {}))}
            if path == "/api/voice-start":
                config = conversation_config(config, body)
                method = required_text(body, "method", 20)
                if method not in METHODS:
                    raise ApiError(400, "Unknown conversation method.")
                from .commands.sessions import audio_ready_for_session
                if not audio_ready_for_session():
                    raise ApiError(409, "Voice dependencies missing. Install psyche with the voice extra.")
                self.voice.start(method, auto_extract=config.extraction.async_enabled)
                return self.voice.snapshot()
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
            config = conversation_config(config, body)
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

    def _discard_rejected_body(self):
        # A close with unread POST data can reset the TCP connection on Windows
        # before the peer receives the rejection. Never decode, log or dispatch
        # unauthorized content. Drain only unambiguous bounded bodies and cap
        # the total time, so a rejected client cannot hold the server open.
        values = self.headers.get_all("Content-Length") or []
        if (self.headers.get("Transfer-Encoding") is not None or len(values) != 1
                or not values[0].isascii() or not values[0].isdigit()):
            return
        try:
            remaining = int(values[0])
        except ValueError:
            return
        if not 0 < remaining <= MAX_BODY:
            return
        deadline = monotonic() + 0.25
        previous_timeout = self.connection.gettimeout()
        try:
            while remaining:
                available_time = deadline - monotonic()
                if available_time <= 0:
                    break
                self.connection.settimeout(available_time)
                chunk = self.rfile.read1(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)
        except OSError:
            # The peer may have disconnected or stalled; the request stays denied.
            pass
        finally:
            self.connection.settimeout(previous_timeout)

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
            self._discard_rejected_body()
            self._json(403, {"error": "Access denied."})
            return
        if self.headers.get_content_type() != "application/json":
            self._discard_rejected_body()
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
        import webbrowser
        webbrowser.open(server.origin)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.app.voice.stop()
            server.app.voice.join()
            server.app.tasks.join()
