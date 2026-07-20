# Command examples

This page collects automation-oriented examples. Paths and stream indexes are examples, not defaults. Multiline commands use POSIX `\` continuation. In PowerShell, place the same arguments on one line.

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

- `already_present` tells a caller that no new target track should be added. Existing-track validation is planned.
- `source_kind` identifies an embedded text source or a missing speech-recognition stage.
- `source_stream_index` can be passed to `extract`.
- `ready_to_run` is false when a required stage is not implemented or a source subtitle such as MP4 `mov_text` cannot be copied into Matroska.
- each step reports `network` and `encodes_media` separately.

When language metadata is missing or wrong, inspect the file and choose an absolute stream index:

```console
uv run lingomux plan film.mkv --from en --to fa --source-track 2
uv run lingomux run film.mkv --from en --to fa --source-track 2 --title Persian --model MODEL_NAME --allow-network --output film.fa.mkv
```

The second command is also a copy-ready PowerShell form because it is on one line.

## Full embedded text run

```console
uv run lingomux run film.mkv \
  --from en \
  --to fa \
  --title Persian \
  --model MODEL_NAME \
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
  --allow-network \
  --no-hash-artifacts \
  --no-hash-media \
  --decode-seconds 1 \
  --output film.fa.mkv
```

This reduces verification work. It should not be used as the release check for an important output.

The JSON result includes separate `translation_quality` and `lint` reports. Translation integrity covers source-to-target facts such as cue identity, timing, numbers, and glossary values. Subtitle lint covers the target file's timing, layout, and language profile.

## Strict subtitle lint in scripts

```console
uv run lingomux lint film.fa.srt --language fa --strict --json
```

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
