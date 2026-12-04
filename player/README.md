# Voice 2 Harkinian Player

On Windows with 64-bit Python 3.10+, launch your compatible 2Ship game and then run from the repository root:

```powershell
py -3 .\player\voice_2harkinian_audio.py
```

The default pack folder is `audio` beside the script. For a different folder, pass `--audio-dir "D:\My Voice Pack"`. Use `--pid` to select a specific game process. The Player discovers files at startup and logs the dialogue message and page offset. A file named `073D_111.wav` is used for message `0x073D`, offset `111`. Restart Player after adding files. Stop it with Ctrl+C.

## Supported executable

This implementation uses offsets for a single tested 64-bit Windows 2Ship 5.0.1 executable:

```text
SHA-256  00823187b4516617a020ac762971203ce038750d6c3cecf67fd479679b555fa9
```

You can compare your local build with `Get-FileHash .\2ship.exe -Algorithm SHA256` in PowerShell. A mismatch requires a compatibility update for that build. Player monitors the running game and plays local audio. Studio is optional for playback.

If audio is missing, check the startup folder and WAV count, then compare the console's `text_id` and `page_offset` to filenames in the pack. Make sure Windows is showing file extensions.
