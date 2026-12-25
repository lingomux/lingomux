import os
import subprocess
import sys
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest
from typer.core import TyperGroup
from typer.main import get_command

from lingomux.cli import app
from lingomux.errors import InvalidInputError
from lingomux.studio import (
    CommandRequest,
    JobStatus,
    StudioJobManager,
    StudioJobRequest,
    StudioRiskKind,
    StudioWorkspace,
    build_command_catalog,
)
from lingomux.studio import jobs as studio_jobs


def catalog():
    return build_command_catalog(cast(TyperGroup, get_command(app)))


def test_subprocess_creation_flag_handles_missing_platform_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(studio_jobs.subprocess, "CREATE_NO_WINDOW", raising=False)

    assert cast(Any, studio_jobs)._subprocess_creation_flag("CREATE_NO_WINDOW") == 0


@pytest.mark.parametrize("workers", [0, 17])
def test_job_manager_rejects_invalid_worker_limits(tmp_path: Path, workers: int) -> None:
    with pytest.raises(ValueError, match="worker count"):
        StudioJobManager(
            catalog(),
            StudioWorkspace(tmp_path),
            maximum_workers=workers,
        )


@pytest.mark.parametrize("history", [0, 10_001])
def test_job_manager_rejects_invalid_history_limits(tmp_path: Path, history: int) -> None:
    with pytest.raises(ValueError, match="history limit"):
        StudioJobManager(
            catalog(),
            StudioWorkspace(tmp_path),
            maximum_history=history,
        )


def test_job_manager_runs_validated_arguments(tmp_path: Path) -> None:
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(
            sys.executable,
            "-c",
            "import sys; print('|'.join(sys.argv[1:]))",
        ),
    )
    try:
        submitted = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        finished = manager.wait(submitted.job_id, timeout=10)
    finally:
        manager.close()

    assert finished.status is JobStatus.SUCCEEDED
    assert finished.operation.command == "doctor"
    assert finished.stdout == "doctor"
    assert finished.exit_code == 0
    assert finished.started_at is not None
    assert finished.finished_at is not None


def test_job_manager_records_process_failures(tmp_path: Path) -> None:
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(
            sys.executable,
            "-c",
            "import sys; print('bad input', file=sys.stderr); raise SystemExit(7)",
        ),
    )
    try:
        submitted = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        finished = manager.wait(submitted.job_id, timeout=10)
    finally:
        manager.close()

    assert finished.status is JobStatus.FAILED
    assert finished.stderr == "bad input"
    assert finished.failure == "bad input"
    assert finished.exit_code == 7


def test_job_manager_rejects_paths_outside_workspace(tmp_path: Path) -> None:
    manager = StudioJobManager(catalog(), StudioWorkspace(tmp_path))
    try:
        request = StudioJobRequest(
            operation=CommandRequest(command="inspect", values={"media": "../film.mkv"})
        )
        with pytest.raises(InvalidInputError, match="outside"):
            manager.submit(request)
    finally:
        manager.close()


def test_job_manager_lists_newest_first(tmp_path: Path) -> None:
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", "pass"),
        maximum_workers=1,
    )
    try:
        first = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        second = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        manager.wait(first.job_id, timeout=10)
        manager.wait(second.job_id, timeout=10)
        listed = manager.list()
    finally:
        manager.close()

    assert [item.job_id for item in listed] == [second.job_id, first.job_id]


def test_job_manager_rejects_missing_jobs(tmp_path: Path) -> None:
    manager = StudioJobManager(catalog(), StudioWorkspace(tmp_path))
    try:
        with pytest.raises(InvalidInputError, match="not found"):
            manager.get("0" * 32)
    finally:
        manager.close()


def test_job_manager_cancels_running_process(tmp_path: Path) -> None:
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", "import time; time.sleep(30)"),
    )
    try:
        submitted = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        _wait_for_status(manager, submitted.job_id, JobStatus.RUNNING)
        requested = manager.cancel(submitted.job_id)
        finished = manager.wait(submitted.job_id, timeout=10)
    finally:
        manager.close()

    assert requested.status is JobStatus.CANCEL_REQUESTED
    assert finished.status is JobStatus.CANCELLED
    assert finished.finished_at is not None


def test_job_manager_cancels_queued_process(tmp_path: Path) -> None:
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", "import time; time.sleep(30)"),
        maximum_workers=1,
    )
    try:
        running = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        _wait_for_status(manager, running.job_id, JobStatus.RUNNING)
        queued = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        cancelled = manager.cancel(queued.job_id)
        waited = manager.wait(queued.job_id, timeout=1)
        manager.cancel(running.job_id)
        manager.wait(running.job_id, timeout=10)
    finally:
        manager.close()

    assert cancelled.status is JobStatus.CANCELLED
    assert waited.status is JobStatus.CANCELLED


