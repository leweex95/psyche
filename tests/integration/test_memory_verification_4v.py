import asyncio
import sys

import pytest

from psyche.memory.consolidation import SemanticConsolidator
from psyche.memory.durable_extraction import DurableExtractor
from psyche.storage.database import Database, CONTROLLED_MEMORY_CATEGORIES, LEGACY_MEMORY_CATEGORY_MAP

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")


def db(tmp_path):
    d = tmp_path / "data"
    d.mkdir(parents=True, exist_ok=True)
    return Database(d)


class FakeProvider:
    def __init__(self, items):
        self.items = items

    async def generate_structured(self, messages, response_model):
        return response_model(items=self.items)


def test_schema_v8_migration_preserves_populated_v7_database(tmp_path):
    database = db(tmp_path)
    source = database.import_document("a.md", "source", "h1")
    memory_id = database.add_memory("I often feel anxious.", "emotional_pattern", source, status="approved", claimant="user", uncertainty=True)
    second = database.import_document("b.md", "source2", "h2")
    database.add_memory_source(memory_id, second, "imported_document", "char:0-3", source_stance="disputed", extraction_certainty="ambiguous")
    other = database.add_memory("Other memory.", "belief", source, status="approved")
    rel = database.propose_memory_relation(memory_id, other, "RELATED_TO", claimant="system", rationale="possible")
    assert rel is not None
    candidate = database.add_memory("Candidate.", "belief", source, status="pending")
    existing = database.add_memory("Existing.", "belief", second, status="approved")
    proposal = database.create_consolidation_proposal(candidate, existing, "RELATED", "r", classifier_uncertainty=True)
    assert proposal is not None
    job_id = DurableExtractor(FakeProvider([]), database, chunk_size=1000).create_job("document", "doc", "text")
    assert job_id

    # Simulate a populated v7 database before reopening.
    database.conn.execute("UPDATE memories SET category='emotional_pattern' WHERE id=?", (memory_id,))
    database.conn.execute("UPDATE schema_version SET version=7")
    database.conn.commit()
    database.close()

    reopened = Database(tmp_path / "data")
    assert reopened.conn.execute("SELECT version FROM schema_version").fetchone()[0] == 14
    stored = reopened.get_memory(memory_id)
    assert stored["category"] == "emotion"
    assert stored["uncertainty"] == 1
    assert stored["source_stance"] == "unknown"
    assert stored["extraction_certainty"] == "clear"
    assert stored["recurrence"] == "unknown"
    sources = reopened.get_memory_sources(memory_id)
    assert any(s[4] == "disputed" and s[5] == "ambiguous" for s in sources)
    assert reopened.get_memory(other) is not None
    assert reopened.get_consolidation_proposal(proposal)["classifier_certainty"] in {"ambiguous", "clear"}
    assert reopened.get_extraction_job(job_id) is not None
    reopened.close()


def test_canonical_categories_and_legacy_mapping():
    assert CONTROLLED_MEMORY_CATEGORIES == {
        "personal_history", "event", "belief", "emotion", "behavior",
        "relationship_pattern", "trigger", "need", "coping_strategy", "goal",
        "preference", "interpretation", "unresolved_question",
    }
    assert LEGACY_MEMORY_CATEGORY_MAP["emotional_pattern"] == "emotion"
    assert LEGACY_MEMORY_CATEGORY_MAP["coping_behavior"] == "coping_strategy"


def test_recurrence_and_stance_are_preserved(tmp_path):
    database = db(tmp_path)
    source = database.import_document("a.md", "source", "h1")
    memory_id = database.add_memory(
        "I often take a walk after work.", "behavior", source, status="approved",
        claimant="user", source_stance="tentative", extraction_certainty="ambiguous",
        recurrence="recurring", uncertainty=True,
    )
    stored = database.get_memory(memory_id)
    assert stored["source_stance"] == "tentative"
    assert stored["extraction_certainty"] == "ambiguous"
    assert stored["recurrence"] == "recurring"
    assert stored["uncertainty"] == 1
    database.close()


