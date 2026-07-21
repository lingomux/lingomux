from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import ExternalToolError, InvalidInputError
from lingomux.media.burn import (
    burn_subtitle,
    render_ass_filter,
    select_automatic_video_encoder,
    select_video_stream,
    verify_burned_media,
)
from lingomux.media.models import ChapterInfo, MediaReport, StreamInfo
from lingomux.paths import promote_outputs
from lingomux.process import CommandResult
from lingomux.subtitles import AssStyle


def media_report(*streams: StreamInfo) -> MediaReport:
    return MediaReport(
        path=str(Path("film.mkv").resolve()),
        format_name="matroska",
        duration_seconds=10.0,
        streams=list(streams),
        chapters=[ChapterInfo(id=0, start_seconds=0, end_seconds=10, title="Start")],
    )


def test_select_video_stream_prefers_default_over_larger_video() -> None:
    report = media_report(
        StreamInfo(index=0, kind="video", codec="h264", width=3840, height=2160),
        StreamInfo(
            index=2,
            kind="video",
            codec="h264",
            width=1920,
            height=1080,
            disposition={"default": 1},
        ),
        StreamInfo(
            index=4,
            kind="video",
            codec="mjpeg",
            disposition={"attached_pic": 1},
        ),
    )

    assert select_video_stream(report).index == 2


