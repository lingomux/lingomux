from __future__ import annotations

import os
import signal
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from secrets import token_hex
from threading import RLock, Thread
from time import sleep

from lingomux.errors import InvalidInputError, sanitize_external_text
from lingomux.languages import normalize_language_tag
from lingomux.studio.models import (
    CommandDefinition,
    CommandPreview,
    CommandRequest,
    CommandValueKind,
    JobStatus,
    StudioArtifact,
    StudioJobRequest,
    StudioJobSnapshot,
)
from lingomux.studio.preview import preview_command
from lingomux.studio.risks import active_command_risks
from lingomux.studio.workspace import StudioWorkspace, validate_workspace_request

MAXIMUM_LOG_BYTES = 1_000_000


@dataclass(frozen=True, slots=True)
class _ExpectedOutput:
    path: Path
    previous_marker: tuple[int, int, int, int] | None


@dataclass(slots=True)
class _JobRecord:
    job_id: str
    sequence: int
    request: StudioJobRequest
    preview: CommandPreview
    created_at: datetime
    status: JobStatus = JobStatus.QUEUED
    started_at: datetime | None = None
    finished_at: datetime | None = None
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    output_truncated: bool = False
    failure: str | None = None
    expected_outputs: tuple[_ExpectedOutput, ...] = field(default=(), repr=False)
    artifacts: tuple[StudioArtifact, ...] = ()
    future: Future[None] | None = field(default=None, repr=False)
    process: subprocess.Popen[bytes] | None = field(default=None, repr=False)


