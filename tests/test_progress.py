from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from pydantic import ValidationError
from pytest import MonkeyPatch

from lingomux.doctor import ToolStatus
from lingomux.errors import ProviderResponseError
from lingomux.manifest import JobManifest, JobStatus
from lingomux.media import MuxResult
from lingomux.media.verify import VerificationReport
from lingomux.model_records import ModelRecord
from lingomux.pipeline import PipelineResult, run_embedded_subtitle_pipeline
from lingomux.planning import PipelinePlan
from lingomux.progress import (
    PipelineStage,
    ProgressCallback,
    ProgressEvent,
    ProgressState,
    pipeline_stage_kind,
)
from lingomux.stages import StageFailure, StageFailureKind, StageKind, StageRecord, StageState
from lingomux.subtitles import LintReport, Severity, TimedDocument
from lingomux.subtitles.quality import SubtitleIssue
from lingomux.translation import (
    TranslationBatch,
    TranslationIssue,
    TranslationProvider,
    TranslationQualityReport,
    TranslationResult,
    TranslationSettings,
    TranslationText,
)


class PersianProvider:
    name = "fixture-provider"

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        return TranslationResult(
            translations=[TranslationText(cue_id=cue.cue_id, text="ترجمه.") for cue in batch.cues]
        )


class FailingProvider:
    name = "failing-provider"

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        del batch
        raise ProviderResponseError("fixture provider failure")


def install_embedded_boundaries(monkeypatch: MonkeyPatch, source: Path) -> None:
    def fake_plan(
        _media: Path,
        *,
        target_language: str,
        source_language: str | None,
        source_stream_index: int | None,
    ) -> PipelinePlan:
        del source_language, source_stream_index
        return PipelinePlan(
            media=str(source),
            target_language=target_language,
            source_kind="embedded-text",
            source_stream_index=2,
            source_language="en",
            ready_to_run=True,
            steps=[],
        )

    def fake_extract(
        _media: Path,
        *,
        stream_index: int,
        output: Path,
    ) -> Path:
        assert stream_index == 2
        output.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\nSource dialogue.\n",
            encoding="utf-8",
        )
        return output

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
        output.write_bytes(b"muxed media")
        report = VerificationReport(input_stream_count=3, output_stream_count=4)
        return MuxResult(
            output=str(output),
            language=language,
            title=title,
            container="matroska",
            default=default,
            forced=forced,
            verification=report,
        )

    def fake_verify(
        _source: Path,
        _output: Path,
        **_options: object,
    ) -> VerificationReport:
        return VerificationReport(input_stream_count=3, output_stream_count=4)

    def no_tool_statuses() -> list[ToolStatus]:
        return []

    monkeypatch.setattr("lingomux.pipeline.plan_pipeline", fake_plan)
    monkeypatch.setattr("lingomux.pipeline.extract_subtitle", fake_extract)
    monkeypatch.setattr("lingomux.pipeline.mux_subtitle", fake_mux)
    monkeypatch.setattr("lingomux.pipeline.verify_muxed_media", fake_verify)
    monkeypatch.setattr("lingomux.pipeline.collect_tool_status", no_tool_statuses)


def run_fixture_pipeline(
    tmp_path: Path,
    source: Path,
    *,
    provider: TranslationProvider,
    progress_callback: ProgressCallback,
    stage_callback: Callable[[StageRecord], None] | None = None,
) -> PipelineResult:
    return run_embedded_subtitle_pipeline(
        source,
        output=tmp_path / "result.mkv",
        subtitle_output=tmp_path / "result.fa.srt",
        manifest_output=tmp_path / "result.json",
        source_language="en",
        target_language="fa",
        title="Persian",
        provider=provider,
        model_name="fixture-model",
        settings=TranslationSettings(source_language="en", target_language="fa"),
        model_records=(
            ModelRecord(
                role="translation",
                name="fixture-model",
                revision="translation-revision-1",
                sha256="a" * 64,
                license="LicenseRef-Fixture-Translation",
            ),
        ),
        hash_artifacts=False,
        decode_seconds=0,
        progress_callback=progress_callback,
        stage_callback=stage_callback,
    )


