"""Majora's Mask NPC reference catalog and bulk import of user-selected WAVs."""

import csv
from pathlib import Path
import re
import shutil
import uuid
import wave

import character_assets as assets

BASE_URL = "https://noproblo.dayjo.org/zeldasounds/mm/"
IMPORTABLE = {"Vocal reference", "Action reference", "Review assignment"}


def catalog_rows():
    path = Path(__file__).with_name("npc_reference_catalog.csv")
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def url(row):
    return BASE_URL + row["filename"]


def find_files(folder, rows):
    """Recognize exact names and common Windows duplicate-download suffixes."""
    catalog = {row["filename"].casefold(): row for row in rows}
    matches = {}
    ignored = 0
    for path in sorted(Path(folder).rglob("*")):
        if path.suffix.casefold() != ".wav" or path.is_symlink() or not path.is_file():
            continue
        exact_name = path.name.casefold()
        key = exact_name if exact_name in catalog else re.sub(r" \(\d+\)(?=\.wav$)", "", exact_name)
        if key not in catalog:
            ignored += 1
            continue
        if key not in matches or exact_name == key:
            matches[key] = path
    return [(catalog[key], path) for key, path in matches.items()], ignored


def import_folder(project, folder):
    matches, ignored = find_files(folder, catalog_rows())
    sources = {row[0].split(" · ", 1)[0] for row in project.db.execute("SELECT source FROM sound_references")}
    imported = []
    stats = {"imported": 0, "unassigned": 0, "duplicates": 0, "effects": 0, "unrecognized": ignored}
    errors = []
    copied = []
    try:
        for row, path in matches:
            if row["kind"] not in IMPORTABLE:
                stats["effects"] += 1
                continue
            source_url = url(row)
            if source_url in sources:
                stats["duplicates"] += 1
                continue
            try:
                duration = assets.wav_duration(path)
            except (OSError, EOFError, wave.Error, ValueError) as error:
                errors.append(f"{path.name}: {error}")
                continue
            key = uuid.uuid4().hex
            relative = key + ".wav"
            target = assets.local_path(project, relative)
            target.parent.mkdir(exist_ok=True)
            copied.append(target)
            shutil.copyfile(path, target)
            note = " · ".join(filter(None, (source_url, "HelpTheWretched / Zelda Sounds",
                                            row["kind"], row["note"])))
            title = row["title"] if row["speaker"] else f"{row['character']} · {row['title']}"
            imported.append((key, row["speaker"], title, relative, note, duration))
        if imported:
            with project.edit():
                for key, speaker, title, relative, provenance, duration in imported:
                    if speaker and not project.db.execute(
                        "SELECT 1 FROM characters WHERE name=? UNION SELECT 1 FROM aliases WHERE alias=?",
                        (speaker, speaker),
                    ).fetchone():
                        speaker = ""
                    owner = assets.identity(project, speaker)["id"] if speaker else None
                    project.db.execute("INSERT INTO sound_references VALUES (?,?,?,?,?,?)",
                                       (key, owner, title, relative, provenance, duration))
                    stats["imported"] += 1
                    stats["unassigned"] += int(owner is None)
    except Exception:
        for path in copied:
            path.unlink(missing_ok=True)
        raise
    return stats, errors
