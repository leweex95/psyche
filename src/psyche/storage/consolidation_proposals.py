"""Persistence and transactional application of reviewed consolidation proposals."""

import json
import uuid

from .memory_relations import CONTROLLED_RELATION_TYPES


CONTROLLED_CLASSIFIER_CERTAINTIES = {"clear", "ambiguous", "insufficient"}


class ConsolidationProposalsMixin:
    """Apply approved proposals through the host database's transaction and lifecycle methods."""

    def _proposal_row_to_dict(self, row):
        if row is None:
            return None
        keys = ["id", "candidate_memory_id", "existing_memory_id", "classification",
                "rationale", "evidence_refs", "classifier_uncertainty", "classifier_certainty",
                "proposed_relation_type", "status", "input_fingerprint",
                "created_at", "updated_at", "reviewed_at", "applied_at"]
        return dict(zip(keys, row))

    def create_consolidation_proposal(self, candidate_memory_id: str, existing_memory_id: str,
                                     classification: str, rationale: str,
                                     evidence_refs=None, classifier_uncertainty=False,
                                     classifier_certainty=None, proposed_relation_type=None,
                                     input_fingerprint=None) -> str | None:
        classification = (classification or "").upper()
        if classification not in {"DUPLICATE", "REFINEMENT", "RELATED", "CONTRADICTION", "EVOLUTION", "DISTINCT", "UNCERTAIN"}:
            return None
        if proposed_relation_type is not None and proposed_relation_type not in CONTROLLED_RELATION_TYPES:
            return None
        if candidate_memory_id == existing_memory_id:
            return None
        candidate = self.get_memory(candidate_memory_id)
        existing = self.get_memory(existing_memory_id)
        if candidate is None or existing is None:
            return None
        if candidate["status"] not in {"pending", "approved"} or existing["status"] not in {"pending", "approved"}:
            return None
        if evidence_refs is None:
            evidence_refs = []
        if classifier_certainty is None:
            classifier_certainty = "ambiguous" if bool(classifier_uncertainty) else "clear"
        if classifier_certainty not in CONTROLLED_CLASSIFIER_CERTAINTIES:
            raise ValueError(f"Unknown classifier certainty: {classifier_certainty}")
        classifier_uncertainty = bool(classifier_uncertainty) or classifier_certainty != "clear"
        if isinstance(evidence_refs, str):
            try:
                evidence_refs = json.loads(evidence_refs)
            except json.JSONDecodeError:
                evidence_refs = [evidence_refs]
        source_ids = {s[0] for s in self.get_memory_sources(candidate_memory_id)} | {s[0] for s in self.get_memory_sources(existing_memory_id)}
        if (not isinstance(evidence_refs, (list, tuple))
                or any(not isinstance(source_id, str) for source_id in evidence_refs)
                or not set(evidence_refs).issubset(source_ids)):
            return None
        evidence_refs = json.dumps(evidence_refs, ensure_ascii=False)
        now = self.now()
        existing_row = self.conn.execute(
            "SELECT id, status FROM consolidation_proposals WHERE candidate_memory_id=? AND existing_memory_id=? AND classification=?",
            (candidate_memory_id, existing_memory_id, classification),
        ).fetchone()
        if existing_row is not None:
            if existing_row[1] in {"rejected", "invalidated"}:
                return None
            return existing_row[0]
        if input_fingerprint is not None:
            prior = self.conn.execute(
                "SELECT id, status FROM consolidation_proposals WHERE input_fingerprint=? AND status IN ('rejected','invalidated')",
                (input_fingerprint,),
            ).fetchone()
            if prior is not None:
                return None
        proposal_id = str(uuid.uuid4())
        self.conn.execute(
            """INSERT INTO consolidation_proposals (
               id, candidate_memory_id, existing_memory_id, classification, rationale,
               evidence_refs, classifier_uncertainty, classifier_certainty, proposed_relation_type, status,
               input_fingerprint, created_at, updated_at, reviewed_at, applied_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, NULL, NULL)""",
            (proposal_id, candidate_memory_id, existing_memory_id, classification,
             rationale or "", evidence_refs, int(bool(classifier_uncertainty)), classifier_certainty,
             proposed_relation_type, input_fingerprint, now, now),
        )
        self._commit()
        return proposal_id

    find_consolidation_proposal = create_consolidation_proposal

    def get_consolidation_proposal(self, proposal_id: str):
        row = self.conn.execute(
            "SELECT id, candidate_memory_id, existing_memory_id, classification, rationale, "
            "evidence_refs, classifier_uncertainty, classifier_certainty, proposed_relation_type, status, "
            "input_fingerprint, created_at, updated_at, reviewed_at, applied_at "
            "FROM consolidation_proposals WHERE id=?", (proposal_id,),
        ).fetchone()
        return self._proposal_row_to_dict(row)

    def list_consolidation_proposals(self, status: str | None = None,
                                     candidate_memory_id: str | None = None,
                                     existing_memory_id: str | None = None):
        sql = ("SELECT id, candidate_memory_id, existing_memory_id, classification, rationale, "
               "evidence_refs, classifier_uncertainty, classifier_certainty, proposed_relation_type, status, "
               "input_fingerprint, created_at, updated_at, reviewed_at, applied_at "
               "FROM consolidation_proposals")
        clauses = []
        args = []
        if status is not None:
            clauses.append("status=?")
            args.append(status)
        if candidate_memory_id is not None:
            clauses.append("candidate_memory_id=?")
            args.append(candidate_memory_id)
        if existing_memory_id is not None:
            clauses.append("existing_memory_id=?")
            args.append(existing_memory_id)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at"
        return [self._proposal_row_to_dict(r) for r in self.conn.execute(sql, tuple(args)).fetchall()]

    def review_consolidation_proposal(self, proposal_id: str, accept: bool) -> bool:
        row = self.conn.execute("SELECT status FROM consolidation_proposals WHERE id=?", (proposal_id,)).fetchone()
        if row is None or row[0] not in {"pending"}:
            return False
        status = "accepted" if accept else "rejected"
        now = self.now()
        self.conn.execute(
            "UPDATE consolidation_proposals SET status=?, reviewed_at=?, updated_at=? WHERE id=?",
            (status, now, now, proposal_id),
        )
        self._commit()
        return True

    accept_consolidation_proposal = review_consolidation_proposal
    reject_consolidation_proposal = lambda self, proposal_id: self.review_consolidation_proposal(proposal_id, False)

    def _memory_timestamp_value(self, memory):
        if not memory:
            return None
        for key in ("event_time", "temporal_context"):
            value = memory.get(key)
            if value not in (None, ""):
                return ("semantic", str(value))
        value = memory.get("created_at")
        if value not in (None, ""):
            return ("created", str(value))
        return None

    def _evolution_endpoints(self, candidate, existing):
        # Returns (newer_memory_id, older_memory_id). Candidate is assumed newer
        # when chronology is unknown or equal, preserving both records.
        newer_id = candidate["id"]
        older_id = existing["id"]
        candidate_time = self._memory_timestamp_value(candidate)
        existing_time = self._memory_timestamp_value(existing)
        if (candidate_time is not None and existing_time is not None
                and candidate_time[0] == existing_time[0]
                and existing_time[1] > candidate_time[1]):
            newer_id, older_id = existing["id"], candidate["id"]
        return newer_id, older_id

    def apply_consolidation_proposal(self, proposal_id: str) -> bool:
        proposal = self.get_consolidation_proposal(proposal_id)
        if proposal is None:
            return False
        if proposal["status"] == "applied":
            return True
        # Explicit acceptance is required; pending proposals are not auto-accepted.
        if proposal["status"] != "accepted":
            return False
        candidate = self.get_memory(proposal["candidate_memory_id"])
        existing = self.get_memory(proposal["existing_memory_id"])
        if (candidate is None or existing is None
                or candidate["status"] not in {"pending", "approved"}
                or existing["status"] not in {"pending", "approved"}):
            self.invalidate_consolidation_proposals_for_memory(proposal["candidate_memory_id"])
            self.invalidate_consolidation_proposals_for_memory(proposal["existing_memory_id"])
            return False
        classification = proposal["classification"]
        candidate_id = proposal["candidate_memory_id"]
        existing_id = proposal["existing_memory_id"]
        evidence_refs = proposal.get("evidence_refs")
        try:
            evidence_refs = json.loads(evidence_refs) if isinstance(evidence_refs, str) else (evidence_refs or [])
        except (TypeError, json.JSONDecodeError):
            evidence_refs = []

        self._applying_proposal_id = proposal_id
        self._transaction_depth = getattr(self, "_transaction_depth", 0) + 1
        depth = self._transaction_depth
        committed = False
        try:
            if depth == 1:
                self.conn.execute("BEGIN IMMEDIATE")
            now0 = self.now()
            cur = self.conn.execute(
                "UPDATE consolidation_proposals SET status='applied', applied_at=?, updated_at=? "
                "WHERE id=? AND status='accepted'",
                (now0, now0, proposal_id),
            )
            if cur.rowcount != 1:
                raise RuntimeError("failed to mark proposal applied")
            if classification == "DUPLICATE":
                for source in self.get_memory_sources(candidate_id):
                    # Preserve source identity, type, span, stance, and certainty.
                    self.add_memory_source(existing_id, source[0], source[1], source[2],
                                         source[4] if len(source) > 4 else None,
                                         source[5] if len(source) > 5 else None)
                if not self.set_memory_status(candidate_id, "superseded"):
                    raise RuntimeError("failed to supersede duplicate candidate")
            elif classification == "REFINEMENT":
                for source in self.get_memory_sources(candidate_id):
                    self.add_memory_source(existing_id, source[0], source[1], source[2],
                                         source[4] if len(source) > 4 else None,
                                         source[5] if len(source) > 5 else None)
                for source in self.get_memory_sources(existing_id):
                    self.add_memory_source(candidate_id, source[0], source[1], source[2],
                                         source[4] if len(source) > 4 else None,
                                         source[5] if len(source) > 5 else None)
                if not self.set_memory_status(existing_id, "superseded"):
                    raise RuntimeError("failed to supersede refined predecessor")
                if not self.set_memory_status(candidate_id, "approved"):
                    raise RuntimeError("failed to approve refined candidate")
            elif classification in {"RELATED", "CONTRADICTION", "EVOLUTION"}:
                relation_type = proposal["proposed_relation_type"]
                if relation_type is None:
                    relation_type = {"RELATED": "RELATED_TO", "CONTRADICTION": "CONTRADICTS", "EVOLUTION": "EVOLVED_FROM"}[classification]
                if classification == "EVOLUTION" and relation_type == "EVOLVED_FROM":
                    memory_id, related_memory_id = self._evolution_endpoints(candidate, existing)
                else:
                    memory_id, related_memory_id = candidate_id, existing_id
                rid = self.propose_memory_relation(
                    memory_id, related_memory_id, relation_type,
                    claimant="system",
                    uncertainty=bool(proposal["classifier_uncertainty"]) or proposal.get("classifier_certainty", "clear") != "clear",
                    rationale=proposal["rationale"],
                    evidence_refs=evidence_refs,
                )
                if rid is not None and not self.review_memory_relation(rid, True):
                    raise RuntimeError("failed to accept proposed relation")
            # DISTINCT and UNCERTAIN require no mutation.

            self._invalidate_profiles()
            if depth == 1:
                self.conn.commit()
                committed = True
            return True
        except Exception:
            if depth == 1 and not committed:
                self.conn.rollback()
            raise
        finally:
            self._applying_proposal_id = None
            self._transaction_depth = depth - 1

    def invalidate_consolidation_proposals_for_memory(self, memory_id: str) -> int:
        now = self.now()
        applying = getattr(self, "_applying_proposal_id", None)
        if applying is None:
            cur = self.conn.execute(
                "UPDATE consolidation_proposals SET status='invalidated', updated_at=? "
                "WHERE (candidate_memory_id=? OR existing_memory_id=?) AND status IN ('pending','accepted','applied')",
                (now, memory_id, memory_id),
            )
        else:
            cur = self.conn.execute(
                "UPDATE consolidation_proposals SET status='invalidated', updated_at=? "
                "WHERE (candidate_memory_id=? OR existing_memory_id=?) AND status IN ('pending','accepted','applied') "
                "AND id<>?",
                (now, memory_id, memory_id, applying),
            )
        self._commit()
        return cur.rowcount

    def invalidate_consolidation_proposals_for_source(self, source_id: str) -> int:
        """Invalidate proposals whose explicit evidence list cites a deleted source."""
        rows = self.conn.execute(
            "SELECT id, evidence_refs FROM consolidation_proposals "
            "WHERE status IN ('pending','accepted','applied')",
        ).fetchall()
        affected = []
        for proposal_id, encoded in rows:
            try:
                refs = json.loads(encoded or "[]")
            except (TypeError, json.JSONDecodeError):
                refs = []
            if isinstance(refs, list) and source_id in refs:
                affected.append(proposal_id)
        if not affected:
            return 0
        now = self.now()
        placeholders = ",".join("?" for _ in affected)
        cursor = self.conn.execute(
            f"UPDATE consolidation_proposals SET status='invalidated', updated_at=? "
            f"WHERE id IN ({placeholders}) AND status IN ('pending','accepted','applied')",
            (now, *affected),
        )
        self._commit()
        return cursor.rowcount
