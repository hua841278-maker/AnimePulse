"""Offline, fixed-input writer character comparison; no models or live database."""
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import types

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'automation'))
from article_history import HistorySession, BODY_READ_LIMIT
from generation_policy import build_generation_prompts

NOW = datetime(2026,10,31,12,tzinfo=timezone.utc)


def encoded(value):
    return json.dumps(value,ensure_ascii=False,default=lambda value:value.isoformat())


def history_fixture():
    rows=[]
    for n in range(347):
        title=('Orion season 2' if n<5 else 'Other series %d'%n)
        body=('Historical sourced context. 历史资料。 '*300)[:6000]
        if n==0: body=('Canonical facts remain useful. 仍正确的旧内容。 '*3000)[:100000]
        rows.append(dict(slug='old-%03d'%n,title=title,date='2026-01-02',
            category='新闻资讯',excerpt=('Supported public summary. 公开摘要。 '*12)[:240],
            content=body,status='published',updated_at=NOW,published_at=NOW,
            translations={lang:dict(title=title,html_content=body,excerpt='Localized public summary.')
                          for lang in ('en','zh','ja','ko')}))
    return rows


class ProjectionDB:
    """Injected DB boundary: deterministic relevant projections, not SQL ranking emulation."""
    def __init__(self,rows): self.rows,self.queries,self.result=rows,[],None
    def cursor(self,**kwargs): return self
    def execute(self,sql,params):
        self.queries.append((sql,params))
        if sql.startswith('WITH query_terms'):
            self.result=[{key:row[key] for key in ('slug','title','date','category','excerpt','updated_at')}
                         for row in self.rows[:params[-1]]]
        elif sql.startswith('SELECT status, updated_at'):
            self.result=dict(status='published',updated_at=NOW)
        elif 'content_length' in sql:
            row=next(row for row in self.rows if row['slug']==params[-2])
            body=row['translations'][params[0]]['html_content']
            self.result=dict(slug=row['slug'],date=row['date'],updated_at=NOW,published_at=NOW,
                             content=body[:BODY_READ_LIMIT],content_length=len(body))
        else: raise AssertionError('Unexpected measurement SQL')
    def fetchall(self): return self.result
    def fetchone(self): return self.result
    def rollback(self): pass
    def close(self): pass


def baseline_module(ref):
    if not re.fullmatch('[0-9a-fA-F]{7,40}',ref):
        raise ValueError('baseline-ref must be a hexadecimal commit ID')
    result=subprocess.run(['git','show',ref+':automation/generation_policy.py'],
        cwd=str(ROOT),capture_output=True,check=True,text=True,encoding='utf-8')
    module=types.ModuleType('_history_measurement_baseline')
    exec(compile(result.stdout,ref+':automation/generation_policy.py','exec'),module.__dict__)
    return module


def metrics(system,user,*,received,search_count=0,target_body_chars=0,target_json_chars=None,
            target_truncated=False,automatic_update_allowed=None):
    data=json.loads(user)
    target=data.get('update_target')
    return dict(history_rows_supplied=received,candidate_count=len(data['related_articles']),
        search_count=search_count,summary_json_chars=len(encoded(data['related_articles'])),
        target_json_chars=(len(encoded(target)) if target else 0) if target_json_chars is None else target_json_chars,
        target_body_chars=target_body_chars,target_truncated=target_truncated,
        automatic_update_allowed=automatic_update_allowed,system_chars=len(system),user_chars=len(user),
        total_chars=len(system)+len(user))


def measure(baseline_ref='62e8ba0'):
    baseline=baseline_module(baseline_ref)
    rows=history_fixture()
    source=dict(title='Orion season 2 premiere announced',category='新闻资讯',date='2026-10-30',
                link='https://example.com/orion-announcement',text_content='A source reports the Orion premiere. '*30)
    dossier=dict(decision='WRITE_NEW',topic='Orion season 2',primary_search_intent='premiere news',
        audience='anime viewers',confirmed_facts=['The source reports a premiere.'],uncertainties=[],
        sources=[dict(url=source['link'],role='primary')],unique_angle='An attributed factual report.',
        existing_article_slug=None,reasoning_summary='Read evidence supports the report.')
    scenarios={}
    for name,update in (('new_message',False),('large_update',True)):
        current=copy.deepcopy(dossier)
        if update: current.update(decision='UPDATE_EXISTING',existing_article_slug=rows[0]['slug'])
        arguments=dict(title=source['title'],category=source['category'],text_content=source['text_content'],
            source_url=source['link'],settings={},research_dossier=current,candidate_context=source,now=lambda:NOW)
        old=copy.deepcopy(arguments)
        if update:
            # Exact original publisher's full canonical-body append path (62e8ba0).
            old['text_content']+='\n\nExisting canonical article context:\n'+rows[0]['content']
        before_system,before_user=baseline.build_generation_prompts(recent_articles=rows,**old)
        db=ProjectionDB(rows)
        session=HistorySession(lambda:db)
        session.search(source)
        target=None
        if update:
            session.get_site_article(rows[0]['slug'])
            state=session.target_state(rows[0]['slug'])
            target=dict(slug=state['slug'],title=state['title'],content=state['content'],
                        truncated=not state['body_complete'])
        after_system,after_user=build_generation_prompts(history_context=session.public_context(),
            update_target=target,**arguments)
        public_target=json.loads(after_user).get('update_target') or {}
        scenarios[name]=dict(
            before=metrics(before_system,before_user,received=len(rows),
                target_body_chars=len(rows[0]['content']) if update else 0,
                target_json_chars=(len(encoded(old['text_content']))-len(encoded(source['text_content']))) if update else 0,
                automatic_update_allowed=True if update else None),
            after=metrics(after_system,after_user,received=len(session.public_context()['articles']),
                search_count=session.public_context()['search_count'],
                target_body_chars=len(public_target.get('content','')),
                target_truncated=bool(public_target.get('truncated')),
                automatic_update_allowed=(not public_target.get('truncated')) if update else None),
            history_sql_calls=len(db.queries))
    return dict(baseline_ref=baseline_ref,units='characters',
        inputs=dict(article_count=len(rows),locales=['en','zh','ja','ko'],as_of=NOW.isoformat(),
            ordinary_body_chars=6000,target_body_chars=len(rows[0]['content']),summary_chars=240,
            source_body_chars=len(source['text_content']),
            fixture_sha256=hashlib.sha256(encoded(rows).encode('utf-8')).hexdigest(),
            description='Same 347 synthetic public rows in both scenarios; five Orion-related projections. '
                        'Every row includes a body, four locale bodies, and public summary. '
                        'Large target is 100000 characters. Fake DB projection does not simulate SQL ranking.'),
        scenarios=scenarios,
        limitations='Character counts, not tokens, billing, quality scores, or real retrieval benchmarks. '
                     'Before target_json_chars is the exact escaped seed-text append delta; after is update_target JSON. '
                     'automatic_update_allowed describes body-completeness protection only, not SHIP approval.')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref',default='62e8ba0')
    parser.add_argument('--json',action='store_true')
    args=parser.parse_args(argv)
    report=measure(args.baseline_ref)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
