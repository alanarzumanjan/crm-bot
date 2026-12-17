from datetime import date, datetime, timezone

from crm_bot import keyboards as kb


def test_callback_data_fits_telegram_limit():
    ts = kb.to_ts(datetime(2099, 12, 31, 23, 30, tzinfo=timezone.utc))
    for data in [
        kb.Day(svc=999999, day="20991231"),
        kb.Slot(svc=999999, ts=ts),
        kb.Confirm(svc=999999, ts=ts),
        kb.Delete(confirm=True),
    ]:
        assert len(data.pack().encode()) <= 64


def test_timestamp_round_trip():
    moment = datetime(2027, 1, 11, 8, 30, tzinfo=timezone.utc)
    assert kb.from_ts(kb.to_ts(moment)) == moment


def test_day_key_round_trip():
    assert kb.parse_day(kb.day_key(date(2027, 1, 11))) == date(2027, 1, 11)
