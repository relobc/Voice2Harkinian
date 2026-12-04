"""Local voice backend, versioned generation queue, and WAV export."""

import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import wave

from project import Project, expected_filename

DESIGN = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
BASE = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
SMALL_BASE = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
MAX_DURATION = 12


def hardware():
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,memory.free", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=5, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "\n".join(f"{gpu} · GPU {usage}% · VRAM {used} / {total} MiB ({free} MiB free)"
                         for gpu, usage, used, total, free in
                         (line.split(", ") for line in result.stdout.strip().splitlines()))
    except (OSError, subprocess.SubprocessError):
        return "NVIDIA GPU information unavailable from nvidia-smi."


def pronounced(text, dictionary):
    entries = {}
    for line in dictionary.splitlines():
        if not line.strip():
            continue
        key, separator, value = line.partition("=")
        if not separator or not key.strip() or not value.strip():
            raise ValueError("Pronunciations must use one name=replacement per line.")
        entries[key.strip().casefold()] = value.strip()
    if not entries:
        return text
    keys = sorted(entries, key=len, reverse=True)
    pattern = r"(?<!\w)(?:" + "|".join(re.escape(key) for key in keys) + r")(?!\w)"
    return re.sub(pattern, lambda match: entries[match[0].casefold()], text, flags=re.I)


def validate(path):
    with wave.open(str(path), "rb") as stream:
        rate, frames = stream.getframerate(), stream.getnframes()
        if (stream.getnchannels() != 1 or stream.getsampwidth() != 2 or rate not in (24000, 44100, 48000)
                or frames <= 0 or len(stream.readframes(frames)) != frames * 2):
            raise ValueError("Expected a complete mono 16-bit PCM WAV at 24, 44.1 or 48 kHz.")
    return frames / rate


def version_path(project, relative):
    path = (project.folder / relative).resolve()
    if not path.is_relative_to((project.folder / "clips").resolve()):
        raise ValueError("Clip path is outside the Studio clips folder.")
    return path


