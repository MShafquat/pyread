import pytest

from pyread.core.timer import ReadingTimer


def test_timer_expiry_signals_callback():
    notified = []
    timer = ReadingTimer(60, lambda: notified.append(True))
    assert not timer.expired.is_set()
    timer._expire()
    assert timer.expired.is_set()
    assert notified == [True]


def test_timer_requires_positive_duration():
    with pytest.raises(ValueError):
        ReadingTimer(0)
