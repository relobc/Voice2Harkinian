"""Production controls for the existing Studio project."""

import json
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import production
import casting
from shared_voices import open_shared_voices
from audio import validate
from character_assets import character
from project import eligible
import voice_cast


class ProductionTab:
    def __init__(self, app, parent):
        self.app = app
        self.project = app.project
        self.summary = ttk.Label(parent, wraplength=1100)
        self.summary.pack(fill="x", pady=5)
        ttk.Label(parent, text="1  Prepare cast   →   2  Queue auditions   →   3  Approve voices   →   "
                              "4  Queue dialogue   →   5  Review and export").pack(anchor="w")
        self.variations = tk.StringVar(value="2")
        self.name = ""
        self.automatic = tk.BooleanVar()
        self.play_timer = None
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=5)
        ttk.Label(row, text="Variations").pack(side="left")
        ttk.Combobox(row, textvariable=self.variations, values=(1, 2, 3, 5), width=3,
                     state="readonly").pack(side="left", padx=5)
        self.buttons(row, (
            ("Prepare cast drafts", self.prepare),
            ("Shared voices", lambda: open_shared_voices(app)),
            ("Queue missing auditions", lambda: self.queue(False)),
            ("Queue selected", lambda: self.queue(True)),
            ("Regenerate selected", lambda: self.queue(True, True)),
            ("Start / resume queue", lambda: app.pause(False)),
        ))
        casting_bar = ttk.Frame(parent)
        casting_bar.pack(fill="x", pady=3)
        self.buttons(casting_bar, (
            ("Casting research", self.research_card),
            ("Install directions", self.install_directions),
            ("Queue outdated voices", self.queue_outdated),
            ("Flag mismatch", self.flag_mismatch),
            ("Queue mismatches", self.queue_mismatches),
            ("Reset voice casting", self.reset_casting),
            ("Restore cast backup", self.restore_casting),
        ))
        body = ttk.Panedwindow(parent, orient="horizontal")
        body.pack(fill="both", expand=True)
        left, right = ttk.Frame(body), ttk.Frame(body, padding=6)
        body.add(left, weight=2)
        body.add(right, weight=3)
        self.cast = app.table(left, ("Character", "Pages", "Auditions", "Voice"), (150, 55, 65, 100),
                              selection="extended", height=14)
        self.cast.bind("<<TreeviewSelect>>", lambda _: app.guard(self.show))
        self.cast.bind("<Control-a>", self.select_all)
        self.portrait = ttk.Label(right)
        self.portrait.pack(anchor="w")
        self.detail = ttk.Label(right, wraplength=550, justify="left")
        self.detail.pack(fill="x", pady=6)
        self.versions = app.table(right, ("Audition", "Status", "Quality flags"), (65, 100, 320), height=5)
        row = ttk.Frame(right)
        row.pack(fill="x", pady=5)
        self.buttons(row, (("Play", self.play), ("Reject", self.reject), ("Set default", self.default),
                           ("Edit description", self.edit),
                           ("Approve and next", self.approve), ("Next pending", self.next)))
        ttk.Checkbutton(right, text="Play variations in sequence", variable=self.automatic).pack(anchor="w")
        for sequence, action in (("<space>", self.play), ("<Return>", self.approve),
                                 ("<Right>", self.forward), ("<Left>", self.previous), ("<Control-Right>", self.next)):
            self.versions.bind(sequence, lambda event, fn=action: self.shortcut(fn))
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=5)
        self.buttons(row, (("Approve selected defaults", lambda: self.bulk(False)),
                           ("Replace selected voices", lambda: self.bulk(False, True)),
                           ("Approve all pending defaults", lambda: self.bulk(True)),
                           ("Queue selected dialogue", lambda: self.dialogue("selected")),
                           ("Queue all approved dialogue", lambda: self.dialogue("all")),
                           ("Queue missing", lambda: self.dialogue("missing"))))
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=5)
        self.buttons(row, (("Queue outdated", lambda: self.dialogue("Outdated")),
                           ("Retry failed", self.retry), ("Queue by location", lambda: self.dialogue("location")),
                           ("Review flags", self.flags), ("Approve passing clips", self.approve_clips),
                           ("Export selected", self.export_selected),
                           ("Export all approved clips", app.export_audio)))
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=4)
        self.buttons(row, (("Export intro pack ZIP", lambda: self.app.export_pack(
            speakers={"Tatl", "Tael", "Skull Kid"}, name="Dawn of the First Day - Intro Pack")),
                           ("Export selected characters ZIP", self.export_selected_pack)))

    def export_selected_pack(self):
        names = set(self.cast.selection())
        if not names:
            raise ValueError("Select characters first.")
        self.app.export_pack(speakers=names)

    def research_card(self):
        if not self.name:
            raise ValueError("Select a character.")
        name = self.name
        record = casting.research(self.project, name)
        if not record:
            raise ValueError("This character does not have a bundled research record.")
        popup = tk.Toplevel(self.app)
        popup.title(f"Casting research · {name}")
        portrait = self.app.gallery.img(name, 64)
        label = ttk.Label(popup, image=portrait, text=name, compound="left")
        label.image = portrait
        label.pack(anchor="w", padx=8, pady=5)
        ttk.Label(popup, text="Edit the fields below. The prompt applies to future auditions.").pack(anchor="w", padx=8)
        editor = self.app.text_box(popup, 24)
        editor.pack(fill="both", expand=True, padx=8)
        self.app.content(editor, json.dumps(record, ensure_ascii=False, indent=2))

        def save():
            edited = json.loads(editor.get("1.0", "end-1c"))
            if (not isinstance(edited, dict) or not isinstance(edited.get("prompt"), str)
                    or not edited["prompt"].strip()):
                raise ValueError("The casting record must contain a non-empty prompt.")
            self.project.settings(**{"casting_research:" + name: json.dumps(edited, ensure_ascii=False),
                                     "voice_design:" + name: edited["prompt"].strip()})
            popup.destroy()
            self.refresh()

        self.app.button(popup, "Save casting direction", save).pack(anchor="w", padx=8, pady=5)

    def install_directions(self):
        self.prepare()
        count = casting.install_directions(self.project, self.configs)
        self.app.status.set(f"Installed {count} researched directions for future auditions.")
        self.refresh()

    def queue_outdated(self):
        self.install_directions()
        names = casting.outdated(self.project)
        self.queue_casting(names)

    def flag_mismatch(self):
        row = self.chosen()
        self.project.settings(**{"casting_mismatch:" + row["character"]: str(row["id"])})
        self.app.status.set(f"Flagged {row['character']} for recasting.")

    def queue_mismatches(self):
        names = [name for name in self.configs if self.project.setting("casting_mismatch:" + name)]
        count = self.queue_casting(names)
        if count:
            with self.project.db:
                self.project.db.executemany("DELETE FROM settings WHERE key=?",
                                            [("casting_mismatch:" + name,) for name in names])

    def queue_casting(self, names):
        casting.install_directions(self.project, names)
        self.app.pause(True)
        count = production.queue_auditions(self.project, names, int(self.variations.get()), True)
        self.app.status.set(f"Queued {count} auditions. Start / resume when ready.")
        return count

    def require_idle(self):
        self.app.pause(True)
        if (self.app.worker.preview_busy or self.project.db.execute(
                "SELECT 1 FROM jobs WHERE state='running' LIMIT 1").fetchone()):
            raise ValueError("The queue is paused. Wait for the current clip to finish, then try again.")

    def reset_casting(self):
        if not messagebox.askyesno("Reset voice casting",
                "Back up voice work, clear active voices and job history, and remove verified Studio exports? "
                "Fresh auditions will be queued and paused. Dialogue and character records will be retained.",
                parent=self.app):
            return
        self.require_idle()
        folder, removed = casting.reset(self.project)
        names = [row["name"] for row in production.cast(self.project)]
        queued = production.queue_auditions(self.project, names, int(self.variations.get()))
        self.app.jobs_cache = None
        self.app.samples.clear()
        self.app.auditions.delete(*self.app.auditions.get_children())
        self.app.load_profile()
        self.app.refresh()
        messagebox.showinfo("Casting reset complete",
                            f"Backed up to {folder}\n\n"
                            f"Removed {removed} tracked exports. Queued {queued} auditions, paused.",
                            parent=self.app)

    def restore_casting(self):
        path = filedialog.askdirectory(parent=self.app, title="Select a casting backup",
                                       initialdir=self.project.folder / "casting-backups")
        if not path or not messagebox.askyesno("Restore casting backup",
                "Back up the current cast and restore the chosen cast, jobs and verified exports?",
                parent=self.app):
            return
        from pathlib import Path
        self.require_idle()
        backup = casting.restore(self.project, Path(path))
        self.app.jobs_cache = None
        self.app.samples.clear()
        self.app.auditions.delete(*self.app.auditions.get_children())
        self.app.load_profile()
        self.app.refresh()
        self.app.status.set(f"Restored casting. The displaced cast is saved in {backup.name}.")

    def buttons(self, row, entries):
        for label, action in entries:
            self.app.button(row, label, action).pack(side="left", padx=(0, 4))

    def select_all(self, _):
        self.cast.selection_set(self.cast.get_children())
        return "break"

    def shortcut(self, action):
        self.app.guard(action)
        return "break"

    def refresh(self):
        selected = self.cast.selection()
        rows = production.cast(self.project)
        self.configs = {r["name"]: json.loads(r["config"] or "{}") for r in rows}
        counts = dict(self.project.db.execute("""SELECT character,count(*) FROM jobs
            WHERE kind='audition' AND state='generated' AND decision!='rejected' GROUP BY character"""))
        self.cast.delete(*self.cast.get_children())
        pending = []
        for item in rows:
            name = item["name"]
            config = self.configs[name]
            count = counts.get(name, 0)
            state = "Approved" if config.get("approved") else "Review" if count else "Draft"
            if state == "Review":
                pending.append(name)
            self.cast.insert("", "end", iid=name, values=(name, item["pages"], count, state))
        self.pending = pending
        eligible_pages = {}
        for page in self.project.db.execute("SELECT * FROM dialogue"):
            if eligible(page):
                eligible_pages.setdefault(page["speaker"], []).append((page["message_id"], page["page_offset"]))
        complete = sum(all(self.app.audio_states.get(key) in ("Generated", "Approved") for key in keys)
                       for keys in eligible_pages.values())
        self.cast.selection_set([n for n in selected if n in self.configs])
        self.show()
        flags = self.project.db.execute("SELECT count(*) FROM jobs WHERE state='generated' AND flags!=''").fetchone()[0]
        exports = self.project.db.execute("SELECT count(*) FROM exports").fetchone()[0]
        descriptions = sum(bool(c.get("description")) for c in self.configs.values())
        approved = sum(bool(c.get("approved")) for c in self.configs.values())
        self.summary.configure(text=f"{len(rows)} characters · {descriptions} descriptions · "
                               f"{len(set(counts) & self.configs.keys())} auditioned · {len(pending)} awaiting review · "
                               f"{sum(not c.get('approved') and n not in counts for n,c in self.configs.items())} need auditions · "
                               f"{approved} approved voices · {complete} characters with all eligible dialogue generated · "
                               f"{flags} flagged jobs · {exports} tracked exports")

    def prepare(self):
        count = voice_cast.install(self.project, include_new=True)
        self.app.status.set(f"Prepared {count} voice drafts.")
        self.app.refresh()

    def show(self, _=None):
        selected = self.cast.selection()
        if not selected:
            self.name = ""
            self.versions.delete(*self.versions.get_children())
            self.detail.configure(text="")
            self.portrait.configure(text="", image="")
            return
        name = selected[0]
        changed = name != self.name
        self.name = name
        config = self.configs[name]
        data = character(self.project, name)
        portrait = self.app.gallery.img(name, 64)
        self.portrait.configure(image=portrait, text=name, compound="left")
        self.portrait.image = portrait
        self.detail.configure(text="\n".join(filter(None, (
            data["description"] if data else "", self.project.setting("voice_design:" + name, config.get("description", "")),
            "Approved voice" if config.get("approved") else "Approval pending"))))
        previous = self.versions.selection()
        self.available = {str(r["id"]): r for r in self.project.db.execute("""SELECT * FROM jobs
            WHERE kind='audition' AND character=? AND state='generated' ORDER BY id DESC""", (name,))}
        self.versions.delete(*self.versions.get_children())
        for key, row in self.available.items():
            state = ("Approved" if config.get("production_audition") == row["id"] else
                     row["decision"] or ("Ready" if json.loads(row["payload"])["description"] ==
                     self.project.setting("voice_design:" + name, config.get("description", "")).strip() else "Earlier direction"))
            self.versions.insert("", "end", iid=key, values=(key, state, row["flags"]))
        if self.available:
            self.versions.selection_set(previous[0] if not changed and previous and
                                        previous[0] in self.available else next(iter(self.available)))
        if changed and self.play_timer is not None:
            self.app.after_cancel(self.play_timer)
            self.play_timer = None
        if changed and self.automatic.get() and self.available:
            self.app.guard(self.play)

    def queue(self, selected, regenerate=False):
        names = self.cast.selection() if selected else tuple(self.configs)
        if not names:
            raise ValueError("Select characters first.")
        self.prepare()
        self.app.pause(True)
        count = production.queue_auditions(self.project, names, int(self.variations.get()), regenerate)
        self.app.status.set(f"Queued {count} auditions. Click Start / resume queue when ready.")

    def chosen(self):
        items = self.versions.selection()
        if not items:
            raise ValueError("Select a generated audition.")
        return self.available[items[0]]

    def play(self):
        if self.play_timer is not None:
            self.app.after_cancel(self.play_timer)
            self.play_timer = None
        row = self.chosen()
        path = production.audition_path(self.project, row["result"])
        self.app.play_file(path)
        if self.automatic.get():
            self.play_timer = self.app.after(int(validate(path)*1000)+150, self.play_next)

    def play_next(self):
        self.play_timer = None
        if not self.automatic.get():
            return
        key = self.versions.next(self.versions.selection()[0]) if self.versions.selection() else ""
        if key:
            self.versions.selection_set(key)
            self.app.guard(self.play)
        else:
            self.next(wrap=False)

    def previous(self):
        items = self.versions.selection()
        key = self.versions.prev(items[0]) if items else ""
        if key:
            self.versions.selection_set(key)

    def next(self, wrap=True):
        remaining = [n for n in self.pending if n != self.name]
        order = list(self.cast.get_children())
        after = order.index(self.name) if self.name in order else -1
        name = next((n for n in order[after+1:] if n in remaining), remaining[0] if remaining and wrap else "")
        if name:
            self.cast.selection_set(name)
            self.cast.see(name)

    def forward(self):
        items = self.versions.selection()
        item = self.versions.next(items[0]) if items else ""
        if item:
            self.versions.selection_set(item)

    def default(self):
        row = self.chosen()
        if row["flags"] or row["decision"] == "rejected":
            raise ValueError("Choose an audition without quality flags or rejection.")
        with self.project.db:
            self.project.db.execute("UPDATE jobs SET decision='' WHERE kind='audition' AND character=? AND decision='Default'",
                                    (self.name,))
            self.project.db.execute("UPDATE jobs SET decision='Default' WHERE id=?", (row["id"],))
        self.show()

    def reject(self):
        row = self.chosen()
        if self.configs[self.name].get("production_audition") == row["id"]:
            raise ValueError("Approve a replacement before rejecting the active reference.")
        with self.project.db:
            self.project.db.execute("UPDATE jobs SET decision='rejected' WHERE id=?", (row["id"],))
        self.refresh()
        self.show()

    def edit(self):
        if not self.name:
            raise ValueError("Select a character.")
        name = self.name
        config = self.configs[name].copy()
        desc = simpledialog.askstring("Voice design", "Original voice description",
                                      initialvalue=self.project.setting("voice_design:" + name, config.get("description", "")), parent=self.app)
        if not desc or not desc.strip():
            return
        self.project.settings(**{"voice_design:" + name: desc.strip()})
        self.app.status.set("Saved design description for future auditions.")
        self.refresh()
        self.show()

    def approve(self):
        row = self.chosen()
        replacing = bool(self.configs[self.name].get("approved"))
        if replacing and not messagebox.askyesno("Replace approved voice",
                "Save a new voice version and mark earlier dialogue audio outdated?", parent=self.app):
            return
        production.approve_voices(self.project, [row["id"]], replacing)
        self.app.refresh()
        self.next()

    def bulk(self, all_pending, replace=False):
        selection = self.pending if all_pending else self.cast.selection()
        defaults = []
        for name in selection:
            config = self.configs[name]
            if config.get("approved") and not replace:
                continue
            row = self.project.db.execute("""SELECT id FROM jobs WHERE kind='audition' AND character=?
                AND state='generated' AND flags='' AND decision!='rejected'
                AND json_extract(payload,'$.description')=? ORDER BY (decision='Default') DESC,id DESC LIMIT 1""",
                (name, self.project.setting("voice_design:" + name, config.get("description", "")).strip())).fetchone()
            if row and row[0] != config.get("production_audition"):
                defaults.append(row[0])
        if defaults and messagebox.askyesno("Approve default auditions",
                f"Approve the designated or newest passing variation for {len(defaults)} characters?", parent=self.app):
            production.approve_voices(self.project, defaults, replace=replace)
            self.app.refresh()
        elif not defaults:
            raise ValueError("No passing current auditions in this selection.")

    def dialogue(self, mode):
        db = self.project.db
        selected = set(self.cast.selection())
        if mode == "selected" and not selected:
            raise ValueError("Select characters first.")
        location = ""
        if mode == "location":
            location = simpledialog.askstring("Queue by location", "Location text in dialogue context",
                                              parent=self.app)
            if not location:
                return
        keys = []
        for row in db.execute("SELECT * FROM dialogue ORDER BY speaker,message_id,page_number"):
            if not eligible(row) or not self.configs.get(row["speaker"], {}).get("approved"):
                continue
            key = (row["message_id"], row["page_offset"])
            state = self.app.audio_states.get(key)
            if ((mode == "selected" and row["speaker"] not in selected)
                    or (mode == "missing" and state is not None)
                    or (mode == "Outdated" and state != mode)
                    or (location and location.casefold() not in (row["context"] or "").casefold())):
                continue
            keys.append(key)
        self.app.pause(True)
        count, skipped = self.project.enqueue(keys, skip_generated=True)
        self.app.status.set(f"Queued {count} dialogue pages · {len(skipped)} skipped. Click Start / resume queue.")

    def retry(self):
        self.app.pause(True)
        db = self.project.db
        failed = db.execute("""SELECT * FROM jobs WHERE state='failed' AND kind='dialogue'
            ORDER BY id DESC""").fetchall()
        keys = list(dict.fromkeys((r["message_id"], r["page_offset"]) for r in failed))
        count, _ = self.project.enqueue(keys, skip_generated=True)
        with db:
            updated = db.execute("""UPDATE jobs SET state='queued',error='' WHERE kind='audition'
                AND state='failed'""").rowcount
        self.app.status.set(f"Queued {count} dialogue and {updated} audition retries. Resume when ready.")

    def approve_clips(self):
        from audio import approve_bulk, bulk_approval_candidates

        keys = [key for key, state in self.app.audio_states.items() if state == "Generated"]
        candidates, skipped = bulk_approval_candidates(self.project, keys)
        if not candidates:
            raise ValueError("No current unapproved clips passed the audio checks.")
        if messagebox.askyesno("Approve generated clips",
                f"Approve {len(candidates)} clips? {sum(skipped.values())} require review.", parent=self.app):
            approve_bulk(self.project, candidates)
            self.app.refresh()

    def export_selected(self):
        names = set(self.cast.selection())
        if not names:
            raise ValueError("Select characters first.")
        self.app.export_audio(names)

    def flags(self):
        popup = tk.Toplevel(self.app)
        popup.title("Generated audio quality flags")
        table = self.app.table(popup, ("Character", "Page / job", "Flags"), (180, 130, 300))
        rows = {}
        for r in self.project.db.execute("""SELECT * FROM jobs WHERE flags!='' AND state='generated'
                ORDER BY id DESC"""):
            key = str(r["id"])
            rows[key] = r
            label = f"{r['message_id']}/{r['page_offset']}" if r["kind"] == "dialogue" else f"Audition {key}"
            table.insert("", "end", iid=key, values=(r["character"], label, r["flags"]))

        def play_flag():
            if not table.selection():
                raise ValueError("Select a flagged recording.")
            row = rows[table.selection()[0]]
            if row["kind"] == "audition":
                path = production.audition_path(self.project, row["result"])
            else:
                from audio import version_path
                if not row["result"]:
                    raise ValueError("This job has no saved clip path.")
                path = version_path(self.project, row["result"])
            self.app.play_file(path)

        def regenerate():
            if not table.selection():
                raise ValueError("Select a flagged recording.")
            row = rows[table.selection()[0]]
            self.app.pause(True)
            if row["kind"] == "audition":
                count = production.queue_auditions(self.project, [row["character"]], 1, True)
            else:
                count, _ = self.project.enqueue([(row["message_id"], row["page_offset"])], True)
            self.app.status.set(f"Queued {count} replacements. Resume when ready.")

        bar = ttk.Frame(popup)
        bar.pack(fill="x", padx=6, pady=6)
        self.buttons(bar, (("Play flagged recording", play_flag), ("Queue replacement", regenerate)))
