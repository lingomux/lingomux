from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from lingomux.errors import ExternalToolError, InvalidInputError
from lingomux.process import run_command

PACKAGE_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
MODULE_PROBE = (
    "import importlib.metadata as m,importlib.util as u,json,sys;"
    "name=sys.argv[1];dist=sys.argv[2];"
    "print(json.dumps({'available':u.find_spec(name) is not None,"
    "'python':sys.version.split()[0],"
    "'package':m.version(dist) if u.find_spec(name) is not None else None}))"
)


class PythonModuleRuntime(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    executable: Path
    python_version: str = Field(min_length=1, max_length=100)
    package: str = Field(min_length=1, max_length=200)
    package_version: str = Field(min_length=1, max_length=200)


class _ProbePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available: bool
    python: str
    package: str | None


def probe_python_module(
    executable: Path,
    *,
    module: str,
    distribution: str,
    timeout_seconds: float = 10.0,
) -> PythonModuleRuntime | None:
    _validate_package_name(module, label="module")
    _validate_package_name(distribution, label="distribution")
    interpreter = executable.resolve()
    if not interpreter.is_file():
        raise InvalidInputError(f"Python executable does not exist: {interpreter}")
    try:
        result = run_command(
            (interpreter, "-c", MODULE_PROBE, module, distribution),
            timeout=timeout_seconds,
        )
        payload = _ProbePayload.model_validate(json.loads(result.stdout))
    except (ExternalToolError, json.JSONDecodeError, ValidationError) as error:
        raise InvalidInputError(f"Cannot inspect Python environment: {interpreter}") from error
    if not payload.available or payload.package is None:
        return None
    return PythonModuleRuntime(
        executable=interpreter,
        python_version=payload.python,
        package=distribution,
        package_version=payload.package,
    )


def _validate_package_name(value: str, *, label: str) -> None:
    if not PACKAGE_NAME.fullmatch(value):
        raise InvalidInputError(f"Python {label} name is invalid: {value!r}")
