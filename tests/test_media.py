import json
from pathlib import Path
from typing import Any, cast

import pytest
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.media.extract import extract_subtitle
from lingomux.media.ffprobe import FFPROBE_TIMEOUT_SECONDS, parse_probe_document, probe_media
from lingomux.media.models import ChapterInfo, MediaReport, StreamInfo
from lingomux.media.mux import mux_subtitle, validate_subtitle_title
from lingomux.media.verify import VerificationReport
from lingomux.paths import promote_outputs
from lingomux.process import CommandResult
from lingomux.subtitles import SubtitleCue, TimedDocument


def test_parse_probe_document() -> None:
    fixture = Path(__file__).parent / "fixtures" / "ffprobe.json"
    payload = cast(dict[str, Any], json.loads(fixture.read_text(encoding="utf-8")))

    report = parse_probe_document(Path("sample.mkv"), payload)

    assert report.format_name == "matroska,webm"
    assert report.duration_seconds == 30.0
    assert report.size_bytes == 1_000_000
    assert len(report.streams) == 3
    assert report.streams[0].frame_rate == "24000/1001"
    assert report.streams[0].is_default
    assert report.streams[2].language == "fas"
    assert report.chapters[0].title == "Opening"


def test_streams_of_type() -> None:
    fixture = Path(__file__).parent / "fixtures" / "ffprobe.json"
    payload = cast(dict[str, Any], json.loads(fixture.read_text(encoding="utf-8")))

    report = parse_probe_document(Path("sample.mkv"), payload)

    assert [stream.index for stream in report.streams_of_type("subtitle")] == [2]


def test_media_report_collections_are_immutable_and_serialize_as_json() -> None:
    report = MediaReport(
        path="sample.mkv",
        format_name="matroska",
        streams=[
            StreamInfo(
                index=1,
                kind="audio",
                codec="aac",
                disposition={"default": 1},
                tags={"language": "eng"},
            )
        ],
        chapters=[ChapterInfo(id=1, start_seconds=0, end_seconds=10, title="Opening")],
        tags={"title": "Sample"},
    )

    with pytest.raises(AttributeError):
        cast(list[StreamInfo], report.streams).append(
            StreamInfo(index=2, kind="audio", codec="aac")
        )
    with pytest.raises(AttributeError):
        cast(list[ChapterInfo], report.chapters).clear()
    with pytest.raises(TypeError):
        cast(dict[str, str], report.tags)["title"] = "Changed"
    with pytest.raises(TypeError):
        cast(dict[str, int], report.streams[0].disposition)["default"] = 0
    with pytest.raises(TypeError):
        cast(dict[str, str], report.streams[0].tags)["language"] = "fra"

    assert report.model_dump(mode="json") == {
        "path": "sample.mkv",
        "format_name": "matroska",
        "format_long_name": None,
        "duration_seconds": None,
        "size_bytes": None,
        "bit_rate": None,
        "streams": [
            {
                "index": 1,
                "kind": "audio",
                "codec": "aac",
                "codec_long_name": None,
                "profile": None,
                "language": "und",
                "title": None,
                "start_seconds": None,
                "duration_seconds": None,
                "bit_rate": None,
                "width": None,
                "height": None,
                "pixel_format": None,
                "sample_rate": None,
                "channels": None,
                "channel_layout": None,
                "frame_rate": None,
                "extradata_hash": None,
                "disposition": {"default": 1},
                "tags": {"language": "eng"},
            }
        ],
        "chapters": [
            {
                "id": 1,
                "start_seconds": 0.0,
                "end_seconds": 10.0,
                "title": "Opening",
            }
        ],
        "tags": {"title": "Sample"},
    }
    schema = MediaReport.model_json_schema()["properties"]
    assert schema["streams"]["type"] == "array"
    assert schema["chapters"]["type"] == "array"
    assert schema["tags"]["type"] == "object"
    assert report.model_copy(deep=True).model_dump(mode="json") == report.model_dump(mode="json")


def test_probe_media_sets_a_command_timeout(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mkv"
    media.write_bytes(b"media")

    def fake_run_command(
        args: tuple[object, ...],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        assert args[0] == "ffprobe"
        data_hash_position = args.index("-show_data_hash")
        assert args[data_hash_position + 1] == "sha256"
        assert timeout == FFPROBE_TIMEOUT_SECONDS
        return CommandResult(args=("ffprobe",), stdout="{}", stderr="")

    monkeypatch.setattr("lingomux.media.ffprobe.run_command", fake_run_command)

    assert probe_media(media).format_name == "unknown"


def test_parse_probe_document_reads_attachment_hash() -> None:
    report = parse_probe_document(
        Path("sample.mkv"),
        {
            "streams": [
                {
                    "index": 3,
                    "codec_type": "attachment",
                    "codec_name": "ttf",
                    "extradata_hash": "SHA256:0123456789abcdef",
                }
            ]
        },
    )

    assert report.streams[0].extradata_hash == "SHA256:0123456789abcdef"


def test_parse_probe_document_reads_stream_timing() -> None:
    report = parse_probe_document(
        Path("sample.mkv"),
        {
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "codec_name": "h264",
                    "start_time": "1.250000",
                    "duration": "8.750000",
                }
            ]
        },
    )

    assert report.streams[0].start_seconds == 1.25
    assert report.streams[0].duration_seconds == 8.75


