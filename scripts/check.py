#!/usr/bin/env python3
"""Canonical verification entry point for the psyche repository.

Use this instead of remembering pytest/compileall/git flags:

    python scripts/check.py                          # full local gate
    python scripts/check.py tests/unit/test_x.py   # focused test + static gates
    python scripts/check.py --changed               # test routing for working-tree changes
    python scripts/check.py --changed --base main --plan  # preview PR and local routes
    python scripts/check.py --ci                    # what GitHub Actions runs

The script always uses the interpreter that launched it, prepends ``src`` to
``PYTHONPATH``, and stops at the first failing step. Static gates (ruff,
compileall, whitespace) run for focused and changed-test invocations too.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from time import perf_counter
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Canonical changed-path routes. Unknown paths use the full offline suite.
_CHANGED_TEST_MAP: dict[str, list[str]] = {
    "src/psyche/llm/pilot_budget.py": ["tests/unit/test_prebeta_release_controls.py"],
    "src/psyche/llm/shared_admission.py": ["tests/unit/test_prebeta_release_controls.py"],
    "integrations/n8n/connectors/monitoring_budget.py": ["tests/integration/test_n8n_budget.py"],
    "integrations/n8n/connectors/monitoring_finops.py": ["tests/integration/test_n8n_workflow.py", "tests/integration/test_n8n_budget.py"],
    "evals/prebeta_admission.py": ["tests/unit/test_live_extraction_4vr.py"],
    "evals/prebeta_ledger_audit.py": ["tests/unit/test_prebeta_ledger_audit.py"],
    "scripts/prebeta_host.py": ["tests/unit/test_prebeta_release_controls.py"],
    "scripts/prebeta_release.py": ["tests/unit/test_prebeta_release_controls.py"],
    "tests/unit/test_pilot_budget.py": ["tests/unit/test_prebeta_release_controls.py"],
    "integrations/n8n/start.ps1": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/autostart-monitoring.ps1": ["tests/unit/test_monitoring_local.py"],
    "integrations/n8n/start-monitoring-bg.ps1": ["tests/unit/test_monitoring_local.py"],
    "integrations/n8n/autostart.ps1": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/monitoring_dispatch.py": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/monitoring_workflows.py": ["tests/integration/test_n8n_workflow.py"],
    "tests/integration/n8n_direct_smoke.py": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/monitoring_direct.py": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/monitoring_local.py": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/start-monitoring.ps1": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/monitoring_public_progress.py": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/safety_benchmark.py": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/workflows/safety_degraded.json": ["tests/integration/test_n8n_workflow.py"],
    ".github/workflows/monitoring-safety.yml": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/monitoring_telemetry.py": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/monitoring_fixture.py": ["tests/integration/test_n8n_workflow.py"],
    ".github/workflows/monitoring-fixture.yml": ["tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/provider_benchmark.py": ["tests/integration/test_n8n_workflow.py", "tests/integration/test_n8n_budget.py"],
    "integrations/n8n/connectors/monitoring_deepseek.py": ["tests/integration/test_n8n_deepseek_evaluation.py"],
    "integrations/n8n/connectors/monitoring_retrieval.py": ["tests/unit/test_monitoring_local.py", "tests/unit/test_unified_evaluation.py"],
    "integrations/n8n/workflows/provider_reliability.json": ["tests/integration/test_n8n_workflow.py"],
    "tests/integration/test_n8n_workflow.js": ["tests/integration/test_n8n_workflow.py"],
    "src/psyche/web.py": ["tests/unit/test_web.py"],
    "src/psyche/cloud_bridge.py": ["tests/unit/test_cloud_bridge.py", "tests/unit/test_remote_workspace.py"],
    "src/psyche/remote_bridge.py": ["tests/unit/test_remote_workspace.py", "tests/unit/test_remote_voice.py"],
    "src/psyche/remote_voice.py": ["tests/unit/test_remote_voice.py", "tests/unit/test_voice_primitives.py"],
    "src/psyche/remote_crypto.py": ["tests/unit/test_remote_workspace.py"],
    "integrations/n8n/connectors/monitoring_local.py": ["tests/unit/test_monitoring_local.py", "tests/integration/test_n8n_workflow.py"],
    ".github/workflows/remote-workspace.yml": ["tests/unit/test_monitoring_local.py", "tests/integration/test_n8n_workflow.py"],
    "src/psyche/remote_workspace.py": ["tests/unit/test_remote_workspace.py"],
    "src/psyche/model_setup.py": ["tests/unit/test_web.py", "tests/unit/test_remote_workspace.py",
                                  "tests/unit/test_embeddings.py"],
    "scripts/private_autostart.ps1": ["tests/unit/test_remote_workspace.py"],
    "enable-private-psyche-autostart.cmd": ["tests/unit/test_remote_workspace.py"],
    "src/psyche/web_tasks.py": ["tests/unit/test_web.py"],
    "scripts/start_web.py": ["tests/unit/test_web.py", "tests/unit/test_cloud_bridge.py"],
    "start-psyche.cmd": ["tests/unit/test_web.py"],
    "start-private-psyche.cmd": ["tests/unit/test_cloud_bridge.py"],
    "src/psyche/web_voice.py": ["tests/unit/test_web.py"],
    "src/psyche/web_assets.py": ["tests/unit/test_web.py"],
    "src/psyche/cli.py": [
        "tests/unit/test_cli.py",
        "tests/unit/test_cli_voice.py",
        "tests/integration/test_cli_sessions.py",
        "tests/integration/test_text_e2e_workflow.py",
    ],
    "src/psyche/commands/configuration.py": ["tests/unit/test_cli.py"],
    "src/psyche/commands/doctor.py": ["tests/unit/test_cli.py"],
    "src/psyche/commands/imports.py": [
        "tests/unit/test_cli.py",
        "tests/integration/test_audio_voice_workflows.py",
        "tests/integration/test_text_e2e_workflow.py",
    ],
    "src/psyche/commands/data.py": ["tests/unit/test_cli.py", "tests/integration/test_text_e2e_workflow.py"],
    "src/psyche/commands/sessions.py": [
        "tests/unit/test_cli.py",
        "tests/unit/test_session_summaries.py",
        "tests/integration/test_cli_sessions.py",
        "tests/integration/test_text_e2e_workflow.py",
    ],
    "src/psyche/commands/memory.py": ["tests/unit/test_cli.py", "tests/integration/test_text_e2e_workflow.py"],
    "src/psyche/commands/memory_context.py": ["tests/unit/test_active_context.py"],
    "src/psyche/commands/runtime.py": [
        "tests/unit/test_cli.py",
        "tests/unit/test_cli_voice.py",
        "tests/unit/test_active_context.py",
        "tests/integration/test_cli_sessions.py",
    ],
    "src/psyche/commands/voice.py": [
        "tests/unit/test_cli_voice.py",
        "tests/unit/test_voice_diagnostics.py",
        "tests/integration/test_audio_voice_workflows.py",
    ],
    "src/psyche/config.py": ["tests/unit/test_config.py", "tests/unit/test_provider_config.py"],
    "src/psyche/safety.py": [
        "tests/unit/test_safety.py",
        "tests/unit/test_methodology.py",
        "tests/unit/test_safety_degraded_mode.py",
    ],
    "src/psyche/conversation/orchestrator.py": [
        "tests/unit/test_orchestrator.py",
        "tests/unit/test_methodology.py",
        "tests/unit/test_active_context.py",
        "tests/unit/test_context_budget_atomic.py",
        "tests/unit/test_conversation_components.py",
        "tests/integration/test_conversation_turn_lifecycle.py::test_cancelled_turn_releases_process_local_request_and_pending_extraction_text",
        "tests/integration/test_conversation_turn_lifecycle.py::test_cancelled_stream_turn_releases_process_local_request_and_pending_text",
        "tests/integration/test_conversation_turn_lifecycle.py::test_shared_orchestrator_serializes_concurrent_cross_session_turns",
        "tests/integration/test_async_conversation_extraction.py",
    ],
    "src/psyche/conversation/context_assembly.py": [
        "tests/integration/test_longitudinal_retrieval.py",
        "tests/unit/test_orchestrator.py",
        "tests/unit/test_context_budget_atomic.py",
        "tests/unit/test_active_context.py",
        "tests/unit/test_conversation_components.py",
        "tests/unit/test_unified_evaluation.py::test_turn_evaluation_tracks_prompt_composition_sources",
        "tests/integration/test_product_memory_lifecycle.py",
    ],
    "src/psyche/conversation/exploration_lifecycle.py": [
        "tests/unit/test_conversation_components.py",
        "tests/unit/test_exploration_lifecycle.py",
        "tests/unit/test_methodology.py",
        "tests/integration/test_conversation_turn_lifecycle.py",
        "tests/integration/test_longitudinal_memory_lifecycle.py",
        "tests/integration/test_product_memory_lifecycle.py",
    ],
    "src/psyche/conversation/extraction_coordinator.py": [
        "tests/unit/test_conversation_components.py",
        "tests/integration/test_async_conversation_extraction.py",
        "tests/integration/test_conversation_turn_lifecycle.py",
    ],
    "src/psyche/conversation/methodology.py": ["tests/unit/test_methodology.py", "tests/unit/test_orchestrator.py"],
    "src/psyche/conversation/response_generation.py": [
        "tests/unit/test_conversation_components.py",
        "tests/unit/test_visible_output_reliability.py",
        "tests/unit/test_orchestrator.py",
    ],
    "src/psyche/conversation/safety_routing.py": [
        "tests/unit/test_conversation_components.py",
        "tests/unit/test_orchestrator.py",
        "tests/unit/test_safety.py",
    ],
    "src/psyche/conversation/turn_persistence.py": [
        "tests/unit/test_conversation_components.py",
        "tests/unit/test_orchestrator.py",
        "tests/integration/test_conversation_turn_lifecycle.py",
        "tests/integration/test_async_conversation_extraction.py",
    ],
    "src/psyche/llm/base.py": ["tests/unit/test_provider_config.py"],
    "src/psyche/llm/cloud.py": ["tests/unit/test_provider_config.py", "tests/unit/test_prebeta_release_controls.py"],
    "src/psyche/restricted_beta.py": ["tests/unit/test_prebeta_release_controls.py", "tests/unit/test_remote_workspace.py"],
    "src/psyche/llm/errors.py": ["tests/unit/test_provider_config.py", "tests/integration/test_durable_extraction.py"],
    "src/psyche/memory/extractor.py": ["tests/unit/test_extraction_contract.py", "tests/unit/test_heldout_4vr.py", "tests/unit/test_memory_retriever.py", "tests/integration/test_text_e2e_workflow.py"],
    "src/psyche/memory/retriever.py": ["tests/unit/test_memory_retriever.py", "tests/integration/test_text_e2e_workflow.py"],
    "src/psyche/memory/durable_extraction.py": [
        "tests/unit/test_extraction_persistence.py",
        "tests/unit/test_extraction_worker.py",
        "tests/integration/test_durable_extraction.py",
        "tests/integration/test_product_memory_lifecycle.py",
    ],
    "src/psyche/memory/consolidation.py": ["tests/integration/test_memory_consolidation.py"],
    "src/psyche/memory/embeddings.py": ["tests/unit/test_embeddings.py", "tests/integration/test_memory_embedding_storage.py"],
    "src/psyche/storage/contracts.py": [
        "tests/unit/test_conversation_components.py",
        "tests/unit/test_extraction_persistence.py",
        "tests/unit/test_extraction_worker.py",
        "tests/integration/test_conversation_turn_lifecycle.py",
        "tests/integration/test_durable_extraction.py",
        "tests/integration/test_longitudinal_memory_lifecycle.py",
    ],
    "src/psyche/storage/database.py": [
        "tests/unit/test_storage_security.py",
        "tests/integration/test_memory_lifecycle.py",
        "tests/integration/test_encrypted_storage_plaintext.py",
        "tests/unit/test_active_context.py",
        "tests/unit/test_session_summaries.py",
        "tests/integration/test_product_memory_lifecycle.py",
    ],
    "src/psyche/storage/memory_retrieval.py": [
        "tests/unit/test_memory_retriever.py",
        "tests/unit/test_context_budget_atomic.py",
        "tests/integration/test_memory_relationships.py",
        "tests/integration/test_memory_embedding_storage.py",
        "tests/integration/test_product_memory_lifecycle.py",
    ],
    "src/psyche/storage/memory_relations.py": [
        "tests/unit/test_memory_retriever.py",
        "tests/integration/test_memory_relationships.py",
        "tests/integration/test_memory_lifecycle.py",
        "tests/integration/test_memory_consolidation.py",
    ],
    "src/psyche/storage/consolidation_proposals.py": [
        "tests/integration/test_memory_consolidation.py",
        "tests/integration/test_memory_lifecycle.py",
        "tests/integration/test_product_memory_lifecycle.py",
    ],
    "src/psyche/storage/active_context.py": ["tests/unit/test_active_context.py", "tests/unit/test_orchestrator.py"],
    "src/psyche/storage/sessions.py": ["tests/unit/test_active_context.py", "tests/unit/test_session_summaries.py", "tests/integration/test_memory_lifecycle.py"],
    "src/psyche/storage/session_summaries.py": ["tests/unit/test_session_summaries.py", "tests/integration/test_memory_lifecycle.py"],
    "src/psyche/storage/encryption.py": ["tests/unit/test_storage_security.py", "tests/integration/test_encrypted_storage_plaintext.py"],
    "src/psyche/storage/extraction_jobs.py": ["tests/integration/test_durable_extraction.py"],
    "src/psyche/storage/extraction_jobs_mixin.py": [
        "tests/unit/test_extraction_persistence.py",
        "tests/integration/test_durable_extraction.py",
    ],
    "src/psyche/storage/documents.py": [
        "tests/integration/test_memory_lifecycle.py",
        "tests/integration/test_text_e2e_workflow.py",
        "tests/integration/test_product_memory_lifecycle.py",
    ],
    "src/psyche/storage/migrations.py": ["tests/unit/test_storage_security.py", "tests/integration/test_memory_lifecycle.py", "tests/integration/test_encrypted_storage_plaintext.py", "tests/unit/test_active_context.py", "tests/unit/test_session_summaries.py"],
    "src/psyche/voice/audio.py": ["tests/unit/test_voice_primitives.py", "tests/unit/test_voice_diagnostics.py"],
    "src/psyche/voice/vad.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/transcription.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/synthesis.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/playback.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/queues.py": ["tests/unit/test_voice_primitives.py", "tests/unit/test_remote_voice.py"],
    "src/psyche/voice/pipeline.py": [
        "tests/unit/test_voice_primitives.py",
        "tests/unit/test_voice_diagnostics.py",
        "tests/integration/test_audio_voice_workflows.py",
        "tests/unit/test_orchestrator.py::test_interrupted_or_incomplete_voice_turn_never_extracts",
    ],
    "src/psyche/voice/events.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/contracts.py": ["tests/unit/test_voice_primitives.py"],
    "src/psyche/voice/diagnostics.py": ["tests/unit/test_voice_diagnostics.py", "tests/unit/test_cli.py"],
    "evals/runner.py": ["tests/unit/test_eval_runner.py"],
    "evals/run_conversations.py": ["tests/unit/test_eval_runner.py"],
    "evals/longitudinal_eval.py": ["tests/integration/test_longitudinal_eval.py"],
    "evals/live_extraction_4vd_resume.py": ["tests/unit/test_live_extraction_4vd_resume.py"],
    "evals/heldout_4vr.py": ["tests/unit/test_heldout_4vr.py"],
    "integrations/n8n/connectors/monitoring_review_intake.py": ["tests/unit/test_monitoring_review_intake.py", "tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/monitoring_safety_review.py": ["tests/unit/test_monitoring_safety_review.py", "tests/integration/test_n8n_workflow.py"],
    "integrations/n8n/connectors/monitoring_human_review.py": ["tests/unit/test_monitoring_human_review.py", "tests/integration/test_n8n_workflow.py"],
    "evals/independent_memory_review.py": ["tests/unit/test_independent_memory_review.py", "tests/integration/test_n8n_model_evaluation.py"],
    "integrations/n8n/connectors/monitoring_historical_review.py": ["tests/integration/test_n8n_model_evaluation.py"],
    "integrations/n8n/connectors/monitoring_model_evaluation.py": ["tests/integration/test_n8n_model_evaluation.py", "tests/integration/test_p1_evaluation_controls.py"],
    "integrations/n8n/connectors/monitoring_evaluation_controls.py": ["tests/integration/test_p1_evaluation_controls.py", "tests/integration/test_n8n_model_evaluation.py", "tests/integration/test_n8n_live_safety.py"],
    "evals/adapters/longitudinal.py": ["tests/integration/test_n8n_model_evaluation.py", "tests/integration/test_longitudinal_eval.py", "tests/unit/test_unified_evaluation.py"],
    "integrations/n8n/workflows/eval_memory_review_4vr.json": ["tests/integration/test_n8n_model_evaluation.py"],
    "evals/extraction_heldout_4vr.json": ["tests/unit/test_heldout_4vr.py"],
    "evals/datasets_4vr_manifest.json": ["tests/unit/test_heldout_4vr.py"],
    "evals/live_extraction_4vr.py": ["tests/unit/test_live_extraction_4vr.py"],
    "config/default.yaml": ["tests/unit/test_config.py", "tests/unit/test_provider_config.py"],
    "evals/conversation_moves.py": ["tests/unit/test_conversation_moves.py", "tests/unit/test_exploration_lifecycle.py"],
    "evals/exploration_state.py": ["tests/unit/test_exploration_lifecycle.py", "tests/unit/test_conversation_moves.py"],
    "evals/live_extraction_4vd.py": [
        "tests/unit/test_live_extraction_4vd.py",
        "tests/unit/test_live_extraction_4vd_resume.py",
    ],
    "evals/live_r3_contract_diagnostic.py": ["tests/unit/test_r3_contract_diagnostic.py"],
    "evals/live_r3_harness.py": ["tests/unit/test_verification_and_retrieval_eval_harnesses.py"],
    "evals/live_r4_harness.py": ["tests/unit/test_verification_and_retrieval_eval_harnesses.py"],
    "evals/longitudinal_r4_eval.py": ["tests/integration/test_longitudinal_eval.py"],
    "evals/memory_verification.py": ["tests/unit/test_memory_verification.py", "tests/integration/test_memory_evidence.py"],
    "evals/safety_regression.py": [
        "tests/unit/test_safety_regression.py",
        "tests/unit/test_safety_degraded_mode.py",
    ],
    "evals/safety_degraded.py": ["tests/unit/test_safety_degraded_mode.py"],
    "evals/unified.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "evals/registry.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "evals/runtime.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "evals/providers.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "evals/metrics.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "evals/adapters/__init__.py": ["tests/unit/test_unified_evaluation.py", "tests/integration/test_unified_longitudinal_adapter.py"],
    "evals/adapters/conversation.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "evals/adapters/safety.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "evals/adapters/longitudinal.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "evals/adapters/extraction.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "evals/adapters/memory.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "evals/unified_datasets.json": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "scripts/check.py": ["tests/unit/test_dev_tools.py", "tests/unit/test_agent_docs.py"],
    "scripts/testing_evidence.py": ["tests/unit/test_prebeta_release_controls.py"],
    "scripts/voice_hardware_acceptance.py": ["tests/unit/test_voice_hardware_acceptance.py"],
    "tests/longitudinal_support.py": [
        "tests/integration/test_conversation_turn_lifecycle.py",
        "tests/integration/test_longitudinal_memory_lifecycle.py",
        "tests/integration/test_longitudinal_retrieval.py",
    ],
    "tests/unit/test_conversation_components.py": [
        "tests/unit/test_conversation_components.py",
    ],
    "scripts/agent_context.py": ["tests/unit/test_dev_tools.py", "tests/unit/test_agent_docs.py"],
    "scripts/agent_costs.py": ["tests/unit/test_dev_tools.py"],
    "scripts/agent_review.py": ["tests/unit/test_dev_tools.py", "tests/unit/test_agent_docs.py"],
    "scripts/symbols.py": ["tests/unit/test_dev_tools.py", "tests/unit/test_agent_docs.py"],
    "src/psyche/conversation/exploration.py": [
        "tests/unit/test_exploration_lifecycle.py",
        "tests/unit/test_exploration_state.py",
        "tests/integration/test_conversation_turn_lifecycle.py",
        "tests/integration/test_longitudinal_memory_lifecycle.py",
        "tests/integration/test_longitudinal_retrieval.py",
        "tests/unit/test_longitudinal_dataset_manifest.py",
    ],
    "src/psyche/conversation/exploration_state.py": [
        "tests/unit/test_exploration_state.py",
        "tests/unit/test_exploration_lifecycle.py",
        "tests/unit/test_context_budget_atomic.py",
        "tests/unit/test_unified_evaluation.py::test_turn_evaluation_tracks_prompt_composition_sources",
    ],
    "src/psyche/conversation/exploration_transitions.py": [
        "tests/unit/test_exploration_lifecycle.py",
        "tests/unit/test_exploration_state.py",
        "tests/integration/test_conversation_turn_lifecycle.py",
        "tests/integration/test_longitudinal_memory_lifecycle.py",
        "tests/integration/test_longitudinal_retrieval.py",
        "tests/unit/test_longitudinal_dataset_manifest.py",
        "tests/unit/test_unified_evaluation.py::test_turn_evaluation_tracks_prompt_composition_sources",
        "tests/integration/test_product_memory_lifecycle.py",
    ],
    "src/psyche/conversation/prompts.py": ["tests/unit/test_context_budget_atomic.py", "tests/unit/test_safety.py"],
    "src/psyche/evaluation/runner.py": [
        "tests/unit/test_unified_evaluation.py",
        "tests/integration/test_unified_longitudinal_adapter.py",
    ],
    "src/psyche/llm/observability.py": [
        "tests/unit/test_provider_config.py",
        "tests/unit/test_visible_output_reliability.py",
    ],
    "src/psyche/llm/textgenhub.py": ["tests/unit/test_provider_config.py"],
    "src/psyche/memory/extraction_ownership.py": [
        "tests/unit/test_extraction_worker.py",
        "tests/integration/test_async_conversation_extraction.py",
        "tests/integration/test_durable_extraction.py",
    ],
    "src/psyche/memory/extraction_worker.py": [
        "tests/unit/test_extraction_worker.py",
        "tests/integration/test_async_conversation_extraction.py",
        "tests/integration/test_durable_extraction.py",
    ],
    "src/psyche/memory/verification.py": [
        "tests/unit/test_extraction_persistence.py",
        "tests/unit/test_claim_verification.py",
        "tests/unit/test_verifier_contract.py",
        "tests/unit/test_verification_audit_storage.py",
    ],
    "src/psyche/storage/longitudinal.py": [
        "tests/integration/test_conversation_turn_lifecycle.py",
        "tests/integration/test_longitudinal_memory_lifecycle.py",
        "tests/integration/test_longitudinal_retrieval.py",
        "tests/unit/test_longitudinal_dataset_manifest.py",
        "tests/integration/test_longitudinal_eval.py",
        "tests/integration/test_product_memory_lifecycle.py",
    ],
}

# Agent workflow files covered by the docs contract tests.
_AGENT_DOC_PATHS = {
    "AGENTS.md",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
    ".opencode/agents/psyche-focused.md",
    "opencode.json",
    ".claude/skills/psyche-orientation/SKILL.md",
    "README.md",
    ".graphifyignore",
    "docs/AGENT_WORKFLOW.md",
    "docs/TESTING.md",
    "docs/MEMORY.md",
    "MEMORY_ARCHITECTURE.md",
}
# Archived review outputs. Runtime datasets and manifests still require a test route.
_EVIDENCE_ONLY_PATHS = {
    "evals/r3_1_adjudication_20261202.json",
    "evals/r3_1_live_20261202.json",
    "evals/r3_1_review_20261202.json",
    "evals/r3_2_contract_diagnostics.json",
    "evals/r4_1_adjudication_20261202.json",
    "evals/r4_1_live_20261202.json",
    "evals/r4_1_review_20261202.json",
}


def _run(label: str, args: list[str], env: dict[str, str]) -> None:
    print(f"\n== {label} ==", flush=True)
    started = perf_counter()
    result = subprocess.run(args, cwd=ROOT, env=env)
    print(f"{label}: {perf_counter() - started:.2f}s", flush=True)
    if result.returncode != 0:
        print(f"\nFAILED: {label}", file=sys.stderr)
        raise SystemExit(result.returncode)


ITERATION_OUTPUT_BYTES = 4096


def _run_bounded_iteration(args: list[str], env: dict[str, str]) -> None:
    """Expose a bounded pytest tail; retain exit status and execute all selected tests."""
    print("\n== iteration tests (bounded output) ==", flush=True)
    started = perf_counter()
    # Anonymous temporary storage, not a persistent content-bearing test log.
    with tempfile.TemporaryFile() as output:
        result = subprocess.run(args, cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT)
        size = output.tell()
        output.seek(max(0, size - ITERATION_OUTPUT_BYTES))
        tail = output.read(ITERATION_OUTPUT_BYTES).decode("utf-8", errors="replace")
    if size > ITERATION_OUTPUT_BYTES:
        print(f"[{size - ITERATION_OUTPUT_BYTES} earlier output bytes omitted]")
    if tail:
        print(tail, end="" if tail.endswith("\n") else "\n")
    print(f"iteration tests: {perf_counter() - started:.2f}s", flush=True)
    if result.returncode:
        print("FAILED: iteration tests. For omitted details, rerun only the failing test node without --compact.",
              file=sys.stderr)
        raise SystemExit(result.returncode)


def _environment() -> dict[str, str]:
    env = os.environ.copy()
    src = str(ROOT / "src")
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = src if not existing else src + os.pathsep + existing
    env.setdefault("PYTHONUTF8", "1")
    return env


def _git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.PIPE)


def _changed_files(base: str | None = None) -> list[str]:
    """Collect both sides of renames, staged/unstaged changes and untracked paths."""
    commands = [
        ["diff", "--no-renames", "--name-only", "-z", "--"],
        ["diff", "--cached", "--no-renames", "--name-only", "-z", "--"],
        ["ls-files", "--others", "--exclude-standard", "-z"],
    ]
    if base is not None:
        commit = _git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode("ascii").strip()
        commands.append(["diff", "--no-renames", "--name-only", "-z", f"{commit}...HEAD", "--"])

    return sorted({os.fsdecode(path) for command in commands for path in _git(*command).split(b"\0") if path})


@dataclass
class TestPlan:
    tests: list[str]
    mapped: list[str]
    unmapped: list[str]
    missing: list[str]
    evidence: list[str]

    @property
    def iteration_targets(self) -> list[str]:
        if self.unmapped or self.missing:
            return []
        local_integration_tests = {
            "tests/integration/test_n8n_workflow.py",
            "tests/integration/test_conversation_turn_lifecycle.py",
            "tests/integration/test_longitudinal_memory_lifecycle.py",
            "tests/integration/test_longitudinal_retrieval.py",
        }
        return [
            target for target in self.tests
            if target.startswith("tests/unit/") or target.partition("::")[0] in local_integration_tests
        ]

    @property
    def integration_targets(self) -> list[str]:
        return [target for target in self.tests if target.startswith("tests/integration/")]

    @property
    def targets(self) -> list[str]:
        if self.unmapped or self.missing:
            return ["tests"]
        return self.tests


def _test_plan(paths: list[str]) -> TestPlan:
    tests: set[str] = set()
    mapped: list[str] = []
    unmapped: list[str] = []
    evidence: list[str] = []
    for path in paths:
        if path in _EVIDENCE_ONLY_PATHS:
            evidence.append(path)
            continue
        targets = _CHANGED_TEST_MAP.get(path, [])
        name = Path(path).name
        if path.startswith("tests/") and name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")) and (
            (ROOT / path).is_file() or path not in _CHANGED_TEST_MAP
        ):
            targets = [path]
        if path in _AGENT_DOC_PATHS or (path.startswith("docs/") and path.endswith(".md")):
            targets = ["tests/unit/test_agent_docs.py"]

        if targets:
            mapped.append(path)
            tests.update(targets)
        else:
            unmapped.append(path)

    missing = sorted(t for t in tests if not (ROOT / t.partition("::")[0]).is_file())
    # A whole-file target already covers every node explicitly routed to that file.
    selection = sorted(t for t in tests if "::" not in t or t.partition("::")[0] not in tests)
    return TestPlan(selection, mapped, unmapped, missing, evidence)


def _print_plan(plan: TestPlan, *, delivery: TestPlan, scopes: list[str], excluded: int) -> None:
    if scopes:
        print(f"Fast scope: {', '.join(scopes)} ({excluded} changed paths outside scope).")
        print("Delivery routes cover all changed paths.")
    for label, paths in (
        ("Mapped", plan.mapped),
        ("Archived evidence", plan.evidence),
        ("Unmapped", plan.unmapped),
        ("Missing test target", plan.missing),
    ):
        if paths:
            print(f"{label} ({len(paths)}):")
            for path in paths[:12]:
                print(f"  {path!r}")
            if len(paths) > 12:
                print(f"  … {len(paths) - 12} more (use --plan --json for all paths)")
    if delivery.unmapped or delivery.missing:
        print(
            "Incomplete delivery routing. Full default offline suite selected "
            f"({len(delivery.unmapped)} unmapped, {len(delivery.missing)} missing test targets)."
        )
    if plan.iteration_targets:
        print("Fast targets (acceptance-marked cases excluded):", " ".join(plan.iteration_targets))
    if delivery.integration_targets:
        print("Integration targets for delivery:", " ".join(delivery.integration_targets))
    if delivery.targets:
        print("Canonical pytest targets:", " ".join(delivery.targets))
    else:
        print("No changes to route. Static checks only.")


def _scope_paths(changed: list[str], requested: list[str]) -> tuple[list[str], list[str]]:
    scopes = []
    for value in requested:
        path = Path(value.replace("\\", "/"))
        if path.anchor or ".." in path.parts or path.as_posix() in ("", ".") or ":" in value:
            raise ValueError(f"--path requires a repository-relative file or directory: {value!r}")
        scopes.append(path.as_posix())
    selected = [
        path for path in changed if any(path == scope or path.startswith(scope + "/") for scope in scopes)
    ]
    if not selected:
        raise ValueError("No changed paths match --path. Check the comparison base and scope.")
    return scopes, selected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the repository's canonical verification gates.",
    )
    parser.add_argument(
        "targets",
        nargs="*",
        help="pytest targets (files, directories, or path::test). "
        "Omit to run the full unit + integration suites.",
    )
    parser.add_argument(
        "--changed",
        action="store_true",
        help="Route changed paths to tests, with a full offline fallback for incomplete routing.",
    )
    parser.add_argument("--base", help="Include committed changes since the merge base with this ref.")
    parser.add_argument(
        "--path", action="append", default=[],
        help="Limit fast planning or iteration to this repository-relative changed file or directory (repeatable).",
    )
    parser.add_argument("--plan", action="store_true", help="Print changed-test routing without running checks.")
    parser.add_argument("--json", action="store_true", help="Emit the test plan as JSON.")
    parser.add_argument("--iterate", action="store_true", help="Run focused pytest targets only during iteration.")
    parser.add_argument("--compact", action="store_true", help="Bound iteration output; retain all selected tests and exit status.")
    parser.add_argument(
        "--ci",
        action="store_true",
        help="CI mode: skip git whitespace checks (the checkout is already clean).",
    )
    parser.add_argument(
        "--ci-shard",
        help="Execute one disjoint partition of the complete CI pytest collection.",
    )
    args = parser.parse_args(argv)

    if args.ci_shard is not None and (not args.ci or args.targets or args.changed):
        parser.error("--ci-shard requires the full --ci suite")

    if (args.base is not None or args.plan) and not args.changed:
        parser.error("--base and --plan require --changed")
    if args.path and (not args.changed or not (args.plan or args.iterate)):
        parser.error("--path requires --changed with --plan or --iterate. Delivery covers the unscoped changes.")
    if args.json and not args.plan:
        parser.error("--json requires --plan")
    if args.iterate and (args.ci or args.plan or not (args.changed or args.targets)):
        parser.error("--iterate requires focused targets or --changed, with neither --plan nor --ci")
    if args.compact and not args.iterate:
        parser.error("--compact requires --iterate; canonical delivery output is unchanged")
    if args.changed and args.targets:
        parser.error("--changed cannot be combined with explicit pytest targets")

    plan = None
    if args.changed:
        try:
            changed = _changed_files(args.base)
            delivery = _test_plan(changed)
            scopes, selected = _scope_paths(changed, args.path) if args.path else ([], changed)
            plan = _test_plan(selected) if scopes else delivery
        except ValueError as exc:
            parser.error(str(exc))
        except subprocess.CalledProcessError as exc:
            detail = exc.stderr.decode(errors="replace").strip()
            parser.error(f"Could not determine changed paths. {detail}")
        if args.iterate and not plan.iteration_targets:
            _print_plan(plan, delivery=delivery, scopes=scopes, excluded=len(changed) - len(selected))
            parser.error("--iterate needs complete, nonempty test routing with a fast unit target. Use canonical checks for delivery.")
        if args.json:
            print(json.dumps({
                **asdict(plan),
                "targets": delivery.targets,
                "iteration_targets": plan.iteration_targets,
                "integration_targets": delivery.integration_targets,
                "scope": scopes,
                "excluded_path_count": len(changed) - len(selected),
                "delivery_unmapped": delivery.unmapped,
                "delivery_missing": delivery.missing,
                "iteration_mark_expression": "not acceptance",
            }))
        else:
            _print_plan(plan, delivery=delivery, scopes=scopes, excluded=len(changed) - len(selected))
        if args.plan:
            return 0

    env = _environment()
    py = sys.executable

    if args.iterate:
        targets = plan.iteration_targets if plan else args.targets
        marker = ["-m", "not acceptance"] if plan else []
        iteration = [py, "-m", "pytest", *targets, *marker, "-q", "--tb=short"]
        if args.compact:
            _run_bounded_iteration(iteration, env)
        else:
            _run("iteration tests", iteration, env)
        print("Iteration tests passed. Use canonical checks for delivery.")
        return 0

    _run("ruff", [py, "-m", "ruff", "check", "src", "tests", "evals", "scripts", "integrations"], env)

    if plan is not None:
        if plan.targets:
            _run("changed tests", [py, "-m", "pytest", *plan.targets, "-q"], env)
    elif args.targets:
        _run("focused tests", [py, "-m", "pytest", *args.targets, "-q"], env)
    else:
        durations = ["--durations=15", "--durations-min=1", "--timeout=90", "--timeout-method=thread",
                     "-o", "faulthandler_timeout=60", "-p", "scripts.ci_diagnostics"] if args.ci else []
        shard = ["-p", "scripts.ci_shards", "--psyche-ci-shard", args.ci_shard] if args.ci_shard else []
        label = f"CI test shard ({args.ci_shard})" if args.ci_shard else "full test suite"
        _run(label, [py, "-m", "pytest", "tests", "-vv" if args.ci else "-q", *durations, *shard], env)

    _run("compileall", [py, "-m", "compileall", "-q", "src", "tests", "evals", "scripts", "integrations"], env)

    if not args.ci:
        _run("git diff --check", ["git", "diff", "--check"], env)
        _run("git diff --cached --check", ["git", "diff", "--cached", "--check"], env)

    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
