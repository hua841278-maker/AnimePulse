"""Rediscovery is a refresh signal, never a successful-body version or verdict."""
import asyncio
import contextlib
import copy
import hashlib
import json
import threading
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor

import pytest
import editorial_discovery as discovery
import editorial_runtime as runtime
import source_catalog as catalog


URL = 'https://www.aniplex.co.jp/news/Case?id=7'


class Page:
    def __init__(self, text='Original actual body', error=None):
        self.text, self.error, self.calls = text, error, []
    def fetch(self, url):
        self.calls.append(url)
        if self.error: raise self.error
        return dict(final_url=url, title='Announcement', text=self.text, html_excerpt='<p>Body</p>')


class Store:
    """SQL boundary fake: applies writes, conditional versions and transaction locks."""
    def __init__(self):
        self.rows, self.queries, self.result = {}, [], []
        self.lock = threading.RLock()
        self.rowcount = 0
    @contextlib.contextmanager
    def transaction(self):
        with self.lock: yield self
    def execute(self, sql, params=()):
        self.queries.append((sql, params))
        self.result, self.rowcount = [], 0
        if 'pg_advisory_xact_lock' in sql: return
        if sql.startswith('SELECT id,link,is_processed'):
            # Domain-bounded reads are intentionally overinclusive; real code must
            # compare literal normalized identities before changing any row.
            self.result = [(r['id'], r['link'], r.get('is_processed', False),
                copy.deepcopy(r['operational_metadata']), r['title'], r.get('date', ''))
                for r in self.rows.values()][:101]
        elif sql.startswith('SELECT operational_metadata'):
            r = self.rows.get(params[0])
            self.result = [(copy.deepcopy(r['operational_metadata']),)] if r else []
        elif 'INSERT INTO scraped_news' in sql:
            if len(params) == 11:  # pre-revision production INSERT
                slug, title, link, date, author, cover, html, text, meta = params[:9]
                category = '新闻资讯'
            else:
                slug, title, link, date, author, category, cover, html, text, meta = params
            if any(r['slug'] == slug for r in self.rows.values()): return
            n = len(self.rows) + 1
            self.rows[n] = dict(id=n, slug=slug, title=title, link=link, date=date,
                author=author, category=category, cover_image=cover, html_content=html,
                text_content=text, operational_metadata=json.loads(meta), is_processed=False)
            self.rowcount = 1
        elif 'SET text_content=%s,html_content=%s' in sql:
            if len(params) == 4:
                text, html, meta, n = params
                self.rows[n].update(text_content=text, html_content=html)
                self.rows[n]['operational_metadata'].update(json.loads(meta))
                return
            text, html, meta, processed, n, old_hash, hint = params[:7]
            previous_meta = json.loads(params[7]) if len(params)>7 else None
            r = self.rows.get(n)
            if (r and (r['operational_metadata'].get('verified_fetch') or {}).get('sha256') == old_hash
                    and r['operational_metadata'].get('discovery_hint') == hint
                    and (previous_meta is None or r['operational_metadata'] == previous_meta)):
                r.update(text_content=text, html_content=html, operational_metadata=json.loads(meta),
                         is_processed=processed)
                self.rowcount = 1
        elif 'SET is_processed = TRUE' in sql:
            meta, n, expected = params
            r = self.rows.get(n)
            if r and r['operational_metadata'].get('verified_fetch', {}).get('sha256') == expected:
                r['operational_metadata'].update(json.loads(meta))
                r['is_processed'] = True
                self.rowcount = 1
        elif sql.startswith('UPDATE scraped_news'):
            if 'title=%s' in sql:
                title, date, meta, n = params
                self.rows[n].update(title=title, date=date, operational_metadata=json.loads(meta))
            else:
                meta, n = params
                self.rows[n]['operational_metadata'] = json.loads(meta)
            self.rowcount = 1
        else: raise AssertionError('Unexpected SQL: ' + sql)
    def fetchone(self): return self.result[0] if self.result else None
    def fetchall(self): return self.result
    def cursor(self): return self
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def commit(self): pass


@pytest.fixture
def store(monkeypatch):
    value = Store()
    monkeypatch.setattr(runtime, 'transaction', value.transaction)
    return value


def lead(url=URL, **kwargs):
    return dict(title='Announcement', link=url, text_content='RSS summary', date='2026-10-01', **kwargs)


