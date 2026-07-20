import pytest

from lingomux.errors import sanitize_external_text


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("\x1b[31mfailed\x1b[0m", "failed"),
        ("\x1b]0;forged title\x07ordinary", "ordinary"),
        ("first\rforged", "first forged"),
        ("bad\ud800text", "bad\ufffdtext"),
        (b"bad\xfftext", "bad\ufffdtext"),
        (
            "\u062e\u0637\u0627\u06cc \u0622\u0632\u0645\u0648\u0646",
            "\u062e\u0637\u0627\u06cc \u0622\u0632\u0645\u0648\u0646",
        ),
    ],
)
def test_sanitize_external_text(value: str | bytes, expected: str) -> None:
    assert sanitize_external_text(value) == expected


def test_sanitize_external_text_bounds_the_result() -> None:
    result = sanitize_external_text("x" * 100, limit=24)

    assert len(result) == 24
    assert result.endswith("... [truncated]")
