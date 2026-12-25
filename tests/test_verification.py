import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import assert_type, cast

import pytest
from pydantic import ValidationError
from pytest import MonkeyPatch

from lingomux.errors import ExternalToolError, InvalidInputError, SubtitleParseError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.media.verify import (
    PACKET_FINGERPRINT_TIMEOUT_SECONDS,
    PACKET_TIMING_TOLERANCE_MICROSECONDS,
    STREAM_DURATION_TOLERANCE_SECONDS,
    STREAM_START_TOLERANCE_SECONDS,
    VerificationIssue,
    VerificationReport,
    packet_timing_fingerprints,
    packet_timings_match,
    stream_hashes,
    verify_muxed_media,
)
from lingomux.process import CommandResult
from lingomux.subtitles import SubtitleCue, TimedDocument


def report(path: str, *streams: StreamInfo) -> MediaReport:
    return MediaReport(path=path, format_name="matroska", streams=list(streams))


def test_verification_report_copies_and_freezes_issues() -> None:
    issue_values = [VerificationIssue(code="fixture", message="Fixture issue")]
    result = VerificationReport(
        input_stream_count=1,
        output_stream_count=2,
        issues=issue_values,
    )
    issue_values.clear()

    assert_type(result.issues, Sequence[VerificationIssue])
    assert len(result.issues) == 1
    with pytest.raises(AttributeError):
        cast(list[VerificationIssue], result.issues).clear()
    assert isinstance(json.loads(result.model_dump_json())["issues"], list)


def test_verification_models_reject_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="unexpected"):
        VerificationIssue.model_validate(
            {"code": "fixture", "message": "Fixture issue", "unexpected": True}
        )


def test_verification_strips_balanced_ass_rtl_embeddings(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report("source.mkv", StreamInfo(index=0, kind="video", codec="h264"))
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(
            index=1,
            kind="subtitle",
            codec="ass",
            language="fas",
            title="Persian",
        ),
    )
    use_reports(monkeypatch, source, output)
    expected = TimedDocument(
        language="fa",
        cues=[
            SubtitleCue(
                id="1",
                start_us=100_000,
                end_us=1_500_000,
                text="آزمایش.",
            )
        ],
    )
    actual = TimedDocument(
        language="fa",
        cues=[
            SubtitleCue(
                id="1",
                start_us=100_000,
                end_us=1_500_000,
                text="\u202bآزمایش.\u202c",
            )
        ],
    )

    def fake_read(_path: Path, *, language: str = "und") -> TimedDocument:
        del language
        return expected

    def fake_extract(
        _path: Path,
        _index: int,
        *,
        language: str,
    ) -> TimedDocument:
        del language
        return actual

    monkeypatch.setattr("lingomux.media.verify.read_subtitle", fake_read)
    monkeypatch.setattr("lingomux.media.verify.extract_subtitle_document", fake_extract)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        expected_subtitle=Path("persian.ass"),
    )

    assert result.passed


