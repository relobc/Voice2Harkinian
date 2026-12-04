# Custom voice packs

A pack is a folder of PCM WAV files named `MMMM_offset.wav`, with a four-digit hexadecimal message ID, no `0x` prefix and a decimal page offset. Use the filename shown by Studio or the Player's console. For example, message `0x073D` at offset `111` maps to `073D_111.wav`. A page offset is a value reported by the game, independent of page number.

- Use mono, signed 16-bit PCM at 24 kHz for compatibility with Studio's default exports. Studio also validates 44.1 and 48 kHz PCM.
- Make one file per playback key. When different speakers share a key, the Player can play only one WAV for it.
- In Studio, approve the specific dialogue takes and export to a new folder. For manual recordings, name a copy of each WAV for the corresponding key. Manually installed files are visible to Player regardless of Studio's approval count.
- Test a small pack, including cutscene transitions. Publish pack coverage by game build, localization and dialogue scope if you distribute one.
- Keep a pack separate from the application repository. Include credits and distribution terms for the material you have permission to share.

Install by copying the WAVs into the Player's `audio` folder or by launching Player with `--audio-dir` pointing at the pack. Back up any existing files before installing a pack with overlapping keys.
