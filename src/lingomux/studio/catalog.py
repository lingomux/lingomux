from __future__ import annotations

from enum import Enum
from pathlib import Path, PurePath
from typing import Literal, Protocol, cast, get_args, get_origin

from pydantic import JsonValue
from typer.core import TyperGroup, TyperOption

from lingomux.studio.models import (
    CommandDefinition,
    CommandField,
    CommandFieldKind,
    CommandRisk,
    CommandValueKind,
    StudioRiskKind,
)

COMMAND_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "acquire": ("ffmpeg", "ffprobe", "opensubtitles-key"),
    "acquire-batch": ("ffmpeg", "ffprobe", "opensubtitles-key"),
    "auto-burn": ("ffmpeg", "ffprobe"),
    "burn": ("ffmpeg", "ffprobe"),
    "extract": ("ffmpeg", "ffprobe"),
    "fetch-subtitle": ("opensubtitles-key",),
    "fetch-title": ("opensubtitles-key",),
    "inspect": ("ffprobe",),
    "mux": ("ffmpeg", "ffprobe"),
    "ocr": ("ffmpeg", "ffprobe", "tesseract"),
    "plan": ("ffprobe",),
    "run": ("ffmpeg", "ffprobe", "ollama"),
    "search-subtitles": ("opensubtitles-key",),
    "search-title": ("opensubtitles-key",),
    "speech": ("ffmpeg", "ffprobe", "whisper", "ollama"),
    "sync-audio": ("ffmpeg", "ffprobe"),
    "transcribe": ("ffmpeg", "ffprobe", "whisper"),
    "transcribe-fast": ("ffmpeg", "ffprobe", "faster-whisper"),
    "transcribe-whisperx": ("ffmpeg", "ffprobe", "whisperx"),
    "translate": ("ollama",),
    "validate": ("ffmpeg", "ffprobe"),
    "verify": ("ffmpeg", "ffprobe"),
}


class CatalogParameter(Protocol):
    name: str | None
    required: bool
    default: object
    metavar: str | None
    multiple: bool


SUBTITLE_SUFFIXES = (".ass", ".srt", ".ssa", ".vtt")
VIDEO_SUFFIXES = (".m4v", ".mkv", ".mov", ".mp4")
FIELD_SUFFIXES: dict[tuple[str, str], tuple[str, ...]] = {
    ("acquire", "output"): (".ass", ".srt", ".ssa", ".sub", ".vtt", ".zip"),
    ("acquire-batch", "state"): (".json",),
    ("auto-burn", "output"): VIDEO_SUFFIXES,
    ("auto-burn", "subtitle"): SUBTITLE_SUFFIXES,
    ("burn", "output"): VIDEO_SUFFIXES,
    ("burn", "subtitle"): SUBTITLE_SUFFIXES,
    ("extract", "output"): (".srt",),
    ("fetch-subtitle", "output"): (".srt",),
    ("fetch-title", "output"): (".srt",),
    ("lint", "subtitle"): (".srt",),
    ("mux", "output"): VIDEO_SUFFIXES,
    ("mux", "subtitle"): SUBTITLE_SUFFIXES,
    ("ocr", "output"): (".srt",),
    ("review", "subtitle"): (".srt",),
    ("run", "manifest_output"): (".json",),
    ("run", "output"): (".mkv",),
    ("run", "subtitle_output"): (".srt",),
    ("speech", "output"): (".mkv",),
    ("speech", "subtitle_output"): (".srt",),
    ("speech", "transcription_output"): (".srt",),
    ("style", "output"): (".ass",),
    ("style", "subtitle"): SUBTITLE_SUFFIXES,
    ("sync", "candidate"): (".srt",),
    ("sync", "output"): (".srt",),
    ("sync", "reference"): (".srt",),
    ("sync-audio", "output"): (".srt",),
    ("sync-audio", "subtitle"): (".srt",),
    ("transcribe", "output"): (".srt",),
    ("transcribe-fast", "output"): (".srt",),
    ("transcribe-whisperx", "output"): (".srt",),
    ("translate", "output"): (".srt",),
    ("translate", "subtitle"): (".srt",),
    ("verify-manifest", "manifest"): (".json",),
}


