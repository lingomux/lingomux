import math

import pytest

from lingomux.errors import ExternalToolError
from lingomux.ocr import parse_tesseract_tsv

HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tconf\ttext\n"


def test_parse_tesseract_tsv_keeps_line_breaks() -> None:
    payload = HEADER + (
        "5\t1\t1\t1\t1\t1\t90.0\tHello\n"
        "5\t1\t1\t1\t1\t2\t80.0\tworld\n"
        "5\t1\t1\t1\t2\t1\t100.0\tAgain\n"
    )

    result = parse_tesseract_tsv(payload)

    assert result.text == "Hello world\nAgain"
    assert result.word_count == 3
    assert result.confidence is not None
    assert math.isclose(result.confidence, 0.9)


def test_parse_tesseract_tsv_rejects_missing_columns() -> None:
    with pytest.raises(ExternalToolError, match="columns"):
        parse_tesseract_tsv("text\nHello\n")
