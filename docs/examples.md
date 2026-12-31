# Command examples

This page collects automation-oriented examples. Paths and stream indexes are examples, not defaults. Multiline commands use POSIX `\` continuation. In PowerShell, place the same arguments on one line.

## Studio quick paths

Open a folder from PowerShell or Command Prompt:

```powershell
lingomux ui --workspace "C:\Videos"
```

Open the current folder without starting a browser automatically:

```console
lingomux ui --workspace . --no-open
```

Start the same Studio for a phone through an SSH local forward:

```powershell
lingomux mobile --ssh username@computer --workspace "C:\Videos"
```

Run the printed tunnel in the phone's SSH client, then open the printed phone URL. Use
`--phone-port` when that loopback port is occupied on the phone. See the [mobile guide](mobile.md)
for the port mapping and review setup.

Choose **Transcribe Fast** when faster-whisper is installed. Set Media to `film.mkv`, Output to
`film.en.srt`, Language to `en`, then review the generated command:

```powershell
& lingomux transcribe-fast film.mkv --output film.en.srt --language en --model-inventory models.json
```

Choose **Burn** to make subtitles permanent. The basic form takes media, subtitle, output, and
language. Advanced settings expose the same appearance and encoder values as the terminal:

```powershell
& lingomux burn film.mkv film.fa.srt -o film.fa.hardsub.mp4 -l fa --font-name "Vazirmatn" --font-size 52 --primary-color "#FFFFFF" --outline-color "#000000" --outline 3 --margin-vertical 72 --video-encoder libx264 --crf 20 --preset medium
```

Choose **Mux** for a selectable track without video re-encoding:

```powershell
& lingomux mux film.mkv film.fa.srt -o film.fa.mkv -l fa --title Persian --default
```

For a dubbed series episode, set Media before selecting a stream. Studio labels the actual tracks,
for example:

- `#0 | Video | H264 | 1920x1080 | default`
- `#1 | Audio | EAC3 | ko | 6 ch | Korean original | default`
- `#2 | Audio | EAC3 | fa | 6 ch | Persian dub`
- `#3 | Subtitle | SUBRIP | en | English`
- `#4 | Subtitle | HDMV PGS SUBTITLE | ko | Korean signs | forced`

The Audio track selector shows the two audio choices. Extract, Validate, Plan, and Run show only
the text subtitle at index 3. OCR shows only the PGS track at index 4. Leave an optional selector on
**Use automatic selection** when the media metadata is trustworthy.

Studio asks before active network, download, overwrite, or in-place actions. The copied command
contains the corresponding flags, so the same decision remains visible when it is moved to a
terminal. See the [Studio guide](studio.md) for session and artifact behavior.

## Inspect JSON

```console
uv run lingomux inspect film.mkv --json
```

Selected fields from the full report:

```json
{
  "path": "/media/film.mkv",
  "format_name": "matroska,webm",
  "duration_seconds": 5421.8,
  "streams": [
    {
      "index": 0,
      "kind": "video",
      "codec": "hevc",
      "language": "und"
    },
    {
      "index": 1,
      "kind": "audio",
      "codec": "aac",
      "language": "eng",
      "title": "Main audio"
    },
    {
      "index": 2,
      "kind": "subtitle",
      "codec": "subrip",
      "language": "eng",
      "title": "English"
    }
  ]
}
```

The report retains ffprobe's absolute stream indexes. Pass the subtitle index to `extract`.

## Plan JSON

```console
uv run lingomux plan film.mkv --from en --to fa --json
```

Useful automation fields:

- `already_present` tells a caller that no new target track should be added. Use `validate` with
  the reported target stream when the existing text track must be checked.
- `source_kind` identifies embedded text or the local speech-recognition path.
- `source_stream_index` can be passed to `extract`.
- `source_subtype` distinguishes full dialogue, forced, SDH, commentary, lyrics, and signs tracks.
- `ready_to_run` describes the embedded `run` path. Speech-recognition plans remain false because
  they require the separate `speech` command and Whisper options.
- each step reports `network` and `encodes_media` separately.

When language metadata is missing or wrong, inspect the file and choose an absolute stream index:

