# Local Studio guide

I use Studio when I want the CLI's checks without remembering every option. It runs the same
commands as the terminal and keeps file access inside one selected directory.

<picture>
  <source media="(max-width: 700px)" srcset="assets/studio-mobile.png">
  <img src="assets/studio-home.png" alt="LingoMux Studio home screen with local tool status and common subtitle workflows">
</picture>

*Studio checks local tools first and labels workflows that need network access or a model download.*

## Start with a workspace

```powershell
lingomux ui --workspace "C:\Videos"
```

On macOS or Linux:

```console
lingomux ui --workspace ./videos
```

The terminal prints the loopback URL, resolved workspace, and stop instruction. Keep that terminal
open while Studio is running. Press Ctrl+C to stop the server and its active jobs.

Use `--port 9000` when a fixed local port is useful. Use `--no-open` on a remote terminal or when
you want to copy the URL into a browser yourself. Studio rejects non-loopback addresses.

## Open Studio from a phone

Run this on the computer that owns the media and local tools:

```powershell
lingomux mobile --ssh username@computer --workspace "C:\Videos"
```

The terminal prints an SSH port-forward command and the phone URL. Enter the forward in the phone's
SSH client, keep the tunnel connected, then open the printed URL in the phone browser. The phone is
only a controller. FFmpeg, Whisper, OCR, provider requests, and file writes still run on the
computer inside the selected workspace.

Use `--port 8090` when the computer port must be predictable. Use `--phone-port 9080` if the same
port is already occupied on the phone. Studio accepts only its computer port and the one declared
phone loopback port. It still rejects non-loopback Host and Origin values.

SSH setup and access control belong to the operating system and the user's network. Test the SSH
login before starting LingoMux. Do not post the phone URL or launch token. The full setup and the
current native-client boundary are in the [mobile guide](mobile.md).

## Read the home screen

The readiness count separates installed tools from missing optional tools. FFmpeg and ffprobe are
required for media operations. Other cards report the installed Whisper CLI, faster-whisper,
WhisperX, Tesseract, Ollama, mkvmerge, and the presence of an OpenSubtitles key.

Refresh runs the checks again. This is useful after installing a tool or setting a credential in
the terminal that started Studio. A changed environment variable still requires a Studio restart
because a running process cannot inherit later terminal changes.

Guided workflow cards show network and model-download notices before the form opens. A missing
local tool is shown on the card, and the Run button stays disabled for commands that require it.

## Build a command

Open **All tools**, select a command, then fill the required fields. Path controls accept only files
and directories under the workspace. **Browse** opens a server-backed directory picker, so the
browser never receives unrestricted filesystem access.

Basic fields contain required paths and the choices used most often. Advanced settings contain
model, timeout, formatting, verification, and output controls. Studio obtains defaults, numeric
bounds, choices, help text, and boolean pairs from the Typer command definitions.

Set the Media field before choosing an explicit stream. Studio reads the file with ffprobe and
turns stream indexes into named choices. A dubbed episode might show `#1 | Audio | EAC3 | fa | 6
ch | 5.1(side) | Persian dub` instead of a bare `1`. Video choices include their dimensions. Text
subtitle fields list only text tracks, while the OCR form lists only bitmap tracks such as PGS and
VobSub. Leaving an optional selector on **Use automatic selection** keeps the CLI's normal ranking
behavior.

<a href="assets/studio-command.png">
  <picture>
    <source media="(max-width: 700px)" srcset="assets/studio-command-mobile.png">
    <img src="assets/studio-command.png" alt="Auto Burn form with local paths and Persian selected">
  </picture>
</a>

The preview can target:

- PowerShell, including a call operator for quoted executable paths
- Command Prompt, including percent and delayed-expansion escaping
- POSIX shells, using shell-safe quoting

Copying a preview does not start a job. Running a job passes an argument vector directly to a child
process with `shell=False`.

Studio remembers changed form values in this browser when you switch commands or reload the page.
Drafts are scoped to the selected workspace, and the stored scope does not contain its filesystem
path. Credential fields, launch tokens, passwords, and URLs containing credentials are excluded.
Browser storage errors do not stop command building or job runs.

## Confirm actions that need attention

Studio asks for confirmation only when the selected values activate one of these actions:

| Action | Trigger |
| --- | --- |
| Network access | `allow_network` is enabled |
| Model download | `allow_model_download` is enabled |
| Replace a destination | `overwrite` is enabled |
| Edit a subtitle in place | The review command can save the selected SRT |
| Open another local page | The review command has browser opening enabled |

The server checks the acknowledgement again when it receives the job request. Skipping the browser
dialog and calling the endpoint directly does not bypass the check.

Provider keys are not entered into Studio. Set `OPENSUBTITLES_API_KEY` in the environment before
starting the app. The capability response exposes only whether the variable exists.

## Follow jobs and collect outputs

The Jobs view shows queued, running, stopping, completed, failed, and cancelled states. Standard
output and error text update while a command is running. Logs are bounded and terminal control
characters are removed before they reach the browser.

Cancel stops the full process group, including FFmpeg or transcription children. Closing Studio
also requests cancellation for running and queued jobs.

Created or changed outputs appear under **Created files**. Downloads require the current Studio
session. Before serving a file, the server checks that its filesystem identity, size, and modified
time still match the completed job. A deleted or replaced path is rejected.

The `run` workflow records its default MKV, SRT, and manifest outputs. The `speech` workflow also
records its default source transcript and translated SRT.

## Persian and RTL use

Choose **RTL** in the workspace header to move navigation and form flow to the right. Text inputs use automatic
direction, while command previews and logs retain terminal-friendly direction. Language fields
accept BCP 47 tags such as `fa`, `fa-IR`, `en`, and `zh-Hans`.

RTL layout does not approve translation quality. Review names, idioms, reading speed, line breaks,
punctuation, digits, and timing while watching the media.

## Current boundary

Studio covers every processing and inspection command, but some terminal reports are still plain
text. Provider search does not yet offer a visual candidate approval table. Subtitle style controls
do not yet render a live sample. These items remain in the contribution backlog rather than being
represented as finished behavior.
