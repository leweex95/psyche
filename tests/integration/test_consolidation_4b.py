import asyncio
import sys

import pytest

from psyche.memory.consolidation import SemanticConsolidator
from psyche.storage.database import Database

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")


def db(tmp_path):
    d = tmp_path / "data"
    d.mkdir(parents=True, exist_ok=True)
    return Database(d)


class FakeProvider:
    def __init__(self, items):
        self.items = items
        self.calls = 0

    async def generate_structured(self, messages, response_model):
        self.calls += 1
        return response_model(items=self.items)


def make_memories(database):
    s1 = database.import_document("a.md", "source a", "h1-unique")
    s2 = database.import_document("b.md", "source b", "h2-unique")
    candidate = database.add_memory("I must achieve to be worthy.", "belief", s1, status="pending")
    existing = database.add_memory("I need to achieve to feel worthy.", "belief", s2, status="approved")
    return candidate, existing, s1, s2


def test_exact_duplicate_fast_path_no_provider(tmp_path):
    database = db(tmp_path)
    s = database.import_document("a.md", "source", "h1-unique")
    m1 = database.add_memory("I value close friendships.", "belief", s, status="approved")
    m2 = str(__import__("uuid").uuid4())
    now = database.now()
    database.conn.execute(
        "INSERT INTO memories (id, category, statement, epistemic_status, importance, confidence, "
        "status, source_id, created_at, updated_at, source_type, source_span, claimant, uncertainty, "
        "temporal_context, event_time) VALUES (?, 'belief', ?, 'user_reported', 3, 1.0, 'pending', ?, ?, ?, 'document', '', 'user', 0, NULL, NULL)",
        (m2, "I value close friendships.", s, now, now),
    )
    database.conn.execute("INSERT INTO memory_sources (memory_id, source_id, source_type, source_span, created_at) VALUES (?, ?, 'document', '', ?)", (m2, s, now))
    database.conn.commit()
    provider = FakeProvider([])
    consolidator = SemanticConsolidator(provider, database)
    proposals = asyncio.run(consolidator.classify_candidate(m2))
    assert provider.calls == 0
    assert len(proposals) == 1
    assert proposals[0]["classification"] == "DUPLICATE"
    # explicit acceptance is required before application
    assert database.review_consolidation_proposal(proposals[0]["id"], True) is True
    assert database.apply_consolidation_proposal(proposals[0]["id"]) is True
    assert len(database.get_memory_sources(m1)) >= 1
    assert database.get_memory(m2)["status"] == "superseded"
    database.close()


def test_provider_classification_and_invalid_outputs(tmp_path):
    database = db(tmp_path)
    candidate, existing, s1, s2 = make_memories(database)
    items = [
        {
            "candidate_id": candidate,
            "existing_memory_id": existing,
            "classification": "REFINEMENT",
            "rationale": "More specific",
            "evidence_refs": [s2],
            "classifier_uncertainty": True,
            "proposed_relation_type": None,
        },
        {
            "candidate_id": candidate,
            "existing_memory_id": "missing",
            "classification": "RELATED",
            "rationale": "bad id",
            "evidence_refs": [],
            "classifier_uncertainty": False,
            "proposed_relation_type": None,
        },
        {
            "candidate_id": candidate,
            "existing_memory_id": existing,
            "classification": "BOGUS",
            "rationale": "bad enum",
            "evidence_refs": [],
            "classifier_uncertainty": False,
            "proposed_relation_type": None,
        },
        {
            "candidate_id": candidate,
            "existing_memory_id": existing,
            "classification": "RELATED",
            "rationale": "fabricated evidence",
            "evidence_refs": ["not-a-source"],
            "classifier_uncertainty": False,
            "proposed_relation_type": "NOT_A_RELATION",
        },
    ]
    provider = FakeProvider(items)
    consolidator = SemanticConsolidator(provider, database)
    proposals = asyncio.run(consolidator.classify_candidate(candidate))
    assert len(proposals) == 1
    assert proposals[0]["classification"] == "REFINEMENT"
    # rejected proposals cannot silently recur
    assert database.review_consolidation_proposal(proposals[0]["id"], False) is True
    proposals2 = asyncio.run(consolidator.classify_candidate(candidate))
    assert proposals2 == []
    database.close()


