import os


TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def enabled(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return bool(default)
    return raw.strip().lower() in TRUE_VALUES


def agentic_seo_enabled() -> bool:
    return enabled("AGENTIC_SEO_ENABLED", default=True)