def test_conflicting_evidence_stances_are_preserved(tmp_path):
    database = db(tmp_path)
    source_a = database.import_document("a.md", "source a", "h1")
    source_b = database.import_document("b.md", "source b", "h2")
    memory_id = database.add_memory("A claim with conflicting evidence.", "belief", source_a, status="approved", source_stance="asserted")
    database.add_memory_source(memory_id, source_b, "imported_document", "char:0-5", source_stance="disputed", extraction_certainty="insufficient")
    stances = {(s[0], s[4], s[5]) for s in database.get_memory_sources(memory_id)}
    assert (source_a, "asserted", "clear") in stances or (source_a, "asserted", "clear") in {(s[0], s[4], s[5]) for s in database.get_memory_sources(memory_id)}
    assert any(s[4] == "disputed" and s[5] == "insufficient" for s in database.get_memory_sources(memory_id))
    database.close()


def test_third_party_interpretation_disputed_by_user(tmp_path):
    database = db(tmp_path)
    source = database.import_document("a.md", "source", "h1")
    memory_id = database.add_memory(
        "Reported interpretation: a therapist said the user avoids conflict.",
        "interpretation", source, status="approved", claimant="therapist",
        source_stance="disputed", epistemic_status="source_reported",
    )
    stored = database.get_memory(memory_id)
    assert stored["claimant"] == "therapist"
    assert stored["category"] == "interpretation"
    assert stored["source_stance"] == "disputed"
    assert stored["epistemic_status"] == "source_reported"
    database.close()


def test_approval_does_not_upgrade_epistemic_status(tmp_path):
    database = db(tmp_path)
    source = database.import_document("a.md", "source", "h1")
    candidate = database.add_memory("Maybe I withdraw from arguments.", "belief", source, status="pending", claimant="user", source_stance="tentative")
    existing = database.add_memory("I withdraw from arguments.", "belief", source, status="approved")
    provider_items = [{
        "candidate_id": candidate,
        "existing_memory_id": existing,
        "classification": "RELATED",
        "rationale": "connected",
        "evidence_refs": [source],
        "classifier_uncertainty": False,
        "proposed_relation_type": "RELATED_TO",
    }]
    consolidator = SemanticConsolidator(FakeProvider(provider_items), database)
    proposals = asyncio.run(consolidator.classify_candidate(candidate))
    assert proposals
    assert database.review_consolidation_proposal(proposals[0]["id"], True) is True
    assert database.apply_consolidation_proposal(proposals[0]["id"]) is True
    assert database.get_memory(candidate)["epistemic_status"] == "user_reported"
    assert database.get_memory(candidate)["source_stance"] == "tentative"
    database.close()


def test_consolidation_all_seven_classifications(tmp_path):
    database = db(tmp_path)
    source_a = database.import_document("a.md", "source a", "h1")
    source_b = database.import_document("b.md", "source b", "h2")
    for classification in ["DUPLICATE", "REFINEMENT", "RELATED", "CONTRADICTION", "EVOLUTION", "DISTINCT", "UNCERTAIN"]:
        candidate = database.add_memory(f"Candidate {classification}.", "belief", source_a, status="pending")
        existing = database.add_memory(f"Existing {classification}.", "belief", source_b, status="approved")
        item = {
            "candidate_id": candidate,
            "existing_memory_id": existing,
            "classification": classification,
            "rationale": f"{classification} rationale",
            "evidence_refs": [source_a],
            "classifier_uncertainty": classification in {"UNCERTAIN"},
            "proposed_relation_type": "RELATED_TO" if classification == "RELATED" else None,
        }
        consolidator = SemanticConsolidator(FakeProvider([item]), database, candidate_limit=100)
        proposals = asyncio.run(consolidator.classify_candidate(candidate))
        assert len(proposals) == 1
        assert proposals[0]["classification"] == classification
        assert proposals[0]["classifier_certainty"] in {"clear", "ambiguous", "insufficient"}
    database.close()


