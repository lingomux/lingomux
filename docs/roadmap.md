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

Status: planned

- faster-whisper adapter with VAD and word confidence
- audio track selection and downmix plan
- source-language detection with an explicit override
- WhisperX alignment as an optional adapter
- resumable model cache and job state

Exit gate: word timing, WER, memory use, and difficult movie-audio cases are measured on licensed fixtures.

## Synchronization

Status: planned

- speech-activity correlation
- source-text anchors against ASR words
- piecewise timing for supported edit differences
- rejection rules for low coverage and edition mismatch

Exit gate: median and tail boundary errors are reported, and every accepted sync has enough independent anchors.

## Provider acquisition and OCR

Status: later

- opt-in subtitle API adapters
- candidate ranking by media identity and release metadata
- download quarantine and archive limits
- image subtitle extraction and OCR review
- provenance, attribution, and removal records

Exit gate: every adapter has current terms documentation, request limits, and hostile-input tests.

## Review application

Status: later

- video and waveform preview
- source and target cue columns
- glossary conflicts and confidence warnings
- keyboard-first timing and text edits
- RTL rendering tests in the supported player stack

The review interface will call the same application services as the CLI. It will not construct media commands itself.
