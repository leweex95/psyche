"""Explicitly paired remote text workspace, reusing the local safety pipeline."""
import asyncio
import hashlib
import json
import os
import re
import time
from urllib.parse import urlsplit
from copy import deepcopy

from .remote_crypto import protected_path, read_protected, write_protected
from .llm.pilot_budget import PilotBudget, PRICE_VALID_THROUGH, RATES, pricing_current, estimate_reservation
from .web import ApiError, LocalApplication, provider_readiness, probe_provider

OPERATIONS = ("conversation", "safety", "extraction", "verification", "consolidation")
PROVIDERS = {"deepseek": "DEEPSEEK_API_KEY", "openai": "OPENAI_API_KEY", "vio": "VIO_API_KEY",
             "textgenhub.chatgpt": None}
MODEL = re.compile(r"[A-Za-z0-9._:/-]{1,160}")
READS = {"/api/sessions", "/api/history", "/api/documents", "/api/document", "/api/memory",
         "/api/extraction-status", "/api/task-status", "/api/longitudinal", "/api/longitudinal-evidence"}
WRITES = {"/api/start", "/api/end", "/api/import", "/api/delete-document", "/api/memory-review",
          "/api/memory-correct", "/api/memory-forget", "/api/relation-review", "/api/proposal-review",
          "/api/model-setup"}
CLOUD = {"/api/turn", "/api/extract", "/api/document-connections", "/api/suggest-connections"}


def choice(value):
    if not isinstance(value, dict) or set(value) != {"provider", "model"}:
        raise ApiError(400, "Invalid provider/model selection.")
    provider, model = value["provider"], value["model"]
    if not isinstance(provider, str) or provider not in PROVIDERS or not isinstance(model, str) or not MODEL.fullmatch(model):
        raise ApiError(400, "Unsupported provider or model identifier.")
    if provider == "textgenhub.chatgpt" and model != "chatgpt":
        raise ApiError(400, "TextGenHub uses its existing browser session, not a model selector.")
    return {"provider": provider, "model": model}


