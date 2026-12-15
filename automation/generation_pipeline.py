"""Opt-in stage Worker. PostgreSQL, not traces, decides where a job resumes."""
import argparse
import asyncio
import copy
import logging
import os
from datetime import datetime

import editorial_runtime as runtime
import generation_store as store
from agent_contracts import AgentContractError, validate_research_dossier
from article_history import HistorySession, HistoryUnavailable
from generation_policy import GenerationAuditError
from harness_trace import PostgresSink, trace_run, trace_span
from review_protocol import ReviewUnavailable, attach_review_trace
from research_agent import ResearchUnavailable


_LOG = logging.getLogger('generation')
_LIMITS = {'research': (10, 10, 180), 'write': (12, 8, 420),
           'review': (10, 10, 240), 'publish': (0, 0, 20)}


def _target_receipt(target):
    return dict(slug=target['slug'], date=target['date'],
                updated_at=target['updated_at'].isoformat(), body_complete=target['body_complete'])


async def _observe_target(repo, session, canonical):
    if not session.observe_stored_target(canonical['slug'], canonical['updated_at']):
        raise store.StageConflict('canonical_changed')
    return await repo._bind_update_target(canonical['slug'], history_session=session)


async def _execute(claim, generator_factory):
    import publisher as repo
    import technical_publish_gate as gates

    item = store.current_source(claim)
    artifacts = claim.artifacts
    canonical = artifacts.get('canonical')
    session = HistorySession()
    generator = None if claim.stage == 'publish' else (generator_factory or repo.AIGenerator)()
    if claim.stage == 'research':
        dossier = validate_research_dossier(await generator._research_candidate(item, history_session=session))
        decision = dossier['decision']
        if decision == 'UPDATE_EXISTING':
            target = await repo._bind_update_target(dossier['existing_article_slug'], history_session=session)
            canonical = _target_receipt(target)
        store.complete(claim, 'abandoned' if decision == 'ABANDON' else 'write',
                       {'canonical': canonical, 'revision': 0}, dossier=dossier)
        return 'abandoned' if decision == 'ABANDON' else 'written_research'

    archive_id = artifacts['research_run_id']
    if claim.stage == 'write':
        dossier = store.load_dossier(archive_id, claim.source_id)
        if canonical is not None:
            await _observe_target(repo, session, canonical)
        if artifacts.get('feedback'):
            item['generation_feedback'] = artifacts['feedback']
        article = await generator.generate_article(item, research_dossier=dossier, history_session=session,
                                                   write_only=True)
        article = {key: value for key, value in article.items() if not key.startswith('_')
                   and key not in {'research_dossier', 'quality_audit', 'technical_publish_gate'}}
        article['status'] = 'draft'
        store.complete(claim, 'review', {**artifacts, 'article': article,
                                        'writer_history': dict(repo._history_receipt(session))})
        return 'written_draft'

    article = copy.deepcopy(artifacts['article'])
    article['research_run_id'] = archive_id
    if claim.stage == 'review':
        dossier = store.load_dossier(archive_id, claim.source_id)
        from research_agent import ResearchTools, initial_history_observation
        await initial_history_observation({**item, 'topic': dossier['topic']},
                                          ResearchTools(history_session=session))
        target = None
        if canonical is not None:
            try:
                target = await _observe_target(repo, session, canonical)
            except store.StageConflict:
                # Keep the written draft but do not invent a fresh audit.
                store.complete(claim, 'publish', {**artifacts, 'hold': 'canonical_changed'})
                return 'canonical_changed'
        article['technical_publish_gate'] = gates.check_publish_eligibility(article)
        raw = await generator._judge_article(article, dossier, history_session=session)
        article['quality_audit'] = {**raw, 'research_run_id': archive_id}
        audit = repo._reviewed_audit(article)
        if not audit['review_available']:
            raise ReviewUnavailable('review could not bind to the staged article')
        timing_feedback = getattr(gates, 'date_revision_feedback', None)
        timing = timing_feedback(article['technical_publish_gate'].get('date_findings', ())) if timing_feedback else ''
        verdict = audit['verdict']
        if artifacts['revision'] == 0 and (verdict == 'REVIEW' or (verdict == 'SHIP' and timing)):
            feedback = '\n'.join(filter(None, (repo.build_quality_retry_feedback(audit) if verdict == 'REVIEW' else '', timing)))
            store.complete(claim, 'write', {'canonical': canonical, 'research_run_id': archive_id,
                                            'revision': 1, 'feedback': feedback[:8000]})
            return 'editorial_revision'
        store.complete(claim, 'publish', {**artifacts, 'audit': article['quality_audit'],
            'review_history': dict(repo._history_receipt(session, target)),
            'request_publish': verdict == 'SHIP' and not timing})
        return verdict.lower()

    if canonical is not None:
        article['_update_target'] = repo._ServerUpdateTarget(**{**canonical,
            'updated_at': datetime.fromisoformat(canonical['updated_at'])})
    article['_history_receipt'] = repo._ServerHistoryReceipt(
        artifacts.get('review_history') or artifacts.get('writer_history') or {})
    if canonical is not None:
        article['_history_receipt'].update(canonical_target_slug=canonical['slug'],
            canonical_target_version=canonical['updated_at'], canonical_target_complete=canonical['body_complete'])
    if isinstance(artifacts.get('audit'), dict):
        article['quality_audit'] = artifacts['audit']
        # Private DB checkpoint from this job's independent review, never API input.
        attach_review_trace(article, article['quality_audit'])
    article['status'] = 'published' if artifacts.get('request_publish') else 'draft'
    article['_generation_claim'] = claim
    return repo.publish_article(article)['status']