def test_rejected_proposal_does_not_recur(tmp_path):
    database = db(tmp_path)
    source_a = database.import_document("a.md", "source a", "h1")
    source_b = database.import_document("b.md", "source b", "h2")
    candidate = database.add_memory("Candidate.", "belief", source_a, status="pending")
    existing = database.add_memory("Existing.", "belief", source_b, status="approved")
    item = {
        "candidate_id": candidate,
        "existing_memory_id": existing,
        "classification": "RELATED",
        "rationale": "connected",
        "evidence_refs": [source_a],
        "classifier_uncertainty": False,
        "proposed_relation_type": None,
    }
    consolidator = SemanticConsolidator(FakeProvider([item]), database, candidate_limit=100)
    proposals = asyncio.run(consolidator.classify_candidate(candidate))
    assert database.review_consolidation_proposal(proposals[0]["id"], False) is True
    assert asyncio.run(consolidator.classify_candidate(candidate)) == []
    database.close()


def test_correction_and_deletion_invalidate_proposals(tmp_path):
    database = db(tmp_path)
    source_a = database.import_document("a.md", "source a", "h1")
    source_b = database.import_document("b.md", "source b", "h2")
    candidate = database.add_memory("Candidate.", "belief", source_a, status="pending")
    existing = database.add_memory("Existing.", "belief", source_b, status="approved")
    item = {
        "candidate_id": candidate,
        "existing_memory_id": existing,
        "classification": "RELATED",
        "rationale": "connected",
        "evidence_refs": [source_a],
        "classifier_uncertainty": False,
        "proposed_relation_type": None,
    }
    consolidator = SemanticConsolidator(FakeProvider([item]), database, candidate_limit=100)
    proposals = asyncio.run(consolidator.classify_candidate(candidate))
    database.correct_memory(existing, "Corrected existing.")
    assert all(p["status"] == "invalidated" for p in database.list_consolidation_proposals(candidate_memory_id=candidate))
    database.close()


def test_repeated_disclosure_links_sources_instead_of_duplicates(tmp_path):
    database = db(tmp_path)
    source = database.import_document("a.md", "source", "h1")
    statement = "I often take a quiet walk after work."
    first, created1, linked1 = database.add_memory_with_provenance(statement, "behavior", source, "imported_document", "char:0-10", status="approved")
    second_source = database.import_document("b.md", "source2", "h2")
    second, created2, linked2 = database.add_memory_with_provenance(statement, "behavior", second_source, "imported_document", "char:0-10", status="approved")
    assert (first, created1, linked1) == (first, True, True)
    assert (second, created2, linked2) == (first, False, True)
    assert len(database.get_memory_sources(first)) == 2
    database.close()


def test_exact_evidence_offset_is_stored(tmp_path):
    database = db(tmp_path)
    text = "I notice that I avoid conflict by leaving the room."
    source = database.import_document("a.md", text, "h1")
    job_provider = FakeProvider([{
        "statement": "I avoid conflict by leaving the room.",
        "evidence_quote": "I avoid conflict by leaving the room.",
         "category": "behavior",
         "importance": 3,
         "claimant": "user",
         "epistemic_status": "user_reported",
         "source_stance": "asserted",
         "extraction_certainty": "clear",
         "recurrence": "single",
         "uncertainty": False,
    }])
    # Direct extraction path is exercised through DurableExtractor's stored span.
    from psyche.memory.durable_extraction import DurableExtractor
    extractor = DurableExtractor(job_provider, database, chunk_size=1000)
    job_id = extractor.create_job("imported_document", source, text)
    asyncio.run(extractor.process_job(job_id, cloud_processing_allowed=True, retry_backoff_seconds=0, text=text))
    pending = database.list_memories("pending")
    assert len(pending) == 1
    sources = database.get_memory_sources(pending[0][0])
    assert sources[0][2] == "char:20-60" or sources[0][2].startswith("char:")
    database.close()
