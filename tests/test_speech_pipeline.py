from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.media import MuxResult
from lingomux.media.verify import VerificationIssue, VerificationReport
from lingomux.model_records import ModelRecord
from lingomux.planning import PipelinePlan
from lingomux.progress import PipelineStage, ProgressEvent, ProgressState
from lingomux.speech_pipeline import SpeechPipelineResult, run_speech_subtitle_pipeline
from lingomux.stages import StageKind, StageRecord, StageState
from lingomux.subtitles import LintReport, Severity, TimedDocument
from lingomux.subtitles.quality import SubtitleIssue
from lingomux.transcription import WhisperTranscriptionReport
from lingomux.translation import (
    TranslationBatch,
    TranslationIssue,
    TranslationQualityReport,
    TranslationResult,
    TranslationSettings,
    TranslationText,
)


class PersianProvider:
    name = "fixture-provider"

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        return TranslationResult(
            translations=[TranslationText(cue_id=cue.cue_id, text="آزمایش.") for cue in batch.cues]
        )


class ConfiguredPersianProvider(PersianProvider):
    model = "configured-model"


def speech_model_records(
    *,
    speech_model: str = "tiny",
    translation_model: str = "translator-model",
) -> tuple[ModelRecord, ...]:
    return (
        ModelRecord(
            role="speech-recognition",
            name=speech_model,
            revision="speech-revision-1",
            sha256="a" * 64,
            license="LicenseRef-Fixture-Speech",
        ),
        ModelRecord(
            role="translation",
            name=translation_model,
            revision="translation-revision-1",
            sha256="b" * 64,
            license="LicenseRef-Fixture-Translation",
        ),
    )


def speech_plan(source: Path) -> PipelinePlan:
    return PipelinePlan(
        media=str(source),
        target_language="fa",
        source_kind="speech-recognition",
        source_language="en",
        output=str(source.with_name("result.mkv")),
        ready_to_run=False,
        steps=[],
    )


def transcription_report(output: Path) -> WhisperTranscriptionReport:
    return WhisperTranscriptionReport(
        output=str(output),
        language="en",
        audio_stream_index=1,
        audio_track_language="en",
        model="tiny",
        device="cpu",
        cue_count=1,
        duration_us=1_000_000,
        warning_count=0,
        selection_reasons=("explicit stream index",),
    )


def install_successful_boundaries(
    monkeypatch: MonkeyPatch,
    source: Path,
    events: list[str],
    *,
    expected_audio_stream_index: int | None = None,
) -> None:
    def fake_plan(
        _media: Path,
        *,
        target_language: str,
        source_language: str | None,
        source_stream_index: int | None,
    ) -> PipelinePlan:
        assert target_language == "fa"
        assert source_language == "en"
        assert source_stream_index is None
        events.append("plan")
        return speech_plan(source)

    def fake_transcribe(_media: Path, **options: object) -> WhisperTranscriptionReport:
        output = cast(Path, options["output"])
        assert options["audio_stream_index"] == expected_audio_stream_index
        assert options["model"] == "tiny"
        output.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\nSpoken source.\n",
            encoding="utf-8",
        )
        events.append("transcribe")
        return transcription_report(output)

    def fake_mux(
        _media: Path,
        _subtitle: Path,
        *,
        output: Path,
        language: str,
        title: str,
        default: bool,
        forced: bool,
    ) -> MuxResult:
        output.write_bytes(b"checked mux")
        events.append("mux")
        return MuxResult(
            output=str(output),
            language=language,
            title=title,
            container="matroska",
            default=default,
            forced=forced,
            verification=VerificationReport(input_stream_count=2, output_stream_count=3),
        )

    def fake_verify(
        _source: Path,
        _output: Path,
        **_options: object,
    ) -> VerificationReport:
        events.append("verify")
        return VerificationReport(input_stream_count=2, output_stream_count=3)

    monkeypatch.setattr("lingomux.speech_pipeline.plan_pipeline", fake_plan)
    monkeypatch.setattr(
        "lingomux.speech_pipeline.transcribe_media_with_whisper",
        fake_transcribe,
    )
    monkeypatch.setattr("lingomux.speech_pipeline.mux_subtitle", fake_mux)
    monkeypatch.setattr("lingomux.speech_pipeline.verify_muxed_media", fake_verify)


