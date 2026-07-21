# Troubleshooting

Start with these two read-only commands:

```console
uv run lingomux doctor
uv run lingomux inspect film.mkv
```

The first checks local executables. The second shows absolute stream indexes, codecs, language tags, titles, and flags.

| Message or symptom | Likely cause | Next action |
| --- | --- | --- |
| `ffmpeg` or `ffprobe` is not found | The executable is missing from `PATH` | Install FFmpeg, open a new terminal, then rerun `doctor` |
| `translation requires --allow-network` | Provider calls are opt-in | Review the Ollama endpoint, then add `--allow-network` |
| `Cannot reach Ollama` | Ollama is stopped or the base URL is wrong | Run `ollama list`, start Ollama, and check `--base-url` |
| `Ollama request timed out` | The model did not answer within `--timeout` | Test the model in Ollama, reduce batch size, or raise `--timeout` |
| `Subtitle contains no cues` | The SRT is empty or extraction produced no text | Inspect the source track and choose another text stream |
| `Source stream ... is ... not a subtitle` | `--source-track` points to audio or video | Use the absolute subtitle index from `inspect` |
| `requires OCR` | The selected track is bitmap-based | Run `ocr` with Tesseract or choose a text track |
| `faster-whisper was not found` | The package is installed in another Python environment or is absent | Pass `--python-executable` for that environment or install the optional package |
| `WhisperX was not found` | The selected Python environment does not contain WhisperX | Use a separate supported Python environment and pass `--python-executable` |
| `Tesseract was not found` | The OCR executable is absent from `PATH` | Install Tesseract or pass `--tesseract` |
| `Tesseract language data is not installed` | The requested trained data is missing | Install the named language data, such as `fas`, then rerun `ocr` |
| `OPENSUBTITLES_API_KEY` is required | No provider credential is in the environment | Create your own API key and set the documented environment variable |
| `Best subtitle match is tied` | Two candidates have the same top score | Inspect `search-subtitles`, then pass `--candidate-id` to `fetch-subtitle` |
| `Subtitle archive contains multiple files` | The provider packaged several languages or releases | Retry `acquire` with one listed `--archive-member` path |
| `Audio alignment score is too weak` | Speech activity does not support one clear offset | Do not lower the threshold blindly; inspect the edition or use a timed reference |
| `Convert stream ... (mov_text)` | An MP4 subtitle cannot be stream-copied into the current Matroska path | Extract the track for review and wait for the conversion adapter |
| `already exists` | An output path exists and overwrite was not requested | Review the file, then choose a new path or add `--overwrite` |
| `cannot replace an input file` | An output equals media, subtitle, or glossary input | Choose a different output path |
| `blocking lint errors` | Timing, unsafe Unicode, empty text, or target script checks failed | Run `lint --json` on the sidecar and inspect each error code |
| `Translation integrity failed` | IDs, timing, numbers, markup, or glossary terms changed | Review the named cue and retry translation after correcting provider settings |
| `Only ... text anchors matched` | Sync evidence is weak or repeated dialogue was excluded | Use a matching edition or a reference with more unique dialogue |
| `A source subtitle is already default` | Adding another default would leave two defaults | Omit `--default`; changing an original track is not supported |
| `Pipeline verification failed` | Stream inventory, metadata, round-trip text, hash, or decode checks failed | Keep the source and staged sidecar, then run the stage commands to isolate the failing check |

## Diagnose Studio

| Message or symptom | Likely cause | Next action |
| --- | --- | --- |
| `The Studio launch token is missing` | The one-time URL was removed or opened after its first use in another browser profile | Stop Studio and run `lingomux ui` again |
| `Session unavailable` | The server stopped, the cookie expired with the process, or the local port changed | Check the original terminal and start a new Studio session |
| Run is disabled | A required executable, Python package, or credential is missing | Read the command readiness message, install the named item, then press Refresh |
| A newly installed tool still appears missing | Studio was started from a terminal with an older `PATH` | Stop Studio, open a new terminal, and start it again |
| `Path is outside the studio workspace` | A typed path resolves above the selected directory or through an external link | Move the file under the workspace or restart Studio with a different workspace |
| `Artifact changed after the job finished` | The output was replaced or modified after Studio recorded it | Inspect the current file directly and rerun the command if a fresh tracked output is needed |
| A job remains in `stopping` briefly | The child process is using its cancellation grace period | Wait for `cancelled`; Studio forces the process group to stop after the grace period |
| The browser did not open | Browser opening was disabled or the operating system did not handle the request | Copy the loopback URL printed by `lingomux ui --no-open` |
| The selected port is unavailable | Another local process owns that port | Omit `--port` to choose a free port or select another port |
| The phone URL returns `Host is not allowed` | The phone forward uses a local port that was not declared | Restart `mobile` with that value in `--phone-port` and use the newly printed URL |
| The phone URL does not connect | The SSH forward is stopped, mapped to the wrong computer port, or cannot reach the computer | Compare all three ports with the printed tunnel, reconnect SSH, then reload the URL |
| The phone session is unavailable after restart | Studio sessions end with the desktop process | Stop the old tunnel, run `lingomux mobile` again, and use the new phone URL |

Studio logs are bounded. If a tool emits more text than the local limit, the job card marks the
output as shortened. Reproduce the exact previewed command in a terminal when the omitted part is
needed for diagnosis.

## Check Ollama before translation

List installed models:

```console
ollama list
```

Use an exact model name from that output in place of `MODEL_NAME`. The default endpoint is `http://127.0.0.1:11434`. Base URLs containing credentials, query strings, or fragments are rejected.

For a smaller request while diagnosing model behavior:

```console
uv run lingomux translate film.en.srt --from en --to fa --model MODEL_NAME --batch-size 4 --context-cues 1 --timeout 180 --allow-network --output film.fa.srt
```

## Inspect a failed translation

Run the quality check without `--strict` first:

```console
uv run lingomux lint film.fa.srt --language fa --json
```

Errors block muxing. Warnings identify cues that need review, but do not prove that a translation is correct. Watch the video with the source and target side by side before publication.

## Recover from an interrupted run

`run` stages media, sidecar, and manifest files before it replaces final outputs. A failure before artifact promotion leaves existing outputs unchanged. Hidden temporary files matching `*.lingomux.tmp.*` can be removed after confirming that no LingoMux process is running.

Do not delete a `*.lingomux.backup.*` file without checking its neighboring final file. A backup means artifact recovery did not finish and may contain the prior output.
