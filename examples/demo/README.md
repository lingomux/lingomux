# Generated demo

This demo creates a six-second Matroska file from FFmpeg test sources and embeds the repository's English SRT. It does not download media or include copyrighted footage.

From the repository root:

```console
uv run python examples/demo/build_demo.py
uv run lingomux inspect examples/demo/generated/source.mkv
uv run lingomux mux examples/demo/generated/source.mkv examples/demo/sample.fa.srt --language fa --title Persian --output examples/demo/generated/output.fa.mkv
uv run lingomux verify examples/demo/generated/source.mkv examples/demo/generated/output.fa.mkv --language fa --title Persian --subtitle examples/demo/sample.fa.srt --hash-media --decode-seconds 6
```

Every command is on one line and works in PowerShell and POSIX shells. Compare `expected-streams.json` with the stream kinds and metadata from `inspect`. Absolute paths, sizes, bit rates, and codec details vary by FFmpeg build.

The integration suite runs the same mux and verify steps and compares both files with
`expected-streams.json`. Run just this example's tests with `uv run pytest tests/integration/test_demo.py`.

`sample.fa.srt` is demonstration text, not a translation benchmark or publication approval. `glossary.json` shows the input format used by `translate` and `run`.
