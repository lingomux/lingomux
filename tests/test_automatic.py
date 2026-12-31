from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from pytest import MonkeyPatch

import lingomux
from lingomux.acquisition.workflow import SubtitleAcquisitionReport
from lingomux.automatic import (
    burn_automatically,
    find_local_subtitle,
    select_cached_speech_model,
    select_embedded_subtitle,
)
from lingomux.errors import InvalidInputError, TranslationPairUnavailableError
from lingomux.media import BurnResult, BurnVerification
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.model_records import ModelRecord
from lingomux.subtitles import AssStyle
from lingomux.transcription import FasterWhisperTranscriptionReport, WhisperTranscriptionReport
from lingomux.transcription.discovery import PythonModuleRuntime
from lingomux.translation import TranslationBatch, TranslationResult, TranslationText

VALID_PERSIAN_SRT = "1\n00:00:00,100 --> 00:00:01,500\nاین یک زیرنویس فارسی است.\n"


def _model_records(
    *,
    speech: str | None = None,
    translation: str | None = None,
) -> tuple[ModelRecord, ...]:
    records: list[ModelRecord] = []
    if speech is not None:
        records.append(
            ModelRecord(
                role="speech-recognition",
                name=speech,
                revision="speech-revision-1",
                sha256="a" * 64,
                license="LicenseRef-Fixture-Speech",
            )
        )
    if translation is not None:
        records.append(
            ModelRecord(
                role="translation",
                name=translation,
                revision="translation-revision-1",
                sha256="b" * 64,
                license="LicenseRef-Fixture-Translation",
            )
        )
    return tuple(records)


def _media_report(media: Path, *streams: StreamInfo) -> MediaReport:
    return MediaReport(
        path=str(media.resolve()),
        format_name="matroska",
        duration_seconds=2.0,
        streams=list(streams),
    )


def _burn_result(output: Path, *, encoder: str = "h264_nvenc") -> BurnResult:
    return BurnResult(
        output=str(output.resolve()),
        language="fa",
        video_stream_index=0,
        video_encoder=encoder,
        audio_encoder="copy",
        preset="p3" if encoder == "h264_nvenc" else "veryfast",
        crf=23,
        pixel_format="yuv420p",
        quick=True,
        cue_count=1,
        warning_count=0,
        style=AssStyle(),
        verification=BurnVerification(
            video_codec="h264",
            video_stream_count=1,
            audio_stream_count=1,
            chapter_count=0,
            duration_difference_seconds=0,
            decoded_seconds=1,
        ),
    )


def _use_media_report(monkeypatch: MonkeyPatch, report: MediaReport) -> None:
    def fake_probe(_path: Path) -> MediaReport:
        return report

    monkeypatch.setattr("lingomux.automatic.probe_media", fake_probe)


def test_find_local_subtitle_prefers_a_checked_target_language_file(tmp_path: Path) -> None:
    media = tmp_path / "Example.Show.S03E05.mkv"
    media.write_bytes(b"media")
    plain = tmp_path / "Example.Show.S03E05.fa.srt"
    checked = tmp_path / "Example.Show.S03E05.fa.cleaned.srt"
    sdh = tmp_path / "Example.Show.S03E05.fa.sdh.srt"
    unrelated = tmp_path / "Example.Show.S03E05.en.srt"
    for path in (plain, checked, sdh, unrelated):
        path.write_text("subtitle", encoding="utf-8")

    assert find_local_subtitle(media, language="fa") == checked.resolve()


def test_automatic_workflow_is_in_the_library_api() -> None:
    assert lingomux.burn_automatically is burn_automatically


def test_automatic_model_selects_a_cached_faster_model(tmp_path: Path) -> None:
    snapshot = tmp_path / "models--Systran--faster-whisper-large-v3" / "snapshots" / "revision"
    snapshot.mkdir(parents=True)
    (snapshot / "config.json").write_text("{}", encoding="utf-8")
    (snapshot / "model.bin").write_bytes(b"model")

    selected = select_cached_speech_model(
        "faster-whisper",
        "auto",
        source_language="en",
        model_directory=tmp_path,
        allow_model_download=False,
    )

    assert selected == "large-v3"


