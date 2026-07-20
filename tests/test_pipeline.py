from pathlib import Path

import pytest

from lingomux.errors import InvalidInputError
from lingomux.pipeline import run_embedded_subtitle_pipeline
from lingomux.translation import (
    TranslationBatch,
    TranslationResult,
    TranslationSettings,
)


class UnusedProvider:
    name = "unused"

    def translate(self, batch: TranslationBatch) -> TranslationResult:
        del batch
        raise AssertionError("Provider must not run for invalid pipeline settings")


@pytest.mark.parametrize(
    ("source_language", "target_language", "settings", "message"),
    [
        (
            "en",
            "fa",
            TranslationSettings(source_language="de", target_language="fa"),
            "source language",
        ),
        (
            "en",
            "fa",
            TranslationSettings(source_language="en", target_language="de"),
            "target language",
        ),
    ],
)
def test_pipeline_rejects_language_setting_mismatch(
    source_language: str,
    target_language: str,
    settings: TranslationSettings,
    message: str,
    tmp_path: Path,
) -> None:
    with pytest.raises(InvalidInputError, match=message):
        run_embedded_subtitle_pipeline(
            tmp_path / "missing.mkv",
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language=source_language,
            target_language=target_language,
            title="Persian",
            provider=UnusedProvider(),
            model_name="unused",
            settings=settings,
        )


def test_pipeline_rejects_an_empty_title_before_media_work(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="title cannot be empty"):
        run_embedded_subtitle_pipeline(
            tmp_path / "missing.mkv",
            output=tmp_path / "output.mkv",
            subtitle_output=tmp_path / "output.srt",
            manifest_output=tmp_path / "output.json",
            source_language="en",
            target_language="fa",
            title="  ",
            provider=UnusedProvider(),
            model_name="unused",
            settings=TranslationSettings(source_language="en", target_language="fa"),
        )
