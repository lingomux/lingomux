# Contribution backlog

This backlog turns the product roadmap into work that can be discussed, implemented, and
tested as separate contributions. Stable IDs should be used in issues and pull requests. An
item is complete only when its acceptance test is met.

## Legend

Priorities:

- P0: correctness, data safety, or a blocker for public contribution
- P1: required for the next supported product path
- P2: planned after the next product path works
- P3: later product or release work

Statuses:

- Ready: the expected behavior and test boundary are clear
- In progress: part of the acceptance test is implemented
- Complete: the acceptance test is covered by code and tests
- Design: a contract or product decision must be written before implementation
- Blocked: a listed dependency is not complete
- Later: valid work that is outside the next product milestone

`GFI` marks a good first issue. These items have a narrow boundary and do not require a
change to the central pipeline contract.

## Where contributors can start

Good first issues:

- `CORE-008`: make frozen data contracts deeply immutable
- `SYNC-007`: expose sampled synchronization anchors in JSON
- `LANG-009`: add language-profile fixture packs
- `ACQ-008`: add synthetic acquisition fixtures
- `ORG-003`: document the label and triage system
- `ORG-014`: add examples for implemented source paths
- `ORG-015`: record architecture decisions

Product work with a defined boundary:

- shared stage and failure records: `CORE-004` and `MAN-002`
- model revision, checksum, and license records: `MAN-003`
- archive encoding and cue validation: `ACQ-004`
- network consent and credential boundaries: `ACQ-005`
- provider registry and cache policy: `ACQ-011`
- batch series acquisition: `ACQ-012`
- Windows integration coverage: `ORG-008`

Specialist work:

- speech recognition: `ASR-001` through `ASR-011`
- bitmap subtitle OCR: `OCR-001` through `OCR-006`
- synchronization research: `SYNC-001` through `SYNC-006`
- Persian benchmark and cue fitting: `TRANS-008` through `TRANS-013`
- browser and media review: `REVIEW-001` through `REVIEW-007`

Contributions should use generated, public-domain, or redistributable fixtures. Do not add
film dialogue or media without recorded permission. Network adapters need current API terms,
request limits, attribution rules, and tests that do not contact the live service.

## Core pipeline and architecture

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| CORE-001 | P0 | Complete | Validate an existing target track | None | A `validate` command extracts the selected track, runs subtitle and media checks, emits JSON, and exits with code 2 when checks reject it |
| CORE-002 | P0 | Complete | Score source subtitle candidates | `LANG-001` | Ranking considers language, subtype, codec, title, default flag, and user override; ties are reported instead of silently choosing the first track |
| CORE-003 | P0 | Complete | Detect bitmap target tracks before planning a new track | None | A target-language PGS or VobSub stream is reported as existing and is not treated as a missing target |
| CORE-004 | P1 | In progress | Define a reusable stage contract | None | Inspect, acquire, transcribe, align, translate, fit, lint, package, and verify stages share typed input, output, evidence, progress, and failure records |
| CORE-005 | P1 | Blocked | Save resumable job state | `CORE-004`, `MAN-002` | An interrupted job resumes after the last verified stage without repeating provider or media work |
| CORE-006 | P1 | Complete | Publish a versioned manifest JSON Schema | None | Schema files validate generated manifests in tests and state their compatibility rules |
| CORE-007 | P1 | Blocked | Add manifest migrations | `CORE-006` | A command upgrades every supported old manifest and preserves fields that remain valid |
| CORE-008 | P1 | Complete | Make frozen models deeply immutable | None | Lists and mappings inside frozen public models cannot be changed after validation; regression tests cover each contract |
| CORE-009 | P2 | In progress | Emit structured progress events | `CORE-004` | Callers receive stage start, progress, warning, completion, and failure events without parsing CLI prose |
| CORE-010 | P2 | Blocked | Add cooperative cancellation | `CORE-004`, `CORE-009` | Provider and subprocess work stops cleanly, temporary artifacts are removed, and saved job state remains valid |
| CORE-011 | P1 | Complete | Reuse accepted automatic target sidecars | `ACQ-015` | Provider, translated, and transcribed targets use content-addressed names and a later run selects them without repeating the expensive stage |

