from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.job_state import read_job_checkpoint
from lingomux.manifest import JobManifest, JobStatus, ManifestPathMode, artifact_record
from lingomux.manifest_validation import verify_manifest
from lingomux.media import extract_subtitle, mux_subtitle, probe_media, verify_muxed_media
from lingomux.model_records import ModelRecord
from lingomux.pipeline import run_embedded_subtitle_pipeline
from lingomux.planning import plan_pipeline
from lingomux.stages import StageKind, StageState
from lingomux.studio import StudioSubtitleKind, StudioWorkspace, inspect_workspace_media
from lingomux.translation import (
    TranslationBatch,
    TranslationResult,
    TranslationSettings,
    TranslationText,
)

pytestmark = pytest.mark.integration


class PersianProvider:
    name = "test-provider"

    def __init__(self, *, fail_if_called: bool = False) -> None:
        self.fail_if_called = fail_if_called
        self.call_count = 0

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        self.call_count += 1
        if self.fail_if_called:
            raise AssertionError("Translation must not run while resuming verified media")
        return TranslationResult(
            translations=[TranslationText(cue_id=cue.cue_id, text="آزمایش.") for cue in batch.cues]
        )


class WrongLanguageProvider:
    name = "wrong-language-provider"

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        return TranslationResult(
            translations=[
                TranslationText(cue_id=cue.cue_id, text="This is still English.")
                for cue in batch.cues
            ]
        )


def translation_model_record(name: str = "fixture-model") -> ModelRecord:
    return ModelRecord(
        role="translation",
        name=name,
        revision="translation-revision-1",
        sha256="a" * 64,
        license="LicenseRef-Fixture-Translation",
    )


@pytest.fixture()
def sample_media(tmp_path: Path) -> Path:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    subtitle = tmp_path / "english.srt"
    subtitle.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\nTest subtitle.\n",
        encoding="utf-8",
    )
    media = tmp_path / "source.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x90:r=24:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=2",
            "-i",
            str(subtitle),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:s",
            "-c:v",
            "mpeg4",
            "-q:v",
            "5",
            "-c:a",
            "aac",
            "-c:s",
            "srt",
            "-metadata:s:s:0",
            "language=eng",
            "-metadata:s:s:0",
            "title=English",
            str(media),
        ),
        check=True,
    )
    return media


def test_studio_inspects_generated_media_for_track_selectors(
    sample_media: Path,
    tmp_path: Path,
) -> None:
    inspection = inspect_workspace_media(StudioWorkspace(tmp_path), sample_media.name)

    assert inspection.path == sample_media.name
    assert [stream.kind for stream in inspection.streams] == ["video", "audio", "subtitle"]
    assert inspection.streams[0].width == 160
    assert inspection.streams[1].channels == 1
    assert inspection.streams[2].subtitle_kind is StudioSubtitleKind.TEXT
    assert inspection.streams[2].title == "English"


def test_inspect_extract_mux_and_verify(sample_media: Path, tmp_path: Path) -> None:
    source_report = probe_media(sample_media)
    subtitle_stream = source_report.streams_of_type("subtitle")[0]
    assert [stream.kind for stream in source_report.streams] == ["video", "audio", "subtitle"]

    extracted = extract_subtitle(
        sample_media,
        stream_index=subtitle_stream.index,
        output=tmp_path / "extracted.srt",
    )
    assert "Test subtitle." in extracted.read_text(encoding="utf-8")

    persian = tmp_path / "persian.srt"
    persian.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\nزیرنویس آزمایشی.\n",
        encoding="utf-8",
    )
    output = tmp_path / "output.mkv"
    mux_result = mux_subtitle(
        sample_media,
        persian,
        output=output,
        language="fa",
        title=" Persian ",
        forced=True,
    )
    assert mux_result.verification.passed

    verification = verify_muxed_media(
        sample_media,
        output,
        language="fa",
        title="Persian",
        expected_subtitle=persian,
        forced=True,
        hash_media=True,
        decode_seconds=1,
    )
    assert verification.passed
    assert verification.media_hashes_checked == 3
    assert verification.subtitle_stream_index == 3
    assert verification.subtitle_is_default is False
    assert verification.subtitle_is_forced is True

    replacement = mux_subtitle(
        sample_media,
        persian,
        output=output,
        language="fa",
        title="Persian",
        forced=True,
        overwrite=True,
    )
    assert replacement.verification.passed
    assert Path(replacement.output) == output.resolve()


