# Subtitle acquisition research

This note records the product and engineering decisions behind LingoMux subtitle discovery.
The survey was checked on July 20, 2026. Provider APIs and application behavior can change, so
an adapter must be checked against its current terms before release.

## Product boundary

The intended workflow starts with either a local media file or a film or episode name. It ends
with a subtitle that has a recorded source, passed local validation, and can be reviewed before
it is muxed or burned into a new media file.

LingoMux does not treat a provider score, file hash, or automatic sync score as proof that a
subtitle is correct. Those signals narrow the search. Validation and review remain separate
steps.

## Tools studied

| Project or product | Useful pattern | Limit for this project |
| --- | --- | --- |
| [Bazarr](https://github.com/morpheus65535/bazarr) | Library monitoring, provider choice, subtitle upgrades, history | It is designed around Sonarr and Radarr rather than a standalone file and CLI workflow |
| [Subliminal](https://subliminal.readthedocs.io/en/latest/user/usage.html) | Python API, filename metadata extraction, scoring, provider caching | Provider behavior and credentials still need application-level policy and audit records |
| [VLSub for OpenSubtitles.com](https://github.com/opensubtitles/VLSub-OpenSubtitles-com) | File-hash search with name fallback against the current REST API | It is a VLC extension rather than a reusable processing pipeline |
| [Subtitle Edit](https://github.com/SubtitleEdit/subtitleedit) | Waveform review, visual sync, OCR, speech transcription, batch tools | Its desktop editing model is larger than the first LingoMux review surface |
| [ffsubsync](https://github.com/smacke/ffsubsync) | Language-independent audio activity alignment | A single global offset or frame-rate correction cannot repair every edit or scene cut |
| [AutoSubSync](https://github.com/denizsafak/AutoSubSync) | Batch pairing and multiple synchronization engines | Engine orchestration needs clear confidence rules to avoid silent bad output |
| [Lingarr](https://github.com/lingarr-translate/lingarr) | Local and hosted translation provider choices for media libraries | Translation is its main task; discovery evidence and media publishing need other tools |
| [Jellyfin Open Subtitles plugin](https://jellyfin.org/docs/general/server/plugins/open-subtitles/) | Server-side account setup followed by per-file download | It is tied to a media server and a single subtitle service |
| [Infuse](https://support.firecore.com/hc/en-us/articles/215090967-Using-Subtitles) | Simple in-player selection among embedded, local, or downloaded tracks | It is a closed player workflow rather than an auditable library |
| [MKVToolNix](https://mkvtoolnix.download/doc/mkvmerge.html) | Explicit language tags, track flags, and subtitle muxing | It does not search, translate, or judge subtitle quality |

These tools suggest one consistent product direction: keep each stage inspectable, but make the
common route callable as one job. LingoMux should not copy the media-server assumption from
Bazarr or the player-only assumption from Infuse.

## Matching strategy

Search should use evidence in descending order of strength.

1. For a local file, calculate the OpenSubtitles movie hash and exact byte size. Search those
   fields first.
2. If the hash search returns no candidate, parse title, year, season, and episode from the file
   name. Explicit command options replace inferred values.
3. For a name-only request, require a title and accept the other fields as filters.
4. Rank returned files using language, subtitle type, hash match, release name, year, episode,
   edition, duration, and frame rate when each value is available.
5. Refuse automatic selection when the highest score is tied. The user can provide a stable
   candidate ID after inspecting the result list.

The OpenSubtitles movie hash is an identification checksum, not a security digest. It sums the
file size and little-endian 64-bit words from the first and last 64 KiB, modulo 2^64. A separate
SHA-256 digest is still needed for artifact integrity and provenance.

## Provider policy

The first live adapter uses the documented
[OpenSubtitles REST API](https://opensubtitles.stoplight.io/docs/opensubtitles-api/a172317bd5ccc-search-for-subtitles).
Future adapters should meet the same entry rules:

- The service has a documented API or an explicit integration agreement.
- Network access requires user consent and credentials come from environment variables or a
  local secret store.
- The adapter declares its host allowlist, request timeout, response limit, attribution text,
  and terms URL.
- Provider errors are sanitized before they reach a terminal, log, or Studio job record.
- Rate limits and download quotas are surfaced. Retry behavior must be bounded.
- Search caches are keyed by provider, normalized request, and provider policy version.

HTML scraping should not be a built-in provider strategy. It breaks often and may violate a
site's terms. A local plugin model can be considered later, but external plugins must not gain
implicit file or network access.

## Download and quarantine

Provider files are untrusted input. A safe acquisition job applies these checks before publishing
anything beside the media file:

1. Enforce the provider response limit and the job download limit.
2. Reject path components in provider file names.
3. Require the requested output suffix to match the downloaded file suffix.
4. Parse SRT, ASS, SSA, or WebVTT and reject empty or malformed timed text.
5. Inspect ZIP files for path traversal, symbolic links, encryption, excessive expansion,
   unsupported extensions, and size changes during extraction.
6. Write to a temporary sibling and publish atomically only after checks pass.
7. Keep the original media and downloaded subtitle unchanged when a later stage creates a synced
   or translated version.

Bitmap `.sub` files need format detection before they enter the OCR path. Treating every `.sub`
file as plain text would be incorrect.

## Synchronization ladder

No one synchronization method covers every release. The workflow should move through these
levels and stop when confidence is adequate:

1. Accept a provider hash match as strong release evidence, then still check cue bounds and
   language.
2. Align against a trusted subtitle for the same dialogue using text anchors. This can estimate
   an offset and linear timing scale.
3. Align subtitle activity with media audio activity. This is language independent and works for
   a constant offset.
4. Use an optional engine such as ffsubsync or alass when frame-rate drift or edit differences
   need a stronger model.
5. Use forced alignment with WhisperX-style word timing when speech text is available and the
   subtitle differs in segmentation.
6. Send low-confidence or piecewise results to review instead of choosing silently.

Audio activity synchronization can fail on music-heavy content, sparse dialogue, commentary,
or a subtitle made for a different cut. A score threshold must be paired with a margin over the
next-best offset. LingoMux already checks both values.

## Translation when the target language is absent

Discovery and translation should remain separate decisions. If the requested language is not
available:

1. Search for a source subtitle in a user-approved fallback language.
2. Prefer the source candidate with the strongest release and timing evidence.
3. Preserve cue IDs and timing while translating batches with surrounding context.
4. Apply glossary terms, named-entity consistency, punctuation rules, and target-language script
   checks.
5. Back-check cue count, tags, timestamps, and reading-speed limits.
6. Require review when meaning, timing, or formatting checks fall below their thresholds.

The [SubER paper](https://aclanthology.org/2022.iwslt-1.1/) is relevant to evaluation because it
scores translation text together with segmentation and timing. BLEU or sentence-level semantic
similarity alone does not measure subtitle usability.

## User surfaces

The same application service should drive all interfaces:

- Python: construct a provider and call `acquire_media_subtitle`.
- Command line: use `search-subtitles` for a file, `search-title` for a name, or `acquire` for the
  checked one-line path.
- Studio: render the same command schema, show capability checks, and keep job output local.
- Review: compare video playback, cue timing, source text, translation, and quality findings.

Commands should return typed reports and support JSON output. The Studio UI must not reimplement
provider requests or media operations in JavaScript.

## Current implementation

| Area | State |
| --- | --- |
| OpenSubtitles search by file metadata | Implemented |
| OpenSubtitles movie hash with exact byte size | Implemented |
| Automatic name fallback after an empty hash result | Implemented |
| Name-only film and episode search | Implemented |
| Ranked result explanations and tie refusal | Implemented |
| Bounded download with timed-text and ZIP inspection | Implemented |
| Safe single-member or explicit archive publication | Implemented |
| One-line acquire with optional audio sync | Implemented |
| CLI commands exposed in the local Studio catalog | Implemented |
| Multiple live provider registry | Planned |
| Persistent response cache and quota ledger | Planned |
| Candidate approval cards in Studio | Planned |
| Batch directory and series processing | Planned |
| Optional ffsubsync, alass, and forced-alignment adapters | Planned |
| Piecewise sync and automatic cut detection | Planned |
| End-to-end acquisition provenance in job manifests | Planned |

## Acceptance tests for the next phase

- A renamed local file finds a hash match without depending on its title.
- An unknown hash triggers exactly one metadata fallback request.
- An episode request does not select a different season or episode automatically.
- A response in the wrong language cannot win because of a hash flag.
- A tied top score requires an explicit candidate ID.
- Invalid timed text and hostile archives leave no final output.
- A failed sync leaves no partially published subtitle.
- Provider credentials never appear in JSON, logs, exceptions, or Studio job records.
- Batch mode respects provider quotas and can resume without downloading completed items again.
- A final mux or burn job verifies the new track and keeps the source media unchanged.