## Subtitle acquisition

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| ACQ-001 | P1 | Complete | Define media identity fields | None | A typed record covers title, year, season, episode, duration, file size, hashes, release group, frame rate, and edition evidence |
| ACQ-002 | P1 | Complete | Define a subtitle acquisition provider protocol | `ACQ-001` | Search and download contracts expose provider IDs, candidate metadata, limits, attribution, and a terms URL |
| ACQ-003 | P1 | Complete | Rank acquisition candidates | `ACQ-001`, `ACQ-002`, `LANG-001` | Each score is explained and penalizes duration, frame-rate, episode, edition, subtype, and release mismatches |
| ACQ-004 | P0 | Complete | Quarantine downloaded files and archives | `ACQ-002` | Size, nesting, extension, path traversal, decompression ratio, encoding, and cue-count limits reject hostile input |
| ACQ-005 | P1 | Complete | Handle credentials and network consent | `ACQ-002` | Secrets come only from documented settings, logs redact them, and every search or download requires explicit consent |
| ACQ-006 | P2 | In progress | Add the first official subtitle API adapter | `ACQ-002`, `ACQ-004`, `ACQ-005` | The adapter uses a documented API, has mocked contract tests, records rate limits and terms, and supports attribution |
| ACQ-007 | P1 | Blocked | Record acquisition and removal provenance | `ACQ-002`, `MAN-003` | Manifests store provider, candidate ID, release evidence, attribution, retrieval time, terms reference, and removal reason |
| ACQ-008 | P2 | Blocked, GFI | Add synthetic acquisition fixtures | `ACQ-002` | Fixtures cover ranking, archives, encodings, rate limits, and rejected metadata without copyrighted dialogue |
| ACQ-009 | P1 | Complete | Search by local fingerprint or title | `ACQ-001`, `ACQ-006` | A local file searches by movie hash and byte size before name fallback; a name-only request supports film, season, and episode fields |
| ACQ-010 | P1 | Complete | Add a checked one-line acquisition job | `ACQ-003`, `ACQ-004` | One command selects an untied result, validates the download, can apply audio sync, and publishes only the accepted output |
| ACQ-011 | P1 | Complete | Add a provider registry and cache policy | `ACQ-002`, `ACQ-006` | Provider capabilities, cache keys, expiry, retry limits, quotas, terms, and attribution are visible before a job starts |
| ACQ-012 | P1 | In progress | Add batch directory and series acquisition | `ACQ-009`, `ACQ-011`, `CORE-005` | A resumable batch pairs episodes, respects provider quotas, skips accepted outputs, and reports ambiguous names without downloading |
| ACQ-013 | P1 | Design | Add candidate approval to Studio | `ACQ-003`, `REVIEW-001` | Users can compare score reasons, release evidence, provider terms, and download choice before network retrieval |
| ACQ-014 | P1 | Complete | Publish a selected archive member safely | `ACQ-004` | A single member is selected automatically; ambiguous archives list bounded choices and require `--archive-member` before checked publication |
| ACQ-015 | P0 | Complete | Add unattended hard-sub acquisition | `ACQ-003`, `LANG-011` | One command checks a tagged sidecar, embedded target text, then a configured provider before verified encoding |
| ACQ-016 | P0 | Complete | Reject unusable automatic subtitle candidates | `ACQ-015`, `LANG-003` | Parsing, blocking lint, declared script, and gross media timeline mismatch are checked before encoding; an invalid local candidate is skipped |