def build_command_catalog(
    group: TyperGroup,
    *,
    excluded: frozenset[str] = frozenset(),
) -> tuple[CommandDefinition, ...]:
    definitions: list[CommandDefinition] = []
    for name, command in group.commands.items():
        if name in excluded or command.hidden:
            continue
        summary = (command.help or command.short_help or name).strip().split("\n\n", 1)[0]
        fields = tuple(
            _command_field(name, cast(CatalogParameter, parameter)) for parameter in command.params
        )
        definitions.append(
            CommandDefinition(
                name=name,
                summary=summary,
                fields=fields,
                risks=_command_risks(name, fields),
                capabilities=COMMAND_CAPABILITIES.get(name, ()),
            )
        )
    return tuple(definitions)


def _command_field(command_name: str, parameter: CatalogParameter) -> CommandField:
    is_option = isinstance(parameter, TyperOption)
    field_kind = CommandFieldKind.OPTION if is_option else CommandFieldKind.ARGUMENT
    options = parameter.opts if is_option else []
    negative_options = parameter.secondary_opts if is_option else []
    option = _preferred_option(options)
    minimum = _numeric_bound(parameter, "min")
    maximum = _numeric_bound(parameter, "max")
    choices = tuple(_display_value(choice) for choice in _choice_values(parameter))
    name = parameter.name or "value"
    return CommandField(
        name=name,
        label=name.replace("_", " ").capitalize(),
        field_kind=field_kind,
        value_kind=_value_kind(parameter),
        help=(parameter.help or "") if isinstance(parameter, TyperOption) else "",
        required=parameter.required,
        default=_json_default(parameter.default),
        choices=choices,
        minimum=minimum,
        maximum=maximum,
        metavar=parameter.metavar,
        option=option,
        aliases=tuple(item for item in options if item != option),
        negative_option=_preferred_option(negative_options),
        multiple=parameter.multiple,
        file_okay=_path_setting(parameter, "file_okay", True),
        directory_okay=_path_setting(parameter, "dir_okay", False),
        path_exists=_path_setting(parameter, "exists", False),
        suffixes=FIELD_SUFFIXES.get((command_name, name), ()),
    )


def _value_kind(parameter: CatalogParameter) -> CommandValueKind:
    if isinstance(parameter, TyperOption) and parameter.is_bool_flag:
        return CommandValueKind.BOOLEAN
    if _is_path_parameter(parameter):
        return CommandValueKind.PATH
    if _choice_values(parameter):
        return CommandValueKind.CHOICE
    annotation = _base_annotation(_parameter_annotation(parameter))
    if annotation is int:
        return CommandValueKind.INTEGER
    if annotation is float:
        return CommandValueKind.FLOAT
    parameter_type = _parameter_type(parameter)
    if type(parameter_type).__name__ in {"IntParamType", "IntRange"}:
        return CommandValueKind.INTEGER
    if type(parameter_type).__name__ in {"FloatParamType", "FloatRange"}:
        return CommandValueKind.FLOAT
    return CommandValueKind.TEXT


def _preferred_option(options: list[str] | tuple[str, ...]) -> str | None:
    if not options:
        return None
    return next((option for option in options if option.startswith("--")), options[0])


def _json_default(value: object) -> JsonValue:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, Enum):
        return _display_value(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, tuple | list):
        sequence = cast(tuple[object, ...] | list[object], value)
        return [_json_sequence_item(item) for item in sequence]
    return str(value)


def _json_sequence_item(value: object) -> JsonValue:
    normalized = _json_default(value)
    if isinstance(normalized, list):
        return str(value)
    return normalized


