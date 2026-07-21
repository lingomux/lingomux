from lingomux.errors import InvalidInputError
from lingomux.studio import (
    CommandDefinition,
    CommandField,
    CommandFieldKind,
    CommandRequest,
    CommandRisk,
    CommandValueKind,
    StudioRiskKind,
)
from lingomux.studio.risks import active_command_risks


def risk_catalog() -> tuple[CommandDefinition, ...]:
    return (
        CommandDefinition(
            name="transcribe-fast",
            summary="Create subtitles from speech.",
            fields=(
                CommandField(
                    name="allow_model_download",
                    label="Allow model download",
                    field_kind=CommandFieldKind.OPTION,
                    value_kind=CommandValueKind.BOOLEAN,
                    default=False,
                    option="--allow-model-download",
                ),
            ),
            risks=(
                CommandRisk(
                    kind=StudioRiskKind.MODEL_DOWNLOAD,
                    title="Model download",
                    detail="The selected model may be downloaded.",
                    trigger_field="allow_model_download",
                ),
            ),
        ),
        CommandDefinition(
            name="review",
            summary="Review a subtitle.",
            risks=(
                CommandRisk(
                    kind=StudioRiskKind.IN_PLACE_EDIT,
                    title="Edit subtitle",
                    detail="Saving changes the selected subtitle.",
                ),
            ),
        ),
    )


def test_active_command_risks_use_field_defaults() -> None:
    assert (
        active_command_risks(
            risk_catalog(),
            CommandRequest(command="transcribe-fast"),
        )
        == ()
    )


def test_active_command_risks_include_enabled_conditions() -> None:
    active = active_command_risks(
        risk_catalog(),
        CommandRequest(
            command="transcribe-fast",
            values={"allow_model_download": True},
        ),
    )

    assert [risk.kind for risk in active] == [StudioRiskKind.MODEL_DOWNLOAD]


def test_active_command_risks_include_unconditional_entries() -> None:
    active = active_command_risks(risk_catalog(), CommandRequest(command="review"))

    assert [risk.kind for risk in active] == [StudioRiskKind.IN_PLACE_EDIT]


def test_active_command_risks_reject_unknown_commands() -> None:
    try:
        active_command_risks(risk_catalog(), CommandRequest(command="doctor"))
    except InvalidInputError as error:
        assert "Unknown studio command" in str(error)
    else:
        raise AssertionError("Unknown Studio command was accepted")
