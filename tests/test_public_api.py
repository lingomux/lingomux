from importlib.resources import files

import lingomux
from lingomux.automatic import (
    AutomaticBurnResult,
    AutomaticBurnTimings,
    AutomaticSubtitleSelection,
    burn_automatically,
    find_local_subtitle,
    select_embedded_subtitle,
)
from lingomux.errors import LingoMuxError
from lingomux.job_state import (
    CheckpointArtifact,
    CheckpointSource,
    JobCheckpoint,
    checkpoint_artifact,
    checkpoint_source,
    job_configuration_sha256,
    read_job_checkpoint,
    validate_checkpoint_artifact,
    validate_checkpoint_source,
    write_job_checkpoint,
)
from lingomux.manifest import (
    JobManifest,
    JobStatus,
    read_job_manifest_schema,
    read_manifest_schema,
    write_job_manifest,
)
from lingomux.manifest_migration import (
    migrate_manifest_file,
    migrate_manifest_v3,
    read_manifest_v3,
)
from lingomux.manifest_validation import (
    ManifestVerificationIssue,
    ManifestVerificationReport,
    verify_manifest,
)
from lingomux.media import TrackValidationReport, validate_subtitle_track
from lingomux.model_records import (
    ModelInventory,
    ModelRecord,
    build_model_record,
    model_artifact_sha256,
    read_model_inventory,
    read_model_inventory_schema,
    require_model_records,
    require_selected_model,
    write_model_inventory,
)
from lingomux.pipeline import run_embedded_subtitle_pipeline
from lingomux.planning import plan_pipeline
from lingomux.progress import (
    PipelineStage,
    ProgressCallback,
    ProgressEvent,
    ProgressState,
    pipeline_stage_kind,
)
from lingomux.speech_pipeline import run_speech_subtitle_pipeline
from lingomux.stage_journal import StageJournal, StageRecordCallback
from lingomux.stages import (
    StageFailure,
    StageKind,
    StageRecord,
    StageResource,
    StageState,
    failure_from_exception,
)


def test_package_ships_typing_marker() -> None:
    marker = files("lingomux").joinpath("py.typed")

    assert marker.is_file()


def test_top_level_exports_supported_workflows() -> None:
    assert lingomux.AutomaticBurnResult is AutomaticBurnResult
    assert lingomux.AutomaticBurnTimings is AutomaticBurnTimings
    assert lingomux.AutomaticSubtitleSelection is AutomaticSubtitleSelection
    assert lingomux.burn_automatically is burn_automatically
    assert lingomux.find_local_subtitle is find_local_subtitle
    assert lingomux.select_embedded_subtitle is select_embedded_subtitle
    assert lingomux.LingoMuxError is LingoMuxError
    assert lingomux.CheckpointArtifact is CheckpointArtifact
    assert lingomux.CheckpointSource is CheckpointSource
    assert lingomux.JobCheckpoint is JobCheckpoint
    assert lingomux.checkpoint_artifact is checkpoint_artifact
    assert lingomux.checkpoint_source is checkpoint_source
    assert lingomux.job_configuration_sha256 is job_configuration_sha256
    assert lingomux.read_job_checkpoint is read_job_checkpoint
    assert lingomux.validate_checkpoint_artifact is validate_checkpoint_artifact
    assert lingomux.validate_checkpoint_source is validate_checkpoint_source
    assert lingomux.write_job_checkpoint is write_job_checkpoint
    assert lingomux.migrate_manifest_file is migrate_manifest_file
    assert lingomux.migrate_manifest_v3 is migrate_manifest_v3
    assert lingomux.read_manifest_v3 is read_manifest_v3
    assert lingomux.JobManifest is JobManifest
    assert lingomux.JobStatus is JobStatus
    assert lingomux.ManifestVerificationIssue is ManifestVerificationIssue
    assert lingomux.ManifestVerificationReport is ManifestVerificationReport
    assert lingomux.ModelRecord is ModelRecord
    assert lingomux.ModelInventory is ModelInventory
    assert lingomux.build_model_record is build_model_record
    assert lingomux.model_artifact_sha256 is model_artifact_sha256
    assert lingomux.plan_pipeline is plan_pipeline
    assert lingomux.PipelineStage is PipelineStage
    assert lingomux.ProgressCallback is ProgressCallback
    assert lingomux.ProgressEvent is ProgressEvent
    assert lingomux.ProgressState is ProgressState
    assert lingomux.StageFailure is StageFailure
    assert lingomux.StageKind is StageKind
    assert lingomux.StageJournal is StageJournal
    assert lingomux.StageRecord is StageRecord
    assert lingomux.StageRecordCallback is StageRecordCallback
    assert lingomux.StageResource is StageResource
    assert lingomux.StageState is StageState
    assert lingomux.failure_from_exception is failure_from_exception
    assert lingomux.pipeline_stage_kind is pipeline_stage_kind
    assert lingomux.run_embedded_subtitle_pipeline is run_embedded_subtitle_pipeline
    assert lingomux.run_speech_subtitle_pipeline is run_speech_subtitle_pipeline
    assert lingomux.verify_manifest is verify_manifest
    assert lingomux.read_manifest_schema is read_manifest_schema
    assert lingomux.read_job_manifest_schema is read_job_manifest_schema
    assert lingomux.require_model_records is require_model_records
    assert lingomux.require_selected_model is require_selected_model
    assert lingomux.read_model_inventory is read_model_inventory
    assert lingomux.read_model_inventory_schema is read_model_inventory_schema
    assert lingomux.write_job_manifest is write_job_manifest
    assert lingomux.write_model_inventory is write_model_inventory
    assert set(lingomux.__all__) == {
        "LingoMuxError",
        "CheckpointArtifact",
        "CheckpointSource",
        "JobCheckpoint",
        "JobManifest",
        "JobStatus",
        "AutomaticBurnResult",
        "AutomaticBurnTimings",
        "AutomaticSubtitleSelection",
        "ManifestVerificationIssue",
        "ManifestVerificationReport",
        "ModelRecord",
        "ModelInventory",
        "build_model_record",
        "checkpoint_artifact",
        "checkpoint_source",
        "PipelineStage",
        "ProgressCallback",
        "ProgressEvent",
        "ProgressState",
        "StageEvidence",
        "StageEvidenceValue",
        "StageFailure",
        "StageFailureKind",
        "StageKind",
        "StageJournal",
        "StageProgress",
        "StageRecord",
        "StageRecordCallback",
        "StageResource",
        "StageResourceKind",
        "StageState",
        "failure_from_exception",
        "pipeline_stage_kind",
        "__version__",
        "burn_automatically",
        "find_local_subtitle",
        "model_artifact_sha256",
        "job_configuration_sha256",
        "migrate_manifest_file",
        "migrate_manifest_v3",
        "plan_pipeline",
        "read_manifest_schema",
        "read_job_manifest_schema",
        "read_job_checkpoint",
        "read_manifest_v3",
        "read_model_inventory",
        "read_model_inventory_schema",
        "require_model_records",
        "require_selected_model",
        "run_embedded_subtitle_pipeline",
        "run_speech_subtitle_pipeline",
        "select_embedded_subtitle",
        "verify_manifest",
        "validate_checkpoint_artifact",
        "validate_checkpoint_source",
        "write_job_checkpoint",
        "write_job_manifest",
        "write_model_inventory",
    }


def test_media_package_exports_track_validation() -> None:
    from lingomux import media

    assert media.TrackValidationReport is TrackValidationReport
    assert media.validate_subtitle_track is validate_subtitle_track
    assert "TrackValidationReport" in media.__all__
    assert "validate_subtitle_track" in media.__all__