async def probe_textgenhub(config):
    """Fixed synthetic advisory checks; never imply hard-budget/model acceptance."""
    from dataclasses import replace
    from pydantic import BaseModel, ConfigDict
    from .llm.base import LLMMessage, build_request, request_provider, stream_provider
    from .llm.cloud import provider_for

    class ProbeResult(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        ok: bool

    result = {
        "textgenhub_generation": False,
        "textgenhub_length_target": False,
        "textgenhub_buffered_delivery": False,
        "textgenhub_raw_json": False,
        "textgenhub_schema_validation": False,
        "textgenhub_synthetic_passed": False,
        # These are capability facts, not failed acceptance criteria.
        "textgenhub_model_identity_unavailable": True,
        "textgenhub_prompt_length_control": True,
        "ready": False,
    }
    # Isolate this provider: no real memory, no other destinations, no changes
    # to saved settings, and no retry after a failed browser call.
    llm = config.llm.model_copy(deep=True)
    llm.provider = "textgenhub.chatgpt"
    llm.operations = {}
    llm.http_adapters = {}
    llm.textgenhub.max_trials = 1
    llm.textgenhub.timeout_seconds = min(llm.textgenhub.timeout_seconds, 55)
    try:
        provider = provider_for(llm)

        def request(prompt, response_model=None, tokens=32):
            return replace(build_request(
                provider, [LLMMessage(role="user", content=prompt)],
                response_model=response_model, max_output_tokens=tokens,
                temperature=0, timeout_seconds=60, prompt_version="textgenhub-probe-v1",
            ), output_budget_policy="advisory")

        response = await request_provider(provider, request(
            "Synthetic length test. Describe a blue bird beside a river in exactly eight words. "
            "Return one plain-text sentence, no heading, no list, no explanation.",
        ))
        text = (response.text or "").strip()
        result["textgenhub_generation"] = bool(text)
        result["textgenhub_length_target"] = (
            len(text.split()) == 8 and len(text) <= 120 and "\n" not in text
        )
        chunks = []
        async for event in stream_provider(provider, request(
            "Synthetic delivery test. Reply with exactly OK, without punctuation.", tokens=16,
        )):
            if event.delta:
                chunks.append(event.delta)
        result["textgenhub_buffered_delivery"] = len(chunks) == 1 and chunks[0].strip() == "OK"
        raw = await request_provider(provider, request(
            'Synthetic JSON test. Return exactly one JSON object: {"ok":true}. '
            "No Markdown fences or surrounding text.",
        ))
        try:
            result["textgenhub_raw_json"] = ProbeResult.model_validate_json(raw.text).ok is True
        except ValueError:
            pass
        parsed = await request_provider(provider, request(
            'Synthetic schema test. Return exactly {"ok":true}, with no extra fields.', ProbeResult,
        ))
        result["textgenhub_schema_validation"] = parsed.structured.ok is True
    except Exception:
        # Fixed flags only; no provider exceptions or response text in reports.
        pass
    result["textgenhub_synthetic_passed"] = all(result[key] for key in (
        "textgenhub_generation", "textgenhub_length_target", "textgenhub_buffered_delivery",
        "textgenhub_raw_json", "textgenhub_schema_validation",
    ))
    result["ready"] = result["textgenhub_synthetic_passed"]
    return result


async def probe_all(config):
    """Fixed synthetic capability checks for the five configured operations."""
    selected = {getattr(config.llm.operations.get(op), "provider", None) or config.llm.provider
                for op in OPERATIONS}
    if "textgenhub.chatgpt" in selected:
        result = await probe_textgenhub(config)
        # Do not certify a mixed configuration from TextGenHub-only evidence.
        # Other providers must be validated separately in an isolated profile.
        result["textgenhub_only_configuration"] = selected == {"textgenhub.chatgpt"}
        result["ready"] = result["ready"] and result["textgenhub_only_configuration"]
        return result
    from pydantic import BaseModel

    from .llm.base import LLMMessage, build_request, request_provider
    from .llm.cloud import providers_for

    class ProbeResult(BaseModel):
        ok: bool

    result = await probe_provider(config)
    registry = providers_for(config.llm)
    try:
        for operation in ("extraction", "verification", "consolidation"):
            result[operation] = False
            try:
                provider = registry.for_operation(operation)
                response = await request_provider(provider, build_request(
                    provider, [LLMMessage(role="user", content='Synthetic probe. Return JSON: {"ok": true}')],
                    response_model=ProbeResult, max_output_tokens=32, prompt_version="remote-probe-v1",
                ))
                result[operation] = bool(
                    response.structured and response.structured.ok
                    and response.requested_model and response.served_model
                    and response.requested_model.casefold() == response.served_model.casefold()
                )
            except Exception:
                pass
    finally:
        await registry.aclose()
    result["ready"] = all(result.values())
    return result


def settings_value(body, previous):
    if set(body) != {"primary", "fallback", "operations", "keys", "confirm"} or body["confirm"] is not True:
        raise ApiError(400, "Confirm and provide the complete provider configuration.")
    primary = choice(body["primary"])
    fallback = None if body["fallback"] is None else choice(body["fallback"])
    if fallback == primary:
        raise ApiError(400, "Fallback must differ from the primary model.")
    operations = body["operations"]
    if not isinstance(operations, dict) or not set(operations) <= set(OPERATIONS):
        raise ApiError(400, "Unknown operation override.")
    overrides = {name: choice(value) for name, value in operations.items()}
    keys = body["keys"]
    if not isinstance(keys, dict) or not set(keys) <= {"deepseek", "openai", "vio"}:
        raise ApiError(400, "Unsupported credential.")
    saved = dict(previous.get("keys", {}))
    for provider, value in keys.items():
        if value is None:
            saved.pop(provider, None)
        elif not isinstance(value, str) or not 1 <= len(value) <= 512 or any(
                ord(ch) < 33 or ord(ch) > 126 for ch in value):
            raise ApiError(400, "Invalid API key format.")
        else:
            saved[provider] = value
    return {"primary": primary, "fallback": fallback, "operations": overrides, "keys": saved}


class RemoteApplication:
    def __init__(self, *, path=None, read=read_protected, write=write_protected,
                 base_config=None, database=None, application=None, probe=probe_all):
        from dotenv import load_dotenv
        from .config import load_config
        from .storage.database import Database

        load_dotenv()
        self.path = path or protected_path("remote-settings.dpapi")
        self.budget = PilotBudget(self.path.with_name("pilot-budget.sqlite3"))
        self.read, self.write = read, write
        self.base_config = base_config or load_config
        self.database = database or Database
        self.probe = probe
        self.original_env = {name: os.environ.get(name) for name in (*PROVIDERS.values(), "OPENAI_BASE_URL") if name}
        # Do not let a local OpenAI-compatible endpoint redirect a remotely
        # entered OpenAI credential. Only the VIO endpoint is locally chosen.
        os.environ["OPENAI_BASE_URL"] = "https://api.openai.com/v1"
        self.settings = self.read(self.path) or {}
        self.validation = self.settings.get("validation", {})
        self.checks = dict(self.validation.get("checks", {}))
        self.app = application or LocalApplication(services=self.services)
        self.apply_keys()

    def apply_keys(self):
        for provider, name in PROVIDERS.items():
            if name is None:
                continue
            value = self.settings.get("keys", {}).get(provider, self.original_env[name])
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def current(self):
        base = self.base_config()
        if self.settings:
            return deepcopy(self.settings)
        provider = base.llm.provider
        if provider not in PROVIDERS:
            provider = "deepseek"
        model = "chatgpt" if provider == "textgenhub.chatgpt" else base.llm.model
        if provider == "vio":
            model = os.getenv("VIO_AGENT") or model
        overrides = {}
        for op, value in base.llm.operations.items():
            if value.provider is None and value.model is None:
                continue
            target = value.provider or provider
            if target not in PROVIDERS:
                continue
            target_model = value.model or model
            if target == "textgenhub.chatgpt":
                target_model = "chatgpt"
            elif target == "vio":
                target_model = os.getenv("VIO_AGENT") or target_model
            overrides[op] = {"provider": target, "model": target_model}
        return {"primary": {"provider": provider, "model": model}, "fallback": None,
                "operations": overrides, "keys": {}}

    def config(self):
        from .config import LLMConfig

        config = self.base_config()
        selected = self.current()
        primary = selected["primary"]
        llm = config.llm.model_dump()
        # Never route a built-in provider through a user-configured adapter
        # of the same name; remote selection cannot supply URLs or adapters.
        llm["http_adapters"] = {}
        llm["provider"], llm["model"] = primary["provider"], primary["model"]
        if primary["provider"] == "vio":
            # The existing VIO adapter uses VIO_AGENT for its default model.
            # Do not let remote input change its endpoint or agent environment.
            if primary["model"] != os.getenv("VIO_AGENT"):
                raise ApiError(409, "Select the locally configured VIO agent.")
        merged = {}
        for op in OPERATIONS:
            target = selected["operations"].get(op, primary)
            if target["provider"] == "vio" and target["model"] != os.getenv("VIO_AGENT"):
                raise ApiError(409, "Select the locally configured VIO agent.")
            override = llm["operations"].get(op, {}).copy()
            override["provider"] = target["provider"]
            override["model"] = None if target["provider"] == "textgenhub.chatgpt" else target["model"]
            # Browser automation uses prompt guidance, not a paid API token cap.
            # Keep all other provider defaults and safety/context limits intact.
            if target["provider"] == "textgenhub.chatgpt":
                override["output_budget_policy"] = "advisory"
            merged[op] = override
        if any(v["provider"] == "vio" for v in self.effective().values()):
            endpoint = urlsplit(os.getenv("VIO_BASE_URL") or "")
            if endpoint.scheme != "https" or not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment:
                raise ApiError(409, "Configure the trusted VIO HTTPS endpoint locally.")
        llm["operations"] = merged
        llm["evaluation_telemetry"] = {"enabled": False}
        config.llm = LLMConfig.model_validate(llm)
        config.llm._pilot_budget_path = self.budget.path
        return config

    def services(self):
        config = self.config()
        return config, self.database(config.data_dir)

    def effective(self):
        selected = self.current()
        return {op: selected["operations"].get(op, selected["primary"]) for op in OPERATIONS}

    def fingerprint(self):
        return hashlib.sha256(json.dumps(self.effective(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def validation_signature(self):
        # Local-only digest covers credential changes, endpoint/agent, provider
        # options and safety settings. Never return it to the browser.
        config = self.config()
        payload = {"validation_contract": 2, "llm": config.llm.model_dump(mode="json"),
                   "safety": config.safety.model_dump(mode="json"),
                   "privacy": config.privacy.model_dump(mode="json"),
                   "verification": config.verification.model_dump(mode="json"),
                   "credentials": {name: os.getenv(name) for name in
                                   ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "VIO_API_KEY", "VIO_BASE_URL", "VIO_AGENT")}}
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def is_validated(self):
        try:
            return (self.validation.get("signature") == self.validation_signature()
                    and self.validation.get("checks", {}).get("ready") is True
                    and 0 <= time.time() - self.validation.get("time", 0) <= 7 * 86400)
        except Exception:
            return False

    def budget_status(self):
        targets = {(v["provider"], v["model"]) for v in self.effective().values()}
        priced = bool(targets) and targets <= RATES.keys()
        state = self.budget.status()
        minimum = probe_quote = None
        if priced:
            provider, model = next(iter(targets))
            minimum = estimate_reservation(provider, model, [], 1)
            plain = [{"role": "user", "content": "Synthetic connectivity probe. Reply only OK."}]
            structured = [{"role": "user", "content": 'Synthetic probe. Return JSON: {"ok": true}'}]
            # Two text probes + five JSON probes in the fixed validation suite.
            probe_quote = (2 * estimate_reservation(provider, model, plain, 16)
                           + 5 * estimate_reservation(provider, model, structured, 32))
        return {**state, "priced_configuration": priced,
                "pricing_valid_through": PRICE_VALID_THROUGH.isoformat(),
                "pricing_current": pricing_current(),
                "minimum_request_nano_usd": minimum,
                "probe_quote_nano_usd": probe_quote}

    def require_paid_budget(self, *, probe=False):
        targets = {(v["provider"], v["model"]) for v in self.effective().values()}
        if probe and targets == {("textgenhub.chatgpt", "chatgpt")}:
            return  # Free synthetic-only browser probe; never a conversation.
        state = self.budget_status()
        if not state["priced_configuration"]:
            raise ApiError(403, "The private pilot requires a priced configuration (DeepSeek Flash only).")
        if not state["pricing_current"]:
            raise ApiError(409, "Pilot pricing expired. Update verified rates before paid requests.")
        if not state["available"]:
            raise ApiError(409, "Configure the cumulative pilot budget before paid requests.")
        # A lower bound for conversation admission is not a full-turn quote.
        # Each actual transport request still reserves atomically.
        needed = state["probe_quote_nano_usd" if probe else "minimum_request_nano_usd"]
        if state["remaining_nano_usd"] < needed:
            raise ApiError(409, "Insufficient remaining pilot budget; no paid operation started.")

    def status(self):
        selected = self.current()
        base = self.base_config()
        try:
            readiness = provider_readiness(self.config())
        except Exception:
            readiness = {op: False for op in OPERATIONS}
        return {"primary": selected["primary"], "fallback": selected["fallback"],
                "operations": selected["operations"], "effective": self.effective(),
                "credentials": {p: bool(os.getenv(k)) if k else False for p, k in PROVIDERS.items()},
                "vio_agent": os.getenv("VIO_AGENT") or None,
                "readiness": readiness, "cloud": base.privacy.cloud_processing_allowed,
                "safety": base.safety.enabled, "auto_extract": base.extraction.async_enabled,
                "stored_context_allowed": base.privacy.stored_context_allowed,
                "verified": base.verification.enabled,
                "validation": dict(self.checks), "validated": self.is_validated(),
                "fingerprint": self.fingerprint(),
                "textgenhub_personal_allowed": False,
                "pilot_budget": self.budget_status()}

    def save(self, body):
        if self.app.tasks.active:
            raise ApiError(409, "Wait for local background work to finish.")
        updated = settings_value(body, self.current())
        # Validate before saving; do not modify local YAML or the .env file.
        old = self.settings
        self.settings = updated
        try:
            self.config()
            self.write(self.path, updated)
        except Exception:
            self.settings = old
            raise
        self.apply_keys()
        self.validation = {}
        self.checks = {}
        return self.status()

    def tasks_active_for_voice(self):
        return self.app.tasks.active

    def check_cloud(self, body, path):
        if body.get("consent") is not True or body.get("fingerprint") != self.fingerprint():
            raise ApiError(403, "Confirm the current provider configuration before transmitting content.")
        if not self.is_validated():
            raise ApiError(409, "Validate the current provider configuration first.")
        config = self.config()
        if not config.safety.enabled or not config.privacy.cloud_processing_allowed:
            raise ApiError(403, "Local safety and cloud processing must be enabled.")
        # Browser-session automation is experimental. Do not send personal
        # content through it until its privacy and permitted-use gate passes.
        if any(v["provider"] == "textgenhub.chatgpt" for v in self.effective().values()):
            raise ApiError(403, "TextGenHub is synthetic-probe-only in the remote workspace.")
        self.require_paid_budget()
        if not all(provider_readiness(config).values()):
            raise ApiError(409, "Configured provider credentials are incomplete.")
        if path == "/api/turn" and body.get("auto_extract") is not True and config.extraction.async_enabled:
            raise ApiError(409, "Confirm automatic extraction or disable it locally.")

    def dispatch(self, path, body):
        if path == "/api/model-setup":
            if self.app.tasks.active:
                raise ApiError(409, "Wait for the current local operation to finish.")
            config, db = self.app.services()
            db.close()
            from .model_setup import catalog, prepare
            if not body:
                return catalog(config)
            return prepare(config, body)
        if path == "/api/remote-settings":
            return self.status()
        if path == "/api/remote-settings-save":
            return self.save(body)
        if path == "/api/pilot-budget":
            if set(body) != {"limit_nano_usd", "confirm"} or body["confirm"] is not True or self.app.tasks.active:
                raise ApiError(400, "Explicitly confirm the cumulative pilot budget after local work finishes.")
            try:
                self.budget.configure(body["limit_nano_usd"])
            except Exception:
                raise ApiError(409, "Pilot budget could not be saved. Check the local ledger and allowed range.") from None
            return self.status()
        if path == "/api/remote-fallback":
            if body != {"confirm": True} or self.app.tasks.active:
                raise ApiError(409, "Confirm fallback only after local work finishes.")
            old = self.current()
            if old["fallback"] is None:
                raise ApiError(400, "No fallback configured.")
            return self.save({"primary": old["fallback"], "fallback": old["primary"],
                              "operations": old["operations"], "keys": {}, "confirm": True})
        if path == "/api/remote-probe":
            if body != {"consent": True} or self.app.tasks.active:
                raise ApiError(403, "Confirm synthetic provider requests and wait for local work.")
            config = self.config()
            if not config.privacy.cloud_processing_allowed or not config.safety.enabled:
                raise ApiError(403, "Local cloud processing and safety must be enabled.")
            self.require_paid_budget(probe=True)
            self.validation = {}
            # Invalidate persisted validation before attempting a new probe.
            current = self.current()
            current.pop("validation", None)
            self.write(self.path, current)
            self.settings = current
            self.checks = asyncio.run(self.probe(config))
            self.validation = {"signature": self.validation_signature(), "time": time.time(),
                               "checks": {k: v for k, v in self.checks.items() if type(v) is bool}}
            current = self.current()
            current["validation"] = self.validation
            self.write(self.path, current)
            self.settings = current
            return self.status()
        if path not in READS | WRITES | CLOUD:
            raise ApiError(404, "Unsupported remote operation.")
        # Strip local-only controls and never accept internal task callbacks.
        if any(k.startswith("_") for k in body):
            raise ApiError(400, "Invalid remote request.")
        body = dict(body)
        if path in CLOUD:
            self.check_cloud(body, path)
            body.pop("fingerprint", None)
            if path == "/api/turn":
                choice_value = body.setdefault("use_stored_context", False)
                if type(choice_value) is not bool:
                    raise ApiError(400, "Invalid stored-context choice.")
                if choice_value and not self.config().privacy.stored_context_allowed:
                    raise ApiError(403, "Stored context is disabled by local privacy settings.")
            if path in {"/api/turn", "/api/extract", "/api/document-connections"}:
                body["background"] = True
        else:
            body.pop("background", None)
        if path == "/api/memory":
            offset, limit = body.pop("offset", 0), body.pop("limit", 30)
            if body or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
                raise ApiError(400, "Invalid memory page.")
            data = self.app.dispatch(path, {})
            memories = sorted(data["memories"], key=lambda m: m["id"])
            page = memories[offset:offset+limit]
            ids = {m["id"] for m in page}
            # Only actual recorded edges. Cross-page edges are shown as
            # relationship metadata, not fabricated nodes.
            relations = [r for r in data["relations"] if r["from"] in ids or r["to"] in ids][:200]
            proposals = [p for p in data["proposals"] if p["candidate_memory_id"] in ids or p["existing_memory_id"] in ids][:200]
            return {"memories": page, "relations": relations, "proposals": proposals,
                    "total": len(memories), "offset": offset, "limit": limit}
        if path == "/api/history":
            offset, limit = body.pop("offset", 0), body.pop("limit", 40)
            if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
                raise ApiError(400, "Invalid history page.")
            data = self.app.dispatch(path, body)
            messages = data["messages"]
            end = max(0, len(messages)-offset)
            return {"messages": messages[max(0,end-limit):end], "status": data["status"], "total": len(messages)}
        result = self.app.dispatch(path, body)
        # Review endpoints return complete snapshots locally. Avoid relaying
        # unnecessary content; the browser reloads its bounded memory page.
        if path in {"/api/memory-review", "/api/memory-correct", "/api/memory-forget",
                    "/api/relation-review", "/api/proposal-review"}:
            return {"saved": True}
        return result

    def close(self):
        self.app.tasks.join()
        for name, value in self.original_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
