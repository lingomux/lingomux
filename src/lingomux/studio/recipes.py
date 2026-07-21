from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from lingomux.studio.models import CommandDefinition


class StudioRecipe(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    recipe_id: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    title: str = Field(min_length=1, max_length=100)
    summary: str = Field(min_length=1, max_length=500)
    command: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    category: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    capabilities: tuple[str, ...] = ()
    network_access: bool = False
    featured: bool = False


RECIPES = (
    StudioRecipe(
        recipe_id="automatic-hard-subtitle",
        title="Find and burn a subtitle",
        summary=(
            "Check local, embedded, then provider subtitles and render the selected text "
            "into video."
        ),
        command="auto-burn",
        category="complete-workflow",
        capabilities=("ffmpeg", "ffprobe"),
        network_access=True,
        featured=True,
    ),
    StudioRecipe(
        recipe_id="embedded-track",
        title="Translate an embedded subtitle",
        summary="Extract a text track, translate it, add it to new media, and verify the result.",
        command="run",
        category="complete-workflow",
        capabilities=("ffmpeg", "ffprobe", "ollama"),
        network_access=True,
        featured=True,
    ),
    StudioRecipe(
        recipe_id="speech-track",
        title="Create a translated track from speech",
        summary=(
            "Transcribe selected audio, translate the cues, add a selectable track, and verify it."
        ),
        command="speech",
        category="complete-workflow",
        capabilities=("ffmpeg", "ffprobe", "whisper", "ollama"),
        network_access=True,
        featured=True,
    ),
    StudioRecipe(
        recipe_id="fast-transcript",
        title="Transcribe with faster-whisper",
        summary=(
            "Create an editable SRT with local faster-whisper and optional word timing evidence."
        ),
        command="transcribe-fast",
        category="transcription",
        capabilities=("ffmpeg", "ffprobe", "faster-whisper"),
        featured=True,
    ),
    StudioRecipe(
        recipe_id="aligned-transcript",
        title="Transcribe with WhisperX",
        summary="Create an SRT with word alignment and optional speaker labels.",
        command="transcribe-whisperx",
        category="transcription",
        capabilities=("ffmpeg", "ffprobe", "whisperx"),
    ),
    StudioRecipe(
        recipe_id="bitmap-ocr",
        title="Convert bitmap subtitles",
        summary="Render a supported image subtitle track and recognize its text with Tesseract.",
        command="ocr",
        category="source",
        capabilities=("ffmpeg", "ffprobe", "tesseract"),
        featured=True,
    ),
    StudioRecipe(
        recipe_id="provider-fetch",
        title="Find a matching subtitle",
        summary="Search OpenSubtitles, rank release evidence, and download an approved match.",
        command="fetch-subtitle",
        category="source",
        capabilities=("opensubtitles-key",),
        network_access=True,
    ),
    StudioRecipe(
        recipe_id="local-translation",
        title="Translate an existing subtitle",
        summary=(
            "Translate scene-aware cue batches with a local Ollama model and optional glossary."
        ),
        command="translate",
        category="translation",
        capabilities=("ollama",),
        network_access=True,
    ),
    StudioRecipe(
        recipe_id="audio-sync",
        title="Repair timing from audio",
        summary="Estimate one subtitle offset from speech activity and write a synchronized SRT.",
        command="sync-audio",
        category="timing",
        capabilities=("ffmpeg", "ffprobe"),
    ),
    StudioRecipe(
        recipe_id="selectable-track",
        title="Add a selectable subtitle",
        summary="Copy existing media streams and add a language-tagged subtitle track.",
        command="mux",
        category="delivery",
        capabilities=("ffmpeg", "ffprobe"),
    ),
    StudioRecipe(
        recipe_id="hard-subtitle",
        title="Burn subtitles into video",
        summary="Render styled subtitles into new video and check the encoded output.",
        command="burn",
        category="delivery",
        capabilities=("ffmpeg", "ffprobe"),
    ),
    StudioRecipe(
        recipe_id="inspect-media",
        title="Inspect media tracks",
        summary="List video, audio, subtitle, attachment, and chapter metadata.",
        command="inspect",
        category="diagnostics",
        capabilities=("ffprobe",),
    ),
    StudioRecipe(
        recipe_id="subtitle-check",
        title="Check subtitle quality",
        summary="Find timing, reading-speed, layout, overlap, and language-specific problems.",
        command="lint",
        category="diagnostics",
    ),
)


def build_recipe_catalog(
    commands: tuple[CommandDefinition, ...],
) -> tuple[StudioRecipe, ...]:
    available = {command.name for command in commands}
    return tuple(recipe for recipe in RECIPES if recipe.command in available)