```console
uv run lingomux plan film.mkv --from en --to fa --source-track 2
uv run lingomux run film.mkv --from en --to fa --source-track 2 --title Persian --model MODEL_NAME --model-inventory models.json --allow-network --output film.fa.mkv
```

The second command is also a copy-ready PowerShell form because it is on one line.

## Local Whisper transcription

Check that the OpenAI Whisper CLI is visible:

```console
uv run lingomux doctor
```

Transcribe a cached model without a network download:

```console
uv run lingomux transcribe episode-01.mkv \
  --language en \
  --model small \
  --model-inventory models.json \
  --output episode-01.en.srt \
  --json
```

The JSON result records the absolute audio stream index, its container language, the selected model,
its revision, checksum and license, detected or requested language, cue count, duration, lint warning
count, and selection reasons.

If the default audio is a dub or the container metadata is unreliable, inspect and select the dialogue stream yourself:

```console
uv run lingomux inspect episode-01.mkv
uv run lingomux transcribe episode-01.mkv --audio-track 3 --language ja --model medium --model-inventory models.json --output episode-01.ja.srt
```

Automatic selection penalizes commentary and audio-description dispositions or titles. An explicit index always wins. The command extracts only the selected stream to temporary 16 kHz mono PCM for Whisper. It does not re-encode the source media.

Whisper can detect the spoken language when `--language` is omitted:

```console
uv run lingomux transcribe interview.mov --model turbo --model-inventory models.json --output interview.source.srt
```

The standard Whisper `turbo` model is intended for transcription, not translation to a target language. LingoMux always asks Whisper for source-language transcription. Translate that SRT in the next stage so glossary, context, and target-language checks still apply.

## Full speech run

For media without an embedded source subtitle, one CMD line can transcribe, translate, check, mux,
and verify the new selectable track:

```console
lingomux speech movie.mkv -o movie.fa.mkv --from en --to fa --title Persian --model MODEL_NAME --whisper-model small --model-inventory models.json --allow-network
```

The command writes `movie.fa.en.srt`, `movie.fa.srt`, and `movie.fa.mkv` by default. Select an audio
stream when inspection shows multiple plausible dialogue tracks:

```console
lingomux speech episode.mkv -o episode.fa.mkv --from en --to fa --title Persian --model MODEL_NAME --whisper-model medium --model-inventory models.json --audio-track 3 --initial-prompt "NAMES_AND_TERMS" --allow-network
```

Use `--allow-model-download` only when Whisper may fetch a missing model. `--json` returns the plan,
selected audio track, model names, transcription report, translation checks, lint report, and media
verification.

Create the inventory once from the local model artifacts:

```console
lingomux record-model speech-model.bin -o models.json --role speech-recognition --name small --revision MODEL_REVISION --license MODEL_LICENSE
lingomux record-model translation-model -o models.json --role translation --name MODEL_NAME --revision MODEL_REVISION --license MODEL_LICENSE --append
```

`record-model` computes the checksum. Confirm the revision and license at the model source before
running it. A directory hash includes sorted relative paths, sizes, and contents.

## Full embedded text run

```console
uv run lingomux run film.mkv \
  --from en \
  --to fa \
  --title Persian \
  --model MODEL_NAME \
  --model-inventory models.json \
  --allow-network \
  --output film.fa.mkv \
  --json
```

`run` hashes full input and output files by default. For a faster local experiment:

```console
uv run lingomux run film.mkv \
  --from en \
  --to fa \
  --title Persian \
  --model MODEL_NAME \
  --model-inventory models.json \
  --allow-network \
  --no-hash-artifacts \
  --no-hash-media \
  --decode-seconds 1 \
  --output film.fa.mkv
```

This reduces verification work. It should not be used as the release check for an important output.

Use a salted manifest when the original path must not appear in the audit record:

```console
lingomux run film.mkv -o film.fa.mkv --from en --to fa --title Persian --model MODEL_NAME --model-inventory models.json --allow-network --manifest-path-privacy salted
```

The manifest stores neither the original directories nor the salt. Two separate CLI runs
therefore produce different path identities for the same file.

Check a saved manifest and every unsalted artifact it names:

```console
lingomux verify-manifest film.fa.lingomux.json --json
```

