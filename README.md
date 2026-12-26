<img src="logo.png" width="96" alt="Jarvis logo">

# Jarvis

A voice assistant for Windows that opens apps, plays music and works on your screen for you.
It runs on the [Freefall](https://github.com/walidboulanouar/freefall) engine.

> [!WARNING]
> Jarvis controls your mouse and keyboard. With a cloud model it also sends pictures of your whole screen to that service.
> Close anything private first, and keep the **Ask first** mode on. This is a hobby project and it makes mistakes.

## What it does

- Say "Jarvis" to start a call, then just talk. "Hold" pauses it, "end call" ends it.
- Does simple things at once: open apps, play a song, pause, set the volume.
- Splits bigger tasks into steps and checks each one before the next.
- Learns your voice in about two minutes and ignores most other people. This is a filter, not a lock.
- Speech recognition and Jarvis's voice run on your PC.

## Install

You need Windows 11, about 3 GB of free space and a microphone.

1. Install [uv](https://docs.astral.sh/uv/), then open a new PowerShell window:

   ```powershell
   winget install --id astral-sh.uv
   ```

2. On this page choose **Code > Download ZIP** and extract it to a folder you will keep.
3. Read `install.ps1`, so you know what it does. Then open PowerShell in that folder and run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   It downloads about 1.1 GB of voice models and checks each file's fingerprint.
4. Open **Jarvis** from the desktop.

## Set it up

1. **Settings > Model:** choose a service. Google Gemini, OpenAI, Anthropic and OpenRouter need your own API key, which is
   kept in Windows Credential Manager. A ChatGPT plan works through a signed-in Codex CLI.
2. **Settings > Train my voice:** read 15 short lines.
3. Turn on **Listen for "Jarvis"** and say "Jarvis, open Notepad".

## Modes

| Mode | What it does |
|---|---|
| Preview | Plans, touches nothing |
| Ask first | Asks before risky steps (recommended) |
| Never ask | Sends and deletes without asking, even when it misheard you. Passwords and payments still ask |

Press Esc twice, or say "stop", to stop a task.

## Privacy

- Your voice is turned into text on your PC, and recordings are not kept.
- The text of your requests and pictures of your screen go to the AI service you choose.
- "Play ..." looks the song up on YouTube.
- `voice-profile.json`, `settings.json` and `runs/` (logs of your tasks) stay in this folder. Do not share them.

## Problems

- **Smart App Control blocks something:** Jarvis starts through Python, which normally works with it on. Please do not turn
  it off for Jarvis.
- **It mishears you:** train your voice again, somewhere quiet.
- **"Usage limit reached":** wait a little, or choose another model.

## Licence

MIT, see [LICENSE](LICENSE). Freefall, Kokoro, Parakeet, Whisper and WeSpeaker are separate projects with their own licences.
"Jarvis" is a nickname here; this project has nothing to do with Marvel or Disney.