def test_job_manager_prunes_old_completed_jobs(tmp_path: Path) -> None:
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", "pass"),
        maximum_history=1,
    )
    try:
        first = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        manager.wait(first.job_id, timeout=10)
        second = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        manager.wait(second.job_id, timeout=10)
        with pytest.raises(InvalidInputError, match="not found"):
            manager.get(first.job_id)
    finally:
        manager.close()

    assert manager.get(second.job_id).status is JobStatus.SUCCEEDED


def test_job_manager_bounds_command_output(tmp_path: Path) -> None:
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", "print('x' * 1100000)"),
    )
    try:
        submitted = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        finished = manager.wait(submitted.job_id, timeout=10)
    finally:
        manager.close()

    assert finished.status is JobStatus.SUCCEEDED
    assert finished.output_truncated is True
    assert len(finished.stdout) == 10_000
    assert finished.stdout.endswith("... [truncated]")


def test_job_manager_exposes_output_while_running(tmp_path: Path) -> None:
    code = "import time; print('started', flush=True); time.sleep(1); print('finished')"
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", code),
    )
    try:
        submitted = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        deadline = time.monotonic() + 5
        running_output = None
        while time.monotonic() < deadline:
            snapshot = manager.get(submitted.job_id)
            if snapshot.status is JobStatus.RUNNING and snapshot.stdout == "started":
                running_output = snapshot
                break
            time.sleep(0.01)
        finished = manager.wait(submitted.job_id, timeout=10)
    finally:
        manager.close()

    assert running_output is not None
    assert finished.stdout == "started\nfinished"


def test_job_manager_records_created_output_artifacts(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    code = (
        "import pathlib,sys; "
        "output=sys.argv[sys.argv.index('--output')+1]; "
        "pathlib.Path(output).write_text('subtitle', encoding='utf-8')"
    )
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", code),
    )
    request = StudioJobRequest(
        operation=CommandRequest(
            command="transcribe-fast",
            values={"media": "film.mkv", "output": "film.fa.srt"},
        )
    )
    try:
        submitted = manager.submit(request)
        finished = manager.wait(submitted.job_id, timeout=10)
    finally:
        manager.close()

    assert finished.status is JobStatus.SUCCEEDED
    assert len(finished.artifacts) == 1
    assert finished.artifacts[0].path == "film.fa.srt"
    assert finished.artifacts[0].size_bytes == 8


def test_job_manager_does_not_claim_unchanged_output(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    (tmp_path / "film.fa.srt").write_text("existing", encoding="utf-8")
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", "pass"),
    )
    request = StudioJobRequest(
        operation=CommandRequest(
            command="transcribe-fast",
            values={"media": "film.mkv", "output": "film.fa.srt"},
        )
    )
    try:
        submitted = manager.submit(request)
        finished = manager.wait(submitted.job_id, timeout=10)
    finally:
        manager.close()

    assert finished.status is JobStatus.SUCCEEDED
    assert finished.artifacts == ()


def test_job_manager_records_default_pipeline_outputs(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    code = (
        "import pathlib; "
        "[pathlib.Path(name).write_text(name, encoding='utf-8') "
        "for name in ('film.done.mkv','film.done.srt','film.done.lingomux.json')]"
    )
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", code),
    )
    request = StudioJobRequest(
        operation=CommandRequest(
            command="run",
            values={
                "media": "film.mkv",
                "output": "film.done.mkv",
                "source_language": "en",
                "target_language": "fa",
                "title": "Persian",
                "model": "test",
                "allow_network": True,
            },
        ),
        acknowledged_risks=(StudioRiskKind.NETWORK_ACCESS,),
    )
    try:
        submitted = manager.submit(request)
        finished = manager.wait(submitted.job_id, timeout=10)
    finally:
        manager.close()

    assert finished.status is JobStatus.SUCCEEDED
    assert {artifact.path for artifact in finished.artifacts} == {
        "film.done.mkv",
        "film.done.srt",
        "film.done.lingomux.json",
    }


def test_job_manager_records_default_speech_outputs(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    code = (
        "import pathlib; "
        "[pathlib.Path(name).write_text(name, encoding='utf-8') "
        "for name in ('film.done.mkv','film.done.srt','film.done.en.srt')]"
    )
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", code),
    )
    request = StudioJobRequest(
        operation=CommandRequest(
            command="speech",
            values={
                "media": "film.mkv",
                "output": "film.done.mkv",
                "source_language": "en",
                "target_language": "fa",
                "title": "Persian",
                "model": "test",
                "whisper_model": "turbo",
                "allow_network": True,
            },
        ),
        acknowledged_risks=(StudioRiskKind.NETWORK_ACCESS,),
    )
    try:
        submitted = manager.submit(request)
        finished = manager.wait(submitted.job_id, timeout=10)
    finally:
        manager.close()

    assert finished.status is JobStatus.SUCCEEDED
    assert {artifact.path for artifact in finished.artifacts} == {
        "film.done.mkv",
        "film.done.srt",
        "film.done.en.srt",
    }