def _failure_category(exc):
    if isinstance(exc, ReviewUnavailable):
        return 'review_unavailable'
    if isinstance(exc, (ResearchUnavailable, HistoryUnavailable, TimeoutError)):
        return 'tool_failure'
    if isinstance(exc, (AgentContractError, GenerationAuditError, runtime.BudgetExceeded, ValueError)):
        return 'invalid_stage_output'
    return 'internal_error'


async def run_one(*, generator_factory=None):
    if not store.enabled():
        raise RuntimeError('enable generation and disable the legacy publish scheduler first')
    claim = store.claim_next()
    if claim is None:
        return False
    sink = PostgresSink() if os.getenv('ANIME_AGENT_TRACE_ENABLED') == '1' else None
    with trace_run('generation', run_id='generation:' + claim.job_id, sink=sink):
        with trace_span(claim.stage, candidate_id=claim.source_id, attempt=claim.attempt) as span:
            calls, tools, seconds = _LIMITS[claim.stage]
            try:
                with runtime.budget_scope(model_calls=calls, tool_calls=tools, seconds=seconds):
                    outcome = await asyncio.wait_for(_execute(claim, generator_factory), seconds)
                span.update(result_status=outcome)
            except store.LeaseLost:
                span.update(result_status='fenced', failure_category='worker_interrupted')
            except Exception as exc:
                conflict = isinstance(exc, store.StageConflict)
                category = exc.reason if conflict else _failure_category(exc)
                store.fail(claim, category, terminal=conflict)
                span.update(result_status='failed', failure_category=category)
                _LOG.warning('job=%s stage=%s attempt=%s failure=%s', claim.job_id, claim.stage, claim.attempt, category)
    if sink is not None:
        sink.flush(timeout=2)
    return True


async def _work(once):
    runtime.activate()
    while True:
        did_work = await run_one()
        if once:
            return
        if not did_work:
            await asyncio.sleep(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true', help='Run at most one ready stage and exit')
    args = parser.parse_args()
    if not store.enabled():
        parser.error('ENABLE_GENERATION_PIPELINE=1 and ENABLE_PUBLISH_SCHEDULER=0 are required')
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_work(args.once))


if __name__ == '__main__':
    main()