def test_speech_pipeline_runs_stages_and_returns_typed_reports(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")
    events: list[str] = []
    progress_events: list[ProgressEvent] = []
    stage_records: list[StageRecord] = []
    install_successful_boundaries(
        monkeypatch,
        source,
        events,
        expected_audio_stream_index=1,
    )

    def progress_callback(event: ProgressEvent) -> None:
        progress_events.append(event)
        if event == ProgressEvent(
            stage=PipelineStage.LINT,
            state=ProgressState.COMPLETED,
            message="Check translated subtitle",
        ):
            raise RuntimeError("fixture callback failure")

    def stage_callback(record: StageRecord) -> None:
        stage_records.append(record)
        if record.stage is StageKind.LINT and record.state is StageState.COMPLETED:
            raise RuntimeError("fixture stage callback failure")

    result = run_speech_subtitle_pipeline(
        source,
        output=tmp_path / "result.mkv",
        transcription_output=tmp_path / "source.en.srt",
        subtitle_output=tmp_path / "result.fa.srt",
        source_language="en",
        target_language="fa",
        title="Persian",
        provider=PersianProvider(),
        provider_model=" translator-model ",
        whisper_model=" tiny ",
        settings=TranslationSettings(source_language="en", target_language="fa"),
        model_records=speech_model_records(),
        audio_stream_index=1,
        whisper_device="cpu",
        decode_seconds=0,
        progress_callback=progress_callback,
        stage_callback=stage_callback,
    )

    assert isinstance(result, SpeechPipelineResult)
    assert result.provider_name == "fixture-provider"
    assert result.provider_model == "translator-model"
    assert result.whisper_model == "tiny"
    assert result.transcription.model == "tiny"
    assert result.transcription.output == str(tmp_path / "source.en.srt")
    assert result.transcription.audio_stream_index == 1
    assert result.translation_quality.error_count == 0
    assert result.lint.error_count == 0
    assert result.verification.passed
    assert [record.stage for record in result.stages] == [
        StageKind.INSPECT,
        StageKind.TRANSCRIBE,
        StageKind.TRANSLATE,
        StageKind.LINT,
        StageKind.PACKAGE,
        StageKind.VERIFY,
        StageKind.PUBLISH,
    ]
    assert all(record.state is StageState.COMPLETED for record in result.stages)
    assert stage_records[-1] == result.stages[-1]
    assert all(
        resource.location is None
        for record in result.stages
        for resource in (*record.inputs, *record.outputs)
    )
    transcription_stage = result.stages[1]
    transcription_values = {
        value.name: value.value for value in transcription_stage.evidence[0].values
    }
    assert transcription_values == {
        "model": "tiny",
        "device": "cpu",
        "audio-stream-index": 1,
        "cue-count": 1,
        "warning-count": 0,
    }
    published_sizes = {resource.role: resource.size_bytes for resource in result.stages[-1].outputs}
    assert published_sizes == {
        "media-output": len(b"checked mux"),
        "transcription-output": (tmp_path / "source.en.srt").stat().st_size,
        "subtitle-output": (tmp_path / "result.fa.srt").stat().st_size,
    }
    assert events == ["plan", "transcribe", "mux", "verify"]
    assert [(event.stage, event.state) for event in progress_events] == [
        (PipelineStage.INSPECT, ProgressState.STARTED),
        (PipelineStage.INSPECT, ProgressState.COMPLETED),
        (PipelineStage.TRANSCRIBE, ProgressState.STARTED),
        (PipelineStage.TRANSCRIBE, ProgressState.PROGRESS),
        (PipelineStage.TRANSCRIBE, ProgressState.COMPLETED),
        (PipelineStage.TRANSLATE, ProgressState.STARTED),
        (PipelineStage.TRANSLATE, ProgressState.PROGRESS),
        (PipelineStage.TRANSLATE, ProgressState.COMPLETED),
        (PipelineStage.LINT, ProgressState.STARTED),
        (PipelineStage.LINT, ProgressState.COMPLETED),
        (PipelineStage.MUX, ProgressState.STARTED),
        (PipelineStage.MUX, ProgressState.COMPLETED),
        (PipelineStage.VERIFY, ProgressState.STARTED),
        (PipelineStage.VERIFY, ProgressState.COMPLETED),
        (PipelineStage.PUBLISH, ProgressState.STARTED),
        (PipelineStage.PUBLISH, ProgressState.COMPLETED),
    ]
    assert all(0 < len(event.message) <= 240 for event in progress_events)
    unit_events = [event for event in progress_events if event.state is ProgressState.PROGRESS]
    assert [(event.current, event.total) for event in unit_events] == [(1, 1), (1, 1)]
    assert (tmp_path / "result.mkv").read_bytes() == b"checked mux"
    assert "Spoken source." in (tmp_path / "source.en.srt").read_text(encoding="utf-8")
    assert "آزمایش." in (tmp_path / "result.fa.srt").read_text(encoding="utf-8")
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))