def test_parse_probe_document_reads_codec_parameters() -> None:
    report = parse_probe_document(
        Path("sample.mkv"),
        {
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "codec_name": "h264",
                    "profile": "High",
                    "width": 1920,
                    "height": 1080,
                    "pix_fmt": "yuv420p",
                },
                {
                    "index": 1,
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "profile": "LC",
                    "sample_rate": "48000",
                    "channels": 2,
                    "channel_layout": "stereo",
                },
            ]
        },
    )

    assert report.streams[0].pixel_format == "yuv420p"
    assert report.streams[1].sample_rate == 48_000


def test_parse_probe_document_ignores_non_finite_numbers() -> None:
    report = parse_probe_document(
        Path("sample.mkv"),
        {
            "format": {"duration": "nan"},
            "streams": [{"index": 0, "duration": "Infinity"}],
            "chapters": [{"start_time": "-Infinity", "end_time": "nan"}],
        },
    )

    assert report.duration_seconds is None
    assert report.streams[0].duration_seconds is None
    assert report.chapters[0].start_seconds == 0.0
    assert report.chapters[0].end_seconds == 0.0


def test_parse_probe_document_ignores_invalid_integers() -> None:
    report = parse_probe_document(
        Path("sample.mkv"),
        {
            "format": {"size": float("inf"), "bit_rate": 1.5},
            "streams": [{"index": float("inf"), "bit_rate": 2.5}],
        },
    )

    assert report.size_bytes is None
    assert report.bit_rate is None
    assert report.streams[0].index == 0
    assert report.streams[0].bit_rate is None


def test_parse_probe_document_reads_mp4_subtitle_handler_name() -> None:
    report = parse_probe_document(
        Path("sample.mp4"),
        {
            "streams": [
                {
                    "index": 2,
                    "codec_type": "subtitle",
                    "codec_name": "mov_text",
                    "tags": {"language": "fas", "handler_name": "Persian"},
                }
            ]
        },
    )

    assert report.streams[0].title == "Persian"


def test_parse_probe_document_reads_named_mp4_audio_handlers() -> None:
    report = parse_probe_document(
        Path("sample.mp4"),
        {
            "streams": [
                {
                    "index": 1,
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "tags": {"language": "eng", "handler_name": "English Main"},
                },
                {
                    "index": 2,
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "tags": {"language": "fra", "handler_name": "SoundHandler"},
                },
            ]
        },
    )

    assert report.streams[0].title == "English Main"
    assert report.streams[1].title is None


def test_mux_rejects_a_second_default_subtitle(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "persian.srt"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nسلام.\n",
        encoding="utf-8",
    )

    def fake_probe(_path: Path) -> MediaReport:
        return MediaReport(
            path=str(media),
            format_name="matroska",
            streams=[
                StreamInfo(
                    index=1,
                    kind="subtitle",
                    codec="subrip",
                    disposition={"default": 1},
                )
            ],
        )

    monkeypatch.setattr(
        "lingomux.media.mux.probe_media",
        fake_probe,
    )

    with pytest.raises(InvalidInputError, match="already default"):
        mux_subtitle(
            media,
            subtitle,
            output=tmp_path / "output.mkv",
            language="fa",
            title="Persian",
            default=True,
        )


def test_probe_keeps_every_reported_disposition() -> None:
    report = parse_probe_document(
        Path("sample.mkv"),
        {
            "format": {"format_name": "matroska"},
            "streams": [
                {
                    "index": 0,
                    "codec_type": "subtitle",
                    "codec_name": "subrip",
                    "disposition": {
                        "default": 0,
                        "forced": 0,
                        "hearing_impaired": 1,
                        "commentary": 1,
                    },
                }
            ],
        },
    )

    assert report.streams[0].disposition == {
        "default": 0,
        "forced": 0,
        "hearing_impaired": 1,
        "commentary": 1,
    }


@pytest.mark.parametrize("title", ["Line one\nLine two", "Persian\0track"])
def test_subtitle_title_rejects_control_characters(title: str) -> None:
    with pytest.raises(InvalidInputError, match="control characters"):
        validate_subtitle_title(title)