The command exits with code 2 for a schema, consistency, size, or SHA-256 failure. Salted paths are
reported as skipped because the manifest cannot reverse them into local file names.

Upgrade an older completed manifest before passing it to a version 4-only consumer:

```console
lingomux migrate-manifest film.fa.v3.json -o film.fa.v4.json
lingomux verify-manifest film.fa.v4.json --json
```

The migration command refuses failed or inconsistent version 3 records. It retains valid artifact
paths and hashes, tool records, verification, and old pipeline settings. Use `--overwrite` only when
replacing an earlier migration result is intentional.

The JSON result includes separate `translation_quality` and `lint` reports. Translation integrity covers source-to-target facts such as cue identity, timing, numbers, and glossary values. Subtitle lint covers the target file's timing, layout, and language profile.

## Strict subtitle lint in scripts

```console
uv run lingomux lint film.fa.srt --language fa --strict --json
uv run lingomux lint film.fa.srt --language fa --profile streaming --strict --json
```

The JSON `profile` field is `default` when no named profile is selected. Named profiles make the
threshold choice explicit for repeatable distribution checks.

Exit codes:

- `0` means the requested check passed.
- `1` means input, parsing, provider, or external tool failure.
- `2` means lint or media verification completed and found blocking issues.

Example issue object:

```json
{
  "severity": "warning",
  "code": "fa-arabic-codepoint",
  "message": "Use Persian Yeh and Kaf code points instead of U+0643 U+064A",
  "cue_id": "184"
}
```

The repository includes original passing and failing samples for every named profile. Run them
directly when changing thresholds or integrating lint into another tool:

```console
lingomux lint examples/lint-profiles/general/pass.en.srt -l en --profile general --strict
lingomux lint examples/lint-profiles/broadcast/fail.fa.srt -l fa --profile broadcast --strict
lingomux lint examples/lint-profiles/streaming/fail.ja.srt -l ja --profile streaming --json
```

The [fixture manifest](../examples/lint-profiles/manifest.json) lists the expected issue codes. Each
sample uses original dialogue covered by this repository's license.

## Reference-text synchronization

```console
uv run lingomux sync reference.en.srt candidate.en.srt \
  --language en \
  --minimum-anchors 5 \
  --minimum-coverage 0.25 \
  --maximum-residual-ms 500 \
  --output candidate.synced.en.srt \
  --json
```

Example report:

```json
{
  "mode": "affine",
  "scale": 1.000959,
  "offset_us": -1420000,
  "anchor_count": 614,
  "coverage": 0.82,
  "median_residual_us": 74000,
  "p95_residual_us": 311000,
  "dropped_cue_count": 0,
  "clipped_cue_count": 0,
  "output": "/media/candidate.synced.en.srt"
}
```

Review anchors near the beginning, middle, and end of a real movie. A low residual does not rule out a local edit mismatch between anchors. Cues moved entirely before the media start are removed, and cues that cross the start are clipped to zero. Both counts appear in the report.

## Mux flags

Mark a new subtitle as forced:

```console
uv run lingomux mux film.mkv signs.fa.srt \
  --language fa \
  --title "Persian signs" \
  --forced \
  --output film.signs.fa.mkv
```

Mark a full subtitle as the default track only when that behavior is intended:

```console
uv run lingomux mux film.mkv film.fa.srt \
  --language fa \
  --title Persian \
  --default \
  --output film.fa.mkv
```

## Subtitle presentation and containers

Create an ASS sidecar with player-facing font, size, color, outline, alignment, and margins:

```console
uv run lingomux style film.fa.srt \
  --language fa \
  --font-name "Vazirmatn" \
  --font-size 54 \
  --primary-color "#F7F7F7" \
  --background-color "#00000080" \
  --outline 2.5 \
  --alignment 2 \
  --margin-vertical 70 \
  --output film.fa.ass
```

Mux the styled track into Matroska:

```console
uv run lingomux mux film.mkv film.fa.ass --language fa --title Persian --output film.fa.mkv
```

Container behavior:

