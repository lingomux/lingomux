import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import cast

from pytest import MonkeyPatch
from typer.core import TyperGroup, TyperOption
from typer.main import get_command
from typer.testing import CliRunner

from lingomux.acquisition import ProviderNetworkPolicy, SubtitleAcquisitionProvider
from lingomux.alignment.activity import ActivityAlignment
from lingomux.alignment.audio_sync import AudioSyncReport
from lingomux.automatic import (
    AutomaticBurnResult,
    AutomaticBurnTimings,
    AutomaticSubtitleSelection,
    SubtitleProviderFactory,
)
from lingomux.cli import app
from lingomux.doctor import ToolStatus
from lingomux.errors import InvalidInputError, sanitize_external_text
from lingomux.manifest import ManifestPathMode
from lingomux.media import (
    BurnResult,
    BurnVerification,
    TrackValidationReport,
    VerificationReport,
)
from lingomux.media.models import MediaReport
from lingomux.model_records import (
    ModelInventory,
    ModelRecord,
    read_model_inventory,
    write_model_inventory,
)
from lingomux.planning import PipelinePlan
from lingomux.speech_pipeline import SpeechPipelineResult
from lingomux.subtitles import (
    AssStyle,
    LintReport,
    Severity,
    SubtitleCue,
    SubtitleMediaFit,
    SubtitleSubtype,
    TimedDocument,
)
from lingomux.subtitles.quality import SubtitleIssue
from lingomux.transcription import (
    AsrConfidencePolicy,
    FasterWhisperTranscriptionReport,
    SpeechLanguagePolicy,
    WhisperTranscriptionReport,
    WhisperXTranscriptionReport,
    parse_faster_whisper_payload,
)
from lingomux.translation import (
    OllamaProvider,
    TranslationBatch,
    TranslationQualityReport,
    TranslationResult,
    TranslationSettings,
    TranslationText,
)

runner = CliRunner()


def speech_model_records(
    *,
    speech_model: str = "small",
    translation_model: str = "translator-model",
    alignment_model: str | None = None,
) -> tuple[ModelRecord, ...]:
    records = [
        ModelRecord(
            role="speech-recognition",
            name=speech_model,
            revision="speech-revision-1",
            sha256="a" * 64,
            license="LicenseRef-Fixture-Speech",
        ),
        ModelRecord(
            role="translation",
            name=translation_model,
            revision="translation-revision-1",
            sha256="b" * 64,
            license="LicenseRef-Fixture-Translation",
        ),
    ]
    if alignment_model is not None:
        records.append(
            ModelRecord(
                role="alignment",
                name=alignment_model,
                revision="alignment-revision-1",
                sha256="c" * 64,
                license="LicenseRef-Fixture-Alignment",
            )
        )
    return tuple(records)


def speech_model_inventory(
    tmp_path: Path,
    *,
    speech_model: str = "small",
    translation_model: str = "translator-model",
    alignment_model: str | None = None,
) -> Path:
    return write_model_inventory(
        ModelInventory(
            models=speech_model_records(
                speech_model=speech_model,
                translation_model=translation_model,
                alignment_model=alignment_model,
            )
        ),
        tmp_path / "speech-models.json",
    )


def _use_track_validation_report(
    monkeypatch: MonkeyPatch,
    report: TrackValidationReport,
) -> None:
    def fake_validate(
        _media: Path,
        *,
        stream_index: int,
        language: str | None = None,
        strict: bool = False,
    ) -> TrackValidationReport:
        del stream_index, language, strict
        return report

    monkeypatch.setattr("lingomux.cli.validate_subtitle_track", fake_validate)


def test_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.stdout.startswith("lingomux ")


def test_record_model_creates_and_appends_an_inventory(tmp_path: Path) -> None:
    speech = tmp_path / "speech.bin"
    translation = tmp_path / "translation"
    output = tmp_path / "models.json"
    speech.write_bytes(b"speech model")
    translation.mkdir()
    (translation / "model.bin").write_bytes(b"translation model")

    first = runner.invoke(
        app,
        [
            "record-model",
            str(speech),
            "--output",
            str(output),
            "--role",
            "speech-recognition",
            "--name",
            "small",
            "--revision",
            "speech-revision-1",
            "--license",
            "MIT",
            "--json",
        ],
    )
    second = runner.invoke(
        app,
        [
            "record-model",
            str(translation),
            "--output",
            str(output),
            "--role",
            "translation",
            "--name",
            "argos",
            "--revision",
            "translation-revision-1",
            "--license",
            "MIT",
            "--append",
        ],
    )

    assert first.exit_code == 0, first.output
    assert json.loads(first.stdout)["models"][0]["name"] == "small"
    assert second.exit_code == 0, second.output
    inventory = read_model_inventory(output)
    assert [record.role for record in inventory.models] == [
        "speech-recognition",
        "translation",
    ]


def test_record_model_rejects_a_duplicate_role_without_replacing_inventory(
    tmp_path: Path,
) -> None:
    artifact = tmp_path / "model.bin"
    output = tmp_path / "models.json"
    artifact.write_bytes(b"model")
    write_model_inventory(ModelInventory(models=speech_model_records()[:1]), output)
    original = output.read_bytes()

    result = runner.invoke(
        app,
        [
            "record-model",
            str(artifact),
            "--output",
            str(output),
            "--role",
            "speech-recognition",
            "--name",
            "small",
            "--revision",
            "revision-2",
            "--license",
            "MIT",
            "--append",
        ],
    )

    assert result.exit_code == 1
    assert "roles must be unique" in result.stderr
    assert output.read_bytes() == original


def test_run_help_lists_manifest_path_privacy_modes() -> None:
    result = runner.invoke(app, ["run", "--help"])
    command = cast(TyperGroup, get_command(app))
    run_command = command.commands["run"]
    registered_options = {
        option
        for parameter in run_command.params
        if isinstance(parameter, TyperOption)
        for option in (*parameter.opts, *parameter.secondary_opts)
    }

    assert result.exit_code == 0
    assert "--manifest-path-privacy" in registered_options
    assert "--state" in registered_options


