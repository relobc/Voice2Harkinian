"""Run with python -m unittest -v test_studio. Set DISPLAY to include the Tk smoke test."""

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
import wave

from audio import Worker, approve, export, pronounced, validate
from npc_references import import_folder
from project import Project, eligible

SOURCE_COLUMNS = """message_id TEXT,page_offset INTEGER,page_number INTEGER,character_name TEXT,
original_dialogue TEXT,cleaned_dialogue TEXT,classification TEXT,speaker_confidence TEXT,
expected_wav_filename TEXT,source_context TEXT,actor_candidates TEXT,transcript_evidence TEXT,
review_reason TEXT,verified_group_label TEXT"""


def fixture(path, revised=False):
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE IF EXISTS pages")
        db.execute("CREATE TABLE pages (" + SOURCE_COLUMNS + ")")
        samples = [
            ("0x073D",111,1,None,"Example first line.","Example first line.","spoken","group_only","073D_111.wav"),
            ("0x073D",185,2,"Ada","Example second line.","Changed source." if revised else "Example second line.",
             "spoken","exact_text","073D_185.wav"),
            ("0x073F",24,1,None,"Example sign.","Example sign.","non_spoken","none",None),
            ("0x0740",31,1,None,"Example unresolved.","Example unresolved.","review","unresolved","0740_31.wav"),
        ]
        metadata = ('[{"area":"East Clock Town","trigger":"Example","kind":"speaker","speaker":"Ada"}]',
                    '[]', '[]', 'Synthetic fixture', '')
        db.executemany("INSERT INTO pages VALUES (" + ",".join("?" for _ in range(14)) + ")",
                       [(*row, *metadata) for row in samples])


def wav(path):
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 24000, 0, "NONE", ""))
        stream.writeframes(b"\x02\x01" * 6000)


class FakeBackend:
    def generate(self, payload, path):
        assert payload["text"]
        wav(path)