def read(store, page=None):
    item = catalog.prepare_seed(catalog.StoredCandidate(copy.deepcopy(store.rows[1])), page or Page())
    discovery.save_prepared_source(item)
    return item


@pytest.mark.parametrize('raw,expected', [
    ('HTTPS://EXAMPLE.COM:443/Case?id=2&utm_source=x#literal', 'https://example.com/Case?id=2'),
    ('http://EXAMPLE.COM:80/Case?x=1&fbclid=x&gclid=x', 'http://example.com/Case?x=1'),
    ('https://example.com/a?z=%2F&x=One&utm_medium=x&x=Two', 'https://example.com/a?z=%2F&x=One&x=Two'),
    ('https://example.com/a?token=%23part', 'https://example.com/a?token=%23part'),
])
def test_identity_is_literal_conservative_and_not_evidence_normalization(raw, expected):
    assert getattr(catalog, 'canonical_source_url', lambda x: x)(raw) == expected


def test_aliases_deduplicate_concurrently_and_keep_original_url(store):
    raw = URL + '&utm_source=feed#part'
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(discovery.store_lead, [lead(raw), lead(URL)]))
    assert len(store.rows) == 1
    assert store.rows[1]['link'] in (URL, raw)
    assert any('pg_advisory_xact_lock' in sql for sql, _ in store.queries)
    reads = [sql for sql, _ in store.queries if sql.startswith('SELECT id,link,is_processed')]
    assert reads and all('LIMIT 101' in sql and 'text_content' not in sql and 'html_content' not in sql for sql in reads)


def test_business_query_and_path_case_are_different_sources(store):
    for url in (URL, URL.replace('Case', 'case'), URL.replace('id=7', 'id=8'), URL.replace('https:', 'http:')):
        discovery.store_lead(lead(url))
    assert len(store.rows) == 4


def test_summary_cannot_mint_verified_hash_or_mutate_input(store):
    entry = lead(operational_metadata={'verified_fetch': {'sha256': 'forged'}, 'processed_hash': 'forged'})
    original = copy.deepcopy(entry)
    discovery.store_lead(entry)
    assert entry == original
    assert 'verified_fetch' not in store.rows[1]['operational_metadata']
    assert 'processed_hash' not in store.rows[1]['operational_metadata']


def test_same_hint_does_not_refresh_old_source_and_new_hint_reads_exactly_once(store):
    discovery.store_lead(lead())
    first = read(store)
    store.rows[1]['is_processed'] = True
    store.rows[1]['operational_metadata']['processed_hash'] = first['_verified_source']['sha256']
    discovery.store_lead(lead())
    page = Page(error=AssertionError('unchanged hint must reuse body'))
    catalog.prepare_seed(catalog.StoredCandidate(store.rows[1]), page)
    discovery.store_lead(dict(lead(), date='2026-10-02'))
    fresh = Page()
    item = read(store, fresh)
    assert fresh.calls == [URL]
    assert store.rows[1]['is_processed'] is True
    assert item['operational_metadata']['processed_hash'] == item['_verified_source']['sha256']
    assert not store.rows[1]['operational_metadata'].get('refresh_pending')


def test_only_actual_new_hash_resets_exhaustion_and_draft_basis(store):
    discovery.store_lead(lead())
    read(store)
    meta = store.rows[1]['operational_metadata']
    meta.update(recovery_attempts=3, exhausted=True, draft_slug='old-draft', next_retry_at='2099-01-01')
    discovery.store_lead(dict(lead(), title='Updated announcement'))
    assert meta['draft_slug'] == 'old-draft'
    same = read(store)
    assert same['operational_metadata']['exhausted'] is True
    discovery.store_lead(dict(lead(), title='Another update'))
    changed = read(store, Page('Actually new body'))
    newmeta = changed['operational_metadata']
    assert not newmeta.get('exhausted') and not newmeta.get('draft_slug')
    assert newmeta.get('recovery_attempts', 0) == 0
    assert store.rows[1]['text_content'] == 'Actually new body'


def test_fetch_failure_retains_receipt_and_bounded_refresh_attempts(store):
    discovery.store_lead(lead())
    read(store)
    receipt = copy.deepcopy(store.rows[1]['operational_metadata']['verified_fetch'])
    store.rows[1]['operational_metadata'].update(exhausted=True, recovery_attempts=3)
    discovery.store_lead(dict(lead(), date='2026-10-02'))
    for _ in range(3):
        with pytest.raises(TimeoutError):
            catalog.prepare_seed(catalog.StoredCandidate(store.rows[1]), Page(error=TimeoutError()))
        discovery.defer_source(1, TimeoutError())
    meta = store.rows[1]['operational_metadata']
    assert meta['verified_fetch'] == receipt
    assert meta.get('refresh_attempts') == 3
    assert meta['recovery_attempts'] == 3
    discovery.store_lead(dict(lead(), date='2026-10-02'))
    assert store.rows[1]['operational_metadata']['refresh_attempts'] == 3


