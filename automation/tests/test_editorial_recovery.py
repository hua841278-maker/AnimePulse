"""Small offline regression set; no providers, live DB writes or scheduler startup."""
import copy
import asyncio
import json
import pytest
from test_agentic_publisher import setup


@pytest.mark.parametrize('previous,expected', [(0,1),(1,2),(2,3),(3,4),(4,5)])
def test_actual_failed_round_counts_once_and_fourth_is_eligible(previous, expected):
    from editorial_runtime import settle_round, fallback_due
    state, run = settle_round({'consecutive_no_new': previous},
                             {'started': True, 'run_id': 'publish:1'})
    assert state['consecutive_no_new'] == expected
    assert fallback_due(state, run) is (expected >= 4)
    assert settle_round(state, run) == (state, run)
    run['fallback_attempted'] = True
    assert not fallback_due(state, run)


@pytest.mark.parametrize('run', [{}, {'started': False},
                               {'started': True, 'kind': 'test'},
                               {'started': True, 'kind': 'manual'}])
def test_nonexecuted_or_non_scheduled_runs_do_not_count(run):
    from editorial_runtime import settle_round
    state, _ = settle_round({'consecutive_no_new': 3}, run)
    assert state['consecutive_no_new'] == 3


def test_new_commit_resets_but_canonical_update_does_not():
    from editorial_runtime import settle_round
    state, _ = settle_round({'consecutive_no_new': 3},
                            {'started': True, 'run_id':'publish:1', 'updated_articles':['old']})
    assert state['consecutive_no_new'] == 4
    state, _ = settle_round(state, {'started':True, 'run_id':'publish:2', 'new_articles':['new']})
    assert state['consecutive_no_new'] == 0


def test_shared_budget_does_not_reset_for_backup():
    from editorial_runtime import budget_scope, consume, BudgetExceeded
    with budget_scope(model_calls=1, tool_calls=1, seconds=10):
        consume('model')
        consume('tool')
        with pytest.raises(BudgetExceeded): consume('model')


def test_failure_state_is_not_mutated_by_settlement():
    from editorial_runtime import settle_round
    state, run = {'consecutive_no_new':3}, {'started':True, 'run_id':'publish:1'}
    originals = copy.deepcopy((state,run))
    settle_round(state,run)
    assert (state,run) == originals


@pytest.mark.parametrize('search_status',[None,'empty','timeout'])
def test_one_read_source_survives_missing_search_and_noncore_unknown(search_status):
    from source_catalog import prepare_seed,valid_evidence
    from research_agent import run_research_agent
    url='https://www.aniplex.co.jp/news/test-announcement'
    class Page:
        def fetch(self,requested):
            return {'final_url':requested,'title':'Reported premiere',
                    'text':'The publisher reports an expected premiere. Streaming platform is unknown.',
                    'html_excerpt':'<p>An expected premiere was reported.</p>'}
    candidate=prepare_seed({'link':url,'title':'Reported premiere'},Page())
    assert valid_evidence(candidate)
    dossier={'decision':'WRITE_NEW','topic':'Reported premiere','primary_search_intent':'premiere news',
             'audience':'anime viewers','confirmed_facts':[{'claim':'The publisher reports an expected premiere.',
             'source_urls':[url]}],'uncertainties':['Streaming platform not announced'],
             'sources':[{'url':url,'role':'primary','why_used':'Publisher report'}],
             'unique_angle':'A clear attributed report of the available announcement.',
             'existing_article_slug':None,'reasoning_summary':'The read source supports a narrow report.'}
    actions=[]
    if search_status: actions.append({'action':'search_web','arguments':{'query':'premiere details'},'reason':'Optional supplement'})
    actions.append({'action':'finish_research','arguments':{'dossier':dossier},'reason':'Source is sufficient'})
    async def model(system,prompt):
        assert 'second source' in system
        return actions.pop(0)
    class Tools:
        def search_web(self,query): return {'status':search_status,'result':[]}
        def fetch_url(self,url): raise AssertionError('already-read body should be reused')
        def find_similar_articles(self,topic): return []
        def get_site_article(self,slug): return None
    result=asyncio.run(run_research_agent(candidate,model,Tools()))
    assert result['decision']=='WRITE_NEW' and result['sources'][0]['visited']
    assert result['uncertainties']==['Streaming platform not announced']


def test_forged_source_receipt_does_not_create_a_visit():
    from source_catalog import valid_evidence
    assert not valid_evidence({'link':'https://www.aniplex.co.jp/news/x','text_content':'text',
                               '_verified_source':{'url':'https://www.aniplex.co.jp/news/x'}})


def test_terminal_format_feedback_names_bad_path_and_never_fakes_ship():
    from agent_fixtures import finish_review,short_complete_article,valid_dossier
    from ai_quality_judge import judge_article_quality
    from review_protocol import ReviewUnavailable
    invalid=finish_review()
    j=invalid['arguments']['judgment']
    j['dimensions']['verification_refs']=j.pop('verification_refs')
    seen=[]
    async def model(system,user,**kwargs):
        seen.append(json.loads(user))
        return invalid
    with pytest.raises(ReviewUnavailable) as caught:
        asyncio.run(judge_article_quality(short_complete_article(),valid_dossier(),[],model))
    assert len(seen)==2
    assert 'sibling of dimensions' in seen[1]['trusted_control_feedback']['action_format_feedback']['error']
    assert seen[1]['trusted_control_feedback']['finish_required']
    assert caught.value.review_diagnostic['failure_category']=='invalid_action_contract'


