"""Run-scoped TextGenHub conversations with durable no-replay admission."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from integrations.n8n.connectors.monitoring_browser_lease import browser_gate


def _write_once(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file)
        file.flush()
        import os
        os.fsync(file.fileno())


def require_selection_supported(selection) -> None:
    if isinstance(selection, dict) and any(selection.get(key) is not None for key in ("model", "effort")):
        raise ValueError("persistent_chat_model_selection_unsupported")


def ask(run_dir: Path, request_id: str, prompt: str, *, session: int, **options) -> str:
    """Submit once to this run's conversation. Never retry an uncertain submission.

    Persistent TextGenHub conversations currently have no model-picker arguments.
    Reject explicit selections rather than silently using a different model.
    Chats are retained. Disconnecting or deleting a chat is never required to
    admit the next workflow, and deletion cannot invalidate a returned answer.
    """
    require_selection_supported(options)
    if not isinstance(prompt, str) or not prompt or not isinstance(request_id, str) or not request_id:
        raise ValueError("invalid_conversation_request")
    from textgenhub.webui.chatgpt import Conversation

    run_dir = Path(run_dir)
    directory = run_dir / "textgenhub-conversation"
    if run_dir.is_symlink() or directory.is_symlink():
        raise ValueError("invalid_conversation_directory")
    directory.mkdir(exist_ok=True)
    # Serialize handle creation and submissions across n8n's short-lived workers.
    with browser_gate(directory / "conversation"):
        handle_file = directory / "handle.json"
        if handle_file.is_symlink():
            raise ValueError("invalid_conversation_handle")
        if handle_file.exists():
            record = json.loads(handle_file.read_text(encoding="utf-8"))
            if record.get("session") != session or not isinstance(record.get("handle"), str):
                raise ValueError("conversation_session_changed")
            conversation = Conversation(record["handle"], session=session)
        else:
            conversation = Conversation.create(session=session)
            _write_once(handle_file, {"handle": conversation.handle, "session": session})
        digest = hashlib.sha256(request_id.encode("utf-8")).hexdigest()
        journal = directory / (digest + ".json")
        # A crash after this point must never submit the same request again.
        _write_once(journal, {"request_id": request_id, "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest()})
        submitted = conversation.submit(prompt, request_id)
        if submitted.get("state") not in {"submitted", "generating", "completed"}:
            raise ValueError("conversation_submission_uncertain")
        status = conversation.wait(request_id, timeout=min(float(options.get("timeout") or 180), 7200))
        if status.get("state") != "completed":
            raise ValueError("conversation_completion_uncertain")
        response = conversation.retrieve(request_id)
        if not isinstance(response, str) or not response.strip():
            raise ValueError("conversation_response_unavailable")
        return response
