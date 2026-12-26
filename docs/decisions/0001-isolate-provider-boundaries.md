# 0001: Isolate providers from media control

Status: Accepted

## Context

Subtitle search, translation, speech recognition, and OCR may depend on outside programs or
services. Their output can be malformed or hostile, and required fields may be missing. A provider
that controls paths, cue timing, stream maps, or process arguments could corrupt media or write
outside the requested destination.

## Decision

Provider adapters implement typed contracts and return data, identity, capabilities, and bounded
evidence. Application services retain control of cue IDs and timing, filesystem paths, FFmpeg
arguments, output promotion, and verification.

Provider output remains untrusted until its schema, requested IDs, size limits, and language rules
pass. Network access is disabled until the caller gives explicit consent. Credentials come from the
process environment and do not enter manifests, logs, or provider error text.

## Consequences

- New adapters belong behind the relevant provider contract and registry.
- Contract tests use local fakes and must not contact a live service.
- Provider metadata is reduced to typed provenance rather than storing an arbitrary response.
- A new media action belongs in an application service, not inside a provider adapter.

## Revisit when

Revisit this decision only if LingoMux defines a separate plugin process with an explicit permission
model and an equally strict media boundary.