def test_speech_pipeline_keeps_existing_outputs_after_failed_verification(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")
    media_output = tmp_path / "result.mkv"
    transcription_output = tmp_path / "source.en.srt"
    subtitle_output = tmp_path / "result.fa.srt"
    media_output.write_bytes(b"old media")
    transcription_output.write_text("old transcription", encoding="utf-8")
    subtitle_output.write_text("old translation", encoding="utf-8")
    install_successful_boundaries(monkeypatch, source, [])
    progress_events: list[ProgressEvent] = []
    stage_records: list[StageRecord] = []

    def progress_callback(event: ProgressEvent) -> None:
        progress_events.append(event)
        if event.state is ProgressState.FAILED:
            raise RuntimeError("fixture callback failure")

    def failed_verification(
        _source: Path,
        _output: Path,
        **_options: object,
    ) -> VerificationReport:
        return VerificationReport(
            input_stream_count=2,
            output_stream_count=3,
            issues=[VerificationIssue(code="fixture", message="fixture rejection")],
        )

    monkeypatch.setattr(
        "lingomux.speech_pipeline.verify_muxed_media",
        failed_verification,
    )

    with pytest.raises(InvalidInputError, match="fixture rejection"):
        run_speech_subtitle_pipeline(
            source,
            output=media_output,
            transcription_output=transcription_output,
            subtitle_output=subtitle_output,
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=PersianProvider(),
            provider_model="translator-model",
            whisper_model="tiny",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=speech_model_records(),
            overwrite=True,
            progress_callback=progress_callback,
            stage_callback=stage_records.append,
        )

    assert media_output.read_bytes() == b"old media"
    assert transcription_output.read_text(encoding="utf-8") == "old transcription"
    assert subtitle_output.read_text(encoding="utf-8") == "old translation"
    assert (progress_events[-1].stage, progress_events[-1].state) == (
        PipelineStage.VERIFY,
        ProgressState.FAILED,
    )
    assert not any(event.stage is PipelineStage.PUBLISH for event in progress_events)
    assert stage_records[-1].stage is StageKind.VERIFY
    assert stage_records[-1].state is StageState.FAILED
    assert stage_records[-1].failure == progress_events[-1].failure
    assert not list(tmp_path.glob(".*.lingomux.tmp.*"))


def test_speech_pipeline_rejects_source_replacement_after_transcription(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = tmp_path / "source.mkv"
    replacement = tmp_path / "replacement.mkv"
    source.write_bytes(b"source media")
    replacement.write_bytes(b"replacement media")

    def fake_plan(
        _media: Path,
        *,
        target_language: str,
        source_language: str | None,
        source_stream_index: int | None,
    ) -> PipelinePlan:
        del target_language, source_language, source_stream_index
        return speech_plan(source)

    monkeypatch.setattr("lingomux.speech_pipeline.plan_pipeline", fake_plan)

    def replacing_transcription(
        _media: Path,
        **options: object,
    ) -> WhisperTranscriptionReport:
        output = cast(Path, options["output"])
        output.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\nSpoken source.\n",
            encoding="utf-8",
        )
        replacement.replace(source)
        return transcription_report(output)

    monkeypatch.setattr(
        "lingomux.speech_pipeline.transcribe_media_with_whisper",
        replacing_transcription,
    )

    with pytest.raises(InvalidInputError, match="Source media changed"):
        run_speech_subtitle_pipeline(
            source,
            output=tmp_path / "result.mkv",
            transcription_output=tmp_path / "source.en.srt",
            subtitle_output=tmp_path / "result.fa.srt",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=PersianProvider(),
            provider_model="translator-model",
            whisper_model="tiny",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=speech_model_records(),
        )

    assert source.read_bytes() == b"replacement media"
    assert not (tmp_path / "result.mkv").exists()
    assert not (tmp_path / "source.en.srt").exists()
    assert not (tmp_path / "result.fa.srt").exists()


def test_speech_pipeline_rejects_an_embedded_source_path(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")

    def fake_plan(
        _media: Path,
        *,
        target_language: str,
        source_language: str | None,
        source_stream_index: int | None,
    ) -> PipelinePlan:
        del target_language, source_language, source_stream_index
        return PipelinePlan(
            media=str(source),
            target_language="fa",
            source_kind="embedded-text",
            source_stream_index=2,
            source_language="en",
            ready_to_run=True,
            steps=[],
        )

    monkeypatch.setattr("lingomux.speech_pipeline.plan_pipeline", fake_plan)

    with pytest.raises(InvalidInputError, match="without a suitable embedded"):
        run_speech_subtitle_pipeline(
            source,
            output=tmp_path / "result.mkv",
            transcription_output=tmp_path / "source.en.srt",
            subtitle_output=tmp_path / "result.fa.srt",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=PersianProvider(),
            provider_model="translator-model",
            whisper_model="tiny",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=speech_model_records(),
        )


def test_speech_pipeline_rejects_incorrect_provider_model_metadata(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")

    with pytest.raises(InvalidInputError, match="does not match the configured"):
        run_speech_subtitle_pipeline(
            source,
            output=tmp_path / "result.mkv",
            transcription_output=tmp_path / "source.en.srt",
            subtitle_output=tmp_path / "result.fa.srt",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=ConfiguredPersianProvider(),
            provider_model="incorrect-model",
            whisper_model="tiny",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=speech_model_records(),
        )


def test_speech_pipeline_stops_when_model_records_are_missing(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")

    with pytest.raises(InvalidInputError, match="speech-recognition, translation"):
        run_speech_subtitle_pipeline(
            source,
            output=tmp_path / "result.mkv",
            transcription_output=tmp_path / "source.en.srt",
            subtitle_output=tmp_path / "result.fa.srt",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=PersianProvider(),
            provider_model="translator-model",
            whisper_model="tiny",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=(),
        )

    assert not (tmp_path / "result.mkv").exists()


def test_speech_pipeline_stops_when_model_record_name_differs(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")

    with pytest.raises(InvalidInputError, match="not selected model 'tiny'"):
        run_speech_subtitle_pipeline(
            source,
            output=tmp_path / "result.mkv",
            transcription_output=tmp_path / "source.en.srt",
            subtitle_output=tmp_path / "result.fa.srt",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=PersianProvider(),
            provider_model="translator-model",
            whisper_model="tiny",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=speech_model_records(speech_model="small"),
        )

    assert not (tmp_path / "result.mkv").exists()


def test_speech_pipeline_emits_aggregated_warning_events(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")
    install_successful_boundaries(monkeypatch, source, [])
    events: list[ProgressEvent] = []
    lint_reports = iter(
        (
            LintReport(
                cue_count=1,
                issues=[
                    SubtitleIssue(
                        severity=Severity.WARNING,
                        code="source-review",
                        message="Review source cue",
                    )
                ],
            ),
            LintReport(
                cue_count=1,
                issues=[
                    SubtitleIssue(
                        severity=Severity.WARNING,
                        code="target-review",
                        message="Review target cue",
                    )
                ],
            ),
        )
    )

    def next_lint(_document: TimedDocument) -> LintReport:
        return next(lint_reports)

    def warning_integrity(
        _source: TimedDocument,
        _target: TimedDocument,
        *,
        glossary: Mapping[str, str] | None = None,
    ) -> TranslationQualityReport:
        del glossary
        return TranslationQualityReport(
            cue_count=1,
            issues=[
                TranslationIssue(
                    severity=Severity.WARNING,
                    code="translation-review",
                    message="Review translation",
                )
            ],
        )

    monkeypatch.setattr("lingomux.speech_pipeline.lint_document", next_lint)
    monkeypatch.setattr(
        "lingomux.speech_pipeline.check_translation_integrity",
        warning_integrity,
    )

    run_speech_subtitle_pipeline(
        source,
        output=tmp_path / "result.mkv",
        transcription_output=tmp_path / "source.en.srt",
        subtitle_output=tmp_path / "result.fa.srt",
        source_language="en",
        target_language="fa",
        title="Persian",
        provider=PersianProvider(),
        provider_model="translator-model",
        whisper_model="tiny",
        settings=TranslationSettings(source_language="en", target_language="fa"),
        model_records=speech_model_records(),
        progress_callback=events.append,
    )

    warnings = [event for event in events if event.state is ProgressState.WARNING]
    assert [(event.stage, event.message) for event in warnings] == [
        (PipelineStage.TRANSCRIBE, "Source transcription checks reported 1 warning"),
        (PipelineStage.TRANSLATE, "Translation checks reported 1 warning"),
        (PipelineStage.LINT, "Translated subtitle checks reported 1 warning"),
    ]
