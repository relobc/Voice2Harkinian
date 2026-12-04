# Automatic dialogue completion tracker

From the repository root, run:

```powershell
py -3.12 .\tools\dialogue_progress.py
py -3.12 .\tools\dialogue_progress.py --database "D:\My Studio Project\studio.sqlite" --pack ".\player\audio" --json
```

The first command reads Studio's default local project. The second specifies a project and checks a pack. Omit `--json` for human-readable output. Results are recalculated on each run and written to stdout. The tracker opens the database read-only and leaves audio untouched.

Approval completion is the number of eligible pages with a current approved, valid WAV divided by all eligible pages. The report separately counts waiting approvals, outdated clips, missing clips, unresolved review pages and non-spoken pages. The optional pack metric counts valid files with matching keys. A valid WAV in a pack only shows file coverage. It takes in-game testing to confirm playback and human review to confirm the content.