| Output suffix | New sidecars | New subtitle codec | Important limit |
| --- | --- | --- | --- |
| `.mkv` | SRT, ASS, SSA, WebVTT | copied, except WebVTT becomes SRT | Best choice for styled ASS |
| `.mp4` | SRT, WebVTT | `mov_text` | No ASS or SSA styling, no attachments |
| `.m4v` | SRT, WebVTT | `mov_text` | Same checks as MP4 |
| `.mov` | SRT, WebVTT | `mov_text` | Same checks as MP4 |

An MKV can keep an ASS track with its settings, but a player can still override soft-subtitle preferences. Use `burn` when the subtitle must become part of every video frame.

Automatic one-line hard subtitle, including local, embedded, or provider selection:

```console
lingomux auto-burn film.mkv -l fa --allow-network
```

No LLM is used for target subtitle retrieval. The output defaults to `film.fa.hardsub.mkv`.
Remove `--allow-network` when a matching local sidecar or embedded target track exists. The
command rejects unusable candidates before encoding, tests NVENC, and falls back to libx264 when
hardware encoding cannot start. An accepted provider subtitle is saved under a content-addressed
name and is selected locally on the next run.

Translate an English sidecar or embedded English track with installed Argos packages:

```console
lingomux auto-burn film.mkv -l fa --from en --model-inventory models.json
```

For an episode with Korean and English embedded subtitles and only an English-to-Persian package
installed, omit `--from` to let LingoMux try the next embedded language if a pair is missing:

```console
lingomux auto-burn episode.mkv -l fa --model-inventory models.json
```

Use a cached local speech model only when there is no usable text source:

```console
lingomux auto-burn film.mkv -l fa --from en --whisper --model-inventory models.json
```

The speech fallback is opt-in because a full film transcription can take time. `auto` prefers a
discovered faster-whisper installation and otherwise uses OpenAI Whisper. Model downloads are off
unless `--allow-model-download` is supplied. When transcription or translation creates the target,
the accepted target sidecar is saved for later runs. Use `--temporary-subtitle` when the sidecar
should exist only for the current job.

Translation requires a matching `translation` model record. Speech also requires a matching
`speech-recognition` record. Supply both in the version 1 inventory when both fallbacks may run.

Automatic selection with appearance settings:

```console
lingomux auto-burn film.mkv -l fa --allow-network -f Vazirmatn -s 56 -a 2 -m 72 --opaque-box
```

Use an explicit subtitle but keep automatic output naming and encoder selection:

```console
lingomux auto-burn film.mkv -l fa --subtitle reviewed.fa.srt
```

Minimal one-line hard subtitle:

```console
uv run lingomux burn film.mkv film.fa.srt -o film.fa.mp4
```

Fast one-line hard subtitle with appearance settings:

```console
uv run lingomux burn film.mkv film.fa.srt -o film.fa.mp4 -l fa -f Vazirmatn -s 56 -a 2 -m 72 -q --opaque-box
```

Fast NVIDIA H.264 output with copied MKV audio:

```console
uv run lingomux burn film.mkv film.fa.srt -o film.fa.mkv -l fa -f Tahoma -s 36 -a 2 -m 40 --video-encoder h264_nvenc --audio-encoder copy -q
```

This path requires an NVIDIA GPU supported by FFmpeg and an `h264_nvenc` encoder in `ffmpeg -encoders`. Quick mode selects preset `p3` and CQ 23. Without `-q`, the defaults are `p4` and CQ 20.

Detailed H.265 example:

```console
uv run lingomux burn film.mkv film.fa.srt \
  --output film.fa.mkv \
  --language fa \
  --font-name Vazirmatn \
  --font-size 58 \
  --primary-color "#F7F7F7" \
  --outline-color "#101010" \
  --background-color "#000000A0" \
  --opaque-box \
  --alignment 2 \
  --margin-vertical 76 \
  --video-encoder libx265 \
  --preset slow \
  --crf 19 \
  --audio-encoder copy \
  --verify-seconds 5
```

For `.mkv`, `--audio-encoder auto` resolves to `copy`. For `.mp4`, `.m4v`, and `.mov`, it resolves to `aac`. Every source audio stream is mapped. Source soft subtitles, attachments, extra video streams, and data streams are left out because the result is a hard-sub viewing file rather than an archival remux.

The selected video defaults to the default non-picture stream, then the largest usable stream. Use `--video-track INDEX` when a file contains alternate angles or unreliable dispositions. `--fonts-dir PATH` makes font files in one directory available to libass without installing them system-wide.