def test_manual_resubmit_refreshes_without_mutating_stored_input(store):
    discovery.store_lead(lead())
    read(store)
    item = catalog.StoredCandidate(copy.deepcopy(store.rows[1]))
    original = copy.deepcopy(item)
    page = Page('Manually discovered body update')
    result = catalog.prepare_seed(item, page, refresh=True)
    assert len(page.calls) == 1 and item == original
    assert result['text_content'] == page.text


def test_completion_cannot_mark_newer_body_processed(store, monkeypatch):
    import publisher
    discovery.store_lead(lead())
    old = read(store)['_verified_source']['sha256']
    discovery.store_lead(dict(lead(), date='2026-10-02'))
    new = read(store, Page('Newer body'))['_verified_source']['sha256']
    monkeypatch.setattr(publisher, 'get_connection', lambda: store)
    monkeypatch.setattr(publisher, 'release_connection', lambda _: None)
    assert publisher.mark_scraped_item_processed(1, old) is False
    assert store.rows[1]['is_processed'] is False
    assert publisher.mark_scraped_item_processed(1, new) is True
    assert store.rows[1]['operational_metadata']['processed_hash'] == new
    assert publisher.mark_scraped_item_processed(1, None) is False


def test_ambiguous_legacy_aliases_are_not_guessed_or_deleted(store):
    discovery.store_lead(lead())
    store.rows[2] = dict(copy.deepcopy(store.rows[1]), id=2, slug='legacy-alias', link=URL+'#old')
    before = copy.deepcopy(store.rows)
    discovery.store_lead(dict(lead(), title='Changed'))
    assert store.rows == before


def test_identity_query_is_parameterized_even_with_hostile_literal_query(store):
    url = URL + "&q=';DROP TABLE scraped_news;--"
    discovery.store_lead(lead(url))
    assert len(store.rows) == 1
    assert all('DROP TABLE' not in sql for sql, _ in store.queries)


@pytest.mark.parametrize('crawler', ['rss', 'tier1'])
def test_legacy_crawlers_share_rediscovery_without_unconditional_body_fetch(store, monkeypatch, crawler):
    import scrape_news, scrape_tier1_fast
    import feedparser
    module = scrape_news if crawler == 'rss' else scrape_tier1_fast
    monkeypatch.setattr(module,'get_connection',lambda: pytest.fail('crawler bypassed shared store'))
    monkeypatch.setattr(module,'get_requests_session',lambda: object())
    urls = []
    monkeypatch.setattr(module,'safe_get',lambda session,url,**kw:
                        urls.append(url) or SimpleNamespace(content=b'feed',status_code=200))
    entry = feedparser.FeedParserDict(title='Season announced',link=URL,summary='Feed summary')
    monkeypatch.setattr(feedparser,'parse',lambda body:SimpleNamespace(entries=[entry]))
    if crawler == 'rss':
        monkeypatch.setattr(module,'FEEDS',[dict(name='Offline',url='https://example.com/feed')])
        run = module.scrape_all_news
    else:
        monkeypatch.setattr(module,'TIER1_SOURCES',[dict(category='News',url='https://example.com/feed')])
        run = module.scrape_tier1
    run()
    read(store)
    run()
    assert len(store.rows)==1 and len(urls)==2
    assert not store.rows[1]['operational_metadata'].get('refresh_pending')