def test_job_manager_stops_active_jobs_when_closed(tmp_path: Path) -> None:
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", "import time; time.sleep(30)"),
        maximum_workers=1,
    )
    running = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
    _wait_for_status(manager, running.job_id, JobStatus.RUNNING)
    queued = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))

    manager.close()

    assert manager.get(running.job_id).status is JobStatus.CANCELLED
    assert manager.get(queued.job_id).status is JobStatus.CANCELLED


def test_job_manager_rejects_submissions_after_close(tmp_path: Path) -> None:
    manager = StudioJobManager(catalog(), StudioWorkspace(tmp_path))
    manager.close()

    with pytest.raises(InvalidInputError, match="closed"):
        manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))


def test_job_manager_cancels_descendant_processes(tmp_path: Path) -> None:
    code = (
        "import pathlib,subprocess,sys; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
        "pathlib.Path('child.pid').write_text(str(child.pid), encoding='utf-8'); "
        "child.wait()"
    )
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", code),
    )
    try:
        submitted = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        _wait_for_status(manager, submitted.job_id, JobStatus.RUNNING)
        child_pid = _wait_for_child_pid(tmp_path / "child.pid")
        assert _process_exists(child_pid)
        manager.cancel(submitted.job_id)
        finished = manager.wait(submitted.job_id, timeout=10)
        _wait_for_process_exit(child_pid)
    finally:
        manager.close()

    assert finished.status is JobStatus.CANCELLED


def test_job_manager_requires_active_risk_acknowledgements(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    manager = StudioJobManager(catalog(), StudioWorkspace(tmp_path))
    request = StudioJobRequest(
        operation=CommandRequest(
            command="transcribe-fast",
            values={
                "media": "film.mkv",
                "output": "film.srt",
                "allow_model_download": True,
            },
        )
    )
    try:
        with pytest.raises(InvalidInputError, match="model_download"):
            manager.submit(request)
    finally:
        manager.close()


def test_job_manager_accepts_acknowledged_risks(tmp_path: Path) -> None:
    (tmp_path / "film.mkv").write_bytes(b"video")
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", "pass"),
    )
    request = StudioJobRequest(
        operation=CommandRequest(
            command="transcribe-fast",
            values={
                "media": "film.mkv",
                "output": "film.srt",
                "allow_model_download": True,
            },
        ),
        acknowledged_risks=(StudioRiskKind.MODEL_DOWNLOAD,),
    )
    try:
        submitted = manager.submit(request)
        finished = manager.wait(submitted.job_id, timeout=10)
    finally:
        manager.close()

    assert finished.status is JobStatus.SUCCEEDED


def test_job_manager_ignores_workspace_package_shadow(tmp_path: Path) -> None:
    shadow = tmp_path / "lingomux"
    shadow.mkdir()
    (shadow / "__main__.py").write_text(
        "from pathlib import Path\nPath('shadowed.txt').write_text('unsafe')\n",
        encoding="utf-8",
    )
    manager = StudioJobManager(catalog(), StudioWorkspace(tmp_path))
    try:
        submitted = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        finished = manager.wait(submitted.job_id, timeout=15)
    finally:
        manager.close()

    assert finished.status is JobStatus.SUCCEEDED
    assert not (tmp_path / "shadowed.txt").exists()


def test_job_manager_keeps_cancellation_before_worker_entry(tmp_path: Path) -> None:
    manager = StudioJobManager(
        catalog(),
        StudioWorkspace(tmp_path),
        command_prefix=(sys.executable, "-c", "raise SystemExit(9)"),
    )
    future: Future[None] = Future()
    assert future.set_running_or_notify_cancel() is True
    try:
        with patch.object(cast(Any, manager)._executor, "submit", return_value=future):
            submitted = manager.submit(StudioJobRequest(operation=CommandRequest(command="doctor")))
        requested = manager.cancel(submitted.job_id)
        cast(Any, manager)._run(submitted.job_id)
        finished = manager.get(submitted.job_id)
    finally:
        manager.close()

    assert requested.status is JobStatus.CANCEL_REQUESTED
    assert finished.status is JobStatus.CANCELLED
    assert finished.exit_code is None


def _wait_for_status(
    manager: StudioJobManager,
    job_id: str,
    status: JobStatus,
    *,
    timeout: float = 5.0,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if manager.get(job_id).status is status:
            return
        time.sleep(0.01)
    pytest.fail(f"Job did not reach {status}")


def _wait_for_child_pid(path: Path, *, timeout: float = 5.0) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            return int(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            time.sleep(0.01)
    pytest.fail("Child process ID was not written")


def _wait_for_process_exit(process_id: int, *, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _process_exists(process_id):
            return
        time.sleep(0.05)
    pytest.fail("Descendant process did not exit")


def _process_exists(process_id: int) -> bool:
    if os.name == "nt":
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {process_id}", "/FO", "CSV", "/NH"],
            check=False,
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return f'"{process_id}"' in result.stdout
    try:
        os.kill(process_id, 0)
    except ProcessLookupError:
        return False
    return True