def test_verification_lints_target_track_without_a_sidecar(
    sample_media: Path,
    tmp_path: Path,
) -> None:
    persian = tmp_path / "short-persian.srt"
    persian.write_text(
        "1\n00:00:00,100 --> 00:00:00,200\n\u0622\u0632\u0645\u0627\u06cc\u0634.\n",
        encoding="utf-8",
    )
    output = tmp_path / "short-target.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(sample_media),
            "-i",
            str(persian),
            "-map",
            "0",
            "-map",
            "1:0",
            "-c",
            "copy",
            "-metadata:s:s:1",
            "language=fas",
            "-metadata:s:s:1",
            "title=Persian",
            "-disposition:s:1",
            "0",
            str(output),
        ),
        check=True,
    )

    report = verify_muxed_media(
        sample_media,
        output,
        language="fa",
        title="Persian",
    )

    codes = {issue.code for issue in report.issues}
    assert "subtitle-content-short-duration" in codes
    assert "subtitle-content-reading-speed" in codes


def test_verification_rejects_changed_video_dimensions(
    sample_media: Path,
    tmp_path: Path,
) -> None:
    persian = tmp_path / "persian.srt"
    persian.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\n\u0622\u0632\u0645\u0627\u06cc\u0634.\n",
        encoding="utf-8",
    )
    output = tmp_path / "resized-video.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(sample_media),
            "-i",
            str(persian),
            "-map",
            "0",
            "-map",
            "1:0",
            "-c",
            "copy",
            "-c:v",
            "mpeg4",
            "-q:v",
            "5",
            "-vf",
            "scale=128:72",
            "-metadata:s:s:1",
            "language=fa",
            "-metadata:s:s:1",
            "title=Persian",
            "-disposition:s:1",
            "0",
            str(output),
        ),
        check=True,
    )

    report = verify_muxed_media(
        sample_media,
        output,
        language="fa",
        title="Persian",
    )

    issue = next(issue for issue in report.issues if issue.code == "stream-codec-parameters")
    assert "width changed from 160 to 128" in issue.message
    assert "height changed from 90 to 72" in issue.message


def test_mux_preserves_an_attachment(sample_media: Path, tmp_path: Path) -> None:
    attachment = tmp_path / "font-note.txt"
    attachment.write_text("generated fixture attachment", encoding="utf-8")
    source = tmp_path / "source-with-attachment.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(sample_media),
            "-map",
            "0",
            "-c",
            "copy",
            "-attach",
            str(attachment),
            "-metadata:s:t:0",
            "mimetype=text/plain",
            str(source),
        ),
        check=True,
    )
    persian = tmp_path / "persian.srt"
    persian.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\nزیرنویس آزمایشی.\n",
        encoding="utf-8",
    )

    result = mux_subtitle(
        source,
        persian,
        output=tmp_path / "output-with-attachment.mkv",
        language="fa",
        title="Persian",
    )

    output_report = probe_media(Path(result.output))
    assert result.verification.passed
    assert len(output_report.streams_of_type("attachment")) == 1
    assert [stream.kind for stream in output_report.streams] == [
        "video",
        "audio",
        "subtitle",
        "subtitle",
        "attachment",
    ]


