"""Assign one existing approved profile to multiple speakers."""

import json
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from casting import RESEARCH


def presets():
    return {
        "Zoras": {name for name, row in RESEARCH.items() if row["species"] == "Zora"},
        "Gorons": {name for name, row in RESEARCH.items() if row["species"] in ("Goron", "Goron spirit")},
        "Great Fairies": {name for name in RESEARCH if name.startswith("Great Fairy of ")},
        "Seahorses": {name for name in RESEARCH if name.split(" #")[0] == "Seahorse"},
        "Dekus": {name for name, row in RESEARCH.items()
                  if row["species"] == "Deku Scrub" or name.startswith("Business Scrub")},
        "Carpenters": {"Mutoh", "Carpenter", "Carpenter #1", "Carpenter #2"},
    }


def approved_profiles(project):
    names = []
    for name, encoded in project.db.execute("SELECT name,config FROM profiles ORDER BY name COLLATE NOCASE"):
        config = json.loads(encoded)
        if (config.get("approved") and Path(config.get("reference", "")).is_file()
                and (config.get("x_vector_only_mode") is True or config.get("transcript", "").strip())):
            names.append(name)
    return names


def assign(project, names, profile, cancel_pending):
    if profile not in approved_profiles(project):
        raise ValueError("Choose an approved profile with a readable reference WAV.")
    targets = set(names)
    if not targets:
        raise ValueError("Select at least one character.")
    rows = dict(project.db.execute("""SELECT name,profile FROM characters
        WHERE name NOT IN (SELECT alias FROM aliases)"""))
    if not targets <= rows.keys():
        raise ValueError("One or more selected characters changed. Reopen Shared voices.")
    changed = sorted(name for name in targets if rows[name] != profile)
    cancelled = 0
    with project.edit():
        project.db.executemany("UPDATE characters SET profile=? WHERE name=?",
                               [(profile, name) for name in changed])
        if cancel_pending:
            for name in sorted(targets):
                cancelled += project.db.execute("""UPDATE jobs SET state='cancelled'
                    WHERE character=? AND kind='audition' AND state='queued'""", (name,)).rowcount
            for name in changed:
                cancelled += project.db.execute("""UPDATE jobs SET state='cancelled'
                    WHERE character=? AND kind='dialogue' AND state='queued'""", (name,)).rowcount
    return len(changed), cancelled


def open_shared_voices(app):
    project = app.project
    groups = presets()
    window = tk.Toplevel(app)
    window.title("Shared voices")
    window.transient(app)
    panel = ttk.Frame(window, padding=12)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="Choose a group, adjust its members, and assign one approved voice.",
              wraplength=530).pack(anchor="w")
    group = ttk.Combobox(panel, state="readonly", values=(*groups, "Custom selection"))
    group.pack(fill="x", pady=5)
    profile = ttk.Combobox(panel, state="readonly", values=approved_profiles(project), width=45)
    profile.pack(fill="x", pady=(0, 6))
    table = app.table(panel, ("Character", "Current profile"), (185, 330), selection="extended", height=12)
    cancel_pending = tk.BooleanVar(window, value=True)
    ttk.Checkbutton(panel, variable=cancel_pending,
                    text="Cancel waiting auditions and queued dialogue for replaced voices").pack(anchor="w", pady=6)
    current = dict(project.db.execute("""SELECT name,profile FROM characters
        WHERE name NOT IN (SELECT alias FROM aliases) ORDER BY name COLLATE NOCASE"""))

    def select_group(_=None):
        table.delete(*table.get_children())
        preset = groups.get(group.get())
        for name, previous in current.items():
            if preset is None or name in preset:
                table.insert("", "end", iid=name, values=(name, previous))
        if preset is not None:
            table.selection_set(table.get_children())
        candidates = [current[name] for name in table.selection() if current[name] in profile["values"]]
        profile.set(candidates[0] if candidates else "")

    def apply():
        names = table.selection()
        if not names or not profile.get():
            raise ValueError("Select characters and an approved voice. If needed, approve one member’s audition first.")
        if not messagebox.askyesno("Assign shared voice",
                f"Assign {profile.get()} to {len(names)} selected characters? "
                "Their previous profiles remain available. Earlier dialogue generated with another voice may become outdated.",
                parent=window):
            return
        changed, cancelled = assign(project, names, profile.get(), cancel_pending.get())
        app.refresh()
        app.status.set(f"Shared voice assigned to {changed} characters. Cancelled {cancelled} waiting jobs.")
        window.destroy()

    group.bind("<<ComboboxSelected>>", select_group)
    table.bind("<Control-a>", lambda _: table.selection_set(table.get_children()))
    group.current(0)
    select_group()
    app.button(panel, "Assign shared voice", apply).pack(anchor="w")
