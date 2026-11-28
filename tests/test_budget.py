import pytest
from pyread.core.budget import target_words


def test_fifteen_minutes_nonfiction():
    assert target_words(15) == 3570


def test_fifteen_minutes_fiction():
    assert target_words(15, "fiction") == 3900


def test_zero_minutes():
    assert target_words(0) == 0


def test_negative_minutes_raises():
    with pytest.raises(ValueError):
        target_words(-5)