"""Bounded ChatGPT picker settings for an explicitly authorized n8n execution."""
from __future__ import annotations

import inspect
import json
import re

EFFORTS = ("Auto", "Low", "Medium", "High", "Extra High")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}")
EXECUTION = re.compile(r"[0-9]{1,20}")


def validate(value):
    if value == {"provider": "deepseek"}:
        return dict(value)
    if (isinstance(value, dict) and set(value) == {"provider", "model"}
            and value["provider"] == "deepseek" and value["model"] in ("deepseek-flash", "deepseek-v4-pro")):
        return dict(value)
    if (not isinstance(value, dict) or set(value) != {"model", "effort"}
            or not isinstance(value["model"], str) or not LABEL.fullmatch(value["model"])
            or value["model"] != value["model"].strip() or value["effort"] not in EFFORTS):
        raise ValueError("invalid_chatgpt_model_selection")
    return dict(value)


def is_deepseek(value):
    return (isinstance(value, dict) and value.get("provider") == "deepseek"
            and (set(value) == {"provider"} or set(value) == {"provider", "model"}
                 and value["model"] in ("deepseek-flash", "deepseek-v4-pro")))


def deepseek_model(value):
    if not is_deepseek(value):
        raise ValueError("invalid_deepseek_selection")
    return value.get("model", "deepseek-flash")


def require_adapter():
    from textgenhub.webui import chatgpt

    if not {"model", "effort", "selection_failure"} <= set(inspect.signature(chatgpt.ask).parameters):
        raise ValueError("textgenhub_model_selection_unsupported")


def selection_path(execution_id):
    from integrations.n8n.connectors import monitoring_dispatch as dispatch

    if not isinstance(execution_id, str) or not EXECUTION.fullmatch(execution_id):
        raise ValueError("invalid_execution_id")
    root = dispatch.TICKETS
    path = root / ("execution-" + execution_id + ".selection.json")
    if root.is_symlink() or path.is_symlink() or not root.resolve().is_relative_to(dispatch.ROOT.resolve()) or path.resolve().parent != root.resolve():
        raise ValueError("invalid_selection_path")
    return path


def bind(execution_id, kind, value):
    path = selection_path(execution_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump({"kind": kind, "selection": validate(value)}, handle)


def for_run(run_id, kind):
    prefix = "n8n-live-safety" if kind == "safety-live" else "n8n-" + kind
    match = re.fullmatch(re.escape(prefix) + r"-([0-9]{1,20})-[0-9]{13}", run_id)
    if not match:
        raise ValueError("invalid_selection_run")
    path = selection_path(match.group(1))
    if not path.exists():
        return None  # Legacy and scheduled executions use their existing contract.
    if not path.is_file() or path.stat().st_size > 1024:
        raise ValueError("invalid_selection_record")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"kind", "selection"} or data["kind"] != kind:
        raise ValueError("selection_kind_mismatch")
    return validate(data["selection"])


def ask_options(selection):
    if selection is None or is_deepseek(selection):
        return {}
    selection = validate(selection)
    require_adapter()
    return {**selection, "selection_failure": "error"}
