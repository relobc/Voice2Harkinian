# Voice 2 Harkinian Studio

A dark-themed Windows desktop application for reviewing dialogue, designing character voices, and producing approved WAV clips. This package contains Python source and a double-click launcher.

## Open the Studio

1. Install **64-bit Python 3.12** from [python.org](https://www.python.org/downloads/windows/) with the Python launcher and Tcl/Tk components selected.
2. Extract this ZIP, then double-click **Launch Studio.cmd**. Database editing uses the Python standard library.
3. Click **Import SQLite** and select the text-bearing SQLite file produced by the Speaker Index package. See [Dialogue databases](../docs/dialogue-databases.md) for input requirements.

The application keeps its project, log, WAV versions, references, and backups under `%LOCALAPPDATA%\Voice 2 Harkinian Studio`. Use **Open project folder** to find them. Keep a copy of this folder to move or archive the project. The application opens your imported SQLite file read-only. Re-imports replace the source snapshot inside Studio and retain manual edits by message ID and offset. A full database snapshot is made before import or metadata edits. **Undo edit** reverses Studio metadata edits in order. Import snapshots are recoverable from the backups folder by closing Studio, backing up the existing project folder, and opening a copy of the snapshot as the project database. Backups refer to audio stored separately in the project folder.

## Review dialogue

Select a character or search by name, alias, message ID, dialogue, or location. **Needs review** shows unresolved material and **Shared IDs** highlights conflicting evidence, common actor groups, or multiple actor references. A shared playback key supports a single WAV under the tested player, so review the context before choosing its voice. **Context** shows neighboring pages of the same message and source links, conversation triggers, and actor candidates when present.

Use Ctrl-click or Shift-click to select pages, then **Bulk edit** to assign a character and set spoken status. Marking a page spoken with an assigned character records a manual review decision. Original dialogue is read-only. Edit **Voice text** and **Delivery notes**, then use **Save text**. **Merge / add alias** maps a label to a canonical character. Completion is the share of eligible spoken pages with a current approved clip.

Optional local speaker suggestions use Ollama at `127.0.0.1:11434`. Start Ollama separately and enter an installed model name in Settings. Only the selected page and its context are submitted when you press **Suggest speaker**. Review the suggestion before entering a label in Bulk edit.

## Set up Qwen

Run **Setup Qwen.cmd** to create the isolated `.venv` and install Qwen's runtime. For NVIDIA acceleration, use the [official PyTorch installation selector](https://pytorch.org/get-started/locally/) for Windows, pip, and an appropriate CUDA build. Run its install command in this same environment, using `.venv\Scripts\python.exe -m pip` in place of `pip`. A CPU-only torch build may need replacing. The setup script prints whether torch sees CUDA. Settings shows the GPU model and VRAM from `nvidia-smi`, and the device selector can require CUDA or use the CPU. The first audition and first clone may each download model weights.

Qwen VoiceDesign 1.7B is the natural-language audition backend. The Base 1.7B model uses an approved WAV and its exact transcript to retain voice identity. Studio unloads the previous model when switching between design and cloning. It uses PyTorch SDPA so FlashAttention does not need to be built for Windows. GPU memory use includes model weights, activations, framework allocations, and any display usage, so test a short audition to check fit on your GPU. CPU is available for experimentation and may be slow. Studio measures successful jobs for its queue ETA. This build has no real Qwen speed or VRAM benchmark. See [Qwen3-TTS official documentation](https://github.com/QwenLM/Qwen3-TTS/blob/main/README.md).

Base cloning relies on the reference for expressive character identity. Delivery notes are saved and surfaced for review. This backend has no separate emotion prompt or pitch control through the cited Base cloning API. The available rate setting resamples audio and shifts pitch along with pace. Changing the reference, rate, voice text, pronunciation dictionary, or delivery notes marks existing clips outdated. The backend interface in `audio.py` can be replaced by another local implementation with audition and generation methods.

## Run a small in-game pilot

1. On **Voice profiles**, name a profile, describe an original voice, and generate variations using the sample sentence or your own audition script. Play and compare them. Alternatively choose a local reference recording you have permission to use and enter its exact transcript.
2. Select the best audition, use it as the reference, approve and save the profile, then assign it to a character. Several characters can use one profile. **Export profile** saves the approved reference and portable JSON settings.
3. Search for `0x073D` and inspect the two existing playback keys at offsets 111 and 185. Assign the intended character and mark the pages spoken if you have resolved the shared Bomber assignment. Select the two pages and generate them. You can also generate a character or queue all eligible pages using approved profiles.
4. Preview versions in the Dialogue inspector and approve individual clips. The worker trims edge silence, targets consistent RMS with peak protection, and writes mono 24 kHz, 16-bit PCM WAV. Clips longer than 12 seconds are flagged for review. The flag is a duration heuristic independent of any known textbox timer.
5. In Settings, choose the tested player's `audio` folder. Use **Export approved WAVs** in Generation queue. Existing files are kept by default or may be replaced after backups are saved. The two pilot filenames are `073D_111.wav` and `073D_185.wav`. Other files follow the same convention. The separate Player in this repository indexes matching WAV filenames from its audio directory on startup.

Queue state is persistent. An interrupted running job is returned to waiting after restart. Pause lets the active model call finish. Cancel marks waiting jobs cancelled and discards the active result when the model returns. A failed item keeps its reason in the queue and log. Use Generate or Regenerate to retry. Previous versions remain in the project, and a generated replacement requires its own approval. A change from spoken to non-spoken prevents future export. To remove a previously exported file from the player's folder, remove it there yourself.

## Verification

Studio imported the actual 6,126-page SQLite database built from the supplied game archive. The 3,702 eligible pages, 140 speaker labels, and both pilot WAV keys were verified. Automated tests also cover schema import, source protection, edit preservation, undo, malformed filenames, pronunciation replacement, queue persistence, refusal to generate unresolved and non-spoken pages, regeneration, approval, export backups, and stale clip exclusion. Queue tests use a stand-in backend that writes synthetic PCM, so the tests do not measure voice quality.

Run `py -3.12 -m unittest -v test_studio` from this folder on Windows to include the Tk smoke test. Windows GUI launch, real Qwen inference, CUDA usage, optional Ollama suggestions, Windows audio preview, and in-game playback of Studio output still require a Windows verification pass.