def test_automatic_model_selects_a_cached_openai_model(tmp_path: Path) -> None:
    (tmp_path / "small.pt").write_bytes(b"model")

    selected = select_cached_speech_model(
        "whisper",
        "auto",
        source_language="en",
        model_directory=tmp_path,
        allow_model_download=False,
    )

    assert selected == "small"


def test_automatic_model_requires_a_cache_without_download_consent(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="No cached faster-whisper model"):
        select_cached_speech_model(
            "faster-whisper",
            "auto",
            source_language=None,
            model_directory=tmp_path,
            allow_model_download=False,
        )


def test_find_local_subtitle_accepts_persian_name(tmp_path: Path) -> None:
    media = tmp_path / "film.mp4"
    media.write_bytes(b"media")
    subtitle = tmp_path / "film.Persian.srt"
    subtitle.write_text(VALID_PERSIAN_SRT, encoding="utf-8")

    assert find_local_subtitle(media, language="fas") == subtitle.resolve()


def test_find_local_subtitle_accepts_a_short_release_prefix(tmp_path: Path) -> None:
    media = tmp_path / "Example.Show.S03E05.720p.WEB-DL.mkv"
    media.write_bytes(b"media")
    subtitle = tmp_path / "Example.Show.S03E05.fa.cleaned.srt"
    subtitle.write_text("subtitle", encoding="utf-8")

    assert find_local_subtitle(media, language="fa") == subtitle.resolve()


def test_find_local_subtitle_rejects_another_release_prefix(tmp_path: Path) -> None:
    media = tmp_path / "Example.Show.S03E05.720p.WEB-DL.mkv"
    media.write_bytes(b"media")
    (tmp_path / "Different.Show.S03E05.fa.srt").write_text("subtitle", encoding="utf-8")

    assert find_local_subtitle(media, language="fa") is None


def test_find_local_subtitle_ignores_forced_tracks(tmp_path: Path) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    (tmp_path / "film.fa.forced.srt").write_text("subtitle", encoding="utf-8")

    assert find_local_subtitle(media, language="fa") is None


def test_select_embedded_subtitle_prefers_full_dialogue() -> None:
    report = MediaReport(
        path="film.mkv",
        format_name="matroska",
        streams=[
            StreamInfo(
                index=2,
                kind="subtitle",
                codec="subrip",
                language="fas",
                title="Forced",
                disposition={"forced": 1, "default": 1},
            ),
            StreamInfo(index=3, kind="subtitle", codec="ass", language="fa", title="Full"),
            StreamInfo(index=4, kind="subtitle", codec="hdmv_pgs_subtitle", language="fa"),
        ],
    )

    selected = select_embedded_subtitle(report, language="fa-IR")

    assert selected is not None
    assert selected.index == 3