def test_mp4_mux_rejects_an_attachment(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "english.srt"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nSubtitle text.\n",
        encoding="utf-8",
    )

    def fake_probe(_path: Path) -> MediaReport:
        return MediaReport(
            path=str(media),
            format_name="matroska",
            streams=[StreamInfo(index=2, kind="attachment", codec="ttf")],
        )

    monkeypatch.setattr("lingomux.media.mux.probe_media", fake_probe)

    with pytest.raises(InvalidInputError, match="MP4 output cannot preserve attachment"):
        mux_subtitle(
            media,
            subtitle,
            output=tmp_path / "output.mp4",
            language="en",
            title="English",
        )


def test_mp4_mux_rejects_styled_ass(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mp4"
    subtitle = tmp_path / "styled.ass"
    media.write_bytes(b"media")
    subtitle.write_text("[Script Info]\n", encoding="utf-8")

    def fake_read(_path: Path, *, language: str) -> TimedDocument:
        return TimedDocument(
            language=language,
            cues=[SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="Styled")],
        )

    def fake_probe(_path: Path) -> MediaReport:
        return MediaReport(path=str(media), format_name="mp4")

    monkeypatch.setattr("lingomux.media.mux.read_subtitle", fake_read)
    monkeypatch.setattr("lingomux.media.mux.probe_media", fake_probe)

    with pytest.raises(InvalidInputError, match="cannot preserve ASS"):
        mux_subtitle(
            media,
            subtitle,
            output=tmp_path / "output.mp4",
            language="en",
            title="English",
        )


def test_extract_preserves_a_late_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mkv"
    output = tmp_path / "output.srt"
    media.write_bytes(b"media")
    report = MediaReport(
        path=str(media),
        format_name="matroska",
        streams=[StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng")],
    )

    def fake_run(args: tuple[object, ...], *, timeout: float | None = None) -> CommandResult:
        del timeout
        temporary = Path(str(args[-1]))
        temporary.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\nSubtitle text.\n",
            encoding="utf-8",
        )
        return CommandResult(args=("ffmpeg",), stdout="", stderr="")

    def race_before_promotion(
        artifacts: tuple[tuple[Path, Path], ...],
        *,
        overwrite: bool = False,
    ) -> None:
        output.write_text("other process", encoding="utf-8")
        promote_outputs(artifacts, overwrite=overwrite)

    def fake_probe(_path: Path) -> MediaReport:
        return report

    monkeypatch.setattr("lingomux.media.extract.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.media.extract.run_command", fake_run)
    monkeypatch.setattr("lingomux.media.extract.promote_outputs", race_before_promotion)

    with pytest.raises(InvalidInputError, match="appeared while the job was running"):
        extract_subtitle(media, stream_index=2, output=output)

    assert output.read_text(encoding="utf-8") == "other process"
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))


def test_extract_overwrite_replaces_an_existing_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mkv"
    output = tmp_path / "output.srt"
    media.write_bytes(b"media")
    output.write_text("old subtitle", encoding="utf-8")
    report = MediaReport(
        path=str(media),
        format_name="matroska",
        streams=[StreamInfo(index=2, kind="subtitle", codec="subrip", language="eng")],
    )

    def fake_run(args: tuple[object, ...], *, timeout: float | None = None) -> CommandResult:
        del timeout
        temporary = Path(str(args[-1]))
        temporary.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\nNew subtitle.\n",
            encoding="utf-8",
        )
        return CommandResult(args=("ffmpeg",), stdout="", stderr="")

    def fake_probe(_path: Path) -> MediaReport:
        return report

    monkeypatch.setattr("lingomux.media.extract.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.media.extract.run_command", fake_run)

    extract_subtitle(media, stream_index=2, output=output, overwrite=True)

    assert "New subtitle." in output.read_text(encoding="utf-8")


def test_extract_reuses_a_matching_media_report(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mkv"
    output = tmp_path / "output.srt"
    media.write_bytes(b"media")
    report = MediaReport(
        path=str(media),
        format_name="matroska",
        streams=[StreamInfo(index=2, kind="subtitle", codec="subrip", language="fa")],
    )

    def reject_probe(_path: Path) -> MediaReport:
        raise AssertionError("media was probed again")

    def fake_run(args: tuple[object, ...], *, timeout: float | None = None) -> CommandResult:
        del timeout
        Path(str(args[-1])).write_text(
            "1\n00:00:00,000 --> 00:00:01,000\nSubtitle.\n",
            encoding="utf-8",
        )
        return CommandResult(args=("ffmpeg",), stdout="", stderr="")

    monkeypatch.setattr("lingomux.media.extract.probe_media", reject_probe)
    monkeypatch.setattr("lingomux.media.extract.run_command", fake_run)

    extract_subtitle(media, stream_index=2, output=output, media_report=report)

    assert output.exists()


def test_extract_rejects_a_report_for_another_media(tmp_path: Path) -> None:
    media = tmp_path / "source.mkv"
    media.write_bytes(b"media")
    report = MediaReport(path=str(tmp_path / "other.mkv"), format_name="matroska")

    with pytest.raises(InvalidInputError, match="does not describe"):
        extract_subtitle(
            media,
            stream_index=2,
            output=tmp_path / "output.srt",
            media_report=report,
        )


def test_mux_preserves_a_late_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media, subtitle, output = _fake_mux_environment(tmp_path, monkeypatch)

    def race_before_promotion(
        artifacts: tuple[tuple[Path, Path], ...],
        *,
        overwrite: bool = False,
    ) -> None:
        output.write_bytes(b"other process")
        promote_outputs(artifacts, overwrite=overwrite)

    monkeypatch.setattr("lingomux.media.mux.promote_outputs", race_before_promotion)

    with pytest.raises(InvalidInputError, match="appeared while the job was running"):
        mux_subtitle(
            media,
            subtitle,
            output=output,
            language="en",
            title="English",
        )

    assert output.read_bytes() == b"other process"
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))