def test_verification_rejects_a_replaced_attachment_payload(
    sample_media: Path,
    tmp_path: Path,
) -> None:
    original_attachment = tmp_path / "original.ttf"
    original_attachment.write_bytes(b"original attachment payload")
    source = tmp_path / "source-original-attachment.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(sample_media),
            "-map",
            "0",
            "-c",
            "copy",
            "-attach",
            str(original_attachment),
            "-metadata:s:t:0",
            "filename=font.ttf",
            "-metadata:s:t:0",
            "mimetype=application/x-truetype-font",
            str(source),
        ),
        check=True,
    )

    replacement_attachment = tmp_path / "replacement.ttf"
    replacement_attachment.write_bytes(b"replacement attachment bytes")
    persian = tmp_path / "persian.srt"
    persian.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\n\u0622\u0632\u0645\u0627\u06cc\u0634.\n",
        encoding="utf-8",
    )
    output = tmp_path / "output-replaced-attachment.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(source),
            "-i",
            str(persian),
            "-map",
            "0:v",
            "-map",
            "0:a",
            "-map",
            "0:s",
            "-map",
            "1:0",
            "-c",
            "copy",
            "-metadata:s:s:1",
            "language=fa",
            "-metadata:s:s:1",
            "title=Persian",
            "-disposition:s:1",
            "0",
            "-attach",
            str(replacement_attachment),
            "-metadata:s:t:0",
            "filename=font.ttf",
            "-metadata:s:t:0",
            "mimetype=application/x-truetype-font",
            str(output),
        ),
        check=True,
    )

    source_attachment = probe_media(source).streams_of_type("attachment")[0]
    output_attachment = probe_media(output).streams_of_type("attachment")[0]
    assert source_attachment.tags["filename"] == output_attachment.tags["filename"]
    assert source_attachment.tags["mimetype"] == output_attachment.tags["mimetype"]
    assert source_attachment.extradata_hash != output_attachment.extradata_hash

    report = verify_muxed_media(
        source,
        output,
        language="fa",
        title="Persian",
    )

    assert not report.passed
    assert "attachment-hash" in {issue.code for issue in report.issues}


def test_verification_rejects_a_cleared_original_disposition(
    sample_media: Path,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source-hearing-impaired.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(sample_media),
            "-map",
            "0",
            "-c",
            "copy",
            "-disposition:s:0",
            "hearing_impaired",
            str(source),
        ),
        check=True,
    )
    persian = tmp_path / "persian.srt"
    persian.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\nPersian subtitle.\n",
        encoding="utf-8",
    )
    output = tmp_path / "cleared-disposition.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(source),
            "-i",
            str(persian),
            "-map",
            "0",
            "-map",
            "1:0",
            "-c",
            "copy",
            "-disposition:s:0",
            "0",
            "-metadata:s:s:1",
            "language=fa",
            "-metadata:s:s:1",
            "title=Persian",
            "-disposition:s:1",
            "0",
            str(output),
        ),
        check=True,
    )

    source_subtitle = probe_media(source).streams_of_type("subtitle")[0]
    output_subtitle = probe_media(output).streams_of_type("subtitle")[0]
    assert source_subtitle.disposition["hearing_impaired"] == 1
    assert output_subtitle.disposition["hearing_impaired"] == 0

    report = verify_muxed_media(
        source,
        output,
        language="fa",
        title="Persian",
    )

    assert not report.passed
    issue = next(issue for issue in report.issues if issue.code == "stream-disposition")
    assert "hearing_impaired" in issue.message


def test_verification_rejects_shifted_original_streams(
    sample_media: Path,
    tmp_path: Path,
) -> None:
    persian = tmp_path / "persian.srt"
    persian.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\n\u0622\u0632\u0645\u0627\u06cc\u0634.\n",
        encoding="utf-8",
    )
    output = tmp_path / "shifted-original-streams.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-itsoffset",
            "5",
            "-i",
            str(sample_media),
            "-i",
            str(persian),
            "-map",
            "0",
            "-map",
            "1:0",
            "-c",
            "copy",
            "-metadata:s:s:1",
            "language=fa",
            "-metadata:s:s:1",
            "title=Persian",
            "-disposition:s:1",
            "0",
            str(output),
        ),
        check=True,
    )

    source_video = probe_media(sample_media).streams_of_type("video")[0]
    output_video = probe_media(output).streams_of_type("video")[0]
    source_start = source_video.start_seconds
    output_start = output_video.start_seconds
    assert source_start is not None
    assert output_start is not None
    assert source_start == 0.0
    assert output_start - source_start > 4.9

    report = verify_muxed_media(
        sample_media,
        output,
        language="fa",
        title="Persian",
        hash_media=True,
    )

    codes = {issue.code for issue in report.issues}
    assert "stream-timing" in codes
    assert "stream-hash" not in codes
    assert report.media_hashes_checked == 3


