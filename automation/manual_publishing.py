"""Fresh independent review of a persisted draft; database locks never cross awaits."""
import asyncio
import copy
from agent_contracts import AgentContractError, validate_research_dossier
from review_protocol import attach_review_diagnostic


async def publish_draft_fresh(slug, generator_factory=None, *, expected_revision=None, job_id=None):
    from harness_trace import trace_run, trace_span
    with trace_run('manual'):
        with trace_span('manual_review', slug=slug) as span:
            result = await _publish_draft_fresh(slug, generator_factory, expected_revision, job_id)
            status = 'not_published' if result.get('_manual_published') is False else result.get('status')
            span.update(result_status=status, slug=result.get('slug'))
            return result


async def _publish_draft_fresh(slug, generator_factory=None, expected_revision=None, job_id=None):
    import publisher as repo
    if not repo.agentic_seo_enabled():
        raise ValueError("Agentic SEO is disabled; manual publishing stopped")
    context = repo.get_draft_review_context(slug)
    if context is None:
        raise LookupError("Draft not found")
    if context.get("updated_at") is None:
        raise ValueError("Legacy draft source version is unavailable")
    if expected_revision is not None and context["updated_at"].isoformat() != expected_revision:
        raise ValueError("Draft changed after the publishing job was queued")
    if job_id:
        from publish_events import record

        await asyncio.to_thread(record, job_id, 'reviewing')
    candidate = {key: copy.deepcopy(context.get(key)) for key in repo._PERSISTED_FIELDS}
    value = candidate.get("date")
    if hasattr(value, "isoformat"):
        candidate["date"] = value.isoformat()
    candidate["status"] = "published"
    candidate["research_run_id"] = context.get("research_run_id")
    candidate["_draft_source"] = repo._ServerDraftSource(slug=slug, updated_at=context["updated_at"], job_id=job_id)
    session = repo.HistorySession()
    target = None
    # Only the database's audit payload can supply the original revision basis.
    # Retain it on diagnostics too, so a later failed review cannot erase it.
    original = context.get("quality_audit") or {}
    canonical_keys = ("canonical_target_slug", "canonical_target_version", "canonical_target_complete")
    original_receipt = repo._ServerHistoryReceipt({key: copy.deepcopy(original[key])
        for key in canonical_keys if key in original})
    candidate["_history_receipt"] = original_receipt
    try:
        if not isinstance(context.get("research_run_id"), int) or not context.get("research_dossier"):
            raise AgentContractError("Legacy draft has no persisted research archive; fresh AI review unavailable")
        dossier = validate_research_dossier(context["research_dossier"])
        if dossier["decision"] == "ABANDON":
            raise AgentContractError("Persisted research abandoned this candidate")
        from research_agent import ResearchTools, initial_history_observation
        await initial_history_observation(dict(title=candidate.get("title"), topic=dossier.get("topic"),
            keywords=candidate.get("keywords")), ResearchTools(history_session=session))
        if dossier["decision"] == "UPDATE_EXISTING":
            target_slug = dossier["existing_article_slug"]
            candidate["_canonical_target_slug"] = target_slug
            if (original.get("canonical_target_slug") != target_slug
                    or original.get("canonical_target_complete") is not True
                    or not original.get("canonical_target_version")):
                raise AgentContractError("Original canonical revision receipt is missing or incomplete")
            if not session.observe_stored_target(target_slug, original["canonical_target_version"]):
                raise AgentContractError("Original canonical target version changed or is unavailable")
            target = await repo._bind_update_target(target_slug, history_session=session)
            if target.get("body_complete") is not True:
                raise AgentContractError("Canonical target context is incomplete")
            candidate.update(slug=target["slug"], date=target["date"], _update_target=target)
        candidate["_history_receipt"] = repo._history_receipt(session, target)
        candidate["technical_publish_gate"] = repo.check_publish_eligibility(candidate)
        generator = (generator_factory or repo.AIGenerator)()
        # No client dossier, old vote, writer self-evaluation or reused conversation.
        candidate["quality_audit"] = await generator._judge_article(candidate, dossier, history_session=session)
        candidate["quality_audit"]["research_run_id"] = context["research_run_id"]
        candidate['_history_receipt'] = repo._history_receipt(session, target)
    except Exception as exc:
        candidate["_history_receipt"] = repo._history_receipt(session, target)
        candidate["_history_receipt"].update(original_receipt)
        candidate.pop("quality_audit", None)
        candidate["status"] = "draft"
        attach_review_diagnostic(candidate, exc)
    if job_id:
        await asyncio.to_thread(record, job_id, 'quality_gate')
    return repo.publish_article(candidate)
