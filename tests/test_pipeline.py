from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.manifest import JobManifest, JobStatus, ManifestPathMode
from lingomux.manifest_validation import verify_manifest
from lingomux.model_records import ModelRecord
from lingomux.pipeline import run_embedded_subtitle_pipeline
from lingomux.planning import PipelinePlan, PlanStep
from lingomux.stages import StageKind, StageState
from lingomux.translation import (
    TranslationBatch,
    TranslationResult,
    TranslationSettings,
    TranslationText,
    provider_contract_versions,
)


class UnusedProvider:
    name = "unused"

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        del batch
        raise AssertionError("Provider must not run for invalid pipeline settings")


class ReplacingProvider:
    name = "replacing"

    def __init__(self, source: Path, replacement: Path) -> None:
        self.source = source
        self.replacement = replacement

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        self.replacement.replace(self.source)
        return TranslationResult(
            translations=[
                TranslationText(cue_id=cue.cue_id, text="translated") for cue in batch.cues
            ]
        )


def model_records(name: str) -> tuple[ModelRecord, ...]:
    return (
        ModelRecord(
            role="translation",
            name=name,
            revision="translation-revision-1",
            sha256="a" * 64,
            license="LicenseRef-Fixture-Translation",
        ),
    )


def test_provider_contract_versions_read_optional_metadata() -> None:
    class VersionedProvider(UnusedProvider):
        prompt_version = " prompt-v2 "
        response_schema_version = "result-v3"

    assert provider_contract_versions(VersionedProvider()) == ("prompt-v2", "result-v3")
    assert provider_contract_versions(UnusedProvider()) == ("unspecified", "unspecified")


def test_pipeline_rejects_an_empty_manifest_path_salt(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="salt cannot be empty"):
        run_embedded_subtitle_pipeline(
            tmp_path / "missing.mkv",
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=UnusedProvider(),
            model_name="unused",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=model_records("unused"),
            manifest_path_privacy=ManifestPathMode.SALTED,
            manifest_path_salt=b"",
        )


def test_pipeline_rejects_a_salt_for_nonsalted_paths(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="requires salted"):
        run_embedded_subtitle_pipeline(
            tmp_path / "missing.mkv",
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=UnusedProvider(),
            model_name="unused",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=model_records("unused"),
            manifest_path_salt=b"not used",
        )


@pytest.mark.parametrize("decode_seconds", [float("nan"), float("inf"), float("-inf"), -1.0])
def test_pipeline_rejects_invalid_decode_seconds(
    decode_seconds: float,
    tmp_path: Path,
) -> None:
    with pytest.raises(InvalidInputError, match="finite nonnegative"):
        run_embedded_subtitle_pipeline(
            tmp_path / "missing.mkv",
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=UnusedProvider(),
            model_name="unused",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=model_records("unused"),
            decode_seconds=decode_seconds,
        )


@pytest.mark.parametrize(
    ("source_language", "target_language", "settings", "message"),
    [
        (
            "en",
            "fa",
            TranslationSettings(source_language="de", target_language="fa"),
            "source language",
        ),
        (
            "en",
            "fa",
            TranslationSettings(source_language="en", target_language="de"),
            "target language",
        ),
    ],
)
def test_pipeline_rejects_language_setting_mismatch(
    source_language: str,
    target_language: str,
    settings: TranslationSettings,
    message: str,
    tmp_path: Path,
) -> None:
    with pytest.raises(InvalidInputError, match=message):
        run_embedded_subtitle_pipeline(
            tmp_path / "missing.mkv",
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language=source_language,
            target_language=target_language,
            title="Persian",
            provider=UnusedProvider(),
            model_name="unused",
            settings=settings,
            model_records=model_records("unused"),
        )


def test_pipeline_rejects_an_empty_title_before_media_work(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="title cannot be empty"):
        run_embedded_subtitle_pipeline(
            tmp_path / "missing.mkv",
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language="en",
            target_language="fa",
            title="  ",
            provider=UnusedProvider(),
            model_name="unused",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=model_records("unused"),
        )


def test_pipeline_rejects_a_control_character_in_title(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="control characters"):
        run_embedded_subtitle_pipeline(
            tmp_path / "missing.mkv",
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language="en",
            target_language="fa",
            title="Persian\0track",
            provider=UnusedProvider(),
            model_name="unused",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=model_records("unused"),
        )