def test_verification_rejects_retimed_packets(
    sample_media: Path,
    tmp_path: Path,
) -> None:
    persian = tmp_path / "persian.srt"
    persian.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\n\u0622\u0632\u0645\u0627\u06cc\u0634.\n",
        encoding="utf-8",
    )
    output = tmp_path / "retimed-original-streams.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-itsscale",
            "1.1",
            "-i",
            str(sample_media),
            "-i",
            str(persian),
            "-map",
            "0",
            "-map",
            "1:0",
            "-c",
            "copy",
            "-metadata:s:s:1",
            "language=fa",
            "-metadata:s:s:1",
            "title=Persian",
            "-disposition:s:1",
            "0",
            str(output),
        ),
        check=True,
    )

    report = verify_muxed_media(
        sample_media,
        output,
        language="fa",
        title="Persian",
        hash_media=True,
    )

    codes = {issue.code for issue in report.issues}
    assert "packet-timing" in codes
    assert "stream-hash" not in codes
    assert report.media_hashes_checked == 3


def test_verification_rejects_replaced_original_subtitle(
    sample_media: Path,
    tmp_path: Path,
) -> None:
    replacement = tmp_path / "replacement-english.srt"
    replacement.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\nChanged subtitle.\n",
        encoding="utf-8",
    )
    persian = tmp_path / "persian.srt"
    persian.write_text(
        "1\n00:00:00,100 --> 00:00:01,500\n\u0622\u0632\u0645\u0627\u06cc\u0634.\n",
        encoding="utf-8",
    )
    output = tmp_path / "replaced-original-subtitle.mkv"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(sample_media),
            "-i",
            str(replacement),
            "-i",
            str(persian),
            "-map",
            "0:v",
            "-map",
            "0:a",
            "-map",
            "1:0",
            "-map",
            "2:0",
            "-c",
            "copy",
            "-metadata:s:s:0",
            "language=eng",
            "-metadata:s:s:0",
            "title=English",
            "-disposition:s:0",
            "0",
            "-metadata:s:s:1",
            "language=fa",
            "-metadata:s:s:1",
            "title=Persian",
            "-disposition:s:1",
            "0",
            str(output),
        ),
        check=True,
    )

    report = verify_muxed_media(
        sample_media,
        output,
        language="fa",
        title="Persian",
        hash_media=True,
    )

    codes = {issue.code for issue in report.issues}
    assert "stream-hash" in codes
    assert "packet-timing" not in codes
    assert report.media_hashes_checked == 3


