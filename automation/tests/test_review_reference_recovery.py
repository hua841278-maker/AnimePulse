"""Focused offline regression for real failed review-reference records."""
import asyncio
import json
import pytest

from agent_fixtures import ScriptedModel,finish_review,review_action,short_complete_article,valid_dossier,valid_judgment
from ai_quality_judge import judge_article_quality
from review_protocol import ReviewUnavailable,make_observation,review_action_schema


def bad_terminal():
    return finish_review(refs=[{'observation_id':'obs-1','claim':'A supplied announcement exists','scope':'snippet'}])


def run(model,**kwargs):
    return asyncio.run(judge_article_quality(short_complete_article(),valid_dossier(),[],model.call,**kwargs))


def test_invalid_reference_gets_fresh_judgment_not_silent_ship():
    revised=valid_judgment()
    revised.update(verdict='REVIEW',recommended_action='REVISE',required_changes=['Correct a translated name'])
    model=ScriptedModel([bad_terminal(),finish_review(revised)])
    result=run(model)
    assert result['verdict']=='REVIEW' and result['verification_refs']==[]
    assert model.calls==2 and result['budget_usage']['tool_calls']==0
    feedback=json.loads(model.prompts[1]['user'])['trusted_control_feedback']
    assert feedback['action_format_feedback']['failure_category']=='invalid_verification_refs'
    assert feedback['verification_policy']['allowed_references']==[]
    assert not feedback['finish_required']


def test_repair_may_fetch_real_evidence_before_new_judgment():
    class Tools:
        def fetch_url(self,url): return {'final_url':url,'text':'Actual announcement text'}
    model=ScriptedModel([bad_terminal(),review_action('fetch_url',{'url':'https://example.com/news'}),
        finish_review(refs=[{'observation_id':'review-1','claim':'Actual announcement text','scope':'full'}])])
    result=run(model,tools=Tools())
    assert result['verification_refs'][0]['observation_id']=='review-1'
    assert result['budget_usage']['model_calls']==3 and result['budget_usage']['tool_calls']==1


def test_repeat_bad_reference_stays_unavailable_without_fake_vote():
    model=ScriptedModel([bad_terminal(),bad_terminal(),finish_review()])
    with pytest.raises(ReviewUnavailable) as caught: run(model)
    assert model.calls==2
    assert caught.value.review_diagnostic['failure_category']=='invalid_verification_refs'
    assert caught.value.review_diagnostic['verification_refs']==[]


def refs_schema(observations):
    schema=review_action_schema(observations)
    return schema['properties']['arguments']['anyOf'][-1]['properties']['judgment']['properties']['verification_refs']


def test_no_observation_means_provider_cannot_invent_reference():
    assert refs_schema([])['maxItems']==0


def test_schema_binds_id_and_scope_and_excludes_failed_records():
    action=review_action('fetch_url',{'url':'https://example.com/news'})
    good=make_observation(action,{'final_url':'https://example.com/news','text':'Body'},'review-1',16000)
    good['scope']='partial'
    bad=make_observation(action,{'status':'error','result':None},'review-2',16000)
    items=refs_schema([good,bad])['items']['anyOf']
    assert len(items)==1
    assert items[0]['properties']['observation_id']['enum']==['review-1']
    assert items[0]['properties']['scope']['enum']==['snippet','partial']


def test_zero_tool_research_sources_never_become_review_record_ids():
    model=ScriptedModel([finish_review()])
    result=run(model)
    data=json.loads(model.prompts[0]['user'])
    assert result['verdict']=='SHIP' and result['verification_refs']==[]
    assert data['trusted_control_feedback']['verification_policy']['allowed_references']==[]


def test_reference_correction_cannot_reset_model_budget():
    model=ScriptedModel([bad_terminal(),finish_review()])
    with pytest.raises(ReviewUnavailable): run(model,max_model_calls=1)
    assert model.calls==1


def test_provider_adapter_uses_current_execution_records(monkeypatch):
    from generator import AIGenerator
    from agent_prompts import build_quality_review_turn_prompt
    ai=AIGenerator.__new__(AIGenerator)
    ai.settings={'text_model':'offline'}
    calls=[]
    async def provider(**kwargs):
        calls.append(kwargs)
        return json.dumps(finish_review())
    monkeypatch.setattr(ai,'_call_text_model',provider)
    obs=make_observation(review_action('fetch_url',{'url':'https://example.com/news'}),
        {'final_url':'https://example.com/news','text':'Read original body'},'review-1',16000)
    for observations in ([],[obs]):
        prompt=build_quality_review_turn_prompt(short_complete_article(),valid_dossier(),[],observations,
            steps_left=3,tool_calls_left=2,observation_chars_left=20000)
        asyncio.run(ai._review_model_call('system',prompt,timeout_seconds=10))
    assert calls[0]['json_schema']==review_action_schema([])
    assert calls[1]['json_schema']==review_action_schema([obs])
    assert all(call['attempt_limit']==1 for call in calls)


def test_format_and_reference_repairs_share_one_allowance():
    model=ScriptedModel(['malformed JSON',bad_terminal(),finish_review()])
    with pytest.raises(ReviewUnavailable) as caught: run(model)
    assert model.calls==2
    assert caught.value.review_diagnostic['failure_category']=='invalid_verification_refs'


def test_reference_repair_does_not_force_tools_when_tool_budget_is_zero():
    model=ScriptedModel([bad_terminal(),finish_review()])
    assert run(model,max_tool_calls=0)['verification_refs']==[]
    assert model.calls==2
