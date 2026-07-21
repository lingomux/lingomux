import pytest

from lingomux.errors import ExternalToolError
from lingomux.ocr import parse_bitmap_packet_timing


def test_bitmap_packet_timing_uses_duration_and_next_start() -> None:
    timings = parse_bitmap_packet_timing(
        {
            "packets": [
                {"pts_time": "1.250000", "duration_time": "0.750000"},
                {"pts_time": "3.000000"},
                {"pts_time": "5.500000"},
            ]
        },
        fallback_duration_us=1_000_000,
    )

    assert [(item.start_us, item.end_us) for item in timings] == [
        (1_250_000, 2_000_000),
        (3_000_000, 5_500_000),
        (5_500_000, 6_500_000),
    ]


def test_bitmap_packet_timing_rejects_unordered_packets() -> None:
    with pytest.raises(ExternalToolError, match="not ordered"):
        parse_bitmap_packet_timing({"packets": [{"pts_time": "2.0"}, {"pts_time": "1.0"}]})