The result JSON includes effective encoders, preset, quality value, pixel format, selected video index, effective style, cue and warning counts, output codec, audio count, chapter count, duration difference, and decoded verification length. The `crf` field remains the quality input for API compatibility; NVENC applies it as CQ.

```console
uv run lingomux burn film.mkv film.fa.srt -o film.fa.mp4 -q --json
```

Hard-sub encoding re-encodes video and can introduce generation loss. It is much slower than `mux`. Keep the source media. Use `mux` when selectable text and later style changes are more important than fixed appearance.

## Deep verification JSON

```console
uv run lingomux verify film.mkv film.fa.mkv \
  --language fa \
  --title Persian \
  --subtitle film.fa.srt \
  --hash-media \
  --decode-seconds 30 \
  --json
```

A passing report includes the original and output stream counts, the new subtitle index, the number of media packet hashes compared, and the decoded duration. Any inventory, metadata, chapter, round-trip, hash, or decode problem makes the command fail.

## Glossary handling

Keep glossary files in source control only when their contents are safe to publish. Provider credentials do not belong in a glossary or command argument.

```json
{
  "Commander": "فرمانده",
  "North Gate": "دروازه شمالی",
  "Project Atlas": "پروژه اطلس"
}
```

The job manifest stores a SHA-256 hash of this mapping, not its contents. This identifies which glossary state was used without copying terms into the audit record.

## Local word-timed transcription

Use the installed `faster_whisper` package without moving it into the project environment:

```powershell
lingomux transcribe-fast interview.mp4 -o interview.en.srt -l en --python-executable C:\Python312\python.exe --model base.en --model-inventory models.json --device cuda --compute-type float16 --initial-prompt "LingoMux is the product name."
```

Example summary:

```text
output      interview.en.srt
language    en (99.8%)
audio track 1 (en)
model       base.en on cuda float16
engine      faster-whisper 1.2.1 on Python 3.12
cues        2; words 15; timed 100.0%
confidence  0 warnings; 0/15 low words; 0/2 low segments
non-speech 0 spans; 0 decoded; repeats 0
```

The first uncached run includes model loading. A warm run is much faster. Compare the transcript
against known text with the library benchmark helpers before changing prompts or beam size across
a collection.

Raise or lower the confidence thresholds for the audio source, then keep the chosen values with
the command used to create the subtitle:

```powershell
lingomux transcribe-fast interview.mp4 -o interview.en.srt -l en --model base.en --model-inventory models.json --minimum-word-confidence 0.4 --minimum-segment-confidence 0.4 --maximum-no-speech-probability 0.7 --minimum-non-speech-seconds 3 --repeated-text-count 3 --json
```

The JSON report keeps at most 200 issue details while retaining the full issue count. Long gaps are
reported as possible silence or music. High no-speech probability with decoded text and repeated
consecutive cues are useful hallucination signals, but they still require review.

For automatic language selection, keep the detection gate explicit:

```powershell
lingomux transcribe-fast interview.mp4 -o interview.detected.srt --model large-v3 --model-inventory models.json --minimum-language-confidence 0.8 --json
```

The command stops without publishing the SRT when the engine omits confidence or reports a value
below the threshold. `--language en-US` records an override and does not present the engine's
probability as detection evidence.

## WhisperX with local models

For an English interview, choose a local CTranslate2 Whisper export with `tokenizer.json` and
a local English Wav2Vec2 model directory. Record each directory using the revision and license
from its source. Use the same record names when you transcribe:

```console
lingomux record-model models/whisper -o models.json --role speech-recognition --name large-v3 --revision WHISPER_COMMIT --license WHISPER_LICENSE
lingomux record-model models/wav2vec2-en -o models.json --role alignment --name wav2vec2-en --revision ALIGNMENT_COMMIT --license ALIGNMENT_LICENSE --append
lingomux transcribe-whisperx interview.mov -o interview.en.srt -l en --model large-v3 --model-path models/whisper --alignment-model wav2vec2-en --alignment-model-path models/wav2vec2-en --model-inventory models.json --device cpu --compute-type int8
```

