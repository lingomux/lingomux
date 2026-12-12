from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("lingomux")
except PackageNotFoundError:
    __version__ = "0.1.0a1"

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
    StageEvidence,
    StageEvidenceValue,
    StageFailure,
    StageFailureKind,
    StageKind,
    StageProgress,
    StageRecord,
    StageResource,
    StageResourceKind,
    StageState,
    failure_from_exception,
)

__all__ = [
    "LingoMuxError",
    "CheckpointArtifact",
    "CheckpointSource",
    "JobCheckpoint",
    "JobManifest",
    "JobStatus",
    "AutomaticBurnResult",
    "AutomaticBurnTimings",
    "AutomaticSubtitleSelection",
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
    "ManifestVerificationIssue",
    "ManifestVerificationReport",
    "ModelRecord",
    "ModelInventory",
    "build_model_record",
    "checkpoint_artifact",
    "checkpoint_source",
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
]
