from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("lingomux")
except PackageNotFoundError:
    __version__ = "0.1.0a1"

from lingomux.errors import LingoMuxError
from lingomux.pipeline import run_embedded_subtitle_pipeline
from lingomux.planning import plan_pipeline

__all__ = [
    "LingoMuxError",
    "__version__",
    "plan_pipeline",
    "run_embedded_subtitle_pipeline",
]