If the checksum check fails, verify the directory and its source before recording a new inventory.
Use regular local files for these directories, not linked cache snapshots.

## Live provider matching

```powershell
$env:OPENSUBTITLES_API_KEY="YOUR_API_KEY"
lingomux search-subtitles "Example.Film.2026.mkv" -l fa --allow-network --json
```

The file path is fingerprinted before filename metadata is used. For a film or episode that is
not on disk, search by name:

```powershell
lingomux search-title "Example Show" -l fa --year 2026 --season 2 --episode 3 --allow-network
```

Use the returned `candidate_id` when the first rank is tied:

```powershell
lingomux fetch-subtitle "Example.Film.2026.mkv" -l fa -o "Example.Film.2026.fa.srt" --candidate-id file:501 --allow-network
```

The short acquisition path derives the sidecar name, checks the downloaded file, and refuses a
tied top score:

```powershell
lingomux acquire "Example.Film.2026.mkv" -l fa --allow-network
```

To apply coarse speech-activity alignment before publishing the sidecar:

```powershell
lingomux acquire "Example.Film.2026.mkv" -l fa --sync-audio --allow-network
```

Acquire a full series directory and keep its season folders:

```powershell
lingomux acquire-batch ".\Example Show" -l fa --allow-network
lingomux acquire-batch ".\Example Show" -l fa -o ".\Subtitles" --allow-network
```

The hidden JSON state file is updated after each episode. Rerunning the command validates prior
outputs and processes only missing work. Use `--no-recursive` for one directory or `--state` to
choose the state file. Ambiguous episode names stop only those items and make the command return
exit code 1.

When a provider ZIP contains several supported files, the error prints up to five member paths.
Retry with the matching language and release member:

```powershell
lingomux acquire "Example.Film.2026.mkv" -l fa --archive-member "release/Example.Film.2026.fa.srt" --allow-network
```

Only the selected member is published. The remaining archive entries stay inside the temporary
job directory and are removed when the command ends.

When a known Windows-1256 Persian release fails the UTF-8 check, pass its encoding explicitly.
The published SRT is UTF-8 and can go straight to `lint`, `mux`, or `burn`:

```powershell
lingomux acquire "Example.Film.2026.mkv" -l fa --source-encoding windows-1256 --allow-network
```

Use the same flag with `acquire-batch` only when the downloads use the same source encoding.

Read `search_attempt_count` in the `--json` output to see how many searches were needed.
Temporary search failures can be retried, but a failed download is not replayed automatically.
Batch discovery includes MXF, VOB, and transport streams. FFprobe still has to be able to read
the individual file.

`fetch-subtitle` does not treat a provider score as proof that the subtitle matches the cut. Check
the opening, a middle scene, and the ending before muxing.

## Bitmap subtitle OCR

List media tracks, find the absolute PGS or VobSub stream index, then run Tesseract:

```powershell
lingomux inspect disc-rip.mkv
lingomux record-model path/to/tessdata/fas.traineddata -o ocr-models.json --role ocr --name fas --revision TESSDATA_REVISION --license LICENSE_ID
lingomux ocr disc-rip.mkv -o disc-rip.fa.srt -l fa --stream 4 --ocr-language fas --model-inventory ocr-models.json --minimum-confidence 0.45
```

Use `--no-preprocess` when the source palette already produces clean high-resolution glyphs. Use
`--scale 3 --contrast 1.7` for a small DVD bitmap. Low-confidence images are counted as rejected,
not emitted as empty subtitle cues. The inventory record name must match the selected Tesseract
language code.

## Browser review

```powershell
lingomux review film.mp4 film.fa.srt -l fa
```

The desktop layout keeps video beside timed text:

![Desktop subtitle review](assets/review-ui.jpg)

At a narrow viewport, controls and cue fields stack. The example below shows filtered cues with the
editor in RTL layout:

![Mobile subtitle review](assets/review-ui-mobile.jpg)

The browser page never receives a filesystem path for media access. It requests a token-checked
media route with HTTP ranges, and the server maps that route to the selected local file.

If the browser cannot play an HEVC MKV, open the original file in VLC or mpv. Select a cue in
Review, copy its timestamp, and seek to that time in the player. You can still edit and save
the SRT in Review without creating a preview copy.