def test_verification_accepts_legacy_persian_language_code(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report("source.mkv", StreamInfo(index=0, kind="video", codec="h264"))
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(
            index=1,
            kind="subtitle",
            codec="ass",
            language="per",
            title="Persian",
        ),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert result.passed


def use_reports(
    monkeypatch: MonkeyPatch,
    source: MediaReport,
    output: MediaReport,
) -> None:
    def fake_probe(path: Path) -> MediaReport:
        return source if path.name == "source.mkv" else output

    monkeypatch.setattr("lingomux.media.verify.probe_media", fake_probe)


@pytest.fixture(autouse=True)
def stable_packet_timing_fingerprints(monkeypatch: MonkeyPatch) -> None:
    def fake_fingerprints(_path: Path, indexes: tuple[int, ...]) -> list[str]:
        return [f"timing-{position}" for position, _index in enumerate(indexes)]

    monkeypatch.setattr(
        "lingomux.media.verify.packet_timing_fingerprints",
        fake_fingerprints,
    )

    def fake_extract(_path: Path, _index: int, *, language: str) -> TimedDocument:
        return TimedDocument(
            language=language,
            cues=[
                SubtitleCue(
                    id="1",
                    start_us=100_000,
                    end_us=1_500_000,
                    text="\u0622\u0632\u0645\u0627\u06cc\u0634.",
                )
            ],
        )

    monkeypatch.setattr("lingomux.media.verify.extract_subtitle_document", fake_extract)


@pytest.mark.parametrize("decode_seconds", [float("nan"), float("inf"), float("-inf"), -1.0])
def test_verification_rejects_invalid_decode_seconds(decode_seconds: float) -> None:
    with pytest.raises(InvalidInputError, match="finite nonnegative"):
        verify_muxed_media(
            Path("source.mkv"),
            Path("output.mkv"),
            language="fa",
            title="Persian",
            decode_seconds=decode_seconds,
        )


def test_hashing_reports_a_missing_output_stream(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="audio", codec="aac"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
    )
    use_reports(monkeypatch, source, output)

    def fake_hashes(_path: Path, indexes: tuple[int, ...]) -> list[str]:
        return ["hash" for _ in indexes]

    monkeypatch.setattr("lingomux.media.verify.stream_hashes", fake_hashes)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        hash_media=True,
    )

    codes = {issue.code for issue in result.issues}
    assert "stream-count" in codes
    assert "stream-hash-unavailable" in codes
    assert result.media_hashes_checked == 1


def test_verification_rejects_an_extra_output_stream(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(index=2, kind="data", codec="bin_data"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert "stream-count" in {issue.code for issue in result.issues}


def test_verification_requires_the_appended_track_to_match(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="fas", title="Wrong"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert result.subtitle_stream_index is None
    assert "subtitle-metadata" in {issue.code for issue in result.issues}


def test_verification_checks_target_text_without_a_sidecar(monkeypatch: MonkeyPatch) -> None:
    source = report("source.mkv", StreamInfo(index=0, kind="video", codec="h264"))
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=3, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)
    calls: list[tuple[str, int, str]] = []

    def fake_extract(path: Path, index: int, *, language: str) -> TimedDocument:
        calls.append((path.name, index, language))
        return TimedDocument(
            language=language,
            cues=[
                SubtitleCue(
                    id="1",
                    start_us=100_000,
                    end_us=1_500_000,
                    text="\u0622\u0632\u0645\u0627\u06cc\u0634.",
                )
            ],
        )

    monkeypatch.setattr("lingomux.media.verify.extract_subtitle_document", fake_extract)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert result.passed
    assert calls == [("output.mkv", 3, "fa")]


def test_verification_rejects_an_empty_target_text_track(monkeypatch: MonkeyPatch) -> None:
    source = report("source.mkv")
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    def empty_document(_path: Path, _index: int, *, language: str) -> TimedDocument:
        return TimedDocument(language=language)

    monkeypatch.setattr("lingomux.media.verify.extract_subtitle_document", empty_document)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert {issue.code for issue in result.issues} == {"subtitle-content-empty"}


def test_verification_reports_target_text_lint_issues(monkeypatch: MonkeyPatch) -> None:
    source = report("source.mkv")
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="subtitle", codec="subrip", language="eng", title="English"),
    )
    use_reports(monkeypatch, source, output)
    document = TimedDocument(
        language="en",
        cues=[
            SubtitleCue(
                id="1",
                start_us=100_000,
                end_us=200_000,
                text="This subtitle is much too fast to read.",
            )
        ],
    )

    def lint_document_fixture(
        _path: Path,
        _index: int,
        *,
        language: str,
    ) -> TimedDocument:
        del language
        return document

    monkeypatch.setattr(
        "lingomux.media.verify.extract_subtitle_document",
        lint_document_fixture,
    )

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="en",
        title="English",
    )

    codes = {issue.code for issue in result.issues}
    assert "subtitle-content-short-duration" in codes
    assert "subtitle-content-reading-speed" in codes


