# Mobile control

I want the phone to control a subtitle job without copying a film or a model to the phone. The
current mobile path keeps LingoMux, FFmpeg, Whisper, OCR, provider credentials, and output files on
the computer. A phone browser reaches Studio through an SSH local port forward.

## What is available now

On the computer, confirm that an SSH login from another device works. Then start Mobile Studio:

```powershell
lingomux mobile --ssh username@computer --workspace "C:\Videos"
```

The command chooses a free computer port unless `--port` is set. It prints output in this form:

```text
phone       http://127.0.0.1:8090/?token=...
tunnel      ssh -N -L 8090:127.0.0.1:8090 username@computer
workspace   C:\Videos
security    keep the tunnel and phone URL private
stop        press Ctrl+C
```

On a phone with a terminal, run the printed `ssh` command. In an SSH app with a port-forward form,
use these values:

| Field | Value |
| --- | --- |
| Connection | The computer named after `--ssh` |
| Local address | `127.0.0.1` |
| Local port | The first port after `-L` |
| Remote address | `127.0.0.1` |
| Remote port | The port after the second colon |

Keep the desktop command and phone tunnel open. Open the printed phone URL in the same phone. The
responsive Studio layout can browse the selected workspace, build commands, start jobs, follow
logs, cancel work, and download recorded outputs.

If the phone port is occupied, choose a separate one:

```powershell
lingomux mobile --ssh username@computer --workspace "C:\Videos" --port 8090 --phone-port 9080
```

The printed tunnel maps phone port `9080` to Studio port `8090`. Host and Origin checks allow only
those declared loopback ports.

## Review on a phone

The SRT review page is a separate loopback server today. Start it on a fixed computer port:

```powershell
lingomux review film.mp4 film.fa.srt -l fa --port 8091 --no-open
```

Create a second phone forward:

```console
ssh -N -L 8091:127.0.0.1:8091 username@computer
```

Open the token-bearing review URL printed by the desktop command. Video byte ranges travel through
the SSH connection, so seeking speed depends on the route between the phone and computer. A future
Studio review route should remove the need for this second forward.

## Security boundary

- Studio and Review bind to computer loopback by default.
- The `mobile` command does not expose a LAN listener.
- SSH provides transport encryption and computer authentication outside LingoMux.
- The launch URL grants a one-time Studio session. Treat it like a local credential.
- Provider keys remain in the computer process environment and are not sent to the browser.
- Workspace path checks apply to phone requests in the same way as desktop requests.

LingoMux does not configure the SSH server, firewall, account keys, or private network. Those must
be set by the computer owner. Avoid a public SSH password login. Prefer a user-controlled private
route and key-based SSH access.

## Why processing stays on the computer

Video files and speech models can be much larger than phone memory or storage budgets. FFmpeg
encoders, Tesseract data, GPU libraries, and local translation models also vary by desktop setup.
Keeping one worker avoids a second media engine with different codec and model behavior. It also
keeps private media out of an application upload path.

## Native client direction

A future companion app should remain a thin client over typed Studio services. It should not copy
the Python pipeline into Swift, Kotlin, or JavaScript. Before that client is treated as available,
the project needs:

- local QR pairing that never sends a token to a third-party service
- an expiring device session with narrower permissions than the launch token
- one Studio route for review media, cues, saves, and job artifacts
- reconnectable job events with bounded history
- browser smoke tests for phone viewport, touch controls, RTL, consent, and cancellation
- documented TLS or tunnel requirements for every non-loopback transport

These items are tracked in the contribution backlog. The current SSH path is usable now and keeps
the existing local trust boundary intact.
