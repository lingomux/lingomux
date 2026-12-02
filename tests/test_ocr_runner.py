from pathlib import Path

import pytest
from pytest import MonkeyPatch

from lingomux.errors import InvalidInputError
from lingomux.media.models import MediaReport, StreamInfo
from lingomux.model_records import ModelRecord
from lingomux.ocr import (
    BitmapCueImage,
    BitmapOcrReport,
    BitmapSubtitleCodec,
    OcrCue,
    TesseractInstallation,
    transcribe_bitmap_subtitles,
)
from lingomux.stages import StageKind, StageRecord, StageState
from lingomux.subtitles import read_srt


def ocr_model_record(name: str = "fas") -> ModelRecord:
    return ModelRecord(
        role="ocr",
        name=name,
        revision="tessdata-4.1.0",
        sha256="a" * 64,
        license="Apache-2.0",
    )


def test_transcribe_bitmap_subtitles_writes_srt(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    output = tmp_path / "film.fa.srt"
    media.write_bytes(b"fixture")
    observed: list[StageRecord] = []
    stream = StreamInfo(
        index=2,
        kind="subtitle",
        codec="hdmv_pgs_subtitle",
        language="fas",
    )
    image = BitmapCueImage(
        path=Path("cue.png"),
        start_us=1_000_000,
        end_us=2_000_000,
        stream_index=2,
        width=1920,
        height=1080,
    )
    ocr_result = BitmapOcrReport(
        codec=BitmapSubtitleCodec.PGS,
        language="fas",
        stream_index=2,
        image_count=1,
        recognized_count=1,
        rejected_count=0,
        cues=(
            OcrCue(
                start_us=1_000_000,
                end_us=2_000_000,
                text="Hello",
                confidence=0.9,
                source_image=Path("cue.png"),
            ),
        ),
    )

    def fake_probe(path: Path) -> MediaReport:
        return MediaReport(path=str(path), format_name="matroska", streams=[stream])

    def fake_render(*args: object, **kwargs: object) -> tuple[BitmapCueImage, ...]:
        return (image,)

    def fake_inspect(path: Path | None) -> TesseractInstallation:
        return TesseractInstallation(
            executable=Path("tesseract"),
            version="5.5.2",
            languages=("fas",),
        )

    def fake_recognize(*args: object, **kwargs: object) -> BitmapOcrReport:
        assert not output.exists()
        return ocr_result

    def stage_callback(record: StageRecord) -> None:
        observed.append(record)
        if record.stage is StageKind.LINT and record.state is StageState.COMPLETED:
            raise RuntimeError("fixture callback failure")

    monkeypatch.setattr("lingomux.ocr.runner.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.ocr.runner.render_bitmap_cues", fake_render)
    monkeypatch.setattr("lingomux.ocr.runner.inspect_tesseract", fake_inspect)
    monkeypatch.setattr("lingomux.ocr.runner.recognize_bitmap_cues", fake_recognize)

    report = transcribe_bitmap_subtitles(
        media,
        output=output,
        language="fa",
        model_records=(ocr_model_record(),),
        preprocess=False,
        stage_callback=stage_callback,
    )

    assert report.cue_count == 1
    assert report.models == (ocr_model_record(),)
    assert read_srt(output, language="fa").cues[0].text == "Hello"
    assert [record.stage for record in report.stages] == [
        StageKind.INSPECT,
        StageKind.EXTRACT,
        StageKind.TRANSCRIBE,
        StageKind.LINT,
        StageKind.PUBLISH,
    ]
    assert all(record.state is StageState.COMPLETED for record in report.stages)
    assert observed[-1] == report.stages[-1]
    assert all(
        resource.location is None
        for record in report.stages
        for resource in (*record.inputs, *record.outputs)
    )
    assert report.stages[-1].outputs[0].size_bytes == output.stat().st_size


def test_transcribe_bitmap_subtitles_rejects_source_replacement(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    output = tmp_path / "film.fa.srt"
    media.write_bytes(b"fixture")
    stream = StreamInfo(
        index=2,
        kind="subtitle",
        codec="hdmv_pgs_subtitle",
        language="fas",
    )
    image = BitmapCueImage(
        path=Path("cue.png"),
        start_us=1_000_000,
        end_us=2_000_000,
        stream_index=2,
        width=1920,
        height=1080,
    )
    observed: list[StageRecord] = []

    def fake_probe(path: Path) -> MediaReport:
        return MediaReport(path=str(path), format_name="matroska", streams=[stream])

    def replacing_render(*args: object, **kwargs: object) -> tuple[BitmapCueImage, ...]:
        media.write_bytes(b"replacement media")
        return (image,)

    def fake_inspect(path: Path | None) -> TesseractInstallation:
        return TesseractInstallation(
            executable=Path("tesseract"),
            version="5.5.2",
            languages=("fas",),
        )

    monkeypatch.setattr("lingomux.ocr.runner.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.ocr.runner.render_bitmap_cues", replacing_render)
    monkeypatch.setattr("lingomux.ocr.runner.inspect_tesseract", fake_inspect)

    with pytest.raises(InvalidInputError, match="Source media changed"):
        transcribe_bitmap_subtitles(
            media,
            output=output,
            language="fa",
            model_records=(ocr_model_record(),),
            preprocess=False,
            stage_callback=observed.append,
        )

    assert not output.exists()
    assert observed[-1].stage is StageKind.EXTRACT
    assert observed[-1].state is StageState.FAILED


def test_transcribe_bitmap_subtitles_rejects_wrong_model_record(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"fixture")
    stream = StreamInfo(
        index=2,
        kind="subtitle",
        codec="hdmv_pgs_subtitle",
        language="fas",
    )

    def fake_probe(path: Path) -> MediaReport:
        return MediaReport(path=str(path), format_name="matroska", streams=[stream])

    monkeypatch.setattr("lingomux.ocr.runner.probe_media", fake_probe)

    with pytest.raises(InvalidInputError, match="not selected model 'fas'"):
        transcribe_bitmap_subtitles(
            media,
            output=tmp_path / "film.fa.srt",
            language="fa",
            model_records=(ocr_model_record("eng"),),
        )