@pytest.mark.parametrize(
    "failure",
    [
        ExternalToolError("fixture extraction failure"),
        SubtitleParseError("fixture parse failure"),
    ],
)
def test_verification_reports_an_unreadable_target_text_track(
    monkeypatch: MonkeyPatch,
    failure: Exception,
) -> None:
    source = report("source.mkv")
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    def fail_extract(_path: Path, _index: int, *, language: str) -> TimedDocument:
        del language
        raise failure

    monkeypatch.setattr("lingomux.media.verify.extract_subtitle_document", fail_extract)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert {issue.code for issue in result.issues} == {"subtitle-content-unreadable"}


def test_verification_marks_bitmap_target_content_check_unsupported(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report("source.mkv")
    output = report(
        "output.mkv",
        StreamInfo(
            index=0,
            kind="subtitle",
            codec="hdmv_pgs_subtitle",
            language="fas",
            title="Persian",
        ),
    )
    use_reports(monkeypatch, source, output)

    def reject_extract(_path: Path, _index: int, *, language: str) -> TimedDocument:
        del language
        raise AssertionError("Bitmap target must not use text extraction")

    monkeypatch.setattr("lingomux.media.verify.extract_subtitle_document", reject_extract)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert {issue.code for issue in result.issues} == {"subtitle-content-unsupported"}


def test_hashing_uses_the_matching_output_position(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=3, kind="audio", codec="aac"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=4, kind="audio", codec="aac"),
        StreamInfo(index=5, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)
    calls: list[tuple[str, tuple[int, ...]]] = []

    def fake_hashes(path: Path, indexes: tuple[int, ...]) -> list[str]:
        calls.append((path.name, indexes))
        return ["same" for _ in indexes]

    monkeypatch.setattr("lingomux.media.verify.stream_hashes", fake_hashes)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        hash_media=True,
    )

    assert result.passed
    assert calls == [
        ("source.mkv", (0, 3)),
        ("output.mkv", (0, 4)),
    ]


def test_hashing_includes_original_subtitle_and_data_streams(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng", title="English"),
        StreamInfo(index=4, kind="data", codec="bin_data"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="eng", title="English"),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(index=8, kind="data", codec="bin_data"),
    )
    use_reports(monkeypatch, source, output)
    hash_calls: list[tuple[str, tuple[int, ...]]] = []
    timing_calls: list[tuple[str, tuple[int, ...]]] = []

    def fake_hashes(path: Path, indexes: tuple[int, ...]) -> list[str]:
        hash_calls.append((path.name, indexes))
        return [f"payload-{position}" for position, _index in enumerate(indexes)]

    def fake_timing(path: Path, indexes: tuple[int, ...]) -> list[str | None]:
        timing_calls.append((path.name, indexes))
        return [f"timing-{position}" for position, _index in enumerate(indexes)]

    monkeypatch.setattr("lingomux.media.verify.stream_hashes", fake_hashes)
    monkeypatch.setattr("lingomux.media.verify.packet_timing_fingerprints", fake_timing)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        hash_media=True,
    )

    assert result.passed
    assert result.media_hashes_checked == 3
    assert timing_calls == [
        ("source.mkv", (0, 2, 4)),
        ("output.mkv", (0, 1, 8)),
    ]
    assert hash_calls == [
        ("source.mkv", (0, 2, 4)),
        ("output.mkv", (0, 1, 8)),
    ]


def test_hashing_skips_packetless_original_data(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=4, kind="data", codec="bin_data"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(index=8, kind="data", codec="bin_data"),
    )
    use_reports(monkeypatch, source, output)
    hash_calls: list[tuple[str, tuple[int, ...]]] = []

    def fake_hashes(path: Path, indexes: tuple[int, ...]) -> list[str]:
        hash_calls.append((path.name, indexes))
        return ["video-payload" for _index in indexes]

    def fake_timing(path: Path, indexes: tuple[int, ...]) -> list[str | None]:
        if path.name == "source.mkv":
            assert indexes == (0, 4)
            return ["video-timing", None]
        assert indexes == (0,)
        return ["video-timing"]

    monkeypatch.setattr("lingomux.media.verify.stream_hashes", fake_hashes)
    monkeypatch.setattr("lingomux.media.verify.packet_timing_fingerprints", fake_timing)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        hash_media=True,
    )

    assert result.passed
    assert result.media_hashes_checked == 1
    assert hash_calls == [
        ("source.mkv", (0,)),
        ("output.mkv", (0,)),
    ]


