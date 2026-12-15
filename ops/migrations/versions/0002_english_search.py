"""Weighted English search over localized title, excerpt and body."""
from alembic import op

revision = '0002_english_search'
down_revision = '0001_current_schema'


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE articles ADD COLUMN search_en tsvector GENERATED ALWAYS AS (
            setweight(to_tsvector('english'::regconfig,
                COALESCE(NULLIF(translations #>> '{en,title}', ''), title, '')), 'A')
            || setweight(to_tsvector('english'::regconfig,
                COALESCE(NULLIF(translations #>> '{en,excerpt}', ''),
                         NULLIF(translations #>> '{en,meta_description}', ''),
                         excerpt, meta_description, '')), 'B')
            || setweight(to_tsvector('english'::regconfig,
                regexp_replace(COALESCE(NULLIF(translations #>> '{en,html_content}', ''),
                           content, ''), '<[^>]*>', ' ', 'g')), 'C')
        ) STORED
    """)
    op.execute("CREATE INDEX articles_search_en_gin ON articles USING gin (search_en) WHERE status = 'published'")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index('articles_search_en_gin', table_name='articles')
    op.drop_column('articles', 'search_en')
