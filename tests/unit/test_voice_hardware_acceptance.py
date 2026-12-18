"""Offline tests of physical acceptance evidence, never actual microphone tests."""
from copy import deepcopy
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "voice_hardware_acceptance", Path(__file__).resolve().parents[2] / "scripts" / "voice_hardware_acceptance.py"
)
harness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(harness)


@pytest.fixture
def evidence():
    return {
        "requested_minutes": 30,
        "phases": [
            {"requested_seconds": 900, "elapsed_seconds": 900.2, "timer_completed": True, "completed_turns": 2},
            {"requested_seconds": 900, "elapsed_seconds": 900.2, "timer_completed": True, "completed_turns": 2},
        ],
        "events": {"turn_completed": 4, "playback_interrupted": 2, "error": 0,
                   "interrupted_prefix_checks": 2, "interrupted_prefix_checks_passed": 2,
                   "interrupted_prefix_checks_failed": 0},
        "raw_audio_files_in_isolated_data_dir": 0,
        "network_provider_calls": 0,
    }


def test_voice_hardware_config_does_not_run_semantic_memory_retrieval(tmp_path):
    config = harness._config(tmp_path, SimpleNamespace(
        input_device=None,
        output_device=None,
        stt_model="base",
        english_voice="en_US-lessac-medium",
    ))

    assert config.data_dir == tmp_path
    assert config.retrieval.semantic_enabled is False
    assert config.longitudinal.enabled is False
    assert config.extraction.async_enabled is False


def test_machine_pass_does_not_certify_physical_acceptance(evidence):
    result = harness.machine_evidence(evidence)
    assert result["machine_prerequisites_met"]
    assert result["manual_evidence_required"]
    assert not result["physical_acceptance_verified"]
    assert result["decision"] == "manual_review_required"


@pytest.mark.parametrize("change,failed", [
    ("short", "duration"),
    ("early", "duration"),
    ("missing_timer", "duration"),
    ("empty_phase", "completed_turns_each_phase"),
    ("missing_interruption", "interruption_prefix_evidence"),
    ("invalid_prefix", "interruption_prefix_evidence"),
    ("missing_prefix", "interruption_prefix_evidence"),
    ("pipeline_error", "no_pipeline_errors"),
    ("audio_file", "no_isolated_raw_audio"),
    ("network", "no_network_provider"),
])
def test_machine_gate_fails_closed(evidence, change, failed):
    value = deepcopy(evidence)
    if change == "short":
        value["requested_minutes"] = 1
    elif change == "early":
        value["phases"][0]["elapsed_seconds"] = 1
    elif change == "missing_timer":
        value["phases"][1]["timer_completed"] = False
    elif change == "empty_phase":
        value["phases"][1]["completed_turns"] = 0
    elif change == "missing_interruption":
        value["events"]["playback_interrupted"] = 1
    elif change == "invalid_prefix":
        value["events"]["interrupted_prefix_checks_failed"] = 1
    elif change == "missing_prefix":
        value["events"]["interrupted_prefix_checks_passed"] = 1
    elif change == "pipeline_error":
        value["events"]["error"] = 1
    elif change == "audio_file":
        value["raw_audio_files_in_isolated_data_dir"] = 1
    elif change == "network":
        value["network_provider_calls"] = 1
    result = harness.machine_evidence(value)
    assert not result["checks"][failed]
    assert not result["machine_prerequisites_met"]
    assert not result["physical_acceptance_verified"]
    assert result["decision"] == "not_verified"


@pytest.mark.asyncio
async def test_phase_early_exit_is_not_a_completed_timer():
    class EarlyPipeline:
        async def run(self, _session, _stop):
            return
    result = await harness._run_phase(EarlyPipeline(), "synthetic", 60)
    assert not result["timer_completed"]
    assert result["elapsed_seconds"] < result["requested_seconds"]


@pytest.mark.parametrize("change", ["missing_error", "nan", "bool_count", "inconsistent_turns", "short_claim"])
def test_malformed_machine_evidence_is_not_a_pass(evidence, change):
    if change == "missing_error":
        del evidence["events"]["error"]
    elif change == "nan":
        evidence["phases"][0]["elapsed_seconds"] = float("nan")
    elif change == "bool_count":
        evidence["network_provider_calls"] = False
    elif change == "inconsistent_turns":
        evidence["events"]["turn_completed"] = 5
    elif change == "short_claim":
        evidence["requested_minutes"] = 60
    assert not harness.machine_evidence(evidence)["machine_prerequisites_met"]


def test_stage_distributions_are_software_measurements():
    assert harness._stage_distributions({"local_stage": [.001, .002, .003]}) == {
        "local_stage": {"count": 3, "p50_ms": 2.0, "p95_ms": 3.0, "max_ms": 3.0}}
    with pytest.raises(ValueError):
        harness._stage_distributions({"local_stage": [float("inf")]})
