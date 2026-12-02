from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest
from pytest import MonkeyPatch

from lingomux.media import probe_media
from lingomux.model_records import ModelRecord
from lingomux.speech_pipeline import run_speech_subtitle_pipeline
from lingomux.transcription import WhisperTranscriptionReport
from lingomux.translation import (
    TranslationBatch,
    TranslationResult,
    TranslationSettings,
    TranslationText,
)

pytestmark = pytest.mark.integration


class PersianProvider:
    name = "fixture-provider"

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        return TranslationResult(
            translations=[
                TranslationText(cue_id=cue.cue_id, text="گفتار آزمایشی.") for cue in batch.cues
            ]
        )


def test_generated_media_runs_through_speech_pipeline(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg and ffprobe are required")
    source = tmp_path / "speech-source.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x90:r=24:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=2",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "mpeg4",
            "-q:v",
            "5",
            "-c:a",
            "aac",
            "-metadata:s:a:0",
            "language=eng",
            "-disposition:a:0",
            "default",
            str(source),
        ),
        check=True,
    )

    def fake_transcribe(_media: Path, **options: object) -> WhisperTranscriptionReport:
        output = cast(Path, options["output"])
        assert options["audio_stream_index"] == 1
        assert options["model"] == "tiny"
        output.write_text(
            "1\n00:00:00,100 --> 00:00:01,500\nGenerated speech.\n",
            encoding="utf-8",
        )
        return WhisperTranscriptionReport(
            output=str(output),
            language="en",
            audio_stream_index=1,
            audio_track_language="en",
            model="tiny",
            device="cpu",
            cue_count=1,
            duration_us=1_500_000,
            warning_count=0,
            selection_reasons=("explicit stream index",),
        )

    monkeypatch.setattr(
        "lingomux.speech_pipeline.transcribe_media_with_whisper",
        fake_transcribe,
    )
    media_output = tmp_path / "speech.fa.mkv"
    transcription_output = tmp_path / "speech.en.srt"
    subtitle_output = tmp_path / "speech.fa.srt"

    result = run_speech_subtitle_pipeline(
        source,
        output=media_output,
        transcription_output=transcription_output,
        subtitle_output=subtitle_output,
        source_language="en",
        target_language="fa",
        title="Persian",
        provider=PersianProvider(),
        provider_model="fixture-translator",
        whisper_model="tiny",
        settings=TranslationSettings(source_language="en", target_language="fa"),
        model_records=(
            ModelRecord(
                role="speech-recognition",
                name="tiny",
                revision="fixture-speech-1",
                sha256="a" * 64,
                license="LicenseRef-Fixture-Speech",
            ),
            ModelRecord(
                role="translation",
                name="fixture-translator",
                revision="fixture-translation-1",
                sha256="b" * 64,
                license="LicenseRef-Fixture-Translation",
            ),
        ),
        audio_stream_index=1,
        decode_seconds=0.5,
    )

    source_report = probe_media(source)
    output_report = probe_media(media_output)
    assert source_report.streams_of_type("subtitle") == []
    assert len(output_report.streams_of_type("subtitle")) == 1
    assert result.plan.source_kind == "speech-recognition"
    assert result.transcription.audio_stream_index == 1
    assert result.verification.passed
    assert result.verification.media_hashes_checked == 2
    assert transcription_output.is_file()
    assert subtitle_output.is_file()
    assert "گفتار آزمایشی." in subtitle_output.read_text(encoding="utf-8")
