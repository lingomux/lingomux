# Architecture

LingoMux separates media handling from language providers. Models can propose subtitle text, but they do not control timestamps, file paths, stream maps, or subprocess arguments.

The [architecture decision records](decisions/README.md) explain the project rules for provider
isolation, output containers, manifest privacy, model identity, and repository scope.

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

Local transcription is available through an installed OpenAI Whisper CLI. Library callers can run
the speech path from audio selection through checked soft-subtitle muxing. Audio alignment and
target cue fitting remain planned. The `run` command still accepts only an embedded text source,
so CLI wiring for the speech path remains separate work.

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

### Stage record

Pipeline work uses one immutable record shape for inspect, acquire, extract, transcribe, align,
translate, fit, lint, package, verify, and publish stages. A record contains:

- typed input and output resources with stable IDs
- bounded evidence codes and scalar measurements
- monotonic progress samples on one declared unit
- a safe failure code, category, retry flag, and recovery text
- the stage attempt and current state

Resource locations are optional so a caller can omit private paths. Evidence can reference only a
resource declared by that stage. Completed stages must produce output or evidence. Failed and
cancelled stages must carry a failure record, while pending records cannot claim results. Subtitle
text, credentials, request bodies, and arbitrary nested provider data do not belong in this
contract.

The contract is independent of CLI prose. Pipelines retain the older progress callback while their
execution paths move onto these records. The embedded text, speech, bitmap OCR, and subtitle
acquisition paths record their inspect, source production, translate, align, lint, package, verify,
and publish work as applicable. `StageJournal` assigns attempt numbers, rejects overlapping stages,
checks monotonic progress, and records monotonic duration, execution device, and cache status for
every terminal stage. Callers can attach a measured peak-memory value when their runtime exposes
one. Restored checkpoint stages are marked as zero-duration cache hits. The journal returns an
immutable snapshot containing the latest active record. Observer failures do not interrupt the
media job.

### Translation provider

A provider receives:

- source and target language tags
- requested cue IDs and text
- nearby dialogue that must not be translated in the response
- dialogue register
- preferred glossary entries

The response is validated against a JSON schema and must contain the exact requested ID set. The Ollama adapter uses structured output with temperature zero. Selected temporary transport failures use the attempt count and capped backoff declared by provider capabilities. HTTP 4xx and malformed responses are not retried. The service still splits a malformed batch and tries smaller groups.

The integrity gate compares the translated document with its source before linting. Changed cue order or timing, lost numbers, and missed glossary values are blocking errors. Unchanged source text and repeated output are warnings for review.

### Audio transcription

The local Whisper adapter has three boundaries:

1. ffprobe supplies typed audio stream metadata.
2. application code selects one absolute audio stream and FFmpeg extracts temporary 16 kHz mono PCM.
3. the installed `whisper` command, or a discovered Python installation, writes JSON, which is parsed into `TimedDocument` and checked before SRT is committed.

Automatic audio selection favors a requested language, then default or original dispositions. Commentary and audio-description indicators reduce a track's score. An explicit stream index bypasses ranking after its type is checked. Model downloads are disabled unless the caller opts in.

### Media output

Standalone muxing writes a temporary sibling for MKV, MP4, M4V, or MOV output. Pipelines still
target Matroska. The embedded path stages media, translated sidecar, and manifest together. The
speech path stages media, source transcription, and translated sidecar together.
FFmpeg maps every input stream and the new subtitle. It copies video and audio. The MP4 adapter
converts the new subtitle to `mov_text`; the Matroska adapter preserves ASS and SSA or converts
WebVTT to SRT. Before promotion, LingoMux checks:

- every original stream by its position within the same media kind, plus its codec and dispositions
- the new subtitle language and title
- the expected stream count

The `verify` command can also compare SHA-256 packet hashes for original video and audio streams and decode a requested sample duration.

Hard-sub encoding is a separate output contract. It selects one non-picture video stream and maps every audio stream. Source subtitle, attachment, data, and extra video streams are not part of this viewing output. Application code creates a temporary styled ASS file, FFmpeg draws it through libass, then encodes video with `libx264` or `libx265`. Audio is copied for MKV by default and encoded as AAC for MP4-family output by default.

Before replacing the destination, the hard-sub verifier checks that one video stream has the requested output codec, audio count and metadata match the source, no soft subtitle remains, chapter count is unchanged, and duration stays within one second. It then decodes the configured output sample. Failure removes the temporary media and keeps an existing destination unchanged.

