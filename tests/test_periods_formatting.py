from datetime import datetime
from zoneinfo import ZoneInfo

from services.periods import period_key, period_bounds
from utils.formatting import format_duration
from services.ranking import session_overlap


def test_format_duration():
    assert format_duration(451338) == "125h 22min 18s"


def test_period_keys():
    now = datetime(2026, 7, 14, 12, tzinfo=ZoneInfo("Europe/Paris"))
    assert period_key("day", now) == "2026-07-14"
    assert period_key("week", now) == "2026-07-13"
    assert period_key("month", now) == "2026-07"


def test_period_bounds_dst_safe():
    now = datetime(2026, 3, 29, 12, tzinfo=ZoneInfo("Europe/Paris"))
    start, end = period_bounds("day", now)
    assert int((end - start).total_seconds()) in (23 * 3600, 24 * 3600, 25 * 3600)


def test_session_overlap():
    paris = ZoneInfo("Europe/Paris")
    start = datetime(2026, 1, 1, 10, tzinfo=paris)
    end = datetime(2026, 1, 1, 12, tzinfo=paris)
    bound_start = datetime(2026, 1, 1, 11, tzinfo=paris)
    bound_end = datetime(2026, 1, 1, 13, tzinfo=paris)
    assert session_overlap(start, end, bound_start, bound_end) == 3600
