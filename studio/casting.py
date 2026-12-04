"""Versioned casting research and reversible voice-only project reset."""

import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import closing

TABLES = ("profiles", "jobs", "clips", "exports")
RESEARCH = json.loads(Path(__file__).with_name("casting_research.json").read_text(encoding="utf-8"))


def research(project, name):
    original = RESEARCH.get(name, {})
    return {**original, **json.loads(project.setting("casting_research:" + name, "{}"))}


def install_directions(project, names):
    updates = {}
    for name in names:
        prompt = research(project, name).get("prompt")
        if prompt and not project.setting("voice_design:" + name):
            updates["voice_design:" + name] = prompt
    project.settings(**updates)
    return len(updates)


def outdated(project):
    rows = project.db.execute("""SELECT c.name,p.config FROM characters c JOIN profiles p
            ON c.profile=p.name WHERE c.name NOT IN (SELECT alias FROM aliases)""")
    return [name for name, config in rows if research(project, name).get("prompt")
            and json.loads(config).get("description") != research(project, name)["prompt"]
            and project.setting("voice_design:" + name, research(project, name)["prompt"])
            == research(project, name)["prompt"]]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic_copy(source, destination):
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        shutil.copy2(source, temp)
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)


def archive(project):
    folder = project.folder / "casting-backups" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    with closing(sqlite3.connect(folder / "project.sqlite")) as target:
        project.db.backup(target)
    for name in ("auditions", "references", "clips"):
        source = project.folder / name
        if source.is_dir():
            shutil.copytree(source, folder / name)
    exports = []
    for directory, filename, checksum in project.db.execute("SELECT directory,filename,digest FROM exports"):
        if Path(filename).name != filename:
            continue
        path = Path(directory) / filename
        if path.is_file() and not path.is_symlink() and digest(path) == checksum:
            saved = folder / "exports" / str(len(exports)) / filename
            saved.parent.mkdir(parents=True)
            shutil.copy2(path, saved)
            exports.append([str(path), saved.relative_to(folder).as_posix(), checksum])
    (folder / "exports.json").write_text(json.dumps(exports), encoding="utf-8")
    return folder, exports


def remove_exports(folder, entries, removed):
    for path, relative, checksum in entries:
        path = Path(path)
        if path.is_file() and not path.is_symlink() and digest(path) == checksum:
            path.unlink()
            removed.append((folder / relative, path))


def reset(project):
    folder, entries = archive(project)
    removed = []
    try:
        with project.db:
            remove_exports(folder, entries, removed)
            project.db.execute("DELETE FROM settings WHERE key LIKE 'voice_design:%' OR key LIKE 'casting_mismatch:%'")
            project.db.execute("UPDATE characters SET profile=''")
            for table in TABLES:
                project.db.execute(f"DELETE FROM {table}")
            project.db.execute("DELETE FROM undo")
            for (name,) in project.db.execute("""SELECT name FROM characters
                    WHERE name NOT IN (SELECT alias FROM aliases)""").fetchall():
                prompt = research(project, name).get("prompt")
                if prompt:
                    config = json.dumps({"description": prompt, "approved": False})
                    # Use a distinct profile version so old jobs cannot match the fresh cast.
                    profile = f"{name} · {uuid.uuid4().hex[:12]}"
                    project.db.execute("INSERT INTO profiles VALUES (?,?)", (profile, config))
                    project.db.execute("UPDATE characters SET profile=? WHERE name=?", (profile, name))
    except Exception:
        for source, destination in removed:
            atomic_copy(source, destination)
        raise
    return folder, len(removed)


def restore(project, folder):
    folder = folder.resolve()
    if not folder.is_relative_to((project.folder / "casting-backups").resolve()):
        raise ValueError("Select a folder inside this project's casting-backups directory.")
    with closing(sqlite3.connect((folder / "project.sqlite").as_uri() + "?mode=ro", uri=True)) as prior:
        entries = json.loads((folder / "exports.json").read_text(encoding="utf-8"))
        current_folder, current_exports = archive(project)
        replaceable = {path: checksum for path, _, checksum in current_exports}
        for path, relative, checksum in entries:
            dest = Path(path)
            source = (folder / relative).resolve()
            if not source.is_relative_to(folder) or digest(source) != checksum or not dest.parent.is_dir():
                raise ValueError(f"Cannot restore backup export {dest}.")
            if dest.is_symlink() or (dest.exists() and digest(dest) not in (checksum, replaceable.get(path))):
                raise ValueError(f"Export conflicts with an externally changed file: {dest}")
        for media in ("auditions", "references", "clips"):
            for source in (folder / media).glob("*.wav"):
                dest = project.folder / media / source.name
                if dest.exists() and (dest.is_symlink() or digest(dest) != digest(source)):
                    raise ValueError(f"Backup audio conflicts with {dest}.")
                if not dest.exists():
                    dest.parent.mkdir(exist_ok=True)
                    atomic_copy(source, dest)
        removed = []
        written = []
        try:
            with project.db:
                remove_exports(current_folder, current_exports, removed)
                for path, relative, checksum in entries:
                    dest = Path(path)
                    if not dest.exists():
                        atomic_copy(folder / relative, dest)
                        written.append((dest, checksum))
                for table in TABLES:
                    rows = prior.execute(f"SELECT * FROM {table}").fetchall()
                    project.db.execute(f"DELETE FROM {table}")
                    if rows:
                        marks = ",".join("?" for _ in rows[0])
                        project.db.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)
                project.db.execute("UPDATE characters SET profile=''")
                project.db.executemany("UPDATE characters SET profile=? WHERE name=?",
                                       prior.execute("SELECT profile,name FROM characters"))
                project.db.execute("DELETE FROM settings WHERE key LIKE 'voice_design:%' OR key LIKE 'casting_mismatch:%'")
                project.db.executemany("INSERT INTO settings VALUES (?,?)",
                                       prior.execute("SELECT * FROM settings WHERE key LIKE 'voice_design:%' OR key LIKE 'casting_mismatch:%'"))
                project.db.execute("UPDATE jobs SET state='queued' WHERE state='running'")
                project.db.execute("DELETE FROM undo")
        except Exception:
            for path, checksum in written:
                if path.is_file() and digest(path) == checksum:
                    path.unlink()
            for source, destination in removed:
                atomic_copy(source, destination)
            raise
    return current_folder
