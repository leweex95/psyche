import asyncio

import pytest

from psyche.memory.extraction_worker import AsyncExtractionWorker


class WorkerDB:
    def __init__(self, jobs):
        self.jobs = {job["id"]: dict(job) for job in jobs}
        self.cancelled = []
        self.failures = []

    def list_extraction_jobs(self, status=None):
        return [dict(job) for job in self.jobs.values() if status is None or job["status"] == status]

    def get_extraction_job(self, job_id):
        job = self.jobs.get(job_id)
        return dict(job) if job is not None else None

    def cancel_extraction_jobs_for_source(self, source_id, source_types):
        self.cancelled.append((source_id, source_types))
        for job in self.jobs.values():
            if job["source_id"] == source_id and job["source_type"] in source_types:
                job["status"] = "cancelled"

    def mark_extraction_job_failed(self, job_id, error, permanent=False):
        self.failures.append((job_id, error, permanent))
        self.jobs[job_id]["status"] = "permanent_failed" if permanent else "failed"
        self.jobs[job_id]["last_error"] = error


class WorkerExtractor:
    def __init__(self, db, *, gate=None, fail=False):
        self.db = db
        self.gate = gate
        self.fail = fail
        self.recover_calls = 0
        self.calls = []
        self.active = 0
        self.max_active = 0

    def recover_abandoned(self):
        self.recover_calls += 1
        for job in self.db.jobs.values():
            if job["status"] == "running":
                job["status"] = "pending"

    def source_exists(self, job):
        return job.get("source_exists", True)

    async def process_job(self, job_id, *, cloud_processing_allowed=True, recover_abandoned=True):
        assert cloud_processing_allowed is True
        assert recover_abandoned is False
        self.calls.append(job_id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.gate is not None:
                await asyncio.wait_for(self.gate.wait(), timeout=15)
            if self.fail:
                raise RuntimeError("secret provider payload")
            self.db.jobs[job_id]["status"] = "completed"
        finally:
            self.active -= 1


def _job(job_id, status="pending", source_type="session_message", **extra):
    return {
        "id": job_id, "source_type": source_type, "source_id": f"message-{job_id}",
        "status": status, **extra,
    }


@pytest.mark.asyncio
async def test_worker_bounds_concurrency_and_deduplicates_submissions():
    gate = asyncio.Event()
    db = WorkerDB([_job("1"), _job("2"), _job("3")])
    extractor = WorkerExtractor(db, gate=gate)
    worker = AsyncExtractionWorker(extractor, max_concurrent_jobs=2)

    worker.start()
    worker.submit("1")
    for _ in range(20):
        if len(extractor.calls) == 2:
            break
        await asyncio.sleep(0)

    assert len(extractor.calls) == 2
    assert worker.active_jobs == 2
    assert extractor.max_active == 2

    gate.set()
    await asyncio.wait_for(worker.close(), timeout=15)

    assert sorted(extractor.calls) == ["1", "2", "3"]
    assert all(job["status"] == "completed" for job in db.jobs.values())


@pytest.mark.asyncio
async def test_worker_resumes_abandoned_and_failed_session_jobs_only():
    db = WorkerDB([
        _job("running", "running"),
        _job("failed", "failed"),
        _job("document", source_type="imported_document"),
        _job("cancelled", "cancelled"),
    ])
    extractor = WorkerExtractor(db)
    worker = AsyncExtractionWorker(extractor)

    worker.start()
    await asyncio.wait_for(worker.close(), timeout=15)

    assert extractor.recover_calls == 1
    assert sorted(extractor.calls) == ["failed", "running"]
    assert db.jobs["document"]["status"] == "pending"
    assert db.jobs["cancelled"]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_worker_privacy_gate_leaves_jobs_pending_without_provider_use():
    db = WorkerDB([_job("1")])
    extractor = WorkerExtractor(db)
    worker = AsyncExtractionWorker(extractor, cloud_processing_allowed=lambda: False)

    worker.start()
    await asyncio.wait_for(worker.close(), timeout=15)

    assert extractor.calls == []
    assert db.jobs["1"]["status"] == "pending"


@pytest.mark.asyncio
async def test_worker_leaves_job_pending_if_privacy_is_revoked_before_execution():
    class PrivacyRevokedExtractor(WorkerExtractor):
        async def process_job(self, job_id, *, cloud_processing_allowed=True, recover_abandoned=True):
            raise PermissionError("cloud processing is disabled")

    db = WorkerDB([_job("1")])
    worker = AsyncExtractionWorker(PrivacyRevokedExtractor(db))

    worker.start()
    await asyncio.wait_for(worker.close(), timeout=15)

    assert db.jobs["1"]["status"] == "pending"
    assert db.failures == []


@pytest.mark.asyncio
async def test_worker_persists_safe_failure_type_without_provider_payload():
    db = WorkerDB([_job("1")])
    extractor = WorkerExtractor(db, fail=True)
    worker = AsyncExtractionWorker(extractor)

    worker.start()
    await asyncio.wait_for(worker.close(), timeout=15)

    assert db.failures == [("1", "RuntimeError", False)]
    assert "secret provider payload" not in db.jobs["1"]["last_error"]


@pytest.mark.asyncio
async def test_worker_cancels_jobs_when_source_was_deleted_before_start():
    db = WorkerDB([_job("1", source_exists=False)])
    extractor = WorkerExtractor(db)
    worker = AsyncExtractionWorker(extractor)

    worker.start()
    await asyncio.wait_for(worker.close(), timeout=15)

    assert extractor.calls == []
    assert db.cancelled == [("message-1", {"session_message"})]
    assert db.jobs["1"]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_overlapping_worker_startup_for_one_database_path_is_rejected(tmp_path):
    database_path = tmp_path / "psyche.db"
    first_db = WorkerDB([])
    second_db = WorkerDB([])
    # Distinct database handles for the same path must share one in-process owner.
    first_db.path = database_path
    second_db.path = database_path.resolve()
    first = AsyncExtractionWorker(WorkerExtractor(first_db))
    second = AsyncExtractionWorker(WorkerExtractor(second_db))

    first.start()
    with pytest.raises(RuntimeError, match="only one extraction worker"):
        second.start()
    await asyncio.wait_for(first.close(), timeout=15)

    # Ownership is released cleanly so a replacement worker can recover on restart.
    second.start()
    await asyncio.wait_for(second.close(), timeout=15)


@pytest.mark.asyncio
async def test_worker_holds_os_ownership_and_releases_after_close(tmp_path):
    from psyche.memory.extraction_ownership import ExtractionOwnership
    db = WorkerDB([])
    db.path = tmp_path / "psyche.db"
    worker = AsyncExtractionWorker(WorkerExtractor(db))
    competitor = ExtractionOwnership(db)
    worker.start()
    try:
        with pytest.raises(RuntimeError, match="already owned or lock unavailable"):
            with competitor.hold():
                pytest.fail("A second owner acquired the active extraction lock")
    finally:
        await asyncio.wait_for(worker.close(), timeout=15)
    with competitor.hold():
        pass
    with pytest.raises(RuntimeError, match="not active"):
        worker.submit("late")


def test_extraction_ownership_blocks_separate_process_and_recovers_on_exit(tmp_path):
    import subprocess
    import sys
    from types import SimpleNamespace
    from psyche.memory.extraction_ownership import ExtractionOwnership

    path = tmp_path / "psyche.db"
    owner = ExtractionOwnership(SimpleNamespace(path=path))
    script = (
        "import sys; from types import SimpleNamespace; "
        "from psyche.memory.extraction_ownership import ExtractionOwnership\n"
        "with ExtractionOwnership(SimpleNamespace(path=sys.argv[1])).hold():\n"
        "    print('acquired', flush=True)\n"
        "    sys.stdin.read()\n"
    )
    command = [sys.executable, "-c", script, str(path)]
    with owner.hold():
        with owner.hold():
            result = subprocess.run(command, input="", text=True, capture_output=True, timeout=15)
            assert result.returncode != 0
            assert "already owned or lock unavailable" in result.stderr
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        # A separate process acquires the same sidecar, then exits without an
        # application-level release. The OS must release the advisory lock.
        assert process.stdout.readline().strip() == "acquired"
        with pytest.raises(RuntimeError, match="already owned or lock unavailable"):
            with owner.hold():
                pytest.fail("Acquired a foreign process's lock")
    finally:
        process.kill()
        process.communicate(timeout=15)
    with owner.hold():
        pass
    assert path.with_name("psyche.db.extraction.lock").exists()
