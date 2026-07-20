from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("lingomux")
except PackageNotFoundError:
    __version__ = "0.1.0a1"

from lingomux.errors import LingoMuxError
from lingomux.manifest import read_manifest_schema
from lingomux.manifest_validation import (
    ManifestVerificationIssue,
    ManifestVerificationReport,
    verify_manifest,
)
from lingomux.pipeline import run_embedded_subtitle_pipeline
from lingomux.planning import plan_pipeline
from lingomux.speech_pipeline import run_speech_subtitle_pipeline

__all__ = [
    "LingoMuxError",
    "ManifestVerificationIssue",
    "ManifestVerificationReport",
    "__version__",
    "plan_pipeline",
    "read_manifest_schema",
    "run_embedded_subtitle_pipeline",
    "run_speech_subtitle_pipeline",
    "verify_manifest",
]
