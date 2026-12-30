# Command status

This table records the current public alpha commands and the local tools or consent they require.

| Capability | Command | Status |
| --- | --- | --- |
| Check required tools | `doctor` | Available |
| Record a local model identity | `record-model` | Available |
| Inspect streams and chapters | `inspect` | Available |
| Validate an embedded text track | `validate` | Available |
| Choose a language and track subtype | `plan` | Available |
| Extract embedded text | `extract` | Available |
| Create SRT from local audio | `transcribe` | Available through installed Whisper |
| Create word-timed SRT with faster-whisper | `transcribe-fast` | Available through an installed Python package |
| Create aligned SRT with WhisperX | `transcribe-whisperx` | Available through an installed Python package |
| Fit timing to an SRT reference | `sync` | Available |
| Fit coarse timing to speech activity | `sync-audio` | Available |
| Translate with nearby cue context | `translate` | Available through Ollama or offline Argos packages |
| Check subtitle quality | `lint` | Available, including Persian rules |
| Set font and layout preferences | `style` | Available through ASS |
| Burn subtitles into video | `burn` | Available with checked H.264 or H.265 encoding |
| Find, build, and burn a target subtitle automatically | `auto-burn` | Available through retrieval, offline translation, or optional Whisper |
| Add a selectable media track | `mux` | Available for MKV, MP4, M4V, and MOV |
| Verify a finished container | `verify` | Available |
| Verify a job manifest and artifacts | `verify-manifest` | Available |
| Upgrade a version 3 manifest | `migrate-manifest` | Available |
| Run the embedded text path | `run` | Available |
| Run audio through translation in one command | `speech` | Available through installed Whisper |
| Inspect provider terms and policies | `subtitle-providers` | Available without network access |
| Search OpenSubtitles by local file | `search-subtitles` | Available with an API key and network consent |
| Search OpenSubtitles by film or episode name | `search-title` | Available with an API key and network consent |
| Download a ranked match by file or name | `fetch-subtitle`, `fetch-title` | Available with an API key and network consent |
| Find, validate, and optionally sync a subtitle | `acquire` | Available with an API key and network consent |
| Acquire subtitles for a film or series directory | `acquire-batch` | Available with an API key and network consent |
| Convert a bitmap track with Tesseract | `ocr` | Available with Tesseract language data |
| Review SRT beside local video | `review` | Available on a token-guarded loopback server |
| Run guided workflows in a local app | `ui` | Available for processing and inspection commands |
| Control Studio from a phone | `mobile` | Available through an SSH port forward |

Run `lingomux COMMAND --help` for the exact options installed with the current release. Studio
builds forms for all processing and inspection commands from the same definitions, so the browser
and terminal expose the same arguments.