def test_embedded_pipeline_emits_ordered_progress_events(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")
    install_embedded_boundaries(monkeypatch, source)
    events: list[ProgressEvent] = []

    run_fixture_pipeline(
        tmp_path,
        source,
        provider=PersianProvider(),
        progress_callback=events.append,
    )

    assert [(event.stage, event.state) for event in events] == [
        (PipelineStage.INSPECT, ProgressState.STARTED),
        (PipelineStage.INSPECT, ProgressState.COMPLETED),
        (PipelineStage.EXTRACT, ProgressState.STARTED),
        (PipelineStage.EXTRACT, ProgressState.PROGRESS),
        (PipelineStage.EXTRACT, ProgressState.COMPLETED),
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
    assert all(0 < len(event.message) <= 240 for event in events)
    unit_events = [event for event in events if event.state is ProgressState.PROGRESS]
    assert [(event.current, event.total) for event in unit_events] == [(1, 1), (1, 1)]


def test_embedded_pipeline_returns_typed_stage_records(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")
    install_embedded_boundaries(monkeypatch, source)
    observed: list[StageRecord] = []

    result = run_fixture_pipeline(
        tmp_path,
        source,
        provider=PersianProvider(),
        progress_callback=lambda event: None,
        stage_callback=observed.append,
    )

    assert [record.stage for record in result.stages] == [
        StageKind.INSPECT,
        StageKind.EXTRACT,
        StageKind.TRANSLATE,
        StageKind.LINT,
        StageKind.PACKAGE,
        StageKind.VERIFY,
        StageKind.PUBLISH,
    ]
    assert all(record.state is StageState.COMPLETED for record in result.stages)
    assert result.stages[0].inputs[0].location is None
    assert result.stages[1].outputs[0].resource_id == "source-subtitle"
    assert result.stages[2].outputs[0].resource_id == "target-subtitle"
    assert len(result.stages[-1].outputs) == 3
    assert observed[-1] == result.stages[-1]


def test_embedded_pipeline_emits_failure_for_active_stage(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")
    install_embedded_boundaries(monkeypatch, source)
    events: list[ProgressEvent] = []
    stages: list[StageRecord] = []

    with pytest.raises(ProviderResponseError, match="fixture provider failure"):
        run_fixture_pipeline(
            tmp_path,
            source,
            provider=FailingProvider(),
            progress_callback=events.append,
            stage_callback=stages.append,
        )

    assert [(event.stage, event.state) for event in events[-2:]] == [
        (PipelineStage.TRANSLATE, ProgressState.STARTED),
        (PipelineStage.TRANSLATE, ProgressState.FAILED),
    ]
    assert events[-1].failure is not None
    assert events[-1].failure.kind is StageFailureKind.PROVIDER
    assert events[-1].failure.code == "provider-response"
    assert stages[-1].stage is StageKind.TRANSLATE
    assert stages[-1].state is StageState.FAILED
    assert stages[-1].failure == events[-1].failure
    assert not (tmp_path / "result.mkv").exists()
    assert not (tmp_path / "result.fa.srt").exists()
    failure_manifest = JobManifest.model_validate_json(
        (tmp_path / "result.json").read_text(encoding="utf-8")
    )
    assert failure_manifest.status is JobStatus.FAILED
    assert failure_manifest.failure == events[-1].failure


def test_embedded_pipeline_emits_aggregated_warning_events(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = tmp_path / "source.mkv"
    source.write_bytes(b"source media")
    install_embedded_boundaries(monkeypatch, source)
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

    monkeypatch.setattr("lingomux.pipeline.lint_document", next_lint)
    monkeypatch.setattr(
        "lingomux.pipeline.check_translation_integrity",
        warning_integrity,
    )

    run_fixture_pipeline(
        tmp_path,
        source,
        provider=PersianProvider(),
        progress_callback=events.append,
    )

    warnings = [event for event in events if event.state is ProgressState.WARNING]
    assert [(event.stage, event.message) for event in warnings] == [
        (PipelineStage.EXTRACT, "Source subtitle checks reported 1 warning"),
        (PipelineStage.TRANSLATE, "Translation checks reported 1 warning"),
        (PipelineStage.LINT, "Translated subtitle checks reported 1 warning"),
    ]


def test_progress_event_is_frozen_and_bounds_its_message() -> None:
    event = ProgressEvent(
        stage=PipelineStage.INSPECT,
        state=ProgressState.STARTED,
        message="Inspect source media",
    )

    with pytest.raises(ValidationError):
        event.message = "changed"
    with pytest.raises(ValidationError):
        ProgressEvent(
            stage=PipelineStage.INSPECT,
            state=ProgressState.STARTED,
            message="x" * 241,
        )


@pytest.mark.parametrize("message", ["", "   ", "two\nlines", "unsafe\x00text"])
def test_progress_event_rejects_unsafe_messages(message: str) -> None:
    with pytest.raises(ValidationError):
        ProgressEvent(
            stage=PipelineStage.INSPECT,
            state=ProgressState.WARNING,
            message=message,
        )


def test_progress_event_records_bounded_units() -> None:
    event = ProgressEvent(
        stage=PipelineStage.TRANSLATE,
        state=ProgressState.PROGRESS,
        message="Translated source cues",
        current=12,
        total=20,
    )

    assert event.current == 12
    assert event.total == 20


@pytest.mark.parametrize(
    ("current", "total"),
    [
        (1, None),
        (None, 1),
        (2, 1),
    ],
)
def test_progress_event_rejects_invalid_units(
    current: int | None,
    total: int | None,
) -> None:
    with pytest.raises(ValidationError):
        ProgressEvent(
            stage=PipelineStage.TRANSLATE,
            state=ProgressState.PROGRESS,
            message="Translated source cues",
            current=current,
            total=total,
        )


def test_progress_units_require_progress_state() -> None:
    with pytest.raises(ValidationError, match="require the progress state"):
        ProgressEvent(
            stage=PipelineStage.TRANSLATE,
            state=ProgressState.COMPLETED,
            message="Translated source cues",
            current=1,
            total=1,
        )


def test_failed_progress_requires_structured_failure() -> None:
    with pytest.raises(ValidationError, match="requires a failure"):
        ProgressEvent(
            stage=PipelineStage.ACQUIRE,
            state=ProgressState.FAILED,
            message="Acquire subtitle",
        )
    with pytest.raises(ValidationError, match="requires the failed"):
        ProgressEvent(
            stage=PipelineStage.ACQUIRE,
            state=ProgressState.WARNING,
            message="Acquire subtitle",
            failure=StageFailure(
                kind=StageFailureKind.PROVIDER,
                code="provider-response",
                message="Provider response failed",
            ),
        )


def test_progress_event_exposes_canonical_stage_kind() -> None:
    event = ProgressEvent(
        stage=PipelineStage.MUX,
        state=ProgressState.COMPLETED,
        message="Mux translated subtitle",
    )

    assert event.stage_kind is StageKind.PACKAGE
    assert event.model_dump(mode="json")["stage_kind"] == "package"
    assert pipeline_stage_kind(PipelineStage.ALIGN) is StageKind.ALIGN
