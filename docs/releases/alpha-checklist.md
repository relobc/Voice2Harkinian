# Final alpha checklist

- [x] Developer cross-build produced a Windows x64 GUI executable.
- [x] Project owner confirmed the standalone EXE works in-game on Windows.
- [x] Automated Player tests cover missing-page silence, page changes, pause and ZIP installation.
- [x] Automated Studio tests cover importing and approving a recording, retaining the earlier approved take until a replacement is approved, and exporting a selected partial pack.
- [ ] On a clean Windows PC, open the final extracted EXE without Python, Studio or AI models.
- [ ] Verify the EXE checksum from the download, game auto-detection, version, unsupported-build message, volume, Start and Stop.
- [ ] Test a ZIP pack and a WAV folder. Verify the count, then play a scene with both covered and uncovered pages. Check cutscene timing and game exit or restart.
- [ ] In the updated Studio GUI, import a contributor WAV, preview and approve it, then export the intro pack ZIP and install it in Player.
- [ ] Play through the demo with the exact WAV pack intended for distribution. Confirm credits and the pack's distribution terms.
- [ ] Check that the repository still has the custom README and banner. Keep game files, databases, models and voice recordings out of the source commit.
- [ ] Preview the release notes and binary download in a GitHub draft before publishing.