def test_rejected_candidate_never_enters_consolidation_classification(tmp_path):
    database = db(tmp_path)
    candidate, existing, _, _ = make_memories(database)
    assert database.set_memory_status(candidate, "rejected")
    provider = FakeProvider([])

    proposals = asyncio.run(SemanticConsolidator(provider, database).classify_candidate(candidate))

    assert proposals == []
    assert provider.calls == 0
    assert database.list_consolidation_proposals() == []
    assert database.get_memory(existing)["status"] == "approved"
    database.close()


def test_quarantined_claim_cannot_be_retrieved_related_or_consolidated(tmp_path):
    database = db(tmp_path)
    source_a = database.import_document("quarantine-a.md", "source a", "quarantine-h1")
    source_b = database.import_document("quarantine-b.md", "source b", "quarantine-h2")
    candidate = database.add_memory(
        "Synthetic quarantined claim xyz987.", "belief", source_a, status="pending",
    )
    existing = database.add_memory(
        "Approved comparison claim.", "belief", source_b, status="approved",
    )
    assert database.set_memory_status(candidate, "quarantined")
    provider = FakeProvider([])

    assert database.search_memories("xyz987") == []
    assert database.propose_memory_relation(candidate, existing, "RELATED_TO") is None
    assert database.create_consolidation_proposal(
        candidate, existing, "RELATED", "Synthetic quarantined pair",
    ) is None
    assert asyncio.run(SemanticConsolidator(provider, database).classify_candidate(candidate)) == []
    assert provider.calls == 0
    database.close()


def test_apply_relationship_and_invalidation(tmp_path):
    database = db(tmp_path)
    candidate, existing, s1, s2 = make_memories(database)
    provider = FakeProvider([{
        "candidate_id": candidate,
        "existing_memory_id": existing,
        "classification": "RELATED",
        "rationale": "connected",
        "evidence_refs": [s1],
        "classifier_uncertainty": False,
        "proposed_relation_type": "RELATED_TO",
    }])
    consolidator = SemanticConsolidator(provider, database)
    proposals = asyncio.run(consolidator.classify_candidate(candidate))
    assert len(proposals) == 1
    assert database.review_consolidation_proposal(proposals[0]["id"], True) is True
    assert database.apply_consolidation_proposal(proposals[0]["id"]) is True
    rels = database.get_memory_relations(candidate)
    assert any(r[5] == "RELATED_TO" for r in rels)
    # correction invalidates proposal
    database.correct_memory(existing, "Corrected existing belief.")
    remaining = database.list_consolidation_proposals(candidate_memory_id=candidate)
    assert all(p["status"] == "invalidated" for p in remaining)
    database.close()


def test_cloud_disabled_raises(tmp_path):
    database = db(tmp_path)
    candidate, existing, s1, s2 = make_memories(database)
    provider = FakeProvider([])
    consolidator = SemanticConsolidator(provider, database, cloud_processing_allowed=False)
    with pytest.raises(PermissionError):
        asyncio.run(consolidator.classify_candidate(candidate))
    database.close()


def test_provider_failure_retains_candidates(tmp_path):
    database = db(tmp_path)
    candidate, existing, s1, s2 = make_memories(database)

    class FailingProvider:
        async def generate_structured(self, messages, response_model):
            raise RuntimeError("provider down")

    consolidator = SemanticConsolidator(FailingProvider(), database)
    proposals = asyncio.run(consolidator.classify_candidate(candidate))
    assert proposals == []
    assert database.get_memory(candidate)["status"] == "pending"
    database.close()
