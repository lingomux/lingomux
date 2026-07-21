from pathlib import Path

from pytest import MonkeyPatch

from lingomux.media.models import MediaReport, StreamInfo
from lingomux.ocr import (
    BitmapCueImage,
    BitmapOcrReport,
    BitmapSubtitleCodec,
    OcrCue,
    TesseractInstallation,
    transcribe_bitmap_subtitles,
)
from lingomux.subtitles import read_srt


def test_transcribe_bitmap_subtitles_writes_srt(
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
        return ocr_result

    monkeypatch.setattr("lingomux.ocr.runner.probe_media", fake_probe)
    monkeypatch.setattr("lingomux.ocr.runner.render_bitmap_cues", fake_render)
    monkeypatch.setattr("lingomux.ocr.runner.inspect_tesseract", fake_inspect)
    monkeypatch.setattr("lingomux.ocr.runner.recognize_bitmap_cues", fake_recognize)

    report = transcribe_bitmap_subtitles(
        media,
        output=output,
        language="fa",
        preprocess=False,
    )

    assert report.cue_count == 1
    assert read_srt(output, language="fa").cues[0].text == "Hello"