def test_translation_commands_list_request_size_limits() -> None:
    command = cast(TyperGroup, get_command(app))

    for command_name in ("translate", "run"):
        subcommand = command.commands[command_name]
        registered_options = {
            option
            for parameter in subcommand.params
            if isinstance(parameter, TyperOption)
            for option in (*parameter.opts, *parameter.secondary_opts)
        }
        assert "--max-batch-characters" in registered_options
        assert "--max-batch-bytes" in registered_options


def test_run_passes_request_size_limits(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    inventory = speech_model_inventory(tmp_path, translation_model="local-model")
    state = tmp_path / "run.state.json"

    def fake_pipeline(*_args: object, **kwargs: object) -> None:
        settings = cast(TranslationSettings, kwargs["settings"])
        assert settings.max_batch_characters == 700
        assert settings.max_batch_bytes == 900
        assert kwargs["checkpoint_output"] == state
        raise InvalidInputError("limits checked")

    monkeypatch.setattr("lingomux.cli.run_embedded_subtitle_pipeline", fake_pipeline)

    result = runner.invoke(
        app,
        [
            "run",
            str(media),
            "-o",
            str(tmp_path / "output.mkv"),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "local-model",
            "--allow-network",
            "--model-inventory",
            str(inventory),
            "--state",
            str(state),
            "--max-batch-characters",
            "700",
            "--max-batch-bytes",
            "900",
        ],
    )

    assert result.exit_code == 1
    assert "limits checked" in result.stderr


def test_run_passes_manifest_path_privacy_to_the_pipeline(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    inventory = speech_model_inventory(tmp_path, translation_model="local-model")

    def fake_pipeline(*_args: object, **kwargs: object) -> None:
        assert kwargs["manifest_path_privacy"] is ManifestPathMode.RELATIVE
        raise InvalidInputError("option checked")

    monkeypatch.setattr("lingomux.cli.run_embedded_subtitle_pipeline", fake_pipeline)

    result = runner.invoke(
        app,
        [
            "run",
            str(media),
            "-o",
            str(tmp_path / "output.mkv"),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "local-model",
            "--allow-network",
            "--model-inventory",
            str(inventory),
            "--manifest-path-privacy",
            "relative",
        ],
    )

    assert result.exit_code == 1
    assert "option checked" in result.stderr


def test_run_rejects_an_unknown_manifest_path_privacy_mode(tmp_path: Path) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")

    result = runner.invoke(
        app,
        [
            "run",
            str(media),
            "-o",
            str(tmp_path / "output.mkv"),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "local-model",
            "--allow-network",
            "--manifest-path-privacy",
            "unknown",
        ],
    )

    assert result.exit_code == 2


def test_mux_help_lists_supported_subtitle_inputs() -> None:
    result = runner.invoke(app, ["mux", "--help"])

    assert result.exit_code == 0
    assert "SRT, ASS, SSA, or WebVTT" in result.stdout


def test_validate_track_writes_json(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    report = TrackValidationReport(
        media=str(media),
        stream_index=2,
        codec="subrip",
        language="en",
        title="English",
        subtype=SubtitleSubtype.FULL_DIALOGUE,
        strict=False,
        lint=LintReport(cue_count=1),
    )
    _use_track_validation_report(monkeypatch, report)

    result = runner.invoke(app, ["validate", str(media), "-t", "2", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.stdout)["passed"] is True


def test_validate_track_exits_two_for_a_rejected_report(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    report = TrackValidationReport(
        media=str(media),
        stream_index=2,
        codec="subrip",
        language="en",
        title="English",
        subtype=SubtitleSubtype.FULL_DIALOGUE,
        strict=True,
        lint=LintReport(
            cue_count=1,
            issues=[
                SubtitleIssue(
                    severity=Severity.WARNING,
                    code="short-duration",
                    message="Cue is too short",
                    cue_id="1",
                )
            ],
        ),
    )
    _use_track_validation_report(monkeypatch, report)

    result = runner.invoke(app, ["validate", str(media), "-t", "2", "--strict"])

    assert result.exit_code == 2
    assert "short-duration" in result.stdout
    assert "result      failed" in result.stdout


def test_doctor_json(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(
        "lingomux.cli.collect_tool_status",
        lambda: [
            ToolStatus(
                name="ffmpeg",
                required=True,
                available=True,
                path="/usr/bin/ffmpeg",
                version="ffmpeg version test",
            )
        ],
    )

    result = runner.invoke(app, ["doctor", "--json"])

    assert result.exit_code == 0
    assert '"available": true' in result.stdout


def test_doctor_fails_when_required_tool_is_missing(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(
        "lingomux.cli.collect_tool_status",
        lambda: [ToolStatus(name="ffprobe", required=True, available=False)],
    )

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 1
    assert "not found" in result.stdout


def test_inspect_displays_zero_duration(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "empty.mkv"
    media.write_bytes(b"media")

    def fake_probe(_path: Path) -> MediaReport:
        return MediaReport(
            path=str(media),
            format_name="matroska",
            duration_seconds=0.0,
        )

    monkeypatch.setattr("lingomux.cli.probe_media", fake_probe)

    result = runner.invoke(app, ["inspect", str(media)])

    assert result.exit_code == 0
    assert "duration   0.000 seconds" in result.stdout


def test_lint_rejects_an_empty_subtitle(tmp_path: Path) -> None:
    subtitle = tmp_path / "empty.srt"
    subtitle.write_text("", encoding="utf-8")

    result = runner.invoke(app, ["lint", str(subtitle)])

    assert result.exit_code == 2
    assert "empty-document" in result.stdout
    assert "cue None" not in result.stdout


def test_lint_uses_a_named_profile(tmp_path: Path) -> None:
    subtitle = tmp_path / "line.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:03,000\n" + "x" * 40 + "\n",
        encoding="utf-8",
    )

    default_result = runner.invoke(app, ["lint", str(subtitle), "--json"])
    broadcast_result = runner.invoke(
        app,
        ["lint", str(subtitle), "--profile", "broadcast", "--json"],
    )

    assert default_result.exit_code == 0
    assert broadcast_result.exit_code == 0
    assert json.loads(default_result.stdout)["profile"] == "default"
    payload = json.loads(broadcast_result.stdout)
    assert payload["profile"] == "broadcast"
    assert "line-length" in {issue["code"] for issue in payload["issues"]}


def test_lint_rejects_an_unknown_profile(tmp_path: Path) -> None:
    subtitle = tmp_path / "line.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nText\n",
        encoding="utf-8",
    )

    result = runner.invoke(app, ["lint", str(subtitle), "--profile", "cinema"])

    assert result.exit_code == 1
    assert "Unknown lint profile" in result.stderr


def test_translate_rejects_an_empty_subtitle_without_writing(tmp_path: Path) -> None:
    subtitle = tmp_path / "empty.srt"
    output = tmp_path / "translated.srt"
    subtitle.write_text("", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "translate",
            str(subtitle),
            "--output",
            str(output),
            "--from",
            "en",
            "--to",
            "fa",
            "--model",
            "unused",
            "--allow-network",
        ],
    )

    assert result.exit_code == 1
    assert "blocking lint errors" in result.stderr
    assert not output.exists()


def test_translate_lints_source_before_provider_work(tmp_path: Path) -> None:
    subtitle = tmp_path / "overlap.srt"
    output = tmp_path / "translated.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nFirst\n\n2\n00:00:01,000 --> 00:00:03,000\nSecond\n",
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        [
            "translate",
            str(subtitle),
            "--output",
            str(output),
            "--from",
            "en",
            "--to",
            "fa",
            "--model",
            "unused",
            "--allow-network",
        ],
    )

    assert result.exit_code == 1
    assert "Source subtitle has 1 blocking lint errors" in result.stderr
    assert not output.exists()


def test_translate_can_use_an_offline_argos_provider(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    subtitle = tmp_path / "source.srt"
    output = tmp_path / "translated.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nHello there\n",
        encoding="utf-8",
    )
    inventory = speech_model_inventory(tmp_path, translation_model="argos")

    class FixtureArgosProvider:
        name = "argos"

        def translate(self, batch: TranslationBatch) -> TranslationResult:
            return TranslationResult(
                translations=[
                    TranslationText(cue_id=cue.cue_id, text="سلام به شما") for cue in batch.cues
                ]
            )

    monkeypatch.setattr("lingomux.cli.ArgosProvider", FixtureArgosProvider)

    result = runner.invoke(
        app,
        [
            "translate",
            str(subtitle),
            "--output",
            str(output),
            "--from",
            "en",
            "--to",
            "fa",
            "--provider",
            "argos",
            "--model-inventory",
            str(inventory),
        ],
    )

    assert result.exit_code == 0
    assert "with argos" in result.stdout
    assert "translation-revision-1" in result.stdout
    assert "سلام به شما" in output.read_text(encoding="utf-8")


def test_translate_requires_a_model_inventory_before_provider_work(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    subtitle = tmp_path / "source.srt"
    output = tmp_path / "translated.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nHello\n",
        encoding="utf-8",
    )

    def reject_provider() -> object:
        raise AssertionError("provider must not start without a model inventory")

    monkeypatch.setattr("lingomux.cli.ArgosProvider", reject_provider)

    result = runner.invoke(
        app,
        [
            "translate",
            str(subtitle),
            "--output",
            str(output),
            "--from",
            "en",
            "--to",
            "fa",
            "--provider",
            "argos",
        ],
    )

    assert result.exit_code == 1
    assert "requires --model-inventory" in result.stderr
    assert not output.exists()


def test_translate_cannot_overwrite_media_output(tmp_path: Path) -> None:
    subtitle = tmp_path / "source.srt"
    output = tmp_path / "movie.mkv"
    subtitle.write_text("", encoding="utf-8")
    output.write_bytes(b"media")

    result = runner.invoke(
        app,
        [
            "translate",
            str(subtitle),
            "--output",
            str(output),
            "--from",
            "en",
            "--to",
            "fa",
            "--model",
            "unused",
            "--allow-network",
            "--overwrite",
        ],
    )

    assert result.exit_code == 1
    assert ".srt extension" in result.stderr
    assert output.read_bytes() == b"media"


def test_translate_preflights_an_input_collision(tmp_path: Path) -> None:
    subtitle = tmp_path / "source.srt"
    subtitle.write_text("", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "translate",
            str(subtitle),
            "--output",
            str(subtitle),
            "--from",
            "en",
            "--to",
            "fa",
            "--model",
            "unused",
            "--allow-network",
            "--overwrite",
        ],
    )

    assert result.exit_code == 1
    assert "cannot replace an input" in result.stderr
    assert subtitle.read_text(encoding="utf-8") == ""


def test_run_cannot_replace_its_glossary(tmp_path: Path) -> None:
    media = tmp_path / "source.mkv"
    glossary = tmp_path / "terms.json"
    media.write_bytes(b"media")
    glossary.write_text("{}", encoding="utf-8")
    inventory = speech_model_inventory(tmp_path, translation_model="unused")

    result = runner.invoke(
        app,
        [
            "run",
            str(media),
            "--output",
            str(tmp_path / "output.mkv"),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "unused",
            "--allow-network",
            "--model-inventory",
            str(inventory),
            "--glossary",
            str(glossary),
            "--manifest-output",
            str(glossary),
            "--overwrite",
        ],
    )

    assert result.exit_code == 1
    assert "cannot replace an input" in result.stderr
    assert glossary.read_text(encoding="utf-8") == "{}"


def test_verify_rejects_nonfinite_decode_seconds(tmp_path: Path) -> None:
    source = tmp_path / "source.mkv"
    output = tmp_path / "output.mkv"
    source.write_bytes(b"source")
    output.write_bytes(b"output")

    result = runner.invoke(
        app,
        [
            "verify",
            str(source),
            str(output),
            "--language",
            "fa",
            "--title",
            "Persian",
            "--decode-seconds",
            "nan",
        ],
    )

    error = sanitize_external_text(result.stderr)
    assert result.exit_code == 2
    assert "--decode-seconds" in error
    assert "greater than or equal" in error


def test_run_rejects_nonfinite_decode_seconds(tmp_path: Path) -> None:
    media = tmp_path / "source.mkv"
    media.write_bytes(b"media")

    result = runner.invoke(
        app,
        [
            "run",
            str(media),
            "--output",
            str(tmp_path / "output.mkv"),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "unused",
            "--allow-network",
            "--decode-seconds",
            "nan",
        ],
    )

    error = sanitize_external_text(result.stderr)
    assert result.exit_code == 2
    assert "--decode-seconds" in error
    assert "greater than or equal" in error


def test_sync_rejects_nonfinite_minimum_coverage(tmp_path: Path) -> None:
    reference = tmp_path / "reference.srt"
    candidate = tmp_path / "candidate.srt"
    reference.write_text("", encoding="utf-8")
    candidate.write_text("", encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "sync",
            str(reference),
            str(candidate),
            "--output",
            str(tmp_path / "output.srt"),
            "--minimum-coverage",
            "nan",
        ],
    )

    error = sanitize_external_text(result.stderr)
    assert result.exit_code == 2
    assert "--minimum-coverage" in error
    assert "less than or equal" in error


def test_sync_json_can_include_sampled_anchors(tmp_path: Path) -> None:
    subtitle_text = (
        "1\n00:00:01,000 --> 00:00:02,000\nFirst line\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\nSecond line\n\n"
        "3\n00:00:05,000 --> 00:00:06,000\nThird line\n"
    )
    reference = tmp_path / "reference.srt"
    candidate = tmp_path / "candidate.srt"
    reference.write_text(subtitle_text, encoding="utf-8")
    candidate.write_text(subtitle_text, encoding="utf-8")

    hidden = runner.invoke(
        app,
        [
            "sync",
            str(reference),
            str(candidate),
            "--output",
            str(tmp_path / "hidden.srt"),
            "--json",
        ],
    )
    included = runner.invoke(
        app,
        [
            "sync",
            str(reference),
            str(candidate),
            "--output",
            str(tmp_path / "included.srt"),
            "--json",
            "--include-anchors",
        ],
    )

    assert hidden.exit_code == 0
    assert included.exit_code == 0
    assert "sampled_anchors" not in json.loads(hidden.stdout)
    anchors = json.loads(included.stdout)["sampled_anchors"]
    assert anchors == [
        {
            "candidate_cue_id": cue_id,
            "reference_cue_id": cue_id,
            "candidate_time_us": timestamp,
            "reference_time_us": timestamp,
        }
        for cue_id, timestamp in (("1", 1_500_000), ("2", 3_500_000), ("3", 5_500_000))
    ]
    assert all("text" not in anchor for anchor in anchors)


def test_transcribe_reports_audio_selection(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    output = tmp_path / "movie.en.srt"
    media.write_bytes(b"media")
    inventory = speech_model_inventory(tmp_path)

    def fake_transcribe(_media: Path, **_options: object) -> WhisperTranscriptionReport:
        return WhisperTranscriptionReport(
            output=str(output),
            language="en",
            audio_stream_index=2,
            audio_track_language="eng",
            model="small",
            device="cpu",
            cue_count=12,
            duration_us=30_000_000,
            warning_count=1,
            selection_reasons=("matches requested language en",),
        )

    monkeypatch.setattr("lingomux.cli.transcribe_media_with_whisper", fake_transcribe)

    result = runner.invoke(
        app,
        [
            "transcribe",
            str(media),
            "--output",
            str(output),
            "--language",
            "en",
            "--model",
            "small",
            "--device",
            "cpu",
            "--model-inventory",
            str(inventory),
        ],
    )

    assert result.exit_code == 0
    assert "audio track 2 (eng)" in result.stdout
    assert "speech-revision-1" in result.stdout
    assert "12 (1 warnings)" in result.stdout


def test_transcribe_json_contract(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    output = tmp_path / "movie.en.srt"
    media.write_bytes(b"media")
    inventory = speech_model_inventory(tmp_path, speech_model="turbo")

    def fake_transcribe(_media: Path, **_options: object) -> WhisperTranscriptionReport:
        return WhisperTranscriptionReport(
            output=str(output),
            language="en",
            audio_stream_index=1,
            audio_track_language="eng",
            model="turbo",
            device="auto",
            cue_count=3,
            duration_us=5_000_000,
            warning_count=0,
            selection_reasons=("default audio track",),
        )

    monkeypatch.setattr("lingomux.cli.transcribe_media_with_whisper", fake_transcribe)

    result = runner.invoke(
        app,
        [
            "transcribe",
            str(media),
            "--output",
            str(output),
            "--model-inventory",
            str(inventory),
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["audio_stream_index"] == 1
    assert payload["model"] == "turbo"
    assert payload["model_record"]["revision"] == "speech-revision-1"


def test_transcribe_fast_reports_word_timing(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    output = tmp_path / "movie.en.srt"
    python = tmp_path / "python.exe"
    media.write_bytes(b"media")
    python.write_bytes(b"python")
    inventory = speech_model_inventory(tmp_path, speech_model="base.en")
    faster_result = parse_faster_whisper_payload(
        {
            "model": "base.en",
            "device": "cuda",
            "compute_type": "float16",
            "language": "en",
            "language_probability": 0.99,
            "segments": [{"start": 0, "end": 1, "text": "Hello"}],
        }
    )

    def fake_transcribe_fast(_media: Path, **_options: object) -> FasterWhisperTranscriptionReport:
        assert _options["model_revision"] == "speech-revision-1"
        policy = cast(AsrConfidencePolicy, _options["confidence_policy"])
        assert policy.minimum_word_confidence == 0.4
        assert policy.minimum_segment_confidence == 0.45
        assert policy.maximum_no_speech_probability == 0.7
        assert policy.minimum_non_speech_span_us == 3_500_000
        assert policy.repeated_text_count == 4
        language_policy = cast(SpeechLanguagePolicy, _options["language_policy"])
        assert language_policy.minimum_confidence == 0.8
        return FasterWhisperTranscriptionReport(
            output=str(output),
            language="en",
            language_probability=0.99,
            audio_stream_index=1,
            audio_track_language="eng",
            model="base.en",
            model_revision=None,
            device="cuda",
            compute_type="float16",
            python_executable=str(python),
            python_version="3.12.10",
            package_version="1.2.1",
            cue_count=1,
            word_count=1,
            timed_word_coverage=1.0,
            duration_us=1_000_000,
            warning_count=0,
            selection_reasons=("default audio track",),
            result=faster_result,
        )

    monkeypatch.setattr("lingomux.cli.transcribe_media_with_faster_whisper", fake_transcribe_fast)

    result = runner.invoke(
        app,
        [
            "transcribe-fast",
            str(media),
            "--output",
            str(output),
            "--python-executable",
            str(python),
            "--model",
            "base.en",
            "--device",
            "cuda",
            "--compute-type",
            "float16",
            "--model-inventory",
            str(inventory),
            "--minimum-word-confidence",
            "0.4",
            "--minimum-segment-confidence",
            "0.45",
            "--maximum-no-speech-probability",
            "0.7",
            "--minimum-non-speech-seconds",
            "3.5",
            "--repeated-text-count",
            "4",
            "--minimum-language-confidence",
            "0.8",
        ],
    )

    assert result.exit_code == 0
    assert "faster-whisper 1.2.1" in result.stdout
    assert "timed 100.0%" in result.stdout


def test_transcribe_fast_help_lists_confidence_controls() -> None:
    result = runner.invoke(app, ["transcribe-fast", "--help"])
    command = cast(TyperGroup, get_command(app))
    transcribe_command = command.commands["transcribe-fast"]
    registered_options = {
        option
        for parameter in transcribe_command.params
        if isinstance(parameter, TyperOption)
        for option in parameter.opts
    }

    assert result.exit_code == 0
    assert {
        "--minimum-word-confidence",
        "--minimum-segment-confidence",
        "--maximum-no-speech-probability",
        "--minimum-non-speech-seconds",
        "--repeated-text-count",
        "--minimum-language-confidence",
    } <= registered_options


def test_transcribe_whisperx_help_lists_alignment_controls() -> None:
    result = runner.invoke(app, ["transcribe-whisperx", "--help"])
    command = cast(TyperGroup, get_command(app))
    transcribe_command = command.commands["transcribe-whisperx"]
    registered_options = {
        option
        for parameter in transcribe_command.params
        if isinstance(parameter, TyperOption)
        for option in parameter.opts
    }

    assert result.exit_code == 0
    assert {
        "--alignment-model",
        "--alignment-model-path",
        "--model-path",
        "--hotwords",
        "--allow-model-download",
        "--model-inventory",
    } <= registered_options


def test_transcribe_whisperx_passes_local_artifacts_with_inventory_records(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    output = tmp_path / "movie.en.srt"
    media.write_bytes(b"media")
    inventory = speech_model_inventory(
        tmp_path,
        speech_model="large-v3",
        alignment_model="fixture-align",
    )
    speech_model = tmp_path / "speech"
    speech_model.mkdir()
    align_model = tmp_path / "align"
    align_model.mkdir()

    def fake_transcribe(_media: Path, **options: object) -> WhisperXTranscriptionReport:
        assert options["model_revision"] == "speech-revision-1"
        assert options["alignment_model"] == "fixture-align"
        assert options["model_artifact"] == (
            speech_model,
            read_model_inventory(inventory).models[0],
        )
        assert options["alignment_artifact"] == (
            align_model,
            read_model_inventory(inventory).models[2],
        )
        return cast(
            WhisperXTranscriptionReport,
            SimpleNamespace(
                output=str(output),
                language="en",
                language_probability=0.99,
                audio_stream_index=1,
                audio_track_language="eng",
                model="large-v3",
                alignment_model="fixture-align",
                device="cpu",
                compute_type="float32",
                package_version="3.3.1",
                python_version="3.12.10",
                cue_count=1,
                word_count=2,
                timed_word_coverage=1.0,
            ),
        )

    monkeypatch.setattr("lingomux.cli.transcribe_media_with_whisperx", fake_transcribe)

    result = runner.invoke(
        app,
        [
            "transcribe-whisperx",
            str(media),
            "--output",
            str(output),
            "--model",
            "large-v3",
            "--alignment-model",
            "fixture-align",
            "--model-path",
            str(speech_model),
            "--alignment-model-path",
            str(align_model),
            "--language",
            "en",
            "--model-inventory",
            str(inventory),
            "--device",
            "cpu",
            "--compute-type",
            "float32",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "align data  alignment-revision-1" in result.stdout


def test_sync_audio_reports_offset(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    media = tmp_path / "movie.mkv"
    subtitle = tmp_path / "movie.en.srt"
    output = tmp_path / "movie.synced.srt"
    media.write_bytes(b"media")
    subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")

    def fake_sync(_media: Path, _subtitle: Path, **_options: object) -> AudioSyncReport:
        return AudioSyncReport(
            output=str(output),
            language="en",
            audio_stream_index=1,
            audio_track_language="eng",
            alignment=ActivityAlignment(
                offset_us=1_500_000,
                score=0.8,
                second_score=0.5,
                confidence_margin=0.3,
                evaluated_offsets=601,
                window_us=100_000,
                ambiguity_radius_us=1_000_000,
            ),
            cue_count=1,
            dropped_cue_count=0,
            clipped_cue_count=0,
            warning_count=0,
            audio_active_ratio=0.4,
            subtitle_active_ratio=0.3,
            selection_reasons=("default audio track",),
        )

    monkeypatch.setattr("lingomux.cli.synchronize_subtitle_to_audio", fake_sync)

    result = runner.invoke(
        app,
        ["sync-audio", str(media), str(subtitle), "--output", str(output)],
    )

    assert result.exit_code == 0
    assert "1500 ms" in result.stdout
    assert "margin 0.300" in result.stdout


def speech_pipeline_result(
    media: Path,
    *,
    output: Path,
    transcription_output: Path,
    subtitle_output: Path,
) -> SpeechPipelineResult:
    return SpeechPipelineResult(
        media_output=str(output),
        transcription_output=str(transcription_output),
        subtitle_output=str(subtitle_output),
        provider_name="ollama",
        provider_model="translator-model",
        whisper_model="small",
        models=speech_model_records(),
        plan=PipelinePlan(
            media=str(media),
            target_language="fa",
            source_kind="speech-recognition",
            source_language="en",
            ready_to_run=False,
            steps=[],
        ),
        transcription=WhisperTranscriptionReport(
            output=str(transcription_output),
            language="en",
            audio_stream_index=2,
            audio_track_language="eng",
            model="small",
            device="cpu",
            cue_count=3,
            duration_us=5_000_000,
            warning_count=0,
            selection_reasons=("explicit audio stream",),
        ),
        translation_quality=TranslationQualityReport(cue_count=3),
        lint=LintReport(cue_count=3),
        verification=VerificationReport(
            input_stream_count=2,
            output_stream_count=3,
            media_hashes_checked=2,
        ),
    )


def test_speech_forwards_all_pipeline_options(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    output = tmp_path / "result.mkv"
    transcription_output = tmp_path / "source.srt"
    subtitle_output = tmp_path / "translated.srt"
    model_directory = tmp_path / "models"
    glossary = tmp_path / "glossary.json"
    media.write_bytes(b"media")
    model_directory.mkdir()
    glossary.write_text('{"Captain":"کاپیتان"}', encoding="utf-8")
    inventory = speech_model_inventory(tmp_path)

    def fake_pipeline(_media: Path, **options: object) -> SpeechPipelineResult:
        assert _media == media
        assert options["output"] == output
        assert options["transcription_output"] == transcription_output
        assert options["subtitle_output"] == subtitle_output
        assert options["source_language"] == "en"
        assert options["target_language"] == "fa"
        assert options["title"] == "Persian"
        provider = cast(OllamaProvider, options["provider"])
        assert provider.model == "translator-model"
        assert provider.base_url == "http://localhost:2244"
        assert provider.timeout_seconds == 33
        assert options["provider_model"] == "translator-model"
        assert options["whisper_model"] == "small"
        assert options["model_records"] == speech_model_records()
        settings = cast(TranslationSettings, options["settings"])
        assert settings.dialogue_register == "conversational"
        assert dict(settings.glossary) == {"Captain": "کاپیتان"}
        assert settings.max_batch_cues == 7
        assert settings.max_batch_characters == 800
        assert settings.max_batch_bytes == 1_600
        assert settings.context_cues == 4
        assert options["audio_stream_index"] == 2
        assert options["whisper_model_directory"] == model_directory
        assert options["whisper_device"] == "cpu"
        assert options["whisper_threads"] == 6
        assert options["whisper_initial_prompt"] == "Captain Acme"
        assert options["allow_whisper_model_download"] is True
        assert options["whisper_timeout_seconds"] == 90
        assert options["overwrite"] is True
        assert options["hash_media_streams"] is False
        assert options["decode_seconds"] == 2.5
        assert options["default"] is True
        assert options["forced"] is True
        return speech_pipeline_result(
            media,
            output=output,
            transcription_output=transcription_output,
            subtitle_output=subtitle_output,
        )

    monkeypatch.setattr("lingomux.cli.run_speech_subtitle_pipeline", fake_pipeline)

    result = runner.invoke(
        app,
        [
            "speech",
            str(media),
            "--output",
            str(output),
            "--transcription-output",
            str(transcription_output),
            "--subtitle-output",
            str(subtitle_output),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "translator-model",
            "--whisper-model",
            "small",
            "--allow-network",
            "--model-inventory",
            str(inventory),
            "--audio-track",
            "2",
            "--whisper-model-directory",
            str(model_directory),
            "--whisper-device",
            "cpu",
            "--whisper-threads",
            "6",
            "--whisper-initial-prompt",
            "Captain Acme",
            "--allow-model-download",
            "--whisper-timeout",
            "90",
            "--base-url",
            "http://localhost:2244",
            "--timeout",
            "33",
            "--glossary",
            str(glossary),
            "--register",
            "conversational",
            "--batch-size",
            "7",
            "--max-batch-characters",
            "800",
            "--max-batch-bytes",
            "1600",
            "--context-cues",
            "4",
            "--default",
            "--forced",
            "--no-hash-media",
            "--decode-seconds",
            "2.5",
            "--overwrite",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "audio track   2 (eng)" in result.stdout
    assert "translation   ollama, translator-model" in result.stdout
    assert "result        passed" in result.stdout


def test_speech_uses_default_sidecar_paths(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    output = tmp_path / "movie.fa.mkv"
    media.write_bytes(b"media")
    inventory = speech_model_inventory(tmp_path)

    def fake_pipeline(_media: Path, **options: object) -> SpeechPipelineResult:
        transcription_output = cast(Path, options["transcription_output"])
        subtitle_output = cast(Path, options["subtitle_output"])
        assert transcription_output == output.with_suffix(".en.srt")
        assert subtitle_output == output.with_suffix(".srt")
        return speech_pipeline_result(
            media,
            output=output,
            transcription_output=transcription_output,
            subtitle_output=subtitle_output,
        )

    monkeypatch.setattr("lingomux.cli.run_speech_subtitle_pipeline", fake_pipeline)

    result = runner.invoke(
        app,
        [
            "speech",
            str(media),
            "--output",
            str(output),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "translator-model",
            "--whisper-model",
            "small",
            "--allow-network",
            "--model-inventory",
            str(inventory),
        ],
    )

    assert result.exit_code == 0, result.output
    assert f"transcription {output.with_suffix('.en.srt')}" in result.stdout
    assert f"subtitle      {output.with_suffix('.srt')}" in result.stdout


def test_speech_writes_json_result(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    output = tmp_path / "movie.fa.mkv"
    media.write_bytes(b"media")
    inventory = speech_model_inventory(tmp_path)

    def fake_pipeline(_media: Path, **options: object) -> SpeechPipelineResult:
        return speech_pipeline_result(
            media,
            output=output,
            transcription_output=cast(Path, options["transcription_output"]),
            subtitle_output=cast(Path, options["subtitle_output"]),
        )

    monkeypatch.setattr("lingomux.cli.run_speech_subtitle_pipeline", fake_pipeline)

    result = runner.invoke(
        app,
        [
            "speech",
            str(media),
            "--output",
            str(output),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "translator-model",
            "--whisper-model",
            "small",
            "--allow-network",
            "--model-inventory",
            str(inventory),
            "--json",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["provider_model"] == "translator-model"
    assert payload["whisper_model"] == "small"
    assert payload["transcription"]["audio_stream_index"] == 2


def test_speech_requires_network_consent(tmp_path: Path) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")

    result = runner.invoke(
        app,
        [
            "speech",
            str(media),
            "--output",
            str(tmp_path / "result.mkv"),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "translator-model",
            "--whisper-model",
            "small",
        ],
    )

    assert result.exit_code == 1
    assert "requires --allow-network" in result.stderr


def test_speech_requires_model_inventory(tmp_path: Path) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")

    result = runner.invoke(
        app,
        [
            "speech",
            str(media),
            "--output",
            str(tmp_path / "result.mkv"),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "translator-model",
            "--whisper-model",
            "small",
            "--allow-network",
        ],
    )

    assert result.exit_code == 1
    assert "requires --model-inventory" in result.stderr


def test_speech_reports_service_errors(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")
    inventory = speech_model_inventory(tmp_path)

    def fail_pipeline(_media: Path, **_options: object) -> SpeechPipelineResult:
        raise InvalidInputError("fixture speech failure")

    monkeypatch.setattr("lingomux.cli.run_speech_subtitle_pipeline", fail_pipeline)

    result = runner.invoke(
        app,
        [
            "speech",
            str(media),
            "--output",
            str(tmp_path / "result.mkv"),
            "--from",
            "en",
            "--to",
            "fa",
            "--title",
            "Persian",
            "--model",
            "translator-model",
            "--whisper-model",
            "small",
            "--allow-network",
            "--model-inventory",
            str(inventory),
        ],
    )

    assert result.exit_code == 1
    assert "error: fixture speech failure" in result.stderr


def test_plan_displays_track_subtypes(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "movie.mkv"
    media.write_bytes(b"media")

    def fake_plan(_media: Path, **options: object) -> PipelinePlan:
        assert options["target_subtype"] is SubtitleSubtype.SDH
        return PipelinePlan(
            media=str(media),
            target_language="fa",
            target_subtype=SubtitleSubtype.SDH,
            source_kind="embedded-text",
            source_stream_index=2,
            source_language="en",
            source_subtype=SubtitleSubtype.FULL_DIALOGUE,
            output=str(tmp_path / "movie.fa.mkv"),
            ready_to_run=True,
            steps=[],
        )

    monkeypatch.setattr("lingomux.cli.plan_pipeline", fake_plan)

    result = runner.invoke(
        app,
        ["plan", str(media), "--to", "fa", "--target-subtype", "sdh"],
    )

    assert result.exit_code == 0
    assert "target     fa (sdh)" in result.stdout
    assert "source     embedded-text (full)" in result.stdout


def test_style_command_writes_ass_preferences(tmp_path: Path) -> None:
    subtitle = tmp_path / "source.srt"
    output = tmp_path / "styled.ass"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nStyled subtitle.\n",
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        [
            "style",
            str(subtitle),
            "--output",
            str(output),
            "--language",
            "en",
            "--font-name",
            "Inter",
            "--font-size",
            "56",
            "--primary-color",
            "#F5E6D3",
            "--alignment",
            "8",
            "--margin-vertical",
            "72",
        ],
    )

    assert result.exit_code == 0
    content = output.read_text(encoding="utf-8-sig")
    assert "Style: Default,Inter,56,&H00D3E6F5" in content
    assert ",8,80,80,72,1" in content
    assert "soft-subtitle styles can be overridden" in result.stdout


def test_style_json_reports_effective_settings(tmp_path: Path) -> None:
    subtitle = tmp_path / "source.srt"
    output = tmp_path / "styled.ass"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nStyled subtitle.\n",
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        ["style", str(subtitle), "--output", str(output), "--font-size", "60", "--json"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["style"]["font_size"] == 60
    assert payload["output"] == str(output.resolve())


def test_style_accepts_a_webvtt_input(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    subtitle = tmp_path / "source.vtt"
    output = tmp_path / "styled.ass"
    subtitle.write_text("WEBVTT\n", encoding="utf-8")

    def fake_read(path: Path, *, language: str) -> TimedDocument:
        assert path == subtitle.resolve()
        return TimedDocument(
            language=language,
            cues=[SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="Converted")],
        )

    monkeypatch.setattr("lingomux.cli.read_subtitle", fake_read)

    result = runner.invoke(
        app,
        ["style", str(subtitle), "-o", str(output), "-l", "en"],
    )

    assert result.exit_code == 0
    assert output.is_file()
    assert "Dialogue: 0,0:00:00.00,0:00:01.00" in output.read_text(encoding="utf-8-sig")


def test_burn_runs_as_one_line_with_short_style_options(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    subtitle = tmp_path / "film.fa.srt"
    output = tmp_path / "film.fa.mp4"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nسلام دنیا.\n",
        encoding="utf-8",
    )
    received: dict[str, object] = {}

    def fake_burn(_media: Path, _subtitle: Path, **options: object) -> BurnResult:
        received.update(options)
        style = cast(AssStyle, options["style"])
        return BurnResult(
            output=str(output.resolve()),
            language="fa",
            video_stream_index=0,
            video_encoder="libx264",
            audio_encoder="aac",
            preset="veryfast",
            crf=23,
            pixel_format="yuv420p",
            quick=True,
            cue_count=1,
            warning_count=0,
            style=style,
            verification=BurnVerification(
                video_codec="h264",
                video_stream_count=1,
                audio_stream_count=1,
                chapter_count=0,
                duration_difference_seconds=0.01,
                decoded_seconds=2,
            ),
        )

    monkeypatch.setattr("lingomux.cli.burn_subtitle", fake_burn)

    result = runner.invoke(
        app,
        [
            "burn",
            str(media),
            str(subtitle),
            "-o",
            str(output),
            "-l",
            "fa",
            "-f",
            "Vazirmatn",
            "-s",
            "58",
            "-a",
            "8",
            "-m",
            "70",
            "-q",
            "--opaque-box",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    style = cast(AssStyle, received["style"])
    assert payload["video_encoder"] == "libx264"
    assert payload["verification"]["video_codec"] == "h264"
    assert received["quick"] is True
    assert style.font_name == "Vazirmatn"
    assert style.font_size == 58
    assert style.alignment == 8
    assert style.margin_vertical == 70
    assert style.opaque_box

    human = runner.invoke(
        app,
        ["burn", str(media), str(subtitle), "-o", str(output), "-q"],
    )
    assert human.exit_code == 0
    assert "video      stream 0, libx264" in human.stdout
    assert "quality    veryfast, CRF 23" in human.stdout
    assert "verified   2 decoded seconds" in human.stdout


def test_auto_burn_runs_with_only_media_and_language(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    output = tmp_path / "film.fa.hardsub.mkv"
    media.write_bytes(b"media")
    inventory = speech_model_inventory(tmp_path)
    received: dict[str, object] = {}
    provider = cast(SubtitleAcquisitionProvider, object())

    def fake_provider(**options: object) -> SubtitleAcquisitionProvider:
        policy = cast(ProviderNetworkPolicy, options["policy"])
        assert policy.allow_network is True
        return provider

    def fake_auto(_media: Path, **options: object) -> AutomaticBurnResult:
        received.update(options)
        factory = cast(SubtitleProviderFactory, options["provider_factory"])
        assert factory() is provider
        assert options["translation_provider_factory"] is not None
        style = cast(AssStyle, options["style"])
        burn = BurnResult(
            output=str(output.resolve()),
            language="fa",
            video_stream_index=0,
            video_encoder="h264_nvenc",
            audio_encoder="copy",
            preset="p3",
            crf=23,
            pixel_format="yuv420p",
            quick=True,
            cue_count=806,
            warning_count=0,
            style=style,
            verification=BurnVerification(
                video_codec="h264",
                video_stream_count=1,
                audio_stream_count=1,
                chapter_count=0,
                duration_difference_seconds=0,
                decoded_seconds=2,
            ),
        )
        return AutomaticBurnResult(
            output=str(output.resolve()),
            language="fa",
            selection=AutomaticSubtitleSelection(
                source="provider",
                detail="Fixture candidate file:1",
                provider_id="fixture",
                candidate_id="file:1",
                media_hash_match=True,
            ),
            subtitle_fit=SubtitleMediaFit(
                cue_count=806,
                first_cue_seconds=1.0,
                last_cue_seconds=2_999.0,
                span_seconds=2_998.0,
                media_duration_seconds=3_000.0,
                end_position_ratio=2_999 / 3_000,
                overflow_seconds=0,
                allowed_overflow_seconds=30.0,
                lint_warning_count=0,
            ),
            saved_subtitle=str(tmp_path / "film.fa.lingomux.123456789abc.srt"),
            burn=burn,
            timings=AutomaticBurnTimings(
                inspection_seconds=0.1,
                subtitle_seconds=0.2,
                encoder_probe_seconds=0.1,
                encoding_seconds=12.3,
                total_seconds=12.7,
            ),
        )

    monkeypatch.setattr("lingomux.cli.opensubtitles_from_environment", fake_provider)
    monkeypatch.setattr("lingomux.cli.burn_automatically", fake_auto)

    result = runner.invoke(
        app,
        [
            "auto-burn",
            str(media),
            "-l",
            "fa",
            "--allow-network",
            "--model-inventory",
            str(inventory),
            "-f",
            "Vazirmatn",
            "-s",
            "56",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["selection"]["source"] == "provider"
    assert received["output"] is None
    assert received["video_encoder"] == "auto"
    assert received["quick"] is True
    assert received["save_provider_subtitle"] is True
    assert received["source_language"] is None
    assert received["whisper_fallback"] is False
    assert received["speech_engine"] == "auto"
    assert received["whisper_model"] == "auto"
    assert received["allow_model_download"] is False
    assert received["model_records"] == speech_model_records()
    style = cast(AssStyle, received["style"])
    assert style.font_name == "Vazirmatn"
    assert style.font_size == 56

    human = runner.invoke(app, ["auto-burn", str(media), "-l", "fa", "--allow-network"])
    assert human.exit_code == 0
    assert "subtitle   provider: Fixture candidate file:1" in human.stdout
    assert "saved      " in human.stdout
    assert "timeline   2999.00 of 3000.00 seconds" in human.stdout
    assert "total      12.70 seconds" in human.stdout


def test_burn_reports_service_errors(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    subtitle = tmp_path / "film.srt"
    media.write_bytes(b"media")
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nText.\n",
        encoding="utf-8",
    )

    def fail_burn(_media: Path, _subtitle: Path, **_options: object) -> BurnResult:
        raise InvalidInputError("fixture encoder failure")

    monkeypatch.setattr("lingomux.cli.burn_subtitle", fail_burn)

    result = runner.invoke(
        app,
        ["burn", str(media), str(subtitle), "-o", str(tmp_path / "output.mkv")],
    )

    assert result.exit_code == 1
    assert "fixture encoder failure" in result.stderr


def test_style_reports_invalid_presentation_settings(tmp_path: Path) -> None:
    subtitle = tmp_path / "source.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nText.\n",
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        [
            "style",
            str(subtitle),
            "-o",
            str(tmp_path / "output.ass"),
            "--font-name",
            "Bad,Font",
        ],
    )

    assert result.exit_code == 1
    assert "font name cannot contain commas" in result.stderr


def test_burn_help_shows_the_short_command_options() -> None:
    result = runner.invoke(app, ["burn", "--help"])
    command = cast(TyperGroup, get_command(app))
    burn_command = command.commands["burn"]
    registered_options = {
        option
        for parameter in burn_command.params
        if isinstance(parameter, TyperOption)
        for option in (*parameter.opts, *parameter.secondary_opts)
    }

    assert result.exit_code == 0
    assert {"-q", "--font-size", "--video-encoder"} <= registered_options


def test_auto_burn_help_shows_automatic_and_style_options() -> None:
    result = runner.invoke(app, ["auto-burn", "--help"])
    command = cast(TyperGroup, get_command(app))
    auto_command = command.commands["auto-burn"]
    registered_options = {
        option
        for parameter in auto_command.params
        if isinstance(parameter, TyperOption)
        for option in (*parameter.opts, *parameter.secondary_opts)
    }

    assert result.exit_code == 0
    assert {
        "--local",
        "--embedded",
        "--allow-network",
        "--offline-translation",
        "--whisper",
        "--model-inventory",
        "-s",
        "-q",
    } <= registered_options
    assert "with local tools" in result.stdout


def test_module_cli_writes_a_unicode_output_path(tmp_path: Path) -> None:
    subtitle_text = """1
00:00:01,000 --> 00:00:02,000
First line

2
00:00:03,000 --> 00:00:04,000
Second line

3
00:00:05,000 --> 00:00:06,000
Third line
"""
    reference = tmp_path / "reference.srt"
    candidate = tmp_path / "candidate.srt"
    output = tmp_path / "زیرنویس.srt"
    reference.write_text(subtitle_text, encoding="utf-8")
    candidate.write_text(subtitle_text, encoding="utf-8")

    result = subprocess.run(
        (
            sys.executable,
            "-m",
            "lingomux",
            "sync",
            str(reference),
            str(candidate),
            "--output",
            str(output),
        ),
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="strict",
    )

    assert result.returncode == 0, result.stderr
    assert str(output.resolve()) in result.stdout
    assert output.is_file()
