import hashlib
import json
from pathlib import Path




def test_frozen_longitudinal_dataset_covers_required_scenarios():
    root = Path(__file__).parents[2] / "evals"
    dataset_path = root / "longitudinal_r4_dataset.json"
    manifest = json.loads((root / "longitudinal_r4_manifest.json").read_text(encoding="utf-8"))
    raw = dataset_path.read_bytes()
    dataset = json.loads(raw)

    assert hashlib.sha256(raw).hexdigest().upper() == manifest["sha256"]
    assert manifest["session_count"] == len(dataset["sessions"]) == 25
    assert {item["language"] for item in dataset["sessions"]} >= {"en", "hu", "mixed"}
    assert any(item.get("repeat_question") for item in dataset["sessions"])
    assert any(item.get("delete_item_source") for item in dataset["sessions"])
    assert any(item.get("restart_before") for item in dataset["sessions"])
    statuses = {record["status"] for item in dataset["sessions"] for record in item["items"]}
    assert {"active", "closed", "reopened", "rejected", "expired", "superseded"} <= statuses
