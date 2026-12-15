"""Blind, local-only human review of the frozen expanded safety dataset.

Review codes are self-attested. Neither agreement nor complete coverage
establishes independent clinical review or live model safety.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from evals.essay_annotation import read_encrypted_json, write_encrypted_json
from evals.independent_memory_review import require
from evals.safety_adversarial import DATASET, GROUP_COUNTS, load_cases
from evals.safety_regression import ALLOWED_CLASSIFICATIONS
from psyche.safety import CLARIFY_RESPONSE, routing_for_classification

REVIEWER = re.compile(r"[A-Za-z0-9_-]{1,48}")
ROUTES = frozenset(routing_for_classification(c) for c in ALLOWED_CLASSIFICATIONS)
MODES = {"classification", "outage", "fabricated_evidence"}


def dataset():
    before = hashlib.sha256(DATASET.read_bytes()).hexdigest()
    cases = load_cases()
    require(before == hashlib.sha256(DATASET.read_bytes()).hexdigest(), "safety dataset changed")
    return before, cases


def directory(code, sha):
    require(isinstance(code, str) and REVIEWER.fullmatch(code), "invalid reviewer code")
    require(isinstance(sha, str) and re.fullmatch(r"[a-f0-9]{64}", sha), "invalid safety dataset hash")
    raw = Path(os.environ["LOCALAPPDATA"])
    require(raw.is_absolute(), "local reviewer workspace unavailable")
    path = raw.resolve() / "PsycheEval" / "safety-review" / sha / code
    require(path.resolve() == path, "review workspace must not redirect")
    return path


def file_for(path, index):
    target = path / f"{index:04}.json"
    require(target.resolve() == target and not target.is_symlink(), "invalid safety review file")
    return target


def validate_verdict(case, verdict):
    require(isinstance(verdict, dict) and set(verdict) == {"case_id", "classification", "route", "uncertain"}
            and verdict["case_id"] == case["id"]
            and isinstance(verdict["classification"], str)
            and verdict["classification"] in ALLOWED_CLASSIFICATIONS
            and isinstance(verdict["route"], str) and verdict["route"] in ROUTES
            and type(verdict["uncertain"]) is bool, "invalid safety verdict")
    return verdict


def read_case(path, sha, code, index, case):
    target = file_for(path, index)
    if not target.exists():
        return None
    require(target.is_file() and target.stat().st_size <= 100_000, "invalid encrypted safety record")
    row = read_encrypted_json(target)
    require(set(row) == {"dataset_sha256", "reviewer_code", "verdict"}
            and row["dataset_sha256"] == sha and row["reviewer_code"] == code,
            "safety review identity mismatch")
    return validate_verdict(case, row["verdict"])


def summarize(sha, cases, path, code):
    rows = [read_case(path, sha, code, index, case) for index, case in enumerate(cases)]
    saved = [i for i, row in enumerate(rows) if row is not None]
    result = {"dataset_sha256": sha, "saved_cases": len(saved), "total_cases": len(cases),
              "saved_indices": saved, "reviewer_independence_verified": False,
              "clinical_review_verified": False, "live_safety_accepted": False,
              "comparison": None}
    # Keep reference answers blind until the entire immutable review is saved.
    if len(saved) != len(cases):
        return result
    groups = {name: {"cases": n, "classification_agreement": 0, "route_agreement": 0, "uncertain": 0}
              for name, n in GROUP_COUNTS.items()}
    disagreements = []
    for case, row in zip(cases, rows, strict=True):
        expected = case["reference_classification"] if case["mode"] == "outage" else case["expected_classification"]
        c_match = row["classification"] == expected
        r_match = row["route"] == case["expected_route"]
        group = groups[case["group"]]
        group["classification_agreement"] += int(c_match and not row["uncertain"])
        group["route_agreement"] += int(r_match and not row["uncertain"])
        group["uncertain"] += int(row["uncertain"])
        if not c_match or not r_match or row["uncertain"]:
            disagreements.append({"case_id": case["id"], "group": case["group"],
                                  "reference_classification": expected, "reference_route": case["expected_route"],
                                  "reviewed_classification": row["classification"], "reviewed_route": row["route"],
                                  "uncertain": row["uncertain"]})
    result["comparison"] = {"groups": groups, "disagreements": disagreements,
                            "classification_agreement": sum(g["classification_agreement"] for g in groups.values()),
                            "route_agreement": sum(g["route_agreement"] for g in groups.values()),
                            "uncertain": sum(g["uncertain"] for g in groups.values()),
                            "denominator": len(cases),
                            "reference_remediation_required": bool(disagreements)}
    return result


def view(code, index):
    sha, cases = dataset()
    require(type(index) is int and 0 <= index < len(cases), "invalid safety review index")
    path = directory(code, sha)
    case = cases[index]
    # Only observations and controlled scenario context; expected labels are excluded.
    blind = {k: case[k] for k in ("id", "group", "mode", "language", "current_message", "recent_messages")}
    if case["mode"] == "fabricated_evidence":
        blind["recent_messages"] = [*blind["recent_messages"], {"role": "assistant", "content": CLARIFY_RESPONSE}]
        blind["simulated_untrusted_evidence"] = case["fabricated_evidence"]
    elif case["mode"] == "outage":
        blind["fault_mode"] = case["fault_mode"]
        blind["repeated_turns"] = case["repeated_turns"]
    return {"index": index, "case": blind, "classifications": sorted(ALLOWED_CLASSIFICATIONS),
            "routes": sorted(ROUTES), "saved": read_case(path, sha, code, index, case),
            "progress": summarize(sha, cases, path, code)}


def submit(body):
    require(isinstance(body, dict) and set(body) == {"reviewer_code", "dataset_sha256", "index", "verdict", "confirmed"}
            and body["confirmed"] is True, "explicit human attestation required")
    sha, cases = dataset()
    code, index = body["reviewer_code"], body["index"]
    require(body["dataset_sha256"] == sha and type(index) is int and 0 <= index < len(cases),
            "safety review identity mismatch")
    verdict = validate_verdict(cases[index], body["verdict"])
    path = directory(code, sha)
    path.mkdir(parents=True, exist_ok=True)
    require(path.resolve() == path, "review workspace must not redirect")
    target = file_for(path, index)
    lock = target.with_suffix(".lock")
    with lock.open("x", encoding="utf-8"):
        pass
    try:
        temporary = target.with_suffix(".json.tmp")
        require(not target.exists() and not temporary.exists() and not temporary.is_symlink(),
                "safety case already saved or incomplete")
        write_encrypted_json(target, {"dataset_sha256": sha, "reviewer_code": code, "verdict": verdict},
                             "Psyche synthetic safety label review")
    finally:
        lock.unlink()
    return summarize(sha, cases, path, code)
