"""Prepare the isolated Compose database or migrate an existing database explicitly."""
import argparse
from pathlib import Path
import sys

# This directory also contains an operational CLI named harness_trace.py.
# Always resolve the runtime modules from automation/ first.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'automation'))

from database import get_connection, init_db, release_connection


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--initialize', action='store_true', help='Initialize a fresh development database')
    parser.add_argument('--upgrade-search', action='store_true', help='Apply the Alembic search revisions')
    args = parser.parse_args()

    if args.initialize:
        init_db()

    from editorial_runtime import migrate as migrate_editorial
    from generation_store import migrate as migrate_generation
    from harness_trace import migrate as migrate_trace
    from public_cache import migrate as migrate_public_cache
    from publish_queue import migrate as migrate_publish_queue

    connection = get_connection()
    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '3s'")
                cursor.execute("SET LOCAL statement_timeout = '15s'")
                cursor.execute('SELECT pg_advisory_xact_lock(%s)', (724690312,))
                if args.initialize:
                    migrate_editorial(cursor)
                migrate_public_cache(cursor)
                migrate_publish_queue(cursor)
                migrate_generation(cursor)
                migrate_trace(cursor)
    finally:
        release_connection(connection)

    if args.upgrade_search:
        from alembic import command
        from alembic.config import Config

        command.upgrade(Config(str(Path(__file__).with_name('alembic.ini'))), 'head')


if __name__ == '__main__':
    main()
