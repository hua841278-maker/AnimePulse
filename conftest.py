"""Configure the regression process before any application module is imported."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import pytest


def _disposable_url(name, schemes, path=None):
    try:
        url = urlsplit(os.environ.get(name, ''))
        local = (url.scheme in schemes and url.hostname == '127.0.0.1'
                 and url.port is not None and not url.query and not url.fragment
                 and (path is None or url.path == path))
    except ValueError:
        local = False
    if not local:
        raise pytest.UsageError(f'{name} must point to a disposable 127.0.0.1 test service')


_QUEUE = os.getenv('ANIMEPULSE_RUN_QUEUE_INTEGRATION') == '1'
_GENERATION = os.getenv('ANIMEPULSE_RUN_GENERATION_INTEGRATION') == '1'
if _QUEUE or _GENERATION:
    _disposable_url('DATABASE_URL', {'postgresql', 'postgres'}, '/animepulse_test')
else:
    os.environ['DATABASE_URL'] = 'postgresql://127.0.0.1:1/animepulse_test'
for _key in ('PUBLISH_QUEUE_REDIS_URL', 'PUBLIC_CACHE_REDIS_URL'):
    if _QUEUE:
        _disposable_url(_key, {'redis'})
    else:
        os.environ.pop(_key, None)

_state = TemporaryDirectory(prefix='animepulse-pytest-')
os.environ.update({
    'PYTHON_DOTENV_DISABLED': '1',
    'APP_ENV': 'production',
    'JWT_SECRET': 'animepulse-regression-fixture-only',
    'ENABLE_STARTUP_DB_INIT': '0',
    'ENABLE_PUBLISH_SCHEDULER': '0',
    'ENABLE_GENERATION_PIPELINE': '0',
    'ENABLE_IN_APP_CACHE_WARM': '0',
    'SERVE_CONTAINER_UPLOADS': '0',
    'ANIME_AGENT_TRACE_ENABLED': '0',
    'BACKLINK_STATE_PATH': str(Path(_state.name) / 'state.json'),
    'BACKLINK_SECRET_PATH': str(Path(_state.name) / 'secret.json'),
})
