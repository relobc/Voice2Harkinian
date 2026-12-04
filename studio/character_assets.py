"""Persistent character media and locally imported reference recordings."""
from pathlib import Path
import shutil
import uuid
import wave

SCHEMA = """
CREATE TABLE IF NOT EXISTS character_media (
    id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, description TEXT DEFAULT '',
    locations TEXT DEFAULT '', portrait TEXT DEFAULT '', portrait_source TEXT DEFAULT '',
    pronunciation TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sound_references (
    id TEXT PRIMARY KEY, character_id TEXT, title TEXT NOT NULL,
    path TEXT NOT NULL, source TEXT NOT NULL, duration REAL NOT NULL
);
"""


def character(project, name):
    return project.db.execute("SELECT * FROM character_media WHERE name=?", (name,)).fetchone()


def identity(project, name):
    name = name.strip()
    if not name:
        raise ValueError("Choose a named character first.")
    alias = project.db.execute("SELECT name FROM aliases WHERE alias=?", (name,)).fetchone()
    if alias:
        name = alias[0]
    project.db.execute("INSERT OR IGNORE INTO character_media(id,name) VALUES (?,?)", (uuid.uuid4().hex, name))
    return character(project, name)


def local_path(project, relative):
    root = (project.folder / "character-media").resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValueError("Invalid character media path.")
    return path


def save_image(project, name, path, provenance, crop=None):
    from PIL import Image, ImageOps

    if not provenance.strip():
        raise ValueError("Enter the portrait source and any reuse restrictions.")
    relative = uuid.uuid4().hex + ".png"
    destination = local_path(project, relative)
    with Image.open(path) as image:
        if image.width * image.height > 30_000_000:
            raise ValueError("Choose a portrait under 30 megapixels.")
        image = ImageOps.exif_transpose(image).convert("RGBA")
        if crop:
            crop = tuple(int(value) for value in crop)
            if not (0 <= crop[0] < crop[2] <= image.width and 0 <= crop[1] < crop[3] <= image.height):
                raise ValueError("The crop must be inside the portrait.")
            image = image.crop(crop)
        image.thumbnail((512, 512))
        destination.parent.mkdir(exist_ok=True)
        image.save(destination, "PNG")
    try:
        with project.edit():
            record = identity(project, name)
            project.db.execute("UPDATE character_media SET portrait=?,portrait_source=? WHERE id=?",
                               (relative, provenance.strip(), record["id"]))
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def wav_duration(path):
    if Path(path).stat().st_size > 50_000_000:
        raise ValueError("Use a reference WAV under 50 MB.")
    with wave.open(str(path), "rb") as audio:
        duration = audio.getnframes() / audio.getframerate()
        if not 0 < duration <= 120 or audio.getnchannels() not in (1, 2):
            raise ValueError("Use a mono or stereo PCM WAV, up to two minutes.")
        if len(audio.readframes(audio.getnframes())) != audio.getnframes() * audio.getsampwidth() * audio.getnchannels():
            raise ValueError("The reference WAV is incomplete.")
    return duration


def add_reference(project, name, path, title, source):
    if not title.strip() or not source.strip():
        raise ValueError("Enter a reference title and source.")
    duration = wav_duration(path)
    key = uuid.uuid4().hex
    relative = key + ".wav"
    destination = local_path(project, relative)
    destination.parent.mkdir(exist_ok=True)
    shutil.copyfile(path, destination)
    try:
        with project.edit():
            owner = identity(project, name)["id"] if name else None
            project.db.execute("INSERT INTO sound_references VALUES (?,?,?,?,?,?)",
                               (key, owner, title.strip(), relative, source.strip(), duration))
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def assign_reference(project, key, name):
    with project.edit():
        owner = identity(project, name)["id"] if name else None
        project.db.execute("UPDATE sound_references SET character_id=? WHERE id=?", (owner, key))


def analyze(path):
    """Estimate periodic pitch and report level. Screams/noise may be unpitched."""
    import numpy as np

    with wave.open(str(path), "rb") as audio:
        rate = audio.getframerate()
        channels = audio.getnchannels()
        seconds = audio.getnframes() / rate
        if audio.getsampwidth() != 2:
            return f"{seconds:.2f} s · {rate:,} Hz. Pitch/level analysis requires 16-bit PCM."
        raw = audio.readframes(min(audio.getnframes(), rate * 20))
    samples = np.frombuffer(raw, dtype="<i2").astype(float)
    level = np.sqrt(np.mean(samples ** 2)) / 32768
    coarse = max(1, rate // 8000)
    signal = samples.reshape(-1, channels).mean(axis=1)[::coarse]
    rate_ds = rate / coarse
    size = int(rate_ds * 0.055)
    low, high = int(rate_ds / 600), int(rate_ds / 70)
    found = []
    for offset in range(0, len(signal) - size + 1, size // 2):
        frame = signal[offset:offset + size].copy()
        frame -= frame.mean()
        if np.std(frame) < 120:
            continue
        ac = np.correlate(frame, frame, mode="full")[size-1:]
        normalized = ac / ac[0]
        peaks = [i for i in range(low + 1, high) if normalized[i] > 0.55
                 and normalized[i] > normalized[i-1] and normalized[i] >= normalized[i+1]]
        if peaks:
            best = max(normalized[i] for i in peaks)
            lag = next(i for i in peaks if normalized[i] >= best - 0.08)
            found.append(rate_ds / lag)
    pitch = f"median periodic pitch ≈ {np.median(found):.0f} Hz ({len(found)} frames)" if len(found) >= 3 else "no reliable periodic pitch"
    return f"{seconds:.2f} s · {rate:,} Hz · {20*np.log10(max(level, 1e-8)):.1f} dBFS RMS · {pitch}"
