# 0003: Limit manifest data

Status: Accepted

## Context

Job records are useful for recovery and verification, but subtitles and provider traffic can
contain private dialogue, names, local paths, or credentials. A manifest may be shared more widely
than its media, so recording every input would create an avoidable disclosure risk.

## Decision

Portable manifests record typed stage results, artifact identity, tool state, model identity,
counts, hashes, and bounded evidence. They exclude subtitle text, glossary contents, provider
request bodies, endpoint URLs, and credentials. Version 4 stage resources cannot carry filesystem
locations.

Artifact paths follow the selected path privacy mode. Callers must choose relative or salted paths
before sharing a record that should not expose absolute locations. Local checkpoints may contain
working paths because they are recovery state, not portable provenance.

Published schemas are immutable contracts. A field addition, removal, rename, or type change needs
a new schema version and an explicit migration path.

## Consequences

- Evidence uses declared codes and bounded scalar values instead of free-form provider payloads.
- Secrets and dialogue must never be added to a schema for debugging convenience.
- Sharing guidance must state that the default absolute path mode can reveal local directories.
- Checkpoint files stay local and are removed after successful publication.

## Revisit when

Revisit this decision when a required audit fact cannot be represented without sensitive content.
Any replacement must define redaction, retention, and migration behavior first.