@pytest.mark.parametrize('published,marker_failure',[(False,False),(True,False),(True,True)])
def test_draft_recovery_requires_real_commit_and_preserves_result(store,monkeypatch,published,marker_failure):
    import publisher,manual_publishing
    discovery.store_lead(lead())
    source = read(store)
    digest = source['_verified_source']['sha256']
    store.rows[1]['operational_metadata'].update(draft_slug='actual-draft',draft_source_hash=digest)
    monkeypatch.setattr(discovery,'load_candidates',lambda:[catalog.StoredCandidate(copy.deepcopy(store.rows[1]))])
    async def select(rows,*a,**kw): return rows[:1]
    monkeypatch.setattr(discovery,'select_candidates',select)
    async def publish(*a,**kw):
        return dict(slug='canonical',status='published',_manual_published=published,_new_publication=False)
    monkeypatch.setattr(manual_publishing,'publish_draft_fresh',publish)
    marks=[]
    def mark(n,expected):
        marks.append((n,expected))
        if marker_failure: raise RuntimeError('marker unavailable after commit')
        return True
    monkeypatch.setattr(publisher,'mark_scraped_item_processed',mark)
    class Generator: _agent_model_call=None
    result=asyncio.run(publisher._run_editorial_pipeline(Generator))
    assert result[0]['_manual_published'] is published
    assert marks == ([(1,digest)] if published else [])
    if not published:
        meta=store.rows[1]['operational_metadata']
        assert meta['draft_slug']=='actual-draft' and meta['recovery_attempts']==1
        assert not store.rows[1]['is_processed']


def test_new_body_reenters_agent_despite_exhausted_old_draft(store,monkeypatch):
    import publisher
    from test_agentic_publisher import dossier
    discovery.store_lead(lead())
    read(store)
    store.rows[1]['operational_metadata'].update(exhausted=True,recovery_attempts=3,draft_slug='old-draft')
    discovery.store_lead(dict(lead(),date='2026-10-02'))
    monkeypatch.setattr(catalog.PublicWebClient,'fetch',lambda self,url:Page('New body').fetch(url))
    monkeypatch.setattr(discovery,'allowed_to_fetch',lambda url:True)
    monkeypatch.setattr(publisher,'save_research_run',lambda *a:1)
    monkeypatch.setattr(publisher,'get_connection',lambda:store)
    monkeypatch.setattr(publisher,'release_connection',lambda _:None)
    seen=[]
    class Generator:
        async def _research_candidate(self,item,**kwargs):
            seen.append(copy.deepcopy(item))
            return dossier('ABANDON')
    raw=catalog.StoredCandidate(copy.deepcopy(store.rows[1]))
    original=copy.deepcopy(raw)
    assert asyncio.run(publisher.process_candidate(raw,generator_factory=Generator))==[]
    assert raw==original and len(seen)==1 and seen[0]['text_content']=='New body'
    assert not seen[0]['operational_metadata'].get('draft_slug')
    assert store.rows[1]['is_processed']


def test_legacy_processed_without_hash_only_reopens_on_rediscovery_hint(store):
    discovery.store_lead(lead())
    store.rows[1]['is_processed']=True
    before=copy.deepcopy(store.rows[1])
    discovery.store_lead(lead())
    assert store.rows[1]==before
    discovery.store_lead(dict(lead(),date='2026-10-02'))
    item=read(store)
    assert not store.rows[1]['is_processed']
    assert item['_verified_source']['sha256']


def test_legacy_alias_window_overflow_preserves_all_rows(store):
    discovery.store_lead(lead())
    for n in range(2,102):
        store.rows[n]=dict(copy.deepcopy(store.rows[1]),id=n,slug='other-%s'%n,link=URL+'&business='+str(n))
    before=copy.deepcopy(store.rows)
    discovery.store_lead(dict(lead(),date='2026-10-02'))
    assert store.rows==before


def test_refresh_cannot_erase_concurrent_completion_or_rediscovery(store):
    discovery.store_lead(lead())
    original=read(store)
    prepared=catalog.prepare_seed(catalog.StoredCandidate(copy.deepcopy(store.rows[1])),Page('Changed'),refresh=True)
    digest=original['_verified_source']['sha256']
    store.rows[1]['operational_metadata']['processed_hash']=digest
    store.rows[1]['is_processed']=True
    with pytest.raises(ValueError,match='source changed'):
        discovery.save_prepared_source(prepared)
    assert store.rows[1]['operational_metadata']['processed_hash']==digest
    assert store.rows[1]['text_content']=='Original actual body'


def test_ordinary_failures_keep_twelve_hour_three_attempt_policy(store):
    from datetime import datetime,timezone,timedelta
    discovery.store_lead(lead())
    digest=read(store)['_verified_source']['sha256']
    for n in range(1,4):
        discovery.defer_source(1,TimeoutError(),expected_hash=digest)
        meta=store.rows[1]['operational_metadata']
        assert meta['recovery_attempts']==n and meta['exhausted'] is (n==3)
        assert datetime.fromisoformat(meta['next_retry_at']) > datetime.now(timezone.utc)+timedelta(hours=11)
        discovery.store_lead(lead())
        assert store.rows[1]['operational_metadata']['recovery_attempts']==n
    before=copy.deepcopy(store.rows)
    discovery.defer_source(1,TimeoutError(),expected_hash='stale')
    assert store.rows==before


