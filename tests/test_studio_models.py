from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

from lingomux.studio import (
    CommandDefinition,
    CommandField,
    CommandFieldKind,
    CommandPreview,
    CommandRequest,
    CommandRisk,
    CommandValueKind,
    JobStatus,
    ShellKind,
    StudioArtifact,
    StudioJobRequest,
    StudioJobSnapshot,
    StudioRiskKind,
    StudioSession,
    StudioStatus,
)


def test_command_definition_serializes_typed_fields() -> None:
    definition = CommandDefinition(
        name="transcribe-fast",
        summary="Create a subtitle from speech.",
        fields=(
            CommandField(
                name="media",
                label="Media",
                field_kind=CommandFieldKind.ARGUMENT,
                value_kind=CommandValueKind.PATH,
                required=True,
                path_exists=True,
            ),
        ),
        capabilities=("ffmpeg", "ffprobe"),
    )

    assert definition.model_dump(mode="json")["fields"][0]["value_kind"] == "path"
    assert definition.fields[0].path_exists is True
    assert definition.capabilities == ("ffmpeg", "ffprobe")


def test_command_field_keeps_numeric_bounds() -> None:
    field = CommandField(
        name="threads",
        label="Threads",
        field_kind=CommandFieldKind.OPTION,
        value_kind=CommandValueKind.INTEGER,
        minimum=0,
        maximum=64,
        option="--threads",
    )

    assert (field.minimum, field.maximum) == (0, 64)


def test_command_request_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        CommandRequest(command="inspect", values={}, unexpected=True)  # type: ignore[call-arg]


def test_command_request_values_are_deeply_immutable() -> None:
    request = CommandRequest(
        command="inspect",
        values={
            "options": {"language": "fa"},
            "tracks": [1, 2],
        },
    )

    assert isinstance(request.values, Mapping)
    with pytest.raises(TypeError):
        cast(dict[str, object], request.values)["changed"] = True
    with pytest.raises(TypeError):
        cast(dict[str, object], request.values["options"])["language"] = "en"
    with pytest.raises(AttributeError):
        cast(list[object], request.values["tracks"]).append(3)
    assert request.model_dump(mode="json")["values"] == {
        "options": {"language": "fa"},
        "tracks": [1, 2],
    }


def test_command_names_reject_shell_syntax() -> None:
    with pytest.raises(ValidationError, match="string_pattern_mismatch"):
        CommandRequest(command="inspect; whoami")


def test_command_preview_keeps_argv_separate() -> None:
    preview = CommandPreview(
        command="inspect",
        arguments=("inspect", "film name.mkv"),
        shell=ShellKind.POWERSHELL,
        rendered="lingomux inspect 'film name.mkv'",
    )

    assert preview.arguments == ("inspect", "film name.mkv")


def test_job_snapshot_serializes_state() -> None:
    operation = CommandRequest(command="inspect", values={"media": "film.mkv"})
    request = StudioJobRequest(operation=operation)
    snapshot = StudioJobSnapshot(
        job_id="0" * 32,
        status=JobStatus.QUEUED,
        operation=operation,
        preview=CommandPreview(
            command="inspect",
            arguments=("inspect", "film.mkv"),
            shell=ShellKind.POWERSHELL,
            rendered="lingomux inspect film.mkv",
        ),
        created_at=datetime(2026, 7, 20, tzinfo=UTC),
    )

    assert request.operation.command == "inspect"
    assert snapshot.model_dump(mode="json")["status"] == "queued"
    assert snapshot.model_dump(mode="json")["operation"]["command"] == "inspect"


def test_studio_status_contains_no_secret_values() -> None:
    session = StudioSession(csrf_token="a" * 32)
    status = StudioStatus(
        version="0.1.0a1",
        workspace=Path("C:/Films"),
        capabilities=({"capability_id": "ffmpeg", "available": True},),
    )

    assert session.model_dump(mode="json") == {"csrf_token": "a" * 32}
    assert status.model_dump(mode="json")["workspace"] == str(Path("C:/Films"))


def test_studio_artifact_records_relative_output() -> None:
    artifact = StudioArtifact(
        path="output/film.fa.srt",
        name="film.fa.srt",
        size_bytes=128,
        suffix=".srt",
        device=1,
        file_id=2,
        modified_ns=3,
    )

    assert artifact.model_dump(mode="json")["size_bytes"] == 128


def test_command_risk_records_conditional_consent() -> None:
    risk = CommandRisk(
        kind=StudioRiskKind.MODEL_DOWNLOAD,
        title="Model download",
        detail="The selected speech model may be downloaded before transcription starts.",
        trigger_field="allow_model_download",
    )
    definition = CommandDefinition(
        name="transcribe-fast",
        summary="Create subtitles from speech.",
        risks=(risk,),
    )
    request = StudioJobRequest(
        operation=CommandRequest(command="transcribe-fast"),
        acknowledged_risks=(StudioRiskKind.MODEL_DOWNLOAD,),
    )

    assert definition.model_dump(mode="json")["risks"][0]["trigger_field"] == (
        "allow_model_download"
    )
    assert request.acknowledged_risks == (StudioRiskKind.MODEL_DOWNLOAD,)


def test_studio_json_fields_are_deeply_immutable() -> None:
    field = CommandField(
        name="tracks",
        label="Tracks",
        field_kind=CommandFieldKind.OPTION,
        value_kind=CommandValueKind.TEXT,
        default={"indexes": [1, 2]},
    )
    risk = CommandRisk(
        kind=StudioRiskKind.NETWORK_ACCESS,
        title="Network access",
        detail="The command contacts a subtitle provider.",
        trigger_value={"providers": ["opensubtitles"]},
    )
    status = StudioStatus(
        version="0.1.0a1",
        workspace=Path("C:/Films"),
        capabilities=({"tools": ["ffmpeg"]},),
    )

    for value in (field.default, risk.trigger_value, status.capabilities[0]):
        with pytest.raises(TypeError):
            cast(dict[str, object], value)["changed"] = True

    with pytest.raises(AttributeError):
        cast(list[object], cast(Mapping[str, object], field.default)["indexes"]).append(3)
    assert field.model_dump(mode="json")["default"] == {"indexes": [1, 2]}
    assert risk.model_dump(mode="json")["trigger_value"] == {"providers": ["opensubtitles"]}
    assert status.model_dump(mode="json")["capabilities"] == [{"tools": ["ffmpeg"]}]