class QwenBackend:
    """The queue consumes this interface and can accept another local backend."""

    def __init__(self):
        self.model = None
        self.model_key = None
        self.prompt = None
        self.prompt_key = None

    def load(self, model_id, device):
        try:
            import torch
            from qwen_tts import Qwen3TTSModel
        except ImportError as error:
            raise RuntimeError("Qwen dependencies are missing. Run Setup Qwen.cmd first.") from error
        cuda = torch.cuda.is_available()
        if device == "cuda" and not cuda:
            raise RuntimeError("PyTorch does not see CUDA. Install a CUDA-enabled PyTorch build and check your driver.")
        cuda = cuda and device != "cpu"
        key = (model_id, cuda)
        if self.model_key != key:
            self.model = self.prompt = self.model_key = self.prompt_key = None
            if cuda:
                torch.cuda.empty_cache()
            dtype = torch.bfloat16 if cuda and torch.cuda.is_bf16_supported() else (
                torch.float16 if cuda else torch.float32)
            self.model = Qwen3TTSModel.from_pretrained(
                model_id, device_map="cuda:0" if cuda else "cpu", dtype=dtype, attn_implementation="sdpa")
            self.model_key = key
        return self.model

    def design(self, text, description, device, destination):
        model = self.load(DESIGN, device)
        waves, rate = model.generate_voice_design(text=text, language="English", instruct=description)
        return self.write(waves[0], rate, destination, 1.0)

    def reference_only(self, text, reference, device, model_id, destination, *, seed=None, speed=1.0, ghost_mix=0):
        from character_assets import wav_duration

        if model_id not in (BASE, SMALL_BASE):
            raise ValueError("Choose a supported Qwen Base model.")
        wav_duration(reference)
        model = self.load(model_id, device)
        options = dict(text=text, language="English", ref_audio=str(reference), x_vector_only_mode=True)
        if seed is None:
            waves, rate = model.generate_voice_clone(**options)
        else:
            import torch

            devices = [0] if self.model_key and self.model_key[1] else []
            with torch.random.fork_rng(devices=devices):
                torch.random.default_generator.manual_seed(seed)
                if devices:
                    with torch.cuda.device(devices[0]):
                        torch.cuda.manual_seed(seed)
                waves, rate = model.generate_voice_clone(**options)
        return self.write(waves[0], rate, destination, speed, ghost_mix)

    def generate(self, payload, destination):
        config = payload["config"]
        reference = Path(config["reference"])
        if hashlib.sha256(reference.read_bytes()).hexdigest() != payload["reference_sha256"]:
            raise ValueError("The reference WAV changed after this page was queued. Queue the page again.")
        model_id = config.get("model", BASE)
        if model_id not in (BASE, SMALL_BASE):
            raise ValueError("Unsupported Qwen Base model.")
        text = pronounced(payload["text"], payload["dictionary"])
        if config.get("x_vector_only_mode") is True:
            return self.reference_only(text, reference, payload["backend"], model_id, destination,
                                       seed=config.get("reference_seed"), speed=float(config.get("speed", 1.0)),
                                       ghost_mix=float(config.get("ghost_mix", 0)))
        model = self.load(model_id, payload["backend"])
        transcript = config["transcript"]
        key = (payload["reference_sha256"], transcript)
        if self.prompt_key != key:
            self.prompt = model.create_voice_clone_prompt(
                ref_audio=str(reference), ref_text=transcript, x_vector_only_mode=False)
            self.prompt_key = key
        # Base voice cloning has no documented independent emotion/pitch control.
        waves, rate = model.generate_voice_clone(
            text=text, language="English", voice_clone_prompt=self.prompt)
        return self.write(waves[0], rate, destination, float(config.get("speed", 1.0)),
                          float(config.get("ghost_mix", 0)))

    @staticmethod
    def write(samples, rate, destination, speed, ghost_mix=0):
        import numpy as np
        signal = np.asarray(samples, dtype=np.float32).reshape(-1)
        if not signal.size or not np.isfinite(signal).all():
            raise ValueError("The model returned empty or invalid audio.")
        peak = float(np.max(np.abs(signal)))
        active = np.flatnonzero(np.abs(signal) > max(0.003, peak * 0.025))
        if not len(active):
            raise ValueError("The model returned silence.")
        pad = int(rate * 0.08)
        signal = signal[max(0, active[0] - pad):active[-1] + pad + 1]
        if not 0 <= ghost_mix <= .2:
            raise ValueError("Ghost mix must be between 0 and 0.2.")
        if ghost_mix:
            dry = signal
            taps = ((int(rate * .037), ghost_mix), (int(rate * .071), ghost_mix * .35))
            signal = np.pad(dry, (0, taps[-1][0]))
            for delay, gain in taps:
                signal[delay:delay + len(dry)] += dry * gain
        rms = float(np.sqrt(np.mean(np.square(signal))))
        gain = min(0.1 / rms, 0.89 / float(np.max(np.abs(signal))), 8.0)
        step = rate * speed / 24000
        if step != 1:
            signal = np.interp(np.arange(0, len(signal), step), np.arange(len(signal)), signal)
        pcm = np.rint(signal * gain * 32767).astype("<i2")
        with wave.open(str(destination), "wb") as stream:
            stream.setparams((1, 2, 24000, 0, "NONE", ""))
            stream.writeframes(pcm.tobytes())
        return validate(destination)


