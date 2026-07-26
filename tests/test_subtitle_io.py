from collections.abc import Sequence
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import SubtitleParseError
from lingomux.process import CommandResult
from lingomux.subtitles import TimedDocument, read_subtitle


@pytest.mark.parametrize("suffix", [".ass", ".ssa"])
def test_read_subtitle_keeps_ffmpeg_for_generic_ass_and_ssa(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    suffix: str,
) -> None:
    subtitle = tmp_path / f"styled{suffix}"
    subtitle.write_text("[Script Info]\n", encoding="utf-8")

    def fake_run(
        args: Sequence[str | Path],
        *,
        timeout: float | None = None,
    ) -> CommandResult:
        rendered = tuple(str(item) for item in args)
        assert rendered[0] == "ffmpeg"
        assert rendered[-2:] == ("srt", "-")
        assert timeout == 30
        return CommandResult(
            args=rendered,
            stdout="1\n00:00:00,250 --> 00:00:01,500\nConverted text.\n",
            stderr="",
        )

    monkeypatch.setattr("lingomux.subtitles.io.run_command", fake_run)

    document = read_subtitle(subtitle, language="eng")

    assert document.language == "en"
    assert document.cues[0].start_us == 250_000
    assert document.cues[0].text == "Converted text."


def test_read_subtitle_reads_srt_without_ffmpeg(tmp_path: Path) -> None:
    subtitle = tmp_path / "source.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nDirect text.\n",
        encoding="utf-8",
    )

    document = read_subtitle(subtitle, language="en")

    assert document.cues[0].text == "Direct text."


def test_read_subtitle_strips_balanced_ass_rtl_embeddings(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    subtitle = tmp_path / "styled.ass"
    subtitle.write_text("[Script Info]\n", encoding="utf-8")

    def fake_run(*_args: object, **_kwargs: object) -> CommandResult:
        return CommandResult(
            args=("ffmpeg",),
            stdout=(
                "1\n00:00:00,250 --> 00:00:01,500\n"
                '<font face="Tahoma">\u202bسلام.\u202c\n\u202bخوبی؟\u202c</font>\n'
            ),
            stderr="",
        )

    monkeypatch.setattr("lingomux.subtitles.io.run_command", fake_run)

    document = read_subtitle(subtitle, language="fa")

    assert document.cues[0].text == '<font face="Tahoma">سلام.\nخوبی؟</font>'


def test_read_subtitle_keeps_unbalanced_ass_rtl_embedding(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    subtitle = tmp_path / "styled.ass"
    subtitle.write_text("[Script Info]\n", encoding="utf-8")

    def fake_run(*_args: object, **_kwargs: object) -> CommandResult:
        return CommandResult(
            args=("ffmpeg",),
            stdout="1\n00:00:00,250 --> 00:00:01,500\n\u202bسلام.\n",
            stderr="",
        )

    monkeypatch.setattr("lingomux.subtitles.io.run_command", fake_run)

    document = read_subtitle(subtitle, language="fa")

    assert document.cues[0].text == "\u202bسلام."


def test_read_subtitle_does_not_strip_srt_rtl_embeddings(tmp_path: Path) -> None:
    subtitle = tmp_path / "source.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n\u202bسلام.\u202c\n",
        encoding="utf-8",
    )

    document = read_subtitle(subtitle, language="fa")

    assert document.cues[0].text == "\u202bسلام.\u202c"


def test_read_subtitle_reads_webvtt_without_ffmpeg(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    subtitle = tmp_path / "source.vtt"
    subtitle.write_text(
        "WEBVTT\n\n00:00.000 --> 00:01.000\nDirect text.\n",
        encoding="utf-8",
    )

    def fail_run(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("FFmpeg should not read WebVTT")

    monkeypatch.setattr("lingomux.subtitles.io.run_command", fail_run)

    document = read_subtitle(subtitle, language="en")

    assert isinstance(document, TimedDocument)
    assert document.cues[0].text == "Direct text."


def test_read_subtitle_rejects_an_unknown_format(tmp_path: Path) -> None:
    subtitle = tmp_path / "source.txt"
    subtitle.write_text("Text", encoding="utf-8")

    with pytest.raises(SubtitleParseError, match="must use"):
        read_subtitle(subtitle)


def test_read_subtitle_reports_a_missing_convertible_file(tmp_path: Path) -> None:
    with pytest.raises(SubtitleParseError, match="Cannot read subtitle"):
        read_subtitle(tmp_path / "missing.ass")


def test_read_subtitle_enforces_the_conversion_size_limit(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    subtitle = tmp_path / "source.ass"
    subtitle.write_text("[Script Info]\n", encoding="utf-8")
    monkeypatch.setattr("lingomux.subtitles.io.MAXIMUM_SRT_BYTES", 1)

    with pytest.raises(SubtitleParseError, match="input limit"):
        read_subtitle(subtitle)
