from pathlib import Path

from pytest import MonkeyPatch
from typer.testing import CliRunner

from lingomux.cli import app
from lingomux.model_records import ModelInventory, ModelRecord, write_model_inventory
from lingomux.ocr import (
    BitmapOcrReport,
    BitmapOcrTranscriptionReport,
    BitmapSubtitleCodec,
)

runner = CliRunner()


def ocr_model_record() -> ModelRecord:
    return ModelRecord(
        role="ocr",
        name="fas",
        revision="tessdata-4.1.0",
        sha256="a" * 64,
        license="Apache-2.0",
    )


def test_ocr_command_requires_model_inventory(tmp_path: Path) -> None:
    media = tmp_path / "film.mkv"
    media.write_bytes(b"fixture")

    invoked = runner.invoke(
        app,
        ["ocr", str(media), "--output", str(tmp_path / "film.fa.srt"), "--language", "fa"],
    )

    assert invoked.exit_code == 1
    assert "requires --model-inventory" in invoked.stderr


def test_ocr_command_passes_bitmap_options(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    media = tmp_path / "film.mkv"
    output = tmp_path / "film.fa.srt"
    inventory = tmp_path / "models.json"
    media.write_bytes(b"fixture")
    write_model_inventory(ModelInventory(models=(ocr_model_record(),)), inventory)
    seen: dict[str, object] = {}
    result = BitmapOcrReport(
        codec=BitmapSubtitleCodec.PGS,
        language="fas",
        stream_index=3,
        image_count=2,
        recognized_count=0,
        rejected_count=2,
        cues=(),
    )
    report = BitmapOcrTranscriptionReport(
        output=output,
        stream_index=3,
        codec=BitmapSubtitleCodec.PGS,
        language="fa",
        ocr_language="fas",
        cue_count=0,
        rejected_count=2,
        tesseract_version="tesseract 5.5.2",
        models=(ocr_model_record(),),
        result=result,
    )

    def fake_transcribe(source: Path, **kwargs: object) -> BitmapOcrTranscriptionReport:
        seen.update(kwargs)
        assert source == media
        return report

    monkeypatch.setattr("lingomux.cli.transcribe_bitmap_subtitles", fake_transcribe)

    invoked = runner.invoke(
        app,
        [
            "ocr",
            str(media),
            "--output",
            str(output),
            "--language",
            "fa",
            "--stream",
            "3",
            "--ocr-language",
            "fas",
            "--model-inventory",
            str(inventory),
            "--scale",
            "3",
        ],
    )

    assert invoked.exit_code == 0
    assert seen["stream_index"] == 3
    assert seen["ocr_language"] == "fas"
    assert seen["model_records"] == (ocr_model_record(),)
    assert "2 rejected" in invoked.stdout
    assert "tessdata-4.1.0" in invoked.stdout