def test_mux_overwrite_replaces_an_existing_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media, subtitle, output = _fake_mux_environment(tmp_path, monkeypatch)
    output.write_bytes(b"old media")

    result = mux_subtitle(
        media,
        subtitle,
        output=output,
        language="en",
        title="English",
        overwrite=True,
    )

    assert result.verification.passed
    assert output.read_bytes() == b"muxed media"
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))
    assert not list(tmp_path.glob(".*.lingomux.backup.*"))


def test_mux_reattaches_matroska_cover_art(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "english.srt"
    output = tmp_path / "output.mkv"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nSubtitle text.\n",
        encoding="utf-8",
    )
    report = MediaReport(
        path=str(media),
        format_name="matroska",
        streams=[
            StreamInfo(
                index=0,
                kind="video",
                codec="h264",
                disposition={"default": 1},
            ),
            StreamInfo(
                index=3,
                kind="video",
                codec="mjpeg",
                disposition={"attached_pic": 1},
                tags={"filename": "cover.jpg", "mimetype": "image/jpeg"},
            ),
        ],
    )
    captured: list[tuple[str, ...]] = []

    def fake_run(args: tuple[object, ...], *, timeout: float | None = None) -> CommandResult:
        del timeout
        rendered = tuple(str(item) for item in args)
        captured.append(rendered)
        Path(rendered[-1]).write_bytes(b"muxed media")
        return CommandResult(args=("ffmpeg",), stdout="", stderr="")

    def fake_probe(_path: Path) -> MediaReport:
        return report

    def fake_verify(*_args: object, **_kwargs: object) -> VerificationReport:
        return VerificationReport(
            input_stream_count=2,
            output_stream_count=3,
        )

    monkeypatch.setattr("lingomux.media.mux.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.media.mux.run_command", fake_run)
    monkeypatch.setattr("lingomux.media.mux.verify_muxed_media", fake_verify)

    mux_subtitle(
        media,
        subtitle,
        output=output,
        language="en",
        title="English",
    )

    assert len(captured) == 2
    extraction, mux = captured
    assert extraction[extraction.index("-map") + 1] == "0:3"
    assert extraction[extraction.index("-frames:v") + 1] == "1"
    first = mux.index("-disposition:v:0")
    assert mux[first + 1] == "default"
    assert "-disposition:v:1" not in mux
    excluded = mux.index("-0:3")
    assert mux[excluded - 1] == "-map"
    attached = mux.index("-attach")
    assert mux[attached + 1].endswith(".jpg")
    mime_type = mux.index("-metadata:s:t:0")
    assert mux[mime_type + 1] == "mimetype=image/jpeg"
    assert mux[mime_type + 3] == "filename=cover.jpg"
    assert not list(tmp_path.glob("*.attachment-*"))


def _fake_mux_environment(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> tuple[Path, Path, Path]:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "english.srt"
    output = tmp_path / "output.mkv"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nSubtitle text.\n",
        encoding="utf-8",
    )
    report = MediaReport(
        path=str(media),
        format_name="matroska",
        streams=[StreamInfo(index=0, kind="video", codec="h264")],
    )

    def fake_run(args: tuple[object, ...], *, timeout: float | None = None) -> CommandResult:
        del timeout
        Path(str(args[-1])).write_bytes(b"muxed media")
        return CommandResult(args=("ffmpeg",), stdout="", stderr="")

    def fake_probe(_path: Path) -> MediaReport:
        return report

    def fake_verify(*_args: object, **_kwargs: object) -> VerificationReport:
        return VerificationReport(input_stream_count=1, output_stream_count=2)

    monkeypatch.setattr("lingomux.media.mux.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.media.mux.run_command", fake_run)
    monkeypatch.setattr("lingomux.media.mux.verify_muxed_media", fake_verify)
    return media, subtitle, output