## Speech recognition

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| ASR-001 | P1 | Complete | Define word timing and confidence records | `CORE-004` | Every word distinguishes aligned, interpolated, and unknown timing and can record confidence and speaker identity |
| ASR-002 | P1 | Complete | Select an audio source track | None | Planning scores language, channels, commentary, descriptive audio, title, and default flag; ambiguous choices require an override |
| ASR-003 | P1 | Complete | Add a deterministic audio downmix plan | `ASR-002` | Generated FFmpeg arguments record track, channel mapping, sample rate, and normalization decisions |
| ASR-004 | P1 | Complete | Add a faster-whisper adapter | `ASR-001`, `ASR-003` | Local transcription produces source cues and word records, reports model revision, and passes a licensed or generated audio test |
| ASR-005 | P1 | Blocked | Add VAD and confidence policy | `ASR-004` | Silence, music-only spans, low-confidence words, and repeated hallucinated text are reported using configurable thresholds |
| ASR-006 | P1 | In progress | Add language detection with an explicit override | `ASR-004` | Detection confidence is retained, low confidence blocks continuation, and an override is recorded |
| ASR-007 | P1 | Design | Add model cache, checksum, and license records | `MAN-003` | Downloads resume safely, revisions are pinned, checksums are verified, and missing license metadata blocks an automated run |
| ASR-008 | P2 | In progress | Add optional WhisperX alignment | `ASR-001`, `ASR-004` | Missing language models and partial alignment produce explicit coverage instead of invented word times |
| ASR-009 | P2 | In progress | Build an ASR benchmark runner | `ASR-004` | Reports include WER, word-boundary error, memory, runtime, and difficult-audio categories on licensed fixtures |
| ASR-010 | P1 | Complete | Add an installed OpenAI Whisper CLI adapter | None | A cached model produces checked SRT from a selected audio stream, missing tools or models fail clearly, and model downloads require an explicit flag |
| ASR-011 | P1 | Complete | Add optional Whisper automatic fallback | `ASR-010`, `ACQ-015` | One hard-sub command can transcribe media with a cached local model, reuse the existing media report, translate when required, and retain the accepted target sidecar |

## Bitmap subtitle OCR

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| OCR-001 | P1 | In progress | Extract bitmap subtitle events and palettes | `CORE-004` | PGS and VobSub events can be extracted with original timing and stable IDs |
| OCR-002 | P1 | In progress | Define an OCR provider contract | `OCR-001` | Input contains images and language hints; output contains text, regions, confidence, and model identity |
| OCR-003 | P2 | In progress | Add bitmap preprocessing | `OCR-001` | Crop, scale, palette, threshold, and multi-line region choices are reproducible and covered by generated image tests |
| OCR-004 | P2 | In progress | Add an initial local OCR adapter | `OCR-002`, `OCR-003` | The adapter produces timed text with region confidence and cannot silently succeed with empty cues |
| OCR-005 | P2 | In progress | Reconstruct OCR cue text and line order | `OCR-004` | Reading order, multiple lines, repeated frames, and display intervals survive reconstruction |
| OCR-006 | P2 | In progress | Add an OCR review queue | `OCR-004`, `REVIEW-003` | Low-confidence text, uncertain line order, and unknown glyphs are listed with the source image |

## Synchronization

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| SYNC-001 | P1 | In progress | Correlate subtitle speech activity with audio | `ASR-003` | Offset and rate estimates include confidence, search range, sampled audio identity, and rejection thresholds |
| SYNC-002 | P1 | Blocked | Match source text against ASR words | `ASR-001`, `ASR-004` | Anchors retain scores, time evidence, and unmatched regions; translated target words are never aligned directly to foreign audio |
| SYNC-003 | P1 | Blocked | Add piecewise timing transforms | `SYNC-002` | Supported local edits produce monotonic segments; discontinuities and extreme warps are rejected |
| SYNC-004 | P1 | Blocked | Detect edition mismatches | `SYNC-001`, `SYNC-002` | Missing scenes, reordered regions, weak coverage, and inconsistent offsets stop automatic synchronization |
| SYNC-005 | P1 | Blocked | Record synchronization evidence | `SYNC-001`, `MAN-003` | Anchor coverage, residual distribution, dropped cues, clipped cues, transform segments, and rejection reason are stored |
| SYNC-006 | P2 | Blocked | Build a synchronization benchmark | `SYNC-001`, `SYNC-003` | Reports include median, p95, and worst boundary error for offset, frame-rate, alternate-cut, and false-match fixtures |
| SYNC-007 | P1 | Complete | Export sampled text anchors for review | None | `sync --json` can include cue IDs and source and reference times without subtitle text by default |

