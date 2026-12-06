"""Storage and explicit provider diagnostics."""
import asyncio
import os
import time
from importlib.util import find_spec

import typer
from pydantic import BaseModel

from ..llm.cloud import ProviderError, provider_for
from ..llm.base import LLMMessage, build_request, request_provider, stream_provider
from .runtime import console, services
from .voice import doctor_voice

def doctor(
    voice: bool = typer.Option(False, "--voice", help="Run local microphone, STT, TTS, playback, and interruption diagnostics."),
    provider_probe: bool = typer.Option(False, "--provider", help="Send synthetic probes to verify live model, streaming, and structured output."),
):
    """Check configuration and encrypted storage; optionally run voice diagnostics."""
    try:
        config, db = services()
        db.close()
        console.print(f"[green]Encrypted database: OK[/green] ({config.data_dir})")
    except Exception as exc:
        console.print(f"[red]Storage check failed:[/red] {exc}")
        raise typer.Exit(1)
    voice_dependencies = all(find_spec(name) for name in ("sounddevice", "webrtcvad", "faster_whisper", "piper"))
    console.print("Local audio/STT/TTS dependencies: " + ("available" if voice_dependencies else "missing (install the optional voice dependencies)"))
    console.print("Live voice: " + ("local speech path ready; model/device acceptance still needs a real run" if voice_dependencies else "not ready; install optional voice dependencies"))
    provider_name = config.llm.provider.casefold()
    env = os.environ
    if provider_name == "deepseek":
        llm_configured = bool(env.get("DEEPSEEK_API_KEY"))
    elif provider_name == "vio":
        llm_configured = all(env.get(name) for name in ("VIO_BASE_URL", "VIO_API_KEY", "VIO_AGENT"))
    elif provider_name.startswith("textgenhub."):
        llm_configured = find_spec("textgenhub") is not None
    else:
        llm_configured = bool(env.get("OPENAI_API_KEY"))
    console.print("LLM configuration: " + ("present (quota/connectivity not checked)" if llm_configured else f"missing required settings for {config.llm.provider}"))
    if voice:
        doctor_voice(config)
    if provider_probe:
        _doctor_provider(config)


def _doctor_provider(config) -> None:
    """Explicit opt-in, synthetic-only capability/connectivity probe."""
    if not config.privacy.cloud_processing_allowed:
        console.print("[yellow]Provider probe skipped: cloud processing is disabled in configuration.[/yellow]")
        raise typer.Exit(1)
    class ProbeResult(BaseModel):
        ok: bool

    try:
        client = provider_for(config.llm)
        messages = [LLMMessage(role="user", content="Synthetic capability check. Reply with only OK.")]
        started = time.perf_counter()
        response = asyncio.run(request_provider(client, build_request(
            client, messages, temperature=0, max_output_tokens=16,
            timeout_seconds=config.llm.request_timeout_seconds,
            prompt_version="provider-diagnostic-v1",
        )))
        generation_ms = round((time.perf_counter() - started) * 1000)
        started = time.perf_counter()
        streamed, streaming_models = asyncio.run(_collect_provider_stream(client, messages, config))
        streaming_ms = round((time.perf_counter() - started) * 1000)
        started = time.perf_counter()
        structured = asyncio.run(request_provider(client, build_request(
            client, [LLMMessage(role="user", content='Return JSON only: {"ok": true}')],
            response_model=ProbeResult, max_output_tokens=16,
            timeout_seconds=config.llm.request_timeout_seconds,
            prompt_version="provider-diagnostic-v1",
        )))
        structured_ms = round((time.perf_counter() - started) * 1000)
    except ProviderError as exc:
        console.print(f"[red]Provider capability probe failed:[/red] {exc}")
        raise typer.Exit(1) from exc
    console.print(f"Model generation: {'OK' if bool((response.text or '').strip()) else 'FAILED'} ({generation_ms} ms).")
    console.print(f"Streaming generation: {'OK' if bool(streamed.strip()) else 'FAILED'} ({streaming_ms} ms).")
    console.print(f"Structured output: {'OK' if structured.structured.ok else 'FAILED'} ({structured_ms} ms).")
    console.print(f"Provider: {getattr(client, 'provider_name', config.llm.provider)}.")
    requested_model = response.requested_model or config.llm.model
    generation_model = response.served_model
    stream_model = ", ".join(sorted(set(streaming_models))) if streaming_models else None
    structured_model = structured.served_model
    reported_models = [generation_model, stream_model, structured_model]
    identity_matches = (
        all(model for model in reported_models)
        and all(model.casefold() == requested_model.casefold() for model in reported_models)
    )
    console.print(f"Requested model: {requested_model}.")
    console.print(f"Served model (generation): {generation_model or 'not reported'}")
    console.print(f"Served model (stream): {stream_model or 'not reported'}")
    console.print(f"Served model (structured): {structured_model or 'not reported'}")
    console.print(
        f"Model identity verification: {'PASS' if identity_matches else 'FAIL'} "
        "(each served model must match the requested model)."
    )
    capabilities = getattr(client, "capabilities", None)
    provider_window = getattr(capabilities, "context_window_tokens", None)
    app_limit = getattr(client, "context_limit_tokens", None)
    console.print(
        "Context window: "
        f"{provider_window if provider_window is not None else 'unknown/not declared'} provider tokens; "
        f"{app_limit if app_limit is not None else 'no separate app hard limit'} app limit."
    )
    console.print(
        f"Request timeout: {getattr(client, 'request_timeout_seconds', config.llm.request_timeout_seconds)} seconds; "
        f"SDK max retries: {getattr(client, 'max_retries', config.llm.max_retries)}."
    )
    console.print("Provider retention is not discoverable through this generic probe.")
    if (
        not (response.text or "").strip()
        or not streamed.strip()
        or not structured.structured.ok
        or not identity_matches
    ):
        raise typer.Exit(1)


async def _collect_provider_stream(client, messages, config) -> tuple[str, list[str]]:
    parts = []
    served_models = []
    request = build_request(
        client, messages, temperature=0,
        max_output_tokens=min(config.llm.max_output_tokens, 16),
        timeout_seconds=config.llm.request_timeout_seconds,
        prompt_version="provider-diagnostic-v1",
    )
    async for event in stream_provider(client, request):
        parts.append(event.delta)
        if event.served_model:
            served_models.append(event.served_model)
    return "".join(parts), served_models