### Job manifest

The embedded text pipeline writes a version 4 job manifest after verification. It stores artifact
paths, sizes, optional SHA-256 hashes, selected source stream, language tags, model records, tool
versions, stage evidence, translation and lint counts, and verification results.

Schema version 3 is published as `lingomux/schemas/manifest-v3.schema.json` in the wheel and
at the project schema URL recorded in `$id`. It uses JSON Schema 2020-12, rejects unknown
fields, and requires the exact `schema_version` value `3`. Version 3 is frozen: adding,
removing, renaming, or changing the type of a field requires a new schema version. Readers
should select a schema by `schema_version` and reject versions they do not support.

Schema version 4 is the terminal-job contract used by new automated runs. It records immutable stage results,
surviving artifacts, staged resource evidence, tool status, optional verification, and a safe
terminal failure. Failed and cancelled records require recovery instructions and a matching final
stage. Active stages cannot be serialized as terminal state. The frozen version 3 schema and reader remain
available for existing complete embedded-pipeline manifests.

`migrate-manifest` converts a completed, internally consistent version 3 record into version 4.
It preserves artifact paths, sizes, hashes, tools, terminal verification, privacy mode, operation,
and creation time. Old pipeline settings become typed publish-stage evidence. Old step names become
completed stage records, with `mux` mapped to `package`. An unknown old step maps to `inspect` and
keeps its original name as evidence. Migration adds a completed `publish` stage describing the
conversion.

Version 3 did not require a model revision, checksum, or license. Its model name and provider are
therefore retained as migration evidence instead of creating an incomplete version 4 model record.
Migration rejects incomplete jobs, failed verification, duplicate roles or names, unavailable
required tools, and values that cannot satisfy the terminal version 4 contract. The source file is
never replaced, and the new document uses the same transactional writer as current manifests. A
relative-path result must stay in the source manifest directory so its artifact identities do not
change during migration.

Each selected model can be recorded by role with its name, immutable revision, SHA-256 checksum,
and license identifier. Automated services validate the roles they need before work starts. Mutable
revision labels and missing-value placeholders are rejected. The checksum identifies the model
artifact or bundle described by the adapter, not the generated subtitle.

Model records can be exchanged in a version 1 model inventory JSON file. The reader caps the input
size, rejects unknown fields and schema versions, and keeps records immutable after validation. The
writer stages the document before replacing an allowed destination. This gives command-line and
library callers the same offline input contract.

The model recorder hashes a single file as ordinary SHA-256. A directory uses a domain-separated
bundle hash over sorted relative paths, file sizes, and file contents. It rejects links and detects
file or directory membership changes during hashing. Appending a record revalidates role uniqueness
before the existing inventory is replaced.

A version 1 local job checkpoint records the source file identity, a canonical configuration hash,
pinned model records, completed stage records, and the size and SHA-256 checksum of each reusable
artifact. Readers cap the JSON size and reject active or failed stages. Writers replace the local
state transactionally and cannot overwrite the source or a recorded artifact. A resume must validate
the source, configuration, and every reused artifact before it skips work.

The embedded pipeline creates this checkpoint only after mux verification passes and before final
publication. It stores the checked media, translated sidecar, and typed quality and verification
reports as hashed local artifacts. An identical rerun publishes those files without another provider
request, extraction, mux, or verification pass. Artifact paths must match LingoMux temporary sibling
names in the expected output directories. Successful publication removes the checkpoint and its
remaining report artifact.

The manifest excludes subtitle text, glossary contents, provider request bodies, endpoint URLs, and credentials. The glossary is represented by a canonical content hash. Checkpoints are local working state rather than portable provenance records.

## Trust boundaries

### External media tools

FFmpeg and ffprobe run through argument arrays with `shell=False`. Their stderr is shown as an application error. Input paths are never inserted into a shell command.

### Subtitle text

SRT is read as UTF-8 with an optional byte-order mark. ASS, SSA, and WebVTT inputs are converted through FFmpeg into the canonical timed document for linting and comparison. The parser rejects invalid timestamps, duplicate cue IDs, empty cue text, and non-positive time intervals.

