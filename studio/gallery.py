"""Character gallery, portrait editing, and source-audio review."""
import json
from pathlib import Path
import sys
import webbrowser
import tkinter as tk
from tkinter import filedialog, simpledialog, ttk

import character_assets as assets
import npc_references


class Gallery:
    def __init__(self, app, parent):
        self.app, self.project = app, app.project
        self.search = tk.StringVar()
        self.filter = tk.StringVar(value="All characters")
        header = ttk.Frame(parent)
        header.pack(fill="x", pady=6)
        ttk.Label(header, text="Find a character").pack(side="left")
        ttk.Entry(header, textvariable=self.search).pack(side="left", fill="x", expand=True, padx=8)
        filter_box = ttk.Combobox(header, textvariable=self.filter, state="readonly", width=22,
                                  values=("All characters", "Voice approved", "Voice missing", "Complete", "Incomplete"))
        filter_box.pack(side="right")
        filter_box.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        self.search.trace_add("write", lambda *_: self.refresh())
        self.tree = app.table(parent, ("Pages", "Approved %", "Voice profile"), (85, 100, 210))
        self.tree.configure(show="tree headings", style="Gallery.Treeview")
        ttk.Style().configure("Gallery.Treeview", rowheight=57)
        self.tree.heading("#0", text="Character")
        self.tree.column("#0", width=250, minwidth=150)
        self.tree.bind("<Double-1>", lambda _: app.guard(self.open_character))
        actions = ttk.Frame(parent)
        actions.pack(fill="x", pady=7)
        app.button(actions, "Open character profile", self.open_character, True).pack(side="left")
        app.button(actions, "Reference library", lambda: self.library("")).pack(side="left", padx=7)
        app.button(actions, "Online NPC catalog", lambda: self.catalog("")).pack(side="left")
        self.rows = []

    def img(self, name, size):
        record = assets.character(self.project, name)
        if record and record["portrait"]:
            path = assets.local_path(self.project, record["portrait"])
            try:
                from PIL import Image, ImageOps, ImageTk
                with Image.open(path) as image:
                    tile = ImageOps.contain(image, (size, size))
                    return ImageTk.PhotoImage(tile, master=self.app)
            except (ImportError, OSError, tk.TclError):
                pass
        image = tk.PhotoImage(width=size, height=size, master=self.app)
        image.put("#29384c", to=(0, 0, size, size))
        image.put("#71869f", to=(size//3, size//5, size*2//3, size//2))
        image.put("#71869f", to=(size//4, size*3//5, size*3//4, size*4//5))
        return image

    def refresh(self, rows=None):
        if rows is not None:
            self.rows = rows
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        self.images = {}
        needle = self.search.get().casefold().strip()
        mode = self.filter.get()
        for name, pages, total, approved, voice, ready in self.rows:
            complete = bool(total and approved == total)
            if (needle not in name.casefold()
                    or mode == "Voice approved" and not ready
                    or mode == "Voice missing" and ready
                    or mode == "Complete" and not complete
                    or mode == "Incomplete" and complete):
                continue
            self.images[name] = self.img(name, 44)
            rate = f"{approved / total:.0%}" if total else "0%"
            self.tree.insert("", "end", iid=name, text=name, image=self.images[name],
                             values=(pages, rate, voice or "—"))
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])

    def open_character(self):
        selected = self.tree.selection()
        if not selected:
            raise ValueError("Select a character in the gallery.")
        self.profile(selected[0])

    def profile(self, name):
        app, project = self.app, self.project
        record = assets.character(project, name)
        win = tk.Toplevel(app)
        win.title(name)
        win.geometry("820x660")
        body = ttk.Frame(win, padding=14)
        body.pack(fill="both", expand=True)
        hero = ttk.Frame(body)
        hero.pack(fill="x")
        photo = self.img(name, 128)
        portrait = ttk.Label(hero, image=photo)
        portrait.image = photo
        portrait.pack(side="left", padx=(0, 16))
        stats = next((row for row in self.rows if row[0] == name), (name, 0, 0, 0, "", False))
        ttk.Label(hero, text=f"{name}\n{stats[1]} pages · {stats[3]} / {stats[2]} approved clips\n"
                            f"Voice profile: {stats[4] or 'unassigned'}").pack(anchor="w", pady=10)
        ttk.Label(hero, text=f"Portrait source: {(record and record['portrait_source']) or '—'}",
                  wraplength=605).pack(anchor="w")
        controls = ttk.Frame(body)
        controls.pack(fill="x", pady=8)

        def reopen():
            win.destroy()
            app.refresh()
            self.profile(name)

        def import_portrait():
            file = filedialog.askopenfilename(parent=win, filetypes=[("Portrait", "*.png *.jpg *.jpeg *.webp *.bmp")])
            if not file:
                return
            source = simpledialog.askstring("Portrait source", "Source and reuse restrictions", parent=win)
            if source:
                assets.save_image(project, name, file, source)
                reopen()

        def crop():
            if not record or not record["portrait"]:
                raise ValueError("Import a portrait first.")
            from PIL import Image
            path = assets.local_path(project, record["portrait"])
            with Image.open(path) as image:
                width, height = image.size
            coords = simpledialog.askstring("Crop cached portrait",
                f"Enter left, top, right, bottom within {width} × {height} pixels.",
                initialvalue=f"0,0,{width},{height}", parent=win)
            if coords:
                box = tuple(map(int, coords.split(",")))
                if len(box) != 4:
                    raise ValueError("Enter four comma-separated coordinates.")
                assets.save_image(project, name, path, record["portrait_source"], box)
                reopen()

        def remove():
            with project.edit():
                project.db.execute("UPDATE character_media SET portrait='',portrait_source='' WHERE name=?", (name,))
            reopen()

        for label, action in (("Import portrait", import_portrait), ("Crop portrait", crop),
                              ("Remove portrait", remove), ("Sound references", lambda: self.library(name))):
            app.button(controls, label, action).pack(side="left", padx=(0, 6))
        location_candidates = set()
        for row in project.db.execute("SELECT context FROM dialogue WHERE speaker=?", (name,)):
            try:
                location_candidates.update(item["area"] for item in json.loads(row[0] or "[]")
                                           if isinstance(item, dict) and item.get("area") and item.get("speaker") == name)
            except (TypeError, ValueError):
                continue
        ttk.Label(body, text="Locations from matching dialogue: " + (", ".join(sorted(location_candidates)) or "—"),
                  wraplength=770).pack(anchor="w")
        fields = {}
        for field, title, height in (("description", "Character notes", 3), ("locations", "Confirmed locations", 2),
                                     ("pronunciation", "Character pronunciations (name=replacement)", 3)):
            ttk.Label(body, text=title).pack(anchor="w", pady=(6, 0))
            fields[field] = app.text_box(body, height)
            fields[field].pack(fill="x")
            app.content(fields[field], record[field] if record else "")

        def save():
            data = [fields[field].get("1.0", "end-1c").strip() for field in fields]
            from audio import pronounced
            pronounced("", data[2])
            with project.edit():
                key = assets.identity(project, name)["id"]
                project.db.execute("UPDATE character_media SET description=?,locations=?,pronunciation=? WHERE id=?",
                                   (*data, key))
            app.status.set(f"Saved character notes for {name}.")

        def dialogue():
            win.destroy()
            app.speaker = name
            app.search.set("")
            app.filter.set("All pages")
            app.tabs.select(0)
            app.refresh()

        def voice():
            if stats[4]:
                app.voice_name.set(stats[4])
                app.load_profile()
            else:
                app.voice_name.set(name)
                app.load_profile()
            win.destroy()
            app.tabs.select(1)

        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=8)
        for label, action in (("Save notes", save), ("Browse dialogue / previews", dialogue), ("Design or edit voice", voice)):
            app.button(actions, label, action).pack(side="left", padx=(0, 6))

    def catalog(self, name, on_import=None):
        app, project = self.app, self.project
        win = tk.Toplevel(app)
        win.title("Majora's Mask NPC sound catalog")
        win.geometry("1050x560")
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        search = tk.StringVar(value=name)
        controls = ttk.Frame(body)
        controls.pack(fill="x", pady=(0, 8))
        ttk.Label(controls, text="Find character or sample").pack(side="left")
        ttk.Entry(controls, textvariable=search).pack(side="left", fill="x", expand=True, padx=8)
        rows = npc_references.catalog_rows()
        indexed = {row["filename"]: row for row in rows}
        table = app.table(body, ("Character", "Sound", "Kind", "Local status", "File"),
                          (180, 160, 135, 105, 260), selection="extended")

        def refresh(*_):
            attached = {r[0].split(" · ", 1)[0] for r in project.db.execute("SELECT source FROM sound_references")}
            needle = search.get().strip().casefold()
            table.delete(*table.get_children())
            for row in sorted(rows, key=lambda r: (r["character"], r["filename"])):
                if needle and not any(needle in field.casefold() for field in row.values()):
                    continue
                status = "Imported" if npc_references.url(row) in attached else "Online"
                table.insert("", "end", iid=row["filename"], values=(
                    row["character"], row["title"], row["kind"], status, row["filename"]))

        def selection():
            selected = table.selection()
            if not selected:
                raise ValueError("Select a catalog sound first.")
            return [indexed[key] for key in selected]

        def links():
            win.clipboard_clear()
            win.clipboard_append("\n".join(npc_references.url(row) for row in selection()))
            info.configure(text="Copied selected WAV links.")

        def import_wavs():
            folder = filedialog.askdirectory(parent=win, title="Choose the folder containing your catalog WAVs")
            if not folder:
                return
            stats, errors = npc_references.import_folder(project, folder)
            info.configure(text=f"{stats['imported']} imported ({stats['unassigned']} unassigned) · "
                           f"{stats['duplicates']} already imported · {stats['effects']} effects skipped · "
                           f"{stats['unrecognized']} unrecognized · {len(errors)} invalid files")
            if errors:
                from tkinter import messagebox
                messagebox.showwarning("Some WAVs were skipped", "\n".join(errors[:12]), parent=win)
            if on_import:
                on_import()
            refresh()

        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=6)
        for label, action in (
            ("Open selected WAV", lambda: webbrowser.open(npc_references.url(selection()[0]))),
            ("Copy selected links", links),
            ("Open source catalog", lambda: webbrowser.open(npc_references.BASE_URL)),
            ("Bulk import WAV folder", import_wavs),
        ):
            app.button(actions, label, action, label.startswith("Bulk")).pack(side="left", padx=(0, 6))
        info = ttk.Label(body, text="Source: HelpTheWretched / Zelda Sounds. Import WAVs using their original filenames.",
                         wraplength=1000)
        info.pack(anchor="w")
        search.trace_add("write", refresh)
        refresh()

    def library(self, name):
        app, project = self.app, self.project
        win = tk.Toplevel(app)
        win.title(f"Sound references · {name or 'All characters'}")
        win.geometry("900x490")
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        table = app.table(body, ("Sound", "Character", "Seconds", "Source / restrictions"), (230, 160, 70, 350))
        pilot = {"Happy Mask Salesman": "Source lead: NA_SE_VO_OMVO00 (0x697D), an En_Osn animation cue.",
                 "Bomber": "Source lead: NA_SE_EV_BOMBERS_SHOT_BREATH (0x292E), Jim's blowgun breath. Confirm the specific speaker by listening.",
                 "Jim": "Source lead: NA_SE_EV_BOMBERS_SHOT_BREATH (0x292E), En_Bomjima's blowgun breath."}
        if name in pilot:
            ttk.Label(body, text=pilot[name], wraplength=840).pack(anchor="w", pady=4)
        stats = ttk.Label(body, text="", wraplength=840)
        stats.pack(anchor="w", pady=7)

        def refresh():
            table.delete(*table.get_children())
            for row in project.db.execute("""SELECT r.*,m.name FROM sound_references r
                    LEFT JOIN character_media m ON m.id=r.character_id
                    WHERE ?='' OR m.name=? ORDER BY r.title""", (name, name)):
                table.insert("", "end", iid=row["id"], values=(row["title"], row["name"] or "Unassigned",
                                                             f"{row['duration']:.2f}", row["source"]))

        def selected():
            selection = table.selection()
            if not selection:
                raise ValueError("Select a WAV reference first.")
            return project.db.execute("SELECT * FROM sound_references WHERE id=?", (selection[0],)).fetchone()

        def add():
            path = filedialog.askopenfilename(parent=win, filetypes=[("PCM WAV audio", "*.wav")])
            if not path:
                return
            title = simpledialog.askstring("Reference label", "Name the sound", initialvalue=Path(path).stem, parent=win)
            if title:
                origin = simpledialog.askstring("Audio source", "Source and any reuse restrictions", parent=win)
                if origin:
                    assets.add_reference(project, name, path, title, origin)
                    refresh()

        def reassign():
            clip = selected()
            speaker = simpledialog.askstring("Assign reference", "Exact character name, or blank for unassigned",
                                              initialvalue=name, parent=win)
            if speaker is not None:
                speaker = speaker.strip()
                if speaker and not project.db.execute("SELECT 1 FROM characters WHERE name=?", (speaker,)).fetchone():
                    raise ValueError("Choose an existing character name.")
                assets.assign_reference(project, clip["id"], speaker)
                refresh()

        def play():
            if sys.platform != "win32":
                raise ValueError("WAV preview uses Windows audio.")
            import winsound
            winsound.PlaySound(str(assets.local_path(project, selected()["path"])),
                               winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)

        def play_generated():
            if not name:
                raise ValueError("Open a character's own reference library to preview their generated speech.")
            clip = project.db.execute("""SELECT c.path FROM clips c JOIN dialogue d
                USING(message_id,page_offset) WHERE d.speaker=?
                ORDER BY c.approved DESC,c.id DESC LIMIT 1""", (name,)).fetchone()
            if not clip:
                raise ValueError("This character has no generated speech.")
            from audio import version_path
            app.play_file(version_path(project, clip[0]))

        actions = ttk.Frame(body)
        actions.pack(fill="x")
        for label, action in (("Import WAV", add), ("NPC catalog / bulk import", lambda: self.catalog(name, refresh)),
                              ("Assign to character", reassign), ("Play reference", play), ("Play generated speech", play_generated),
                              ("Analyze pitch and level",
                               lambda: stats.configure(text=assets.analyze(assets.local_path(project, selected()["path"]))))):
            app.button(actions, label, action).pack(side="left", padx=(0, 6))
        refresh()
