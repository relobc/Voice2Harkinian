"""Studio project database, review changes, and playback-key validation."""

from contextlib import closing, contextmanager
from datetime import datetime
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import uuid

import character_assets as media

SCHEMA = """
CREATE TABLE IF NOT EXISTS source (
    message_id TEXT, page_offset INTEGER, page_number INTEGER, speaker TEXT,
    original TEXT, cleaned TEXT, classification TEXT, confidence TEXT, filename TEXT,
    context TEXT, actors TEXT, evidence TEXT, reason TEXT, group_label TEXT,
    PRIMARY KEY(message_id,page_offset), UNIQUE(filename)
);
CREATE TABLE IF NOT EXISTS edits (
    message_id TEXT, page_offset INTEGER, speaker TEXT, classification TEXT, text TEXT,
    delivery TEXT, reviewed INTEGER, filename TEXT,
    PRIMARY KEY(message_id,page_offset)
);
CREATE TABLE IF NOT EXISTS characters (name TEXT PRIMARY KEY, profile TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS aliases (alias TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profiles (name TEXT PRIMARY KEY, config TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS undo (id INTEGER PRIMARY KEY, snapshot TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS exports (
    directory TEXT, filename TEXT, digest TEXT, PRIMARY KEY(directory,filename)
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, message_id TEXT, page_offset INTEGER, signature TEXT,
    payload TEXT, state TEXT, error TEXT DEFAULT '', runtime REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clips (
    id INTEGER PRIMARY KEY, message_id TEXT, page_offset INTEGER, signature TEXT,
    path TEXT UNIQUE, duration REAL, approved INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS clips_page ON clips(message_id,page_offset,signature);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state,id);
CREATE VIEW IF NOT EXISTS dialogue AS
SELECT s.message_id,s.page_offset,s.page_number,
       coalesce(a.name,e.speaker,s.speaker,'') AS speaker,
       s.original,coalesce(e.text,s.cleaned) AS text,s.cleaned,
       coalesce(e.classification,s.classification) AS classification,
       s.confidence,coalesce(s.filename,e.filename) AS filename,s.context,s.actors,s.evidence,
       s.reason,s.group_label,coalesce(e.delivery,'') AS delivery,
       coalesce(e.reviewed,0) AS reviewed
FROM source s LEFT JOIN edits e USING(message_id,page_offset)
LEFT JOIN aliases a ON a.alias=coalesce(e.speaker,s.speaker);
"""

REQUIRED = {
    "message_id", "page_offset", "page_number", "character_name", "original_dialogue",
    "cleaned_dialogue", "classification", "speaker_confidence", "expected_wav_filename",
}
META_TABLES = ("edits", "characters", "aliases", "profiles", "character_media", "sound_references")


@lru_cache(maxsize=256)
def reference_digest(path, file_state):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def expected_filename(message_id, offset):
    if not re.fullmatch(r"0x[0-9a-fA-F]{4}", message_id) or type(offset) is not int or offset < 0:
        raise ValueError(f"Invalid playback key {message_id}/{offset}")
    return f"{message_id[2:].upper()}_{offset}.wav"


def eligible(row):
    return bool(row and row["classification"] == "spoken" and row["speaker"] and row["filename"]
                and row["text"].strip() and (row["reviewed"] or row["confidence"] == "exact_text"))


def recording_signature(row):
    """Bind an imported performance to its speaker, voice text and playback key."""
    if not eligible(row):
        raise ValueError("Assign a speaker and mark the page Spoken first.")
    key = (row["message_id"], row["page_offset"])
    if row["filename"] != expected_filename(*key):
        raise ValueError("Unexpected dialogue WAV filename.")
    fields = ("message_id", "page_offset", "speaker", "text", "filename")
    data = json.dumps([row[field] for field in fields], ensure_ascii=False).encode("utf-8")
    return "recording:" + hashlib.sha256(data).hexdigest()


