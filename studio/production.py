"""Persistent audition jobs and versioned voice approval."""

from array import array
import json
import math
import re
import sys
import uuid
import wave

from project import eligible

FALLBACK = ("I thought I had plenty of time, but the light is already fading. "
            "Stay here a moment and listen carefully. If we leave together, "
            "we can make it back before the streets grow quiet.")


def cast(project):
    return project.db.execute("""SELECT c.name,c.profile,p.config,
        (SELECT count(*) FROM dialogue d WHERE d.speaker=c.name) AS pages
        FROM characters c LEFT JOIN profiles p ON p.name=c.profile
        WHERE c.name NOT IN (SELECT alias FROM aliases)
        ORDER BY pages DESC,c.name COLLATE NOCASE""").fetchall()


def audition_text(project, name):
    pages = project.db.execute("SELECT * FROM dialogue WHERE speaker=? ORDER BY message_id,page_number",
                               (name,))
    choices = []
    for page in pages:
        if not eligible(page):
            continue
        line = " ".join(page["text"].split())
        if re.search(r"[{}<>]", line) or not 1 <= len(line.split()) <= 65:
            continue
        choices.append(line)
    if not choices:
        return FALLBACK
    best = max(choices, key=lambda line: (min(len(line.split()), 34), bool(re.search(r"[!?]", line))))
    if len(best.split()) < 22:
        extra = next((line for line in choices if line != best and len(line.split()) >= 10), FALLBACK)
        best += " " + extra
    return best


def queue_auditions(project, names, variations, regenerate=False):
    if variations not in (1, 2, 3, 5):
        raise ValueError("Choose 1, 2, 3 or 5 variations.")
    names = set(names)
    batch = uuid.uuid4().hex
    count = 0
    with project.db:
        for row in cast(project):
            name = row["name"]
            if name not in names or not row["config"]:
                continue
            config = json.loads(row["config"])
            description = project.setting("voice_design:" + name, config.get("description", "")).strip()
            if not description or (config.get("approved") and not regenerate):
                continue
            active = project.db.execute("""SELECT 1 FROM jobs WHERE kind='audition' AND character=?
                AND state IN ('queued','running')""", (name,)).fetchone()
            if active:
                continue
            comparable = project.db.execute("""SELECT payload FROM jobs WHERE kind='audition'
                AND character=? AND state='generated' AND decision<> 'rejected'
                AND json_extract(payload,'$.description')=? ORDER BY id DESC""", (name, description)).fetchall()
            text = audition_text(project, name)
            if comparable and not regenerate:
                text = json.loads(comparable[0]["payload"])["text"]
            existing = sum(json.loads(item["payload"])["text"] == text for item in comparable)
            needed = variations if regenerate else max(0, variations - existing)
            if not needed:
                continue
            payload = json.dumps({"text": text, "description": description,
                                  "device": project.setting("device", "auto")})
            project.db.executemany("""INSERT INTO jobs(kind,character,batch,payload,state)
                VALUES ('audition',?,?,?,'queued')""", [(name, batch, payload)] * needed)
            count += needed
    return count


def audio_flags(path, text, reference=False):
    """Inspect PCM after normalization. Speech completeness remains a listening check."""
    from audio import validate
    duration = validate(path)
    with wave.open(str(path)) as stream:
        signal = array("h", stream.readframes(stream.getnframes()))
    if sys.byteorder != "little":
        signal.byteswap()
    peak = max(map(abs, signal))
    rms = math.sqrt(sum(x*x for x in signal) / len(signal))
    quiet = sum(abs(x) < 328 for x in signal) / len(signal)
    flags = []
    if peak >= 32760:
        flags.append("PCM clipping")
    if rms < 390:
        flags.append("Very quiet")
    if quiet > .88:
        flags.append("Excessive silence")
    words = len(text.split())
    if duration < max(0.18, words / 7, 4 if reference else 0):
        flags.append("Short or potentially incomplete")
    if duration > (35 if reference else 12):
        flags.append("Long recording")
    return duration, ", ".join(flags)


def approve_voices(project, ids, replace=False):
    from audio import validate
    from casting import research
    import shutil

    prepared = {}
    for job_id in dict.fromkeys(ids):
        job = project.db.execute("""SELECT * FROM jobs WHERE id=? AND kind='audition'
            AND state='generated' AND decision!='rejected'""", (job_id,)).fetchone()
        if not job or job["flags"]:
            raise ValueError("Choose a valid audition without quality flags.")
        name = job["character"]
        current = project.db.execute("""SELECT c.profile,p.config FROM characters c
            LEFT JOIN profiles p ON p.name=c.profile WHERE c.name=?""", (name,)).fetchone()
        if not current or not current["config"] or name in prepared:
            raise ValueError("Select one audition per existing character.")
        config = json.loads(current["config"])
        payload = json.loads(job["payload"])
        if payload["description"] != project.setting("voice_design:" + name, config.get("description", "")).strip():
            raise ValueError(f"{name}: voice description changed. Generate a new audition.")
        if config.get("approved") and not replace:
            raise ValueError(f"{name} already has an approved voice.")
        path = audition_path(project, job["result"])
        duration = validate(path)
        if not 4 <= duration <= 35:
            raise ValueError(f"{name}: reference must be between 4 and 35 seconds.")
        mix = float(research(project, name).get("ghost_mix", 0))
        if not 0 <= mix <= .2:
            raise ValueError(f"{name}: ghost_mix must be between 0 and 0.2.")
        prepared[name] = (job_id, path, payload, config, mix)
    if not prepared:
        return 0
    folder = project.folder / "references"
    folder.mkdir(exist_ok=True)
    copied = []
    try:
        with project.edit():
            for name, (job_id, path, payload, config, mix) in prepared.items():
                revision = uuid.uuid4().hex
                target = folder / f"{revision}.wav"
                copied.append(target)
                shutil.copy2(path, target)
                config.update(reference=str(target.resolve()), transcript=payload["text"],
                              approved=True, production_audition=job_id, description=payload["description"])
                config.pop("x_vector_only_mode", None)
                config.pop("reference_seed", None)
                if mix:
                    config["ghost_mix"] = mix
                else:
                    config.pop("ghost_mix", None)
                profile = f"{name} · {revision[:12]}"
                project.db.execute("INSERT INTO profiles VALUES (?,?)", (profile, json.dumps(config)))
                project.db.execute("UPDATE characters SET profile=? WHERE name=?", (profile, name))
    except Exception:
        for path in copied:
            path.unlink(missing_ok=True)
        raise
    return len(prepared)


def audition_path(project, relative):
    folder = (project.folder / "auditions").resolve()
    path = (project.folder / relative).resolve()
    if not path.is_relative_to(folder) or path.suffix != ".wav":
        raise ValueError("Invalid audition path.")
    return path