def test_hashing_reports_original_subtitle_packets_missing_from_output(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng", title="English"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="eng", title="English"),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    def fake_timing(path: Path, indexes: tuple[int, ...]) -> list[str | None]:
        if path.name == "source.mkv":
            assert indexes == (2,)
            return ["source-timing"]
        assert indexes == (1,)
        return [None]

    def reject_hashing(_path: Path, _indexes: tuple[int, ...]) -> list[str]:
        raise AssertionError("Packetless output must not be hashed")

    monkeypatch.setattr("lingomux.media.verify.packet_timing_fingerprints", fake_timing)
    monkeypatch.setattr("lingomux.media.verify.stream_hashes", reject_hashing)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        hash_media=True,
    )

    assert {issue.code for issue in result.issues} == {"stream-hash-unavailable"}
    assert result.media_hashes_checked == 0


def test_verification_rejects_shifted_streams_with_matching_hashes(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report(
        "source.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            start_seconds=0.0,
            duration_seconds=10.0,
        ),
    )
    output = report(
        "output.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            start_seconds=5.0,
            duration_seconds=11.0,
        ),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    def matching_hashes(_path: Path, indexes: tuple[int, ...]) -> list[str]:
        return ["same-payload" for _ in indexes]

    monkeypatch.setattr(
        "lingomux.media.verify.stream_hashes",
        matching_hashes,
    )

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        hash_media=True,
    )

    timing_issue = next(issue for issue in result.issues if issue.code == "stream-timing")
    assert "start time" in timing_issue.message
    assert "duration" in timing_issue.message
    assert "stream-hash" not in {issue.code for issue in result.issues}
    assert result.media_hashes_checked == 1


def test_verification_rejects_changed_packet_timing_with_matching_hashes(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    def matching_hashes(_path: Path, indexes: tuple[int, ...]) -> list[str]:
        return ["same-payload" for _ in indexes]

    monkeypatch.setattr("lingomux.media.verify.stream_hashes", matching_hashes)

    def timing_by_path(path: Path, indexes: tuple[int, ...]) -> list[str]:
        value = "original-timing" if path.name == "source.mkv" else "retimed"
        return [value for _ in indexes]

    monkeypatch.setattr(
        "lingomux.media.verify.packet_timing_fingerprints",
        timing_by_path,
    )

    def different_packet_timings(
        _source: Path,
        _source_stream_index: int,
        _output: Path,
        _output_stream_index: int,
        *,
        tolerance_microseconds: int = PACKET_TIMING_TOLERANCE_MICROSECONDS,
    ) -> bool:
        del tolerance_microseconds
        return False

    monkeypatch.setattr(
        "lingomux.media.verify.packet_timings_match",
        different_packet_timings,
    )

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        hash_media=True,
    )

    codes = {issue.code for issue in result.issues}
    assert "packet-timing" in codes
    assert "stream-hash" not in codes


def test_verification_accepts_stream_timing_within_tolerance(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report(
        "source.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            start_seconds=0.0,
            duration_seconds=10.0,
        ),
    )
    output = report(
        "output.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            start_seconds=STREAM_START_TOLERANCE_SECONDS * 0.9,
            duration_seconds=10.0 + STREAM_DURATION_TOLERANCE_SECONDS * 0.9,
        ),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert result.passed


def test_verification_accepts_exact_timing_tolerance(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report(
        "source.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            start_seconds=0.1,
            duration_seconds=10.1,
        ),
    )
    output = report(
        "output.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            start_seconds=0.15,
            duration_seconds=10.15,
        ),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert result.passed


