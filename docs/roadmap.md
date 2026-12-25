# Roadmap

The roadmap is ordered by risk. A later stage should not hide defects in an earlier media or text stage.

## Foundation

Status: implemented and under test

- media inspection through ffprobe
- canonical microsecond cue model
- strict UTF-8 SRT parsing and atomic writing
- Persian Unicode and timing checks
- text subtitle extraction
- Matroska stream-copy muxing
- stream inventory, metadata, packet hash, and decode verification
- gap-bounded Ollama translation with glossary input
- reference-text alignment for offset and timing-rate correction
- one-command embedded text pipeline
- versioned provenance manifest with optional artifact hashes
- source-to-target number, timing, markup, glossary, and repetition checks
- transactional media, sidecar, and manifest promotion with rollback
- installed OpenAI Whisper CLI adapter with deliberate model downloads
- one-command installed Whisper, translation, lint, mux, and verification path
- audio language selection with commentary and description penalties
- full, forced, SDH, commentary, lyrics, and signs track classification
- MKV, MP4, M4V, and MOV standalone mux output
- ASS presentation settings and SRT, ASS, SSA, or WebVTT sidecar input
- direct bounded WebVTT parsing and strict loss-aware ASS or SSA parsing
- manifest JSON Schema and artifact verification command
- version 3 to version 4 manifest migration command
- verified-stage checkpoints for interrupted embedded pipeline publication
- per-stage duration, execution device, cache status, and optional peak memory evidence

Exit gate: generated integration media passes on Windows and GitHub Actions across supported Python versions.

## Translation benchmark

Status: planned

- build a licensed, human-reviewed Persian subtitle set
- compare suitable local translation models
- record names, numbers, register, idioms, condensation, and RTL rendering errors
- add a target cue-fitting pass based on pause and clause boundaries
- retain manual cue locks and glossary decisions across reruns

Exit gate: a fluent Persian reviewer accepts the benchmark criteria and model changes cannot pass on automatic scores alone.

## Local speech recognition

Status: installed Whisper and faster-whisper paths available, alignment testing remains

- installed OpenAI Whisper CLI adapter with JSON segment parsing
- audio track selection, explicit override, and temporary mono PCM extraction
- blocking source-language confidence with a recorded explicit override
- faster-whisper adapter with VAD, word timing, and confidence data
- configurable VAD, non-speech, confidence, and repeated-text policy reports
- WhisperX alignment adapter with explicit partial coverage
- model provenance in speech-recognition results and job manifests
- structured word timing, confidence, speaker, and VAD records

Exit gate: word timing, WER, memory use, and difficult movie-audio cases are measured on licensed fixtures.

## Subtitle presentation and packaging

Status: soft-subtitle path available, more compatibility work planned

- validated ASS style output with font, color, outline, alignment, margins, and script resolution
- styled ASS preservation in Matroska
- `mov_text` conversion for MP4, M4V, and MOV
- container-specific language metadata and stream inventory checks
- transactional hard-sub encoding through libass and H.264 or H.265
- hard-sub stream, duration, codec, and decode verification
- font attachment support for Matroska
- explicit WebVTT feature-loss reporting
- additional hardware video encoder profiles
- WebM hard-sub output

Exit gate: each supported sidecar and container pair has a real FFmpeg round-trip fixture, and unsupported style conversions fail before output replacement.

## Synchronization

Status: coarse audio offset available, word anchors and piecewise timing planned

- speech-activity correlation with score and ambiguity rejection
- source-text anchors against ASR words
- piecewise timing for supported edit differences
- rejection rules for low coverage and edition mismatch

Exit gate: median and tail boundary errors are reported, and every accepted sync has enough independent anchors.

## Provider acquisition and OCR

Status: first live adapter and initial local bitmap OCR path available

- typed media identity and provider contracts
- explained candidate ranking by media identity and release metadata
- OpenSubtitles movie-hash search with exact file size and name fallback
- name-only film and episode search
- ZIP download quarantine, archive limits, and transactional extraction
- automatic single-member selection and explicit multi-member publication
- OpenSubtitles search and validated download with explicit network consent
- one-line download with optional audio synchronization
- FFmpeg bitmap rendering and timed Tesseract OCR
- provenance, attribution, and removal records
- provider registry, response cache, and quota ledger
- batch directory and series acquisition
- candidate comparison and approval in Studio

Exit gate: every adapter has current terms documentation, request limits, and hostile-input tests.

## Mobile control

Status: encrypted phone control available through the desktop worker

- loopback-only Studio on the computer
- exact SSH local-forward command and phone URL
- declared phone-port Host and Origin checks
- shared Studio command catalog, jobs, consent, and workspace rules
- review routing through the same paired session
- local QR pairing with expiring device permissions
- phone browser smoke tests for touch and RTL behavior

Exit gate: a phone can pair locally, reconnect to a running job, review an SRT, and collect an output
without exposing a LAN listener or uploading the source media.

## Review application

Status: initial loopback editor available, comparison and approval work planned

- video preview with HTTP range seeking
- source and target cue columns
- glossary conflicts and confidence warnings
- timing and text edits with revision-checked SRT saves
- browser RTL input and responsive layout checks

The review interface will call the same application services as the CLI. It will not construct media commands itself.
