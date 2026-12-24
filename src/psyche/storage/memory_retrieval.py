"""Approved-memory lookup, ranking, and accepted-relation expansion."""

import json

from ..memory.embeddings import cosine_similarity
from ..memory.retriever import rank_memories
from .memory_relations import CONTROLLED_RELATION_TYPES


class MemoryRetrievalMixin:
    """Retrieve eligible memories through the database's current connection."""

    def search_memories(self, query: str, limit=12, methodology="auto", weights=None,
                        embedding_provider=None, lexical_weight=None, semantic_weight=None,
                        semantic=None, hybrid=None, generate_missing_embeddings=True,
                        graph_neighbors=0, **kwargs):
        relevance_strategy = kwargs.get("relevance_strategy", "token")
        if relevance_strategy not in ("token", "token_char"):
            raise ValueError("Unknown memory relevance strategy")
        if embedding_provider is None:
            embedding_provider = (
                kwargs.get("provider", kwargs.get("embedder", kwargs.get("embedding_service")))
                or getattr(self, "embedding_provider", None)
            )
        if lexical_weight is None:
            lexical_weight = kwargs.get("lexical", kwargs.get("lexical_weight"))
            if lexical_weight is None:
                lexical_weight = getattr(self, "lexical_weight", None)
        if lexical_weight is None:
            hybrid_weights = kwargs.get("hybrid_weights", getattr(self, "hybrid_weights", None))
            if hybrid_weights is not None:
                lexical_weight = getattr(hybrid_weights, "lexical", None)
                if lexical_weight is None and isinstance(hybrid_weights, dict):
                    lexical_weight = hybrid_weights.get("lexical", hybrid_weights.get("lexical_weight"))
        if lexical_weight is None:
            lexical_weight = 0.5
        if semantic_weight is None:
            semantic_weight = kwargs.get("semantic_weight", kwargs.get("semantic"))
            if semantic_weight is None:
                semantic_weight = getattr(self, "semantic_weight", None)
        if semantic_weight is None:
            hybrid_weights = kwargs.get("hybrid_weights", getattr(self, "hybrid_weights", None))
            if hybrid_weights is not None:
                semantic_weight = getattr(hybrid_weights, "semantic", None)
                if semantic_weight is None and isinstance(hybrid_weights, dict):
                    semantic_weight = hybrid_weights.get("semantic", hybrid_weights.get("semantic_weight"))
        if semantic_weight is None:
            semantic_weight = 0.5
        if hybrid is not None:
            semantic_enabled = bool(hybrid)
        elif semantic is not None:
            semantic_enabled = bool(semantic)
        else:
            semantic_enabled = kwargs.get("semantic_enabled", getattr(self, "semantic_enabled", True))
        try:
            lexical_weight = float(lexical_weight)
            semantic_weight = float(semantic_weight)
        except (TypeError, ValueError):
            lexical_weight = 0.5
            semantic_weight = 0.5

        lexical_rows = self._lexical_memory_rows(query)
        if embedding_provider is None or not semantic_enabled:
            if not lexical_rows:
                return []
            ranked = rank_memories(lexical_rows, query, methodology, weights, relevance_strategy=relevance_strategy)
            return self._expand_accepted_memory_relations(ranked, limit, graph_neighbors)

        if generate_missing_embeddings:
            try:
                from ..memory.embeddings import MemoryEmbeddingService
                service = MemoryEmbeddingService(self, embedding_provider)
                for record in self.list_memories("approved"):
                    try:
                        service.embed_memory(record[0])
                    except Exception:
                        continue
            except Exception:
                pass

        try:
            query_vector = embedding_provider.embed(query)
        except Exception:
            if not lexical_rows:
                return []
            ranked = rank_memories(lexical_rows, query, methodology, weights, relevance_strategy=relevance_strategy)
            return self._expand_accepted_memory_relations(ranked, limit, graph_neighbors)

        semantic_scores = {}
        try:
            for record in self.list_memories("approved"):
                memory_id = record[0]
                embedding = self.get_memory_embedding(memory_id)
                if embedding is None:
                    continue
                if embedding.get("provider") != getattr(embedding_provider, "provider_id", None):
                    continue
                if embedding.get("model") != getattr(embedding_provider, "model_id", None):
                    continue
                semantic_scores[memory_id] = cosine_similarity(query_vector, embedding["vector"])
        except Exception:
            if not lexical_rows:
                return []
            ranked = rank_memories(lexical_rows, query, methodology, weights, relevance_strategy=relevance_strategy)
            return self._expand_accepted_memory_relations(ranked, limit, graph_neighbors)

        semantic_ids = []
        if semantic_scores:
            ranked_semantic = sorted(semantic_scores.items(), key=lambda item: item[1], reverse=True)
            pool_size = max(limit * 4, limit, 1)
            semantic_ids = [memory_id for memory_id, score in ranked_semantic[:pool_size] if score is not None and float(score) > 0.0]

        candidate_ids = list(dict.fromkeys([row[0] for row in lexical_rows] + semantic_ids))
        if not candidate_ids:
            return []
        rows_by_id = {row[0]: row for row in lexical_rows}
        for memory_id in semantic_ids:
            if memory_id in rows_by_id:
                continue
            row = self.conn.execute(
                """SELECT m.id,m.category,m.statement,m.epistemic_status,
                          m.importance,m.confidence,m.status,m.source_id,m.created_at,
                          (SELECT COUNT(*) FROM memory_sources ms WHERE ms.memory_id=m.id)
                   FROM memories m WHERE m.id=? AND m.status='approved'""",
                (memory_id,),
            ).fetchone()
            if row is not None:
                rows_by_id[memory_id] = row + (0.0,)

        rows = [rows_by_id[memory_id] for memory_id in candidate_ids if memory_id in rows_by_id]
        if not rows:
            return []
        ranked = rank_memories(
            rows, query, methodology, weights,
            semantic_scores=semantic_scores,
            relevance_strategy=relevance_strategy,
            lexical_weight=lexical_weight,
            semantic_weight=semantic_weight,
        )
        return self._expand_accepted_memory_relations(ranked, limit, graph_neighbors)

    def _expand_accepted_memory_relations(self, ranked, limit: int, graph_neighbors: int):
        """Append bounded, provenance-checked neighbors over reviewed relation edges.

        This never creates relationships. An edge must be explicitly accepted,
        use a controlled type, connect approved memories, and retain its evidence
        provenance. Expansion is one-hop and disabled when ``graph_neighbors`` is
        zero.
        """
        try:
            neighbor_limit = max(0, min(int(graph_neighbors), int(limit), 20))
            result_limit = max(0, int(limit))
        except (TypeError, ValueError):
            return ranked[:limit]
        if neighbor_limit == 0 or result_limit < 2 or not ranked:
            return ranked[:result_limit]

        seed_count = min(len(ranked), max(1, result_limit - neighbor_limit))
        seeds = ranked[:seed_count]
        selected = list(seeds)
        selected_ids = {row[0] for row in selected}
        expanded = 0
        for seed in seeds:
            relations = self.conn.execute(
                "SELECT id, memory_id, related_memory_id, relation_type, directionality, evidence_refs "
                "FROM memory_relations WHERE review_status='accepted' "
                "AND (memory_id=? OR related_memory_id=?) ORDER BY reviewed_at, id",
                (seed[0], seed[0]),
            ).fetchall()
            for relation_id, left_id, right_id, relation_type, directionality, evidence_json in relations:
                if relation_type not in CONTROLLED_RELATION_TYPES:
                    continue
                if seed[0] == left_id:
                    neighbor_id = right_id
                elif directionality == "symmetric":
                    neighbor_id = left_id
                else:
                    continue
                if neighbor_id in selected_ids:
                    continue
                try:
                    evidence_sources = json.loads(evidence_json or "[]")
                except (TypeError, json.JSONDecodeError):
                    continue
                if not isinstance(evidence_sources, list) or not evidence_sources:
                    continue
                left_sources = {row[0] for row in self.get_memory_sources(left_id)}
                right_sources = {row[0] for row in self.get_memory_sources(right_id)}
                if not set(evidence_sources).issubset(left_sources | right_sources):
                    continue
                neighbor = self.conn.execute(
                    "SELECT m.id,m.category,m.statement,m.epistemic_status,m.importance,m.confidence,"
                    "m.status,m.source_id,m.created_at,"
                    "(SELECT COUNT(*) FROM memory_sources ms WHERE ms.memory_id=m.id),0.0 "
                    "FROM memories m WHERE m.id=? AND m.status='approved'",
                    (neighbor_id,),
                ).fetchone()
                if neighbor is None:
                    continue
                relation_provenance = {
                    "relation_id": relation_id,
                    "relation_type": relation_type,
                    "evidence_sources": sorted(set(evidence_sources)),
                }
                selected.append(tuple(neighbor[:8]) + (relation_provenance,))
                selected_ids.add(neighbor_id)
                expanded += 1
                if expanded >= neighbor_limit or len(selected) >= result_limit:
                    break
            if expanded >= neighbor_limit or len(selected) >= result_limit:
                break

        if len(selected) < result_limit:
            selected.extend(row for row in ranked[seed_count:]
                            if row[0] not in selected_ids)
        return selected[:result_limit]

    def _lexical_memory_rows(self, query: str):
        terms = [term for term in query.split() if term.isalnum()]
        if not terms:
            return []
        expression = " OR ".join('"' + term.replace('"', '') + '"' for term in terms[:12])
        try:
            return self.conn.execute("""SELECT m.id,m.category,m.statement,m.epistemic_status,
                     m.importance,m.confidence,m.status,m.source_id,m.created_at,
                     (SELECT COUNT(*) FROM memory_sources ms WHERE ms.memory_id=m.id),
                     bm25(memories_fts)
              FROM memories_fts f JOIN memories m ON m.id=f.memory_id
              WHERE memories_fts MATCH ? AND m.status='approved'""",
              (expression,)).fetchall()
        except Exception:
            return []