class Tests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name)
        self.source = self.folder / "dialogue.sqlite"
        fixture(self.source)
        self.project = Project(self.folder / "studio")
        self.addCleanup(self.project.db.close)
        self.project.import_database(self.source)

    def test_npc_reference_bulk_import(self):
        with self.project.edit():
            self.project.db.executemany(
                "INSERT INTO characters(name) VALUES (?)",
                [(name,) for name in ("Bomber", "Jim", "Happy Mask Salesman", "Tatl")],
            )
        for name in ("MM_Bomber_Hey (1)", "MM_Bomber_Spit", "MM_Bomber_Spit_Snap",
                     "MM_HMS_MmHmm", "MM_FourGiants_Sing1", "MM_Tatl_Listen1", "unrecognized"):
            wav(self.folder / (name + ".wav"))
        (self.folder / "MM_Bomber_Huh.wav").write_bytes(b"invalid")
        stats, errors = import_folder(self.project, self.folder)
        self.assertEqual(stats, dict(imported=5, unassigned=1, duplicates=0, effects=1, unrecognized=1))
        self.assertEqual(len(errors), 1)
        import character_assets as assets
        expected = {"Hey": "Bomber", "Spit": "Jim", "Mm Hmm": "Happy Mask Salesman",
                    "Listen1": "Tatl"}
        for row in self.project.db.execute("SELECT * FROM sound_references"):
            speaker = expected.get(row["title"])
            self.assertEqual(row[1], assets.identity(self.project, speaker)["id"] if speaker else None)
            self.assertTrue(assets.local_path(self.project, row[3]).is_file())
        stats, _ = import_folder(self.project, self.folder)
        self.assertEqual((stats["imported"], stats["duplicates"]), (0, 5))

    def test_production_pipeline_and_recovery(self):
        from production import approve_voices, audition_text, queue_auditions

        class ProductionBackend(FakeBackend):
            def design(self, text, description, device, path):
                self.last_design = text
                with wave.open(str(path), "wb") as stream:
                    stream.setparams((1, 2, 24000, 0, "NONE", ""))
                    stream.writeframes(b"\x00\x18\x00\xe8" * 96000)

        project = self.project
        db = project.db
        with db:
            db.execute("INSERT INTO characters(name,profile) VALUES ('Other','Other')")
            db.execute("INSERT INTO characters(name,profile) VALUES ('Bomber','Existing')")
            db.executemany("INSERT INTO profiles VALUES (?,?)", [
                ("Ada", '{"description":"Clear measured tenor"}'),
                ("Other", '{"description":"Warm low voice"}'),
                ("Existing", '{"description":"Keep this","approved":true}'),
            ])
            db.execute("UPDATE characters SET profile='Ada' WHERE name='Ada'")
        self.assertGreaterEqual(len(audition_text(project, "Ada").split()), 22)
        self.assertEqual(queue_auditions(project, ["Ada", "Other", "Bomber"], 2), 4)
        self.assertEqual(queue_auditions(project, ["Ada"], 2), 0)
        project.settings(paused="1")
        with db:
            db.execute("UPDATE jobs SET state='running' WHERE id=1")

        def wait_for(query, expected):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if db.execute(query).fetchone()[0] == expected:
                    return
                time.sleep(0.05)
            self.assertEqual(db.execute(query).fetchone()[0], expected)

        worker = Worker(project.folder, ProductionBackend())
        try:
            wait_for("SELECT count(*) FROM jobs WHERE state='queued'", 4)
            project.settings(paused="0")
            wait_for("SELECT count(*) FROM jobs WHERE state='generated'", 4)
        finally:
            worker.stop.set()
            worker.thread.join(3)
        for name in ("Ada", "Other"):
            self.assertEqual(db.execute("SELECT count(DISTINCT payload) FROM jobs WHERE character=?",
                                        (name,)).fetchone()[0], 1)
        defaults = [db.execute("SELECT max(id) FROM jobs WHERE character=?", (n,)).fetchone()[0]
                    for n in ("Ada", "Other")]
        self.assertEqual(approve_voices(project, defaults), 2)
        self.assertEqual(db.execute("SELECT profile FROM characters WHERE name='Bomber'").fetchone()[0], "Existing")
        key = ("0x073D",185)
        signature, data = project.voice_payload(key)
        self.assertTrue(Path(data["config"]["reference"]).is_file())
        self.assertEqual(data["config"]["transcript"], audition_text(project, "Ada"))
        self.assertEqual(project.enqueue([key, ("0x073F",24), ("0x0740",31)], skip_generated=True)[0], 1)
        worker = Worker(project.folder, ProductionBackend())
        try:
            wait_for("SELECT count(*) FROM clips", 1)
        finally:
            worker.stop.set()
            worker.thread.join(3)
        clip = db.execute("SELECT * FROM clips").fetchone()
        self.assertEqual(clip["signature"], signature)
        self.assertEqual(project.enqueue([key], skip_generated=True)[0], 0)
        approve(project, clip["id"])
        target = self.folder / "production-export"
        target.mkdir()
        self.assertEqual(export(project, target, speakers={"Other"})[0], 0)
        self.assertEqual(export(project, target, speakers={"Ada"})[0], 1)
        self.assertEqual(export(project, target)[0], 0)
        self.assertTrue((target / "073D_185.wav").is_file())
        replacement = db.execute("SELECT min(id) FROM jobs WHERE character='Ada' AND kind='audition'").fetchone()[0]
        self.assertEqual(approve_voices(project, [replacement], replace=True), 1)
        self.assertNotEqual(project.voice_payload(key)[0], signature)
        self.assertTrue(Path(data["config"]["reference"]).exists())
        self.assertTrue((project.folder / clip["path"]).is_file())

    def test_casting_reset_and_restore(self):
        from casting import RESEARCH, digest, reset, restore

        project = self.project
        db = project.db
        audio = self.folder / "player"
        audio.mkdir()
        tracked = audio / "073D_185.wav"
        changed = audio / "073D_111.wav"
        wav(tracked)
        wav(changed)
        clip = project.folder / "clips" / "saved.wav"
        clip.parent.mkdir()
        wav(clip)
        with db:
            db.execute("INSERT INTO characters(name, profile) VALUES ('Jim','My Jim')")
            db.execute("INSERT INTO profiles VALUES ('My Jim',?)", (json.dumps({"approved":True}),))
            db.executemany("INSERT INTO exports VALUES (?,?,?)", (
                (str(audio), tracked.name, digest(tracked)),
                (str(audio), changed.name, "previous digest"),
            ))
            db.execute("INSERT INTO jobs(kind,state) VALUES ('audition','generated')")
            db.execute("INSERT INTO clips(message_id,page_offset,path) VALUES ('0x073D',185,'clips/saved.wav')")
        project.settings(**{"paused":"1", "voice_design:Jim":"My direction", "casting_mismatch:Jim":"1"})
        prior, removed = reset(project)
        self.assertEqual(removed, 1)
        self.assertFalse(tracked.exists())
        self.assertTrue(changed.exists())
        self.assertTrue(clip.exists())
        self.assertTrue((prior / "clips" / clip.name).exists())
        self.assertEqual(db.execute("SELECT count(*) FROM clips").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
        config = json.loads(db.execute("SELECT config FROM profiles").fetchone()[0])
        self.assertEqual(config["description"], RESEARCH["Jim"]["prompt"])
        self.assertFalse(config["approved"])
        project.edit_pages([("0x073D",185)], text="This correction survives the casting restore.")
        restore(project, prior)
        self.assertTrue(tracked.exists())
        self.assertTrue(changed.exists())
        self.assertEqual(project.setting("voice_design:Jim"), "My direction")
        self.assertEqual(project.setting("casting_mismatch:Jim"), "1")
        self.assertEqual(project.page(("0x073D",185))["text"], "This correction survives the casting restore.")
        self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)
        self.assertTrue(json.loads(db.execute("SELECT config FROM profiles WHERE name='My Jim'").fetchone()[0])["approved"])

    def test_reference_only_backend_uses_embedding_without_transcript(self):
        from unittest.mock import Mock
        from audio import QwenBackend, SMALL_BASE

        source = self.folder / "laugh.wav"
        wav(source)
        backend = QwenBackend()
        model = Mock()
        model.generate_voice_clone.return_value = ([object()], 24000)
        backend.load = Mock(return_value=model)
        backend.write = Mock(return_value=1.0)
        destination = self.folder / "comparison.wav"
        self.assertEqual(backend.reference_only("Sample speech.", source, "cpu", SMALL_BASE, destination), 1.0)
        backend.load.assert_called_once_with(SMALL_BASE, "cpu")
        model.generate_voice_clone.assert_called_once_with(
            text="Sample speech.", language="English", ref_audio=str(source), x_vector_only_mode=True)
        self.assertIsNone(backend.prompt_key)
        self.assertEqual(self.project.db.execute("SELECT count(*) FROM profiles").fetchone()[0], 0)

    def test_reference_only_profile_drives_dialogue_queue(self):
        from unittest.mock import Mock
        from audio import QwenBackend, SMALL_BASE

        ref = self.folder / "original-reference.wav"
        wav(ref)
        config = {"reference": str(ref), "approved": True, "x_vector_only_mode": True, "model": SMALL_BASE}
        with self.project.db:
            self.project.db.execute("INSERT INTO profiles VALUES (?,?)", ("Experimental", json.dumps(config)))
            self.project.db.execute("UPDATE characters SET profile='Experimental' WHERE name='Ada'")
        key = ("0x073D", 185)
        self.assertEqual(self.project.enqueue([key]), (1, []))
        payload = json.loads(self.project.db.execute("SELECT payload FROM jobs").fetchone()[0])
        backend = QwenBackend()
        model = Mock()
        model.generate_voice_clone.return_value = ([object()], 24000)
        backend.load = Mock(return_value=model)
        backend.write = Mock(return_value=1.0)
        destination = self.folder / "output.wav"
        backend.generate(payload, destination)
        backend.load.assert_called_once_with(SMALL_BASE, "auto")
        model.generate_voice_clone.assert_called_once_with(
            text=payload["text"], language="English", ref_audio=str(ref), x_vector_only_mode=True)
        model.create_voice_clone_prompt.assert_not_called()
        config.pop("x_vector_only_mode")
        config["transcript"] = "Traditional transcript"
        with self.project.db:
            self.project.db.execute("UPDATE profiles SET config=?", (json.dumps(config),))
        backend.generate(self.project.voice_payload(key)[1], destination)
        model.create_voice_clone_prompt.assert_called_with(
            ref_audio=str(ref), ref_text="Traditional transcript", x_vector_only_mode=False)

    def test_shared_voice_assignment_preserves_profiles_and_other_jobs(self):
        from shared_voices import assign, presets

        groups = presets()
        self.assertIn("Mikau", groups["Zoras"])
        self.assertIn("Business Scrub #1", groups["Dekus"])
        self.assertNotIn("Tatl", groups["Great Fairies"])
        ref = self.folder / "shared.wav"
        wav(ref)
        db = self.project.db
        with db:
            db.execute("INSERT INTO profiles VALUES (?,?)", ("Shared", json.dumps(
                {"reference": str(ref), "transcript": "Example", "approved": True})))
            db.execute("INSERT INTO profiles VALUES (?,?)", ("Earlier", "{}"))
            db.execute("UPDATE characters SET profile='Earlier' WHERE name='Ada'")
            db.execute("INSERT INTO characters VALUES ('Zora','')")
            db.executemany("INSERT INTO jobs(character,kind,state) VALUES (?,'audition','queued')",
                           [("Ada",), ("Zora",), ("Unrelated",)])
        self.assertEqual(assign(self.project, ["Ada", "Zora"], "Shared", True), (2, 2))
        self.assertEqual(self.project.voice_payload(("0x073D",185))[1]["config"]["reference"], str(ref))
        self.assertEqual(db.execute("SELECT count(*) FROM profiles").fetchone()[0], 2)
        self.assertEqual(db.execute("SELECT character FROM jobs WHERE state='queued'").fetchone()[0], "Unrelated")
        self.assertTrue(self.project.undo())
        self.assertEqual(db.execute("SELECT profile FROM characters WHERE name='Ada'").fetchone()[0], "Earlier")

    def test_external_recording_and_selected_voice_pack(self):
        from voice_packs import import_recording, write_pack
        from zipfile import ZipFile

        source = self.folder / "recording.wav"
        wav(source)
        key = ("0x073D", 185)
        with self.assertRaises(ValueError):
            import_recording(self.project, ("0x073F", 24), source)
        first = import_recording(self.project, key, source)
        self.assertEqual(self.project.db.execute("SELECT approved FROM clips WHERE id=?", (first,)).fetchone()[0], 0)
        approve(self.project, first)
        second = import_recording(self.project, key, source)
        self.assertEqual(self.project.db.execute("SELECT id FROM clips WHERE approved=1").fetchone()[0], first)
        self.assertNotEqual(first, second)
        destination = self.folder / "pack.zip"
        self.assertEqual(write_pack(self.project, destination, speakers={"Ada"}, keys={key}), (1, []))
        with ZipFile(destination) as pack:
            self.assertEqual(set(pack.namelist()), {"073D_185.wav", "INSTALL.txt"})
            self.assertEqual(pack.read("073D_185.wav"), source.read_bytes())
        self.assertEqual(self.project.db.execute("SELECT count(*) FROM exports").fetchone()[0], 0)
        self.project.edit_pages([key], text="Changed text.")
        with self.assertRaises(ValueError):
            write_pack(self.project, self.folder / "stale.zip", keys={key})

    def test_import_edits_undo_and_reimport(self):
        first, second = ("0x073D", 111), ("0x073D", 185)
        self.assertFalse(eligible(self.project.page(first)))
        original = hashlib.sha256(self.source.read_bytes()).digest()
        self.project.edit_pages([first], speaker="Ada", classification="spoken", text="Revised.", reviewed=True)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).digest(), original)
        self.assertEqual(self.project.page(first)["original"], "Example first line.")
        fixture(self.source, revised=True)
        self.project.import_database(self.source)
        self.assertEqual(self.project.page(first)["text"], "Revised.")
        self.assertEqual(self.project.page(second)["text"], "Changed source.")
        self.project.merge("Ada", "Canonical Ada")
        self.assertEqual(self.project.page(first)["speaker"], "Canonical Ada")
        self.assertTrue(self.project.undo())
        self.assertEqual(self.project.page(first)["speaker"], "Ada")
        self.assertTrue(self.project.undo())
        self.assertFalse(eligible(self.project.page(first)))

    def test_queue_and_versioned_export(self):
        key = ("0x073D",185)
        reference = self.folder / "reference.wav"
        wav(reference)
        db = self.project.db
        with db:
            db.execute("INSERT INTO profiles VALUES (?,?)", ("Voice",json.dumps(
                {"reference": str(reference), "transcript": "Example", "approved": True})))
            db.execute("UPDATE characters SET profile='Voice' WHERE name='Ada'")
        self.project.settings(paused="1")
        count, skipped = self.project.enqueue([key, ("0x073D",111), ("0x073F",24), ("0x0740",31)])
        self.assertEqual((count, len(skipped)), (1,3))
        self.assertEqual(self.project.enqueue([key])[0],0)
        # Resuming after a restart resets an interrupted running row.
        with db:
            db.execute("UPDATE jobs SET state='running'")
        worker = Worker(self.project.folder, FakeBackend())
        self.addCleanup(worker.thread.join, 3)
        self.addCleanup(worker.stop.set)
        self.project.settings(paused="0")
        deadline = time.monotonic() + 5
        while db.execute("SELECT count(*) FROM clips").fetchone()[0] < 1 and time.monotonic() < deadline:
            time.sleep(0.05)
        clip = db.execute("SELECT * FROM clips").fetchone()
        self.assertIsNotNone(clip)
        target = self.folder / "player-audio"
        target.mkdir()
        self.assertEqual(export(self.project,target),(0,[]))
        approve(self.project,clip["id"])
        old = target / "073D_185.wav"
        old.write_bytes(b"previous")
        self.assertEqual(export(self.project,target)[0],0)
        self.assertEqual(old.read_bytes(),b"previous")
        self.assertEqual(export(self.project,target,replace=True)[0],1)
        self.assertAlmostEqual(validate(old),0.25)
        self.assertEqual(self.project.enqueue([key])[0],0)
        self.assertEqual(self.project.enqueue([key],regenerate=True)[0],1)
        deadline = time.monotonic() + 5
        while db.execute("SELECT count(*) FROM clips").fetchone()[0] < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(db.execute("SELECT count(*) FROM clips").fetchone()[0],2)
        self.assertEqual(db.execute("SELECT id FROM clips WHERE approved=1").fetchone()[0],clip["id"])
        self.project.edit_pages([key],text="Changed voice text.")
        self.assertIn("Outdated",export(self.project,target,replace=True)[1][0])
        self.project.edit_pages([key],classification="non_spoken",reviewed=False)
        self.assertEqual(export(self.project,target,replace=True)[0],0)
        from audio import retract_export
        exported = old.read_bytes()
        old.write_bytes(b"manually changed")
        with self.assertRaises(ValueError):
            retract_export(self.project, target, key)
        old.write_bytes(exported)
        self.assertEqual(retract_export(self.project, target, key), old.name)
        self.assertFalse(old.exists())
        self.assertEqual(db.execute("SELECT count(*) FROM clips").fetchone()[0], 2)

    def test_bulk_approval_guards_and_atomicity(self):
        from audio import approve_bulk, bulk_approval_candidates
        first, second = ("0x073D",111), ("0x073D",185)
        ref = self.folder / "reference.wav"
        wav(ref)
        db = self.project.db
        with db:
            db.execute("INSERT INTO profiles VALUES (?,?)", ("Voice",json.dumps(
                {"reference": str(ref), "transcript": "Example", "approved": True})))
            db.execute("UPDATE characters SET profile='Voice' WHERE name='Ada'")
        self.project.edit_pages([first],speaker="Ada",classification="spoken",reviewed=True)
        folder = self.project.folder / "clips"
        folder.mkdir()
        def insert(key, filename, seconds=0.25):
            with wave.open(str(folder / filename), "wb") as audio:
                audio.setparams((1, 2, 24000, 0, "NONE", ""))
                audio.writeframes(b"\x01\x00" * int(24000 * seconds))
            with db:
                return db.execute("""INSERT INTO clips(message_id,page_offset,signature,path,duration)
                    VALUES (?,?,?,?,?)""", (*key,self.project.voice_payload(key)[0],f"clips/{filename}",seconds)).lastrowid

        insert(first, "old.wav")
        latest = insert(first, "latest.wav")
        insert(second, "long.wav", 13)
        planned, skipped = bulk_approval_candidates(self.project, [first,second,("0x073F",24)])
        self.assertEqual(planned,[latest])
        self.assertEqual(sum(skipped.values()),2)
        valid = insert(second, "valid.wav")
        planned, _ = bulk_approval_candidates(self.project,[first,second])
        self.assertEqual(planned,[latest,valid])
        (folder / "valid.wav").unlink()
        with self.assertRaises(ValueError):
            approve_bulk(self.project,planned)
        self.assertEqual(db.execute("SELECT count(*) FROM clips WHERE approved=1").fetchone()[0],0)
        self.assertEqual(approve_bulk(self.project,[latest]),1)
        insert(first, "regeneration.wav")
        self.assertEqual(bulk_approval_candidates(self.project,[first]),([],{"Already approved":1}))

    def test_character_media_merge_undo_and_restore(self):
        import character_assets as media
        path = self.folder / "reference.wav"
        wav(path)
        media.add_reference(self.project, "Ada", path, "Laugh", "Local test recording")
        self.assertTrue(media.analyze(path).startswith("0.25 s"))
        ada = media.character(self.project, "Ada")
        snapshot = self.project.backup("manual")
        self.project.merge("Ada", "Canonical Ada")
        self.assertEqual(media.character(self.project, "Canonical Ada")["id"], ada["id"])
        self.assertEqual(self.project.db.execute("SELECT character_id FROM sound_references").fetchone()[0], ada["id"])
        self.assertTrue(self.project.undo())
        self.project.merge("Ada", "Merged")
        self.project.restore(snapshot)
        self.assertEqual(media.character(self.project, "Ada")["id"], ada["id"])
        self.assertEqual(self.project.db.execute("SELECT COUNT(*) FROM sound_references").fetchone()[0], 1)

    def test_portrait_crop_preserves_identity(self):
        import character_assets as media
        from PIL import Image
        path = self.folder / "portrait.png"
        Image.new("RGB", (100, 60), "blue").save(path)
        media.save_image(self.project, "Ada", path, "Original test artwork")
        original = media.character(self.project, "Ada")
        media.save_image(self.project, "Ada", path, "Original test artwork", (10, 10, 60, 40))
        cropped = media.character(self.project, "Ada")
        self.assertEqual(original["id"], cropped["id"])
        with Image.open(media.local_path(self.project, cropped["portrait"])) as picture:
            self.assertEqual(picture.size, (50, 30))

    def test_invalid_filename_is_rejected(self):
        with sqlite3.connect(self.source) as db:
            db.execute("UPDATE pages SET expected_wav_filename='../bad.wav' WHERE page_offset=111")
        with self.assertRaises(ValueError):
            self.project.import_database(self.source)
        self.assertIsNotNone(self.project.page(("0x073D",111)))

    def test_pronunciations(self):
        self.assertEqual(pronounced("Termina, TERMina Field, Terminal", "Termina=Termee-na\nTermina Field=the field"),
                         "Termee-na, the field, Terminal")

    @unittest.skipUnless(os.name == "nt" or os.environ.get("DISPLAY"), "Tk display unavailable")
    def test_tk_smoke(self):
        from studio import Studio
        app = Studio(self.folder / "gui")
        try:
            app.project.import_database(self.source)
            app.refresh()
            app.update()
            self.assertEqual(len(app.pages.get_children()),4)
            app.search.set("East Clock Town")
            app.refresh_pages()
            self.assertEqual(len(app.pages.get_children()),4)
            app.search.set("Example sign")
            app.refresh_pages()
            self.assertEqual(len(app.pages.get_children()),1)
            app.search.set("")
            app.filter.set("Needs review")
            app.refresh_pages()
            self.assertEqual(len(app.pages.get_children()),2)
            app.tabs.select(1)
            app.update()
            app.tabs.select(2)
            app.poll()
            app.update()
        finally:
            app.close()
            app.worker.thread.join(2)