def test_pipeline_rejects_a_nonrunnable_media_plan(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    def fake_plan(
        _media: Path,
        *,
        target_language: str,
        source_language: str | None,
        source_stream_index: int | None,
    ) -> PipelinePlan:
        del target_language, source_language, source_stream_index
        return PipelinePlan(
            media=str(tmp_path / "source.mp4"),
            target_language="fa",
            source_kind="embedded-text",
            source_stream_index=2,
            source_language="en",
            output=str(tmp_path / "output.mkv"),
            ready_to_run=False,
            steps=[
                PlanStep(
                    name="mux",
                    detail="Convert stream 2 (mov_text) before Matroska packaging",
                    status="planned",
                )
            ],
        )

    monkeypatch.setattr(
        "lingomux.pipeline.plan_pipeline",
        fake_plan,
    )

    with pytest.raises(InvalidInputError, match="mov_text"):
        run_embedded_subtitle_pipeline(
            tmp_path / "source.mp4",
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=UnusedProvider(),
            model_name="unused",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=model_records("unused"),
        )


def test_pipeline_stops_when_translation_model_record_is_missing(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    manifest_path = tmp_path / "output.json"
    source.write_bytes(b"media")

    with pytest.raises(InvalidInputError, match="Missing model records for roles: translation"):
        run_embedded_subtitle_pipeline(
            source,
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=manifest_path,
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=UnusedProvider(),
            model_name="unused",
            settings=TranslationSettings(source_language="en", target_language="fa"),
        )

    manifest = JobManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    assert manifest.status is JobStatus.FAILED
    assert manifest.models == ()
    assert manifest.stages[-1].stage is StageKind.INSPECT


def test_pipeline_lints_source_before_provider_work(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    (tmp_path / "source.mkv").write_bytes(b"media")

    def fake_plan(
        _media: Path,
        *,
        target_language: str,
        source_language: str | None,
        source_stream_index: int | None,
    ) -> PipelinePlan:
        del target_language, source_language, source_stream_index
        return PipelinePlan(
            media=str(tmp_path / "source.mkv"),
            target_language="fa",
            source_kind="embedded-text",
            source_stream_index=2,
            source_language="en",
            output=str(tmp_path / "output.mkv"),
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
            "1\n00:00:00,000 --> 00:00:02,000\nFirst\n\n2\n00:00:01,000 --> 00:00:03,000\nSecond\n",
            encoding="utf-8",
        )
        return output

    monkeypatch.setattr("lingomux.pipeline.plan_pipeline", fake_plan)
    monkeypatch.setattr("lingomux.pipeline.extract_subtitle", fake_extract)

    with pytest.raises(InvalidInputError, match="Source subtitle has 1 blocking"):
        run_embedded_subtitle_pipeline(
            tmp_path / "source.mkv",
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=UnusedProvider(),
            model_name="unused",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=model_records("unused"),
        )

    manifest_path = tmp_path / "output.json"
    manifest = JobManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    assert manifest.status is JobStatus.FAILED
    assert manifest.models == model_records("unused")
    assert [stage.stage for stage in manifest.stages] == [StageKind.INSPECT, StageKind.EXTRACT]
    assert manifest.stages[-1].state is StageState.FAILED
    assert manifest.failure == manifest.stages[-1].failure
    assert manifest.failure is not None
    assert manifest.failure.recovery is not None
    assert verify_manifest(manifest_path).passed


def test_pipeline_rejects_source_replacement_after_extraction(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    source = tmp_path / "source.mkv"
    replacement = tmp_path / "replacement.mkv"
    source.write_bytes(b"original media")
    replacement.write_bytes(b"replacement media")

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
            output=str(tmp_path / "output.mkv"),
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
            "1\n00:00:00,000 --> 00:00:01,000\nOriginal dialogue\n",
            encoding="utf-8",
        )
        return output

    monkeypatch.setattr("lingomux.pipeline.plan_pipeline", fake_plan)
    monkeypatch.setattr("lingomux.pipeline.extract_subtitle", fake_extract)

    with pytest.raises(InvalidInputError, match="Source media changed"):
        run_embedded_subtitle_pipeline(
            source,
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=ReplacingProvider(source, replacement),
            model_name="test",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=model_records("test"),
            manifest_path_privacy=ManifestPathMode.SALTED,
            manifest_path_salt=b"failure manifest salt",
        )

    assert source.read_bytes() == b"replacement media"
    assert not (tmp_path / "output.mkv").exists()
    manifest = JobManifest.model_validate_json(
        (tmp_path / "output.json").read_text(encoding="utf-8")
    )
    assert manifest.path_privacy_mode is ManifestPathMode.SALTED
    assert manifest.models == model_records("test")
    assert manifest.inputs[0].path.startswith("sha256:")
    assert source.name not in manifest.inputs[0].path
