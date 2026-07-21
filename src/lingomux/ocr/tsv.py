from __future__ import annotations

import csv
import io
from collections import defaultdict

from pydantic import BaseModel, ConfigDict, Field

from lingomux.errors import ExternalToolError

MAXIMUM_TSV_CHARACTERS = 5_000_000


class TesseractOcrResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(max_length=100_000)
    confidence: float | None = Field(default=None, ge=0, le=1)
    word_count: int = Field(ge=0)


def parse_tesseract_tsv(payload: str) -> TesseractOcrResult:
    if len(payload) > MAXIMUM_TSV_CHARACTERS:
        raise ExternalToolError("Tesseract TSV output exceeds the parser limit")
    reader = csv.DictReader(io.StringIO(payload), delimiter="\t")
    required = {"level", "block_num", "par_num", "line_num", "conf", "text"}
    if reader.fieldnames is None or not required.issubset(reader.fieldnames):
        raise ExternalToolError("Tesseract returned invalid TSV columns")
    lines: dict[tuple[int, int, int], list[str]] = defaultdict(list)
    confidences: list[float] = []
    for row in reader:
        text = (row.get("text") or "").strip()
        if not text or row.get("level") != "5":
            continue
        try:
            key = (
                int(row["block_num"]),
                int(row["par_num"]),
                int(row["line_num"]),
            )
            confidence = float(row["conf"])
        except (KeyError, TypeError, ValueError) as error:
            raise ExternalToolError("Tesseract returned invalid TSV values") from error
        lines[key].append(text)
        if 0 <= confidence <= 100:
            confidences.append(confidence / 100)
    rendered = "\n".join(" ".join(words) for _, words in sorted(lines.items()))
    average = sum(confidences) / len(confidences) if confidences else None
    return TesseractOcrResult(
        text=rendered,
        confidence=average,
        word_count=sum(len(words) for words in lines.values()),
    )
