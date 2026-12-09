"""Shared browser admission: bounded unattended wait, never recover stale claims."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

WAIT_SECONDS = 20 * 60 * 60
POLL_SECONDS = 5


def claim_browser(path: Path, run_dir: Path, run_id: str) -> None:
    """Acquire one exclusive lease before any provider invocation.

    Only explicitly opted-in unattended hosts may wait for another run.
    Never remove an existing claim, even after timeout or interruption.
    """
    unattended = os.environ.get("PSYCHE_N8N_TEXTGENHUB_UNATTENDED") == "1"
    deadline = time.monotonic() + (WAIT_SECONDS if unattended else 0)
    waited = False
    while True:
        if waited and (time.monotonic() >= deadline
                       or os.environ.get("PSYCHE_N8N_TEXTGENHUB_UNATTENDED") != "1"):
            raise ValueError("browser_lease_wait_timeout_or_revoked")
        if os.environ.get("PSYCHE_N8N_TEXTGENHUB") != "1":
            raise ValueError("textgenhub_host_opt_in_required")
        if run_dir.exists() or run_dir.is_symlink():
            raise ValueError("browser_run_already_exists")
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("invalid_browser_lease_path")
        try:
            file = path.open("x", encoding="utf-8")
        except FileExistsError:
            if not unattended or os.environ.get("PSYCHE_N8N_TEXTGENHUB_UNATTENDED") != "1":
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("browser_lease_wait_timeout") from None
            waited = True
            time.sleep(min(POLL_SECONDS, remaining))
            continue
        with file:
            json.dump({"run_id": run_id}, file)
            file.flush()
            os.fsync(file.fileno())
        # A duplicate may have completed between the directory check and
        # acquisition. Release only this newly acquired, never-used claim.
        if run_dir.exists() or run_dir.is_symlink():
            path.unlink()
            raise ValueError("browser_run_already_exists")
        return
