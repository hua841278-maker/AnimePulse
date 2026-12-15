"""Adopt the schema created by container_database.py without rewriting existing data."""
from alembic import op
from sqlalchemy import inspect

revision = '0001_current_schema'
down_revision = None


def upgrade():
    existing = inspect(op.get_bind())
    if not existing.has_table('articles'):
        raise RuntimeError('Initialize the existing schema with ops/container_database.py first')
    columns = {column['name'] for column in existing.get_columns('articles')}
    required = {'slug', 'title', 'excerpt', 'content', 'meta_description', 'status', 'translations'}
    if not required <= columns:
        raise RuntimeError('Existing articles schema is missing fields required by the search migration')


def downgrade():
    # A baseline marker never owns or drops previously initialized tables.
    pass
