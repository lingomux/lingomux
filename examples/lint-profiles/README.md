# Subtitle lint profile fixtures

I wrote these short subtitle samples to show what each named lint profile accepts and rejects. The
dialogue is original and is not taken from a film, series, or provider download. The files are
covered by the repository's Apache 2.0 license.

`manifest.json` records the language, profile, and expected issue codes for every sample. Tests load
the same SRT files that a user can pass to `lingomux lint`, so the examples cannot drift away from
the implemented checks.

Run one passing example:

```console
lingomux lint examples/lint-profiles/general/pass.en.srt -l en --profile general --strict
```

Run one intentionally failing example:

```console
lingomux lint examples/lint-profiles/broadcast/fail.fa.srt -l fa --profile broadcast --strict
```

The second command exits with code 2 because strict mode treats the listed warnings as a failed
quality gate.
