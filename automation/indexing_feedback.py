"""Normalize official inspection feedback and collect due post-publication snapshots."""
import copy
from datetime import datetime, timedelta, timezone

from search_console_client import SearchConsoleConfigurationError, SearchConsolePermissionError


AGE_BUCKETS = (3, 7, 14, 28)


def normalize_index_status(status):
    """Retain official fields separately from a conservative derived diagnosis."""
    if not isinstance(status, dict):
        raise ValueError("Index status must be an object")
    coverage = status.get("coverageState")
    robots = status.get("robotsTxtState")
    indexing = status.get("indexingState")
    fetch = status.get("pageFetchState")
    verdict = status.get("verdict")
    google_canonical = status.get("googleCanonical")
    user_canonical = status.get("userCanonical")

    if robots == "DISALLOWED" or fetch == "BLOCKED_ROBOTS_TXT":
        normalized = "BLOCKED_BY_ROBOTS"
    elif indexing in ("BLOCKED_BY_META_TAG", "BLOCKED_BY_HTTP_HEADER"):
        normalized = "BLOCKED_BY_NOINDEX"
    elif fetch in ("NOT_FOUND", "SOFT_404", "SERVER_ERROR"):
        normalized = fetch
    elif fetch in ("ACCESS_DENIED", "ACCESS_FORBIDDEN", "BLOCKED_4XX"):
        normalized = "ACCESS_DENIED"
    elif fetch in ("REDIRECT_ERROR", "INTERNAL_CRAWL_ERROR", "INVALID_URL"):
        normalized = "FETCH_ERROR"
    elif (google_canonical and user_canonical and google_canonical != user_canonical):
        normalized = "ALTERNATE_CANONICAL"
    elif coverage in ("Duplicate, Google chose different canonical than user",
                      "Duplicate, Google chose different canonical"):
        normalized = "ALTERNATE_CANONICAL"
    elif coverage == "Crawled - currently not indexed":
        normalized = "CRAWLED_NOT_INDEXED"
    elif coverage == "Discovered - currently not indexed":
        normalized = "DISCOVERED_NOT_INDEXED"
    elif verdict == "PASS":
        normalized = "INDEXED"
    else:
        normalized = "UNKNOWN"

    return {
        "verdict": verdict,
        "normalized_state": normalized,
        "coverage_state": coverage,
        "robots_txt_state": robots,
        "indexing_state": indexing,
        "page_fetch_state": fetch,
        "google_canonical": google_canonical,
        "user_canonical": user_canonical,
        "last_crawl_time": status.get("lastCrawlTime"),
        "raw_result": copy.deepcopy(status),
    }


def collect_due_observations(now, client, repository):
    """Inspect each due published URL once and store only actual-time observations."""
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime")
    now = now.astimezone(timezone.utc)
    summary = {"checked": 0, "saved": 0, "skipped": 0, "errors": 0,
               "inspections_succeeded": 0, "fatal_configuration_error": False,
               "observation_save_attempts": 0, "observation_saves_succeeded": 0,
               "warnings": []}
    seen = set()
    for target in repository.list_published_inspection_targets():
        slug, url = target.get("article_slug"), target.get("inspected_url")
        if not slug or not url or url in seen:
            summary["skipped"] += 1
            summary["warnings"].append("invalid_or_duplicate_target")
            continue
        seen.add(url)
        published_at = target.get("published_at")
        if not isinstance(published_at, datetime) or published_at.tzinfo is None or published_at.utcoffset() is None:
            summary["skipped"] += 1
            summary["warnings"].append("unknown_published_at")
            continue
        age = now - published_at.astimezone(timezone.utc)
        if age < timedelta(0):
            summary["skipped"] += 1
            summary["warnings"].append("future_published_at")
            continue
        observed = set(target.get("observed_buckets") or ())
        due = [bucket for bucket in AGE_BUCKETS
               if age >= timedelta(days=bucket) and bucket not in observed]
        if not due:
            summary["skipped"] += 1
            continue
        summary["checked"] += 1
        try:
            fields = normalize_index_status(client.inspect_url(url))
        except SearchConsoleConfigurationError:
            summary["errors"] += 1
            summary["fatal_configuration_error"] = True
            summary["warnings"].append("configuration_error")
            break
        except SearchConsolePermissionError:
            summary["errors"] += 1
            summary["warnings"].append("permission_denied")
            continue
        except Exception:
            summary["errors"] += 1
            summary["warnings"].append("inspection_failed")
            continue
        summary["inspections_succeeded"] += 1
        for bucket in due:
            item = dict(fields, article_slug=slug, inspected_url=url,
                        age_bucket_days=bucket, inspected_at=now)
            summary["observation_save_attempts"] += 1
            try:
                inserted_id = repository.save_indexing_observation(item)
            except Exception:
                summary["errors"] += 1
                summary["warnings"].append("observation_save_failed")
                continue
            summary["observation_saves_succeeded"] += 1
            if inserted_id is None:
                summary["skipped"] += 1
            else:
                summary["saved"] += 1
    return summary
