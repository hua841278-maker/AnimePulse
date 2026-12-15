"""Program-owned UTC clock context; never read a clock from candidate/model data."""
from datetime import date, datetime, timezone


def trusted_server_context(now=None):
    value = now() if now is not None else datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Server clock must return a timezone-aware datetime")
    return {"as_of": value.astimezone(timezone.utc).isoformat(), "origin": "server_utc_clock"}


def candidate_date(value):
    """Preserve actual date precision; do not stringify arbitrary candidate objects."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, str):
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
            return value
        except ValueError:
            return None
    return None
