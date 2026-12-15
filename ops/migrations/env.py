"""Use the explicitly supplied database URL; never read a dotenv file here."""
import os

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool


def migrate():
    if context.is_offline_mode():
        raise RuntimeError("Search migrations verify the installed schema and require a database")
    url = os.environ.get('DATABASE_URL')
    if not url:
        raise RuntimeError('Set DATABASE_URL to the intended migration database')
    for prefix in ('postgres://', 'postgresql://'):
        if url.startswith(prefix):
            url = 'postgresql+psycopg2://' + url[len(prefix):]
            break
    engine = create_engine(url, poolclass=NullPool, connect_args={'connect_timeout': 5})
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, transactional_ddl=True)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


migrate()