## Language, subtype, and format modeling

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| LANG-001 | P0 | Complete | Model subtitle subtype | None | Full dialogue, forced, signs, SDH, commentary, lyrics, and unknown are distinct typed values |
| LANG-002 | P0 | Complete | Include subtype in target-presence decisions | `LANG-001` | A forced target track does not satisfy a request for full dialogue, and the reverse is also rejected |
| LANG-003 | P1 | Complete | Add configurable language lint profiles | None | Reading speed, line count, line width, gaps, duration, script, and punctuation rules can vary by language and distribution profile |
| LANG-004 | P1 | Complete | Preserve qualified BCP 47 tags in Matroska | None | Script and region tags survive through IETF language metadata while legacy tags remain compatible |
| LANG-005 | P1 | Blocked | Preserve SDH and speaker semantics | `LANG-001` | Speaker labels, sound descriptions, music markers, positioning, and style spans survive translation or produce warnings |
| LANG-006 | P2 | In progress | Add ASS and WebVTT document adapters | None | Round-trip tests cover style spans, positioning, voice tags, notes, and unsupported-feature warnings |
| LANG-007 | P2 | Complete | Add an MP4 packaging adapter | `LANG-004` | Supported text converts to `mov_text`, incompatible features are reported, and original media preservation is verified |
| LANG-008 | P1 | Design | Test RTL rendering in supported players | None | Published results cover VLC, mpv, Jellyfin, and browser WebVTT with Persian, numbers, punctuation, markup, and mixed scripts |
| LANG-009 | P1 | Ready, GFI | Add language-profile fixture packs | `LANG-003` | Each profile has passing and failing samples with expected issue codes |
| LANG-010 | P2 | Complete | Write validated ASS presentation settings | None | Font, size, colors, emphasis, scale, spacing, angle, box mode, outline, shadow, alignment, margins, wrapping, and script resolution are tested in generated ASS output |
| LANG-011 | P1 | Complete | Add checked hard-sub encoding | None | One command styles and burns text, preserves every audio track, checks output structure and decoding, and replaces the destination only after verification |
| LANG-012 | P0 | Complete | Fix terminal punctuation in RTL rendering | `LANG-010` | Generated ASS applies direction per visual line for RTL language and script tags without changing stored subtitle text |