def test_automatic_video_encoder_uses_nvenc_when_probe_passes(
    monkeypatch: MonkeyPatch,
) -> None:
    commands: list[tuple[str, ...]] = []

    def successful_probe(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        command = tuple(str(item) for item in args)
        commands.append(command)
        assert timeout == 15
        return CommandResult(args=command, stdout="", stderr="")

    monkeypatch.setattr("lingomux.media.burn.run_command", successful_probe)

    assert select_automatic_video_encoder() == "h264_nvenc"
    assert "h264_nvenc" in commands[0]
    assert "color=size=256x256:duration=0.04" in commands[0]


def test_automatic_video_encoder_falls_back_to_libx264(
    monkeypatch: MonkeyPatch,
) -> None:
    def failed_probe(
        _args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        del timeout
        raise ExternalToolError("NVENC is unavailable")

    monkeypatch.setattr("lingomux.media.burn.run_command", failed_probe)

    assert select_automatic_video_encoder() == "libx264"


def test_select_video_stream_uses_an_explicit_track() -> None:
    report = media_report(
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=3, kind="video", codec="hevc"),
    )

    assert select_video_stream(report, stream_index=3).codec == "hevc"


@pytest.mark.parametrize(
    ("report", "stream_index", "message"),
    [
        (media_report(), None, "no usable video"),
        (media_report(StreamInfo(index=1, kind="audio", codec="aac")), 1, "not video"),
        (media_report(StreamInfo(index=1, kind="video", codec="h264")), 9, "does not exist"),
        (
            media_report(
                StreamInfo(
                    index=3,
                    kind="video",
                    codec="mjpeg",
                    disposition={"attached_pic": 1},
                )
            ),
            3,
            "attached picture",
        ),
    ],
)
def test_select_video_stream_rejects_invalid_choices(
    report: MediaReport,
    stream_index: int | None,
    message: str,
) -> None:
    with pytest.raises(InvalidInputError, match=message):
        select_video_stream(report, stream_index=stream_index)


def test_render_ass_filter_escapes_paths_and_adds_fonts(tmp_path: Path) -> None:
    subtitle = tmp_path / "sub:title's file.ass"
    fonts = tmp_path / "font's directory"

    rendered = render_ass_filter(subtitle, fonts_directory=fonts)

    assert rendered.startswith("ass=filename='")
    assert "sub\\:title\\'s file.ass" in rendered
    assert ":fontsdir='" in rendered
    assert "font\\'s directory" in rendered


@pytest.mark.parametrize(
    ("video_encoder", "expected_preset", "quality_option"),
    [
        ("libx264", "veryfast", "-crf"),
        ("h264_nvenc", "p3", "-cq"),
    ],
)
def test_burn_subtitle_builds_and_verifies_a_quick_mp4(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    video_encoder: str,
    expected_preset: str,
    quality_option: str,
) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "persian.srt"
    output = tmp_path / "burned.mp4"
    fonts = tmp_path / "fonts"
    media.write_bytes(b"media")
    output.write_bytes(b"old output")
    fonts.mkdir()
    subtitle.write_text(
        "1\n00:00:00,200 --> 00:00:01,500\nسلام دنیا.\n",
        encoding="utf-8",
    )
    source_report = MediaReport(
        path=str(media),
        format_name="matroska",
        duration_seconds=2.0,
        streams=[
            StreamInfo(index=0, kind="video", codec="mpeg4", disposition={"default": 1}),
            StreamInfo(index=1, kind="audio", codec="aac", language="eng", title="Main"),
        ],
    )
    output_report = MediaReport(
        path=str(output),
        format_name="mov,mp4,m4a,3gp,3g2,mj2",
        duration_seconds=2.02,
        streams=[
            StreamInfo(index=0, kind="video", codec="h264"),
            StreamInfo(index=1, kind="audio", codec="aac", language="eng", title="Main"),
        ],
    )
    commands: list[tuple[str, ...]] = []
    decoded: list[tuple[Path, float]] = []

    def fake_probe(path: Path) -> MediaReport:
        return source_report if path.resolve() == media.resolve() else output_report

    def fake_run_command(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        command = tuple(str(item) for item in args)
        commands.append(command)
        assert timeout == 300
        Path(command[-1]).write_bytes(b"encoded")
        return CommandResult(args=command, stdout="", stderr="")

    def fake_decode(path: Path, *, seconds: float) -> None:
        decoded.append((path, seconds))

    monkeypatch.setattr("lingomux.media.burn.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.media.burn.run_command", fake_run_command)
    monkeypatch.setattr("lingomux.media.burn.decode_media", fake_decode)

    result = burn_subtitle(
        media,
        subtitle,
        output=output,
        language="fa",
        style=AssStyle(font_name="Vazirmatn", font_size=58, opaque_box=True),
        fonts_directory=fonts,
        video_encoder=video_encoder,
        pixel_format="auto",
        threads=4,
        quick=True,
        verify_seconds=1.5,
        timeout_seconds=300,
        overwrite=True,
    )

    command = commands[0]
    assert output.read_bytes() == b"encoded"
    assert result.audio_encoder == "aac"
    assert result.video_encoder == video_encoder
    assert result.preset == expected_preset
    assert result.crf == 23
    assert result.cue_count == 1
    assert result.style.font_size == 58
    assert result.verification.duration_difference_seconds is not None
    assert math.isclose(result.verification.duration_difference_seconds, 0.02)
    assert command[command.index("-map") + 1] == "0:0"
    assert command[command.index("-c:a") + 1] == "aac"
    assert command[command.index("-preset") + 1] == expected_preset
    assert command[command.index(quality_option) + 1] == "23"
    if video_encoder == "h264_nvenc":
        assert command[command.index("-tune") + 1] == "hq"
        assert command[command.index("-rc") + 1] == "vbr"
        assert command[command.index("-b:v") + 1] == "0"
    assert "handler_name=Main" in command
    assert command[command.index("-threads:v") + 1] == "4"
    assert "fontsdir=" in command[command.index("-vf") + 1]
    assert decoded and decoded[0][1] == 1.5
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))
    assert not list(tmp_path.glob(".*.lingomux.backup.*"))


