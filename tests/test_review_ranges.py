import pytest

from lingomux.errors import InvalidInputError
from lingomux.review import parse_byte_range


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, (0, 99)),
        ("bytes=10-19", (10, 19)),
        ("bytes=90-", (90, 99)),
        ("bytes=-10", (90, 99)),
        ("bytes=90-200", (90, 99)),
    ],
)
def test_parse_byte_range(header: str | None, expected: tuple[int, int]) -> None:
    parsed = parse_byte_range(header, size=100)

    assert (parsed.start, parsed.end) == expected
    assert parsed.length == expected[1] - expected[0] + 1


def test_parse_byte_range_rejects_multiple_ranges() -> None:
    with pytest.raises(InvalidInputError, match="one"):
        parse_byte_range("bytes=0-1,3-4", size=100)
