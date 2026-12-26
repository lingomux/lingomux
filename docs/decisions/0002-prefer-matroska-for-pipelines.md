# 0002: Prefer Matroska for pipeline output

Status: Accepted

## Context

The pipeline needs to retain existing audio, video, subtitle, chapter, and attachment data while
adding a selectable subtitle track. MP4-family containers support a narrower subtitle set and can
require conversion that loses presentation details.

## Decision

Automated soft-subtitle pipelines target Matroska. Original audio and video use stream copy, and the
new subtitle is stored in a compatible text codec. Output verification compares the source stream
inventory with the result before the temporary file replaces the destination.

Standalone muxing may target MKV, MP4, M4V, or MOV when the requested streams and subtitle format
are compatible. MP4-family output converts supported text to `mov_text` and rejects conversions
that would discard requested ASS or SSA presentation. Hard-sub encoding remains a separate output
contract because it creates new video pixels.

## Consequences

- Pipeline examples and default output names use `.mkv`.
- Container-specific conversion must be explicit and tested with generated media.
- Adding a container requires a stream mapping policy and post-write verification.
- A hard-sub result is a viewing copy, not a replacement for the selectable-track artifact.

## Revisit when

Revisit this decision if another container can preserve the required stream inventory and subtitle
semantics across the supported FFmpeg platforms.