def test_plan_blocks_mp4_mov_text_packaging(sample_media: Path, tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    subprocess.run(
        (
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(sample_media),
            "-map",
            "0",
            "-c",
            "copy",
            "-c:s",
            "mov_text",
            str(source),
        ),
        check=True,
    )

    plan = plan_pipeline(source, target_language="fa", source_language="en")

    assert not plan.ready_to_run
    assert plan.source_stream_index == 2
    assert "mov_text" in plan.steps[-2].detail


def test_run_embedded_pipeline_writes_manifest(sample_media: Path, tmp_path: Path) -> None:
    media_output = tmp_path / "result.fa.mkv"
    subtitle_output = tmp_path / "result.fa.srt"
    manifest_output = tmp_path / "result.fa.lingomux.json"

    result = run_embedded_subtitle_pipeline(
        sample_media,
        output=media_output,
        subtitle_output=subtitle_output,
        manifest_output=manifest_output,
        source_language="en",
        target_language="fa",
        title="Persian",
        provider=PersianProvider(),
        model_name="fixture-model",
        settings=TranslationSettings(
            source_language="en",
            target_language="fa",
            glossary={"Test": "آزمایش"},
        ),
        model_records=(translation_model_record(),),
        decode_seconds=1,
        forced=True,
    )

    assert result.verification.passed
    assert result.translation_quality.error_count == 0
    assert media_output.is_file()
    assert subtitle_output.is_file()
    manifest_text = manifest_output.read_text(encoding="utf-8")
    manifest = JobManifest.model_validate_json(manifest_text)
    assert '"status": "complete"' in manifest_text
    assert '"sha256":' in manifest_text
    assert manifest.schema_version == "4"
    assert manifest.status is JobStatus.COMPLETE
    assert manifest.models == (translation_model_record(),)
    assert result.models == manifest.models
    assert [item.role for item in manifest.outputs] == ["media-output", "subtitle-output"]
    assert manifest.stages[-1].stage is StageKind.PUBLISH
    assert manifest.stages[-1].state is StageState.COMPLETED
    evidence_values = {
        value.name: value.value
        for stage in manifest.stages
        for evidence in stage.evidence
        for value in evidence.values
    }
    assert evidence_values["subtitle-title"] == "Persian"
    assert evidence_values["subtitle-default"] is False
    assert evidence_values["subtitle-forced"] is True
    assert evidence_values["hash-media-streams"] is True
    assert evidence_values["decode-seconds"] == 1
    assert evidence_values["dialogue-register"] == "natural dialogue"
    assert len(str(evidence_values["glossary-sha256"])) == 64
    for stage in manifest.stages:
        runtime = next(item for item in stage.evidence if item.code == "stage-runtime")
        runtime_values = {item.name: item.value for item in runtime.values}
        assert isinstance(runtime_values["duration-us"], int)
        assert runtime_values["duration-us"] >= 0
        assert isinstance(runtime_values["device"], str)
        assert isinstance(runtime_values["cache-hit"], bool)
    assert "fixture-model" in manifest_text
    assert "Test" not in manifest_text
    assert verify_manifest(manifest_output).passed
    assert not media_output.with_suffix(".lingomux.state.json").exists()


def test_run_embedded_pipeline_resumes_verified_publication(
    sample_media: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lingomux import pipeline as pipeline_module

    media_output = tmp_path / "resumed.fa.mkv"
    subtitle_output = tmp_path / "resumed.fa.srt"
    manifest_output = tmp_path / "resumed.fa.lingomux.json"
    checkpoint_output = tmp_path / "resumed.state.json"
    original_promote = pipeline_module.promote_outputs

    def interrupt_publication(*_args: object, **_kwargs: object) -> None:
        raise InvalidInputError("fixture publication interruption")

    first_provider = PersianProvider()
    monkeypatch.setattr(pipeline_module, "promote_outputs", interrupt_publication)
    with pytest.raises(InvalidInputError, match="publication interruption"):
        run_embedded_subtitle_pipeline(
            sample_media,
            output=media_output,
            subtitle_output=subtitle_output,
            manifest_output=manifest_output,
            checkpoint_output=checkpoint_output,
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=first_provider,
            model_name="fixture-model",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=(translation_model_record(),),
            hash_media_streams=False,
            hash_artifacts=False,
            decode_seconds=0,
        )

    checkpoint = read_job_checkpoint(checkpoint_output)
    assert first_provider.call_count == 1
    assert all(Path(artifact.path).is_file() for artifact in checkpoint.artifacts)
    assert (
        JobManifest.model_validate_json(manifest_output.read_text(encoding="utf-8")).status
        is JobStatus.FAILED
    )

    monkeypatch.setattr(pipeline_module, "promote_outputs", original_promote)
    second_provider = PersianProvider(fail_if_called=True)
    result = run_embedded_subtitle_pipeline(
        sample_media,
        output=media_output,
        subtitle_output=subtitle_output,
        manifest_output=manifest_output,
        checkpoint_output=checkpoint_output,
        source_language="en",
        target_language="fa",
        title="Persian",
        provider=second_provider,
        model_name="fixture-model",
        settings=TranslationSettings(source_language="en", target_language="fa"),
        model_records=(translation_model_record(),),
        hash_media_streams=False,
        hash_artifacts=False,
        decode_seconds=0,
    )

    assert result.resumed
    assert second_provider.call_count == 0
    assert all(stage.state is StageState.SKIPPED for stage in result.stages[1:-1])
    for stage in result.stages[1:-1]:
        runtime = next(item for item in stage.evidence if item.code == "stage-runtime")
        values = {item.name: item.value for item in runtime.values}
        assert values["cache-hit"] is True
        assert values["device"] == "checkpoint"
    assert media_output.is_file()
    assert subtitle_output.is_file()
    assert not checkpoint_output.exists()
    assert verify_manifest(manifest_output).passed


def test_run_embedded_pipeline_salts_manifest_paths(sample_media: Path, tmp_path: Path) -> None:
    media_output = tmp_path / "private-result.fa.mkv"
    subtitle_output = tmp_path / "private-result.fa.srt"
    manifest_output = tmp_path / "private-result.fa.lingomux.json"
    path_salt = b"fixture path salt"

    run_embedded_subtitle_pipeline(
        sample_media,
        output=media_output,
        subtitle_output=subtitle_output,
        manifest_output=manifest_output,
        source_language="en",
        target_language="fa",
        title="Persian",
        provider=PersianProvider(),
        model_name="fixture-model",
        settings=TranslationSettings(source_language="en", target_language="fa"),
        model_records=(translation_model_record(),),
        decode_seconds=0,
        manifest_path_privacy=ManifestPathMode.SALTED,
        manifest_path_salt=path_salt,
    )

    manifest = json.loads(manifest_output.read_text(encoding="utf-8"))
    expected_input = artifact_record(
        sample_media,
        role="media",
        include_hash=True,
        path_mode=ManifestPathMode.SALTED,
        path_salt=path_salt,
    )
    recorded_paths = [item["path"] for item in manifest["inputs"] + manifest["outputs"]]

    assert manifest["path_privacy_mode"] == "salted"
    assert manifest["inputs"][0]["path"] == expected_input.path
    assert all(path.startswith("sha256:") for path in recorded_paths)
    assert sample_media.name not in manifest_output.read_text(encoding="utf-8")
    assert path_salt.hex() not in manifest_output.read_text(encoding="utf-8")


def test_pipeline_rejects_wrong_target_script(sample_media: Path, tmp_path: Path) -> None:
    media_output = tmp_path / "wrong-language.mkv"
    subtitle_output = tmp_path / "wrong-language.srt"
    manifest_output = tmp_path / "wrong-language.json"

    with pytest.raises(InvalidInputError, match="blocking lint errors"):
        run_embedded_subtitle_pipeline(
            sample_media,
            output=media_output,
            subtitle_output=subtitle_output,
            manifest_output=manifest_output,
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=WrongLanguageProvider(),
            model_name="fixture-model",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=(translation_model_record(),),
        )

    assert not media_output.exists()
    assert not subtitle_output.exists()
    manifest = JobManifest.model_validate_json(manifest_output.read_text(encoding="utf-8"))
    assert manifest.status is JobStatus.FAILED
    assert manifest.models == (translation_model_record(),)
    assert manifest.stages[-1].stage is StageKind.LINT
    assert manifest.stages[-1].state is StageState.FAILED


def test_pipeline_keeps_old_artifacts_after_late_failure(
    sample_media: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media_output = tmp_path / "existing.mkv"
    subtitle_output = tmp_path / "existing.srt"
    manifest_output = tmp_path / "existing.json"
    media_output.write_bytes(b"old media")
    subtitle_output.write_text("old subtitle", encoding="utf-8")
    manifest_output.write_text("old manifest", encoding="utf-8")

    tool_collection_calls = 0

    def fail_tool_collection() -> list[object]:
        nonlocal tool_collection_calls
        tool_collection_calls += 1
        if tool_collection_calls == 1:
            raise InvalidInputError("fixture manifest failure")
        return []

    monkeypatch.setattr("lingomux.pipeline.collect_tool_status", fail_tool_collection)

    with pytest.raises(InvalidInputError, match="fixture manifest failure"):
        run_embedded_subtitle_pipeline(
            sample_media,
            output=media_output,
            subtitle_output=subtitle_output,
            manifest_output=manifest_output,
            source_language="en",
            target_language="fa",
            title="Persian",
            provider=PersianProvider(),
            model_name="fixture-model",
            settings=TranslationSettings(source_language="en", target_language="fa"),
            model_records=(translation_model_record(),),
            overwrite=True,
            decode_seconds=0,
        )

    assert media_output.read_bytes() == b"old media"
    assert subtitle_output.read_text(encoding="utf-8") == "old subtitle"
    assert manifest_output.read_text(encoding="utf-8") == "old manifest"
    failure_manifest = JobManifest.model_validate_json(
        (tmp_path / "existing.failed.json").read_text(encoding="utf-8")
    )
    assert failure_manifest.status is JobStatus.FAILED
    assert failure_manifest.models == (translation_model_record(),)
    assert failure_manifest.stages[-1].stage is StageKind.PUBLISH
    assert failure_manifest.outputs == ()
    checkpoint = read_job_checkpoint(media_output.with_suffix(".lingomux.state.json"))
    assert {artifact.role for artifact in checkpoint.artifacts} == {
        "packaged-media",
        "stage-results",
        "target-subtitle",
    }
    assert all(Path(artifact.path).is_file() for artifact in checkpoint.artifacts)
    assert not list(tmp_path.glob(".*.lingomux.backup.*"))