def test_burn_subtitle_preserves_a_late_output(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "source.srt"
    output = tmp_path / "burned.mkv"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nSubtitle text.\n",
        encoding="utf-8",
    )
    source_report = MediaReport(
        path=str(media),
        format_name="matroska",
        duration_seconds=1.0,
        streams=[StreamInfo(index=0, kind="video", codec="mpeg4")],
    )
    output_report = MediaReport(
        path=str(output),
        format_name="matroska",
        duration_seconds=1.0,
        streams=[StreamInfo(index=0, kind="video", codec="h264")],
    )

    def fake_probe(path: Path) -> MediaReport:
        return source_report if path.resolve() == media.resolve() else output_report

    def fake_run_command(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        del timeout
        command = tuple(str(item) for item in args)
        Path(command[-1]).write_bytes(b"encoded")
        return CommandResult(args=command, stdout="", stderr="")

    def race_before_promotion(
        artifacts: tuple[tuple[Path, Path], ...],
        *,
        overwrite: bool = False,
    ) -> None:
        output.write_bytes(b"other process")
        promote_outputs(artifacts, overwrite=overwrite)

    monkeypatch.setattr("lingomux.media.burn.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.media.burn.run_command", fake_run_command)
    monkeypatch.setattr("lingomux.media.burn.promote_outputs", race_before_promotion)

    with pytest.raises(InvalidInputError, match="appeared while the job was running"):
        burn_subtitle(media, subtitle, output=output, verify_seconds=0)

    assert output.read_bytes() == b"other process"
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))


def test_burn_reuses_a_matching_media_report(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "source.srt"
    output = tmp_path / "output.mkv"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nSubtitle text.\n",
        encoding="utf-8",
    )
    source_report = MediaReport(
        path=str(media),
        format_name="matroska",
        duration_seconds=1.0,
        streams=[StreamInfo(index=0, kind="video", codec="h264")],
    )
    output_report = MediaReport(
        path=str(output),
        format_name="matroska",
        duration_seconds=1.0,
        streams=[StreamInfo(index=0, kind="video", codec="h264")],
    )

    def fake_probe(path: Path) -> MediaReport:
        assert path.resolve() != media.resolve()
        return output_report

    def fake_run(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        del timeout
        command = tuple(str(item) for item in args)
        Path(command[-1]).write_bytes(b"encoded")
        return CommandResult(args=command, stdout="", stderr="")

    monkeypatch.setattr("lingomux.media.burn.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.media.burn.run_command", fake_run)

    result = burn_subtitle(
        media,
        subtitle,
        output=output,
        media_report=source_report,
        verify_seconds=0,
    )

    assert result.output == str(output.resolve())


def test_burn_rejects_a_report_for_another_media(tmp_path: Path) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "source.srt"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nSubtitle text.\n",
        encoding="utf-8",
    )
    report = MediaReport(path=str(tmp_path / "other.mkv"), format_name="matroska")

    with pytest.raises(InvalidInputError, match="does not describe"):
        burn_subtitle(
            media,
            subtitle,
            output=tmp_path / "output.mkv",
            media_report=report,
        )


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("video", "video encoder"),
        ("audio", "audio encoder"),
        ("pixel", "pixel format"),
        ("preset", "preset"),
        ("nvenc-preset", "preset"),
        ("crf", "CRF"),
        ("bit-rate", "Audio bit rate"),
        ("threads", "Thread count"),
        ("verify", "Verification seconds"),
        ("timeout", "Encoding timeout"),
    ],
)
def test_burn_subtitle_rejects_invalid_encoding_options(
    tmp_path: Path,
    case: str,
    message: str,
) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "source.srt"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nText.\n",
        encoding="utf-8",
    )

    output = tmp_path / "output.mp4"
    with pytest.raises(InvalidInputError, match=message):
        if case == "video":
            burn_subtitle(media, subtitle, output=output, video_encoder="copy")
        elif case == "audio":
            burn_subtitle(media, subtitle, output=output, audio_encoder="mp3")
        elif case == "pixel":
            burn_subtitle(media, subtitle, output=output, pixel_format="rgb24")
        elif case == "preset":
            burn_subtitle(media, subtitle, output=output, preset="instant")
        elif case == "nvenc-preset":
            burn_subtitle(
                media,
                subtitle,
                output=output,
                video_encoder="h264_nvenc",
                preset="veryfast",
            )
        elif case == "crf":
            burn_subtitle(media, subtitle, output=output, crf=52)
        elif case == "bit-rate":
            burn_subtitle(media, subtitle, output=output, audio_bit_rate="free")
        elif case == "threads":
            burn_subtitle(media, subtitle, output=output, threads=-1)
        elif case == "verify":
            burn_subtitle(media, subtitle, output=output, verify_seconds=float("nan"))
        else:
            burn_subtitle(media, subtitle, output=output, timeout_seconds=float("inf"))


