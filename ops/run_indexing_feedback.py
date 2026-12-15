"""Explicit read-only Search Console feedback run; never publishes or requests indexing."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "automation"))

from indexing_feedback import collect_due_observations
from search_console_client import (
    SearchConsoleClient, SearchConsoleConfigurationError, SearchConsoleNotConfigured,
)


def main(argv=None, client_factory=None, repository_factory=None, now=None):
    parser = argparse.ArgumentParser(description="Collect due official URL Inspection feedback")
    parser.parse_args(argv)
    client_factory = client_factory or SearchConsoleClient.from_environment
    try:
        client = client_factory()
    except SearchConsoleNotConfigured:
        print("SKIPPED_NOT_CONFIGURED checked=0 saved=0 skipped=0 errors=0")
        return 0
    except SearchConsoleConfigurationError:
        print("CONFIGURATION_ERROR checked=0 saved=0 skipped=0 errors=1")
        return 2
    if repository_factory is None:
        from agent_persistence import IndexingObservationRepository
        repository_factory = IndexingObservationRepository
    try:
        summary = collect_due_observations(now or datetime.now(timezone.utc),
                                           client, repository_factory())
    except Exception:
        print("COLLECTION_ERROR checked=0 saved=0 skipped=0 errors=1")
        return 1
    failed = ((summary["checked"] > 0 and summary["inspections_succeeded"] == 0) or
              (summary["observation_save_attempts"] > 0 and
               summary["observation_saves_succeeded"] == 0))
    configuration_error = summary["fatal_configuration_error"]
    status = ("CONFIGURATION_ERROR" if configuration_error else
              "FAILED" if failed else "PARTIAL_ERROR" if summary["errors"] else "COMPLETED")
    line = "%s checked=%s saved=%s skipped=%s errors=%s" % (
        status, summary["checked"], summary["saved"], summary["skipped"], summary["errors"])
    reasons = Counter(summary["warnings"])
    if reasons:
        line += " reasons=" + ",".join("%s=%s" % (reason, count)
                                      for reason, count in sorted(reasons.items()))
    print(line)
    return 2 if configuration_error else 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
