import pytest

from lingomux.alignment.activity import activity_profile
from lingomux.errors import InvalidInputError


def test_activity_profile_reports_duration_and_ratio() -> None:
    profile = activity_profile((False, True, True, False), window_us=250_000, source="audio")

    assert profile.duration_us == 1_000_000
    assert profile.active_ratio == 0.5


def test_activity_profile_rejects_empty_samples() -> None:
    with pytest.raises(InvalidInputError, match="Cannot build activity profile"):
        activity_profile((), source="audio")
