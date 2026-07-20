# Research notes

These notes record the sources used for the initial LingoMux design. They separate findings that are ready to implement from work that still needs a benchmark or product experiment.

## Context-aware subtitle translation

Independent cue translation loses information carried across dialogue turns. Research on [context-aware machine translation](https://aclanthology.org/2020.wmt-1.71/) reports gains on discourse tests such as pronoun resolution that aggregate BLEU can miss. A [2024 professional subtitling study](https://aclanthology.org/2024.eamt-1.46/) found fewer context-related post-editing errors when film metadata and surrounding text were available.

LingoMux therefore sends gap-bounded cue groups with cue IDs, nearby dialogue, a register, and glossary state. Context cues are reference material and are excluded from the requested output. Groups currently split on a configurable long subtitle gap. Shot changes and speaker turns can improve that rule later.

Subtitle text also needs a meaning-preserving length pass after translation. Work on [length-controlled subtitle translation](https://aclanthology.org/2019.iwslt-1.31/) and [subtitle compression controls](https://aclanthology.org/2025.coling-main.429/) supports treating translation and cue fitting as separate operations. That fitting stage remains planned because it needs human-reviewed Persian examples.

## Speech recognition and alignment

[Whisper](https://arxiv.org/abs/2212.04356) is a useful multilingual source transcript baseline. [faster-whisper](https://github.com/SYSTRAN/faster-whisper) exposes local inference, VAD, confidence fields, and word timestamps with lower resource use. Whisper's speech translation task targets English, so Persian output still belongs in a separate text translation stage.

The first adapter follows the official [OpenAI Whisper command-line interface](https://github.com/openai/whisper/blob/main/README.md). It invokes the user's installed `whisper` executable instead of adding model weights or a Python runtime dependency to LingoMux. The command supports language detection or an explicit source language, model and device selection, an initial prompt, JSON output, and word timestamps. LingoMux reads the segment records defined by Whisper's [transcription implementation](https://github.com/openai/whisper/blob/main/whisper/transcribe.py), converts seconds to integer microseconds, then applies subtitle timing checks before writing SRT.

Model downloads are an explicit choice. Without `--allow-model-download`, LingoMux checks for the selected `.pt` file in the Whisper cache before starting. This first adapter gives existing Whisper users a working local stage. It does not yet add VAD, word confidence, diarization, or forced alignment.

[WhisperX](https://arxiv.org/abs/2303.00747) combines batched transcription, VAD, and phoneme alignment. Its source-word timing can support cue boundaries, but alignment coverage drops when the transcript is wrong, speakers overlap, or a language model is missing. Future word records should distinguish aligned, interpolated, and unknown timing.

Translated Persian words must not be aligned directly to foreign-language audio. The safer sequence is source-word alignment, phrase mapping, then target cue fitting.

## Existing subtitle synchronization

[ffsubsync](https://github.com/smacke/ffsubsync) correlates subtitle speech activity with audio and handles global offsets and frame-rate differences. [alass](https://github.com/kaegi/alass) is a reference for local timing changes caused by alternate cuts.

The proposed sync order is:

1. Reuse an embedded track known to match the media.
2. Try offset and rate correction.
3. Match downloaded source text against an ASR transcript with word times.
4. Fit local anchors only when coverage supports them.
5. Reject edition mismatches instead of forcing a large time warp.

A sync score is evidence, not proof. A job record should retain anchor coverage and residual timing error.

## Subtitle constraints

Line length and reading speed vary by language, audience, and distributor. Public [Netflix timing guidance](https://partnerhelp.netflixstudios.com/hc/en-us/articles/360051554394-Timed-Text-Style-Guide-Subtitle-Timing-Guidelines) is a useful profile, not a universal rule.

LingoMux currently checks overlap, cue gaps, duration, graphemes per line, line count, and characters per second. Later profiles can set different thresholds without changing the document model.

[SubER](https://aclanthology.org/2022.iwslt-1.1/) evaluates subtitle text, segmentation, and timing together and correlates with post-editing effort better than text-only measures in its reported tests. It is the leading candidate for end-product regression tests. chrF and COMET can support translation experiments, while human review remains the release gate.

## Persian text

Persian subtitle handling needs explicit rules for Arabic versus Persian Yeh and Kaf, ZWNJ, Unicode normalization, and mixed right-to-left and left-to-right text. Research on [Persian word segmentation and ZWNJ](https://aclanthology.org/2020.coling-main.406/) shows that half-space errors are a language-processing issue, not only display cleanup. The [Unicode Bidirectional Algorithm](https://www.unicode.org/reports/tr9/) defines logical storage and visual ordering.

The current language profile:

- reports Arabic Yeh, Alef Maksura, and Arabic Kaf variants
- reports suspicious ZWNJ placement and zero-width joiners
- rejects explicit bidi override and isolate controls
- reports non-NFC text
- checks that ordinary alphabetic cues contain Persian script

LingoMux never reverses Persian strings. Rendering tests in VLC, mpv, Jellyfin, and browser WebVTT remain release work.

## Media packaging

[FFmpeg stream copy](https://ffmpeg.org/ffmpeg-all.html#Streamcopy) avoids decoding and encoding selected streams. Matroska remains the pipeline output because it accepts common text subtitle formats and retains a broad stream inventory. [mkvmerge language options](https://mkvtoolnix.download/doc/mkvmerge.html) are the reference for later IETF language tags and track flags.

Standalone output now has separate Matroska and MP4-family rules. Matroska preserves new ASS or SSA tracks and converts new WebVTT to SRT. MP4, M4V, and MOV convert a new SRT or WebVTT track to `mov_text`. They reject ASS or SSA because that conversion would lose the requested presentation settings. They also reject source attachments or existing subtitle codecs that cannot be copied into the target container.

Hard-sub output follows FFmpeg's documented [libass subtitle filters](https://ffmpeg.org/ffmpeg-filters.html#subtitles-1). LingoMux writes a validated ASS document first, then uses the `ass` filter so every supported source sidecar follows the same appearance path. A user font directory is passed through the filter's `fontsdir` option. Explicit [FFmpeg stream mapping](https://ffmpeg.org/ffmpeg.html#Stream-selection) selects one video stream and every optional audio stream; source soft subtitles are not mapped.

Unlike muxing, hard subtitles require video decoding, filtering, and encoding. The initial encoder set is limited to software H.264 and H.265 because their preset and CRF behavior can share one checked interface. Hardware encoder controls and WebM need separate profiles rather than accepting arbitrary FFmpeg option strings.

## Product landscape

| Project | Main lesson for LingoMux |
| --- | --- |
| [Subtitle Edit](https://github.com/SubtitleEdit/subtitleedit) | Editing, waveform review, OCR, ASR, and manual quality control |
| [Bazarr](https://github.com/morpheus65535/bazarr) | Provider adapters, language profiles, candidate scoring, and library automation |
| [Subliminal](https://github.com/Diaoul/subliminal) | Embeddable Python provider interfaces and subtitle matching |
| [Lingarr](https://github.com/lingarr-translate/lingarr) | Translation provider separation for local and hosted services |
| [ffsubsync](https://github.com/smacke/ffsubsync) | Fast speech-activity synchronization |
| [Subaligner](https://github.com/baxtree/subaligner) | Alignment workflows, containers, and test fixtures |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Local ASR with word timing and VAD |
| [WhisperX](https://github.com/m-bain/whisperX) | Forced alignment and optional diarization |
| [MKVToolNix](https://mkvtoolnix.download/) | Matroska track metadata and attachment handling |

No reviewed project owns the full decision chain from source selection through contextual translation, sync evidence, non-destructive muxing, and output verification. That chain is the product boundary for LingoMux.

## Model and service licensing

Code licenses and model licenses must be tracked separately. NLLB and some multilingual ASR weights carry noncommercial terms. They should not become silent defaults. Every future model adapter needs a recorded revision, download source, checksum, and license before it can be selected by an automated run.

Subtitle provider terms also matter. Network acquisition must use documented APIs with user credentials and explicit consent. The project will not scrape provider sites or support DRM bypass.