class Worker:
    def __init__(self, folder, backend=None):
        self.folder = Path(folder)
        self.backend = backend or QwenBackend()
        self.stop = threading.Event()
        self.preview_lock = threading.Lock()
        self.preview_request = None
        self.preview_busy = False
        self.active_since = None
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def audition(self, text, description, device, callback, *, comparison=False, reference=None, model_id=BASE, seed=None):
        with self.preview_lock:
            if self.preview_busy:
                raise ValueError("A voice variation is already running.")
            self.preview_busy = True
            self.preview_request = (text, description, device, callback, comparison, reference, model_id, seed)

    def run(self):
        project = Project(self.folder)
        try:
            cache = project.setting("model_cache")
            if cache:
                os.environ["HF_HUB_CACHE"] = cache
            self.loop(project)
        except Exception:
            logging.exception("Generation worker stopped")
        finally:
            project.db.close()

    def loop(self, project):
        db = project.db
        with db:
            db.execute("UPDATE jobs SET state='queued' WHERE state='running'")
        while not self.stop.is_set():
            with self.preview_lock:
                request, self.preview_request = self.preview_request, None
            if request:
                text, description, device, callback, comparison, reference, model_id, seed = request
                folder = self.folder / ("comparison-auditions" if comparison else "auditions")
                folder.mkdir(exist_ok=True)
                path = folder / f"{uuid.uuid4().hex}.wav"
                try:
                    if reference is None:
                        self.backend.design(text, description, device, path)
                    else:
                        self.backend.reference_only(text, reference, device, model_id, path, seed=seed)
                    validate(path)
                    callback(path, "")
                except Exception as error:
                    path.unlink(missing_ok=True)
                    logging.exception("Voice audition failed")
                    callback(None, str(error))
                finally:
                    with self.preview_lock:
                        self.preview_busy = False
                continue
            if project.setting("paused") == "1":
                self.stop.wait(0.35)
                continue
            job = db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY priority DESC,id LIMIT 1").fetchone()
            if not job:
                self.stop.wait(0.35)
                continue
            with db:
                claimed = db.execute("UPDATE jobs SET state='running' WHERE id=? AND state='queued' AND NOT EXISTS "
                                     "(SELECT 1 FROM settings WHERE key='paused' AND value='1')",
                                     (job["id"],)).rowcount
            if claimed:
                self.active_since = time.monotonic()
                try:
                    if job["kind"] == "audition":
                        self.process_audition(project, job)
                    else:
                        self.process(project, job)
                finally:
                    self.active_since = None

    def process_audition(self, project, job):
        from production import audio_flags

        started = time.monotonic()
        folder = self.folder / "auditions"
        folder.mkdir(exist_ok=True)
        path = folder / f"{uuid.uuid4().hex}.wav"
        temporary = path.with_suffix(".tmp")
        payload = json.loads(job["payload"])
        try:
            self.backend.design(payload["text"], payload["description"], payload["device"], temporary)
            _, flags = audio_flags(temporary, payload["text"], reference=True)
            with project.db:
                updated = project.db.execute("""UPDATE jobs SET state='generated',result=?,flags=?,runtime=?
                    WHERE id=? AND state='running'""",
                    (path.relative_to(self.folder).as_posix(), flags, time.monotonic()-started, job["id"]))
                if updated.rowcount:
                    temporary.replace(path)
        except Exception as error:
            path.unlink(missing_ok=True)
            logging.exception("Audition failed for %s", job["character"])
            with project.db:
                project.db.execute("UPDATE jobs SET state='failed',error=? WHERE id=? AND state='running'",
                                   (str(error), job["id"]))
        finally:
            temporary.unlink(missing_ok=True)

    def process(self, project, job):
        db = project.db
        key = (job["message_id"], job["page_offset"])
        started = time.monotonic()
        folder = self.folder / "clips"
        folder.mkdir(exist_ok=True)
        path = folder / f"{uuid.uuid4().hex}.wav"
        temporary = path.with_suffix(".tmp")
        try:
            if project.voice_payload(key)[0] != job["signature"]:
                raise ValueError("Page, pronunciation, or profile changed. Queue this page again.")
            self.backend.generate(json.loads(job["payload"]), temporary)
            from production import audio_flags
            duration, flags = audio_flags(temporary, json.loads(job["payload"])["text"])
            signature, _ = project.voice_payload(key)
            with db:
                completed = db.execute("""UPDATE jobs SET state='generated', runtime=?,flags=?,result=?
                    WHERE id=? AND state='running'""", (time.monotonic() - started, flags, path.relative_to(self.folder).as_posix(), job["id"])).rowcount
                if not completed:
                    return
                if signature != job["signature"]:
                    raise ValueError("The page or voice changed while generating. Queue the updated page.")
                temporary.replace(path)
                db.execute("""INSERT INTO clips(message_id,page_offset,signature,path,duration)
                    VALUES (?,?,?,?,?)""", (*key, signature, path.relative_to(self.folder).as_posix(), duration))
        except Exception as error:
            path.unlink(missing_ok=True)
            logging.exception("Generation failed for %s", key)
            with db:
                db.execute("UPDATE jobs SET state='failed',error=? WHERE id=? AND state='running'",
                           (str(error), job["id"]))
        finally:
            temporary.unlink(missing_ok=True)


def approve(project, clip_id):
    clip = project.db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
    if clip is None:
        raise ValueError("Select a generated clip.")
    key = (clip["message_id"], clip["page_offset"])
    if clip["signature"] not in project.clip_signatures(key):
        raise ValueError("This audio is outdated. Generate a current version before approving.")
    validate(version_path(project, clip["path"]))
    with project.db:
        project.db.execute("UPDATE clips SET approved=0 WHERE message_id=? AND page_offset=?", key)
        project.db.execute("UPDATE clips SET approved=1 WHERE id=?", (clip_id,))