@pytest.mark.parametrize('entrypoint',['title','category','forced'])
def test_cli_sql_boundary_keeps_server_metadata(entrypoint,monkeypatch):
    import generate_specific,force_generate
    meta={'verified_fetch':{'sha256':'stored'},'refresh_pending':True}
    row=(1,'seed','Announcement',URL,'2026-10-01','Source','News','','','Body',[],meta)
    class Cursor:
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def execute(self,sql,params): assert 'operational_metadata' in sql
        def fetchone(self): return row
        def fetchall(self): return [row]
    class Connection:
        def cursor(self): return Cursor()
    module=force_generate if entrypoint=='forced' else generate_specific
    monkeypatch.setattr(module,'get_connection',Connection)
    monkeypatch.setattr(module,'release_connection',lambda _:None)
    item=(module.load_items()[0] if entrypoint=='forced' else
          module.get_item_by_title_keyword('Announcement') if entrypoint=='title' else
          module.get_item_by_category('News'))
    assert isinstance(item,catalog.StoredCandidate)
    assert item['operational_metadata']==meta


@pytest.mark.parametrize('meta',[
    {'next_retry_at':'2099-01-01T00:00:00+00:00'},
    {'refresh_pending':True,'refresh_retry_at':'2099-01-01T00:00:00+00:00'},
    {'refresh_pending':True,'refresh_attempts':3},
    {'exhausted':True,'recovery_attempts':3},
])
def test_shared_processor_enforces_retry_before_any_fetch_or_model(store,monkeypatch,meta):
    import publisher
    discovery.store_lead(lead())
    store.rows[1]['operational_metadata'].update(meta)
    def forbidden(*a,**k): pytest.fail('deferred source fetched or researched')
    monkeypatch.setattr(catalog.PublicWebClient,'fetch',forbidden)
    monkeypatch.setattr(discovery,'allowed_to_fetch',forbidden)
    class Generator: _research_candidate=forbidden
    raw=catalog.StoredCandidate(copy.deepcopy(store.rows[1]))
    original=copy.deepcopy(raw)
    assert asyncio.run(publisher.process_candidate(raw,generator_factory=Generator))==[]
    assert raw==original


@pytest.mark.parametrize('failure',['format','contract'])
def test_generation_failure_without_draft_defers_real_version_and_exhausts(store,monkeypatch,failure):
    import publisher
    from test_agentic_publisher import dossier
    discovery.store_lead(lead())
    page=Page()
    monkeypatch.setattr(catalog.PublicWebClient,'fetch',lambda self,url:page.fetch(url))
    monkeypatch.setattr(discovery,'allowed_to_fetch',lambda url:True)
    monkeypatch.setattr(publisher,'save_research_run',lambda *a:1)
    research,writes=[],[]
    class Generator:
        async def _research_candidate(self,item,**kwargs):
            research.append(item['_verified_source']['sha256'])
            return dossier()
        async def generate_article(self,*a,**kwargs):
            writes.append(failure)
            raise (publisher.GenerationAuditError('No usable draft') if failure=='format' else
                   publisher.AgentContractError('No usable draft'))
    for attempt in range(1,4):
        source=catalog.StoredCandidate(copy.deepcopy(store.rows[1]))
        assert asyncio.run(publisher.process_candidate(source,generator_factory=Generator)) is None
        meta=store.rows[1]['operational_metadata']
        assert meta.get('recovery_attempts')==attempt
        assert meta['exhausted'] is (attempt==3) and meta['next_retry_at']
        assert meta['verified_fetch']['sha256']==research[-1] and not store.rows[1]['is_processed']
        assert not meta.get('draft_slug')
        # An immediate repeat must perform no fetch/research/writer work.
        assert asyncio.run(publisher.process_candidate(catalog.StoredCandidate(copy.deepcopy(store.rows[1])),
                            generator_factory=Generator))==[]
        assert len(research)==attempt
        if attempt<3: meta['next_retry_at']='2000-01-01T00:00:00+00:00'
    assert len(page.calls)==1
    assert len(writes)==(9 if failure=='format' else 3)