def shared(row):
    try:
        actors = json.loads(row["actors"] or "[]")
        labels = {entry.get("speaker") for entry in json.loads(row["context"] or "[]")
                  if isinstance(entry, dict) and entry.get("kind") == "speaker"}
        labels.discard(None)
        return len(actors) > 1 or len(labels) > 1 or row["confidence"] in ("conflict", "group_only")
    except (ValueError, TypeError):
        return row["confidence"] in ("conflict", "group_only")


class Project:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.folder / "studio.sqlite", timeout=15)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        old_jobs = {row[1] for row in self.db.execute("PRAGMA table_info(jobs)")}
        if old_jobs and "kind" not in old_jobs:
            self.backup("before-production-upgrade")
        self.db.executescript(SCHEMA + media.SCHEMA)
        self.migrate_jobs()

    @classmethod
    def open_read_only(cls, database):
        """Open an existing Studio project for local reporting without migrations."""
        path = Path(database).resolve()
        project = cls.__new__(cls)
        project.folder = path.parent
        project.db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=15)
        project.db.row_factory = sqlite3.Row
        return project

    def migrate_jobs(self):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(jobs)")}
            for name, declaration in (
                ("kind", "TEXT NOT NULL DEFAULT 'dialogue'"),
                ("character", "TEXT NOT NULL DEFAULT ''"), ("batch", "TEXT NOT NULL DEFAULT ''"),
                ("result", "TEXT NOT NULL DEFAULT ''"), ("flags", "TEXT NOT NULL DEFAULT ''"),
                ("decision", "TEXT NOT NULL DEFAULT ''"), ("priority", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if name not in columns:
                    self.db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")

    def backup(self, reason):
        folder = self.folder / "backups"
        folder.mkdir(exist_ok=True)
        output = folder / f"{datetime.now():%Y%m%d-%H%M%S-%f}-{reason}.sqlite"
        with sqlite3.connect(output) as destination:
            self.db.backup(destination)
        old = sorted(folder.glob("*-edit.sqlite"))
        for path in old[:-20]:
            path.unlink()
        return output

    def restore(self, path):
        source = Path(path).resolve()
        if source == (self.folder / "studio.sqlite").resolve():
            raise ValueError("Choose a Studio backup file.")
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as backup:
            if backup.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("The backup failed its integrity check.")
            tables = {r[0] for r in backup.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"source", "settings", "edits", "jobs", "clips", "profiles"} <= tables:
                raise ValueError("This is not a Studio project backup.")
            saved = self.backup("before-restore")
            backup.backup(self.db)
            self.db.executescript(SCHEMA + media.SCHEMA)
        self.migrate_jobs()
        return saved

    def import_database(self, path):
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as src:
            src.row_factory = sqlite3.Row
            columns = {r[1] for r in src.execute("PRAGMA table_info(pages)")}
            if not REQUIRED <= columns:
                raise ValueError("The SQLite file is missing Studio dialogue columns: " +
                                 ", ".join(sorted(REQUIRED - columns)))
            rows = []
            playback_keys = set()
            for r in src.execute("SELECT * FROM pages"):
                key = (r["message_id"], r["page_offset"])
                filename = r["expected_wav_filename"]
                canonical = expected_filename(*key)
                if canonical in playback_keys:
                    raise ValueError(f"Conflicting playback key: {canonical}. Import left the project intact.")
                playback_keys.add(canonical)
                if filename is not None and filename != canonical:
                    raise ValueError(f"Unexpected WAV name for {key}: {filename}")
                if r["classification"] not in ("spoken", "non_spoken", "review"):
                    raise ValueError(f"Invalid classification for {key}")
                if any(not isinstance(r[field], str) for field in ("original_dialogue", "cleaned_dialogue")):
                    raise ValueError(f"Missing text for {key}")
                optional = lambda field, default="": r[field] if field in columns else default
                rows.append((*key, r["page_number"], r["character_name"], r["original_dialogue"],
                             r["cleaned_dialogue"], r["classification"], r["speaker_confidence"],
                             filename, optional("source_context", "[]"), optional("actor_candidates", "[]"),
                             optional("transcript_evidence", "[]"), optional("review_reason"),
                             optional("verified_group_label")))
        if not rows:
            raise ValueError("The imported file has no dialogue pages.")
        self.backup("import")
        with self.db:
            self.db.execute("DELETE FROM source")
            self.db.executemany("INSERT INTO source VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            self.db.execute("INSERT OR IGNORE INTO characters(name) SELECT DISTINCT speaker FROM source WHERE speaker<>''")
        return len(rows)

    @contextmanager
    def edit(self):
        self.backup("edit")
        snapshot = {table: [list(row) for row in self.db.execute(f"SELECT * FROM {table}")] for table in META_TABLES}
        with self.db:
            self.db.execute("INSERT INTO undo(snapshot) VALUES (?)", (json.dumps(snapshot),))
            yield

    def undo(self):
        row = self.db.execute("SELECT * FROM undo ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return False
        self.backup("undo")
        with self.db:
            snapshot = json.loads(row["snapshot"])
            for table in META_TABLES:
                if table not in snapshot:
                    continue
                self.db.execute(f"DELETE FROM {table}")
                for values in snapshot[table]:
                    placeholders = ",".join("?" for _ in values)
                    self.db.execute(f"INSERT INTO {table} VALUES ({placeholders})", values)
            self.db.execute("INSERT OR IGNORE INTO characters(name) SELECT DISTINCT speaker FROM source WHERE speaker<>''")
            self.db.execute("DELETE FROM undo WHERE id=?", (row["id"],))
        return True

    def setting(self, key, default=""):
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def settings(self, **values):
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)", values.items())

    def page(self, key):
        return self.db.execute("SELECT * FROM dialogue WHERE message_id=? AND page_offset=?", key).fetchone()

    def edit_pages(self, keys, speaker=None, classification=None, text=None, delivery=None, reviewed=None):
        if classification not in (None, "spoken", "non_spoken", "review"):
            raise ValueError("Invalid classification.")
        if not keys:
            raise ValueError("Select dialogue pages first.")
        with self.edit():
            for key in keys:
                row = self.page(key)
                if row is None:
                    raise ValueError(f"Page {key} is missing.")
                name = row["speaker"] if speaker is None else speaker.strip()
                status = classification or row["classification"]
                old = self.db.execute("SELECT * FROM edits WHERE message_id=? AND page_offset=?", key).fetchone()
                prior = dict(old) if old else {}
                approval = prior.get("reviewed") if reviewed is None else int(reviewed)
                if status == "spoken" and not name:
                    raise ValueError("Assign a character before marking a page spoken.")
                if name:
                    self.db.execute("INSERT OR IGNORE INTO characters(name) VALUES (?)", (name,))
                self.db.execute("INSERT OR REPLACE INTO edits VALUES (?,?,?,?,?,?,?,?)", (
                    *key, prior.get("speaker") if speaker is None else name,
                    prior.get("classification") if classification is None else status,
                    prior.get("text") if text is None else text.strip(),
                    prior.get("delivery") if delivery is None else delivery.strip(), approval,
                    prior.get("filename") or (expected_filename(*key) if status == "spoken" else None)))

    def merge(self, alias, name):
        alias, name = alias.strip(), name.strip()
        if not alias or not name or alias == name:
            raise ValueError("Enter two distinct names.")
        with self.edit():
            target = self.db.execute("SELECT name FROM aliases WHERE alias=?", (name,)).fetchone()
            if target:
                name = target[0]
            if name == alias:
                raise ValueError("This merge would create an alias cycle.")
            self.db.execute("INSERT OR IGNORE INTO characters(name) VALUES (?)", (name,))
            self.db.execute("UPDATE aliases SET name=? WHERE name=?", (name, alias))
            self.db.execute("INSERT OR REPLACE INTO aliases VALUES (?,?)", (alias, name))
            source, target = media.character(self, alias), media.character(self, name)
            if source and not target:
                self.db.execute("UPDATE character_media SET name=? WHERE id=?", (name, source["id"]))
            elif source and target:
                self.db.execute("UPDATE sound_references SET character_id=? WHERE character_id=?",
                                (target["id"], source["id"]))
                for field in ("description", "locations", "pronunciation", "portrait", "portrait_source"):
                    if not target[field] and source[field]:
                        self.db.execute(f"UPDATE character_media SET {field}=? WHERE id=?",
                                        (source[field], target["id"]))


    def voice_payload(self, key):
        row = self.page(key)
        if not eligible(row):
            raise ValueError("The page needs a reviewed spoken assignment and a playable filename.")
        profile = self.db.execute("""SELECT p.config FROM characters c JOIN profiles p
            ON c.profile=p.name WHERE c.name=?""", (row["speaker"],)).fetchone()
        if not profile:
            raise ValueError(f"Assign an approved voice profile to {row['speaker']}.")
        config = json.loads(profile[0])
        ref = Path(config.get("reference", ""))
        if not config.get("approved") or not ref.is_file():
            raise ValueError("Approve a profile with a local reference WAV.")
        if config.get("x_vector_only_mode") is not True and not config.get("transcript", "").strip():
            raise ValueError("Provide the exact reference transcript or enable Reference-only cloning.")
        state = ref.stat()
        fingerprint = (state.st_size, state.st_mtime_ns, state.st_ctime_ns, state.st_ino)
        if row["filename"] != expected_filename(*key):
            raise ValueError("The page filename conflicts with its playback key.")
        data = {"config": config, "character": row["speaker"], "filename": row["filename"],
                "text": row["text"], "delivery": row["delivery"],
                "dictionary": self.setting("pronunciation"), "backend": self.setting("device", "auto"),
                "voice_revision": 1, "reference_sha256": reference_digest(ref, fingerprint)}
        character = media.character(self, row["speaker"])
        if character and character["pronunciation"].strip():
            data["dictionary"] += "\n" + character["pronunciation"]
        signature = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        return signature, data

    def clip_signatures(self, key):
        signatures = set()
        try:
            signatures.add(recording_signature(self.page(key)))
        except ValueError:
            return signatures
        try:
            signatures.add(self.voice_payload(key)[0])
        except (ValueError, OSError):
            pass
        return signatures

    def enqueue(self, keys, regenerate=False, skip_generated=False):
        count = 0
        skipped = []
        batch = uuid.uuid4().hex
        with self.db:
            for key in keys:
                if not regenerate:
                    try:
                        manual = recording_signature(self.page(key))
                    except ValueError:
                        manual = None
                    approved_recording = self.db.execute("""SELECT path FROM clips WHERE message_id=?
                        AND page_offset=? AND signature=? AND approved=1""", (*key, manual))
                    if any((self.folder / r[0]).is_file() for r in approved_recording):
                        continue
                try:
                    signature, data = self.voice_payload(key)
                except (ValueError, OSError) as error:
                    skipped.append(f"{key[0]}/{key[1]}: {error}")
                    continue
                approved = self.db.execute("""SELECT path FROM clips WHERE message_id=? AND
                    page_offset=? AND signature=? AND (approved=1 OR ?)""", (*key, signature, skip_generated))
                if not regenerate and any((self.folder / r[0]).is_file() for r in approved):
                    continue
                if self.db.execute("""SELECT 1 FROM jobs WHERE message_id=? AND page_offset=?
                    AND signature=? AND state IN ('queued','running')""", (*key, signature)).fetchone():
                    continue
                self.db.execute("""INSERT INTO jobs(message_id,page_offset,signature,payload,state,character,batch)
                    VALUES (?,?,?,?,'queued',?,?)""", (*key, signature, json.dumps(data), data["character"], batch))
                count += 1
        return count, skipped