def test_verification_reports_video_and_audio_codec_parameter_changes(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report(
        "source.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            profile="High",
            width=1920,
            height=1080,
            pixel_format="yuv420p",
        ),
        StreamInfo(
            index=1,
            kind="audio",
            codec="aac",
            profile="LC",
            sample_rate=48_000,
            channels=2,
            channel_layout="stereo",
        ),
    )
    output = report(
        "output.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            profile="Main",
            width=1280,
            height=720,
            pixel_format="yuv444p",
        ),
        StreamInfo(
            index=1,
            kind="audio",
            codec="aac",
            profile="HE-AAC",
            sample_rate=44_100,
            channels=1,
            channel_layout="mono",
        ),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    parameter_issues = [issue for issue in result.issues if issue.code == "stream-codec-parameters"]
    assert len(parameter_issues) == 2
    assert "width" in parameter_issues[0].message
    assert "pixel format" in parameter_issues[0].message
    assert "sample rate" in parameter_issues[1].message
    assert "channel layout" in parameter_issues[1].message


def test_verification_ignores_unknown_codec_parameter_values(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report(
        "source.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            profile="High",
            width=1920,
            height=1080,
            pixel_format="yuv420p",
        ),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264", profile="high"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert result.passed


def test_verification_reports_subtitle_and_data_profile_changes(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report(
        "source.mkv",
        StreamInfo(
            index=2,
            kind="subtitle",
            codec="subrip",
            profile="text",
            language="eng",
            title="English",
        ),
        StreamInfo(index=4, kind="data", codec="bin_data", profile="binary"),
    )
    output = report(
        "output.mkv",
        StreamInfo(
            index=1,
            kind="subtitle",
            codec="subrip",
            profile="styled",
            language="eng",
            title="English",
        ),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(index=8, kind="data", codec="bin_data", profile="metadata"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    parameter_issues = [issue for issue in result.issues if issue.code == "stream-codec-parameters"]
    assert [issue.message.split(":", maxsplit=1)[0] for issue in parameter_issues] == [
        "Codec parameters changed for input stream 2",
        "Codec parameters changed for input stream 4",
    ]


def test_verification_maps_streams_around_an_attachment(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="audio", codec="aac"),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng", title="English"),
        StreamInfo(
            index=3,
            kind="attachment",
            codec="ttf",
            title="font.ttf",
            extradata_hash="SHA256:attachment",
        ),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="audio", codec="aac"),
        StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng", title="English"),
        StreamInfo(index=3, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(
            index=4,
            kind="attachment",
            codec="ttf",
            title="font.ttf",
            extradata_hash="sha256:ATTACHMENT",
        ),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert result.passed
    assert result.subtitle_stream_index == 3


def test_verification_rejects_a_changed_attachment_payload(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(
            index=1,
            kind="attachment",
            codec="ttf",
            extradata_hash="SHA256:original",
        ),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(
            index=2,
            kind="attachment",
            codec="ttf",
            extradata_hash="SHA256:replacement",
        ),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert "attachment-hash" in {issue.code for issue in result.issues}


def test_verification_rejects_an_attachment_without_hashes(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="attachment", codec="ttf"),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
        StreamInfo(index=2, kind="attachment", codec="ttf"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert "attachment-hash-unavailable" in {issue.code for issue in result.issues}


@pytest.mark.parametrize(
    ("default", "forced"),
    [(False, False), (True, False), (False, True), (True, True)],
)
def test_verification_checks_new_subtitle_dispositions(
    monkeypatch: MonkeyPatch,
    default: bool,
    forced: bool,
) -> None:
    source = report("source.mkv", StreamInfo(index=0, kind="video", codec="h264"))
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(
            index=1,
            kind="subtitle",
            codec="subrip",
            language="fas",
            title="Persian",
            disposition={"default": int(default), "forced": int(forced)},
        ),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
        default=default,
        forced=forced,
    )

    assert result.passed
    assert result.subtitle_is_default is default
    assert result.subtitle_is_forced is forced


def test_verification_matches_qualified_language_case(monkeypatch: MonkeyPatch) -> None:
    source = report("source.mkv", StreamInfo(index=0, kind="video", codec="h264"))
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(
            index=1,
            kind="subtitle",
            codec="subrip",
            language="zh-hant",
            title="Traditional Chinese",
        ),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="zh-Hant",
        title="Traditional Chinese",
    )

    assert result.passed


def test_verification_uses_mp4_language_metadata(monkeypatch: MonkeyPatch) -> None:
    source = report("source.mkv", StreamInfo(index=0, kind="video", codec="h264"))
    output = MediaReport(
        path="output.mp4",
        format_name="mov,mp4,m4a,3gp,3g2,mj2",
        streams=[
            StreamInfo(index=0, kind="video", codec="h264"),
            StreamInfo(
                index=1,
                kind="subtitle",
                codec="mov_text",
                language="fas",
                title="Persian Iran",
            ),
        ],
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mp4"),
        language="fa-IR",
        title="Persian Iran",
    )

    assert result.passed


def test_verification_rejects_wrong_new_subtitle_disposition(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report("source.mkv", StreamInfo(index=0, kind="video", codec="h264"))
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(
            index=1,
            kind="subtitle",
            codec="subrip",
            language="fas",
            title="Persian",
            disposition={"forced": 1},
        ),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert not result.passed
    assert "subtitle-disposition" in {issue.code for issue in result.issues}


def test_verification_checks_every_original_disposition(monkeypatch: MonkeyPatch) -> None:
    source = report(
        "source.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            disposition={"default": 1, "hearing_impaired": 1},
        ),
    )
    output = report(
        "output.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            disposition={"default": 1, "hearing_impaired": 0},
        ),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    issue = next(issue for issue in result.issues if issue.code == "stream-disposition")
    assert "hearing_impaired" in issue.message


def test_verification_treats_an_omitted_zero_disposition_as_unchanged(
    monkeypatch: MonkeyPatch,
) -> None:
    source = report(
        "source.mkv",
        StreamInfo(
            index=0,
            kind="video",
            codec="h264",
            disposition={"default": 0, "commentary": 0},
        ),
    )
    output = report(
        "output.mkv",
        StreamInfo(index=0, kind="video", codec="h264", disposition={"default": 0}),
        StreamInfo(index=1, kind="subtitle", codec="subrip", language="fas", title="Persian"),
    )
    use_reports(monkeypatch, source, output)

    result = verify_muxed_media(
        Path("source.mkv"),
        Path("output.mkv"),
        language="fa",
        title="Persian",
    )

    assert result.passed


def test_stream_hashes_parses_one_hash_per_mapped_stream(monkeypatch: MonkeyPatch) -> None:
    video_hash = "a" * 64
    audio_hash = "b" * 64

    def fake_run(_args: Sequence[str | Path]) -> CommandResult:
        return CommandResult(
            args=("ffmpeg",),
            stdout=f"0,v,SHA256={video_hash}\n1,a,SHA256={audio_hash}\n",
            stderr="",
        )

    monkeypatch.setattr(
        "lingomux.media.verify.run_command",
        fake_run,
    )

    assert stream_hashes(Path("source.mkv"), (0, 3)) == [video_hash, audio_hash]


def test_stream_hashes_parses_version_two_output(monkeypatch: MonkeyPatch) -> None:
    video_hash = "a" * 64
    audio_hash = "b" * 64

    def fake_run(_args: Sequence[str | Path]) -> CommandResult:
        return CommandResult(
            args=("ffmpeg",),
            stdout=(
                "#format: stream checksums\n"
                "#version: 2\n"
                "#hash: sha256\n"
                "#media_type 0: video\n"
                "#media_type 1: audio\n"
                "#stream#, size, hash\n"
                f"0, 844, {video_hash}\n"
                f"1, 516, {audio_hash}\n"
            ),
            stderr="",
        )

    monkeypatch.setattr("lingomux.media.verify.run_command", fake_run)

    assert stream_hashes(Path("source.mkv"), (0, 3)) == [video_hash, audio_hash]


def test_stream_hashes_rejects_incomplete_output(monkeypatch: MonkeyPatch) -> None:
    def fake_run(_args: Sequence[str | Path]) -> CommandResult:
        return CommandResult(args=("ffmpeg",), stdout="", stderr="")

    monkeypatch.setattr(
        "lingomux.media.verify.run_command",
        fake_run,
    )

    with pytest.raises(ExternalToolError, match="0 hashes for 2 mapped streams"):
        stream_hashes(Path("source.mkv"), (0, 1))


def test_stream_hashes_rejects_malformed_output(monkeypatch: MonkeyPatch) -> None:
    def fake_run(_args: Sequence[str | Path]) -> CommandResult:
        return CommandResult(args=("ffmpeg",), stdout="warning=not-a-hash\n", stderr="")

    monkeypatch.setattr("lingomux.media.verify.run_command", fake_run)

    with pytest.raises(ExternalToolError, match="malformed stream hash"):
        stream_hashes(Path("source.mkv"), (0,))


def test_packet_timing_fingerprints_normalize_uniform_offsets(
    monkeypatch: MonkeyPatch,
) -> None:
    outputs = {
        "source.mkv": (
            b"stream_index=0|pts_time=0.000000|dts_time=-0.040000|duration_time=0.040000\n"
            b"stream_index=0|pts_time=0.040000|dts_time=0.000000|duration_time=0.040000\n"
        ),
        "output.mkv": (
            b"stream_index=4|pts_time=0.023000|dts_time=-0.017000|duration_time=0.040000\n"
            b"stream_index=4|pts_time=0.063000|dts_time=0.023000|duration_time=0.040000\n"
        ),
    }

    def fake_stream(
        args: Sequence[str | Path],
        consume: Callable[[bytes], None],
        *,
        timeout: float | None = None,
    ) -> None:
        assert timeout == PACKET_FINGERPRINT_TIMEOUT_SECONDS
        content = outputs[Path(args[-1]).name]
        consume(content[:17])
        consume(content[17:])

    monkeypatch.setattr(
        "lingomux.media.verify.run_command_streaming_stdout",
        fake_stream,
    )

    source = packet_timing_fingerprints(Path("source.mkv"), (0,))
    output = packet_timing_fingerprints(Path("output.mkv"), (4,))

    assert source == output


def test_packet_timing_fingerprints_include_packet_duration(
    monkeypatch: MonkeyPatch,
) -> None:
    current_output = b""

    def fake_stream(
        _args: Sequence[str | Path],
        consume: Callable[[bytes], None],
        *,
        timeout: float | None = None,
    ) -> None:
        assert timeout == PACKET_FINGERPRINT_TIMEOUT_SECONDS
        consume(current_output)

    monkeypatch.setattr(
        "lingomux.media.verify.run_command_streaming_stdout",
        fake_stream,
    )
    prefix = b"stream_index=0|pts_time=0.000000|dts_time=0.000000|duration_time="
    current_output = prefix + b"0.040000\n"
    original = packet_timing_fingerprints(Path("source.mkv"), (0,))
    current_output = prefix + b"0.050000\n"
    changed = packet_timing_fingerprints(Path("source.mkv"), (0,))

    assert original != changed


def test_packet_timing_fingerprints_ignore_packet_side_data(
    monkeypatch: MonkeyPatch,
) -> None:
    def fake_stream(
        _args: Sequence[str | Path],
        consume: Callable[[bytes], None],
        *,
        timeout: float | None = None,
    ) -> None:
        assert timeout == PACKET_FINGERPRINT_TIMEOUT_SECONDS
        consume(
            b"stream_index=1|pts_time=-0.021000|dts_time=-0.021000|"
            b"duration_time=0.021000|side_datum/skip_samples:side_data_type="
            b"Skip Samples|side_datum/skip_samples:skip_samples=1024\n"
        )

    monkeypatch.setattr(
        "lingomux.media.verify.run_command_streaming_stdout",
        fake_stream,
    )

    assert packet_timing_fingerprints(Path("source.mkv"), (1,))[0] is not None


def test_packet_timings_match_accepts_container_quantization(
    monkeypatch: MonkeyPatch,
) -> None:
    outputs = {
        "source.mkv": (
            b"stream_index=1|pts_time=0.009000|dts_time=0.009000|duration_time=0.021000\n"
            b"stream_index=1|pts_time=0.403209|dts_time=0.403209|duration_time=0.021000\n"
        ),
        "output.mkv": (
            b"stream_index=4|pts_time=0.050000|dts_time=0.050000|duration_time=0.022000\n"
            b"stream_index=4|pts_time=0.444198|dts_time=0.444198|duration_time=0.021000\n"
        ),
    }

    def fake_stream(
        args: Sequence[str | Path],
        consume: Callable[[bytes], None],
        *,
        timeout: float | None = None,
    ) -> None:
        assert timeout == PACKET_FINGERPRINT_TIMEOUT_SECONDS
        consume(outputs[Path(args[-1]).name])

    monkeypatch.setattr(
        "lingomux.media.verify.run_command_streaming_stdout",
        fake_stream,
    )

    assert packet_timings_match(
        Path("source.mkv"),
        1,
        Path("output.mkv"),
        4,
    )


def test_packet_timings_match_rejects_larger_change(
    monkeypatch: MonkeyPatch,
) -> None:
    delta = PACKET_TIMING_TOLERANCE_MICROSECONDS + 1
    outputs = {
        "source.mkv": (
            b"stream_index=1|pts_time=0.000000|dts_time=0.000000|duration_time=0.021000\n"
            b"stream_index=1|pts_time=1.000000|dts_time=1.000000|duration_time=0.021000\n"
        ),
        "output.mkv": (
            b"stream_index=4|pts_time=0.000000|dts_time=0.000000|duration_time=0.021000\n"
            + (
                "stream_index=4|"
                f"pts_time={1 + delta / 1_000_000:.6f}|"
                f"dts_time={1 + delta / 1_000_000:.6f}|"
                "duration_time=0.021000\n"
            ).encode("ascii")
        ),
    }

    def fake_stream(
        args: Sequence[str | Path],
        consume: Callable[[bytes], None],
        *,
        timeout: float | None = None,
    ) -> None:
        assert timeout == PACKET_FINGERPRINT_TIMEOUT_SECONDS
        consume(outputs[Path(args[-1]).name])

    monkeypatch.setattr(
        "lingomux.media.verify.run_command_streaming_stdout",
        fake_stream,
    )

    assert not packet_timings_match(
        Path("source.mkv"),
        1,
        Path("output.mkv"),
        4,
    )


def test_packet_timing_fingerprints_report_missing_stream(
    monkeypatch: MonkeyPatch,
) -> None:
    def fake_stream(
        _args: Sequence[str | Path],
        _consume: object,
        *,
        timeout: float | None = None,
    ) -> None:
        assert timeout == PACKET_FINGERPRINT_TIMEOUT_SECONDS

    monkeypatch.setattr(
        "lingomux.media.verify.run_command_streaming_stdout",
        fake_stream,
    )

    assert packet_timing_fingerprints(Path("source.mkv"), (2,)) == [None]


def test_packet_timing_fingerprints_bound_line_buffer(monkeypatch: MonkeyPatch) -> None:
    def fake_stream(
        _args: Sequence[str | Path],
        consume: Callable[[bytes], None],
        *,
        timeout: float | None = None,
    ) -> None:
        assert timeout == PACKET_FINGERPRINT_TIMEOUT_SECONDS
        consume(b"x" * 4_097)

    monkeypatch.setattr(
        "lingomux.media.verify.run_command_streaming_stdout",
        fake_stream,
    )

    with pytest.raises(ExternalToolError, match="oversized packet timing line"):
        packet_timing_fingerprints(Path("source.mkv"), (0,))