def test_burn_subtitle_rejects_output_and_font_paths(tmp_path: Path) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "source.srt"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nText.\n",
        encoding="utf-8",
    )

    with pytest.raises(InvalidInputError, match="Hard-sub output"):
        burn_subtitle(media, subtitle, output=tmp_path / "output.webm")
    with pytest.raises(InvalidInputError, match="Font directory"):
        burn_subtitle(
            media,
            subtitle,
            output=tmp_path / "output.mkv",
            fonts_directory=tmp_path / "missing-fonts",
        )


def test_burn_subtitle_rejects_a_blocking_subtitle_lint(tmp_path: Path) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "empty.srt"
    media.write_bytes(b"media")
    subtitle.write_text("", encoding="utf-8")

    with pytest.raises(InvalidInputError, match="blocking lint errors"):
        burn_subtitle(media, subtitle, output=tmp_path / "output.mkv")


def test_burn_subtitle_removes_temporary_output_after_encoder_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "source.mkv"
    subtitle = tmp_path / "source.srt"
    output = tmp_path / "output.mkv"
    media.write_bytes(b"media")
    output.write_bytes(b"old output")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nText.\n",
        encoding="utf-8",
    )
    report = media_report(StreamInfo(index=0, kind="video", codec="h264"))

    def fail_encoder(
        _args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        assert timeout is not None
        raise ExternalToolError("encoder failed")

    def fake_probe(_path: Path) -> MediaReport:
        return report

    monkeypatch.setattr("lingomux.media.burn.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.media.burn.run_command", fail_encoder)

    with pytest.raises(ExternalToolError, match="encoder failed"):
        burn_subtitle(media, subtitle, output=output, overwrite=True)

    assert output.read_bytes() == b"old output"
    assert not list(tmp_path.glob("*.lingomux.tmp.*"))


def test_verify_burned_media_reports_stream_and_duration_changes(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = media_report(
        StreamInfo(index=0, kind="video", codec="mpeg4"),
        StreamInfo(index=1, kind="audio", codec="aac", language="eng", title="Main"),
    )
    broken = MediaReport(
        path=str(tmp_path / "broken.mkv"),
        format_name="matroska",
        duration_seconds=15.0,
        streams=[
            StreamInfo(index=0, kind="video", codec="hevc"),
            StreamInfo(index=1, kind="subtitle", codec="ass"),
        ],
    )

    def fake_probe(_path: Path) -> MediaReport:
        return broken

    monkeypatch.setattr("lingomux.media.burn.probe_media", fake_probe)

    with pytest.raises(InvalidInputError) as captured:
        verify_burned_media(
            source,
            tmp_path / "broken.mkv",
            video_encoder="libx264",
            audio_encoder="copy",
            verify_seconds=0,
        )

    message = str(captured.value)
    assert "expected h264 video" in message
    assert "expected 1 audio streams" in message
    assert "soft subtitle" in message
    assert "expected 1 chapters" in message
    assert "duration changed" in message


def test_verify_burned_media_checks_copied_audio_metadata(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = media_report(
        StreamInfo(index=0, kind="video", codec="mpeg4"),
        StreamInfo(index=1, kind="audio", codec="aac", language="eng", title="Main"),
    )
    broken = MediaReport(
        path=str(tmp_path / "broken.mkv"),
        format_name="matroska",
        duration_seconds=10,
        streams=[
            StreamInfo(index=0, kind="video", codec="h264"),
            StreamInfo(index=1, kind="video", codec="h264"),
            StreamInfo(index=2, kind="audio", codec="opus", language="fra", title="Dub"),
        ],
        chapters=source.chapters,
    )

    def fake_probe(_path: Path) -> MediaReport:
        return broken

    monkeypatch.setattr("lingomux.media.burn.probe_media", fake_probe)

    with pytest.raises(InvalidInputError) as captured:
        verify_burned_media(
            source,
            tmp_path / "broken.mkv",
            video_encoder="libx264",
            audio_encoder="copy",
            verify_seconds=0,
        )

    message = str(captured.value)
    assert "expected one video stream" in message
    assert "changed codec" in message
    assert "changed language or title" in message
