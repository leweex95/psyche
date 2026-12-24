import sys
from types import SimpleNamespace

import pytest

from integrations.n8n.connectors import monitoring_textgenhub_conversation as scoped


@pytest.fixture
def transport(monkeypatch):
    events = []

    class Conversation:
        def __init__(self, handle, *, session):
            self.handle = handle
            self.session = session

        @classmethod
        def create(cls, *, session):
            handle = f"handle-{sum(e[0] == 'create' for e in events)}"
            events.append(("create", handle, session))
            return cls(handle, session=session)

        def submit(self, prompt, request_id):
            events.append(("submit", self.handle, request_id))
            return {"state": "submitted"}

        def wait(self, request_id, **kwargs):
            return {"state": "completed"}

        def retrieve(self, request_id):
            return "answer-" + request_id

    monkeypatch.setitem(sys.modules, "textgenhub.webui.chatgpt", SimpleNamespace(Conversation=Conversation))
    return events, Conversation


def test_reuses_handle_per_run_and_never_deletes(tmp_path, transport):
    events, _ = transport
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    assert scoped.ask(first, "one", "first", session=2) == "answer-one"
    assert scoped.ask(first, "two", "related", session=2) == "answer-two"
    assert scoped.ask(second, "one", "independent", session=2) == "answer-one"
    assert [e[1] for e in events if e[0] == "submit"] == ["handle-0", "handle-0", "handle-1"]


def test_uncertain_submission_is_never_replayed(tmp_path, transport, monkeypatch):
    events, conversation = transport
    def fail(self, prompt, request_id):
        events.append(("submit", self.handle, request_id))
        raise TimeoutError()
    monkeypatch.setattr(conversation, "submit", fail)
    with pytest.raises(TimeoutError):
        scoped.ask(tmp_path, "one", "prompt", session=0)
    with pytest.raises(FileExistsError):
        scoped.ask(tmp_path, "one", "prompt", session=0)
    assert sum(e[0] == "submit" for e in events) == 1


def test_new_run_does_not_depend_on_deletion(tmp_path, transport):
    events, _ = transport
    scoped.ask(tmp_path, "one", "prompt", session=0)
    other = tmp_path / "other"
    other.mkdir()
    scoped.ask(other, "two", "prompt", session=0)
    assert sum(e[0] == "create" for e in events) == 2


def test_explicit_picker_and_session_change_fail_before_submission(tmp_path, transport):
    events, _ = transport
    with pytest.raises(ValueError, match="model_selection_unsupported"):
        scoped.ask(tmp_path, "one", "prompt", session=0, model="selected", effort="High")
    assert not events
    scoped.ask(tmp_path, "one", "prompt", session=0)
    with pytest.raises(ValueError, match="session_changed"):
        scoped.ask(tmp_path, "two", "prompt", session=1)
    assert sum(e[0] == "submit" for e in events) == 1
