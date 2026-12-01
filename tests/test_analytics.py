"""Peak arrival windows, from confirmed entry times. No database."""

from datetime import datetime, timedelta, timezone

from headcounter.cameras_api import arrival_series, empty_arrivals

UTC = timezone.utc
# 12:45 UTC is 18:15 in India. Windows are 15 minutes, aligned to the clock.
T = datetime(2026, 12, 1, 12, 45, tzinfo=UTC)


def test_the_busiest_window_is_the_peak_and_a_tie_keeps_the_earlier_one():
    later = T + timedelta(minutes=45)  # 19:00 IST
    series = arrival_series([(T, 42), (T + timedelta(minutes=30), 5), (later, 42)])
    assert series["bucket_minutes"] == 15
    assert [b["entries"] for b in series["buckets"]] == [42, 0, 5, 42]
    assert series["entries"] == 89
    assert series["peak"]["entries"] == 42
    assert series["peak"]["start"] == T.isoformat()
    assert series["peak"]["end"] == (T + timedelta(minutes=15)).isoformat()


def test_entries_inside_one_window_add_up_and_a_quiet_event_has_no_peak():
    inside = [
        (T + timedelta(minutes=1), 1),
        (T + timedelta(minutes=14, seconds=59), 1),
        (T + timedelta(minutes=15), 1),
    ]
    series = arrival_series(inside)
    assert [b["entries"] for b in series["buckets"]] == [2, 1]
    assert series["peak"]["entries"] == 2
    assert series["peak"]["start"] == T.isoformat()
    assert arrival_series([]) == {"bucket_minutes": 15, "buckets": [], "peak": None, "entries": 0}
    assert empty_arrivals()["has_exit_camera"] is False
    assert empty_arrivals()["exits"] == 0 and empty_arrivals()["unique_guests"] == 0