def test_automatic_burn_uses_local_subtitle_without_provider(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    subtitle = tmp_path / "film.fa.srt"
    subtitle.write_text(VALID_PERSIAN_SRT, encoding="utf-8")
    output = tmp_path / "film.fa.hardsub.mkv"
    report = _media_report(media, StreamInfo(index=0, kind="video", codec="h264"))
    burn_calls: list[dict[str, object]] = []

    _use_media_report(monkeypatch, report)
    monkeypatch.setattr("lingomux.automatic.select_automatic_video_encoder", lambda: "h264_nvenc")

    def fake_burn(_media: Path, selected: Path, **options: object) -> BurnResult:
        assert selected == subtitle.resolve()
        assert options["media_report"] is report
        assert options["video_encoder"] == "h264_nvenc"
        burn_calls.append(options)
        return _burn_result(output)

    monkeypatch.setattr("lingomux.automatic.burn_subtitle", fake_burn)

    def reject_provider() -> object:
        raise AssertionError("provider should not be created")

    result = burn_automatically(
        media,
        language="fa",
        provider_factory=reject_provider,  # type: ignore[arg-type]
    )

    assert result.output == str(output.resolve())
    assert result.selection.source == "local"
    assert result.burn.video_encoder == "h264_nvenc"
    assert burn_calls


def test_automatic_burn_skips_an_unusable_local_candidate(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    rejected = tmp_path / "film.fa.checked.srt"
    rejected.write_text("not an srt", encoding="utf-8")
    selected = tmp_path / "film.fa.srt"
    selected.write_text(VALID_PERSIAN_SRT, encoding="utf-8")
    output = tmp_path / "film.fa.hardsub.mkv"
    report = _media_report(media, StreamInfo(index=0, kind="video", codec="h264"))

    _use_media_report(monkeypatch, report)
    monkeypatch.setattr("lingomux.automatic.select_automatic_video_encoder", lambda: "libx264")

    def fake_burn(_media: Path, subtitle: Path, **_options: object) -> BurnResult:
        assert subtitle == selected.resolve()
        return _burn_result(output, encoder="libx264")

    monkeypatch.setattr("lingomux.automatic.burn_subtitle", fake_burn)

    result = burn_automatically(media, language="fa")

    assert result.selection.source == "local"
    assert result.selection.detail == str(selected.resolve())


def test_automatic_burn_extracts_an_embedded_target(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    output = tmp_path / "out.mkv"
    stream = StreamInfo(index=3, kind="subtitle", codec="subrip", language="fa")
    report = _media_report(media, StreamInfo(index=0, kind="video", codec="h264"), stream)

    _use_media_report(monkeypatch, report)
    monkeypatch.setattr("lingomux.automatic.select_automatic_video_encoder", lambda: "libx264")

    def fake_extract(_media: Path, **options: object) -> Path:
        extracted = Path(str(options["output"]))
        extracted.write_text(VALID_PERSIAN_SRT, encoding="utf-8")
        assert options["media_report"] is report
        return extracted

    def fake_burn(_media: Path, selected: Path, **options: object) -> BurnResult:
        assert selected.read_text(encoding="utf-8") == VALID_PERSIAN_SRT
        assert options["video_encoder"] == "libx264"
        return _burn_result(output, encoder="libx264")

    monkeypatch.setattr("lingomux.automatic.extract_subtitle", fake_extract)
    monkeypatch.setattr("lingomux.automatic.burn_subtitle", fake_burn)

    result = burn_automatically(media, language="fa", output=output)

    assert result.selection.source == "embedded"
    assert result.selection.stream_index == 3


@pytest.mark.parametrize("bilingual", [False, True])
def test_automatic_burn_translates_an_embedded_source_offline(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    bilingual: bool,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    output = tmp_path / "out.mkv"
    source_stream = StreamInfo(index=4, kind="subtitle", codec="subrip", language="en")
    streams = [StreamInfo(index=0, kind="video", codec="h264"), source_stream]
    if bilingual:
        streams.append(StreamInfo(index=2, kind="subtitle", codec="subrip", language="ko"))
    report = _media_report(media, *streams)
    attempted: list[str] = []

    _use_media_report(monkeypatch, report)
    monkeypatch.setattr("lingomux.automatic.select_automatic_video_encoder", lambda: "libx264")

    def fake_extract(_media: Path, **options: object) -> Path:
        extracted = Path(str(options["output"]))
        text = "좋은 아침" if options["stream_index"] == 2 else "Good morning"
        extracted.write_text(
            f"1\n00:00:00,100 --> 00:00:01,500\n{text}\n",
            encoding="utf-8",
        )
        return extracted

    class OfflineProvider:
        name = "fixture-offline"

        def translate(self, batch: TranslationBatch) -> TranslationResult:
            attempted.append(batch.source_language)
            if batch.source_language == "ko":
                raise TranslationPairUnavailableError("No installed Korean to Persian path")
            return TranslationResult(
                translations=[
                    TranslationText(cue_id=cue.cue_id, text="صبح بخیر") for cue in batch.cues
                ]
            )

    def fake_burn(_media: Path, selected: Path, **_options: object) -> BurnResult:
        assert "صبح بخیر" in selected.read_text(encoding="utf-8")
        return _burn_result(output, encoder="libx264")

    monkeypatch.setattr("lingomux.automatic.extract_subtitle", fake_extract)
    monkeypatch.setattr("lingomux.automatic.burn_subtitle", fake_burn)

    result = burn_automatically(
        media,
        language="fa",
        output=output,
        translation_provider_factory=OfflineProvider,
        model_records=_model_records(translation="fixture-offline"),
    )

    assert result.selection.source == "translated"
    assert result.selection.translated_from == "en"
    assert result.selection.translation_provider == "fixture-offline"
    assert result.subtitle_fit.cue_count == 1
    assert attempted == (["ko", "en"] if bilingual else ["en"])


def test_automatic_burn_transcribes_then_translates_offline(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    output = tmp_path / "out.mkv"
    report = _media_report(
        media,
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="audio", codec="aac", language="en"),
    )

    _use_media_report(monkeypatch, report)
    monkeypatch.setattr("lingomux.automatic.select_automatic_video_encoder", lambda: "libx264")

    def fake_transcribe(_media: Path, **options: object) -> WhisperTranscriptionReport:
        assert options["media_report"] is report
        assert options["model"] == "small"
        assert options["allow_model_download"] is False
        subtitle = Path(str(options["output"]))
        subtitle.write_text(
            "1\n00:00:00,100 --> 00:00:01,500\nGood morning\n",
            encoding="utf-8",
        )
        return WhisperTranscriptionReport(
            output=str(subtitle),
            language="en",
            audio_stream_index=1,
            audio_track_language="en",
            model="small",
            device="cuda",
            cue_count=1,
            duration_us=1_500_000,
            warning_count=0,
            selection_reasons=("explicit stream",),
        )

    class OfflineProvider:
        name = "fixture-offline"

        def translate(self, batch: TranslationBatch) -> TranslationResult:
            return TranslationResult(
                translations=[
                    TranslationText(cue_id=cue.cue_id, text="صبح بخیر") for cue in batch.cues
                ]
            )

    def fake_burn(_media: Path, selected: Path, **_options: object) -> BurnResult:
        assert "صبح بخیر" in selected.read_text(encoding="utf-8")
        return _burn_result(output, encoder="libx264")

    monkeypatch.setattr("lingomux.automatic.transcribe_media_with_whisper", fake_transcribe)
    monkeypatch.setattr("lingomux.automatic.burn_subtitle", fake_burn)

    result = burn_automatically(
        media,
        language="fa",
        output=output,
        translation_provider_factory=OfflineProvider,
        source_language="en",
        whisper_fallback=True,
        speech_engine="whisper",
        whisper_model="small",
        whisper_device="cuda",
        audio_stream_index=1,
        model_records=_model_records(
            speech="small",
            translation="fixture-offline",
        ),
    )

    assert result.selection.source == "translated"
    assert result.selection.transcription_engine == "whisper"
    assert result.selection.transcription_model == "small"
    assert result.selection.translated_from == "en"
    assert result.saved_subtitle is not None


def test_automatic_translation_stops_without_a_model_record(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    source_stream = StreamInfo(index=4, kind="subtitle", codec="subrip", language="en")
    report = _media_report(media, StreamInfo(index=0, kind="video", codec="h264"), source_stream)
    _use_media_report(monkeypatch, report)

    def fake_extract(_media: Path, **options: object) -> Path:
        extracted = Path(str(options["output"]))
        extracted.write_text(
            "1\n00:00:00,100 --> 00:00:01,500\nGood morning\n",
            encoding="utf-8",
        )
        return extracted

    class UnusedProvider:
        name = "fixture-offline"

        def translate(self, batch: TranslationBatch) -> TranslationResult:
            del batch
            raise AssertionError("translation must not start without a model record")

    monkeypatch.setattr("lingomux.automatic.extract_subtitle", fake_extract)

    with pytest.raises(InvalidInputError, match="Missing model records for roles: translation"):
        burn_automatically(
            media,
            language="fa",
            output=tmp_path / "out.mkv",
            translation_provider_factory=UnusedProvider,
        )

    assert not (tmp_path / "out.mkv").exists()


def test_automatic_burn_prefers_discovered_faster_whisper(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    output = tmp_path / "out.mkv"
    report = _media_report(
        media,
        StreamInfo(index=0, kind="video", codec="h264"),
        StreamInfo(index=1, kind="audio", codec="aac", language="fa"),
    )
    python = tmp_path / "python.exe"
    python.write_bytes(b"python")

    _use_media_report(monkeypatch, report)
    monkeypatch.setattr("lingomux.automatic.select_automatic_video_encoder", lambda: "libx264")

    def fake_discovery(**_options: object) -> PythonModuleRuntime:
        return PythonModuleRuntime(
            executable=python,
            python_version="3.12.10",
            package="faster-whisper",
            package_version="1.2.1",
        )

    def fake_transcribe(_media: Path, **options: object) -> FasterWhisperTranscriptionReport:
        assert options["python_executable"] == python.resolve()
        assert options["media_report"] is report
        assert options["compute_type"] == "int8"
        subtitle = Path(str(options["output"]))
        subtitle.write_text(VALID_PERSIAN_SRT, encoding="utf-8")
        return cast(
            FasterWhisperTranscriptionReport,
            SimpleNamespace(output=str(subtitle), language="fa", model="small"),
        )

    def fake_burn(_media: Path, selected: Path, **_options: object) -> BurnResult:
        assert selected.read_text(encoding="utf-8") == VALID_PERSIAN_SRT
        return _burn_result(output, encoder="libx264")

    monkeypatch.setattr("lingomux.automatic.discover_python_module", fake_discovery)
    monkeypatch.setattr(
        "lingomux.automatic.transcribe_media_with_faster_whisper",
        fake_transcribe,
    )
    monkeypatch.setattr("lingomux.automatic.burn_subtitle", fake_burn)

    result = burn_automatically(
        media,
        language="fa",
        output=output,
        source_language="fa",
        whisper_fallback=True,
        whisper_model="small",
        faster_compute_type="int8",
        model_records=_model_records(speech="small"),
    )

    assert result.selection.source == "transcribed"
    assert result.selection.transcription_engine == "faster-whisper"
    assert result.selection.transcription_model == "small"


def test_automatic_burn_uses_provider_only_as_fallback(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    output = tmp_path / "out.mkv"
    report = _media_report(media, StreamInfo(index=0, kind="video", codec="h264"))
    provider = object()

    _use_media_report(monkeypatch, report)
    monkeypatch.setattr("lingomux.automatic.select_automatic_video_encoder", lambda: "libx264")

    def fake_acquire(selected_provider: object, _media: Path, **options: object) -> object:
        assert selected_provider is provider
        assert not options.get("allow_tied_best", False)
        directory = Path(str(options["output_directory"]))
        subtitle = directory / "film.fa.srt"
        subtitle.write_text(VALID_PERSIAN_SRT, encoding="utf-8")
        return SubtitleAcquisitionReport(
            output=str(subtitle),
            provider_id="fixture",
            provider_name="Fixture Subtitles",
            candidate_id="file:1",
            source_file_name="film.fa.srt",
            downloaded_bytes=8,
            candidate_count=2,
            media_hash_match=True,
            synchronized=False,
        )

    def fake_burn(_media: Path, selected: Path, **options: object) -> BurnResult:
        assert selected.read_text(encoding="utf-8") == VALID_PERSIAN_SRT
        return _burn_result(output, encoder="libx264")

    monkeypatch.setattr("lingomux.automatic.acquire_media_subtitle", fake_acquire)
    monkeypatch.setattr("lingomux.automatic.burn_subtitle", fake_burn)

    result = burn_automatically(
        media,
        language="fa",
        output=output,
        provider_factory=lambda: provider,  # type: ignore[return-value]
    )

    assert result.selection.source == "provider"
    assert result.selection.provider_id == "fixture"
    assert result.selection.media_hash_match is True
    assert result.saved_subtitle is not None
    saved = Path(result.saved_subtitle)
    assert saved.name.startswith("film.fa.lingomux.")
    assert saved.read_text(encoding="utf-8") == VALID_PERSIAN_SRT

    def reject_provider() -> object:
        raise AssertionError("cached subtitle should avoid the provider")

    repeated = burn_automatically(
        media,
        language="fa",
        output=tmp_path / "second.mkv",
        provider_factory=reject_provider,  # type: ignore[arg-type]
    )

    assert repeated.selection.source == "local"
    assert repeated.selection.detail == str(saved.resolve())


def test_automatic_burn_can_leave_provider_subtitle_temporary(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    output = tmp_path / "out.mkv"
    report = _media_report(media, StreamInfo(index=0, kind="video", codec="h264"))

    _use_media_report(monkeypatch, report)
    monkeypatch.setattr("lingomux.automatic.select_automatic_video_encoder", lambda: "libx264")

    def fake_acquire(_provider: object, _media: Path, **options: object) -> object:
        subtitle = Path(str(options["output_directory"])) / "film.fa.srt"
        subtitle.write_text(VALID_PERSIAN_SRT, encoding="utf-8")
        return SubtitleAcquisitionReport(
            output=str(subtitle),
            provider_id="fixture",
            provider_name="Fixture Subtitles",
            candidate_id="file:1",
            source_file_name="film.fa.srt",
            downloaded_bytes=8,
            candidate_count=1,
            media_hash_match=False,
            synchronized=False,
        )

    monkeypatch.setattr("lingomux.automatic.acquire_media_subtitle", fake_acquire)

    def fake_burn(_media: Path, _subtitle: Path, **_options: object) -> BurnResult:
        return _burn_result(output, encoder="libx264")

    monkeypatch.setattr("lingomux.automatic.burn_subtitle", fake_burn)

    result = burn_automatically(
        media,
        language="fa",
        output=output,
        provider_factory=lambda: object(),  # type: ignore[return-value]
        save_provider_subtitle=False,
    )

    assert result.saved_subtitle is None
    assert not tuple(tmp_path.glob("film.fa.lingomux.*.srt"))


def test_automatic_burn_leaves_tied_download_for_manual_selection(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "Film.2026.mkv"
    media.write_bytes(b"media")
    _use_media_report(
        monkeypatch, _media_report(media, StreamInfo(index=0, kind="video", codec="h264"))
    )

    def reject_tie(_provider: object, _media: Path, **options: object) -> object:
        assert not options.get("allow_tied_best", False)
        raise InvalidInputError("Best subtitle match is tied; pass --candidate-id")

    monkeypatch.setattr("lingomux.automatic.acquire_media_subtitle", reject_tie)
    with pytest.raises(InvalidInputError, match="Best subtitle match is tied"):
        burn_automatically(
            media,
            language="fa",
            provider_factory=lambda: object(),  # type: ignore[return-value]
        )
    assert not list(tmp_path.glob("*.hardsub.mkv"))


def test_automatic_burn_requires_a_source(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    report = _media_report(media, StreamInfo(index=0, kind="video", codec="h264"))
    _use_media_report(monkeypatch, report)

    with pytest.raises(InvalidInputError, match="no translatable source"):
        burn_automatically(media, language="fa")


def test_automatic_burn_reports_a_rejected_local_source(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"media")
    (tmp_path / "film.fa.srt").write_text("not an srt", encoding="utf-8")
    report = _media_report(media, StreamInfo(index=0, kind="video", codec="h264"))
    _use_media_report(monkeypatch, report)

    with pytest.raises(InvalidInputError, match=r"rejected film\.fa\.srt"):
        burn_automatically(media, language="fa")