def _display_value(value: object) -> str:
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _numeric_bound(parameter: CatalogParameter, name: str) -> int | float | None:
    annotation = _base_annotation(_parameter_annotation(parameter))
    if annotation is int or annotation is float:
        value = getattr(parameter, name, None)
        if isinstance(value, int | float):
            return value
    parameter_type = _parameter_type(parameter)
    if type(parameter_type).__name__ not in {"IntRange", "FloatRange"}:
        return None
    value = getattr(parameter_type, name, None)
    return value if isinstance(value, int | float) else None


def _parameter_type(parameter: CatalogParameter) -> object | None:
    return getattr(parameter, "type", None)


def _parameter_annotation(parameter: CatalogParameter) -> object | None:
    descriptor = getattr(parameter, "type_descriptor", None)
    return getattr(descriptor, "annotation", None)


def _parameter_info(parameter: CatalogParameter) -> object | None:
    descriptor = getattr(parameter, "type_descriptor", None)
    return getattr(descriptor, "parameter_info", None)


def _base_annotation(annotation: object | None) -> object | None:
    arguments = get_args(annotation)
    if arguments and type(None) in arguments:
        non_null = tuple(argument for argument in arguments if argument is not type(None))
        if len(non_null) == 1:
            return non_null[0]
    return annotation


def _choice_values(parameter: CatalogParameter) -> tuple[object, ...]:
    parameter_type = _parameter_type(parameter)
    values = getattr(parameter_type, "choices", None)
    if isinstance(values, list | tuple):
        return tuple(cast(list[object] | tuple[object, ...], values))

    annotation = _base_annotation(_parameter_annotation(parameter))
    if get_origin(annotation) is Literal:
        return get_args(annotation)
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return tuple(annotation)
    return ()


def _is_path_parameter(parameter: CatalogParameter) -> bool:
    parameter_type = _parameter_type(parameter)
    if type(parameter_type).__name__ == "TyperPath":
        return True
    annotation = _base_annotation(_parameter_annotation(parameter))
    return isinstance(annotation, type) and issubclass(annotation, PurePath)


def _path_setting(parameter: CatalogParameter, name: str, default: bool) -> bool:
    if not _is_path_parameter(parameter):
        return default
    parameter_type = _parameter_type(parameter)
    value = getattr(parameter_type, name, None)
    if isinstance(value, bool):
        return value
    value = getattr(_parameter_info(parameter), name, None)
    return value if isinstance(value, bool) else default


def _command_risks(
    command_name: str,
    fields: tuple[CommandField, ...],
) -> tuple[CommandRisk, ...]:
    names = {field.name for field in fields}
    risks: list[CommandRisk] = []
    if "allow_network" in names:
        risks.append(
            CommandRisk(
                kind=StudioRiskKind.NETWORK_ACCESS,
                title="Network access",
                detail="This command can send requests to the configured service or provider.",
                trigger_field="allow_network",
            )
        )
    if "allow_model_download" in names:
        risks.append(
            CommandRisk(
                kind=StudioRiskKind.MODEL_DOWNLOAD,
                title="Model download",
                detail="The selected speech model may be downloaded before processing starts.",
                trigger_field="allow_model_download",
            )
        )
    if "overwrite" in names:
        risks.append(
            CommandRisk(
                kind=StudioRiskKind.OVERWRITE,
                title="Replace existing files",
                detail="Existing destination files may be replaced by this command.",
                trigger_field="overwrite",
            )
        )
    if command_name == "review":
        risks.extend(
            (
                CommandRisk(
                    kind=StudioRiskKind.IN_PLACE_EDIT,
                    title="Edit the selected subtitle",
                    detail="Saving from the review tool changes the selected subtitle file.",
                ),
                CommandRisk(
                    kind=StudioRiskKind.BROWSER_LAUNCH,
                    title="Open another local page",
                    detail=(
                        "The review tool starts another local server and can open a browser tab."
                    ),
                    trigger_field="open_browser",
                ),
            )
        )
    return tuple(risks)
