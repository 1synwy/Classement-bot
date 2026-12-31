from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")


def utc_now() -> datetime:
    from datetime import timezone
    return datetime.now(timezone.utc)


def period_key(period: str, now: datetime | None = None) -> str:
    now = (now or utc_now()).astimezone(PARIS)
    if period == "day":
        return now.strftime("%Y-%m-%d")
    if period == "month":
        return now.strftime("%Y-%m")
    if period == "week":
        monday = now - timedelta(days=now.weekday())
        return monday.strftime("%Y-%m-%d")
    return "all"


def period_bounds(period: str, now: datetime | None = None) -> tuple[datetime, datetime]:
    now = (now or utc_now()).astimezone(PARIS)
    if period == "day":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    elif period == "week":
        start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=7)
    elif period == "month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if start.month == 12:
            end = start.replace(year=start.year + 1, month=1)
        else:
            end = start.replace(month=start.month + 1)
    else:
        start = datetime(2000, 1, 1, tzinfo=PARIS)
        end = datetime(2100, 1, 1, tzinfo=PARIS)
    return start.astimezone(ZoneInfo("UTC")), end.astimezone(ZoneInfo("UTC"))