## Translation providers and quality

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| TRANS-001 | P1 | Complete | Add a provider registry and capability model | `CORE-004` | Providers declare local or hosted behavior, language support, structured output, request limits, revision data, and required consent |
| TRANS-002 | P1 | Complete | Add request-size-aware batching | None | Batches obey cue, character, and byte limits; one oversized cue returns an actionable error |
| TRANS-003 | P1 | Complete | Add bounded retries and backoff | `TRANS-001` | Retryable transport failures follow configured limits; schema failures keep split fallback behavior |
| TRANS-004 | P1 | Complete | Record prompt and response schema versions | None | A manifest identifies the exact prompt template and response schema used for translation |
| TRANS-005 | P1 | Complete | Minimize glossary disclosure per batch | None | Only glossary terms relevant to requested and context cues are sent; tests prove that unrelated terms are excluded |
| TRANS-006 | P1 | Complete | Test prompt injection and hostile provider output | None | Subtitle text cannot change instructions, request extra cues, leak context, add timing, or introduce blocked controls |
| TRANS-007 | P2 | Blocked | Add a hosted translation adapter | `TRANS-001`, `TRANS-003`, `ACQ-005` | Explicit consent, secret redaction, request accounting, structured response tests, and provider identity are present |
| TRANS-008 | P1 | Design | Build a licensed Persian benchmark set | None | License, source, reviewer process, data splits, and redistribution limits are documented |
| TRANS-009 | P1 | Blocked | Define human review criteria | `TRANS-008` | Review covers names, numbers, register, idioms, condensation, segmentation, RTL display, and timing |
| TRANS-010 | P1 | Blocked | Add a target cue-fitting stage | `TRANS-008`, `CORE-004` | The stage changes segmentation or wording under pause and clause rules, retains meaning evidence, and records cue lineage |
| TRANS-011 | P1 | Blocked | Retain cue locks and glossary decisions | `CORE-005`, `TRANS-010` | Reruns preserve approved text, terminology, and manual timing unless they are explicitly reset |
| TRANS-012 | P2 | Blocked | Add scene and speaker-aware batching | `ASR-001` | Shot or speaker evidence can split batches; absent evidence falls back to the current gap rule |
| TRANS-013 | P2 | Blocked | Report SubER, chrF, and COMET experiments | `TRANS-008` | Metrics are opt-in, versioned, reproducible, and cannot approve a release without human review |
| TRANS-014 | P1 | Complete | Add an offline Argos translation adapter | `TRANS-001` | Installed Argos language packages translate cues without network consent, preserve cue IDs and timing, and pass the existing integrity and lint gates |

## Local Studio

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| STUDIO-001 | P0 | Complete | Generate forms from CLI command definitions | None | Every visible CLI command exposes typed required, basic, and advanced fields without a second option registry |
| STUDIO-002 | P0 | Complete | Protect the loopback session and workspace | None | One-time launch, cookie, CSRF, Host, Origin, CSP, and resolved-root tests pass |
| STUDIO-003 | P0 | Complete | Run and cancel local jobs | `STUDIO-001` | Argument arrays run without a shell and cancellation stops descendant processes on Windows and POSIX |
| STUDIO-004 | P0 | Complete | Confirm active command risks | `STUDIO-001` | Network, model download, overwrite, browser, and in-place actions require server-checked acknowledgement |
| STUDIO-005 | P1 | Complete | Track and download changed outputs | `STUDIO-003` | Created and modified outputs appear on job cards, while deleted or replaced files are rejected |
| STUDIO-006 | P1 | In progress | Turn media inspection into track selectors | `CORE-004` | Inspect results populate audio, video, and subtitle fields without copying indexes |
| STUDIO-007 | P1 | Design | Add provider candidate approval | `ACQ-003`, `ACQ-007` | Evidence, score reasons, terms, and release identity are shown before download |
| STUDIO-008 | P1 | Ready | Preview subtitle appearance | None | Font, color, outline, margins, alignment, and RTL text render against a safe sample frame |
| STUDIO-009 | P2 | Ready | Preserve non-secret form drafts | `STUDIO-001` | Switching commands and reloading restores local values without storing credentials or launch tokens |
| STUDIO-010 | P1 | Ready | Add browser smoke tests | `STUDIO-001` | Desktop, mobile, keyboard, RTL, consent, cancellation, and artifact flows run in CI |
| STUDIO-011 | P2 | Complete | Add job filtering and rerun actions | `STUDIO-003` | Users can filter by state and copy a completed job back into an editable form |
| STUDIO-012 | P1 | Design | Integrate subtitle review into Studio | `REVIEW-001` | Generated SRT artifacts open in the existing session with explicit save behavior |