class StudioJobManager:
    def __init__(
        self,
        catalog: tuple[CommandDefinition, ...],
        workspace: StudioWorkspace,
        *,
        command_prefix: tuple[str, ...] | None = None,
        maximum_workers: int = 2,
        maximum_history: int = 100,
    ) -> None:
        if maximum_workers < 1 or maximum_workers > 16:
            raise ValueError("Studio worker count must be between 1 and 16")
        if maximum_history < 1 or maximum_history > 10_000:
            raise ValueError("Studio history limit must be between 1 and 10000")
        self._catalog = catalog
        self._workspace = workspace
        self._command_prefix = command_prefix or (sys.executable, "-I", "-m", "lingomux")
        self._executor = ThreadPoolExecutor(
            max_workers=maximum_workers,
            thread_name_prefix="lingomux",
        )
        self._lock = RLock()
        self._jobs: dict[str, _JobRecord] = {}
        self._next_sequence = 0
        self._maximum_history = maximum_history
        self._closed = False

    def submit(self, request: StudioJobRequest) -> StudioJobSnapshot:
        with self._lock:
            if self._closed:
                raise InvalidInputError("Studio job manager is closed")
        operation = validate_workspace_request(
            self._catalog,
            request.operation,
            self._workspace,
        )
        active_risks = active_command_risks(self._catalog, operation)
        acknowledged = set(request.acknowledged_risks)
        missing = sorted(risk.kind.value for risk in active_risks if risk.kind not in acknowledged)
        if missing:
            raise InvalidInputError(f"Studio acknowledgement required: {', '.join(missing)}")
        validated = StudioJobRequest(
            operation=operation,
            acknowledged_risks=request.acknowledged_risks,
        )
        preview = preview_command(self._catalog, operation)
        expected_outputs = _expected_output_paths(self._catalog, operation, self._workspace)
        with self._lock:
            if self._closed:
                raise InvalidInputError("Studio job manager is closed")
            self._prune_history()
            if len(self._jobs) >= self._maximum_history:
                raise InvalidInputError("Studio job history is full while jobs are active")
            self._next_sequence += 1
            record = _JobRecord(
                job_id=token_hex(16),
                sequence=self._next_sequence,
                request=validated,
                preview=preview,
                created_at=datetime.now(UTC),
                expected_outputs=expected_outputs,
            )
            self._jobs[record.job_id] = record
            record.future = self._executor.submit(self._run, record.job_id)
            return self._snapshot(record)

    def get(self, job_id: str) -> StudioJobSnapshot:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                raise InvalidInputError("Studio job was not found")
            return self._snapshot(record)

    def list(self) -> tuple[StudioJobSnapshot, ...]:
        with self._lock:
            records = sorted(self._jobs.values(), key=lambda item: item.sequence, reverse=True)
            return tuple(self._snapshot(record) for record in records)

    def cancel(self, job_id: str) -> StudioJobSnapshot:
        process: subprocess.Popen[bytes] | None = None
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                raise InvalidInputError("Studio job was not found")
            if record.status in {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED}:
                return self._snapshot(record)
            if record.status is JobStatus.QUEUED and record.future is not None:
                if record.future.cancel():
                    record.status = JobStatus.CANCELLED
                    record.finished_at = datetime.now(UTC)
                    return self._snapshot(record)
            record.status = JobStatus.CANCEL_REQUESTED
            process = record.process
            snapshot = self._snapshot(record)
        if process is not None:
            _request_process_stop(process)
        return snapshot

    def wait(self, job_id: str, *, timeout: float | None = None) -> StudioJobSnapshot:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                raise InvalidInputError("Studio job was not found")
            future = record.future
        if future is not None:
            try:
                future.result(timeout=timeout)
            except CancelledError:
                pass
        return self.get(job_id)

    def close(self, *, wait: bool = True) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            active_jobs = tuple(
                record.job_id
                for record in self._jobs.values()
                if record.status not in {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED}
            )
        for job_id in active_jobs:
            self.cancel(job_id)
        self._executor.shutdown(wait=wait, cancel_futures=True)

    def _run(self, job_id: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            if _cancel_requested(record):
                record.status = JobStatus.CANCELLED
                record.finished_at = datetime.now(UTC)
                return
            record.status = JobStatus.RUNNING
            record.started_at = datetime.now(UTC)
            command = (*self._command_prefix, *record.preview.arguments)
        try:
            process = subprocess.Popen(
                command,
                cwd=self._workspace.root,
                env=_job_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=_creation_flags(),
                start_new_session=os.name != "nt",
            )
        except OSError as error:
            with self._lock:
                record.status = JobStatus.FAILED
                record.finished_at = datetime.now(UTC)
                record.failure = sanitize_external_text(str(error))
            return
        with self._lock:
            record.process = process
            cancel_requested = _cancel_requested(record)
        if cancel_requested:
            _request_process_stop(process)
        stdout = bytearray()
        stderr = bytearray()
        stdout_truncated = [False]
        stderr_truncated = [False]
        stdout_update: Callable[[bytearray, bool], None] = partial(
            self._update_stream,
            job_id,
            "stdout",
        )
        stderr_update: Callable[[bytearray, bool], None] = partial(
            self._update_stream,
            job_id,
            "stderr",
        )
        stdout_thread = Thread(
            target=_consume_stream,
            args=(process.stdout, stdout, stdout_truncated, stdout_update),
            daemon=True,
        )
        stderr_thread = Thread(
            target=_consume_stream,
            args=(process.stderr, stderr, stderr_truncated, stderr_update),
            daemon=True,
        )
        stdout_thread.start()
        stderr_thread.start()
        exit_code = process.wait()
        stdout_thread.join()
        stderr_thread.join()
        stdout_text = _clean_log(stdout)
        stderr_text = _clean_log(stderr)
        with self._lock:
            record.process = None
            record.exit_code = exit_code
            record.stdout = stdout_text
            record.stderr = stderr_text
            record.output_truncated = stdout_truncated[0] or stderr_truncated[0]
            record.finished_at = datetime.now(UTC)
            if _cancel_requested(record):
                record.status = JobStatus.CANCELLED
                record.failure = None
            elif exit_code == 0:
                record.status = JobStatus.SUCCEEDED
                record.artifacts = _output_artifacts(record.expected_outputs, self._workspace)
            else:
                record.status = JobStatus.FAILED
                record.failure = _failure_message(stderr_text, exit_code)

    def _update_stream(
        self,
        job_id: str,
        stream_name: str,
        content: bytearray,
        truncated: bool,
    ) -> None:
        text = _clean_log(content)
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return
            if stream_name == "stdout":
                record.stdout = text
            else:
                record.stderr = text
            record.output_truncated = record.output_truncated or truncated

    @staticmethod
    def _snapshot(record: _JobRecord) -> StudioJobSnapshot:
        return StudioJobSnapshot(
            job_id=record.job_id,
            status=record.status,
            operation=record.request.operation,
            preview=record.preview,
            created_at=record.created_at,
            started_at=record.started_at,
            finished_at=record.finished_at,
            exit_code=record.exit_code,
            stdout=record.stdout,
            stderr=record.stderr,
            output_truncated=record.output_truncated,
            failure=record.failure,
            artifacts=record.artifacts,
        )

    def _prune_history(self) -> None:
        terminal = {JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED}
        completed = sorted(
            (record for record in self._jobs.values() if record.status in terminal),
            key=lambda item: item.sequence,
        )
        while len(self._jobs) >= self._maximum_history and completed:
            removed = completed.pop(0)
            del self._jobs[removed.job_id]


def _consume_stream(
    stream: subprocess.Popen[bytes] | object,
    output: bytearray,
    truncated: list[bool],
    update: Callable[[bytearray, bool], None] | None = None,
) -> None:
    reader = getattr(stream, "read1", None) or getattr(stream, "read", None)
    if not callable(reader):
        return
    while True:
        block = reader(64 * 1024)
        if not isinstance(block, bytes) or not block:
            break
        remaining = MAXIMUM_LOG_BYTES - len(output)
        if remaining > 0:
            output.extend(block[:remaining])
        if len(block) > remaining:
            truncated[0] = True
        if update is not None:
            update(output, truncated[0])


def _expected_output_paths(
    catalog: tuple[CommandDefinition, ...],
    request: CommandRequest,
    workspace: StudioWorkspace,
) -> tuple[_ExpectedOutput, ...]:
    definition = next(command for command in catalog if command.name == request.command)
    outputs: list[Path] = []
    for descriptor in definition.fields:
        if descriptor.value_kind is not CommandValueKind.PATH or descriptor.path_exists:
            continue
        value = request.values.get(descriptor.name)
        if isinstance(value, str) and value:
            outputs.append(workspace.resolve(value))
        elif isinstance(value, list):
            outputs.extend(
                workspace.resolve(item) for item in value if isinstance(item, str) and item
            )
    outputs.extend(_implicit_output_paths(request, workspace))
    return tuple(
        _ExpectedOutput(path=path, previous_marker=_file_marker(path))
        for path in dict.fromkeys(outputs)
    )


def _implicit_output_paths(
    request: CommandRequest,
    workspace: StudioWorkspace,
) -> tuple[Path, ...]:
    output_value = request.values.get("output")
    if not isinstance(output_value, str) or not output_value:
        return ()
    output = workspace.resolve(output_value)
    if request.command == "run":
        paths: list[Path] = []
        if not request.values.get("subtitle_output"):
            paths.append(output.with_suffix(".srt"))
        if not request.values.get("manifest_output"):
            paths.append(output.with_suffix(".lingomux.json"))
        return tuple(paths)
    if request.command == "speech":
        paths = []
        if not request.values.get("subtitle_output"):
            paths.append(output.with_suffix(".srt"))
        source_language = request.values.get("source_language")
        if not request.values.get("transcription_output") and isinstance(source_language, str):
            normalized = normalize_language_tag(source_language).replace("-", ".")
            paths.append(output.with_suffix(f".{normalized}.srt"))
        return tuple(paths)
    return ()


def _output_artifacts(
    outputs: tuple[_ExpectedOutput, ...],
    workspace: StudioWorkspace,
) -> tuple[StudioArtifact, ...]:
    artifacts: list[StudioArtifact] = []
    for expected in outputs:
        output = expected.path
        marker = _file_marker(output)
        if marker is None or marker == expected.previous_marker:
            continue
        artifacts.append(
            StudioArtifact(
                path=workspace.relative(output),
                name=output.name,
                size_bytes=marker[2],
                suffix=output.suffix.casefold(),
                device=marker[0],
                file_id=marker[1],
                modified_ns=marker[3],
            )
        )
    return tuple(artifacts)


def _file_marker(path: Path) -> tuple[int, int, int, int] | None:
    try:
        status = path.stat()
    except OSError:
        return None
    if not path.is_file():
        return None
    return (status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns)


def _cancel_requested(record: _JobRecord) -> bool:
    return record.status is JobStatus.CANCEL_REQUESTED


def _clean_log(content: bytearray) -> str:
    decoded = bytes(content).decode("utf-8", errors="replace")
    return "\n".join(sanitize_external_text(line, limit=10_000) for line in decoded.splitlines())


def _failure_message(stderr: str, exit_code: int) -> str:
    lines = [line for line in stderr.splitlines() if line]
    if lines:
        return sanitize_external_text(lines[-1])
    return f"Command exited with code {exit_code}"


def _job_environment() -> dict[str, str]:
    environment = dict(os.environ)
    environment["NO_COLOR"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONUNBUFFERED"] = "1"
    return environment


def _creation_flags() -> int:
    if os.name != "nt":
        return 0
    return _subprocess_creation_flag("CREATE_NO_WINDOW") | _subprocess_creation_flag(
        "CREATE_NEW_PROCESS_GROUP"
    )


def _subprocess_creation_flag(name: str) -> int:
    value = getattr(subprocess, name, 0)
    return value if isinstance(value, int) else 0


def _request_process_stop(process: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        _stop_windows_process_tree(process.pid, force=False)
        Thread(target=_kill_after_grace, args=(process,), daemon=True).start()
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except OSError:
        return
    Thread(target=_kill_after_grace, args=(process,), daemon=True).start()


def _kill_after_grace(process: subprocess.Popen[bytes], grace_seconds: float = 2.0) -> None:
    deadline_checks = max(1, round(grace_seconds / 0.05))
    for _ in range(deadline_checks):
        if process.poll() is not None:
            return
        sleep(0.05)
    if os.name == "nt":
        _stop_windows_process_tree(process.pid, force=True)
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        return


def _stop_windows_process_tree(process_id: int, *, force: bool) -> None:
    command = ["taskkill", "/PID", str(process_id), "/T"]
    if force:
        command.append("/F")
    try:
        subprocess.run(
            command,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_subprocess_creation_flag("CREATE_NO_WINDOW"),
        )
    except OSError:
        return
