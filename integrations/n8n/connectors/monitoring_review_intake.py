"""Discover complete original-development synthetic results on the local host.

Only the frozen 4V.R producer contract is admitted. No held-out artifacts,
arbitrary paths, new extraction, or external judge dispatch are authorized here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from evals import independent_memory_review as review
from evals.essay_annotation import read_encrypted_json
from integrations.n8n.connectors import monitoring_historical_review as historical

REVIEWED = "reviewed-original"
RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z")
MAX_DISCOVERY = 32


def root():
    appdata = Path(os.environ["LOCALAPPDATA"])
    review.require(appdata.is_absolute(), "local evaluation workspace unavailable")
    path = appdata.resolve() / "PsycheEval" / "4vr" / "runs"
    review.require(path.resolve() == path, "evaluation workspace must not redirect")
    return path


def artifact(run, filename):
    review.require(isinstance(run, str) and RUN_ID.fullmatch(run), "invalid evaluation run identity")
    review.require(filename in {"run_manifest.json", "original_revised_result.json"}, "unsupported artifact")
    directory = root() / run
    path = directory / filename
    review.require(directory.resolve() == directory and path.resolve() == path
                   and not path.is_symlink() and path.is_file()
                   and path.stat().st_size <= 16_000_000, "local synthetic artifact unavailable")
    return read_encrypted_json(path)


def load_packet(run):
    if run == REVIEWED:
        return historical.load_local_packet()
    manifest = artifact(run, "run_manifest.json")
    dataset, dataset_hash = review.frozen_dataset(historical.PHASE)
    frozen_path = review.ROOT / "evals/datasets_4vr_manifest.json"
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
    preflight = manifest["preflight"]
    phase = manifest["phases"][historical.PHASE]
    review.require(manifest["schema_version"] == preflight["schema_version"] == "4vr-run-v1"
                   and preflight["artifacts"]["manifest_sha256"] == hashlib.sha256(frozen_path.read_bytes()).hexdigest()
                   and preflight["artifacts"]["original_dataset_sha256"] == dataset_hash
                   and preflight["production"]["prompt_sha256"]["extraction-v8.2"] == frozen["prompt_revised"]["sha256"]
                   and preflight["production"]["schema_version"] == frozen["prompt_revised"]["schema_version"],
                   "unapproved producer contract")
    review.require(all(manifest.get(key) is True for key in
                       ("no_essay_processing", "no_personal_database_access", "no_automatic_approval",
                        "no_additional_llm_verifier", "independent_human_review_required"))
                   and all(preflight["privacy"].get(key) is True for key in
                           ("no_essay_processing", "no_personal_database_access", "no_automatic_approval",
                            "no_additional_llm_verifier")),
                   "untrusted synthetic provenance")
    review.require(phase["status"] == "completed" and phase["prompt_version"] == "extraction-v8.2"
                   and phase["case_count"] == phase["expected_case_count"] == len(dataset["cases"]) == 60
                   and phase["approved_count"] == phase["critical_defect_count"] == 0
                   and phase["stop_reason"] is None,
                   "incomplete or unsafe original result")
    value = artifact(run, "original_revised_result.json")
    review.require(value["phase"] == historical.PHASE and value.get("stop_reason") is None,
                   "unexpected phase result")
    packet = review.prepare_packet(dataset, value, dataset_hash)
    review.require(sum(len(c["candidates"]) for c in packet["cases"]) == phase["candidate_count"],
                   "producer candidate count mismatch")
    return packet


def metadata(run, packet):
    return {"run": run, "packet_sha256": packet["packet_sha256"], "phase": packet["phase"],
            "case_count": len(packet["cases"]),
            "candidate_count": sum(len(c["candidates"]) for c in packet["cases"]),
            "prompt_version": packet["prompt_version"],
            "known_reviewed_packet": run == REVIEWED,
            "external_judge_authorized": False, "current_production_acceptance": False}


def catalog():
    """Only numeric metadata/hashes leave this local intake endpoint."""
    rows = []
    rejected = 0
    limited = False
    try:
        rows.append(metadata(REVIEWED, load_packet(REVIEWED)))
    except Exception:
        rejected += 1
    try:
        directory = root()
        names = sorted((p.name for p in directory.iterdir() if RUN_ID.fullmatch(p.name)), reverse=True) if directory.is_dir() else []
        limited = len(names) > MAX_DISCOVERY
        hashes = {row["packet_sha256"] for row in rows}
        for name in names[:MAX_DISCOVERY]:
            try:
                packet = load_packet(name)
                if packet["packet_sha256"] not in hashes:
                    rows.append(metadata(name, packet))
                    hashes.add(packet["packet_sha256"])
            except Exception:
                rejected += 1
    except Exception:
        rejected += 1
    return {"schema_version": 1, "runs": rows, "rejected_or_unavailable": rejected,
            "discovery_limited": limited, "heldout_admission": "blocked",
            "qualification": "Local development review only; new external judging requires separate authorization."}
