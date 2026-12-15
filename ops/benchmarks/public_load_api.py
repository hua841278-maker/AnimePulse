"""Test-only entry point: bypass the workload's caches without changing production."""
import os

import api_server as api
import publisher
import uvicorn

if os.environ.get('PUBLIC_CACHE_REDIS_URL') != 'redis://redis-cache:6379/0':
    raise RuntimeError('Requires the dedicated Compose cache')
if os.environ.get('ANIMEPULSE_BENCH_DISABLE_CACHE') == '1':
    # TTL zero also bypasses the sitemap's nested indexing-summary cache.
    api._ARTICLES_TTL = api._ARTICLE_DETAIL_TTL = api._SITEMAP_TTL = 0
    publisher.INDEXING_SUMMARY_CACHE_TTL = 0

uvicorn.run(api.app, host='0.0.0.0', port=3001)
