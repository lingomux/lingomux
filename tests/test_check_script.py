from __future__ import annotations

from subprocess import CalledProcessError
from unittest.mock import call, patch

import pytest

from scripts.run_checks import FULL_TESTS, STATIC_CHECKS, UNIT_TESTS, main, run_checks


def test_check_runner_uses_full_tests_by_default() -> None:
    with patch("scripts.run_checks.run_checks") as mocked:
        main([])

    mocked.assert_called_once_with([*STATIC_CHECKS, FULL_TESTS])


def test_check_runner_can_select_unit_tests() -> None:
    with patch("scripts.run_checks.run_checks") as mocked:
        main(["--tests", "unit"])

    mocked.assert_called_once_with([*STATIC_CHECKS, UNIT_TESTS])


def test_check_runner_can_skip_tests() -> None:
    with patch("scripts.run_checks.run_checks") as mocked:
        main(["--tests", "none"])

    mocked.assert_called_once_with(list(STATIC_CHECKS))


def test_check_runner_stops_after_a_failure() -> None:
    checks = STATIC_CHECKS[:2]
    with patch("scripts.run_checks.subprocess.run") as mocked:
        mocked.side_effect = [None, CalledProcessError(1, checks[1].command)]

        with pytest.raises(CalledProcessError):
            run_checks(checks)

    assert mocked.call_args_list == [
        call(checks[0].command, check=True),
        call(checks[1].command, check=True),
    ]