ASS output writes one validated style with font family, script-relative size, colors, emphasis flags, scaling, spacing, angle, border mode, outline, shadow, numpad alignment, margins, wrapping mode, and script resolution. Event text escapes ASS control syntax and retains logical Unicode order. Rendering adds a directional embedding to each visual line when the normalized BCP 47 tag uses an RTL language or script. The embedding is generated only in ASS output, so stored SRT and WebVTT text remains free of bidi controls. These fields are playback preferences for soft tracks. They become pixels when the same style is passed to `burn`.

The automatic hard-sub service inspects media once, then checks an explicit target subtitle,
tagged local targets, embedded target text, and a lazy acquisition provider. Every selected target
is parsed, linted, checked against its declared script, and compared with media duration before
encoding. An invalid local candidate is skipped in favor of the next source.

When no target exists, the service can translate a tagged local source or embedded source through
a lazy offline provider. Optional local speech transcription is the last source and does not
permit a model download by default. Automatic selection prefers an installed faster-whisper
Python package, then uses OpenAI Whisper. The source report is passed to either engine and the burn
service, avoiding two repeated ffprobe calls. Accepted provider, translated, and transcribed
targets are copied to a content-addressed sidecar beside the media before encoding. A later run
finds that sidecar before opening a provider or model. Embedded extraction and other working files
stay temporary.

The faster-whisper worker retains VAD state, source duration, duration after VAD, segment
confidence, no-speech probability, and word confidence. A separate policy evaluator reports long
audio spans without decoded speech, text decoded over likely non-speech, low confidence, and
consecutive repeated cues. Each issue keeps its timing, cue IDs, observed value, and selected
threshold. Reports retain total counts but cap detailed issues at 200. A long gap is described as
possible silence or music because the speech model is not an audio-event classifier.

When faster-whisper detects the spoken language, the runner requires a probability at or above the
selected language threshold before writing the destination. Missing probability is also blocking.
An explicit language skips this gate and is recorded as an override rather than a detection. The
worker keeps the full normalized BCP 47 override while sending the base language code expected by
the engine.

Encoder selection starts a one-frame NVENC probe before choosing NVENC or libx264. Output
verification remains identical to the direct `burn` path.

### Translation providers

Provider output is untrusted text. It cannot set a destination path or edit timing. Persian lint rejects explicit bidi controls before muxing. Hosted providers will require the same explicit network flag used by the Ollama adapter.

### File replacement

Input media and subtitle paths cannot be output paths. Existing outputs require an explicit flag. Temporary output uses a random sibling name, which keeps the final move on the same filesystem.

### Local Studio

Studio is a loopback adapter over the CLI rather than a second media-processing implementation. The
catalog reads Typer commands into typed field definitions. Preview requests validate paths and
values, then render copyable shell text. Job execution keeps the argument vector separate and uses
`shell=False`.

The HTTP server binds only to `127.0.0.1` and checks the Host header. A one-time launch token creates
an HttpOnly, SameSite Strict session cookie. State-changing requests require an allowed Origin and a
session-specific CSRF token. Static responses use a restrictive content security policy and do not
load remote scripts, styles, fonts, or images.

The `mobile` command keeps this loopback binding and prints an SSH local-forward plan. When the
phone uses a different loopback port, the server adds only that declared port to its Host and
Origin allowlist. Requests still enter the same session, workspace, consent, job, and artifact
checks. The phone never becomes a media worker, and LingoMux does not create a public listener.

Workspace paths are resolved on the server. Directory listings skip links that resolve outside the
root and stop after the published entry limit. Child Python starts in isolated mode so a workspace
cannot shadow the installed `lingomux` package. Each job runs in a process group. Cancellation and
server shutdown stop descendants as well as the immediate Python process.

Command definitions name required local tools and actions that need confirmation. The browser shows
these facts, and the job manager independently rejects an active risk without an acknowledgement.
Credentials remain in the process environment and are represented only by an availability flag.

Output records include the filesystem identity observed when the command finished. The download
handler opens the path, checks the open file against that identity, then streams it. This prevents a
job link from silently serving an unrelated replacement at the same path.

## Remaining boundaries

Provider candidate approval, piecewise synchronization, subtitle fitting, OCR review queues, and
structured Studio result cards remain separate work. Whisper, faster-whisper, WhisperX, provider
search, OCR, audio synchronization, and browser review already exist as adapters. Measured fixtures
and human-reviewed translation benchmarks are still required before those paths can be treated as
release-quality evidence. Each model provider must report its version and license in job manifests.
