"""Memory extraction, review and lifecycle commands."""
import asyncio
import inspect

import typer

from ..storage.encryption import EncryptionError
from ..llm.cloud import ProviderError, providers_for
from ..memory.durable_extraction import DurableExtractor
from ..memory.embeddings import EmbeddingProviderError, MemoryEmbeddingService, embedding_provider_for
from .runtime import console, services, _close_provider_clients_sync, _require_cloud_processing
from .memory_context import memory_context_app

memory_app = typer.Typer(help="Review and manage memory")
memory_app.add_typer(memory_context_app, name="context")

@memory_app.command("show")
def memory_show():
    _, db = services()
    for row in db.list_memories():
        sources = db.get_memory_sources(row[0])
        source_text = ", ".join(f"{source[1]}:{source[0]} {source[2] or ''}" for source in sources)
        console.print(f"{row[0]} · {row[2]} [{row[3]} / {row[6]}] ({source_text})")
    db.close()


@memory_app.command("extract")
def memory_extract(
    document_id: str | None = typer.Option(None, "--document-id"),
    session_id: str | None = typer.Option(None, "--session-id"),
):
    """Extract source-grounded pending candidates from one imported document or session."""
    if bool(document_id) == bool(session_id):
        raise typer.BadParameter("Specify exactly one of --document-id or --session-id.")
    try:
        config, db = services()
        if not config.privacy.cloud_processing_allowed:
            db.close()
            raise typer.BadParameter("Cloud processing is disabled in configuration.")
        provider_registry = providers_for(config.llm)
        provider = provider_registry.for_operation("extraction")
    except (EncryptionError, ProviderError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    durable = DurableExtractor(
        provider,
        db,
        verification_provider=(
            provider_registry.for_operation("verification")
            if getattr(getattr(config, "verification", None), "enabled", False) else None
        ),
        verification_config=getattr(config, "verification", None),
        cloud_processing_allowed=config.privacy.cloud_processing_allowed,
    )
    try:
        if document_id:
            document = db.get_document(document_id)
            if document is None:
                raise typer.BadParameter("Document not found.")
            console.print("This sends the selected imported document to your configured LLM provider.")
            totals = asyncio.run(durable.process_source(
                "imported_document", document[0], document[2],
                cloud_processing_allowed=config.privacy.cloud_processing_allowed,
                require_source=True,
            ))
        else:
            if not db.session_exists(session_id):
                raise typer.BadParameter("Session not found.")
            messages = db.get_user_messages(session_id)
            if not messages:
                console.print("No user messages to extract.")
                return
            console.print("This sends the selected session's user messages to your configured LLM provider.")
            async def extract_messages():
                totals = {"added": 0, "linked": 0, "unchanged": 0, "rejected": 0,
                          "quarantined": 0, "partially_supported": 0,
                          "chunks_processed": 0, "chunks_failed": 0}
                for message_id, content in messages:
                    current = await durable.process_source(
                        "session_message", message_id, content,
                        cloud_processing_allowed=config.privacy.cloud_processing_allowed,
                        require_source=True,
                    )
                    for key in (
                        "added", "linked", "unchanged", "rejected",
                        "quarantined", "partially_supported",
                    ):
                        totals[key] += current.get(key, 0)
                    totals["chunks_processed"] += current.get("chunks_processed", 0)
                    totals["chunks_failed"] += current.get("chunks_failed", 0)
                return totals

            totals = asyncio.run(extract_messages())
        console.print(
            f"Extraction complete: {totals['added']} pending candidates added, "
            f"{totals['linked']} existing candidates linked to more evidence, "
            f"{totals['unchanged']} already-linked candidates unchanged, "
            f"{totals['rejected']} unsupported or indeterminate candidates quarantined, "
            f"{totals.get('partially_supported', 0)} partially supported candidates downgraded. "
            f"Chunks: {totals.get('chunks_processed', 0)} processed, "
            f"{totals.get('chunks_failed', 0)} failed."
        )
        console.print("Review pending items with `psyche memory review`; none were auto-approved.")
        console.print("Resume interrupted extraction by rerunning the same command; completed chunks are skipped.")
    except ProviderError as exc:
        console.print(f"[red]{exc}[/red] Any earlier chunks may already have created pending candidates; review them before retrying.")
    finally:
        try:
            _close_provider_clients_sync(provider_registry)
        finally:
            db.close()


@memory_app.command("search")
def memory_search(query: str):
    config, db = services()
    embedding_provider = None
    try:
        embedding_provider = embedding_provider_for(
            config.embeddings,
            cache_dir=config.data_dir / "models" / "embeddings",
        )
    except EmbeddingProviderError:
        embedding_provider = None
    kwargs = {}
    try:
        parameters = inspect.signature(db.search_memories).parameters if hasattr(db, "search_memories") else {}
    except (TypeError, ValueError, AttributeError):
        parameters = {}
    if "embedding_provider" in parameters:
        kwargs["embedding_provider"] = embedding_provider
    elif "provider" in parameters:
        kwargs["provider"] = embedding_provider
    rows = db.search_memories(query, **kwargs) if hasattr(db, "search_memories") else []
    for row in rows:
        console.print(f"{row[0]} · {row[2]} [{row[3]}]")
    db.close()


@memory_app.command("embed")
def memory_embed(force: bool = typer.Option(False, "--force", help="Regenerate existing vectors.")):
    """Generate local semantic vectors for pending and approved memories."""
    config, db = services()
    try:
        provider = embedding_provider_for(
            config.embeddings,
            cache_dir=config.data_dir / "models" / "embeddings",
        )
        generated, unchanged = MemoryEmbeddingService(db, provider).embed_active_memories(force=force)
    except EmbeddingProviderError as exc:
        raise typer.BadParameter(str(exc)) from exc
    finally:
        db.close()
    console.print(
        f"Local embedding complete: {generated} generated, {unchanged} already current. "
        "Vectors are stored in the encrypted database; retrieval can use them when semantic retrieval is enabled."
    )


@memory_app.command("review")
def memory_review():
    _, db = services()
    pending = db.list_memories("pending")
    console.print(f"Pending memory review: {db.count_memories('pending')}")
    if not pending:
        console.print("No memory candidates are pending review.")
        db.close()
        return
    grouped = {}
    for row in pending:
        grouped.setdefault(row[1], []).append(row)
    for category in sorted(grouped):
        console.print(f"[bold]{category}[/bold]")
        for row in grouped[category]:
            sources = db.get_memory_sources(row[0])
            console.print(f"  {row[0]} · {row[2]} [{row[3]}] (evidence: {sources})")
            choice = typer.prompt("Approve, reject, or skip", default="skip").strip().casefold()
            if choice in {"approve", "reject"}:
                if choice == "approve":
                    partial_audits = [
                        audit for audit in db.list_verification_audits(row[0])
                        if audit["verdict"] == "partially_supported"
                        and not audit["partial_reviewed"]
                    ]
                    if partial_audits:
                        console.print("Partially supported claim; review these unsupported or unresolved portions:")
                        for audit in partial_audits:
                            for reason in audit["reasons"]:
                                console.print(f"  - {reason}")
                        review_note = typer.prompt(
                            "Summarize your review of those portions before approval"
                        )
                        if not db.review_partial_verification(row[0], review_note):
                            console.print("Review note must be at least 8 characters; candidate remains pending.")
                            continue
                db.set_memory_status(row[0], "approved" if choice == "approve" else "rejected")
    db.close()


@memory_app.command("relate")
def memory_relate(
    memory_id: str,
    related_memory_id: str,
    relation_type: str = typer.Option("possible_contradiction", "--type"),
):
    """Flag two memories for human comparison; this does not change retrieval."""
    _, db = services()
    relation_id = db.propose_memory_relation(memory_id, related_memory_id, relation_type)
    db.close()
    if relation_id is None:
        raise typer.BadParameter("Could not relate these memories. Check their IDs, status, and relation type.")
    console.print(f"Pending relationship {relation_id}; both memories remain unchanged.")


@memory_app.command("consolidate")
def memory_consolidate(
    candidate_id: str = typer.Option(None, "--candidate-id"),
    all_pending: bool = typer.Option(False, "--all-pending"),
    candidate_limit: int = typer.Option(5, "--candidate-limit"),
):
    """Classify pending memory candidates against existing memories."""
    config, db = services()
    _require_cloud_processing(config, db)
    from psyche.memory.consolidation import SemanticConsolidator

    provider_registry = providers_for(config.llm)
    provider = provider_registry.for_operation("consolidation")
    consolidator = SemanticConsolidator(provider, db, candidate_limit=candidate_limit,
                                      cloud_processing_allowed=config.privacy.cloud_processing_allowed)
    if candidate_id:
        candidate_ids = [candidate_id]
    elif all_pending:
        candidate_ids = [row[0] for row in db.list_memories("pending")]
    else:
        raise typer.BadParameter("Provide --candidate-id or --all-pending.")
    try:
        proposals = asyncio.run(consolidator.classify_candidates(candidate_ids))
    finally:
        try:
            _close_provider_clients_sync(provider_registry)
        finally:
            db.close()
    console.print(f"Created or reused {len(proposals)} consolidation proposal(s).")


@memory_app.command("consolidate-candidate")
def memory_consolidate_candidate(candidate_id: str, candidate_limit: int = typer.Option(5, "--candidate-limit")):
    config, db = services()
    _require_cloud_processing(config, db)
    from psyche.memory.consolidation import SemanticConsolidator

    provider_registry = providers_for(config.llm)
    provider = provider_registry.for_operation("consolidation")
    consolidator = SemanticConsolidator(provider, db, candidate_limit=candidate_limit,
                                      cloud_processing_allowed=config.privacy.cloud_processing_allowed)
    try:
        proposals = asyncio.run(consolidator.classify_candidate(candidate_id))
    finally:
        try:
            _close_provider_clients_sync(provider_registry)
        finally:
            db.close()
    console.print(f"Created or reused {len(proposals)} consolidation proposal(s).")


@memory_app.command("review-consolidations")
def memory_review_consolidations():
    """Review semantic consolidation proposals."""
    _, db = services()
    proposals = db.list_consolidation_proposals("pending")
    for proposal in proposals:
        console.print(f"{proposal['id']} {proposal['classification']}")
        console.print(f"  candidate: {proposal['candidate_memory_id']}")
        console.print(f"  existing: {proposal['existing_memory_id']}")
        console.print(f"  rationale: {proposal['rationale']}")
        console.print(f"  relation: {proposal['proposed_relation_type']}")
        console.print(f"  classifier certainty: {proposal.get('classifier_certainty', 'clear')}")
        choice = typer.prompt("Action (accept/reject/skip)", default="skip")
        if choice == "accept":
            if db.review_consolidation_proposal(proposal["id"], True):
                db.apply_consolidation_proposal(proposal["id"])
        elif choice == "reject":
            db.review_consolidation_proposal(proposal["id"], False)
    db.close()


@memory_app.command("review-consolidation")
def memory_review_consolidation():
    memory_review_consolidations()


@memory_app.command("review-relations")
def memory_review_relations():
    """Review user-flagged possible contradictions or related memories."""
    _, db = services()
    for relation in db.list_memory_relations():
        (relation_id, memory_id, statement, related_id, related_statement,
         relation_type, _, _) = relation
        console.print(f"{relation_id} · {relation_type}")
        console.print(f"  {memory_id}: {statement}")
        console.print(f"  {related_id}: {related_statement}")
        choice = typer.prompt("Accept this relationship, dismiss it, or skip", default="skip").strip().casefold()
        if choice in {"accept", "dismiss"}:
            db.review_memory_relation(relation_id, choice == "accept")
    db.close()


@memory_app.command("evolve")
def memory_evolve(new_memory_id: str, old_memory_id: str):
    """Confirm that a newer sourced memory replaces an older approved memory."""
    _, db = services()
    try:
        new = next((row for row in db.list_memories() if row[0] == new_memory_id), None)
        old = next((row for row in db.list_memories() if row[0] == old_memory_id), None)
        if not new or not old:
            raise typer.BadParameter("Both memory IDs must exist.")
        console.print(f"New: {new[2]}\nOlder: {old[2]}")
        if not typer.confirm("Approve the new memory and mark the older memory superseded?", default=False):
            console.print("No memory statuses changed.")
            return
        if not db.supersede_memory(new_memory_id, old_memory_id):
            raise typer.BadParameter(
                "Evolution requires sourced memories in the same category, a pending/approved new item, "
                "and an approved older item."
            )
    finally:
        db.close()
    console.print("New memory approved; older memory retained in history as superseded.")


@memory_app.command("profile")
def memory_profile():
    """Generate and display a versioned profile from approved atomic memories."""
    _, db = services()
    try:
        profile = db.generate_memory_profile()
        console.print(f"Memory profile v{profile['version']} · {len(profile['memory_ids'])} source memories")
        console.print(profile["content"])
    finally:
        db.close()




@memory_app.command("correct")
def memory_correct(memory_id: str, statement: str = typer.Argument(...)):
    _, db = services()
    ok = db.correct_memory(memory_id, statement)
    db.close()
    if not ok:
        raise typer.BadParameter("Memory not found.")
    console.print(f"Correction stored as a new user-confirmed memory version: {ok}")


@memory_app.command("forget")
def memory_forget(memory_id: str, delete_source: bool = typer.Option(False, "--delete-source")):
    _, db = services()
    row = next((r for r in db.list_memories() if r[0] == memory_id), None)
    if not row:
        db.close()
        raise typer.BadParameter("Memory not found.")
    db.set_memory_status(memory_id, "deleted")
    if delete_source:
        for source_id, source_type, *_ in db.get_memory_sources(memory_id):
            if source_type in {"document", "imported_document", "session_message"}:
                db.delete_source(source_id, {source_type})
    db.close()
    notice = " Linked source content deleted." if delete_source else " Source history may retain this information; pass --delete-source to remove linked sources."
    console.print("Memory removed from active retrieval." + notice)


@memory_app.command("extract-status")
def memory_extract_status(job_id: str | None = typer.Option(None, "--job-id")):
    """Inspect durable extraction job progress and pending-review volume."""
    _, db = services()
    try:
        console.print(f"Pending memory review: {db.count_memories('pending')}")
        jobs = [db.get_extraction_job(job_id)] if job_id else db.list_extraction_jobs()
        jobs = [job for job in jobs if job is not None]
        if not jobs:
            console.print("No extraction jobs found.")
            return
        for job in jobs:
            console.print(
                f"{job['id']} · {job['source_type']}:{job['source_id']} · "
                f"{job['status']} · chunks {job['completed_chunks']}/{job['total_chunks']} · "
                f"attempts {job['attempt_count']}"
            )
            if job.get("last_error"):
                console.print(f"  last error: {job['last_error']}")
            for chunk in db.get_extraction_chunks(job["id"]):
                console.print(
                    f"  chunk {chunk['chunk_index']}: {chunk['status']} "
                    f"(attempts {chunk['attempt_count']}, chars {chunk['start_offset']}-{chunk['end_offset']})"
                )
    finally:
        db.close()
