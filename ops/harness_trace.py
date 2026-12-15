"""Explicit Trace schema migration or read-only run export (no models/publication)."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]


def _database_url(env_file, explicit=False):
    path = Path(env_file)
    if path.is_file():
        # Parse only this setting: no shell expansion, execution, or application imports.
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            match = re.match(r'^\s*(?:export\s+)?DATABASE_URL\s*=\s*(.*?)\s*$', line)
            if match:
                value = match.group(1)
                if value[:1] in ('"', "'") and value[-1:] == value[:1]:
                    value = value[1:-1]
                else:
                    value = value.split(' #', 1)[0].strip()
                if value:
                    return value
                break
    if explicit:
        raise ValueError('DATABASE_URL missing from specified environment file')
    value = os.getenv('DATABASE_URL')
    if not value:
        raise ValueError('DATABASE_URL is required in the environment or selected env file')
    return value


def _runtime():
    # The CLI has the same basename as the library, so load an unambiguous path.
    sys.path.insert(0, str(ROOT / 'automation'))
    spec = importlib.util.spec_from_file_location('_harness_trace_runtime', ROOT / 'automation/harness_trace.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', default=argparse.SUPPRESS,
                        help='configuration file (default: project .env, or DATABASE_URL environment)')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('migrate', 'export'):
        command = commands.add_parser(name)
        command.add_argument('--env-file', default=argparse.SUPPRESS)
        if name == 'export':
            command.add_argument('run_id')
    args = parser.parse_args(argv)
    connection = None
    try:
        explicit = hasattr(args, 'env_file')
        dsn = _database_url(args.env_file if explicit else ROOT / '.env', explicit)
        runtime = _runtime()
        connection = runtime.connect(dsn, readonly=args.command == 'export')
        if args.command == 'export':
            print(json.dumps(runtime.export_run(args.run_id, connection), ensure_ascii=False))
        else:
            with connection:
                with connection.cursor() as cursor:
                    runtime.migrate(cursor)
            print('TRACE_SCHEMA_READY: append-only observations; no article or accounting writes')
        return 0
    except Exception as error:
        print('trace command failed (' + re.sub(r'[^a-zA-Z0-9_]', '_', type(error).__name__) + ')',
              file=sys.stderr)
        return 1
    finally:
        if connection is not None:
            connection.close()


if __name__ == '__main__':
    raise SystemExit(main())
