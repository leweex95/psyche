"""Offline contract tests for explicit browser model selection."""
import pytest

from integrations.n8n.connectors import monitoring_dispatch as dispatch
from integrations.n8n.connectors import monitoring_model_selection as models


@pytest.fixture
def selection_root(tmp_path, monkeypatch):
    monkeypatch.setattr(dispatch, "ROOT", tmp_path)
    monkeypatch.setattr(dispatch, "TICKETS", tmp_path / "tickets")
    return tmp_path


def test_selection_validation():
    selection = {"model": "GPT-6 Luna", "effort": "High"}
    assert models.validate(selection) == selection
    for invalid in [None, {}, {**selection, "effort": "unlimited"},
                    {**selection, "model": "../model"}, {**selection, "model": "  "},
                    {**selection, "extra": True}]:
        with pytest.raises(ValueError):
            models.validate(invalid)


def test_execution_binding_is_exclusive_and_kind_scoped(selection_root):
    selection = {"model": "GPT-6 Luna", "effort": "High"}
    models.bind("42", "safety-live", selection)
    assert models.for_run("n8n-live-safety-42-1760000000000", "safety-live") == selection
    assert models.for_run("n8n-live-safety-43-1760000000000", "safety-live") is None
    with pytest.raises(FileExistsError):
        models.bind("42", "safety-live", selection)
    with pytest.raises(ValueError):
        models.for_run("n8n-eval-conversation-42-1760000000000", "eval-conversation")
    with pytest.raises(ValueError):
        models.for_run("../../bad", "safety-live")


def test_options_require_adapter_and_disallow_fallback(monkeypatch):
    checked = []
    monkeypatch.setattr(models, "require_adapter", lambda: checked.append(True))
    assert models.ask_options(None) == {}
    assert models.ask_options({"model": "GPT-6 Luna", "effort": "Medium"}) == {
        "model": "GPT-6 Luna", "effort": "Medium", "selection_failure": "error"}
    assert checked == [True]


def test_dispatch_binds_authorized_selection_once(selection_root, monkeypatch):
    from integrations.n8n.connectors import monitoring_live_safety as safety
    monkeypatch.setattr(safety, "authorize", lambda: None)
    monkeypatch.setattr(models, "require_adapter", lambda: None)
    selection = {"model": "GPT-6 Luna", "effort": "High"}
    ticket = "a" * 32
    dispatch.issue(ticket, "safety-live", {"scope": "reduced", "model_selection": selection})
    result = dispatch.resolve("safety-live", ticket, "42")
    assert result == {"config": None, "liveAuthorized": True, "verificationScope": "reduced"}
    assert models.for_run("n8n-live-safety-42-1760000000000", "safety-live") == selection
    with pytest.raises(FileExistsError):
        dispatch.resolve("safety-live", ticket, "43")


def test_adapter_requires_explicit_picker_api(monkeypatch):
    import sys
    from types import SimpleNamespace
    monkeypatch.setitem(sys.modules, "textgenhub.webui", SimpleNamespace(chatgpt=SimpleNamespace(ask=lambda prompt: prompt)))
    with pytest.raises(ValueError, match="textgenhub_model_selection_unsupported"):
        models.require_adapter()
    def ask(prompt, *, model=None, effort=None, selection_failure="error"):
        return prompt
    monkeypatch.setitem(sys.modules, "textgenhub.webui", SimpleNamespace(chatgpt=SimpleNamespace(ask=ask)))
    models.require_adapter()
