# Architecture

LingoMux separates media handling from language providers. Models can propose subtitle text, but they do not control timestamps, file paths, stream maps, or subprocess arguments.

## Pipeline

```mermaid
flowchart LR
    A[Inspect media] --> B{Suitable text exists?}
    B -->|Target track| C[Validate existing track]
    B -->|Source track| D[Extract text]
    B -->|No text| E[Transcribe audio]
    D --> F[Translate gap-bounded cue batches]
    E --> G[Align source words]
    G --> F
    F --> H[Fit target cues]
    H --> I[Run quality checks]
    I --> J[Write sidecar]
    J --> K[Mux new container]
    K --> L[Verify output]
```

The transcription, audio-alignment, cue-fitting, and existing-track validation nodes are
planned work. `run` executes an embedded text path only when every source stream can be copied
into Matroska. The current embedded-text path moves directly from translation to quality checks.

## Core contracts

### Media report

ffprobe JSON is parsed into a typed report containing format metadata, chapters, and ordered streams. Each stream records the absolute index printed by ffprobe. Extraction requires this index so an ambiguous language label cannot select the wrong track.

### Timed document

Subtitle stages exchange `TimedDocument`, not SRT strings. A cue contains:

- a stable string ID
- integer microsecond start and end times
- logical-order Unicode text

Document language tags use BCP 47. Bare language tags map to compatible three-letter Matroska
codes. Qualified tags retain their script or region, so `fa-IR` and `zh-Hant` are not collapsed.

### Translation provider

A provider receives:

- source and target language tags
- requested cue IDs and text
- nearby dialogue that must not be translated in the response
- dialogue register
- preferred glossary entries

The response is validated against a JSON schema and must contain the exact requested ID set. The Ollama adapter uses structured output with temperature zero. The service splits a malformed batch and retries smaller groups. Connection failures are not retried recursively.

The integrity gate compares the translated document with its source before linting. Changed cue order or timing, lost numbers, and missed glossary values are blocking errors. Unchanged source text and repeated output are warnings for review.

### Media output

Standalone muxing writes a temporary Matroska file next to the requested output. The pipeline
stages its media, sidecar, and manifest separately, then promotes all three with rollback.
FFmpeg maps every input stream, maps the new subtitle, and uses stream copy. Before promotion,
LingoMux checks:

- every original stream by its position within the same media kind, plus its codec and dispositions
- the new subtitle language and title
- the expected stream count

The `verify` command can also compare SHA-256 packet hashes for original video and audio streams and decode a requested sample duration.

### Job manifest

The embedded text pipeline writes a versioned JSON record after verification. It stores artifact paths, sizes, optional SHA-256 hashes, selected source stream, language tags, provider and model names, tool versions, translation and lint counts, and verification results.

The manifest excludes subtitle text, glossary contents, provider request bodies, endpoint URLs, and credentials. The glossary is represented by a canonical content hash. Saved stage state and interrupted-job resumption are planned separately.

## Trust boundaries

### External media tools

FFmpeg and ffprobe run through argument arrays with `shell=False`. Their stderr is shown as an application error. Input paths are never inserted into a shell command.

### Subtitle text

SRT is read as UTF-8 with an optional byte-order mark. The parser rejects invalid timestamps, duplicate cue IDs, empty cue text, and non-positive time intervals. Preview rendering is outside the current CLI and must escape subtitle markup when added.

### Translation providers

Provider output is untrusted text. It cannot set a destination path or edit timing. Persian lint rejects explicit bidi controls before muxing. Hosted providers will require the same explicit network flag used by the Ollama adapter.

### File replacement

Input media and subtitle paths cannot be output paths. Existing outputs require an explicit flag. Temporary output uses a random sibling name, which keeps the final move on the same filesystem.

## Planned boundaries

Speech recognition, forced alignment, subtitle search, OCR, and a review interface will remain adapters around the same timed document. Each provider must report its model version and license in job manifests.
