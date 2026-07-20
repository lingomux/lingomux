from __future__ import annotations

import re
import unicodedata

from lingomux.subtitles.models import SubtitleCue

ARABIC_TO_PERSIAN = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ك": "ک",
    }
)
ARABIC_VARIANTS = frozenset("يىك")
BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
PERSIAN_LETTER = re.compile(r"[\u0620-\u063f\u0641-\u064a\u066e-\u06d3\u06fa-\u06ff]")
ZWNJ_BAD_EDGE = re.compile(r"(?:^\u200c|\u200c$)")
ZWNJ_BAD_NEIGHBOR = re.compile(r"(?:\s\u200c|\u200c\s|\u200c{2,})")


def normalize_persian(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text).translate(ARABIC_TO_PERSIAN)
    normalized = normalized.replace("ـ", "").replace("\u200d", "")
    normalized = re.sub(r"\u200c+", "\u200c", normalized)
    normalized = re.sub(r"\s*\u200c\s*", "\u200c", normalized)
    return normalized


def persian_text_issues(cue: SubtitleCue) -> list[tuple[str, str]]:
    text = cue.text
    issues: list[tuple[str, str]] = []
    variants = sorted(set(text) & ARABIC_VARIANTS)
    if variants:
        rendered = " ".join(f"U+{ord(character):04X}" for character in variants)
        issues.append(
            (
                "fa-arabic-codepoint",
                f"Use Persian Yeh and Kaf code points instead of {rendered}",
            )
        )
    if "ـ" in text:
        issues.append(("fa-tatweel", "Remove Arabic tatweel characters"))
    if "\u200d" in text:
        issues.append(("fa-zwj", "Remove zero-width joiner characters"))
    if set(text) & BIDI_CONTROLS:
        issues.append(("fa-bidi-control", "Remove explicit bidirectional control characters"))
    if ZWNJ_BAD_EDGE.search(text) or ZWNJ_BAD_NEIGHBOR.search(text):
        issues.append(("fa-zwnj-placement", "Check the placement of zero-width non-joiners"))
    if unicodedata.normalize("NFC", text) != text:
        issues.append(("fa-unicode-form", "Normalize the cue to Unicode NFC"))

    letters = [character for character in text if character.isalpha()]
    if len(letters) >= 4 and not PERSIAN_LETTER.search(text):
        issues.append(("fa-script", "Cue marked as Persian contains no Persian letters"))
    return issues
