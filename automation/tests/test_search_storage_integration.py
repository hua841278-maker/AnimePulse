"""Real Alembic lifecycle and search contract on a disposable PostgreSQL database."""
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv('ANIMEPULSE_RUN_QUEUE_INTEGRATION') != '1'
    or os.getenv('PYTHON_DOTENV_DISABLED') != '1',
    reason='requires explicit disposable PostgreSQL and the existing integration gate',
)


def test_search_migrates_queries_and_rolls_back_without_changing_article():
    from alembic import command
    from alembic.config import Config
    import psycopg2
    from psycopg2.extras import Json
    from fastapi.testclient import TestClient
    from api_server import app
    from uuid import uuid4

    url = os.environ['DATABASE_URL']
    parsed = urlsplit(url)
    assert parsed.hostname == '127.0.0.1' and parsed.path == '/animepulse_test'
    config = Config(str(Path(__file__).resolve().parents[2] / 'ops/alembic.ini'))
    slug = 'fts-fixture-' + uuid4().hex
    draft_slug = slug + '-draft'
    translations = {
        'en': {'title': 'Radiant Nexus', 'html_content': '<p>The champions were running.</p>'},
        'ja': {'title': 'アニメ幻想物語', 'excerpt': '第七話の番組案内'},
        'ko': {'title': '별빛 판타지 세계', 'excerpt': '시즌 방송 예고'},
    }
    connection = psycopg2.connect(url)
    try:
        command.downgrade(config, 'base')
        with connection, connection.cursor() as cursor:
            for item, state in ((slug, 'published'), (draft_slug, 'draft')):
                cursor.execute('''INSERT INTO articles (slug, title, status, excerpt, content, translations)
                    VALUES (%s, '流星幻想故事', %s, '作品第七话', '<p>现有内容</p>', %s)''',
                               (item, state, Json(translations)))
        command.upgrade(config, 'head')
        command.upgrade(config, 'head')  # Startup on an upgraded database is idempotent.
        client = TestClient(app)
        for lang, query in [('en', 'champion runs'), ('zh', '流星幻想'), ('ja', '幻想物語'), ('ko', '별빛 판타지')]:
            result = client.get('/api/search', params={'q': query, 'lang': lang}).json()
            assert result['success'] and result['query'] == query
            assert slug in [row['slug'] for row in result['results']], (lang, result)
            assert draft_slug not in [row['slug'] for row in result['results']]
        with connection, connection.cursor() as cursor:
            cursor.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'articles' AND indexname LIKE 'articles_search_%'")
            assert {row[0] for row in cursor.fetchall()} == {f'articles_search_{lang}_gin' for lang in ('en', 'zh', 'ja', 'ko')}
        command.downgrade(config, '0001_current_schema')
        with connection, connection.cursor() as cursor:
            cursor.execute('SELECT title, content, translations FROM articles WHERE slug = %s', (slug,))
            assert cursor.fetchone() == ('流星幻想故事', '<p>现有内容</p>', translations)
            cursor.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'articles' AND column_name = 'search_en'")
            assert cursor.fetchone() is None
        fallback = client.get('/api/search', params={'q': '流星幻想', 'lang': 'zh'}).json()
        assert slug in [row['slug'] for row in fallback['results']]
    finally:
        with connection, connection.cursor() as cursor:
            cursor.execute('DELETE FROM articles WHERE slug = ANY(%s)', ([slug, draft_slug],))
        connection.close()


def test_compose_bootstrap_can_reapply_after_search_columns_exist():
    import psycopg2
    from uuid import uuid4

    url = os.environ['DATABASE_URL']
    target = urlsplit(url)
    assert target.hostname == '127.0.0.1' and target.path == '/animepulse_test'
    root = Path(__file__).resolve().parents[2]
    bootstrap = [sys.executable, '-B', str(root / 'ops/container_database.py'),
                 '--initialize', '--upgrade-search']
    for _ in range(2):
        subprocess.run(bootstrap, cwd=root, check=True, timeout=25)

    slug = f'generated-revision-{uuid4().hex}'
    connection = psycopg2.connect(url)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO articles (slug, title) VALUES (%s, 'Original title') RETURNING updated_at",
                (slug,),
            )
            revision, = cursor.fetchone()
            cursor.execute("UPDATE articles SET title = title WHERE slug = %s RETURNING updated_at", (slug,))
            assert cursor.fetchone() == (revision,)
            cursor.execute("UPDATE articles SET views = views + 1 WHERE slug = %s RETURNING updated_at", (slug,))
            assert cursor.fetchone() == (revision,)
            cursor.execute("UPDATE articles SET title = 'Changed title' WHERE slug = %s RETURNING updated_at", (slug,))
            assert cursor.fetchone()[0] > revision
    finally:
        connection.rollback()
        connection.close()
