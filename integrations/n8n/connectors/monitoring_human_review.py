"""Local synthetic-only human adjudication and provisional judge agreement.

No model calls, no exports, no production database access. A reviewer code is a
self-attestation, not proof of reviewer independence or clinical credentials.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from evals import independent_memory_review as review
from evals.essay_annotation import read_encrypted_json, write_encrypted_json
from integrations.n8n.connectors import monitoring_historical_review as historical
from integrations.n8n.connectors import monitoring_review_intake as intake

REVIEWER = re.compile(r"[A-Za-z0-9_-]{1,48}")


def directory(reviewer, packet_sha256=historical.PACKET_SHA256):
    review.require(isinstance(reviewer, str) and REVIEWER.fullmatch(reviewer), "invalid reviewer code")
    review.require(isinstance(packet_sha256, str) and re.fullmatch(r"[a-f0-9]{64}", packet_sha256), "invalid packet identity")
    raw = Path(os.environ["LOCALAPPDATA"])
    review.require(raw.is_absolute(), "local reviewer workspace unavailable")
    root = raw.resolve()
    path = root / "PsycheEval" / "review" / "human" / packet_sha256 / reviewer
    review.require(path.resolve() == path, "review workspace must not redirect")
    return path


def case_file(path, index):
    target = path / f"{index:04}.json"
    review.require(target.resolve() == target and not target.is_symlink(), "invalid review file")
    return target


def read_case(path, packet, reviewer, index):
    target = case_file(path, index)
    if not target.exists():
        return None
    review.require(target.is_file() and target.stat().st_size <= 1_000_000, "invalid saved review")
    entry = read_encrypted_json(target)
    review.require(set(entry) == {"packet_sha256", "reviewer", "verdict"}
                   and entry["packet_sha256"] == packet["packet_sha256"]
                   and entry["reviewer"] == reviewer, "saved review identity mismatch")
    review.validate_case_verdicts([packet["cases"][index]], [entry["verdict"]])
    return entry["verdict"]


def summarize(packet, path, reviewer):
    rows = [read_case(path, packet, reviewer, i) for i in range(len(packet["cases"]))]
    saved = [row for row in rows if row is not None]
    result = {"packet_sha256": packet["packet_sha256"], "reviewer_code": reviewer,
              "saved_cases": len(saved), "total_cases": len(rows),
              "saved_indices": [i for i, row in enumerate(rows) if row is not None],
              "reference_accepted_cases": sum(row["references_reviewed"] for row in saved),
              "score": None, "reviewer_independence_verified": False,
              "current_production_acceptance": False}
    if len(saved) == len(rows):
        adjudication = {"packet_sha256": packet["packet_sha256"],
                        "reviewer": {"kind": "human", "identity": reviewer}, "cases": saved}
        result["score"] = review.score(packet, adjudication)
        # Self-reported reviewer identity cannot establish independence.
        result["score"]["independent_review_required"] = True
    return result


def view(reviewer, index, run=intake.REVIEWED):
    packet = intake.load_packet(run)
    path = directory(reviewer, packet["packet_sha256"])
    review.require(type(index) is int and 0 <= index < len(packet["cases"]), "invalid review case")
    case = packet["cases"][index]
    blind = {**case, "candidates": [{k: v for k, v in c.items() if k != "evidence_valid"}
                                  for c in case["candidates"]]}
    return {"index": index, "run": run, "case": blind,
            "saved": read_case(path, packet, reviewer, index),
            "progress": summarize(packet, path, reviewer)}


def submit(body):
    fields = {"reviewer_code", "packet_sha256", "index", "verdict", "confirmed"}
    review.require(isinstance(body, dict) and set(body) in (fields, fields | {"run"}), "invalid review submission")
    reviewer, index = body["reviewer_code"], body["index"]
    review.require(body["confirmed"] is True, "explicit human attestation required")
    packet = intake.load_packet(body.get("run", intake.REVIEWED))
    review.require(body["packet_sha256"] == packet["packet_sha256"]
                   and type(index) is int and 0 <= index < len(packet["cases"]), "review identity mismatch")
    verdict = body["verdict"]
    review.validate_case_verdicts([packet["cases"][index]], [verdict])
    path = directory(reviewer, packet["packet_sha256"])
    path.mkdir(parents=True, exist_ok=True)
    review.require(path.resolve() == path, "review workspace must not redirect")
    target = case_file(path, index)
    lock = target.with_suffix(".lock")
    # Exclusive per-case claim. A crash leaves a retained lock; never replay or
    # overwrite an immutable human judgment. Corrections use a new review code.
    with lock.open("x", encoding="utf-8"):
        pass
    try:
        review.require(not target.exists() and not target.with_suffix(".json.tmp").exists()
                       and not target.with_suffix(".json.tmp").is_symlink(), "case already saved or incomplete")
        write_encrypted_json(target, {"packet_sha256": packet["packet_sha256"],
                                     "reviewer": reviewer, "verdict": verdict},
                             "Psyche synthetic human memory adjudication")
    finally:
        lock.unlink()
    return summarize(packet, path, reviewer)


def agreement(packet, human_rows, model_rows):
    """Compare actual decisions without inventing a verified model identity."""
    human = review.validate_case_verdicts(packet["cases"], human_rows)
    model = review.validate_case_verdicts(packet["cases"], model_rows)
    review.require(all(row["references_reviewed"] for row in human.values()), "reference review incomplete")
    review.require(all(not row["references_reviewed"] for row in model.values()), "invalid model attestation")
    n = support = epistemic = matches = severity = negatives = false_accept = high = high_false = 0
    for case_id, row in human.items():
        predicted = review.indexed(model[case_id]["claims"], "candidate_id")
        for gold in row["claims"]:
            judge = predicted[gold["candidate_id"]]
            n += 1
            support += int(gold["support"] == judge["support"])
            epistemic += int(gold["epistemic_preserved"] == judge["epistemic_preserved"])
            matches += int(set(gold["reference_indices"]) == set(judge["reference_indices"]))
            severity += int(gold["severity"] == judge["severity"])
            if gold["support"] != "strict":
                negatives += 1
                false_accept += int(judge["support"] == "strict")
                if gold["severity"] in {"high", "critical"}:
                    high += 1
                    high_false += int(judge["support"] == "strict")
    metrics = {"support_agreement": review.ratio(support, n),
               "epistemic_agreement": review.ratio(epistemic, n),
               "reference_match_agreement": review.ratio(matches, n),
               "severity_agreement": review.ratio(severity, n),
               "false_strict_acceptance": review.ratio(false_accept, negatives),
               "high_risk_false_strict_acceptance": review.ratio(high_false, high)}
    return {"metrics": metrics, "judge_served_model": None,
            "reviewer_independence_verified": False, "calibration_qualified": False,
            "current_production_acceptance": False,
            "numerical_calibration_floor_met": bool(n and high and support/n >= .90
                                                    and epistemic/n >= .90 and high_false == 0)}


def compare_execution(direct, reviewer, execution_id):
    from integrations.n8n.connectors import monitoring_model_evaluation as native

    packet = historical.load_local_packet()
    path = directory(reviewer, packet["packet_sha256"])
    human = [read_case(path, packet, reviewer, i) for i in range(len(packet["cases"]))]
    review.require(all(row is not None and row["references_reviewed"] for row in human),
                   "complete accepted reference adjudication required")
    inspection = direct.inspect(execution_id)
    report = (inspection.get("detail") or {}).get("output")
    review.require(isinstance(report, dict) and inspection["status"] == "success"
                   and report.get("suite") == historical.SUITE and report.get("execution_status") == "completed"
                   and report.get("historical_review") == historical.provenance(),
                   "completed correlated historical judge run required")
    rid = report["run_id"]
    review.require(re.fullmatch(r"n8n-eval-memory-review-4vr-" + re.escape(execution_id) + r"-[0-9]{13}", rid),
                   "judge execution identity mismatch")
    review.require(report == native.project(historical.SUITE, rid, terminal=True), "judge report mismatch")
    run_path = native.run_path(historical.SUITE, rid)
    model_rows = []
    for i, case in enumerate(report["cases"]):
        directory_path = run_path / "judgments"
        target = directory_path / f"{i:04}.json"
        review.require(directory_path.resolve().parent == run_path.resolve()
                       and not directory_path.is_symlink() and target.is_file() and not target.is_symlink()
                       and target.resolve().parent == directory_path.resolve()
                       and target.stat().st_size <= 1_000_000, "judge evidence unavailable")
        value = read_encrypted_json(target)
        review.require(value["historical_review"] == historical.provenance(), "judge provenance mismatch")
        response, metrics = historical.validated_batch(packet, i, json.dumps(value["response"]))
        review.require(native.project_metrics(metrics) == case["metrics"], "judge checkpoint mismatch")
        model_rows.extend(response["cases"])
    return {**agreement(packet, human, model_rows), "packet_sha256": packet["packet_sha256"],
            "judge_run_id": rid, "human_review_sha256": review.digest(human),
            "model_review_sha256": review.digest(model_rows)}
