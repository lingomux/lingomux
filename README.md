# LingoMux

LingoMux builds selectable translated subtitle tracks and checks the finished media file.

I started this project because adding one missing subtitle language still means combining subtitle sites, speech models, translation services, sync tools, and FFmpeg by hand. LingoMux turns that work into an inspectable pipeline and leaves the source media unchanged.

> [!IMPORTANT]
> LingoMux is pre-alpha software. The staged commands work, but the single-command pipeline, speech recognition, and subtitle synchronization are not implemented yet.

## What works now

- Inspect streams, chapters, codecs, languages, titles, and dispositions with ffprobe.
- Plan the strongest available subtitle source without changing a file.
- Extract embedded text subtitles as UTF-8 SRT.
- Fit external source timing to a known-good SRT reference using text anchors.
- Translate scene-sized cue batches through a local Ollama model.
- Pass nearby dialogue, a register, and a user glossary to the translation provider.
- Check SRT timing, overlap, reading speed, line limits, and Persian Unicode rules.
- Add an SRT track to a new Matroska file without encoding video or audio.
- Reopen the result, check track metadata, compare packet hashes, and decode a sample.

Persian is the first language profile. It gives the project a concrete test case for right-to-left text, ZWNJ, mixed-direction lines, and translation register. The internal subtitle document uses BCP 47 tags and is not tied to Persian.

## Install for development

LingoMux requires Python 3.11 or later, FFmpeg, and ffprobe. The repository uses [uv](https://docs.astral.sh/uv/) for environment and lock-file management.

```console
git clone https://github.com/lingomux/lingomux.git
cd lingomux
uv sync --all-groups
uv run lingomux doctor
```

`mkvmerge` is reported by `doctor` but is not required by the current FFmpeg-based Matroska path.

## Try the staged pipeline

Start by inspecting the proposed work:

```console
uv run lingomux plan film.mkv --from en --to fa
uv run lingomux inspect film.mkv
```

Extract the selected text track. `--track` is the absolute stream index printed by `inspect`.

```console
uv run lingomux extract film.mkv --track 2 --output film.en.srt
```

Translate with an Ollama model already installed on your computer:

```console
uv run lingomux translate film.en.srt \
  --from en \
  --to fa \
  --model MODEL_NAME \
  --glossary glossary.json \
  --allow-network \
  --output film.fa.srt
```

The glossary is a JSON object:

```json
{
  "Captain": "کاپیتان",
  "Central Station": "ایستگاه مرکزی"
}
```

Check the translated subtitle before packaging it:

```console
uv run lingomux lint film.fa.srt --language fa --strict
```

If an external source-language subtitle needs timing correction, align it to an embedded reference before translation:

```console
uv run lingomux sync embedded.en.srt external.en.srt \
  --language en \
  --output external.synced.en.srt
```

The command fits a global offset and small timing-rate difference. It rejects weak anchor coverage, large rate changes, and high residual error.

Add the track to a new Matroska file, then run the deeper verification pass:

```console
uv run lingomux mux film.mkv film.fa.srt \
  --language fa \
  --title Persian \
  --output film.fa.mkv

uv run lingomux verify film.mkv film.fa.mkv \
  --language fa \
  --title Persian \
  --subtitle film.fa.srt \
  --hash-media
```

LingoMux never overwrites input media. An existing output also requires `--overwrite`.

## Translation behavior

The provider receives cue IDs and text, not timestamps or paths. Cues are grouped within scene boundaries and sent with a small amount of dialogue before and after the requested batch. The response must return every requested ID exactly once. Invalid multi-cue responses are retried as smaller batches.

This structure helps with pronouns, recurring names, idioms, and character register. It does not prove that the translation is ready for publication. Persian output still needs review by a fluent speaker watching the video.

Remote calls require `--allow-network`, including calls to a local Ollama HTTP endpoint. No hosted provider is enabled by default.

## Project layout

```text
src/lingomux/
  media/          ffprobe, extraction, muxing, verification
  subtitles/      timed cue model, SRT, lint, Persian rules
  translation/    provider contract, batching, Ollama adapter
  cli.py           staged command interface
  planning.py      read-only pipeline decisions
tests/
  integration/    generated media tested with FFmpeg
  fixtures/       stable parser input
docs/              architecture, research, roadmap
```

The [architecture notes](docs/architecture.md) describe trust boundaries and stage contracts. The [research notes](docs/research.md) record the evidence behind context batching, alignment, subtitle constraints, and Persian handling.

## Development checks

```console
uv run ruff format --check .
uv run ruff check .
uv run pyright
uv run pytest
```

The integration test generates a short MKV, extracts its English subtitle, adds Persian, checks metadata, compares video and audio packet hashes, and decodes the result.

The organization-wide [contribution guide](https://github.com/lingomux/.github/blob/main/CONTRIBUTING.md) covers issue scope and review expectations.

## Safety and legal scope

Subtitle files and model responses are treated as untrusted input. Media commands use argument arrays rather than shell interpolation. Output is written to a temporary sibling file, verified, and moved into place only after checks pass.

Users are responsible for having the rights needed to process media and subtitle text, and for following each subtitle provider's terms. LingoMux does not bypass DRM.

## License

LingoMux is licensed under the Apache License 2.0.
