# LingoMux

[![CI](https://github.com/lingomux/lingomux/actions/workflows/ci.yml/badge.svg)](https://github.com/lingomux/lingomux/actions/workflows/ci.yml)
[![Release v0.1.0a1](https://img.shields.io/badge/release-v0.1.0a1-72e2b4)](https://github.com/lingomux/lingomux/releases/tag/v0.1.0a1)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-72e2b4)](https://www.python.org/)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-72e2b4)](LICENSE)

LingoMux adds a missing subtitle language to a video as a selectable track, then checks that the finished media still contains the original streams.

![LingoMux subtitle workflow](docs/assets/lingomux-workflow.svg)

I started this project because the job still requires several disconnected tools. You inspect the container, find or create source text, fix timing, translate dialogue, check subtitle rules, call FFmpeg, and reopen the result. LingoMux turns that work into one inspectable pipeline while keeping every stage available as its own command.

> [!IMPORTANT]
> LingoMux is pre-alpha software. Keep source media and subtitle backups. Speech recognition,
> provider matching, bitmap OCR, and timing checks still need human review before publication.

## What works today

| Capability | Command | Status |
| --- | --- | --- |
| Check required tools | `doctor` | Available |
| Inspect streams and chapters | `inspect` | Available |
| Validate an embedded text track | `validate` | Available |
| Choose a language and track subtype | `plan` | Available |
| Extract embedded text | `extract` | Available |
| Create SRT from local audio | `transcribe` | Available through installed Whisper |
| Create word-timed SRT with faster-whisper | `transcribe-fast` | Available through an installed Python package |
| Create aligned SRT with WhisperX | `transcribe-whisperx` | Available through an installed Python package |
| Fit timing to an SRT reference | `sync` | Available |
| Fit coarse timing to speech activity | `sync-audio` | Available |
| Translate with nearby cue context | `translate` | Available through Ollama or offline Argos packages |
| Check subtitle quality | `lint` | Available, including Persian rules |
| Set font and layout preferences | `style` | Available through ASS |
| Burn subtitles into video | `burn` | Available with checked H.264 or H.265 encoding |
| Find, build, and burn a target subtitle automatically | `auto-burn` | Available through retrieval, offline translation, or optional Whisper |
| Add a selectable media track | `mux` | Available for MKV, MP4, M4V, and MOV |
| Verify a finished container | `verify` | Available |
| Verify a job manifest and artifacts | `verify-manifest` | Available |
| Upgrade a version 3 manifest | `migrate-manifest` | Available |
| Run the embedded text path | `run` | Available |
| Run audio through translation in one command | `speech` | Available through installed Whisper |
| Search OpenSubtitles by local file | `search-subtitles` | Available with an API key and network consent |
| Search OpenSubtitles by film or episode name | `search-title` | Available with an API key and network consent |
| Download a ranked match by file or name | `fetch-subtitle`, `fetch-title` | Available with an API key and network consent |
| Find, validate, and optionally sync a subtitle | `acquire` | Available with an API key and network consent |
| Convert a bitmap track with Tesseract | `ocr` | Available with Tesseract language data |
| Review SRT beside local video | `review` | Available on a token-guarded loopback server |
| Run guided workflows in a local app | `ui` | Available for every CLI command |
| Control Studio from a phone | `mobile` | Available through an SSH port forward |

The current release target is local media with at least one embedded text subtitle in a known source language. Persian is the first target profile, but the timed document and provider contracts use BCP 47 language tags.

## How it works

```mermaid
flowchart LR
    A[Inspect] --> B{Target track exists?}
    B -->|Yes| C[Validate or stop]
    B -->|No| D{Text source exists?}
    D -->|Yes| E[Extract SRT]
    D -->|No| F[Transcribe with installed Whisper]
    E --> G[Translate gap-bounded cue batches]
    F --> G
    G --> H[Lint target text]
    H --> I[Mux new MKV]
    I --> J[Round-trip and verify]
    J --> K[Commit media, sidecar, and manifest]
```

Translation providers receive stable cue IDs, source text, nearby dialogue, a register, and glossary entries. They do not receive timestamps or file paths. Only application code can change timing or construct media commands.

## Requirements

- Python 3.11 or later
- [uv](https://docs.astral.sh/uv/)
- [FFmpeg and ffprobe](https://ffmpeg.org/download.html) on `PATH`

[Argos Translate](https://github.com/argosopentech/argos-translate) is optional for translation
without an LLM or local server. Install it in the LingoMux Python environment and install the
language packages you need. [Ollama](https://ollama.com/download) is optional for contextual
translation with a local model you have chosen and tested.
[OpenAI Whisper](https://github.com/openai/whisper) is optional.
LingoMux can find its command on `PATH` or its package in a discoverable Python environment.
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) is also discovered across local Python
environments and is preferred by the automatic speech fallback when installed. Model downloads
stay disabled unless `--allow-model-download` is present. `mkvmerge` is also optional.
`lingomux doctor` reports command-line tools.

The `burn` command requires an FFmpeg build with the libass `ass` filter. Common FFmpeg packages include it. FFmpeg reports a direct filter error when a local build does not.

## Install the public alpha

Install the published wheel as an isolated command-line tool:

```console
uv tool install "https://github.com/lingomux/lingomux/releases/download/v0.1.0a1/lingomux-0.1.0a1-py3-none-any.whl"
lingomux doctor
```

This works in CMD, PowerShell, and POSIX shells. The release page also contains the source archive,
CycloneDX dependency inventory, and SHA-256 checksums. Optional translation, speech recognition,
and OCR engines are installed separately on the same computer.

See the [v0.1.0a1 release](https://github.com/lingomux/lingomux/releases/tag/v0.1.0a1) for
known limits before processing important media.

## Install from the repository

```console
git clone https://github.com/lingomux/lingomux.git
cd lingomux
uv sync --all-groups
uv run lingomux doctor
```

The repository examples use `uv run`. After installing the package into an active environment,
the same commands work in CMD, PowerShell, and POSIX shells by starting with `lingomux`.

Expected tool check:

```text
ffmpeg     required ffmpeg version ...
ffprobe    required ffprobe version ...
mkvmerge   optional not found
whisper    optional not found
```

## Fast automatic hard subtitles

This is the shortest path when the target subtitle can be found locally, in the media, or through
OpenSubtitles. It does not call Ollama or an LLM:

```powershell
lingomux auto-burn "Example.Show.S03E05.mkv" -l fa --allow-network
```

The command checks these sources in order:

1. A language-tagged sidecar such as `Example.Show.S03E05.fa.srt` or
   `Example.Show.S03E05.fa.cleaned.srt`.
2. A full-dialogue text track embedded in the media.
3. OpenSubtitles, using file hash and release evidence, when a key and `--allow-network` are
   present.
4. A local or embedded source-language subtitle translated by installed Argos packages.
5. Installed faster-whisper or OpenAI Whisper when `--whisper` is present, followed by Argos when
   the detected speech language differs from the target.

Each candidate is parsed before encoding. Blocking cue errors, an incompatible language script,
or a subtitle that ends well after the media causes that candidate to be skipped. The command
prints the accepted cue count and timeline. Accepted provider or generated subtitles are saved as
content-addressed `.lingomux` sidecars, so a retry or style change does not repeat the expensive
stage. Pass `--temporary-subtitle` to disable that behavior.

The default output is `Example.Show.S03E05.fa.hardsub.mkv`. MKV copies compatible source audio.
The video encoder is selected by a real startup check: working NVIDIA NVENC is preferred, with
libx264 as the fallback. Quick settings are on by default. The command prints subtitle lookup,
encoding, and total elapsed time.

Local and embedded sources need no API key and do not contact a provider, so this shorter form is
enough when either one exists:

```powershell
lingomux auto-burn "Example.Show.S03E05.mkv" -l fa
```

For offline English to Persian translation, install Argos and its language package in the same
environment as LingoMux. Package installation uses the network once; translation runs locally:

```powershell
uv pip install argostranslate
uv run argospm update
uv run argospm install translate-en_fa
lingomux auto-burn "Example.Show.S03E05.mkv" -l fa --from en --model-inventory models.json
```

If the video has no text subtitle, opt in to cached local Whisper transcription on the same line:

```powershell
lingomux auto-burn "Example.Show.S03E05.mkv" -l fa --from en --whisper --model-inventory models.json
```

The default `--speech-engine auto` selects a discovered faster-whisper installation first, then
OpenAI Whisper. Use `--speech-engine whisper` or `--speech-engine faster-whisper` to require one.
Automatic translation requires a `translation` record. Speech fallback also requires a
`speech-recognition` record. Retrieval, local subtitle selection, and embedded target selection do
not require model records.
The command does not download a model by default. Cache the model first, or add
`--allow-model-download` for the initial run. Speech transcription and Argos translation are model
outputs. The timing, script, number, glossary, and subtitle rules can reject clear failures, but
they cannot prove that every line has the intended meaning. Review remains necessary for a release.

The [offline automation and speed plan](docs/offline-automation.md) records the tool comparison,
decision order, current evidence, and next performance work.

Appearance settings stay in the same command:

```powershell
lingomux auto-burn "Example.Show.S03E05.mkv" -l fa --allow-network -f Vazirmatn -s 56 -a 2 -m 72 --opaque-box
```

Use `--subtitle PATH` to bypass discovery, `--video-encoder libx264` for a fixed encoder,
`--quality` for the slower quality defaults, or `--sync-audio` to run speech-activity alignment on
a downloaded SRT. The source video is never replaced unless a separate output path is explicitly
the source, which is rejected.

## Open the local Studio

Studio exposes the CLI through a local browser interface. Choose the directory that contains the
media and subtitle files you want to work with:

<picture>
  <source media="(max-width: 700px)" srcset="docs/assets/studio-mobile.png">
  <img src="docs/assets/studio-home.png" alt="LingoMux Studio home screen with local tool status and common subtitle workflows">
</picture>

*Studio checks local tools first and labels workflows that need network access or a model download.*

```powershell
lingomux ui --workspace "C:\Videos"
```

The app reports installed tools, presents common workflows, and builds each form from the current
CLI command schema. It shows copyable PowerShell, Command Prompt, and POSIX commands before a job
starts. Completed outputs appear as downloads on the job card.

![Auto Burn command form with local paths, Persian selected, and an exact PowerShell preview](docs/assets/studio-command.png)

*Every form shows the local command before it can start a job.*

Studio runs on `127.0.0.1`. A one-time launch token creates an HttpOnly session cookie, write
requests require a separate CSRF token, and paths cannot leave the selected workspace. Network
access, model downloads, overwrites, browser launches, and in-place edits require a confirmation
when they are active. Use `--no-open` to print the local URL without opening a browser:

```console
lingomux ui --workspace ./media --no-open
```

The terminal remains the source of truth. Every Studio form includes the exact command so a short
workflow can move back to CMD or PowerShell without translating settings by hand.

To control Studio from a phone while FFmpeg and Whisper stay on the computer, run one command on
the computer:

```powershell
lingomux mobile --ssh username@computer --workspace "C:\Videos"
```

The command prints an SSH local-forward command and a token-bearing phone URL. Configure that
forward in the phone's SSH client, then open the URL in the phone browser. Studio remains bound to
`127.0.0.1`; only the exact forwarded loopback port is accepted. See the
[mobile guide](docs/mobile.md) for setup, security boundaries, and the separate review tunnel.

## Use it as a Python library

The supported top-level API exposes automatic hard subtitles, planning, both translated subtitle
pipelines, manifest schema loading, and manifest verification. Media and subtitle stage services
stay in their named packages:

```python
from pathlib import Path

from lingomux import plan_pipeline
from lingomux.media import validate_subtitle_track

media = Path("film.mkv")
plan = plan_pipeline(media, source_language="en", target_language="fa")
track_report = validate_subtitle_track(media, stream_index=2, strict=True)

if not track_report.passed:
    raise RuntimeError("The selected subtitle track needs review")
```

The automatic library path uses the same local, embedded, provider, offline translation,
transcription, encoding, and verification logic as `auto-burn`. Factories stay lazy, so a local
target does not initialize a provider or translation engine:

```python
from pathlib import Path

from lingomux import burn_automatically
from lingomux.acquisition import ProviderNetworkPolicy, opensubtitles_from_environment
from lingomux.translation import ArgosProvider

policy = ProviderNetworkPolicy(allow_network=True)
result = burn_automatically(
    Path("film.mkv"),
    language="fa",
    provider_factory=lambda: opensubtitles_from_environment(policy=policy),
    translation_provider_factory=ArgosProvider,
)
print(result.output, result.timings.total_seconds)
```

Public packages include a `py.typed` marker, so type checkers can inspect their annotations.
`LingoMuxError` is the stable base exception for application error handling.

Acquisition is also available as a typed service:

```python
from pathlib import Path

from lingomux.acquisition import (
    ProviderNetworkPolicy,
    acquire_media_subtitle,
    opensubtitles_from_environment,
)

provider = opensubtitles_from_environment(
    policy=ProviderNetworkPolicy(allow_network=True),
)
report = acquire_media_subtitle(provider, Path("film.mkv"), language="fa")
print(report.output)
```

## One-command example

First inspect the proposed work. `plan` never changes a file or contacts a provider.

```console
uv run lingomux plan film.mkv --from en --to fa
```

For a library that mixes full dialogue, forced tracks, SDH, commentary, lyrics, and signs, request the target type explicitly:

```console
uv run lingomux plan episode.mkv --from en --to fa --target-subtype sdh
```

Source selection prefers full dialogue, then SDH, then an unclassified text track. Forced, signs-only, commentary, and lyrics tracks are not selected as full-dialogue translation sources unless you pass their stream index. Qualified language tags are compared without treating conflicting regions or scripts as the same language.

Example plan:

```text
target     fa
source     embedded-text
stream     2
output     film.fa.mkv

ready    inspect      Read 3 streams and 0 chapters
ready    extract      Extract text subtitle stream 2 as UTF-8 SRT
ready    translate    Translate gap-bounded cue batches from en to fa network
ready    validate     Apply timing and fa language checks
ready    mux          Add a selectable Matroska track with video and audio stream copy
ready    verify       Check stream inventory, metadata, packet hashes, and decoding
```

Run that path with an Ollama model already installed on your computer:

```console
uv run lingomux run film.mkv \
  --from en \
  --to fa \
  --title Persian \
  --model MODEL_NAME \
  --model-inventory models.json \
  --glossary glossary.json \
  --allow-network \
  --output film.fa.mkv
```

On PowerShell, run the same command on one line:

```powershell
uv run lingomux run film.mkv --from en --to fa --title Persian --model MODEL_NAME --model-inventory models.json --glossary glossary.json --allow-network --output film.fa.mkv
```

The command creates:

```text
film.fa.mkv             selectable Persian subtitle track
film.fa.srt             editable translated sidecar
film.fa.lingomux.json   provenance and verification record
```

The media and sidecar outputs use temporary sibling files. Existing outputs require `--overwrite`, and the input media path can never be used as an output.

After media verification passes, `run` writes a local checkpoint next to the MKV output. If final
publication is interrupted, rerun the same command. LingoMux validates the source identity,
configuration, model record, and SHA-256 hash of each saved artifact before it reuses the verified
media and subtitle. A successful publication removes the checkpoint. Use `--state PATH` when the
state file needs another local location.

When the media has no source subtitle, run installed Whisper, translation, lint, mux, and final
verification in one command:

```powershell
lingomux speech film.mkv -o film.fa.mkv --from en --to fa --title Persian --model MODEL_NAME --whisper-model small --model-inventory models.json --allow-network
```

The default sidecars are `film.fa.en.srt` for the source transcription and `film.fa.srt` for the
translation. Use `--transcription-output`, `--subtitle-output`, or `--audio-track` when the defaults
do not fit the file. The model inventory must contain `speech-recognition` and `translation`
records whose names match the selected models. Whisper model downloads still require
`--allow-model-download`.

Create the inventory from the exact local artifacts used by each adapter. The command hashes a
single file directly. For a model directory, it hashes sorted relative paths, file sizes, and file
contents. Check the revision and license against the model source before recording them:

```powershell
lingomux record-model C:\models\small.pt -o models.json --role speech-recognition --name small --revision MODEL_REVISION --license MODEL_LICENSE
lingomux record-model C:\models\translator -o models.json --role translation --name MODEL_NAME --revision MODEL_REVISION --license MODEL_LICENSE --append
```

Appending a duplicate role fails without replacing the existing inventory. Linked files and
directories are rejected so a checksum cannot silently include data outside the selected artifact.

## Staged workflow

Use the stage commands when you want to review or replace one part of the pipeline.

### 1. Inspect streams

```console
uv run lingomux inspect film.mkv
uv run lingomux inspect film.mkv --json
```

The absolute stream index from this output is used by `validate` and `extract`.

Check an embedded text track without keeping an extracted sidecar:

```console
uv run lingomux validate film.mkv -t 2
uv run lingomux validate film.mkv -t 2 --strict --json
```

The command exits with code 0 when accepted, code 2 when subtitle checks reject the track,
and code 1 for invalid input or a failed external tool. `--strict` makes warnings reject the
track. Bitmap tracks report that OCR is required.

If a usable subtitle is tagged `und` or has incorrect language metadata, select it explicitly:

```console
uv run lingomux plan film.mkv --from en --to fa --source-track 2
```

The same `--source-track 2` option is accepted by `run`. The `--from` value becomes the
source language for translation even when the container tag is missing.

### 2. Extract source text

```console
uv run lingomux extract film.mkv \
  --track 2 \
  --output film.en.srt
```

Text codecs are converted to UTF-8 SRT. Bitmap tracks are rejected with an OCR-specific error instead of producing an empty file.

If the media has no text track, create a source SRT from audio with the installed OpenAI Whisper CLI:

```console
uv run lingomux transcribe film.mkv \
  --language en \
  --model small \
  --model-inventory models.json \
  --output film.en.srt
```

Omit `--language` to use Whisper language detection. `transcribe-fast` requires at least 75%
detection confidence by default and stops before publishing when confidence is missing or lower.
Set `--minimum-language-confidence` to a tested threshold, or pass `--language` as an explicit
override. JSON output distinguishes a detected language from an override and retains the threshold.
LingoMux chooses a matching main audio track, favors default or original audio, and penalizes
commentary or audio-description tracks. Use `--audio-track INDEX` after `inspect` when metadata is
wrong. A cached model is required by default, so a command cannot start a surprise download. Pass
`--allow-model-download` when you intend to fetch the selected model.

Names, invented terms, and place names can be supplied as transcription context:

```console
uv run lingomux transcribe episode.mkv --audio-track 1 --model medium --model-inventory models.json --initial-prompt "NAMES_AND_TERMS" --output episode.en.srt
```

If `faster_whisper` is installed in another Python environment, LingoMux can discover that
interpreter on Windows or accept it directly. Cached models are required unless you opt into a
download:

```powershell
lingomux transcribe-fast film.mkv -o film.en.srt -l en --model large-v3 --model-inventory models.json --device cuda --compute-type float16 --initial-prompt "NAMES_AND_TERMS"
```

The report includes word count, language probability, package version, timed-word coverage, and a
bounded confidence report. The policy reports long spans without speech, decoded text over a high
no-speech probability, low word or segment confidence, disabled VAD, and consecutive repeated
text. A non-speech span can be silence, music, or other audio; LingoMux does not label the sound
without an audio classifier.

Tune the policy for the recording while keeping every threshold explicit:

```powershell
lingomux transcribe-fast film.mkv -o film.en.srt -l en --model large-v3 --model-inventory models.json --minimum-word-confidence 0.4 --minimum-segment-confidence 0.4 --maximum-no-speech-probability 0.7 --minimum-non-speech-seconds 3 --repeated-text-count 3
```

Use `--python-executable C:\path\to\python.exe` when more than one environment contains the
package. CPU use is also supported through `--device cpu --compute-type int8` when the installed
CTranslate2 build provides it. `--json` includes issue timing, cue IDs, observed values, and the
thresholds that produced each warning.

WhisperX is a separate optional environment. It adds phoneme alignment and reports words that
could not be aligned instead of inventing their times:

```powershell
lingomux transcribe-whisperx film.mkv -o film.aligned.en.srt -l en --model large-v3 --alignment-model ALIGNMENT_MODEL --model-inventory models.json --device cuda --compute-type float16
```

Model downloads stay disabled by default in both commands. Pass `--allow-model-download` only
when the selected environment is allowed to contact its model host.
Standalone transcription commands require a matching model inventory. WhisperX also requires an
explicit alignment model and an `alignment` record so its language-dependent default cannot change
without being recorded. faster-whisper and WhisperX receive the recorded revision as their pinned
model revision.

This stage writes source-language SRT. Use `translate`, `lint`, and `mux` when you want to review
each stage. Use `speech` to run those stages as one checked command.

Library code can join those stages and publish the source transcription, translated sidecar, and
muxed media in one artifact transaction:

```python
from pathlib import Path

from lingomux import read_model_inventory, run_speech_subtitle_pipeline
from lingomux.translation import OllamaProvider, TranslationSettings

inventory = read_model_inventory(Path("models.json"))

result = run_speech_subtitle_pipeline(
    Path("film.mkv"),
    output=Path("film.fa.mkv"),
    transcription_output=Path("film.en.srt"),
    subtitle_output=Path("film.fa.srt"),
    source_language="en",
    target_language="fa",
    title="Persian",
    provider=OllamaProvider(model="qwen2.5:14b"),
    provider_model="qwen2.5:14b",
    whisper_model="small",
    settings=TranslationSettings(source_language="en", target_language="fa"),
    model_records=inventory.models,
)
```

The result keeps the Whisper model and translation model in separate fields. It also contains the
audio selection, translation quality, subtitle lint, and final media verification reports.

### 3. Correct external timing when needed

If you have a source-language SRT from another release, align it to a known-good embedded reference:

```console
uv run lingomux sync embedded.en.srt external.en.srt \
  --language en \
  --output external.synced.en.srt
```

This fits a global offset and a small timing-rate difference from matching text cues. Weak coverage,
large rate changes, and high residual error are rejected.

When no timed reference exists, compare subtitle display activity with speech activity from the
selected audio track:

```powershell
lingomux sync-audio film.mkv external.en.srt -o external.audio-synced.en.srt -l en --search-seconds 30
```

This estimates one coarse offset. It rejects a weak score or a near-tied alternative, and reports
both values. It does not correct drift or replace word alignment. Use WhisperX or a checked text
reference for fine timing.

### 4. Translate with context

```console
uv run lingomux translate film.en.srt \
  --from en \
  --to fa \
  --model MODEL_NAME \
  --model-inventory models.json \
  --register "conversational dialogue" \
  --glossary glossary.json \
  --allow-network \
  --output film.fa.srt
```

`glossary.json` is a plain source-to-target map:

```json
{
  "Captain": "کاپیتان",
  "Central Station": "ایستگاه مرکزی"
}
```

The translator groups cues separated by no more than an eight-second subtitle gap and supplies nearby dialogue as context. This is dialogue-gap batching, not shot detection. Ollama must return structured JSON containing every requested cue ID exactly once. A malformed multi-cue response is retried in smaller groups. Connection failures are reported directly.

Before writing a translated file, LingoMux checks that cue IDs and timing stayed fixed, numeric values survived across digit scripts, inline markup was preserved, and requested glossary values appear where their source terms occur. Unchanged source text and repeated provider output are reported for review.

### 5. Check the target subtitle

```console
uv run lingomux lint film.fa.srt --language fa --strict
uv run lingomux lint film.fa.srt --language fa --profile broadcast --strict
```

Without `--profile`, lint keeps the original default thresholds. Named `general`, `broadcast`, and
`streaming` profiles apply distribution thresholds plus language-specific reading speed and line
width overrides.

The generic rules cover:

- invalid order and overlap
- cue duration and inter-cue gaps
- line count and graphemes per line
- reading speed

The Persian profile also reports:

- Arabic Yeh, Alef Maksura, and Arabic Kaf variants
- suspicious ZWNJ placement and zero-width joiners
- explicit bidi controls
- non-NFC text
- ordinary alphabetic cues with no Persian letters
- a document-level error when too little text uses Persian script

Persian is stored in logical Unicode order. LingoMux never reverses right-to-left strings. When
ASS is rendered or burned, each visual line receives an RTL embedding based on its BCP 47 language
and script. This keeps terminal dots and other neutral punctuation at the visual end of Persian,
Arabic, Hebrew, Urdu, and other RTL lines. Explicit Latin-script tags remain left to right.

### 6. Set playback style when needed

SRT has no document-wide font or placement settings. Convert it to ASS when the target player and container support styled soft subtitles:

```console
uv run lingomux style film.fa.srt \
  --language fa \
  --font-name "Vazirmatn" \
  --font-size 56 \
  --primary-color "#FFFFFF" \
  --outline-color "#000000" \
  --outline 2.5 \
  --alignment 2 \
  --margin-vertical 72 \
  --output film.fa.ass
```

The command also supports bold, italic, underline, shadow, script resolution, and left or right margins. ASS settings are playback preferences. A media player can override soft-subtitle font and size. LingoMux stores Persian and other right-to-left text in logical Unicode order.

### 7. Burn subtitles into video with one line

When the subtitle path should be found automatically, use `auto-burn`. It searches local and
embedded sources before the configured provider, detects a usable hardware encoder, and derives
the output name:

```console
uv run lingomux auto-burn film.mkv -l fa --allow-network
```

The short form uses H.264 at CRF 20 with the medium preset. MP4-family output encodes audio as AAC, while MKV output copies audio by default:

```console
uv run lingomux burn film.mkv film.fa.srt -o film.fa.mp4
```

Use `-q` when encoding speed matters more than file size. It selects the `veryfast` preset and CRF 23 unless you supply those settings yourself:

```console
uv run lingomux burn film.mkv film.fa.srt -o film.fa.mp4 -q
```

On a computer with a supported NVIDIA GPU and an FFmpeg build that exposes `h264_nvenc`, use hardware H.264 encoding. Quick mode selects NVENC preset `p3` and CQ 23. MKV keeps compatible source audio under stream copy, which avoids a second audio encode:

```console
uv run lingomux burn film.mkv film.fa.srt -o film.fa.mkv --video-encoder h264_nvenc --audio-encoder copy -q
```

Appearance can stay on the same line. Short aliases cover frequent settings:

```console
uv run lingomux burn film.mkv film.fa.srt -o film.fa.mp4 -l fa -f Vazirmatn -s 56 -a 2 -m 72 -q --opaque-box
```

The command accepts the full `style` settings: text, outline, and background colors; bold, italic, underline, or strikeout; horizontal and vertical scale; character spacing; rotation; outline and shadow depth; alignment; margins; wrapping mode; and script resolution. `--fonts-dir PATH` adds local font files for libass.

Encoding controls include `--video-encoder libx264|libx265|h264_nvenc`, `--preset`, `--crf`, `--pixel-format`, `--threads`, `--audio-encoder auto|copy|aac`, and `--audio-bit-rate`. Software encoders accept their usual named presets. NVENC accepts `p1` through `p7` and treats the quality value as CQ. Use `--video-track INDEX` for media with several video streams.

`burn` selects one real video stream, preserves all audio tracks, copies global metadata and chapters, and omits every soft-subtitle stream. It writes a temporary sibling, checks video and audio counts, checks duration and codec, decodes an output sample, then replaces the requested destination. MKV, MP4, M4V, and MOV outputs are accepted. Hard subtitles always require video re-encoding.

### 8. Add a selectable track

```console
uv run lingomux mux film.mkv film.fa.srt \
  --language fa \
  --title Persian \
  --output film.fa.mkv
```

MKV output accepts SRT, ASS, SSA, and WebVTT inputs. ASS and SSA keep their styling in MKV; WebVTT is converted to SRT. MP4, M4V, and MOV output convert SRT or WebVTT to `mov_text`. Styled ASS and SSA are rejected for those containers because `mov_text` cannot preserve their presentation settings. MP4 output also rejects source attachments and existing subtitle codecs that cannot be copied safely.

Video and audio streams are copied, not re-encoded. Chapters and compatible original streams are retained. The new track receives a normalized language code, player-visible title, and requested default or forced flag.

### 9. Run the deeper verification pass

```console
uv run lingomux verify film.mkv film.fa.mkv \
  --language fa \
  --title Persian \
  --subtitle film.fa.srt \
  --hash-media \
  --decode-seconds 5
```

Verification checks:

- original type-relative stream inventory and codec
- original language, title, default flag, and forced flag
- chapter count, timing, and titles
- new subtitle language, title, default flag, and forced flag
- extracted subtitle text and timing against the sidecar
- SHA-256 packet hashes for original video and audio when requested
- video and audio decoding for the requested duration

`verify` expects both new-track flags to be off unless `--default` or `--forced` is supplied.
`mux --default` stops if a source subtitle is already default because changing an original
track's disposition would break stream-preservation guarantees.

## Acquire, OCR, and review

Inspect provider terms, attribution, cache expiry, retry limits, and quota handling without a key
or network access:

```powershell
lingomux subtitle-providers
lingomux subtitle-providers --json
```

OpenSubtitles access uses the official API and reads its key only from the environment. Create a
key under your own account, then set it for the current shell:

```powershell
$env:OPENSUBTITLES_API_KEY="YOUR_API_KEY"
lingomux search-subtitles film.mkv -l fa --allow-network
```

Local-file search uses the OpenSubtitles movie hash and exact byte size first. If that search is
empty, it falls back to title, year, season, and episode metadata. Search without a file is also
available:

```powershell
lingomux search-title "Example Show" -l fa --year 2026 --season 2 --episode 3 --allow-network
```

The result is scored from language, media identity, subtitle type, frame rate, and release
evidence. Interactive acquisition does not choose a tied top score silently. Download a unique
best match, or name a candidate from the search output. `auto-burn` resolves an equal top score by
the provider's stable result order so unattended work does not stop:

```powershell
lingomux fetch-subtitle film.mkv -l fa -o film.fa.srt --allow-network
lingomux fetch-subtitle film.mkv -l fa -o film.fa.srt --candidate-id file:501 --allow-network
```

The checked one-line path derives `film.fa.srt`, validates the download, and can apply coarse
speech-activity synchronization before publication:

```powershell
lingomux acquire film.mkv -l fa --allow-network
lingomux acquire film.mkv -l fa --sync-audio --allow-network
```

Run the same checked path across a film or series directory with one command:

```powershell
lingomux acquire-batch ".\Example Show" -l fa --allow-network
lingomux acquire-batch ".\Example Show" -l fa -o ".\Subtitles" --sync-audio --allow-network
```

The batch keeps nested season folders, validates existing sidecars before skipping them, and
writes atomic resume state after every item. Duplicate episode identities and invalid existing
subtitles are reported without a provider request. Static provider limits are checked before the
first request, and request pacing follows the provider policy. A partial run returns exit code 1;
rerun the same command after correcting the reported files. Add `--json` for machine-readable
state and results.

A ZIP with one supported subtitle is selected automatically. If a ZIP has several files, the
error lists bounded member choices. Retry with the wanted path:

```powershell
lingomux acquire film.mkv -l fa --archive-member "release/film.fa.srt" --allow-network
```

The selected member is extracted under a temporary directory, parsed, checked, and published as
the sidecar. `fetch-subtitle` still saves the original ZIP when its output path ends in `.zip`.

Requests use a fixed HTTPS host list, response limits, a timeout, and explicit network consent.
Downloaded names, timed text, archives, and output extensions are checked before atomic
publication. Provider subtitle text still needs timing, release, and rights review. See
[Subtitle acquisition research](docs/acquisition-research.md) for the matching policy, tool survey,
and planned provider work.

For PGS, DVB, VobSub, or XSUB tracks, install Tesseract plus the language data you need. Persian
uses the `fas` trained data:

```powershell
lingomux record-model path/to/tessdata/fas.traineddata -o ocr-models.json --role ocr --name fas --revision TESSDATA_REVISION --license LICENSE_ID
lingomux ocr film.mkv -o film.bitmap.fa.srt -l fa --stream 3 --ocr-language fas --model-inventory ocr-models.json
```

The OCR path keeps packet timing, prepares PNG cue images, records word confidence, rejects low
confidence text, and joins repeated frames. The model record identifies the exact trained data by
revision, checksum, and license. If packet and image counts disagree, the command stops. OCR
cannot prove reading order or spelling, so inspect the output beside the video:

```powershell
lingomux review film.mkv film.bitmap.fa.srt -l fa
```

The review command binds to `127.0.0.1`, creates a random access token, and opens a local page.
The editor follows playback, searches cue text, checks reading speed, and supports RTL input.
Saves use the file revision loaded by the page and reject an external change. Review editing
currently writes SRT only.

<picture>
  <source media="(max-width: 700px)" srcset="docs/assets/review-ui-mobile.png">
  <img src="docs/assets/review-ui.png" alt="LingoMux subtitle review editor with local video, cue timing fields, search, and quality counts">
</picture>

## Job manifest

`run` stages the media, sidecar, and manifest before replacing any final artifact. A failed late check leaves existing files in place. The manifest contains input and output SHA-256 hashes by default, tool versions, source selection, track flags, effective translation settings, provider identity, selected model records, glossary hash, quality counts, verification settings, and per-stage duration, device, and cache status.

It does not contain subtitle text, glossary contents, provider request bodies, secrets, or credentials. File hashing can be disabled with `--no-hash-artifacts` when the extra full-file read is not acceptable.

A shortened example:

```json
{
  "schema_version": "4",
  "created_at": "2026-12-12T10:00:00+00:00",
  "operation": "embedded-subtitle-pipeline",
  "status": "complete",
  "path_privacy_mode": "relative",
  "models": [
    {
      "role": "translation",
      "name": "MODEL_NAME",
      "revision": "MODEL_REVISION",
      "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "license": "MODEL_LICENSE"
    }
  ],
  "stages": [
    {
      "stage": "verify",
      "attempt": 1,
      "state": "completed",
      "evidence": [
        {
          "code": "media-verification",
          "source": "lingomux",
          "summary": "Output streams and media decode passed"
        }
      ]
    }
  ],
  "verification": {
    "input_stream_count": 3,
    "output_stream_count": 4,
    "subtitle_stream_index": 3,
    "decoded_seconds": 5.0
  }
}
```

The manifest is a portable terminal record. The embedded pipeline also writes a local checkpoint
after verified packaging. An identical retry validates its source, settings, models, and staged
artifacts before publishing without another provider or media pass.

Upgrade a completed version 3 manifest, then verify the result:

```console
lingomux migrate-manifest old.lingomux.json -o current.lingomux.json
lingomux verify-manifest current.lingomux.json
```

Migration retains timestamps, operation, paths, hashes, tool records, verification, and legacy
settings as typed evidence. A version 3 model name remains evidence because that format did not
record the immutable revision, checksum, or license required by a version 4 model record. A
relative-path migration must be written beside its source manifest so its artifact paths keep the
same meaning.

Verify the schema, internal records, artifact sizes, and SHA-256 hashes later with:

```console
lingomux verify-manifest film.fa.lingomux.json
lingomux verify-manifest film.fa.lingomux.json --json
```

The default records absolute paths. Use `--manifest-path-privacy relative` to keep only file
names, or `--manifest-path-privacy salted` to store unlinkable path hashes. The CLI creates a
new salt for each salted manifest and never records that salt. Library callers can supply a
salt when they need repeatable identities across their own records.

```console
lingomux run film.mkv -o film.fa.mkv --from en --to fa --title Persian --model MODEL_NAME --model-inventory models.json --allow-network --manifest-path-privacy relative
```

## Network and privacy behavior

Local HTTP provider calls still require `--allow-network`. This makes remote behavior visible even when the default Ollama endpoint is on `127.0.0.1`.

No hosted translation provider, subtitle search provider, telemetry service, or analytics service is enabled by default. Provider output is treated as untrusted text. Explicit bidi controls in Persian output block the pipeline before muxing.

## Repository structure

```text
src/lingomux/
  acquisition/    provider contracts, candidate ranking, archive quarantine
  alignment/      reference-text offset and rate fitting
  media/          ffprobe, extraction, muxing, verification
  subtitles/      timed cue model, subtitle formats, quality, Persian rules
  transcription/  audio selection and installed Whisper adapter
  studio/         loopback UI, mobile tunnel plan, local jobs
  translation/    provider contract, cue batching, Ollama adapter
  manifest.py     provenance record and artifact hashes
  progress.py     typed pipeline progress events
  pipeline.py     one-command embedded text path
  speech_pipeline.py  one-command installed Whisper path
  planning.py     read-only source selection
  cli.py          command interface
tests/
  integration/    generated MKV pipeline tests
  fixtures/       stable parser inputs
docs/
  architecture.md
  decisions/       accepted architecture decision records
  examples.md
  mobile.md
  research.md
  roadmap.md
```

See [Architecture](docs/architecture.md) and its [decision records](docs/decisions/README.md) for
trust boundaries and accepted project rules. See [Examples](docs/examples.md) for
automation-oriented output, [Troubleshooting](docs/troubleshooting.md) for exact failure recovery,
and [Research](docs/research.md) for the evidence behind the translation and timing choices. The
[acquisition survey](docs/acquisition-research.md) covers provider search, download safety, and
sync choices. The [mobile guide](docs/mobile.md) explains phone access without moving media to the
phone. A generated six-second workflow is in [examples/demo](examples/demo/README.md).

## Development

```console
uv sync --all-groups
uv run python scripts/run_checks.py
uv build
```

Coverage must remain at or above 88 percent. The public repository uses standard GitHub-hosted
Windows and macOS runners, which are free for public repositories. See [public CI](docs/ci.md) for
the `$0` budget guard, supported Python versions, and workflow security rules. The
[changelog](CHANGELOG.md) and [release policy](docs/release-policy.md) record compatibility and
publishing requirements.

The integration suite generates a short MKV with video, audio, English SRT, and an attachment case. It extracts subtitles, creates Persian output through a test provider, checks wrong-language rejection, muxes the new track, round-trips it, compares packet hashes, decodes the output, and checks transactional manifest creation. No copyrighted film fixture is required.

## Current limits

- `run` requires an embedded text source track. Use `speech` for the installed Whisper path.
- The speech path publishes media and both SRT sidecars together, but does not write a job manifest
  yet.
- Translation uses a local Ollama model or installed offline Argos packages. Available language
  pairs depend on the models or Argos packages installed by the user.
- Styled output uses ASS and depends on player support. MP4-family output uses `mov_text`.
- Hard-sub output supports `libx264`, `libx265`, and NVIDIA `h264_nvenc`. WebM output is not
  exposed yet.
- Source media can use any format that the installed FFmpeg and ffprobe can read, but output compatibility checks may reject streams that the requested container cannot preserve.
- Reference-text sync handles a global offset and small rate difference, not internal cuts.
- Automatic quality checks cannot approve a translation for publication.
- Persian output still needs review by a fluent speaker watching the video.

The [roadmap](docs/roadmap.md) covers deeper speech adapters, stronger synchronization, more
provider adapters, OCR, subtitle fitting, and review work.

## Contributing and security

Start with the [local contribution guide](docs/contributing.md) for setup, test boundaries,
fixture rights, and review evidence. The [contribution backlog](docs/backlog.md) lists stable
work IDs, priorities, dependencies, and acceptance tests. Organization policy still comes from
the [organization contribution guide](https://github.com/lingomux/.github/blob/main/CONTRIBUTING.md).

Security problems should follow this repository's [private reporting policy](SECURITY.md). Do not
file a public issue for a suspected vulnerability.

Users are responsible for having the rights needed to process media and subtitle text, and for following each subtitle provider's terms. LingoMux does not bypass DRM.

## License

LingoMux is licensed under the [Apache License 2.0](LICENSE).
