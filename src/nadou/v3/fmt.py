"""Every v3 timestamp leaves the API in Beijing time (+08:00), whatever the DB returns."""

from datetime import datetime

from nadou.text import RecordAge


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=RecordAge.TZ)
    return value.astimezone(RecordAge.TZ).isoformat()
