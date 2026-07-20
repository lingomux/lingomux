from importlib.resources import files

import lingomux
from lingomux.errors import LingoMuxError
from lingomux.manifest import read_manifest_schema
from lingomux.manifest_validation import (
    ManifestVerificationIssue,
    ManifestVerificationReport,
    verify_manifest,
)
from lingomux.media import TrackValidationReport, validate_subtitle_track
from lingomux.pipeline import run_embedded_subtitle_pipeline
from lingomux.planning import plan_pipeline
from lingomux.progress import PipelineStage, ProgressCallback, ProgressEvent, ProgressState
from lingomux.speech_pipeline import run_speech_subtitle_pipeline


def test_package_ships_typing_marker() -> None:
    marker = files("lingomux").joinpath("py.typed")

    assert marker.is_file()


def test_top_level_exports_supported_workflows() -> None:
    assert lingomux.LingoMuxError is LingoMuxError
    assert lingomux.ManifestVerificationIssue is ManifestVerificationIssue
    assert lingomux.ManifestVerificationReport is ManifestVerificationReport
    assert lingomux.plan_pipeline is plan_pipeline
    assert lingomux.PipelineStage is PipelineStage
    assert lingomux.ProgressCallback is ProgressCallback
    assert lingomux.ProgressEvent is ProgressEvent
    assert lingomux.ProgressState is ProgressState
    assert lingomux.run_embedded_subtitle_pipeline is run_embedded_subtitle_pipeline
    assert lingomux.run_speech_subtitle_pipeline is run_speech_subtitle_pipeline
    assert lingomux.verify_manifest is verify_manifest
    assert lingomux.read_manifest_schema is read_manifest_schema
    assert set(lingomux.__all__) == {
        "LingoMuxError",
        "ManifestVerificationIssue",
        "ManifestVerificationReport",
        "PipelineStage",
        "ProgressCallback",
        "ProgressEvent",
        "ProgressState",
        "__version__",
        "plan_pipeline",
        "read_manifest_schema",
        "run_embedded_subtitle_pipeline",
        "run_speech_subtitle_pipeline",
        "verify_manifest",
    }


def test_media_package_exports_track_validation() -> None:
    from lingomux import media

    assert media.TrackValidationReport is TrackValidationReport
    assert media.validate_subtitle_track is validate_subtitle_track
    assert "TrackValidationReport" in media.__all__
    assert "validate_subtitle_track" in media.__all__