## Mobile control

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| MOBILE-001 | P1 | Complete | Control Studio through an SSH local forward | `STUDIO-002` | One desktop command prints an exact tunnel and phone URL while Studio stays on loopback |
| MOBILE-002 | P1 | Ready | Serve review through the Studio session | `STUDIO-012`, `REVIEW-001` | One paired phone session can open media, edit cues, and save without a second tunnel |
| MOBILE-003 | P1 | Design | Add local QR pairing and device sessions | `MOBILE-001` | Pairing is rendered locally, expires, grants narrow permissions, and never calls a third-party QR service |
| MOBILE-004 | P2 | Ready | Add reconnectable mobile job events | `STUDIO-003` | A phone reconnect can recover bounded job state without duplicating or losing a running job |
| MOBILE-005 | P1 | Ready | Test phone browser workflows | `STUDIO-010` | Touch, narrow viewport, RTL, consent, cancellation, and artifact download run in browser tests |

## Review application

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| REVIEW-001 | P1 | In progress | Extract application services from CLI wiring | `CORE-004` | Review clients call typed services and never construct media commands |
| REVIEW-002 | P2 | In progress | Add video, waveform, and cue timeline preview | `REVIEW-001` | Seeking and displayed cue timing stay within a documented tolerance |
| REVIEW-003 | P2 | In progress | Add source and target cue columns | `REVIEW-001` | Users can compare, filter, and edit cues while stable IDs and lineage remain intact |
| REVIEW-004 | P2 | In progress | Add keyboard timing and text edits | `REVIEW-002`, `REVIEW-003` | Split, merge, nudge, text edit, undo, and redo have deterministic save behavior |
| REVIEW-005 | P2 | In progress | Show glossary, confidence, and lint warnings | `REVIEW-003` | Each warning links to its source stage, cue, evidence, and resolution state |
| REVIEW-006 | P2 | Blocked | Persist approvals and manual locks | `TRANS-011`, `REVIEW-003` | Approved cues and decisions survive reruns and appear in the manifest |
| REVIEW-007 | P2 | In progress | Add RTL browser rendering tests | `REVIEW-003` | Automated snapshots cover direction, mixed scripts, punctuation, numbers, wrapping, and markup escaping |

## Manifest, privacy, and reproducibility

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| MAN-001 | P0 | Complete | Add a path privacy mode | None | Manifests can record relative names or salted identities instead of absolute user paths |
| MAN-002 | P1 | Design | Write failure and cancellation manifests | `CORE-004` | Records contain completed steps, safe error code, evidence, staged outputs, and recovery instructions |
| MAN-003 | P1 | Design | Record model revision, checksum, and license | None | Every selected model has all three fields or an automated run stops |
| MAN-004 | P1 | Blocked | Record stage timing and resource use | `CORE-004` | Manifests contain duration, device, peak memory when available, and cache hits for each stage |
| MAN-005 | P1 | Blocked | Record alignment and acquisition evidence | `ACQ-007`, `SYNC-005` | Candidate selection and timing decisions can be audited without storing dialogue |
| MAN-006 | P2 | Complete | Add a manifest verification command | `CORE-006` | The command checks schema, artifact hashes, tool records, and internal consistency |
| MAN-007 | P3 | Blocked, Later | Add optional manifest signing | `MAN-006` | Detached signatures verify without network access and do not expose secrets |

## Contribution, release, documentation, and organization work

