from dataclasses import FrozenInstanceError

import pytest

from dobar_quant.data import DataError, VersionedCalendar, inspect_bars, synthetic_bars, synthetic_calendar, validate_bar


def test_synthetic_prefix_is_stable_and_has_explicit_provenance():
    short = synthetic_bars(count=101)
    assert short == synthetic_bars(count=180)[:101]
    assert short != synthetic_bars(count=101, seed=8)
    assert all(bar['source'] == bar['feed'] == 'SYNTHETIC' for bar in short)
    assert inspect_bars(short, calendar=synthetic_calendar()).state == 'READY'


def test_bar_is_unavailable_until_published_and_received():
    bar = synthetic_bars(count=1)[0]
    with pytest.raises(DataError, match='BAR_NOT_AVAILABLE'):
        validate_bar(bar, now=bar['end'])
    validate_bar(bar, now=bar['available_at'])
    bar['received_at'] = '2026-11-23T14:35:03Z'
    with pytest.raises(DataError, match='BAR_NOT_AVAILABLE'):
        validate_bar(bar, now=bar['available_at'])


@pytest.mark.parametrize('change,code', [
    ({'complete': False}, 'INCOMPLETE_BAR'), ({'volume': 0}, 'INVALID_VOLUME'),
    ({'volume': True}, 'INVALID_VOLUME'), ({'high': '1'}, 'INVALID_OHLC'),
    ({'close': 'NaN'}, 'INVALID_NUMBER'), ({'close': 100.0}, 'INVALID_NUMBER'),
    ({'start': '2026-11-23T14:30:00'}, 'INVALID_TIME'),
    ({'end': '2026-11-23T14:36:00Z'}, 'INVALID_INTERVAL'),
])
def test_invalid_ohlcv_is_explicit(change, code):
    bar = {**synthetic_bars(count=1)[0], **change}
    with pytest.raises(DataError, match=code):
        validate_bar(bar)


def test_missing_provenance_only_permitted_on_explicit_trusted_fixture_path():
    bar = synthetic_bars(count=1)[0]
    del bar['source']
    with pytest.raises(DataError, match='MISSING_PROVENANCE'):
        validate_bar(bar)
    validate_bar(bar, require_provenance=False)


def test_duplicate_missing_and_regressed_bars_do_not_manufacture_data():
    bars = synthetic_bars(count=110)
    assert inspect_bars([bars[0], bars[0]]).reasons == ('DUPLICATE_BAR',)
    assert inspect_bars([bars[0], bars[2]], calendar=synthetic_calendar()).reasons == ('MISSING_BARS',)
    assert inspect_bars([bars[1], bars[0]]).reasons == ('TIMESTAMP_REGRESSION',)
    assert inspect_bars(bars[:99]).state == 'WARMUP'


def test_holiday_early_close_and_unknown_calendar_are_distinct():
    calendar = synthetic_calendar()
    assert calendar.session_at('2026-11-26T16:00:00Z')['state'] == 'CLOSED'
    assert calendar.session_at('2026-11-27T17:59:59Z')['state'] == 'OPEN'
    assert calendar.session_at('2026-11-27T18:00:00Z')['state'] == 'CLOSED'
    assert calendar.session_at('2027-01-01T16:00:00Z')['state'] == 'UNKNOWN'
    assert calendar.next_settlement('2026-11-25T16:00:00Z') == '2026-11-27T14:30:00Z'
    assert calendar.authoritative is False
    with pytest.raises(FrozenInstanceError):
        calendar.authoritative = True


def test_explicit_dst_sessions_do_not_depend_on_machine_timezone():
    rows = [{'session_id': 'before', 'open': '2026-03-06T09:30:00-05:00',
             'close': '2026-03-06T16:00:00-05:00', 'settlement_at': '2026-03-09T09:30:00-04:00'},
            {'session_id': 'after', 'open': '2026-03-09T09:30:00-04:00',
             'close': '2026-03-09T16:00:00-04:00', 'settlement_at': '2026-03-10T09:30:00-04:00'}]
    calendar = VersionedCalendar(rows, version='injected-dst-v1', source='INJECTED_TEST',
                                 coverage_start='2026-03-06T00:00:00Z', coverage_end='2026-03-10T00:00:00Z')
    assert calendar.session_at('2026-03-06T14:00:00Z')['state'] == 'CLOSED'
    assert calendar.session_at('2026-03-09T14:00:00Z')['state'] == 'OPEN'
    assert calendar.next_settlement('2026-03-06T15:00:00Z') == '2026-03-09T13:30:00Z'
    assert calendar.snapshot_hash == VersionedCalendar.from_dict(calendar.to_dict()).snapshot_hash


def test_unknown_settlement_and_exhausted_schedule_fail():
    cal = VersionedCalendar([{'session_id': 's', 'open': '2026-11-23T14:30:00Z',
                               'close': '2026-11-23T21:00:00Z'}], version='fixture', source='TEST',
                            coverage_start='2026-11-23T00:00:00Z', coverage_end='2026-11-24T00:00:00Z')
    with pytest.raises(DataError, match='SETTLEMENT_UNKNOWN'):
        cal.next_settlement('2026-11-23T15:00:00Z')
    with pytest.raises(DataError, match='CALENDAR_EXHAUSTED'):
        synthetic_bars(count=79, calendar=cal)
