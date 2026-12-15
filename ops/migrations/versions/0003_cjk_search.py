"""Index localized Chinese, Japanese and Korean titles and summaries."""
from alembic import op

revision = '0003_cjk_search'
down_revision = '0002_english_search'
_LOCALES = ('zh', 'ja', 'ko')


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute('CREATE EXTENSION IF NOT EXISTS pg_trgm')
    additions = []
    for lang in _LOCALES:
        additions.append(f"""
            ADD COLUMN search_{lang} text GENERATED ALWAYS AS (
                COALESCE(NULLIF(translations #>> '{{{lang},title}}', ''), title, '') || ' ' ||
                COALESCE(NULLIF(translations #>> '{{{lang},excerpt}}', ''),
                         NULLIF(translations #>> '{{{lang},meta_description}}', ''),
                         excerpt, meta_description, '')
            ) STORED
        """)
    op.execute('ALTER TABLE articles ' + ','.join(additions))
    for lang in _LOCALES:
        op.execute(f"CREATE INDEX articles_search_{lang}_gin ON articles "
                   f"USING gin (search_{lang} gin_trgm_ops) WHERE status = 'published'")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    for lang in reversed(_LOCALES):
        op.drop_index(f'articles_search_{lang}_gin', table_name='articles')
        op.drop_column('articles', f'search_{lang}')
    # pg_trgm may predate this migration or be shared by other applications.