| ID | Priority | Status | Contribution | Dependencies | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| ORG-001 | P0 | In progress | Decide public contribution visibility | None | Source, issues, contribution policy, and private security reporting are reachable to every intended contributor |
| ORG-002 | P0 | Complete | Add repository issue forms | `ORG-001` | Bug, feature, provider, translation-quality, and security-routing forms request reproducible evidence |
| ORG-003 | P1 | Blocked, GFI | Document labels and triage rules | `ORG-001` | Priority, area, status, good-first-issue, blocked, terms-review, and fixture-license labels have written meanings |
| ORG-004 | P1 | Complete | Add a local contributor quick start | None | It links organization policy and documents setup, focused tests, integration prerequisites, change scope, and fixture licensing |
| ORG-005 | P1 | Design | Add a changelog and release policy | None | Pre-alpha compatibility, schema support, deprecation windows, and release-note rules are documented |
| ORG-006 | P1 | Blocked | Add a trusted PyPI release workflow | `ORG-005` | Tags build once, run release checks, publish through trusted identity, and attach checksums |
| ORG-007 | P1 | Blocked | Publish package provenance and an SBOM | `ORG-006` | Each release contains source provenance, dependency inventory, wheel hash, and source archive hash |
| ORG-008 | P1 | Ready | Run media integration tests on Windows | None | The generated FFmpeg demo passes on Windows CI rather than excluding all integration tests |
| ORG-009 | P2 | Ready | Add macOS integration coverage | None | Core media pipeline and CLI encoding tests pass on a current macOS runner |
| ORG-010 | P1 | Complete | Add a coverage floor | None | CI fails below an agreed line and branch threshold, with exclusions documented |
| ORG-011 | P1 | Ready | Add property and fuzz tests for input parsers | None | SRT, ffprobe JSON, language tags, archives, and provider JSON have bounded randomized tests |
| ORG-012 | P2 | Blocked | Add performance regression jobs | `ASR-009`, `SYNC-006` | Known fixtures track runtime, memory, media hash cost, and provider batch count |
| ORG-013 | P0 | Blocked | Publish or correct the project website | `ORG-001` | Homepage, installation, source, contribution, privacy, and project-status links resolve for intended users |
| ORG-014 | P1 | Blocked, GFI | Add examples for each implemented source path | `ACQ-006`, `ASR-004`, `OCR-004` | Acquisition, ASR, OCR, synchronization, translation, review, and recovery examples use generated or licensed inputs |
| ORG-015 | P1 | Ready, GFI | Add architecture decision records | None | Provider isolation, Matroska-first packaging, manifest privacy, model licensing, and repository boundaries have concise records |
| ORG-016 | P1 | Blocked | Publish benchmark contribution rules | `TRANS-008` | Data rights, reviewer consent, redistribution, anonymization, scoring, and removal procedures are explicit |
| ORG-017 | P1 | Complete | Correct documented architecture drift | None | Documentation matches type-relative stream verification, transactional promotion, planned cue fitting, and Windows test coverage |
| ORG-018 | P1 | Complete | Update release metadata for tested Python versions | None | Package classifiers and the support policy match the CI matrix |

## Repository boundaries

Keep adapters and core contracts in `lingomux/lingomux` while those interfaces are changing.
Create another repository only when its dependencies, access rules, or release schedule are
independent.

- `lingomux/lingomux`: CLI, core contracts, media adapters, language providers, tests, and the
  generated demo
- `lingomux/lingomux.github.io`: public product and documentation site
- `lingomux/.github`: organization contribution policy, security policy, issue defaults, code
  of conduct, and organization profile
- `lingomux/lingomux-bench`: benchmark tooling and redistributable metadata; restricted media
  stays outside Git history
- `lingomux/lingomux-review`: create after `REVIEW-001` defines an independent service boundary
  and the client needs its own release cycle

Provider adapters should remain in the core repository until `TRANS-001` defines compatibility
and the first two adapters prove that the contract works. A provider belongs in a separate
repository only when it has separate credentials, terms review, dependencies, or releases.

## Dependency order

The shortest path from the current release to the next product paths is:

1. Finish the shared stage contract in `CORE-004`, then add `MAN-002` and `MAN-003`.
2. Define word evidence in `ASR-001`, finish the audio plan, and add the first word-level ASR adapter.
3. Add `SYNC-001` and `SYNC-002` after word timing and confidence records are stable.
4. Finish archive member validation and acquisition provenance before enabling batch provider work.
5. Build bitmap extraction and the OCR contract before selecting an OCR engine.
6. Create the Persian benchmark before cue fitting or automatic metric gates.
7. Extract application services before starting the review client.
8. Publish release and contribution policy before inviting broad external contributions.
