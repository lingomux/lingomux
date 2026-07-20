import pytest

from lingomux.media.models import StreamInfo
from lingomux.subtitles import SubtitleSubtype, infer_subtitle_subtype


@pytest.mark.parametrize(
    ("title", "disposition", "expected"),
    [
        ("English", {}, SubtitleSubtype.FULL_DIALOGUE),
        ("English Forced", {}, SubtitleSubtype.FORCED),
        ("Songs and Signs", {}, SubtitleSubtype.SIGNS),
        ("English Signs", {}, SubtitleSubtype.SIGNS),
        ("English SDH", {}, SubtitleSubtype.SDH),
        ("Closed Captions", {}, SubtitleSubtype.SDH),
        ("Director Commentary", {}, SubtitleSubtype.COMMENTARY),
        ("Karaoke Lyrics", {}, SubtitleSubtype.LYRICS),
        ("English", {"forced": 1}, SubtitleSubtype.FORCED),
        ("English", {"hearing_impaired": 1}, SubtitleSubtype.SDH),
        ("English", {"comment": 1}, SubtitleSubtype.COMMENTARY),
    ],
)
def test_infer_subtitle_subtype(
    title: str,
    disposition: dict[str, int],
    expected: SubtitleSubtype,
) -> None:
    stream = StreamInfo(
        index=2,
        kind="subtitle",
        codec="subrip",
        title=title,
        disposition=disposition,
    )

    assert infer_subtitle_subtype(stream) is expected


def test_subtype_title_matching_uses_whole_words() -> None:
    stream = StreamInfo(index=2, kind="subtitle", codec="subrip", title="Account Notes")

    assert infer_subtitle_subtype(stream) is SubtitleSubtype.FULL_DIALOGUE
