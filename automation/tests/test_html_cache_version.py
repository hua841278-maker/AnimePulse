import os

import api_server
import ssr_renderer


def _article():
    return {
        "slug": "cache-test",
        "title": "Cache test article",
        "excerpt": "A complete article excerpt for cache validation.",
        "content": "<p>Article body</p>",
        "coverImage": "/uploads/cover.jpg",
        "date": "2026-07-24",
        "author": "AnimePulse",
        "translations": {},
    }


def test_ssr_post_cache_changes_when_template_mtime_changes(monkeypatch, tmp_path):
    index_path = tmp_path / "index.html"
    index_path.write_text(
        '<html><head><title>Old</title><!-- SSR_META --></head><body>asset-old.js<!-- SSR_CONTENT --></body></html>',
        encoding="utf-8",
    )
    monkeypatch.setattr(ssr_renderer, "INDEX_HTML_PATH", str(index_path))
    monkeypatch.setattr(ssr_renderer, "get_article", lambda slug, track_view=False: _article())
    ssr_renderer._ssr_post_cache.clear()

    first = ssr_renderer.render_post_page("cache-test", "zh")
    old_stat = index_path.stat()
    index_path.write_text(
        '<html><head><title>Old</title><!-- SSR_META --></head><body>asset-new.js<!-- SSR_CONTENT --></body></html>',
        encoding="utf-8",
    )
    os.utime(index_path, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns + 1_000_000_000))

    second = ssr_renderer.render_post_page("cache-test", "zh")

    assert "asset-old.js" in first
    assert "asset-new.js" in second
    assert "asset-old.js" not in second


def test_html_responses_require_revalidation():
    response = api_server.html_response("<html></html>")

    assert "max-age=0" in response.headers["Cache-Control"]
    assert "must-revalidate" in response.headers["Cache-Control"]


def test_spa_index_cache_changes_when_template_mtime_changes(monkeypatch, tmp_path):
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    index_path = dist_dir / "index.html"
    index_path.write_text("<html>asset-old.js</html>", encoding="utf-8")
    monkeypatch.setattr(api_server, "DIST_DIR", str(dist_dir))
    monkeypatch.setattr(api_server, "_cached_index_html", None)
    monkeypatch.setattr(api_server, "_cached_index_version", None, raising=False)

    first = api_server._serve_index().body.decode("utf-8")
    old_stat = index_path.stat()
    index_path.write_text("<html>asset-new.js</html>", encoding="utf-8")
    os.utime(index_path, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns + 1_000_000_000))

    second = api_server._serve_index().body.decode("utf-8")

    assert "asset-old.js" in first
    assert "asset-new.js" in second