def test_search_tries_only_two_backends_and_keeps_fault_information(monkeypatch):
    import outbound_web as web
    class Search:
        def __init__(self,**kwargs): pass
        def text(self,query,**kwargs):
            if kwargs['backend']=='brave': raise TimeoutError('not evidence against source')
            return []
    monkeypatch.setattr(web,'DDGS',Search)
    monkeypatch.setenv('EDITORIAL_SEARCH_BACKENDS','brave,duckduckgo,mojeek,bing')
    monkeypatch.setattr(web.WebSearchTool,'_rotation',0)
    monkeypatch.setattr(web.WebSearchTool,'_cooldowns',{})
    report=web.WebSearchTool().search_report('anime announcement')
    assert len(report['attempts'])==2
    assert report['status']=='empty' and report['retrieval_incomplete']


def test_raised_search_timeout_is_recoverable_not_editorial_abandon():
    from research_agent import run_research_agent,ResearchUnavailable
    from agent_fixtures import candidate,valid_dossier,ScriptedModel
    dossier=valid_dossier()
    dossier.update(decision='ABANDON',confirmed_facts=[],sources=[],existing_article_slug=None)
    model=ScriptedModel([
        {'action':'search_web','arguments':{'query':'anime news'},'reason':'Discover'},
        {'action':'finish_research','arguments':{'dossier':dossier},'reason':'Unavailable'}])
    class Tools:
        def search_web(self,query): raise TimeoutError('offline simulated outage')
        def fetch_url(self,url): return {}
        def find_similar_articles(self,topic): return []
        def get_site_article(self,slug): return None
    with pytest.raises(ResearchUnavailable):
        asyncio.run(run_research_agent(candidate(),model.call,Tools()))


def test_paused_scheduler_does_not_connect_claim_or_count(monkeypatch):
    import publisher
    monkeypatch.setenv('AGENTIC_SEO_ENABLED','0')
    def forbidden(): raise AssertionError('paused task must not claim or count')
    monkeypatch.setattr(publisher,'_open_publish_scheduler_connection',forbidden)
    assert publisher.run_scheduled_publish() is False


@pytest.mark.parametrize('prior_timestamp,is_new',[(None,True),('2026-10-01',False)])
def test_republication_uses_real_history_not_call_type(monkeypatch,setup,prior_timestamp,is_new):
    import publisher,editorial_runtime as runtime
    from test_agentic_publisher import review
    article,conn,_=setup
    review(article)
    conn.rows[article['slug']]=dict(article,status='draft',published_at=prior_timestamp)
    original=conn.cur.execute
    def execute(sql,params=None):
        if sql.startswith('SELECT status,published_at'):
            previous=conn.rows.get(params[0])
            conn.cur.row=(previous['status'],previous.get('published_at')) if previous else None
        else: original(sql,params)
    monkeypatch.setattr(conn.cur,'execute',execute)
    monkeypatch.setattr(runtime,'_active',True)
    recorded=[]
    monkeypatch.setattr(runtime,'record_publication',lambda cur,slug,is_new:recorded.append(is_new))
    saved=publisher.publish_article(article)
    assert recorded==[is_new] and saved['_new_publication'] is is_new


def test_read_receipt_and_body_are_persisted_together(monkeypatch):
    import contextlib,editorial_runtime as runtime
    from source_catalog import prepare_seed,StoredCandidate
    from editorial_discovery import save_prepared_source
    calls=[]
    class Page:
        def fetch(self,url):
            calls.append(url)
            return {'final_url':url,'title':'Announcement','text':'Successfully read original body',
                    'html_excerpt':'<p>Successfully read original body</p>'}
    item=prepare_seed({'id':1,'link':'https://www.aniplex.co.jp/news/x','text_content':'RSS summary'},Page())
    stored={}
    class Cursor:
        rowcount=1
        def execute(self,sql,params):
            assert 'text_content=%s,html_content=%s' in sql
            stored.update(text_content=params[0],html_content=params[1],operational_metadata=json.loads(params[2]))
    @contextlib.contextmanager
    def transaction(): yield Cursor()
    monkeypatch.setattr(runtime,'transaction',transaction)
    save_prepared_source(item)
    reloaded=prepare_seed(StoredCandidate(dict(id=1,link=item['link'],**stored)),Page())
    assert len(calls)==1 and reloaded['text_content']=='Successfully read original body'


@pytest.mark.parametrize('fourth,expected_calls',[(False,1),(True,2)])
def test_real_pipeline_has_at_most_one_same_round_backup(monkeypatch,fourth,expected_calls):
    from test_agentic_publisher import offline_source_io
    offline_source_io(monkeypatch)
    import publisher,editorial_runtime as runtime,editorial_discovery as discovery
    candidates=[{'id':n,'link':'https://www.aniplex.co.jp/news/'+str(n),
                 'text_content':'Read body','operational_metadata':{}} for n in (1,2,3)]
    monkeypatch.setattr(discovery,'load_candidates',lambda:candidates)
    selections=[]
    async def select(rows,model_call,limit=3,trusted_direct=False):
        selections.append(trusted_direct)
        return rows[:1]
    monkeypatch.setattr(discovery,'select_candidates',select)
    writes=[]
    async def process(source,**kwargs):
        writes.append(source['id'])
        return {'status':'draft','_new_publication':False}
    monkeypatch.setattr(publisher,'process_candidate',process)
    monkeypatch.setattr(runtime,'settle_failure',lambda run_id:None)
    claims=[]
    monkeypatch.setattr(runtime,'claim_fallback',lambda run_id:claims.append(run_id) or fourth)
    class Generator:
        async def _agent_model_call(self,*args): raise AssertionError('fake selector handles calls')
    with runtime.run_scope('offline:round'),runtime.budget_scope():
        asyncio.run(publisher._run_editorial_pipeline(Generator))
    assert len(writes)==expected_calls and len(set(writes))==expected_calls
    assert selections==([False,True] if fourth else [False])
    assert claims==['offline:round']
