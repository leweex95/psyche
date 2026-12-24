from integrations.n8n.connectors import provider_benchmark as benchmark


def test_checkpoint_retries_only_local_replace(tmp_path, monkeypatch):
    replace = benchmark.os.replace
    calls = []
    def transient(source, destination):
        calls.append(destination)
        if len(calls) == 1:
            raise PermissionError("temporary sharing violation")
        return replace(source, destination)
    monkeypatch.setattr(benchmark.os, "replace", transient)
    monkeypatch.setattr(benchmark.time, "sleep", lambda _: None)
    destination = tmp_path / "checkpoint.json"
    benchmark.atomic_json(destination, {"status": "completed"}, durable=True)
    assert destination.is_file()
    assert len(calls) == 2
