import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../automation"))

from publisher import run_pipeline
import logger as L
from feature_flags import enabled, agentic_seo_enabled


def _count_published_results(result):
    if not result:
        return 0
    if isinstance(result, dict):
        result = [result]
    return sum(
        1
        for item in result
        if isinstance(item, dict) and item.get("status") == "published"
    )


async def run_batch(count=3, tier_mode="default"):
    if not agentic_seo_enabled():
        L.warn("Agentic SEO is disabled; batch stopped.")
        return []
    if not enabled("AUTO_PUBLISH_ENABLED"):
        L.warn("Automatic publishing is disabled; set AUTO_PUBLISH_ENABLED=1 for an explicit run.")
        return []
    L.section(f"Start batch publishing {count} article(s) (Mode: {tier_mode})")
    success_count = 0
    for i in range(count):
        L.info(f"== Processing article {i + 1}/{count} ==")
        result = await run_pipeline(tier_mode=tier_mode)
        published_count = _count_published_results(result)
        if published_count:
            success_count += published_count
        else:
            L.warn("Pipeline did not publish an article; it may have no source or failed quality generation.")

        if i < count - 1:
            L.info("Waiting 15 seconds before processing the next article...")
            await asyncio.sleep(15)

    L.section(f"Batch finished: published {success_count}/{count} article(s).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("count", nargs="?", type=int, default=3)
    parser.add_argument("--tier1", action="store_true", help="Run in Tier 1 Fast Mode")
    args = parser.parse_args()

    mode = "tier1" if args.tier1 else "default"
    if agentic_seo_enabled() and enabled('AUTO_PUBLISH_ENABLED'):
        import editorial_runtime
        editorial_runtime.activate()
    asyncio.run(run_batch(args.count, tier_mode=mode))
