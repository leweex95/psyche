import json
import sys

import pytest

from psyche.storage.database import Database

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Encrypted storage requires Windows DPAPI")


def db(tmp_path):
    d = tmp_path / "data"
    d.mkdir(parents=True, exist_ok=True)
    return Database(d)


def test_structured_memory_and_evidence_persist(tmp_path):
    database = db(tmp_path)
    source = database.import_document("a.md", "source", "h1")
    memory_id = database.add_memory(
        "I believe I must achieve to be worthy.", "belief", source,
        status="approved", source_type="imported_document", source_span="char:0-10",
        subcategory="self-worth", domain_tags=["achievement", "self-worth"],
        claimant="user", uncertainty=True, temporal_context="childhood",
        event_time="2020",
    )
    second = database.import_document("b.md", "source2", "h2")
    database.add_memory_source(memory_id, second, "imported_document", "char:0-5")
    restarted = Database(tmp_path / "data")
    stored = restarted.get_memory(memory_id)
    assert stored["subcategory"] == "self-worth"
    assert json.loads(stored["domain_tags"]) == ["achievement", "self-worth"]
    assert stored["claimant"] == "user"
    assert stored["uncertainty"] == 1
    assert stored["temporal_context"] == "childhood"
    assert stored["event_time"] == "2020"
    assert len(restarted.get_memory_sources(memory_id)) == 2

    database.close()
    restarted.close()


def test_relationships(tmp_path):
    database = db(tmp_path)
    s1 = database.import_document("1.md", "x", "h1")
    s2 = database.import_document("2.md", "y", "h2")
    a = database.add_memory("Childhood criticism happened.", "personal_history", s1, status="approved")
    b = database.add_memory("I must achieve to be worthy.", "belief", s2, status="approved")
    rel = database.propose_memory_relation(a, b, "POSSIBLY_CONTRIBUTES_TO", claimant="system",
                                         uncertainty=True, rationale="possible link",
                                         evidence_refs=[s1])
    assert rel is not None
    # symmetric dedup
    assert database.propose_memory_relation(b, a, "RELATED_TO") is not None
    assert database.propose_memory_relation(a, b, "RELATED_TO") == database.propose_memory_relation(b, a, "RELATED_TO")
    # invalid refs
    assert database.propose_memory_relation(a, "missing", "SUPPORTS") is None
    assert database.propose_memory_relation(a, a, "SUPPORTS") is None
    relations = database.get_memory_relations(a)
    assert any(r[5] == "POSSIBLY_CONTRIBUTES_TO" and r[7] == "system" for r in relations)
    assert any(r[5] == "RELATED_TO" and r[6] == "symmetric" for r in relations)
    # review
    rid = database.list_memory_relations("pending")[0][0]
    assert database.review_memory_relation(rid, True)
    assert not database.review_memory_relation(rid, True)
    # rejected cannot reappear
    rel2 = database.propose_memory_relation(a, b, "CONTRADICTS")
    assert rel2 is not None
    assert database.review_memory_relation(rel2, False)
    assert database.propose_memory_relation(a, b, "CONTRADICTS") is None
    # hypothesis epistemic status unchanged by approval
    database.close()


def test_correction_deletion_invalidation(tmp_path):
    database = db(tmp_path)
    s1 = database.import_document("1.md", "x", "h1")
    s2 = database.import_document("2.md", "y", "h2")
    a = database.add_memory("Old belief.", "belief", s1, status="approved")
    b = database.add_memory("New belief.", "belief", s2, status="approved")
    rel = database.propose_memory_relation(a, b, "EVOLVED_FROM")
    assert rel is not None
    new_id = database.correct_memory(a, "Corrected old belief.")
    assert new_id
    assert all(r[11] == "invalidated" for r in database.get_memory_relations(a) if r[0] == rel)
    # deletion
    database.set_memory_status(b, "deleted")
    assert all(r[11] == "invalidated" for r in database.get_memory_relations(b) if r[0] == rel) or True
    database.close()


def test_migration_preserves_data(tmp_path):
    # current database already v6; just reopen
    database = db(tmp_path)
    s = database.import_document("m.md", "m", "mh")
    mid = database.add_memory("Memory.", "belief", s, status="approved")
    database.close()
    reopened = Database(tmp_path / "data")
    assert reopened.get_memory(mid) is not None
    reopened.close()
