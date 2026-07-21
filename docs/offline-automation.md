# Offline automation and speed plan

This note defines what LingoMux can automate without an LLM service and where model output still
needs review. The goal is one normal command with predictable local behavior, not a claim that
every film can be translated perfectly without language data or a trained model.

## What no LLM means here

Target subtitle retrieval, parsing, ranking, synchronization, styling, rendering, encoding, and
verification can be deterministic. Speech recognition still needs an ASR model when no text
exists. Translation still needs bilingual data and a machine-translation model when the target
language is missing.

LingoMux supports these local choices:

- faster-whisper or OpenAI Whisper for optional speech recognition
- Argos Translate for optional offline machine translation
- FFmpeg and libass for media inspection, rendering, encoding, and decode checks

None of these paths sends dialogue to an LLM endpoint. OpenSubtitles remains an optional network
source and requires explicit consent.

## Automatic decision order

| Order | Source | Expected cost | Reason |
| --- | --- | --- | --- |
| 1 | Explicit target subtitle | Very low | The user selected the file |
| 2 | Valid target sidecar | Very low | It is local and can be reused |
| 3 | Valid embedded target text | Low | No translation is needed |
| 4 | Ranked provider target | Low to medium | A human target subtitle is usually better than local MT |
| 5 | Local or embedded source plus Argos | Medium | Timing is retained, only text changes |
| 6 | Local speech recognition plus Argos | High | Audio must be decoded and transcribed before translation |

Each accepted target is parsed and linted. The declared language script is checked, and the last
cue is compared with media duration. A failed local candidate is skipped before video encoding.
Provider and generated targets receive content-addressed sidecar names, which makes a later run
local and avoids repeated work.

Speech recognition is opt-in because a film-length transcription may take much longer than
acquisition or translation. The automatic engine prefers a discovered faster-whisper package and
otherwise uses OpenAI Whisper. Model download is a separate opt-in action.

## Related projects

| Project | Relevant design | LingoMux decision |
| --- | --- | --- |
| [Bazarr](https://github.com/morpheus65535/bazarr) | Library-wide subtitle language rules, many providers, download history, and upgrades | Keep provider history and batch series work on the roadmap, but allow direct files without Sonarr or Radarr |
| [Subtitle Edit](https://github.com/SubtitleEdit/subtitleedit) | Local editing, conversion, playback, and review | Keep a review surface, while the CLI remains the repeatable execution contract |
| [ffsubsync](https://github.com/smacke/ffsubsync) | Language-independent speech activity alignment and offset search | Use activity correlation only when match confidence and margin pass fixed thresholds |
| [alass](https://github.com/kaegi/alass) | Interval alignment with split and constant-offset modes | Add piecewise alignment only after edition mismatch checks can reject missing or reordered scenes |
| [OpenAI Whisper](https://github.com/openai/whisper) | Local multilingual ASR with several model sizes | Support an installed command or discovered Python package, require a cached model by default |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | CTranslate2 inference, quantized compute, batching, word timing, and optional VAD | Prefer a discovered install for the current automatic speech tier, while keeping confidence gates open work |
| [WhisperX](https://github.com/m-bain/whisperX) | VAD, batching, and forced word alignment | Keep it optional for timing-sensitive review because it adds language-specific alignment models |
| [Argos Translate](https://github.com/argosopentech/argos-translate) | Offline OpenNMT packages, Python API, and installed-language pivoting | Use installed packages only, preserve cue identity, and pass output through existing checks |
| [CTranslate2](https://github.com/OpenNMT/CTranslate2) | CPU and GPU Transformer inference with quantized compute types | Use through supported adapters instead of adding another model runtime to core |

Argos can pivot through an intermediate installed language. Its own documentation warns that a
pivot can reduce translation quality. Automatic work should prefer a direct source-to-target
package when one is installed and record a pivot when the Argos API exposes that evidence.

faster-whisper supports VAD and batched inference. VAD can reduce silent audio work, but aggressive
settings can remove speech. LingoMux should retain VAD settings, speech coverage, segment
confidence, repeated-text warnings, and language probability before making it the default ASR
tier.

WhisperX can improve word boundaries through forced alignment. It requires a suitable alignment
model for the spoken language, and unalignable tokens may lack word timing. Its result belongs in
review evidence rather than an unconditional pass signal.

## Current one-line paths

Use a local, embedded, or provider target:

```console
lingomux auto-burn film.mkv -l fa --allow-network
```

Translate an English text source with installed Argos packages:

```console
lingomux auto-burn film.mkv -l fa --from en
```

Use a cached local speech model only when no text source exists:

```console
lingomux auto-burn film.mkv -l fa --from en --whisper --whisper-model small
```

All appearance and encoder options can stay on the same command. The accepted target sidecar is
saved by default. `--temporary-subtitle` disables that reuse. `--no-offline-translation` prevents
Argos use. `--no-local`, `--no-embedded`, and omission of `--allow-network` narrow discovery.

## Quality evidence

An automatic result should answer these questions without relying on prose logs:

| Stage | Evidence |
| --- | --- |
| Acquisition | Provider, candidate ID, hash match, release score, subtitle subtype |
| Subtitle fit | Cue count, blocking issues, warnings, first cue, last cue, media duration, overflow margin |
| Synchronization | Selected transform, score, competing score margin, speech coverage, rejected offsets |
| ASR | Engine, model, revision, device, language probability, cue confidence, word timing coverage |
| Translation | Engine, installed package path, source and target, glossary misses, unchanged text, repeated output |
| Rendering | Language direction, style, font path, output resolution, visual sample |
| Media output | Encoder, preset, duration difference, stream counts, chapter count, decoded sample |

The present automatic result includes source identity, media hash match when available, sync state,
translation and transcription engine names, subtitle timeline fit, encoding settings, verification,
and stage timings. Model revision, installed Argos package identity, ASR confidence policy, and sync
anchor distribution remain open work.

## Performance work in priority order

1. Save stage state so an interrupted encode does not repeat acquisition, ASR, or translation.
2. Add series batch processing that skips accepted outputs and respects provider quotas.
3. Add a provider cache policy with expiry, terms, attribution, and removal behavior.
4. Add faster-whisper batch inference after the confidence policy and memory limits are measured.
5. Extract audio once and share it between ASR and synchronization.
6. Cache encoder capability by FFmpeg identity and a short expiry, then retry safely if hardware
   availability changes.
7. Add an explicit fastest encoding profile and measure visual quality against the current quick
   profile.
8. Parallelize independent episode jobs with limits for GPU memory, CPU threads, disk writes, and
   provider requests.

The largest repeat-run gain already comes from retaining the accepted target sidecar. Encoder probe
caching saves less than a second on this machine, while avoiding a repeated film transcription can
save many minutes.

## Limits that should remain visible

- Hard subtitles always require video re-encoding.
- A parser can reject broken timing but cannot prove dialogue is synchronized to speech.
- Script and number checks can catch clear translation failures but cannot prove meaning or idiom.
- Whisper can hallucinate text in silence, music, or noisy scenes.
- A provider release name or movie hash can improve matching but cannot prove edition identity.
- A passing decode sample does not inspect every frame in a long output.

Release claims need licensed fixtures, measured timing error, Persian reviewer criteria, and
human-reviewed translation benchmarks. Until those exist, the automatic path is a checked local
workflow with explicit evidence and conservative failure rules.
