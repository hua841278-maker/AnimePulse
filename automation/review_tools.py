"""Public-web and short-lived, read-only site tools for quality review.

Results remain subject to review_protocol.make_observation's final whitelist and
budget. No publisher entry point or shared database connection pool is used.
"""

from outbound_web import PublicWebClient, WebSearchTool
from review_protocol import ReviewUnavailable
from article_history import HistorySession, HistoryUnavailable, open_history_connection


def open_review_connection(dsn):
    """Open one independent connection; never retry or invoke pool health checks."""
    return open_history_connection(dsn)


def _default_connection():
    from database import DATABASE_URL
    return open_review_connection(DATABASE_URL)


class ReviewTools:
    """Inject search/fetch clients and a no-argument connection_factory().

    An injected factory must return a dedicated DB-API connection whose lifecycle
    belongs to this adapter. Production uses open_review_connection(DATABASE_URL).
    """

    def __init__(self, search_tool=None, public_web_client=None, connection_factory=None, *,
                 history_session=None):
        self.search_tool = WebSearchTool() if search_tool is None else search_tool
        self.public_web_client = PublicWebClient() if public_web_client is None else public_web_client
        self.connection_factory = _default_connection if connection_factory is None else connection_factory
        if history_session is not None and not isinstance(history_session, HistorySession):
            raise TypeError("history_session must be a trusted HistorySession")
        self.history_session = (HistorySession(self.connection_factory) if history_session is None
                                else history_session)

    def search_web(self, query):
        function = getattr(self.search_tool,'search_report',self.search_tool.search)
        return function(query, max_results=5)

    def fetch_url(self, url):
        result = self.public_web_client.fetch(url)
        # The shared research extractor silently caps these fields. Even an exact
        # boundary may be clipped, so review must conservatively report partial.
        if isinstance(result, dict) and (
            result.get("truncated") is True
            or isinstance(result.get("text"), str) and len(result["text"]) >= 20000
            or isinstance(result.get("html_excerpt"), str) and len(result["html_excerpt"]) >= 8000
        ):
            return dict(result, truncated=True)
        return result

    def find_similar_articles(self, topic):
        try:
            return self.history_session.search(topic)
        except HistoryUnavailable:
            raise ReviewUnavailable("review site read unavailable") from None

    def get_site_article(self, slug):
        try:
            return self.history_session.get_site_article(slug)
        except HistoryUnavailable:
            raise ReviewUnavailable("review site read unavailable") from None
