import json
from collections.abc import Sequence
from typing import assert_type, cast

import pytest

from lingomux.subtitles import SubtitleCue, TimedDocument


def test_timed_document_copies_and_freezes_cues() -> None:
    cue_list = [SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="Hello")]
    document = TimedDocument(language="en", cues=cue_list)
    cue_list.append(SubtitleCue(id="2", start_us=2_000_000, end_us=3_000_000, text="Later"))

    assert_type(document.cues, Sequence[SubtitleCue])
    assert len(document.cues) == 1
    with pytest.raises(AttributeError):
        cast(list[SubtitleCue], document.cues).append(cue_list[1])


def test_timed_document_keeps_json_cues_as_a_list() -> None:
    document = TimedDocument(
        language="en",
        cues=[SubtitleCue(id="1", start_us=0, end_us=1_000_000, text="Hello")],
    )

    payload = json.loads(document.model_dump_json())

    assert isinstance(payload["cues"], list)
    assert payload["cues"][0]["id"] == "1"