def bulk_approval_candidates(project, keys):
    """Return the newest current clip for each eligible page without an approval."""
    candidates = []
    skipped = {}
    for key in dict.fromkeys(keys):
        try:
            signatures = project.clip_signatures(key)
            current = next((clip for clip in project.db.execute("""SELECT * FROM clips
                WHERE message_id=? AND page_offset=? ORDER BY approved DESC,id DESC""", key)
                if clip["signature"] in signatures), None)
            if current is None:
                raise ValueError("Missing or outdated audio")
            if current["approved"]:
                raise ValueError("Already approved")
            flagged = project.db.execute("SELECT flags FROM jobs WHERE result=? AND flags!=''",
                                         (current["path"],)).fetchone()
            if flagged:
                raise ValueError(f"Quality review needed: {flagged[0]}")
            if validate(version_path(project, current["path"])) > MAX_DURATION:
                raise ValueError("Long clip: review and approve individually")
            candidates.append(current["id"])
        except (OSError, EOFError, wave.Error, ValueError) as error:
            reason = str(error) or type(error).__name__
            skipped[reason] = skipped.get(reason, 0) + 1
    return candidates, skipped


def approve_bulk(project, candidates):
    """Recheck the confirmed clips and approve them in one transaction."""
    candidates = list(dict.fromkeys(candidates))
    with project.db:
        for clip_id in candidates:
            clip = project.db.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
            if clip is None:
                raise ValueError("A clip disappeared. Select the pages again.")
            key = (clip["message_id"], clip["page_offset"])
            current, _ = bulk_approval_candidates(project, [key])
            if current != [clip_id]:
                raise ValueError("A selected clip changed. Select the pages again.")
            project.db.execute("UPDATE clips SET approved=0 WHERE message_id=? AND page_offset=?", key)
            project.db.execute("UPDATE clips SET approved=1 WHERE id=?", (clip_id,))
    return len(candidates)


def approved_files(project, speakers=None, keys=None):
    collisions = {tuple(row) for row in project.db.execute("""SELECT message_id,page_offset FROM clips
        WHERE approved=1 GROUP BY message_id,page_offset HAVING count(*)>1""")}
    for clip in project.db.execute("SELECT * FROM clips WHERE approved=1").fetchall():
        key = (clip["message_id"], clip["page_offset"])
        try:
            row = project.page(key)
            if keys is not None and key not in keys:
                continue
            if speakers is not None and (row is None or row["speaker"] not in speakers):
                continue
            if clip["signature"] not in project.clip_signatures(key):
                raise ValueError("Outdated version")
            filename = expected_filename(*key)
            if row["filename"] != filename:
                raise ValueError("Unexpected filename")
            path = version_path(project, clip["path"])
            validate(path)
            if key in collisions:
                raise ValueError("Conflicting approved versions for the same playback filename")
            yield filename, path, ""
        except (OSError, ValueError, EOFError, wave.Error) as error:
            yield "", None, f"{key[0]}/{key[1]}: {error}"


def export(project, directory, replace=False, speakers=None):
    directory = Path(directory).resolve()
    if not directory.is_dir():
        raise ValueError("Select the existing player's audio folder.")
    count = 0
    reports = []
    for filename, path, report in approved_files(project, speakers):
        if report:
            reports.append(report)
            continue
        try:
            dest = directory / filename
            if dest.is_symlink():
                raise ValueError("Existing symbolic link kept")
            if dest.exists():
                if dest.read_bytes() == path.read_bytes():
                    continue
                if not replace:
                    raise ValueError("Existing file kept")
                folder = project.folder / "export-backups"
                folder.mkdir(exist_ok=True)
                shutil.copy2(dest, folder / f"{uuid.uuid4().hex}-{filename}")
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as file:
                temporary = Path(file.name)
            try:
                shutil.copyfile(path, temporary)
                temporary.replace(dest)
            finally:
                temporary.unlink(missing_ok=True)
            with project.db:
                project.db.execute("INSERT OR REPLACE INTO exports VALUES (?,?,?)",
                                   (str(directory), filename, hashlib.sha256(path.read_bytes()).hexdigest()))
            count += 1
        except (OSError, ValueError, EOFError, wave.Error) as error:
            reports.append(f"{filename}: {error}")
    return count, reports


def retract_export(project, directory, key):
    directory = Path(directory).resolve()
    filename = expected_filename(*key)
    record = project.db.execute("SELECT digest FROM exports WHERE directory=? AND filename=?",
                                (str(directory), filename)).fetchone()
    path = directory / filename
    if not record or not path.is_file() or path.is_symlink():
        raise ValueError("This file is not a tracked Studio export in the selected folder.")
    if hashlib.sha256(path.read_bytes()).hexdigest() != record[0]:
        raise ValueError("The exported file has changed. It was kept.")
    folder = project.folder / "export-backups"
    folder.mkdir(exist_ok=True)
    shutil.move(str(path), str(folder / f"{uuid.uuid4().hex}-{filename}"))
    with project.db:
        project.db.execute("DELETE FROM exports WHERE directory=? AND filename=?", (str(directory), filename))
    return filename
