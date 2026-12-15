"""Reusable fakes and payload factories for agent pipeline tests."""

import copy
import json


class ScriptedModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.prompts = []

    async def call(self, system, user, *, timeout_seconds=None):
        self.calls += 1
        self.prompts.append({"system": system, "user": user})
        value = self.responses.pop(0)
        return json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else value


class FakeResponse:
    def __init__(self, status_code, headers, body, json_body=None):
        self.status_code = status_code
        self.headers = headers
        self._body = body
        self._json_body = json_body

    def iter_content(self, chunk_size=65536):
        for index in range(0, len(self._body), chunk_size):
            yield self._body[index:index + chunk_size]

    def json(self):
        return copy.deepcopy(self._json_body)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.last_url = None
        self.last_json = None

    def get(self, url, **kwargs):
        self.last_url = url
        return self.responses.pop(0)

    def post(self, url, json=None, **kwargs):
        self.last_url = url
        self.last_json = copy.deepcopy(json)
        return self.responses.pop(0)


class FakeCredentials:
    valid = True
    token = "test-token"

    def refresh(self, _request):
        self.valid = True


class FakeResearchTools:
    def __init__(self):
        self.search_queries = []
        self.fetched_urls = []
        self.history_queries = []
        self.site_body_reads = []

    def search_web(self, query):
        self.search_queries.append(query)
        return [
            {
                "title": "Official news",
                "url": "https://example.com/official",
                "snippet": "October 7 premiere",
            }
        ]

    def fetch_url(self, url):
        self.fetched_urls.append(url)
        return {
            "final_url": url,
            "title": "Official news",
            "text": "The anime premieres October 7.",
        }

    def find_similar_articles(self, topic):
        self.history_queries.append(topic)
        return [
            {
                "slug": "existing-release-guide",
                "title": topic,
                "excerpt": "Release guide",
            }
        ]

    def get_site_article(self, slug):
        self.site_body_reads.append(slug)
        return {"slug": slug, "title": "Existing guide", "content": "Existing public body", "truncated": False}


def valid_dossier():
    return {
        "decision": "WRITE_NEW",
        "topic": "Anime title announces October premiere",
        "primary_search_intent": "release date and streaming availability",
        "audience": "anime viewers",
        "confirmed_facts": [
            {
                "claim": "The premiere is October 7.",
                "source_urls": ["https://example.com/official"],
            }
        ],
        "uncertainties": ["International streaming platform is unconfirmed."],
        "sources": [
            {
                "url": "https://example.com/official",
                "role": "primary",
                "why_used": "official announcement",
            }
        ],
        "unique_angle": "Separate confirmed schedule facts from regional unknowns.",
        "existing_article_slug": "",
        "reasoning_summary": "Enough primary evidence exists for a useful release guide.",
    }


def valid_judgment():
    dimensions = {
        name: {
            "score": 80,
            "reason": f"{name} is supported.",
            "evidence": ["Specific article observation."],
        }
        for name in (
            "evidence",
            "intent",
            "originality",
            "depth",
            "structure",
            "on_page",
            "localization_media",
        )
    }
    return {
        "verdict": "SHIP",
        "dimensions": dimensions,
        "indexing_value_summary": "This page answers a distinct release-date query.",
        "required_changes": [],
        "recommended_action": "PUBLISH",
    }


def review_action(name, arguments, reason="Check a material editorial uncertainty."):
    return {"action": name, "arguments": copy.deepcopy(arguments), "reason": reason}


def finish_review(judgment=None, refs=None):
    value = copy.deepcopy(valid_judgment() if judgment is None else judgment)
    value["verification_refs"] = copy.deepcopy([] if refs is None else refs)
    return review_action("finish_review", {"judgment": value})


def candidate():
    return {
        "id": 1,
        "title": "Anime title premiere",
        "link": "https://example.com/seed",
        "text_content": "Seed report",
    }


def short_complete_article():
    en = {
        "title": "Anime premiere date",
        "meta_description": "Confirmed premiere details.",
        "html_content": (
            "<h1>Anime premiere date</h1>"
            "<p>The official site confirms October 7.</p>"
        ),
    }
    zh = {
        "title": "动画首播日期",
        "meta_description": "官方确认的首播信息。",
        "html_content": (
            "<h1>动画首播日期</h1>"
            "<p>官方网站确认于 10 月 7 日首播。</p>"
        ),
    }
    return {
        "slug": "anime-premiere-date",
        "title": zh["title"],
        "content": zh["html_content"],
        "cover_image": "/uploads/test.webp",
        "translations": {"en": en, "zh": zh},
        "claim_evidence": [
            {
                "claim": "October 7 premiere",
                "evidence": "https://example.com/official",
                "status": "confirmed",
            }
        ],
    }
