# 0004: Pin model identity and license

Status: Accepted

## Context

Two model files with the same display name can produce different results. Model weights also use
licenses that may differ from the Apache-2.0 application license. Recording only a model name is not
enough to reproduce a job or judge whether a model can be redistributed or used commercially.

## Decision

Every model selected for a recorded automated job has a role, provider, name, immutable revision,
SHA-256 checksum, and license identifier. Mutable revision labels and missing-value placeholders
are rejected. Directory models use a stable bundle hash over their files.

Model weights are not stored in this repository or packaged with the application. Model downloads
are disabled by default and require an explicit caller option. Adding an adapter does not make its
model a default until its source, checksum meaning, revision scheme, and license handling are
documented.

## Consequences

- Code licenses and model licenses are reviewed separately.
- Tests use fakes or caller-installed models rather than downloading weights.
- A model inventory can be checked before a long job starts.
- A job cannot claim reproducible model provenance when required identity fields are missing.

## Revisit when

Revisit this decision if a provider cannot expose immutable model identity. A new decision must
define the weaker guarantee in the manifest rather than inventing a revision or checksum.
