# Contributing

Keep changes focused and explain which workflow they affect. Include steps to reproduce a bug, Python and OS versions, the local 2Ship executable fingerprint if relevant, and sanitized error output. A small synthetic example is preferred.

- Run Studio checks with `py -3.12 -m unittest discover -s studio -v`. Queue tests use synthetic audio and do not download models.
- Check the Windows Player against the supported build with a local pack. Document observed playback, transitions and missing-page behavior.
- For model changes, distinguish tests with a stand-in backend from tests of real inference.
- Submit source and synthetic fixtures. Keep ROMs, binaries, transcripts, dialogue databases, recordings, renders, model files, credentials and private logs outside the repository.
- Voice pack authors can follow the [pack guide](docs/voice-packs.md). Keep source changes and pack distribution independent.

This snapshot is for private review. See [release review](docs/release-review.md) for the pending source-license decision.
